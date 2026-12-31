"""PostgreSQL-backed ordered AgentRun events with Redis wakeups."""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import AsyncIterator
from typing import Any
from uuid import UUID

from tortoise.transactions import in_transaction

from app.core.redis import get_redis
from app.core.timezone import now_utc
from app.models.agent_run import AgentRun, AgentRunStatus
from app.models.agent_run_event import AgentRunEvent
from app.services.agent_loop_events import AgentLoopEvent, EventSink

logger = logging.getLogger(__name__)

CHANNEL_PREFIX = "agent:run:{run_id}:events"
POLL_INTERVAL_SECONDS = 1.0
TERMINAL_EVENT_GRACE_SECONDS = 5.0
REPLAY_PAGE_SIZE = 256
SSE_HEARTBEAT_INTERVAL_SECONDS = 15.0
TERMINAL_EVENT_TYPES = {"run_end"}
BOT_HIDDEN_SSE_EVENT_TYPES: frozenset[str] = frozenset(
    {
        "reasoning_start",
        "reasoning_delta",
        "reasoning_end",
        "tool_call",
        "tool_result",
        "tool_progress",
    }
)
TERMINAL_STATUSES = {
    AgentRunStatus.COMPLETED,
    AgentRunStatus.STOPPED,
    AgentRunStatus.FAILED,
    AgentRunStatus.INTERRUPTED,
}


class RunEventBufferUnavailable(RuntimeError):
    """The requested event cursor belongs to another stream epoch."""


class StaleRunWorker(RuntimeError):
    """A worker generation was superseded before it could append an event."""


