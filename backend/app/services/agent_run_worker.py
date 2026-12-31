"""Worker-side execution of one AgentRun.

The Celery ``agent`` task runs a complete round (context preparation, model
turns, tool execution, canonical finalization, branch activation and stats)
from a serialized ``AgentRunPayload``. The route keeps request preparation
(access, RAG, assets, branch/version selection, user message creation) and
enqueues the payload; the worker reloads ORM objects and drives the shared
``AgentLoop``, publishing typed events through ``AgentRunStream`` so SSE
subscribers replay/live-stream the run independently of the execution
connection.

Lifecycle:

1. worker marks run ``running`` and acquires the conversation lock,
2. rebuilds the ``AgentLoopContext`` from the payload,
3. marks its sandbox round active and runs the loop with a run-stream
   formatter (events persisted then broadcast),
4. checkpoints the sandbox before pause/terminal publication and finalizes
   the canonical assistant + branch + stats exactly like the
   pre-extraction route paths,
5. transitions to a terminal state and releases the lock.

Failures propagate as typed error events; the run becomes ``failed`` with the
partial content preserved. Worker loss is detected later as ``interrupted``
(never auto-replayed).
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from datetime import datetime, timezone
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

from tortoise.transactions import in_transaction

from app.core.config import settings
from app.core.timezone import now_utc
from app.core.tool_secrets import decrypt_tool_secret, encrypt_tool_secret
from app.llm.types import ToolCall
from app.models.agent import (
    Agent,
    Conversation,
    Message,
    MessageRole,
    MessageRoundRole,
    MessageRoundStatus,
    RAGMode,
)
from app.models.agent_run import (
    AgentRun,
    AgentRunInputKind,
    AgentRunMode,
    AgentRunStatus,
)
from app.models.agent_run_event import AgentRunEvent
from app.models.bot_activity import BotActivityStatus
from app.services import agent_run_store
from app.services.bot_activity import (
    sync_bot_activity_progress,
    sync_bot_activity_terminal,
    sync_bot_activity_waiting,
)
from app.services.observability_v2 import record_dependency_metrics
from app.services.harness_runtime import (
    AgentLoop,
    AgentLoopContext,
    AgentLoopResult,
    ContextTurn,
)
from app.services.agent_run_stream import AgentRunStream
from app.services.sandbox.gateway import sandbox_gateway

logger = logging.getLogger(__name__)

GENERATION_FENCE_POLL_SECONDS = 5.0


async def _sync_agent_skill_packages(sandbox_session_id: str, agent: Agent) -> None:
    """Push the agent's Skill packages into the freshly created workspace.

    Standard Skills are files the model runs with its sandbox tools, so the
    session workspace has to hold them before the first tool call. Delivery goes
    through the job payload; the node never reads shared storage. A failure here
    stays best-effort: the Skill tool call re-runs the sync and surfaces the
    error to the model instead of failing the whole run up front.
    """
    from app.services.sandbox.skill_sync import SkillWorkspaceSync
    from app.services.skill import SkillService

    try:
        skills = [
            skill
            for skill, _config in await SkillService.get_agent_skills(
                agent, enabled_only=True
            )
        ]
        if not skills:
            return
        await SkillWorkspaceSync.ensure_skills(
            session_id=sandbox_session_id,
            skills=skills,
            team_id=str(agent.team_id) if agent.team_id else None,
            agent_id=str(agent.id),
        )
    except Exception:
        logger.warning(
            "Skill package sync failed for sandbox session %s",
            sandbox_session_id,
            exc_info=True,
        )


def _payload_api_key_id(payload: dict[str, Any]) -> UUID | None:
    """Lenient api-key id from a worker payload (legacy payloads lack it)."""
    value = payload.get("api_key_id")
    if not value:
        return None
    try:
        return UUID(str(value))
    except (TypeError, ValueError):
        return None


def _payload_source_message_id(payload: dict[str, Any], run: Any) -> str | None:
    """Resolve the source message id carried by the payload or persisted run."""
    value = payload.get("source_message_id")
    if value:
        return str(value)
    run_value = getattr(run, "source_message_id", None)
    return str(run_value) if run_value else None


def build_payload(
    *,
    agent_id: UUID,
    conversation_id: UUID,
    user_id: UUID,
    mode: AgentRunMode,
    user_message_id: UUID,
    round_id: UUID,
    run_id: UUID,
    message: str,
    images: list[dict[str, Any]] | None = None,
    file_urls: list[dict[str, Any]] | None = None,
    legacy_files: list[dict[str, Any]] | None = None,
    history_override: list[dict[str, Any]] | None = None,
    variables: dict[str, Any] | None = None,
    source_message_id: UUID | None = None,
    edited_user_message_id: UUID | None = None,
    canonical_message_id: UUID | None = None,
    in_place_retry: bool = False,
    branch_parent_id: UUID | None = None,
    locale: str | None = None,
    include_current_user_message: bool = True,
    history_before_message_created_at: Any = None,
    exclude_message_ids: list[UUID] | None = None,
    created_message_count: int = 2,
    first_round_index: int = 1,
    rag_contexts: list[dict[str, Any]] | None = None,
    message_start: dict[str, Any] | None = None,
    tool_entrypoint: str | None = None,
    tool_entrypoint_id: str | None = None,
    api_key_id: UUID | None = None,
    document_task_id: UUID | None = None,
) -> dict[str, Any]:
    """Serializable run payload: primitives + reloadable ids only."""
    return {
        "run_id": str(run_id),
        "agent_id": str(agent_id),
        "conversation_id": str(conversation_id),
        "user_id": str(user_id),
        "mode": mode.value,
        "user_message_id": str(user_message_id),
        "round_id": str(round_id),
        "message": message,
        "images": images or [],
        "file_urls": file_urls or [],
        "legacy_files": legacy_files or [],
        "history_override": history_override,
        "variables": variables or {},
        "source_message_id": str(source_message_id) if source_message_id else None,
        "edited_user_message_id": str(edited_user_message_id)
        if edited_user_message_id
        else None,
        "canonical_message_id": str(canonical_message_id)
        if canonical_message_id
        else None,
        "in_place_retry": in_place_retry,
        "branch_parent_id": str(branch_parent_id) if branch_parent_id else None,
        "locale": locale,
        "include_current_user_message": include_current_user_message,
        "history_before_message_created_at": (
            history_before_message_created_at.isoformat()
            if history_before_message_created_at is not None
            else None
        ),
        "exclude_message_ids": [
            str(message_id) for message_id in (exclude_message_ids or [])
        ],
        "created_message_count": created_message_count,
        "message_start": message_start or {},
        "rag_contexts": rag_contexts,
        "first_round_index": first_round_index,
        "tool_entrypoint": tool_entrypoint,
        "tool_entrypoint_id": tool_entrypoint_id,
        "api_key_id": str(api_key_id) if api_key_id else None,
        # Trusted run scope persisted by the document task submitter. Models
        # can never choose another document: the worker loads the task by id.
        "document_task_id": str(document_task_id) if document_task_id else None,
    }


class _RunFormatter:
    """Queue loop events for ordered persistence and live replay."""

    def __init__(
        self,
        event_queue: asyncio.Queue[tuple[str, dict[str, Any]] | None],
        *,
        agent: Agent,
    ) -> None:
        self.event_queue = event_queue
        self.agent = agent

    def __call__(self, event_name: str, payload: dict[str, Any]) -> str | None:
        normalized = self._normalize(event_name, payload)
        if normalized is not None:
            self.event_queue.put_nowait((event_name, normalized))
        return None

    def _normalize(
        self, event_name: str, payload: dict[str, Any]
    ) -> dict[str, Any] | None:
        if event_name == "compression_start":
            from app.api.v1.endpoints.chat_sse import build_compression_start_event

            raw = build_compression_start_event(
                agent=self.agent,
                stage=str(payload.get("stage", "macro")),
                trigger=str(payload.get("trigger", "context_limit")),
            )
            return _decode_sse_payload(raw)
        if event_name == "compression_end":
            from app.api.v1.endpoints.chat_sse import build_compression_events

            _, raw = build_compression_events(
                agent=self.agent,
                compression=payload.get("compression"),
                trigger=str(payload.get("trigger", "context_limit")),
            )
            return _decode_sse_payload(raw)
        raw = payload.get("sse")
        if isinstance(raw, str):
            return _decode_sse_payload(raw)
        return _json_safe(payload)


def _decode_sse_payload(event: str | None) -> dict[str, Any] | None:
    if not event:
        return None
    data = next(
        (line[5:].strip() for line in event.splitlines() if line.startswith("data:")),
        None,
    )
    if data is None:
        return None
    try:
        value = json.loads(data)
    except (json.JSONDecodeError, TypeError):
        return None
    return value if isinstance(value, dict) else None


def _json_safe(value: Any) -> Any:
    if hasattr(value, "model_dump"):
        return _json_safe(value.model_dump())
    if isinstance(value, dict):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_json_safe(item) for item in value]
    if isinstance(value, tuple):
        return [_json_safe(item) for item in value]
    if isinstance(value, UUID):
        return str(value)
    return value


def _format_sse(event_name: str, payload: dict[str, Any]) -> str:
    data = json.dumps(payload, ensure_ascii=False, default=str)
    return f"event: {event_name}\ndata: {data}\n\n"


class MicroBatchingCollector:
    """Batches consecutive streaming deltas within a time window or size limit.

    Measures deadline from the first received delta to guarantee latency bounds.
    Flushes immediately upon receiving non-delta events, delta type changes,
    or termination sentinels.
    """

    BATCH_DELTA_TYPES = {"content_delta", "reasoning_delta"}
    BATCH_WINDOW_SECONDS = 0.02
    BATCH_MAX_DELTA_COUNT = 6
    PROJECTION_REPLAY_PAGE = 256
    PROJECTION_PART_EVENT_TYPES = {
        "tool_call",
        "tool_result",
        "tool_progress",
        "rag_start",
        "rag_context",
        "compression_start",
        "compression_end",
        "media_result",
        "output_truncated",
        "iteration_cap_reached",
        "message_end",
    }

    def __init__(
        self,
        *,
        event_queue: asyncio.Queue[tuple[str, dict[str, Any]] | None],
        stream: Any,
        run: Any = None,
        canonical_message_id: UUID | None = None,
    ) -> None:
        self.event_queue = event_queue
        self.stream = stream
        self.run_obj = run
        self.canonical_message_id = canonical_message_id
        self.batch_type: str | None = None
        self.batch_deltas: list[str] = []
        self.batch_deadline: float | None = None
        self.cached_projection: dict[str, Any] | None = None
        self.cached_projection_sequence = 0
        self.cached_projection_at = 0.0
        self.cached_projection_saved_at = 0.0
        self.cached_projection_part_index = 0
        # Degraded means the persisted projection of the current canonical
        # message cannot be proven complete. The collector then stops touching
        # it so reconnects keep falling back to the last durable snapshot.
        self.projection_degraded = False

    async def begin_round(self, canonical_message_id: UUID, sequence: int) -> None:
        """Start a fresh projection for a newly created assistant round.

        The cached projection belongs to the previous assistant. Keeping it
        would append the new round's deltas to the old ``message_id`` and
        persist the combined parts under the finished row, so reconnects would
        replay the first assistant with the second round's output. The reset is
        stored with the round's first sequence so the replay cursor advances
        instead of rewinding.
        """
        self.canonical_message_id = canonical_message_id
        self.cached_projection = None
        self.cached_projection_part_index = 0
        self.projection_degraded = False
        await self._update_cached_projection("message_start", {}, sequence)

    async def restore_round(self, canonical_message_id: UUID) -> None:
        """Restore the persisted projection of an assistant message that resumes.

        An ``ask_user`` or approval pause ends the worker task while the run
        keeps its canonical assistant row and its persisted projection. A
        fresh collector starts with an empty cache, so the first post-resume
        event would persist only that fragment under a cursor beyond every
        pre-pause event; reconnects then replace the history-loaded assistant
        with the truncated snapshot and skip the earlier replay, dropping its
        text, reasoning and tool calls. Restore that same message's projection
        and replay the events saved after its cursor so advancing the cursor
        cannot skip them either.

        When no usable checkpoint exists (it was never written, belongs to
        another assistant row, or was overwritten) the projection is rebuilt
        from this assistant's durable events. Starting empty at cursor zero
        would let the next save skip every pre-pause row instead.
        """
        self.canonical_message_id = canonical_message_id
        self.cached_projection = None
        self.cached_projection_part_index = 0
        self.cached_projection_sequence = 0
        self.cached_projection_at = 0.0
        self.cached_projection_saved_at = 0.0
        self.projection_degraded = False
        if self.run_obj is None:
            return
        stored = getattr(self.run_obj, "active_projection", None)
        if not stored:
            # No checkpoint was written (or it is empty): the durable event
            # log is the only source of this assistant's visible progress.
            await self._rebuild_projection_from_events()
            return
        if not isinstance(stored, dict):
            # A non-empty non-dict value cannot be reconciled with the log.
            self.projection_degraded = True
            return
        if str(stored.get("message_id") or "") != str(canonical_message_id):
            # The checkpoint belongs to another assistant row. Rebuild this
            # row from its own events; adopting the other row's cache or
            # starting empty at cursor zero would drop its earlier content.
            await self._rebuild_projection_from_events()
            return
        stored_parts = stored.get("parts")
        through_sequence = stored.get("through_sequence")
        if not isinstance(stored_parts, list) or not isinstance(through_sequence, int):
            # A malformed checkpoint cannot be proven complete. Keep the last
            # durable snapshot authoritative instead of advancing past it.
            self.projection_degraded = True
            return
        parts = [
            dict(part) if isinstance(part, dict) else part for part in stored_parts
        ]
        next_part_index = 0
        for part in parts:
            if not isinstance(part, dict):
                continue
            index = part.get("part_index")
            if isinstance(index, int):
                next_part_index = max(next_part_index, index + 1)
        self.cached_projection = {
            "message_id": str(canonical_message_id),
            "text": str(stored.get("text") or ""),
            "reasoning": str(stored.get("reasoning") or ""),
            "parts": parts,
        }
        self.cached_projection_sequence = through_sequence
        self.cached_projection_part_index = next_part_index
        now = asyncio.get_running_loop().time()
        self.cached_projection_at = now
        self.cached_projection_saved_at = now
        await self._replay_projection_events()

    async def _rebuild_projection_from_events(self) -> None:
        """Rebuild this assistant's projection from its durable events.

        Events are run-scoped, so only rows whose envelope names the current
        canonical assistant are applied. The cursor still advances across
        every scanned row (previous rounds included), because the next save
        must never jump over rows this collector has not inspected.
        """
        run_id = getattr(self.run_obj, "id", None) if self.run_obj else None
        if run_id is None:
            # Without a run handle the cursor cannot be proven to cover the
            # event log, so the projection must not advance past it.
            self.projection_degraded = True
            return
        self.cached_projection = {
            "message_id": str(self.canonical_message_id),
            "text": "",
            "reasoning": "",
            "parts": [],
        }
        self.cached_projection_part_index = 0
        self.cached_projection_sequence = 0
        while True:
            try:
                rows = await (
                    AgentRunEvent.filter(
                        run_id=run_id,
                        sequence__gt=self.cached_projection_sequence,
                    )
                    .order_by("sequence")
                    .limit(self.PROJECTION_REPLAY_PAGE)
                )
            except Exception:
                logger.warning(
                    "Failed to rebuild AgentRun %s projection events",
                    run_id,
                    exc_info=True,
                )
                self.projection_degraded = True
                return
            if not rows:
                return
            for row in rows:
                sequence = int(getattr(row, "sequence", 0) or 0)
                if sequence != self.cached_projection_sequence + 1:
                    logger.warning(
                        "AgentRun %s projection event gap before %s",
                        run_id,
                        sequence,
                    )
                    self.projection_degraded = True
                    return
                event_type = str(getattr(row, "event_type", "") or "")
                envelope = getattr(row, "envelope", None)
                row_message_id = (
                    envelope.get("message_id") if isinstance(envelope, dict) else None
                )
                same_message = row_message_id is not None and str(
                    row_message_id
                ) == str(self.canonical_message_id)
                if same_message:
                    payload = getattr(row, "payload", None)
                    self._apply_projection_event(
                        event_type,
                        payload if isinstance(payload, dict) else {},
                    )
                elif row_message_id is None and (
                    event_type in self.BATCH_DELTA_TYPES
                    or event_type == "reasoning_end"
                    or event_type in self.PROJECTION_PART_EVENT_TYPES
                ):
                    # Visible progress that cannot be attributed to an
                    # assistant row cannot be rebuilt safely.
                    logger.warning(
                        "AgentRun %s projection event %s has no message id",
                        run_id,
                        sequence,
                    )
                    self.projection_degraded = True
                    return
                self.cached_projection_sequence = sequence
            if len(rows) < self.PROJECTION_REPLAY_PAGE:
                return

    async def _replay_projection_events(self) -> None:
        """Apply events saved after the restored cursor, paging until caught up."""
        run_id = getattr(self.run_obj, "id", None) if self.run_obj else None
        if run_id is None:
            # Without a run handle the cursor cannot be proven to cover the
            # event log, so the projection must not advance past it.
            self.projection_degraded = True
            return
        while True:
            try:
                rows = await (
                    AgentRunEvent.filter(
                        run_id=run_id,
                        sequence__gt=self.cached_projection_sequence,
                    )
                    .order_by("sequence")
                    .limit(self.PROJECTION_REPLAY_PAGE)
                )
            except Exception:
                logger.warning(
                    "Failed to replay AgentRun %s projection events",
                    run_id,
                    exc_info=True,
                )
                self.projection_degraded = True
                return
            if not rows:
                return
            for row in rows:
                sequence = int(getattr(row, "sequence", 0) or 0)
                if sequence != self.cached_projection_sequence + 1:
                    logger.warning(
                        "AgentRun %s projection event gap before %s",
                        run_id,
                        sequence,
                    )
                    self.projection_degraded = True
                    return
                payload = getattr(row, "payload", None)
                self._apply_projection_event(
                    str(getattr(row, "event_type", "") or ""),
                    payload if isinstance(payload, dict) else {},
                )
                self.cached_projection_sequence = sequence
            if len(rows) < self.PROJECTION_REPLAY_PAGE:
                return

    async def observe_external_event(
        self,
        event_type: str,
        payload: dict[str, Any],
        sequence: int,
    ) -> None:
        """Fold an event published outside the batch queue into the projection.

        Startup publications (the resumed tool result, retrieval context and
        message_start) go straight to the stream. Leaving them out of the
        cache would let the next collected event advance the snapshot cursor
        past them, so reconnects would skip their payload and parts.
        """
        await self._update_cached_projection(event_type, payload, sequence)

    async def _update_cached_projection(
        self,
        event_type: str,
        payload: dict[str, Any],
        sequence: int,
    ) -> None:
        if not self.canonical_message_id or self.projection_degraded:
            return
        now = asyncio.get_running_loop().time()
        self._apply_projection_event(event_type, payload)
        self.cached_projection_sequence = sequence
        self.cached_projection_at = now

        if event_type not in self.BATCH_DELTA_TYPES and self.run_obj:
            self.cached_projection_saved_at = now
            await self._persist_cached_projection(sequence)
        elif (
            now - self.cached_projection_saved_at >= 1.0
            and self.run_obj
            and sequence == getattr(self.run_obj, "stream_sequence", 0) + 1
        ):
            self.cached_projection_saved_at = now
            asyncio.create_task(self._persist_cached_projection(sequence))

    def _apply_projection_event(
        self,
        event_type: str,
        payload: dict[str, Any],
    ) -> None:
        """Apply one stream event to the cached projection."""
        if not self.canonical_message_id:
            return
        projection = self.cached_projection
        if projection is None:
            projection = {
                "message_id": str(self.canonical_message_id),
                "text": "",
                "reasoning": "",
                "parts": [],
            }

        if event_type == "content_delta":
            projection["text"] = str(projection["text"]) + str(
                payload.get("delta") or ""
            )
            last_part = projection["parts"][-1] if projection["parts"] else None
            if isinstance(last_part, dict) and last_part.get("type") == "text":
                last_part["text"] = str(last_part.get("text") or "") + str(
                    payload.get("delta") or ""
                )
            else:
                projection["parts"].append(
                    {"type": "text", "text": str(payload.get("delta") or "")}
                )
        elif event_type == "reasoning_delta":
            projection["reasoning"] = str(projection["reasoning"]) + str(
                payload.get("delta") or ""
            )
            last_part = projection["parts"][-1] if projection["parts"] else None
            if isinstance(last_part, dict) and last_part.get("type") == "reasoning":
                last_part["text"] = str(last_part.get("text") or "") + str(
                    payload.get("delta") or ""
                )
            else:
                projection["parts"].append(
                    {
                        "type": "reasoning",
                        "text": str(payload.get("delta") or ""),
                        "state": "streaming",
                    }
                )
        elif event_type == "reasoning_end":
            last_part = projection["parts"][-1] if projection["parts"] else None
            if isinstance(last_part, dict) and last_part.get("type") == "reasoning":
                last_part["state"] = "done"
        elif event_type in self.PROJECTION_PART_EVENT_TYPES:
            projection["parts"].append(
                {
                    "type": event_type,
                    "payload": payload,
                    "part_index": self.cached_projection_part_index,
                    "round_id": (
                        str(self.run_obj.active_round_id)
                        if self.run_obj and self.run_obj.active_round_id
                        else None
                    ),
                }
            )
            self.cached_projection_part_index += 1
        self.cached_projection = projection

    async def _persist_cached_projection(self, sequence: int) -> None:
        projection = json.loads(json.dumps(self.cached_projection or {}))
        projection.setdefault(
            "message_id",
            str(self.canonical_message_id) if self.canonical_message_id else None,
        )
        projection.setdefault("text", "")
        projection.setdefault("reasoning", "")
        projection.setdefault(
            "parts",
            [],
        )
        projection["through_sequence"] = sequence
        try:
            async with in_transaction() as conn:
                run = (
                    await AgentRun.filter(id=self.run_obj.id)
                    .using_db(conn)
                    .select_for_update()
                    .first()
                )
                if (
                    run is None
                    or run.stream_sequence != sequence
                    or (
                        getattr(self.stream, "worker_generation", None) is not None
                        and run.worker_generation != self.stream.worker_generation
                    )
                ):
                    return
                run.active_projection = projection
                await run.save(
                    using_db=conn,
                    update_fields=["active_projection"],
                )
        except Exception:
            logger.debug(
                "Failed to persist AgentRun %s projection",
                self.run_obj.id,
                exc_info=True,
            )

    async def snapshot(self) -> dict[str, Any] | None:
        if self.projection_degraded:
            # Keep the last durable snapshot authoritative instead of handing
            # out a projection that is known to be missing events.
            return None
        run = await AgentRun.get_or_none(id=self.run_obj.id)
        projection = dict(self.cached_projection or {})
        projection.setdefault(
            "message_id",
            str(self.canonical_message_id) if self.canonical_message_id else None,
        )
        projection.setdefault("text", "")
        projection.setdefault("reasoning", "")
        projection.setdefault("parts", [])
        return {
            **projection,
            "stream_epoch": str(run.stream_epoch) if run else None,
            "through_sequence": self.cached_projection_sequence,
        }

    async def flush(self) -> None:
        """Flush currently buffered delta tokens to the event stream."""
        if not self.batch_type or not self.batch_deltas:
            self.batch_type = None
            self.batch_deltas = []
            self.batch_deadline = None
            return
        merged = "".join(self.batch_deltas)
        current_type = self.batch_type
        self.batch_type = None
        self.batch_deltas = []
        self.batch_deadline = None
        round_id = (
            getattr(self.run_obj, "active_round_id", None) if self.run_obj else None
        )
        event = await self.stream.publish(
            current_type,
            {"delta": merged},
            round_id=round_id,
            message_id=self.canonical_message_id,
        )
        await self._update_cached_projection(
            current_type,
            {"delta": merged},
            getattr(event, "sequence", 0),
        )

    async def run_loop(self) -> None:
        """Continuously process queued events and flush batches within the time window."""
        loop = asyncio.get_running_loop()
        while True:
            timeout: float | None = None
            if self.batch_deadline is not None:
                timeout = max(0.0, self.batch_deadline - loop.time())

            try:
                if timeout is not None:
                    item = await asyncio.wait_for(
                        self.event_queue.get(), timeout=timeout
                    )
                else:
                    item = await self.event_queue.get()
            except TimeoutError:
                await self.flush()
                continue

            try:
                if item is None:
                    await self.flush()
                    return
                event_type, event_payload = item
                if (
                    event_type in self.BATCH_DELTA_TYPES
                    and isinstance(event_payload, dict)
                    and "delta" in event_payload
                ):
                    delta_val = str(event_payload.get("delta") or "")
                    if self.batch_type is not None and self.batch_type != event_type:
                        await self.flush()
                    if self.batch_type is None:
                        self.batch_type = event_type
                        self.batch_deadline = loop.time() + self.BATCH_WINDOW_SECONDS
                    self.batch_deltas.append(delta_val)
                    if len(self.batch_deltas) >= self.BATCH_MAX_DELTA_COUNT:
                        await self.flush()
                else:
                    await self.flush()
                    round_id = (
                        getattr(self.run_obj, "active_round_id", None)
                        if self.run_obj
                        else None
                    )
                    if event_type == "compression_end" and self.run_obj:
                        try:
                            async with in_transaction() as conn:
                                fresh = (
                                    await AgentRun.filter(id=self.run_obj.id)
                                    .using_db(conn)
                                    .select_for_update()
                                    .first()
                                )
                                if fresh and fresh.active_round_id == round_id:
                                    payload = dict(fresh.worker_payload or {})
                                    events = list(
                                        payload.get("compression_events") or []
                                    )
                                    events.append(
                                        {
                                            "round_id": str(round_id),
                                            "message_id": str(
                                                self.canonical_message_id
                                            ),
                                            "timestamp": now_utc().isoformat(),
                                            "payload": event_payload,
                                        }
                                    )
                                    payload["compression_events"] = events
                                    fresh.worker_payload = payload
                                    await fresh.save(
                                        using_db=conn, update_fields=["worker_payload"]
                                    )
                        except Exception:
                            logger.exception(
                                "Failed to persist compression event for AgentRun %s",
                                self.run_obj.id,
                            )
                    published = await self.stream.publish(
                        event_type,
                        event_payload,
                        round_id=round_id,
                        message_id=self.canonical_message_id,
                    )
                    await self._update_cached_projection(
                        event_type,
                        event_payload,
                        published.sequence,
                    )
            except Exception:
                run_id = (
                    getattr(self.run_obj, "id", "unknown")
                    if self.run_obj
                    else "unknown"
                )
                logger.warning(
                    "Failed to publish AgentRun %s event", run_id, exc_info=True
                )
            finally:
                self.event_queue.task_done()


async def _rebuild_context(
    payload: dict[str, Any],
    *,
    agent: Agent,
    conversation: Conversation,
    event_queue: asyncio.Queue[tuple[str, dict[str, Any]] | None],
) -> tuple[AgentLoopContext, Message, AgentLoop]:
    """Rebuild the loop context and the user message from the payload."""
    from app.models.asset import AssetScopeType, MessageAsset
    from app.api.v1.endpoints.chat import (
        _calculate_model_usage,
        build_max_iterations_terminal_content,
    )
    from app.api.v1.endpoints.chat_helpers import (
        resolve_agent_chat_model,
        get_streaming_config,
        append_generated_images,
        collect_conversation_images,
    )
    from app.llm import model_manager
    from app.llm.token_counter import count_tool_definition_tokens
    from app.services.sandbox.gateway import sandbox_gateway

    user_msg = await Message.get_or_none(id=UUID(payload["user_message_id"]))
    if not user_msg:
        raise LookupError("user message not found")

    streaming_config = get_streaming_config(agent)
    sandbox_session_id = await sandbox_gateway.create_session(
        agent_id=str(agent.id),
        team_id=str(agent.team_id) if agent.team_id else None,
        user_id=str(conversation.user_id),
        conversation_id=str(conversation.id),
    )
    chat_model = await resolve_agent_chat_model(agent)

    mode = AgentRunMode(payload["mode"])
    tools_openai, tools, discovery = await _load_authorized_tools(
        payload,
        agent,
        user_id=conversation.user_id,
        non_stream=mode == AgentRunMode.NON_STREAM,
        is_internal_worker=bool(getattr(conversation, "is_internal_worker", False)),
    )
    from app.core.i18n import resolve_language, set_language

    effective_locale = await resolve_language(payload.get("locale"))
    set_language(effective_locale)
    tool_display_names = await _load_tool_display_names(agent, effective_locale)
    from app.services.document_agent import (
        current_document_context,
        document_tool_display_names,
    )

    # Snapshot tools exist only for a document run; label them like any other
    # tool instead of letting the raw identifier leak into the persisted trace.
    if current_document_context() is not None:
        tool_display_names.update(document_tool_display_names(effective_locale))
    from app.models.asset import AssetScopeRef

    message_asset_links = (
        await MessageAsset.filter(message_id=user_msg.id)
        .prefetch_related("asset")
        .order_by("position")
    )
    current_assets = []
    for link in message_asset_links:
        binding = await AssetScopeRef.get_or_none(
            scope_type=AssetScopeType.CONVERSATION,
            scope_id=conversation.id,
            asset_id=link.asset_id,
        )
        if binding is not None:
            current_assets.append(
                {
                    "asset_id": str(link.asset_id),
                    "checksum": link.asset.checksum,
                    "asset_ref": binding.ref,
                    "mime_type": link.asset.content_type,
                    "filename": link.asset.display_filename,
                }
            )
    image_pool, image_inventory = collect_conversation_images(
        await _visible_messages(conversation.id),
        current_message_id=user_msg.id,
    )
    source_message_id = payload.get("source_message_id")
    try:
        source_message_uuid = (
            UUID(str(source_message_id)) if source_message_id else None
        )
    except (TypeError, ValueError):
        source_message_uuid = None

    execute_tool_call = _bind_execute_tool_call(discovery)
    if discovery is not None:
        from app.services.tool_discovery import DISCOVERY_TOOL_DISPLAY_NAMES

        for name, label in DISCOVERY_TOOL_DISPLAY_NAMES.items():
            tool_display_names.setdefault(name, label)
    is_streaming = mode != AgentRunMode.NON_STREAM

    from app.llm.tools import tool_registry

    from app.services.tool_context import get_agent_tool_require_approval

    def tool_concurrency(name: str) -> str:
        if get_agent_tool_require_approval(agent, name):
            return "exclusive"
        tool_info = tool_registry.get_tool(name)
        return tool_info.concurrency.value if tool_info else "exclusive"

    user_message_text = payload["message"]
    history_before_raw = payload.get("history_before_message_created_at")
    history_before = (
        datetime.fromisoformat(history_before_raw) if history_before_raw else None
    )
    history_override = payload.get("history_override")
    exclude_message_ids = [
        UUID(str(message_id)) for message_id in payload.get("exclude_message_ids") or []
    ]

    # RAG is prepared at route level and stored on the user message or payload.
    rag_contexts = payload.get("rag_contexts")
    if rag_contexts is None:
        rag_contexts = user_msg.rag_context
    if agent.rag_mode == RAGMode.AUTO and rag_contexts:
        from app.api.v1.endpoints.chat_rag import build_rag_prompt

        user_message_text = build_rag_prompt(
            rag_contexts,
            user_message_text,
            enable_citations=getattr(agent, "enable_citations", False),
        )
    image_inventory_text = user_message_text

    # The durable run is loaded by run_agent_round before this context is
    # built. The collector receives that generation through the stream passed
    # to the formatter below.

    loop_context = AgentLoopContext(
        agent=agent,
        conversation=conversation,
        user=SimpleNamespace(
            id=conversation.user_id,
            locale=effective_locale,
        ),
        user_message=image_inventory_text,
        model_id=chat_model.model_id,
        tokenizer_model_id=chat_model.tokenizer_model_id,
        model_provider=chat_model.provider,
        model_context_limit=chat_model.context_length,
        model_max_output_tokens=chat_model.max_output_tokens,
        model_used=chat_model.model_id,
        input_capabilities=chat_model.input_capabilities,
        model_config=chat_model.model,
        current_images=current_assets or None,
        resume_tool_calls=[
            ToolCall.model_validate(item)
            for item in json.loads(
                decrypt_tool_secret(payload["pending_tool_calls_cipher"])
            )
        ]
        if payload.get("pending_tool_calls_cipher")
        else None,
        resume_tool_call_ids={
            str(item.get("id"))
            for item in json.loads(
                decrypt_tool_secret(payload["pending_tool_calls_cipher"])
            )
            if isinstance(item, dict) and item.get("id")
        }
        if payload.get("pending_tool_calls_cipher")
        else set(),
        resume_tool_visible_names=(
            set(payload["pending_tool_visible_names"])
            if isinstance(payload.get("pending_tool_visible_names"), list)
            else None
        ),
        tools=tools,
        tool_discovery=discovery,
        tool_display_names=tool_display_names,
        tool_timeouts=streaming_config["tool_timeouts"],
        global_timeout=streaming_config["global_timeout"],
        deadline_seconds=streaming_config["global_timeout"],
        idle_timeout=streaming_config["idle_timeout"],
        heartbeat_interval=streaming_config["heartbeat_interval"],
        sandbox_session_id=sandbox_session_id,
        working_history_override=history_override,
        exclude_message_ids=exclude_message_ids or None,
        image_pool=image_pool,
        image_inventory=image_inventory,
        append_generated_images=append_generated_images,
        current_user_message_id=user_msg.id,
        source_message_id=source_message_uuid,
        include_current_user_message=bool(
            payload.get("include_current_user_message", True)
        ),
        history_before_message_created_at=history_before,
        round_id=UUID(payload["round_id"]),
        protected_round_id=UUID(payload["round_id"]),
        user_locale=effective_locale,
        enforce_tool_scope=True,
        tool_entrypoint=payload.get("tool_entrypoint"),
        tool_entrypoint_id=payload.get("tool_entrypoint_id"),
        tool_api_key_id=_payload_api_key_id(payload),
        max_iterations=None,
        iteration_offset=int(payload.get("iteration_offset", 0)),
        initial_output_truncated=bool(payload.get("output_truncated", False)),
        streaming=is_streaming,
        collect_dependency_metrics=True,
        observability_run_id=UUID(payload["run_id"]),
        execute_tool_call=execute_tool_call,
        team_chat_stream=model_manager.team_chat_stream,
        team_chat=model_manager.team_chat,
        system_chat_stream=model_manager.chat_stream,
        system_chat=model_manager.chat,
        record_stream_usage=None,
        calculate_usage=_calculate_model_usage,
        count_tool_definition_tokens=count_tool_definition_tokens,
        tool_concurrency=tool_concurrency,
        formatter=_RunFormatter(event_queue, agent=agent),
        first_round_index=int(payload.get("first_round_index", 1)),
        created_message_count=int(payload.get("created_message_count", 2)),
        cap_content=lambda: build_max_iterations_terminal_content(effective_locale),
    )

    async def build_turn(**kwargs):
        from app.services.chat_context import build_context_plan

        plan = await build_context_plan(**kwargs)
        return ContextTurn(
            prepared=None,
            will_summarize=plan.will_summarize,
            compression=plan.compression,
            plan=plan,
        )

    loop_context.build_turn = build_turn
    loop = AgentLoop(loop_context)
    return loop_context, user_msg, loop


async def _visible_messages(conversation_id: UUID):
    from app.services.message_branching import get_visible_conversation_messages

    return await get_visible_conversation_messages(conversation_id)


def _history_override_has_tool_result_ref(history: Any) -> bool:
    if not isinstance(history, list):
        return False
    from app.services.tool_result_readback import parse_tool_result_ref

    for message in history:
        content = message.get("content") if isinstance(message, dict) else None
        if not isinstance(content, str):
            continue
        for suffix in content.split("tr1:")[1:]:
            candidate = "tr1:" + suffix.split(maxsplit=1)[0].rstrip(".,;)]}")
            try:
                parse_tool_result_ref(candidate)
            except (TypeError, ValueError):
                continue
            return True
    return False


async def _load_tools(
    agent: Agent,
    user_id: UUID | str | None = None,
    *,
    is_internal_worker: bool = False,
):
    from app.api.v1.endpoints.chat import get_agent_tools

    return await get_agent_tools(
        agent, user_id=user_id, is_internal_worker=is_internal_worker
    )


async def _load_tool_display_names(agent: Agent, locale: str = "en"):
    from app.api.v1.endpoints.chat import get_tool_display_names

    return await get_tool_display_names(agent, locale, enumerate_mcp_tools=False)


def _history_override_has_tool_result(history: Any) -> bool:
    """Whether recovery history contains a result that compaction can omit."""
    if not isinstance(history, list):
        return False
    assistant_calls: dict[str, str] = {}
    tool_results: dict[str, str] = {}
    for message in history:
        if not isinstance(message, dict):
            continue
        if message.get("role") == "assistant":
            calls = message.get("tool_calls")
            if isinstance(calls, list):
                for call in calls:
                    if not isinstance(call, dict) or not isinstance(
                        call.get("id"), str
                    ):
                        continue
                    function = call.get("function")
                    name = function.get("name") if isinstance(function, dict) else None
                    assistant_calls[call["id"]] = name or ""
        elif message.get("role") == "tool":
            call_id = message.get("tool_call_id")
            if isinstance(call_id, str) and isinstance(message.get("content"), str):
                tool_results[call_id] = message["content"]
    return any(
        call_id in tool_results and name not in {"ask_user", "view_asset"}
        for call_id, name in assistant_calls.items()
    )


def _run_tool_identity(payload: dict[str, Any]):
    """The trusted runtime identity persisted by the run submitter."""
    from app.services.tool_context import (
        RuntimeToolIdentity,
        entrypoint_is_interactive,
    )

    origin = payload.get("tool_entrypoint")
    return RuntimeToolIdentity(
        run_id=UUID(payload["run_id"]),
        entrypoint=origin or "agent_run",
        entrypoint_id=payload.get("tool_entrypoint_id"),
        api_key_id=_payload_api_key_id(payload),
        interactive=entrypoint_is_interactive(origin),
    )


async def _load_authorized_tools(
    payload: dict[str, Any],
    agent: Agent,
    *,
    user_id: UUID | str | None,
    non_stream: bool,
    is_internal_worker: bool = False,
):
    """Load the authorized tool catalog and build discovery in one scope.

    Discovery-time authorization (custom tool checks) must see the same
    trusted identity as listing and execution — including the API key and the
    persisted entrypoint — or it could decide differently from the execution
    boundary. Both steps therefore run inside a single identity scope.
    """
    from app.services.tool_context import tool_identity_scope

    from app.services.document_agent import (
        DOCUMENT_TOOL_DEFINITIONS,
        load_document_context,
        set_document_context,
    )

    # A document task is the only way document snapshot tools become visible.
    # The task id comes from the persisted payload, never from model input.
    document_context = await load_document_context(payload)
    set_document_context(document_context)
    with tool_identity_scope(_run_tool_identity(payload)):
        tools_openai = await _load_tools(
            agent,
            user_id=user_id,
            is_internal_worker=is_internal_worker,
        )
        if document_context is not None:
            from app.api.v1.endpoints.chat_helpers.asset_tools import build_asset_tools

            existing = {tool.get("function", {}).get("name") for tool in tools_openai}
            for definition in [*DOCUMENT_TOOL_DEFINITIONS, *build_asset_tools()]:
                name = definition["function"]["name"]
                if name not in existing:
                    tools_openai.append(definition)
                    existing.add(name)
        if _history_override_has_tool_result_ref(
            payload.get("history_override")
        ) or _history_override_has_tool_result(payload.get("history_override")):
            from app.services.tool_result_readback import build_read_tool_result_schema

            if not any(
                tool.get("function", {}).get("name") == "read_tool_result"
                for tool in tools_openai
            ):
                tools_openai.append(build_read_tool_result_schema())
        if non_stream:
            # ask_user pauses the run for an interactive answer; a non-stream
            # API caller has no UI to answer, so the model must never see it.
            tools_openai = [
                tool
                for tool in tools_openai
                if tool.get("function", {}).get("name") != "ask_user"
            ]
        tools = _tools_definitions(tools_openai)
        is_bot_coordinator = bool(
            getattr(agent, "is_colsland_bot", False) and not is_internal_worker
        )
        discovery = (
            None
            if is_bot_coordinator
            else await _build_tool_discovery_state(
                tools,
                payload=payload,
                agent=agent,
                user_id=user_id,
            )
        )
        if document_context is not None:
            # Snapshot tools must be visible from the first turn: the task
            # prompt tells the model to read before answering. Discovery would
            # otherwise hide them behind load_tool.
            discovery = None
    return tools_openai, tools, discovery


def _tools_definitions(tools_openai: list[dict] | None):
    from app.llm.types import ToolDefinition, FunctionDefinition

    if not tools_openai:
        return None
    return [
        ToolDefinition(
            type="function",
            function=FunctionDefinition(
                name=t["function"]["name"],
                description=t["function"]["description"],
                parameters=t["function"]["parameters"],
            ),
        )
        for t in tools_openai
    ]


async def _build_tool_discovery_state(
    tools: list[Any] | None,
    *,
    payload: dict[str, Any],
    agent: Agent,
    user_id: UUID | str | None,
):
    """Tier the authorized tool schemas for one run.

    Names already loaded by this run are restored from the durable payload and
    revalidated inside ``build_tool_discovery`` against the catalog rebuilt for
    the current Agent/user, so a revoked or disabled tool is never re-exposed.
    """
    from app.llm.types import ToolDefinition
    from app.services.tool_discovery import build_tool_discovery

    loaded_names = payload.get("discovered_tools")
    run_id = payload.get("run_id")
    conversation_id = payload.get("conversation_id")
    is_fresh_turn = not any(
        payload.get(key)
        for key in (
            "resume_tool_approval",
            "resume_tool_result",
            "history_override",
            "iteration_offset",
        )
    )
    if loaded_names is None and is_fresh_turn and run_id and conversation_id:
        try:
            prior_runs = (
                await AgentRun.filter(conversation_id=UUID(str(conversation_id)))
                .exclude(id=UUID(str(run_id)))
                .order_by("-submitted_at")
                .limit(5)
            )
            for prior in prior_runs:
                prior_tools = (prior.worker_payload or {}).get("discovered_tools")
                if isinstance(prior_tools, list) and prior_tools:
                    loaded_names = prior_tools
                    break
        except Exception:
            logger.debug(
                "Could not load prior discovered tools for conversation %s",
                conversation_id,
                exc_info=True,
            )

    discovery = await build_tool_discovery(
        tools,
        loaded_names=loaded_names,
        factory=ToolDefinition.model_validate,
        agent=agent,
        user_id=user_id,
    )
    if discovery is None:
        return None
    if run_id:

        async def _remember_loaded(names: list[str]) -> None:
            await agent_run_store.remember_discovered_tools(UUID(str(run_id)), names)

        discovery.on_loaded_change = _remember_loaded
    return discovery


def _bind_execute_tool_call(discovery: Any):
    """Route discovery meta-tools ahead of normal tool execution.

    Everything else keeps using ``chat_tools.execute_tool_call`` unchanged, so
    authorization, connections and approval stay on exactly one boundary.
    """
    from app.api.v1.endpoints.chat_tools import execute_tool_call
    from app.services.document_agent import (
        DOCUMENT_TOOL_NAMES,
        execute_document_tool,
    )

    if discovery is None:
        return execute_tool_call

    async def execute_with_discovery(tool_name: str, arguments: Any, **kwargs: Any):
        # Snapshot tools are authorized by the run-scoped task context, not by
        # the agent's discovered catalog, so discovery must not hide them.
        if tool_name in DOCUMENT_TOOL_NAMES:
            return await execute_document_tool(tool_name, arguments)
        if discovery.handles(tool_name):
            return await discovery.execute(tool_name, arguments)
        if not discovery.is_visible(tool_name):
            return discovery.undiscovered_error(tool_name)
        discovery.touch(tool_name)
        return await execute_tool_call(tool_name, arguments, **kwargs)

    return execute_with_discovery


async def _transition_active_run(
    run: AgentRun,
    status: AgentRunStatus,
    *,
    allowed_statuses: tuple[AgentRunStatus, ...],
    error_code: str | None = None,
    error_message: str | None = None,
    error_detail: str | None = None,
) -> tuple[AgentRun | None, bool]:
    """Apply a terminal/intermediate transition without overwriting a winner."""
    current = run
    for _ in range(len(allowed_statuses) + 1):
        if current.status not in allowed_statuses:
            return current, False
        transitioned = await agent_run_store.transition_run_if_status(
            current,
            current.status,
            status,
            error_code=error_code,
            error_message=error_message,
            error_detail=error_detail,
        )
        if transitioned is not None:
            return transitioned, True
        current = await agent_run_store.get_run(current.id)
        if current is None:
            return None, False
    return current, False


def _marker_int(value: Any, field: str) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool):
        raise ValueError(f"{field} is invalid")
    try:
        return int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{field} is invalid") from exc


def _marker_uuid(value: Any) -> UUID | None:
    if value in (None, ""):
        return None
    try:
        return UUID(str(value))
    except (TypeError, ValueError) as exc:
        raise ValueError("approval resume round_id is invalid") from exc


def _resumed_result_persistence(
    raw_result: Any,
) -> tuple[bool, str | None]:
    """Mirror the live AgentLoop's persisted-content choice for one result.

    Returns ``(explicit, persisted_content)``. Native asset views persist the
    same envelope the live loop writes so replay can rehydrate multimodal
    parts; explicit ``ToolExecutionResult`` payloads persist the model
    representation envelope; everything else keeps the display payload.
    """
    from app.api.v1.endpoints.chat_tools import AssetViewResult
    from app.utils.tool_output import (
        ToolExecutionResult,
        persisted_asset_view_result,
    )

    if isinstance(raw_result, AssetViewResult):
        return False, persisted_asset_view_result(
            raw_result.display_result, raw_result.llm_result
        )
    return isinstance(raw_result, ToolExecutionResult), None


async def _execute_approved_pending_tool(
    payload: dict[str, Any],
    *,
    run: AgentRun,
    agent: Agent,
    conversation: Conversation,
) -> dict[str, Any] | None:
    """Execute the original deferred tool call, then persist its tool result.

    Approval is not a tool result: this runs the bound original operation with
    the approved parameters (loaded by the execution boundary), persists the
    real result for the same tool_call_id, and only then lets the model resume.
    """
    marker = payload.pop("resume_tool_approval", None)
    if not isinstance(marker, dict):
        return payload
    tool_call_id = str(marker.get("tool_call_id") or "")
    tool_name = str(marker.get("tool_name") or "")
    tool_display_name = str(marker.get("tool_display_name") or tool_name)
    if not tool_call_id or not tool_name:
        raise RuntimeError("approval resume marker is invalid")
    execution_id = UUID(str(marker["execution_id"]))
    round_id = _marker_uuid(marker.get("round_id")) or run.active_round_id
    round_index = _marker_int(marker.get("round_index"), "round_index")
    iteration_index = _marker_int(marker.get("iteration_index"), "iteration_index")

    started_at = time.time()
    started_clock = time.monotonic()
    trajectory_arguments: dict[str, Any] = {}
    metric_status = "completed"
    metric_error_category: str | None = None
    is_error = False
    explicit = False
    persisted_content: str | None = None
    try:
        from app.api.v1.endpoints.chat_tools import execute_tool_call
        from app.llm.tools.interaction import ToolInteractionRequest
        from app.models.tool_approval import ToolExecutionStatus
        from app.models.user import User
        from app.services import tool_approvals
        from app.services.sandbox.gateway import sandbox_gateway
        from app.services.tool_context import (
            RuntimeToolIdentity,
            entrypoint_is_interactive,
            tool_identity_scope,
        )
        from app.utils.tool_output import get_tool_execution_payloads

        # Session-scoped sandbox tools must resume in the same conversation
        # workspace they were approved from; create_session is idempotent. A
        # gateway failure must not turn an approved call into an error result.
        sandbox_session_id: str | None = None
        try:
            sandbox_session_id = await sandbox_gateway.create_session(
                agent_id=str(getattr(agent, "id", "")),
                team_id=str(getattr(agent, "team_id", "")) or None,
                user_id=str(conversation.user_id),
                conversation_id=str(conversation.id),
            )
        except Exception:
            logger.warning(
                "Sandbox session unavailable for approved resume of run %s",
                run.id,
                exc_info=True,
            )

        execution = await tool_approvals.get_execution(execution_id)
        trajectory_arguments = dict(execution.parameters_preview or {})
        if (
            execution.run_id != run.id
            or getattr(execution.run_kind, "value", execution.run_kind) != "agent"
            or execution.tool_call_id != tool_call_id
            or execution.status != ToolExecutionStatus.READY
        ):
            raise RuntimeError("approved tool execution is no longer ready")

        entrypoint = getattr(execution.entrypoint, "value", "agent_run")
        entrypoint_id = execution.entrypoint_id or str(agent.id)
        actor = await User.get_or_none(id=conversation.user_id)
        if actor is None:
            raise RuntimeError("run user is missing")
        with tool_identity_scope(
            RuntimeToolIdentity(
                run_id=run.id,
                run_kind=getattr(execution.run_kind, "value", "agent"),
                tool_call_id=tool_call_id,
                entrypoint=entrypoint,
                entrypoint_id=entrypoint_id,
                api_key_id=tool_approvals.stored_api_key_id(execution),
                # Reuse the origin stored on the execution; never re-derive
                # interactivity from the resume route.
                interactive=entrypoint_is_interactive(entrypoint),
            )
        ):
            # Route through the same dispatcher AgentLoop uses so builtin,
            # asset, stored custom/MCP and skill tools share one execution
            # semantics. Stored/builtin boundaries find the existing execution
            # by run/tool_call, claim it once and load the approved parameters;
            # the approval itself is never reused as a tool result.
            raw_result = await execute_tool_call(
                tool_name,
                {},
                agent=agent,
                user=actor,
                conversation_id=conversation.id,
                session_id=sandbox_session_id,
                source_message_id=(
                    payload.get("source_message_id")
                    or getattr(run, "source_message_id", None)
                ),
                is_internal_worker=bool(
                    getattr(conversation, "is_internal_worker", False)
                ),
            )
        if isinstance(raw_result, ToolInteractionRequest):
            raise RuntimeError("approved tool execution did not resume")
        explicit, persisted_content = _resumed_result_persistence(raw_result)
        display_result, llm_result = get_tool_execution_payloads(raw_result, tool_name)
    except Exception as exc:
        logger.warning(
            "Approved tool resume failed for run %s execution %s: %s",
            run.id,
            execution_id,
            exc,
            exc_info=True,
        )
        is_error = True
        metric_status = "failed"
        metric_error_category = type(exc).__name__[:32]
        display_result = llm_result = json.dumps(
            {"error": str(exc) or type(exc).__name__}, ensure_ascii=False
        )

    if not is_error:
        try:
            parsed_result = json.loads(display_result)
        except (TypeError, ValueError):
            parsed_result = None
        if isinstance(parsed_result, dict) and parsed_result.get("error") is not None:
            metric_status = "failed"
            metric_error_category = "tool_error"

    finished_clock = time.monotonic()
    duration_ms = max(0, int((finished_clock - started_clock) * 1000))
    finished_at = started_at + (finished_clock - started_clock)
    dependency_metric = {
        "span_id": str(uuid4()),
        "kind": "retrieval" if tool_name == "knowledge_search" else "tool",
        "name": tool_name[:100],
        "tool_call_id": tool_call_id[:100],
        "status": metric_status,
        "started_at": datetime.fromtimestamp(started_at, timezone.utc).isoformat(),
        "finished_at": datetime.fromtimestamp(finished_at, timezone.utc).isoformat(),
        "duration_ms": duration_ms,
        "error_category": metric_error_category,
    }
    try:
        from app.models.observability_payload import ObservabilityTrajectoryEntry
        from app.services.observability_trajectory import record_tool_call

        parent = (
            await ObservabilityTrajectoryEntry.filter(run_id=run.id, kind="model")
            .order_by("-sequence")
            .first()
        )
        await record_tool_call(
            run_id=run.id,
            conversation_id=conversation.id,
            parent_id=parent.id if parent is not None else None,
            tool_call_id=tool_call_id,
            tool_name=tool_name,
            arguments=trajectory_arguments,
            status=metric_status,
            started_at=started_at,
            finished_at=finished_at,
            duration_ms=duration_ms,
            kind=dependency_metric["kind"],
        )
    except Exception:
        logger.debug("Resumed tool trajectory dropped", exc_info=True)

    updated = await agent_run_store.record_resumed_tool_result(
        run.id,
        tool_call_id=tool_call_id,
        tool_name=tool_name,
        tool_display_name=tool_display_name,
        display_result=display_result,
        llm_result=llm_result,
        is_error=is_error,
        round_id=round_id,
        round_index=round_index,
        iteration_index=iteration_index,
        explicit=explicit,
        persisted_content=persisted_content,
    )
    if updated is not None:
        updated["resume_dependency_metrics"] = [dependency_metric]
    return updated


async def run_agent_round(payload: dict[str, Any]) -> dict[str, Any]:
    """Execute one run payload to terminal and persist the canonical round."""
    payload = dict(payload)
    from app.core.i18n import resolve_language, set_language, t

    worker_locale = await resolve_language(payload.get("locale"))
    set_language(worker_locale)
    resume_tool_result = payload.pop("resume_tool_result", None)
    run = await agent_run_store.get_run(UUID(payload["run_id"]))
    if not run:
        raise LookupError("run not found")
    if run.status in (
        AgentRunStatus.STOPPED,
        AgentRunStatus.COMPLETED,
        AgentRunStatus.FAILED,
        AgentRunStatus.INTERRUPTED,
    ):
        return {"status": run.status.value}
    if run.status in (AgentRunStatus.WAITING, AgentRunStatus.COMPLETING):
        return {"status": run.status.value}
    dispatch_generation = payload.pop("bot_dispatch_generation", None)
    if dispatch_generation is not None:
        if run.status != AgentRunStatus.QUEUED:
            return {"status": run.status.value}
        run = await agent_run_store.claim_queued_run(
            run.id, expected_generation=dispatch_generation
        )
    elif run.status == AgentRunStatus.QUEUED:
        run = await agent_run_store.claim_queued_run(run.id)
    if run is None:
        current = await agent_run_store.get_run(UUID(payload["run_id"]))
        if current is None:
            raise LookupError("run not found")
        return {"status": current.status.value}
    stream = AgentRunStream(run.id)
    stream.worker_generation = getattr(run, "worker_generation", 0)
    if (
        run.status == AgentRunStatus.STOPPING
        or await agent_run_store.has_pending_inputs(run.id, kind=AgentRunInputKind.STOP)
    ):
        approval_marker = payload.get("resume_tool_approval")
        if isinstance(approval_marker, dict):
            from app.models.tool_approval import ToolExecutionCancelReason
            from app.services import tool_approvals

            try:
                await tool_approvals.cancel_execution(
                    UUID(str(approval_marker["execution_id"])),
                    reason=ToolExecutionCancelReason.RUN_STOPPED,
                )
            except Exception:
                logger.warning(
                    "Failed to cancel approved execution for stopped run %s",
                    run.id,
                    exc_info=True,
                )
        stopped, transitioned = await _transition_active_run(
            run,
            AgentRunStatus.STOPPED,
            allowed_statuses=(AgentRunStatus.RUNNING, AgentRunStatus.STOPPING),
        )
        if stopped is None:
            raise LookupError("run not found")
        if transitioned and stopped.status == AgentRunStatus.STOPPED:
            await stream.publish("run_end", {"status": "stopped"})
        return {"status": stopped.status.value}
    source_message_id = _payload_source_message_id(payload, run)
    if source_message_id and not payload.get("source_message_id"):
        payload["source_message_id"] = source_message_id
    if not payload.get("locale") and getattr(run, "user_id", None):
        try:
            from app.models.user import User

            user_row = await User.filter(id=run.user_id).only("locale").first()
            user_locale = getattr(user_row, "locale", None)
        except Exception:
            logger.debug(
                "Could not resolve locale for run %s user %s",
                run.id,
                run.user_id,
                exc_info=True,
            )
            user_locale = None
        if user_locale:
            worker_locale = await resolve_language(user_locale)
            set_language(worker_locale)
            payload["locale"] = worker_locale
    agent = await Agent.get_or_none(id=UUID(payload["agent_id"]))
    conversation = await Conversation.get_or_none(id=UUID(payload["conversation_id"]))
    if not agent or not conversation:
        from app.services.agent_run_errors import friendly_context_lost_error

        failed, transitioned = await _transition_active_run(
            run,
            AgentRunStatus.FAILED,
            allowed_statuses=(AgentRunStatus.RUNNING, AgentRunStatus.STOPPING),
            error_code="context_lost",
            error_message=friendly_context_lost_error(locale=payload.get("locale")),
            error_detail="Agent or conversation missing",
        )
        if failed is None:
            raise LookupError("run not found")
        if transitioned:
            await stream.publish(
                "error",
                {
                    "code": "context_lost",
                    "msg": failed.error_message or "Run context lost",
                },
            )
            await stream.publish("run_end", {"status": "failed"})
        return {"status": failed.status.value}
    owned = await agent_run_store.acquire_run_lock(run.id, conversation.id)
    if not owned:
        current = await agent_run_store.get_run(run.id)
        if current is None:
            raise LookupError("run not found")
        stop_requested = (
            current.status == AgentRunStatus.STOPPING
            or await agent_run_store.has_pending_inputs(
                run.id, kind=AgentRunInputKind.STOP
            )
        )
        if stop_requested:
            current, transitioned = await _transition_active_run(
                current,
                AgentRunStatus.STOPPED,
                allowed_statuses=(AgentRunStatus.RUNNING, AgentRunStatus.STOPPING),
            )
            if current is None:
                raise LookupError("run not found")
            if current.status != AgentRunStatus.STOPPED:
                return {"status": current.status.value}
            if transitioned:
                await stream.publish("run_end", {"status": "stopped"})
            return {"status": AgentRunStatus.STOPPED.value}
        from app.services.agent_run_errors import friendly_lock_busy_error

        lock_busy_msg = friendly_lock_busy_error(locale=payload.get("locale"))
        failed, transitioned = await _transition_active_run(
            current,
            AgentRunStatus.FAILED,
            allowed_statuses=(AgentRunStatus.RUNNING,),
            error_code="lock_busy",
            error_message=lock_busy_msg,
            error_detail="Another run is active for this conversation",
        )
        if failed is None:
            raise LookupError("run not found")
        if not transitioned:
            return {"status": failed.status.value}
        await stream.publish(
            "error",
            {"code": "lock_busy", "msg": lock_busy_msg},
        )
        await stream.publish("run_end", {"status": "failed"})
        return {"status": AgentRunStatus.FAILED.value}
    lease_stop = asyncio.Event()
    execution_task = asyncio.current_task()
    run_generation = getattr(run, "worker_generation", 0)
    # Marked before this worker performs a terminal transition. The fence must
    # not cancel the finalization that is publishing its own run_end.
    terminal_finalization_owned = False

    async def generation_fence() -> None:
        while not lease_stop.is_set():
            try:
                await asyncio.wait_for(
                    lease_stop.wait(), timeout=GENERATION_FENCE_POLL_SECONDS
                )
                return
            except asyncio.TimeoutError:
                pass
            try:
                current = await agent_run_store.get_run(run.id)
                if (
                    current is None
                    or getattr(current, "worker_generation", run_generation)
                    != run_generation
                ):
                    if execution_task is not None and not execution_task.done():
                        execution_task.cancel()
                    return
                if current.status in {
                    AgentRunStatus.COMPLETED,
                    AgentRunStatus.STOPPED,
                    AgentRunStatus.FAILED,
                    AgentRunStatus.INTERRUPTED,
                }:
                    # A superseded worker was canceled above. The current
                    # generation may be publishing run_end right now, so only
                    # an externally set terminal state cancels execution.
                    if not terminal_finalization_owned:
                        if execution_task is not None and not execution_task.done():
                            execution_task.cancel()
                    return
            except Exception:
                logger.warning(
                    "Failed to verify AgentRun %s generation fence",
                    run.id,
                    exc_info=True,
                )

    heartbeat_task = asyncio.create_task(
        agent_run_store.heartbeat_run_lock(run.id, conversation.id, lease_stop)
    )
    generation_fence_task = asyncio.create_task(generation_fence())

    event_queue: asyncio.Queue[tuple[str, dict[str, Any]] | None] = asyncio.Queue()
    publisher_task: asyncio.Task[None] | None = None
    canonical_message_id: UUID | None = None
    deferred_resume_run: AgentRun | None = None
    deferred_bot_waiting_detail: str | None = None
    sandbox_session_id: str | None = None
    sandbox_round_id: str | None = None
    checkpoint_attempted = False

    collector = MicroBatchingCollector(
        event_queue=event_queue,
        stream=stream,
        run=run,
        canonical_message_id=canonical_message_id,
    )
    from app.services.agent_run_snapshot import register_projection_reader

    async def read_projection(target_run_id: UUID) -> dict[str, Any] | None:
        return await collector.snapshot() if target_run_id == run.id else None

    register_projection_reader(read_projection)

    async def publish_queued_events() -> None:
        await collector.run_loop()

    async def flush_queued_events() -> None:
        if publisher_task is not None:
            await event_queue.join()
            await collector.flush()

    async def finish_sandbox_round() -> None:
        nonlocal checkpoint_attempted
        if sandbox_session_id and sandbox_round_id and not checkpoint_attempted:
            # A failed save is not retried by the failure handler: it must not
            # turn a checkpoint error into a successful terminal outcome.
            checkpoint_attempted = True
            await sandbox_gateway.finish_round(sandbox_session_id, sandbox_round_id)

    loop: AgentLoop | None = None
    loop_context: AgentLoopContext | None = None
    canonical: Message | None = None
    round_state: dict[str, Any] = {
        "canonical": None,
        "baseline": {
            "input_tokens": 0,
            "output_tokens": 0,
            "cache_read_tokens": 0,
            "cache_creation_tokens": 0,
            "total_input_tokens": 0,
            "duration_ms": 0,
            "is_first_round": True,
        },
    }
    # Identity fields a durable pause copies into its resume payload. A steer
    # replaces them so the resumed worker rebuilds the active user message and
    # round instead of the run's original input.
    resume_identity: dict[str, Any] = {
        "user_message_id": payload.get("user_message_id"),
        "round_id": payload.get("round_id"),
        "message": payload.get("message"),
        "history_before_message_created_at": payload.get(
            "history_before_message_created_at"
        ),
        "include_current_user_message": payload.get(
            "include_current_user_message", True
        ),
        "exclude_message_ids": list(payload.get("exclude_message_ids") or []),
    }
    persisted_dependency_metrics = 0

    async def _persist_dependency_metrics() -> None:
        nonlocal persisted_dependency_metrics
        if loop is None:
            return
        metrics = loop.result.dependency_metrics
        pending = metrics[persisted_dependency_metrics:]
        await record_dependency_metrics(
            run.id,
            pending,
            truncated=loop.result.dependency_metrics_truncated,
        )
        persisted_dependency_metrics = len(metrics)

    try:
        # A resumed run reuses its canonical assistant row: restore that row's
        # projection before publishing anything, so the first post-resume save
        # never replaces the pre-pause content with a fragment. It stays inside
        # the protected lifecycle so a cancellation here still stops the
        # heartbeat and releases the run lock.
        if getattr(run, "canonical_message_id", None):
            await collector.restore_round(run.canonical_message_id)
        # The queued claim above owns RUNNING before publication. Keep this
        # inside the protected lifecycle so stream errors still release locks.
        await stream.publish("run_start", {"status": "running", "run_id": str(run.id)})

        await sync_bot_activity_progress(
            run.id,
            status=BotActivityStatus.RUNNING,
            progress_summary=t("bot_activity_progress_running", lang=worker_locale),
        )
        approval_marker = payload.get("resume_tool_approval")
        if isinstance(approval_marker, dict):
            stop_requested = (
                run.status == AgentRunStatus.STOPPING
                or await agent_run_store.has_pending_inputs(
                    run.id, kind=AgentRunInputKind.STOP
                )
            )
            if stop_requested:
                from app.models.tool_approval import ToolExecutionCancelReason
                from app.services import tool_approvals

                try:
                    execution_id = UUID(str(approval_marker["execution_id"]))
                    await tool_approvals.cancel_execution(
                        execution_id,
                        reason=ToolExecutionCancelReason.RUN_STOPPED,
                    )
                except Exception:
                    logger.warning(
                        "Failed to cancel approved execution for stopped run %s",
                        run.id,
                        exc_info=True,
                    )
                await agent_run_store.drop_pending_inputs(run.id)
                terminal_finalization_owned = True
                stopped, transitioned = await _transition_active_run(
                    run,
                    AgentRunStatus.STOPPED,
                    allowed_statuses=(
                        AgentRunStatus.RUNNING,
                        AgentRunStatus.STOPPING,
                    ),
                )
                if stopped is None:
                    raise LookupError("run not found")
                if transitioned:
                    await stream.publish(
                        "run_end",
                        {
                            "status": "stopped",
                            "message_id": str(
                                stopped.canonical_message_id
                                or run.canonical_message_id
                                or ""
                            ),
                        },
                    )
                return {"status": stopped.status.value}

            updated_payload = await _execute_approved_pending_tool(
                payload,
                run=run,
                agent=agent,
                conversation=conversation,
            )
            if updated_payload is None:
                current = await agent_run_store.get_run(run.id)
                if current is None:
                    raise LookupError("run not found")
                if current.status == AgentRunStatus.STOPPING:
                    await agent_run_store.drop_pending_inputs(run.id)
                    terminal_finalization_owned = True
                    current, transitioned = await _transition_active_run(
                        current,
                        AgentRunStatus.STOPPED,
                        allowed_statuses=(
                            AgentRunStatus.RUNNING,
                            AgentRunStatus.STOPPING,
                        ),
                    )
                    if current is not None and transitioned:
                        await stream.publish("run_end", {"status": "stopped"})
                    if current is None:
                        raise LookupError("run not found")
                return {"status": current.status.value}
            payload = updated_payload
            resume_tool_result = payload.pop("resume_tool_result", None)
        loop_context, user_msg, loop = await _rebuild_context(
            payload,
            agent=agent,
            conversation=conversation,
            event_queue=event_queue,
        )
        resumed_metrics = payload.pop("resume_dependency_metrics", None)
        if isinstance(resumed_metrics, list):
            loop.result.dependency_metrics.extend(
                metric for metric in resumed_metrics if isinstance(metric, dict)
            )
        sandbox_session_id = getattr(loop_context, "sandbox_session_id", None)
        if sandbox_session_id:
            sandbox_round_id = (
                f"{run.id}:{run.active_round_id or loop_context.round_id}:{uuid4()}"
            )
            deadline_seconds = loop_context.deadline_seconds
            if deadline_seconds is None:
                deadline_seconds = loop_context.global_timeout
            await sandbox_gateway.begin_round(
                sandbox_session_id,
                sandbox_round_id,
                ttl_seconds=deadline_seconds
                + settings.SANDBOX_CHECKPOINT_TIMEOUT_SECONDS,
            )
            await _sync_agent_skill_packages(sandbox_session_id, agent)
        if run.canonical_message_id:
            canonical = await Message.get_or_none(id=run.canonical_message_id)
        else:
            canonical = None
        if canonical is None:
            canonical = await _create_placeholder(conversation, user_msg, run)
            run.canonical_message_id = canonical.id
            await run.save(update_fields=["canonical_message_id"])
        canonical_message_id = canonical.id
        if collector.canonical_message_id != canonical.id:
            await collector.restore_round(canonical.id)
        round_state["canonical"] = canonical
        publisher_task = asyncio.create_task(publish_queued_events())
        if isinstance(resume_tool_result, dict):
            published = await stream.publish(
                "tool_result",
                resume_tool_result,
                round_id=run.active_round_id,
                message_id=canonical.id,
            )
            await collector.observe_external_event(
                "tool_result",
                resume_tool_result,
                int(getattr(published, "sequence", 0) or 0),
            )
        rag_contexts = payload.get("rag_contexts")
        if rag_contexts is None:
            rag_contexts = user_msg.rag_context
        if agent.rag_mode == RAGMode.AUTO and rag_contexts is not None:
            published = await stream.publish("rag_start", {})
            await collector.observe_external_event(
                "rag_start", {}, int(getattr(published, "sequence", 0) or 0)
            )
            rag_payload = {
                "contexts": rag_contexts,
                "query": user_msg.content,
            }
            published = await stream.publish(
                "rag_context",
                rag_payload,
            )
            await collector.observe_external_event(
                "rag_context",
                rag_payload,
                int(getattr(published, "sequence", 0) or 0),
            )
        if run.message_started_at is None:
            run.message_started_at = now_utc()
            await run.save(update_fields=["message_started_at"])
        agent_run_store.record_observability_progress(
            run.id,
            message_started_at=run.message_started_at,
        )
        published = await stream.publish(
            "message_start",
            {
                "conversation_id": str(conversation.id),
                "message_id": str(canonical.id),
                "user_message_id": str(user_msg.id),
                **(payload.get("message_start") or {}),
            },
            round_id=run.active_round_id,
            message_id=canonical.id,
        )
        await collector.observe_external_event(
            "message_start", {}, int(getattr(published, "sequence", 0) or 0)
        )

        # Close the terminal race: consume inputs accepted before we flip to
        # ``completing``; inputs enqueued after terminal start a new run.
        async def _consume_inputs():

            collected = []
            while run.status in (
                AgentRunStatus.RUNNING,
                AgentRunStatus.STOPPING,
                AgentRunStatus.COMPLETING,
            ):
                item = await agent_run_store.consume_next_input(run.id)
                if item is None:
                    break
                collected.append(item)
            return collected

        async def _begin_input_round(
            items: list[Any],
            *,
            content: str,
            reasoning: str,
            round_index: int,
            created_message_count: int,
        ) -> None:
            nonlocal canonical, canonical_message_id

            def _input_kind_str(entry: Any) -> str:
                kind = getattr(entry, "kind", None)
                return (
                    str(kind.value)
                    if kind is not None and hasattr(kind, "value")
                    else str(kind or "steer")
                )

            input_items = [
                entry
                for entry in items
                if _input_kind_str(entry) in ("steer", "follow_up")
            ]
            if not input_items:
                current_canonical = round_state["canonical"] or canonical
                for entry in items:
                    await stream.publish(
                        "input_accepted",
                        {
                            "kind": _input_kind_str(entry),
                            "content": getattr(entry, "content", "") or "",
                            "sequence": getattr(entry, "sequence", 0),
                        },
                        round_id=getattr(current_canonical, "round_id", None)
                        or run.active_round_id,
                        message_id=getattr(current_canonical, "id", None)
                        or canonical_message_id,
                    )
                return

            await flush_queued_events()

            prev_canonical = round_state["canonical"] or canonical
            baseline = round_state["baseline"]
            assert prev_canonical is not None
            assert loop is not None and loop_context is not None

            live_result = loop.result
            usage_delta = _compute_usage_delta(live_result, baseline)
            duration_delta = max(
                0,
                int(getattr(live_result, "duration_ms", 0) or 0)
                - int(baseline.get("duration_ms", 0) or 0),
            )
            first_token_ms = (
                getattr(live_result, "first_token_ms", None)
                if baseline.get("is_first_round", True)
                else None
            )
            prev_status = (
                MessageRoundStatus.COMPLETED if content else MessageRoundStatus.STEERED
            )
            await _finalize_round(
                prev_canonical,
                conversation=conversation,
                agent=agent,
                stream=stream,
                content=content,
                reasoning=reasoning,
                status=prev_status,
                usage_delta=usage_delta,
                duration_ms=duration_delta,
                first_token_ms=first_token_ms,
                round_index=round_index,
                model_used=loop_context.model_used,
                created_message_count=created_message_count,
                is_output_truncated=False,
                title_source=user_msg.content,
                publish_envelope=True,
            )

            combined_parts = [
                part
                for entry in input_items
                if (part := (getattr(entry, "content", None) or ""))
            ]
            combined_content = "\n\n".join(combined_parts)
            last_item = input_items[-1]
            accepted_kind = _input_kind_str(last_item)
            accepted_sequence = getattr(last_item, "sequence", 0)
            accepted_request_id = getattr(last_item, "request_id", None)
            accepted_request_ids = [
                request_id
                for entry in input_items
                if (request_id := getattr(entry, "request_id", None))
            ]

            new_round_id = uuid4()
            previous_round_id = run.active_round_id
            previous_canonical_id = run.canonical_message_id
            try:
                # A steer becomes visible only once its assistant row exists:
                # commit the user row, the placeholder and the run pointers as
                # one transition so a partial write cannot leave an active
                # user message without the round that answers it.
                async with in_transaction() as conn:
                    new_user = await Message.create(
                        conversation=conversation,
                        role=MessageRole.USER,
                        content=combined_content,
                        branch_parent_id=prev_canonical.id,
                        round_id=new_round_id,
                        round_index=0,
                        round_role=MessageRoundRole.USER_INPUT,
                        is_round_canonical=True,
                        is_active=True,
                        agent_run_id=run.id,
                        using_db=conn,
                    )
                    new_canonical = await _create_placeholder(
                        conversation,
                        new_user,
                        run,
                        round_id=new_round_id,
                        using_db=conn,
                    )
                    run.active_round_id = new_round_id
                    run.canonical_message_id = new_canonical.id
                    await run.save(
                        using_db=conn,
                        update_fields=["active_round_id", "canonical_message_id"],
                    )
            except Exception as persist_err:
                # The previous round stays the run's finalized owner; only the
                # run itself records the transition failure.
                run.active_round_id = previous_round_id
                run.canonical_message_id = previous_canonical_id
                logger.error(
                    "Failed to persist input round messages for run %s: %s",
                    run.id,
                    persist_err,
                    exc_info=True,
                )
                raise

            round_state["canonical"] = new_canonical
            canonical = new_canonical
            canonical_message_id = new_canonical.id

            loop_context.round_id = new_round_id
            loop_context.protected_round_id = new_round_id
            loop_context.current_user_message_id = new_user.id
            loop_context.user_message = combined_content
            loop_context.working_history_override = None
            loop_context.history_before_message_created_at = None
            loop_context.include_current_user_message = True
            loop_context.current_images = None
            loop_context.exclude_message_ids = [new_canonical.id]

            resume_identity.update(
                user_message_id=str(new_user.id),
                round_id=str(new_round_id),
                message=combined_content,
                history_before_message_created_at=None,
                include_current_user_message=True,
                exclude_message_ids=[str(new_canonical.id)],
            )
            # Retrieval and start metadata describe the run's original input;
            # the steered message has neither, so a later resume must not
            # replay them onto the new round.
            payload.pop("rag_contexts", None)
            payload.pop("message_start", None)

            from app.models.user import User
            from app.services.audit_log import AuditLogService

            run_user = await User.get_or_none(id=conversation.user_id)
            for created_msg, role_label in (
                (new_user, "user_input"),
                (new_canonical, "assistant_final"),
            ):
                after_snapshot = AuditLogService.snapshot(created_msg, "message")
                changes = AuditLogService.build_changes({}, after_snapshot)
                await AuditLogService.log(
                    user=run_user,
                    action="create_message",
                    resource_type="message",
                    resource_id=created_msg.id,
                    resource_name=str(created_msg.id),
                    operation="create",
                    status="success",
                    changes=changes,
                    metadata={
                        "run_id": str(run.id),
                        "conversation_id": str(conversation.id),
                        "round_id": str(new_round_id),
                        "round_role": role_label,
                        "sequence": accepted_sequence,
                    },
                )

            created_at_iso = (
                new_user.created_at.isoformat()
                if getattr(new_user, "created_at", None) is not None
                else now_utc().isoformat()
            )
            accepted_payload: dict[str, Any] = {
                "kind": accepted_kind,
                "content": combined_content,
                "sequence": accepted_sequence,
                "user_message_id": str(new_user.id),
                "message_id": str(new_canonical.id),
                "created_at": created_at_iso,
            }
            if accepted_request_id is not None:
                accepted_payload["request_id"] = accepted_request_id
            if accepted_request_ids:
                accepted_payload["request_ids"] = accepted_request_ids

            await stream.publish(
                "input_accepted",
                accepted_payload,
                round_id=new_round_id,
                message_id=new_canonical.id,
            )
            start_event = await stream.publish(
                "message_start",
                {
                    "conversation_id": str(conversation.id),
                    "message_id": str(new_canonical.id),
                    "user_message_id": str(new_user.id),
                },
                round_id=new_round_id,
                message_id=new_canonical.id,
            )
            await collector.begin_round(
                new_canonical.id,
                int(getattr(start_event, "sequence", 0) or 0),
            )

            round_state["baseline"] = {
                "input_tokens": int(
                    getattr(live_result, "aggregate_input_tokens", 0) or 0
                ),
                "output_tokens": int(
                    getattr(live_result, "aggregate_output_tokens", 0) or 0
                ),
                "cache_read_tokens": int(
                    getattr(live_result, "aggregate_cache_read_tokens", 0) or 0
                ),
                "cache_creation_tokens": int(
                    getattr(live_result, "aggregate_cache_creation_tokens", 0) or 0
                ),
                "total_input_tokens": int(
                    getattr(live_result, "aggregate_total_input_tokens", 0) or 0
                ),
                "duration_ms": int(getattr(live_result, "duration_ms", 0) or 0),
                "is_first_round": False,
            }

        async def _stop_requested() -> bool:
            if run.status == AgentRunStatus.STOPPING:
                return True
            from app.models.agent_run import AgentRunInputKind

            return await agent_run_store.has_pending_inputs(
                run.id, kind=AgentRunInputKind.STOP
            )

        loop_context.consume_inputs = _consume_inputs
        loop_context.begin_input_round = _begin_input_round
        loop_context.stop_requested = _stop_requested
        loop_context.is_disconnected = _stop_requested
        pending_interaction: dict[str, Any] | None = None

        async def _pause_for_user(**interaction: Any) -> None:
            nonlocal pending_interaction
            resume_payload = dict(payload)
            # Rebuild the paused round from the active user message and round
            # after a steer, so resumed tool traces stay attached to it. The
            # initial-round values survive untouched until a steer lands.
            resume_payload.update(resume_identity)
            remaining_calls = interaction.get("remaining_tool_calls") or []
            if remaining_calls:
                serialized: list[dict[str, Any]] = []
                for call in remaining_calls:
                    entry: dict[str, Any] = {
                        "id": call.id,
                        "type": "function",
                        "function": {
                            "name": call.function.name,
                            "arguments": call.function.arguments
                            if isinstance(call.function.arguments, str)
                            else json.dumps(call.function.arguments),
                        },
                    }
                    for field in ("provider_id", "thought_signature"):
                        value = getattr(call, field, None)
                        if value is not None:
                            entry[field] = value
                    serialized.append(entry)
                resume_payload["pending_tool_calls_cipher"] = encrypt_tool_secret(
                    json.dumps(serialized)
                )
            else:
                resume_payload.pop("pending_tool_calls_cipher", None)
            # The current round's protocol entries are held in the in-memory
            # history override until the model turn completes. Carry them
            # across the durable pause so the resumed provider sees the
            # original ask_user call before its answer result.
            resume_payload["history_override"] = list(
                loop_context.working_history_override or []
            )
            resume_payload["first_round_index"] = int(interaction["round_index"]) + 1
            resume_payload["created_message_count"] = int(
                interaction.get(
                    "created_message_count", loop_context.created_message_count
                )
            )
            resume_payload["iteration_offset"] = int(interaction["iteration_index"])
            resume_payload["output_truncated"] = bool(
                interaction.get("output_truncated", False)
            )
            discovery = getattr(loop_context, "tool_discovery", None)
            if discovery is not None:
                resume_payload["discovered_tools"] = discovery.loaded_names
            else:
                resume_payload.pop("discovered_tools", None)
            resume_tool_visible_names = interaction.get("resume_tool_visible_names")
            if remaining_calls and isinstance(resume_tool_visible_names, list):
                resume_payload["pending_tool_visible_names"] = resume_tool_visible_names
            else:
                resume_payload.pop("pending_tool_visible_names", None)
            resume_payload["pending_tool_display_name"] = str(
                interaction.get("display_name") or interaction["tool_name"]
            )
            # Park only once the stable workspace has been checkpointed. The
            # pause hook runs before AgentLoop has returned to this boundary.
            pending_interaction = {
                "tool_call_id": str(interaction["tool_call_id"]),
                "tool_name": str(interaction["tool_name"]),
                "tool_input": interaction["arguments"],
                "round_id": interaction["round_id"],
                "round_index": int(interaction["round_index"]),
                "iteration_index": int(interaction["iteration_index"]),
                "worker_payload": resume_payload,
            }

        loop_context.pause_for_user = _pause_for_user

        async for _chunk in loop.run():
            pass
        await finish_sandbox_round()
        result = loop.result
        await _persist_dependency_metrics()
        if run.first_token_ms is None and result.first_token_ms is not None:
            run.first_token_ms = result.first_token_ms
            await run.save(update_fields=["first_token_ms"])
        agent_run_store.record_observability_progress(
            run.id,
            first_token_ms=run.first_token_ms,
        )
        if result.waiting_for_user:
            if pending_interaction is None:
                raise RuntimeError("AgentRun is waiting without a pending tool call")
            await agent_run_store.park_run_waiting(run, **pending_interaction)
            # The tool-call event is queued by AgentLoop after the pause hook;
            # drain it before publishing the waiting status so replay order is
            # tool_call -> run_status.
            await flush_queued_events()
            pending_tool_call_id = run.pending_tool_call_id
            # Close the approval/park race: a decision may already have been
            # recorded while this run was still RUNNING, so the decision
            # scheduler saw no WAITING row. Re-check now that the pending call
            # is durable and queue the correct resume before returning.
            deferred_resume_run = (
                await agent_run_store.queue_agent_run_resume_if_approval_terminal(
                    run.id
                )
            )
            current = await agent_run_store.get_run(run.id)
            if deferred_resume_run is None and (
                current is not None and current.status != AgentRunStatus.WAITING
            ):
                # The decision scheduler won the race and already queued the
                # run. Do not emit a false WAITING status; the resumed worker
                # publishes run_start.
                return {
                    "status": current.status.value,
                    "tool_call_id": pending_tool_call_id,
                }
            if deferred_resume_run is not None:
                # Dispatch after the per-conversation lock is released in the
                # finally block; dispatching while this worker still owns the
                # lock would make the resumed task fail as lock_busy.
                return {
                    "status": AgentRunStatus.QUEUED.value,
                    "tool_call_id": pending_tool_call_id,
                }
            await stream.publish(
                "run_status",
                {
                    "status": AgentRunStatus.WAITING.value,
                    "pending_tool_call_id": pending_tool_call_id,
                    "pending_tool_name": run.pending_tool_name,
                    "pending_tool_input": run.pending_tool_input,
                },
                round_id=run.active_round_id,
                message_id=run.canonical_message_id,
            )
            is_ask_user_wait = str(run.pending_tool_name or "") == "ask_user"
            pending_label = (
                t("bot_activity_waiting_user_input", lang=worker_locale)
                if is_ask_user_wait or not run.pending_tool_name
                else run.pending_tool_name
            )
            waiting_detail = (
                t("bot_activity_mediating_question", lang=worker_locale)
                if is_ask_user_wait
                else t(
                    "bot_activity_waiting_detail",
                    lang=worker_locale,
                    tool_name=pending_label,
                )
            )
            if is_ask_user_wait:
                deferred_bot_waiting_detail = waiting_detail
            else:
                await sync_bot_activity_waiting(
                    run.id,
                    is_approval=bool(run.pending_tool_name),
                    detail=waiting_detail,
                )
            return {
                "status": AgentRunStatus.WAITING.value,
                "tool_call_id": pending_tool_call_id,
            }

        if result.deadline_exceeded:
            await agent_run_store.drop_pending_inputs(run.id)
            await flush_queued_events()
            active_canonical = round_state["canonical"] or canonical
            await _finalize_stopped(active_canonical, result, stream)
            terminal_finalization_owned = True
            stopped, transitioned = await _transition_active_run(
                run,
                AgentRunStatus.STOPPED,
                allowed_statuses=(AgentRunStatus.RUNNING, AgentRunStatus.STOPPING),
            )
            if stopped is None:
                raise LookupError("run not found")
            if stopped.status == AgentRunStatus.STOPPED and transitioned:
                await stream.publish(
                    "run_end", {"status": "stopped", "reason": "deadline_exceeded"}
                )
                await sync_bot_activity_terminal(
                    run.id,
                    status=BotActivityStatus.FAILED,
                    error_message=t("bot_activity_timeout", lang=worker_locale),
                )
            return {
                "status": stopped.status.value,
                "reason": "deadline_exceeded",
            }

        if result.manually_stopped:
            await agent_run_store.drop_pending_inputs(run.id)
            await flush_queued_events()
            active_canonical = round_state["canonical"] or canonical
            await _finalize_stopped(active_canonical, result, stream)
            terminal_finalization_owned = True
            stopped, transitioned = await _transition_active_run(
                run,
                AgentRunStatus.STOPPED,
                allowed_statuses=(AgentRunStatus.RUNNING, AgentRunStatus.STOPPING),
            )
            if stopped is None:
                raise LookupError("run not found")
            if stopped.status == AgentRunStatus.STOPPED and transitioned:
                await stream.publish(
                    "run_end",
                    {"status": "stopped", "message_id": str(active_canonical.id)},
                )
                await sync_bot_activity_terminal(
                    run.id,
                    status=BotActivityStatus.CANCELLED,
                )
            return {
                "status": stopped.status.value,
                "message_id": str(active_canonical.id),
            }

        # Atomically claim completion so a concurrent stop cannot be
        # overwritten by the finalization path.
        completing, claimed = await _transition_active_run(
            run,
            AgentRunStatus.COMPLETING,
            allowed_statuses=(AgentRunStatus.RUNNING,),
        )
        if not claimed:
            current = completing
            if current is None:
                raise LookupError("run not found")
            if current.status == AgentRunStatus.STOPPING:
                await agent_run_store.drop_pending_inputs(run.id)
                await flush_queued_events()
                active_canonical = round_state["canonical"] or canonical
                await _finalize_stopped(active_canonical, result, stream)
                terminal_finalization_owned = True
                stopped, stopped_claimed = await _transition_active_run(
                    current,
                    AgentRunStatus.STOPPED,
                    allowed_statuses=(AgentRunStatus.RUNNING, AgentRunStatus.STOPPING),
                )
                if stopped is None:
                    raise LookupError("run not found")
                if stopped.status == AgentRunStatus.STOPPED and stopped_claimed:
                    await stream.publish(
                        "run_end",
                        {"status": "stopped", "message_id": str(active_canonical.id)},
                    )
                return {
                    "status": stopped.status.value,
                    "message_id": str(active_canonical.id),
                }
            return {"status": current.status.value}

        await agent_run_store.drop_pending_inputs(run.id)
        await flush_queued_events()
        active_canonical = round_state["canonical"] or canonical
        await _finalize_completed(
            active_canonical,
            result,
            conversation,
            agent,
            stream,
            user_message=user_msg,
            model_used=loop_context.model_used,
            locale=payload.get("locale"),
            usage_baseline=round_state["baseline"],
        )
        if payload.get("document_task_id"):
            from app.services.document_agent import store_document_task_result

            await store_document_task_result(payload, active_canonical.id)
        terminal_finalization_owned = True
        completed, completed_claimed = await _transition_active_run(
            run,
            AgentRunStatus.COMPLETED,
            allowed_statuses=(AgentRunStatus.COMPLETING,),
            # Truncation is not a failure, but it must not look like a clean
            # completion in the run list / inspector.
            error_code="output_truncated"
            if getattr(result, "output_truncated", False)
            else None,
        )
        if completed is None:
            raise LookupError("run not found")
        if not completed_claimed:
            return {
                "status": completed.status.value,
                "message_id": str(active_canonical.id),
            }
        await stream.publish(
            "run_end", {"status": "completed", "message_id": str(active_canonical.id)}
        )
        await sync_bot_activity_terminal(
            run.id,
            status=BotActivityStatus.COMPLETED,
            result_summary=getattr(active_canonical, "content", None) or None,
        )
        try:
            from app.tasks.memory import schedule_background_memory_extraction

            await schedule_background_memory_extraction(
                conversation_id=conversation.id,
                agent_id=agent.id,
                user_id=run.user_id,
            )
        except Exception:
            logger.warning(
                "Failed to schedule background memory extraction for conversation %s",
                conversation.id,
                exc_info=True,
            )
        return {
            "status": AgentRunStatus.COMPLETED.value,
            "message_id": str(active_canonical.id),
        }
    except Exception as exc:
        await _persist_dependency_metrics()
        try:
            await finish_sandbox_round()
        except Exception:
            # Preserve the execution error when both execution and saving fail.
            logger.exception("Failed to checkpoint sandbox for agent run %s", run.id)
        await flush_queued_events()
        logger.exception("Agent run %s failed", run.id)
        from app.services.agent_run_errors import classify_and_format_agent_error

        error_code, error_message, error_detail = classify_and_format_agent_error(
            exc, locale=payload.get("locale")
        )
        terminal_finalization_owned = True
        failed, transitioned = await _transition_active_run(
            run,
            AgentRunStatus.FAILED,
            allowed_statuses=(
                AgentRunStatus.RUNNING,
                AgentRunStatus.STOPPING,
                AgentRunStatus.COMPLETING,
            ),
            error_code=error_code,
            error_message=error_message,
            error_detail=error_detail,
        )
        if failed is None:
            raise LookupError("run not found") from exc
        if not transitioned:
            return {"status": failed.status.value, "error": error_message}
        try:
            failed_canonical = await _failure_canonical_message(
                run=run,
                payload=payload,
                conversation=conversation,
                canonical=round_state["canonical"] or canonical,
            )
            if failed_canonical is not None:
                await _finalize_failed(
                    failed_canonical,
                    result=loop.result if loop is not None else None,
                    model_used=(
                        loop_context.model_used if loop_context is not None else None
                    ),
                    error_message=error_message,
                    usage_baseline=round_state["baseline"],
                )
        except Exception:
            # Error persistence is best-effort: the live client must still
            # receive the failed run outcome.
            logger.exception("Failed to persist error state for agent run %s", run.id)
        await stream.publish(
            "error",
            {"code": "run_failed", "msg": error_message},
            round_id=run.active_round_id,
            message_id=run.canonical_message_id,
        )
        await stream.publish(
            "run_end",
            {"status": "failed", "message_id": str(run.canonical_message_id or "")},
        )
        await sync_bot_activity_terminal(
            run.id,
            status=BotActivityStatus.FAILED,
            error_message=error_message,
        )
        return {"status": AgentRunStatus.FAILED.value, "error": error_message}
    finally:
        lease_stop.set()
        try:
            await heartbeat_task
        finally:
            generation_fence_task.cancel()
            try:
                await generation_fence_task
            except asyncio.CancelledError:
                pass
            try:
                if publisher_task is not None:
                    await event_queue.put(None)
                    await publisher_task
            finally:
                await agent_run_store.release_run_lock(run.id, conversation.id)
                if deferred_bot_waiting_detail is not None:
                    await sync_bot_activity_waiting(
                        run.id, is_approval=False, detail=deferred_bot_waiting_detail
                    )
                if deferred_resume_run is not None:
                    try:
                        payload = deferred_resume_run.worker_payload
                        if not isinstance(payload, dict):
                            raise RuntimeError("run resume payload is missing")
                        from app.services.agent_submission import dispatch_run

                        await dispatch_run(payload, deferred_resume_run)
                    except Exception as exc:
                        from app.services.agent_run_errors import (
                            build_error_detail,
                            friendly_enqueue_error,
                        )

                        logger.exception(
                            "Failed to dispatch post-park approval resume for run %s",
                            run.id,
                        )
                        resume_locale = (
                            payload.get("locale") if isinstance(payload, dict) else None
                        )
                        await agent_run_store.transition_run_if_status(
                            deferred_resume_run,
                            AgentRunStatus.QUEUED,
                            AgentRunStatus.FAILED,
                            error_code="enqueue_failed",
                            error_message=friendly_enqueue_error(locale=resume_locale),
                            error_detail=build_error_detail(exc),
                        )


async def _create_placeholder(
    conversation: Conversation,
    user_msg: Message,
    run: AgentRun,
    *,
    round_id: UUID | None = None,
    using_db: Any = None,
) -> Message:
    return await Message.create(
        conversation=conversation,
        role=MessageRole.ASSISTANT,
        content="",
        branch_parent_id=user_msg.id,
        round_id=round_id or run.active_round_id or user_msg.round_id,
        round_index=0,
        round_role=MessageRoundRole.ASSISTANT_FINAL,
        is_round_canonical=True,
        agent_run_id=run.id,
        using_db=using_db,
    )


def _compute_usage_delta(
    result: Any,
    baseline: dict[str, Any] | None = None,
) -> dict[str, int]:
    base = baseline or {}
    return {
        "input_tokens": max(
            0,
            int(getattr(result, "aggregate_input_tokens", 0) or 0)
            - int(base.get("input_tokens", 0) or 0),
        ),
        "output_tokens": max(
            0,
            int(getattr(result, "aggregate_output_tokens", 0) or 0)
            - int(base.get("output_tokens", 0) or 0),
        ),
        "cache_read_tokens": max(
            0,
            int(getattr(result, "aggregate_cache_read_tokens", 0) or 0)
            - int(base.get("cache_read_tokens", 0) or 0),
        ),
        "cache_creation_tokens": max(
            0,
            int(getattr(result, "aggregate_cache_creation_tokens", 0) or 0)
            - int(base.get("cache_creation_tokens", 0) or 0),
        ),
        "total_input_tokens": max(
            0,
            int(getattr(result, "aggregate_total_input_tokens", 0) or 0)
            - int(base.get("total_input_tokens", 0) or 0),
        ),
    }


async def _finalize_round(
    canonical: Message,
    *,
    conversation: Conversation,
    agent: Agent,
    stream: AgentRunStream,
    content: str,
    reasoning: str | None,
    status: MessageRoundStatus,
    usage_delta: dict[str, int],
    duration_ms: int,
    first_token_ms: int | None,
    round_index: int,
    model_used: str | None,
    created_message_count: int,
    is_manually_stopped: bool = False,
    is_output_truncated: bool = False,
    title_source: str | None = None,
    publish_envelope: bool = False,
) -> None:
    from app.models.agent import Message as M
    from app.services.message_branching import (
        activate_conversation_branch,
        get_prefix_path_before,
    )

    input_tokens = usage_delta["input_tokens"]
    output_tokens = usage_delta["output_tokens"]
    cache_read_tokens = usage_delta["cache_read_tokens"]
    cache_creation_tokens = usage_delta["cache_creation_tokens"]
    total_input_tokens = usage_delta["total_input_tokens"]

    token_usage = {
        "prompt": input_tokens,
        "completion": output_tokens,
        "cache_read": cache_read_tokens,
        "cache_creation": cache_creation_tokens,
        "total_input": total_input_tokens,
    }
    canonical.content = content
    canonical.reasoning_content = reasoning or None  # type: ignore[assignment]
    canonical.model_used = model_used  # type: ignore[assignment]
    canonical.duration_ms = duration_ms
    canonical.first_token_ms = first_token_ms
    canonical.is_manually_stopped = is_manually_stopped
    canonical.is_output_truncated = is_output_truncated
    canonical.round_status = status
    canonical.round_index = round_index
    canonical.token_usage = token_usage
    await canonical.save()

    branch_parent = await M.get_or_none(id=canonical.branch_parent_id)
    if branch_parent is not None:
        branch_prefix = await get_prefix_path_before(branch_parent)
        branch_path = [*branch_prefix, branch_parent, canonical]
    else:
        branch_path = [canonical]
    await activate_conversation_branch(conversation.id, branch_path)

    msg_delta = max(created_message_count, 2)
    total_tokens = input_tokens + output_tokens
    title_update = {}
    if not conversation.title and title_source is not None:
        title_update["title"] = title_source[:50] + (
            "..." if len(title_source) > 50 else ""
        )
    await Conversation.filter(id=conversation.id).update(
        message_count=conversation.message_count + msg_delta,
        token_usage=conversation.token_usage + total_tokens,
        updated_at=now_utc(),
        **title_update,
    )
    await Agent.filter(id=agent.id).update(
        message_count=agent.message_count + msg_delta,
        total_tokens=agent.total_tokens + total_tokens,
    )
    conversation.message_count = conversation.message_count + msg_delta
    conversation.token_usage = conversation.token_usage + total_tokens
    if "title" in title_update:
        conversation.title = title_update["title"]
    agent.message_count = agent.message_count + msg_delta
    agent.total_tokens = agent.total_tokens + total_tokens
    usage = {
        "prompt_tokens": input_tokens,
        "completion_tokens": output_tokens,
        "total_tokens": total_tokens,
        "cache_read_tokens": cache_read_tokens,
        "cache_creation_tokens": cache_creation_tokens,
        "total_input_tokens": total_input_tokens,
    }
    if publish_envelope:
        await stream.publish(
            "message_end",
            {"usage": usage},
            round_id=canonical.round_id,
            message_id=canonical.id,
        )
    else:
        await stream.publish("message_end", {"usage": usage})


async def _finalize_completed(
    canonical: Message,
    result: AgentLoopResult,
    conversation: Conversation,
    agent: Agent,
    stream: AgentRunStream,
    *,
    user_message: Message,
    model_used: str | None,
    locale: str | None,
    usage_baseline: dict[str, Any] | None = None,
) -> None:
    from app.api.v1.endpoints.chat import (
        build_max_iterations_terminal_content,
        get_round_terminal_status,
    )
    from app.core.i18n import resolve_language

    effective_locale = await resolve_language(locale)
    terminal_content = (
        build_max_iterations_terminal_content(effective_locale)
        if result.max_iterations_reached
        else result.full_content or ""
    )
    round_status = get_round_terminal_status(
        completed=not result.max_iterations_reached,
        max_iterations_reached=result.max_iterations_reached,
    )
    usage_delta = _compute_usage_delta(result, usage_baseline)
    base_duration = int((usage_baseline or {}).get("duration_ms", 0) or 0)
    duration_ms = max(0, int(result.duration_ms or 0) - base_duration)
    first_token_ms = (
        result.first_token_ms
        if (usage_baseline or {}).get("is_first_round", True)
        else None
    )
    await _finalize_round(
        canonical,
        conversation=conversation,
        agent=agent,
        stream=stream,
        content=terminal_content,
        reasoning=result.full_reasoning,
        status=round_status,
        usage_delta=usage_delta,
        duration_ms=duration_ms,
        first_token_ms=first_token_ms,
        round_index=result.final_round_index,
        model_used=model_used,
        created_message_count=result.created_message_count,
        is_output_truncated=bool(getattr(result, "output_truncated", False)),
        title_source=user_message.content or "",
    )


async def _finalize_stopped(
    canonical: Message,
    result: AgentLoopResult,
    stream: AgentRunStream,
) -> None:
    canonical.content = result.full_content
    canonical.reasoning_content = result.full_reasoning or None  # type: ignore[assignment]
    canonical.is_manually_stopped = True
    canonical.is_output_truncated = False
    canonical.round_status = MessageRoundStatus.MANUALLY_STOPPED
    await canonical.save()
    await stream.publish("message_end", {"usage": {}})


async def _failure_canonical_message(
    *,
    run: AgentRun,
    payload: dict[str, Any],
    conversation: Conversation | None,
    canonical: Message | None,
) -> Message | None:
    """Resolve the assistant row that must carry a failed round.

    Failures can happen before the worker created the placeholder (context
    rebuild, model resolution, sandbox setup). The user message still exists,
    so create the placeholder then to keep the error visible after a reload.
    """
    if canonical is not None:
        return canonical
    if run.canonical_message_id:
        message = await Message.get_or_none(id=run.canonical_message_id)
        if message is not None:
            return message
    raw_user_message_id = payload.get("user_message_id")
    if not raw_user_message_id or conversation is None:
        return None
    try:
        user_message = await Message.get_or_none(id=UUID(str(raw_user_message_id)))
    except (TypeError, ValueError):
        return None
    if user_message is None:
        return None
    message = await _create_placeholder(conversation, user_message, run)
    run.canonical_message_id = message.id
    await run.save(update_fields=["canonical_message_id"])
    return message


async def _finalize_failed(
    canonical: Message,
    *,
    result: AgentLoopResult | None,
    model_used: str | None,
    error_message: str,
    usage_baseline: dict[str, Any] | None = None,
) -> None:
    """Persist terminal error state so the failure survives a reload.

    Partial text/reasoning produced before the failure stays visible. When the
    round produced nothing at all, the error text becomes the message body so
    the conversation still explains what happened.
    """
    from app.api.v1.endpoints.chat import round_has_persisted_trace

    if getattr(canonical, "round_status", None) in (
        MessageRoundStatus.COMPLETED,
        MessageRoundStatus.STEERED,
        MessageRoundStatus.MANUALLY_STOPPED,
        MessageRoundStatus.MAX_ITERATIONS_REACHED,
    ):
        # A raced terminal winner already owns the final state.
        return

    content = result.full_content if result is not None else ""
    reasoning = result.full_reasoning if result is not None else ""
    has_progress = bool(content or reasoning)
    if not has_progress and getattr(canonical, "round_id", None) is not None:
        has_progress = await round_has_persisted_trace(canonical)

    canonical.content = content if has_progress else (error_message or "")
    canonical.reasoning_content = reasoning or None  # type: ignore[assignment]
    if model_used:
        canonical.model_used = model_used  # type: ignore[assignment]
    if result is not None:
        base_duration = int((usage_baseline or {}).get("duration_ms", 0) or 0)
        duration_delta = max(0, int(result.duration_ms or 0) - base_duration)
        if duration_delta:
            canonical.duration_ms = duration_delta
        canonical.first_token_ms = (
            result.first_token_ms
            if (usage_baseline or {}).get("is_first_round", True)
            else None
        )
        canonical.round_index = result.final_round_index
        usage_delta = _compute_usage_delta(result, usage_baseline)
        if (
            usage_delta["input_tokens"]
            or usage_delta["output_tokens"]
            or usage_delta["total_input_tokens"]
        ):
            canonical.token_usage = {
                "prompt": usage_delta["input_tokens"],
                "completion": usage_delta["output_tokens"],
                "cache_read": usage_delta["cache_read_tokens"],
                "cache_creation": usage_delta["cache_creation_tokens"],
                "total_input": usage_delta["total_input_tokens"],
            }
    canonical.is_manually_stopped = False
    canonical.is_output_truncated = False
    canonical.round_status = MessageRoundStatus.ERROR
    await canonical.save()