class AgentRunStream(EventSink):
    """Serialize events through the AgentRun row and persist each event first.

    ``worker_generation`` is set by the worker that claimed the run. Control
    publishers leave it unset and are serialized against the same row lock.
    Redis carries wakeups only. PostgreSQL is the cursor and replay source.
    """

    def __init__(self, run_id: UUID, worker_generation: int | None = None) -> None:
        super().__init__()
        self.run_id = run_id
        self.assign_run_id(run_id)
        self.worker_generation = worker_generation
        self._channel = CHANNEL_PREFIX.format(run_id=run_id)

    async def seed_sequence(self) -> None:
        """Retained for callers written against the previous Redis transport."""
        run = await AgentRun.get_or_none(id=self.run_id)
        if run is not None:
            self._sequence = run.stream_sequence

    async def publish(
        self,
        event_type: str,
        payload: dict[str, Any] | None = None,
        **envelope: Any,
    ) -> AgentLoopEvent:
        event = self.emit(event_type, payload, **envelope)
        self.events.pop()
        async with in_transaction() as conn:
            run = (
                await AgentRun.filter(id=self.run_id)
                .using_db(conn)
                .select_for_update()
                .first()
            )
            if run is None:
                raise LookupError(f"AgentRun {self.run_id} does not exist")
            if (
                self.worker_generation is not None
                and run.worker_generation != self.worker_generation
            ):
                raise StaleRunWorker(
                    f"AgentRun {self.run_id} worker generation was superseded"
                )
            if run.status in TERMINAL_STATUSES:
                matching_terminal = event_type == "error"
                if event_type == "run_end":
                    matching_terminal = (
                        payload is not None
                        and payload.get("status") == run.status.value
                    )
                if not matching_terminal:
                    raise StaleRunWorker(f"AgentRun {self.run_id} is already terminal")

            sequence = run.stream_sequence + 1
            event.sequence = sequence
            event_envelope = json.loads(
                json.dumps(event.envelope(), ensure_ascii=False, default=str)
            )
            event_envelope["stream_epoch"] = str(run.stream_epoch)
            run.stream_sequence = sequence
            run.updated_at = now_utc()
            await run.save(
                using_db=conn,
                update_fields=["stream_sequence", "updated_at"],
            )
            await AgentRunEvent.create(
                using_db=conn,
                run=run,
                sequence=sequence,
                stream_epoch=run.stream_epoch,
                event_type=event_type,
                envelope=event_envelope,
                payload=json.loads(
                    json.dumps(event.payload, ensure_ascii=False, default=str)
                ),
            )

        # Wake-up delivery may fail after the durable event commits. Readers
        # also poll PostgreSQL, so this cannot lose the event or its cursor.
        try:
            redis = await get_redis()
            await redis.publish(self._channel, str(sequence))
        except Exception:
            logger.debug(
                "AgentRun event wake-up failed for %s", self.run_id, exc_info=True
            )
        self._sequence = sequence
        return event

    async def get_all_events(self) -> list[dict[str, Any]]:
        rows = await AgentRunEvent.filter(run_id=self.run_id).order_by("sequence")
        return [self._serialize_event(row) for row in rows]

    async def get_events(
        self,
        from_sequence: int = 0,
        limit: int = 200,
        excluded_event_types: frozenset[str] | None = None,
    ) -> list[dict[str, Any]]:
        query = AgentRunEvent.filter(
            run_id=self.run_id,
            sequence__gt=from_sequence,
        )
        if excluded_event_types:
            query = query.exclude(event_type__in=tuple(excluded_event_types))
        rows = await query.order_by("sequence").limit(limit)
        return [self._serialize_event(row) for row in rows]

    async def subscribe(
        self,
        from_sequence: int = 0,
        known_sequence: int = 0,
        stream_epoch: UUID | str | None = None,
    ) -> AsyncIterator[dict[str, Any]]:
        run = await AgentRun.get_or_none(id=self.run_id)
        if run is None:
            return
        expected_epoch = str(run.stream_epoch)
        if known_sequence and stream_epoch is None:
            raise RunEventBufferUnavailable(
                "A known AgentRun cursor requires its stream epoch"
            )
        if stream_epoch is not None and str(stream_epoch) != expected_epoch:
            raise RunEventBufferUnavailable("AgentRun stream epoch changed")
        if known_sequence > run.stream_sequence:
            raise RunEventBufferUnavailable("Known AgentRun event is unavailable")

        pubsub = None
        listener = None
        try:
            redis = await get_redis()
            pubsub = redis.pubsub()
            if hasattr(pubsub, "__await__"):
                pubsub = await pubsub
            await pubsub.subscribe(self._channel)
            listener = pubsub.listen().__aiter__()
        except Exception:
            if pubsub is not None:
                try:
                    await pubsub.close()
                except Exception:
                    pass
            logger.debug("AgentRun Redis listener unavailable", exc_info=True)
        pending_message: asyncio.Future[Any] | None = None
        sequence = max(from_sequence, 0)
        try:
            if sequence > run.stream_sequence:
                raise RunEventBufferUnavailable("AgentRun cursor is ahead of the log")
            while True:
                rows = await (
                    AgentRunEvent.filter(run_id=self.run_id, sequence__gt=sequence)
                    .order_by("sequence")
                    .limit(REPLAY_PAGE_SIZE)
                )
                for row in rows:
                    if str(row.stream_epoch) != expected_epoch:
                        raise RunEventBufferUnavailable("AgentRun event epoch changed")
                    if row.sequence != sequence + 1:
                        raise RunEventBufferUnavailable(
                            "AgentRun event sequence has a gap"
                        )
                    sequence = row.sequence
                    yield self._serialize_event(row)
                    if row.event_type in TERMINAL_EVENT_TYPES:
                        return
                if len(rows) == REPLAY_PAGE_SIZE:
                    continue

                current = await AgentRun.get_or_none(id=self.run_id)
                if current is None:
                    return
                if str(current.stream_epoch) != expected_epoch:
                    raise RunEventBufferUnavailable("AgentRun stream epoch changed")
                if sequence < current.stream_sequence:
                    continue
                if current.status in TERMINAL_STATUSES:
                    terminal_event = (
                        await AgentRunEvent.filter(
                            run_id=self.run_id,
                            sequence__lte=current.stream_sequence,
                            event_type="run_end",
                        )
                        .order_by("-sequence")
                        .first()
                    )
                    if terminal_event is not None:
                        return
                    terminal_deadline = asyncio.get_running_loop().time() + (
                        TERMINAL_EVENT_GRACE_SECONDS
                    )
                    while asyncio.get_running_loop().time() < terminal_deadline:
                        await asyncio.sleep(POLL_INTERVAL_SECONDS)
                    terminal_event = (
                        await AgentRunEvent.filter(
                            run_id=self.run_id,
                            sequence__gt=sequence,
                            event_type="run_end",
                        )
                        .order_by("sequence")
                        .first()
                    )
                    if terminal_event is not None:
                        # Re-enter the replay loop so every event before
                        # ``run_end`` (including ``error``) is yielded first.
                        continue
                    return

                if pending_message is None and listener is not None:
                    pending_message = asyncio.ensure_future(anext(listener))
                if pending_message is not None:
                    completed, _ = await asyncio.wait(
                        {pending_message}, timeout=POLL_INTERVAL_SECONDS
                    )
                    if completed:
                        try:
                            await pending_message
                        except StopAsyncIteration:
                            listener = None
                        except Exception:
                            listener = None
                            logger.debug(
                                "AgentRun Redis listener disconnected", exc_info=True
                            )
                        pending_message = None
                else:
                    await asyncio.sleep(POLL_INTERVAL_SECONDS)
        finally:
            if pending_message is not None:
                pending_message.cancel()
                try:
                    await pending_message
                except (asyncio.CancelledError, StopAsyncIteration):
                    pass
            if pubsub is not None:
                try:
                    await pubsub.unsubscribe(self._channel)
                    await pubsub.close()
                except Exception:
                    logger.debug(
                        "AgentRun Redis listener cleanup failed", exc_info=True
                    )

    @staticmethod
    def _serialize_event(row: AgentRunEvent) -> dict[str, Any]:
        envelope = dict(row.envelope or {})
        envelope["sequence"] = row.sequence
        envelope["run_id"] = str(row.run_id)
        envelope["stream_epoch"] = str(row.stream_epoch)
        envelope["timestamp"] = (
            row.created_at.isoformat() if row.created_at else now_utc().isoformat()
        )
        return {
            **envelope,
            "type": row.event_type,
            "payload": row.payload or {},
        }


async def _resolve_excluded_sse_event_types(run_id: UUID) -> frozenset[str]:
    """Hide reasoning/tool trace events only on foreground Colsland Bot streams.

    Regular Agent chat and internal worker runs continue to receive every event.
    """
    from app.models.agent import Agent, Conversation

    try:
        run = await AgentRun.get_or_none(id=run_id).only("agent_id", "conversation_id")
        if run is None:
            return frozenset()
        agent = await Agent.get_or_none(id=run.agent_id).only("is_colsland_bot")
        if agent is None or not getattr(agent, "is_colsland_bot", False):
            return frozenset()
    except Exception:
        logger.debug(
            "Skipping SSE event filter lookup for run %s", run_id, exc_info=True
        )
        return frozenset()

    # Once the agent is confirmed to be a Colsland Bot, never downgrade to
    # unfiltered delivery if checking whether this is an internal worker fails.
    conv = await Conversation.get_or_none(id=run.conversation_id).only(
        "is_internal_worker"
    )
    if conv is not None and getattr(conv, "is_internal_worker", False):
        return frozenset()
    return BOT_HIDDEN_SSE_EVENT_TYPES


async def sse_events(
    run_id: UUID,
    from_sequence: int = 0,
    heartbeat_interval: float = SSE_HEARTBEAT_INTERVAL_SECONDS,
    known_sequence: int = 0,
    stream_epoch: UUID | str | None = None,
    excluded_event_types: frozenset[str] | None = None,
) -> AsyncIterator[str]:
    """Replay from PostgreSQL then follow durable events until run completion."""
    hidden_events = (
        excluded_event_types
        if excluded_event_types is not None
        else await _resolve_excluded_sse_event_types(run_id)
    )
    stream = AgentRunStream(run_id)
    event_queue: asyncio.Queue[dict[str, Any] | Exception | None] = asyncio.Queue(
        maxsize=64
    )

    async def consume() -> None:
        try:
            async for event in stream.subscribe(
                from_sequence,
                known_sequence=known_sequence,
                stream_epoch=stream_epoch,
            ):
                if hidden_events and event.get("type") in hidden_events:
                    continue
                await event_queue.put(event)
            await event_queue.put(None)
        except Exception as exc:
            await event_queue.put(exc)

    task = asyncio.create_task(consume())
    try:
        while True:
            try:
                item = await asyncio.wait_for(
                    event_queue.get(), timeout=heartbeat_interval
                )
            except TimeoutError:
                yield ": ping\n\n"
                continue
            if isinstance(item, RunEventBufferUnavailable):
                data = json.dumps(
                    {
                        "reason": "event_log_unavailable",
                        "stream_epoch": str(stream_epoch) if stream_epoch else None,
                    }
                )
                yield f"event: resync_required\ndata: {data}\n\n"
                break
            if isinstance(item, Exception):
                raise item
            if item is None:
                break
            event_id = f"{item['stream_epoch']}:{item['sequence']}"
            data = json.dumps(item, ensure_ascii=False, default=str)
            yield f"id: {event_id}\nevent: {item.get('type', 'message')}\ndata: {data}\n\n"
    finally:
        task.cancel()
        try:
            await task
        except (asyncio.CancelledError, Exception):
            pass
