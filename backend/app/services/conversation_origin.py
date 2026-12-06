"""Conversation provenance for interactive Chat history.

The Chat page lists only conversations a person started interactively. Runs
submitted while orchestrating a Colsland document, and runs submitted through
the external API surfaces, stay reachable in the Agent orchestration history
(the full conversation list), but must not clutter Chat.

Provenance is derived from durable rows only:

* a ``ProjectDocumentAgentTask`` pointing at the conversation means the run
  was started by the document editor;
* otherwise the conversation's *first* ``AgentRun`` decides. It is external
  when it carries API-key evidence (the stored ``api_key_id`` column, or the
  legacy ``worker_payload`` fallback used by ``_api_key_may_read_run``) or when
  its mode is the legacy non-stream API mode.

Anything that cannot be classified (no runs, no ``submitted_at`` ordering,
conflicting evidence on tied first runs) is deliberately left visible: the
Chat list must never hide a conversation just because provenance is missing.
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from datetime import UTC, datetime
from enum import Enum
from uuid import UUID

from tortoise.functions import Min

from app.models.agent_run import AgentRun, AgentRunMode
from app.models.colsland import ProjectDocumentAgentTask

_API_KEY_ENTRYPOINT = "api_key"


def _mode_value(value: object) -> str | None:
    if isinstance(value, Enum):
        return str(value.value)
    return value if isinstance(value, str) else None


def _timestamp_key(value: object) -> object:
    """Normalize a DB timestamp so grouped and row queries compare equal."""
    if not isinstance(value, datetime):
        return value
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _payload_dict(value: object) -> dict:
    if isinstance(value, dict):
        return value
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except (TypeError, ValueError):
            return {}
        return parsed if isinstance(parsed, dict) else {}
    return {}


def run_is_external(run: dict) -> bool:
    """Whether one durable run carries document/API provenance.

    The explicit ``api_key_id`` column wins. Pre-column rows fall back to the
    worker payload written by the same submitter (``api_key_id`` then
    ``tool_entrypoint == "api_key"``), exactly like ``_api_key_may_read_run``.
    ``AgentRunMode.NON_STREAM`` is the legacy non-streaming HTTP API surface;
    no interactive frontend path submits that mode. A server-stamped
    ``document_task_id`` in the payload covers a task row whose conversation
    link was not persisted.
    """
    if run.get("api_key_id"):
        return True
    if _mode_value(run.get("mode")) == AgentRunMode.NON_STREAM.value:
        return True
    payload = _payload_dict(run.get("worker_payload"))
    if payload.get("document_task_id"):
        return True
    if payload.get("api_key_id"):
        return True
    return payload.get("tool_entrypoint") == _API_KEY_ENTRYPOINT and bool(
        payload.get("tool_entrypoint_id")
    )


async def _document_task_conversation_ids(ids: set[UUID]) -> set[UUID]:
    rows = await ProjectDocumentAgentTask.filter(
        conversation_id__in=list(ids)
    ).values_list("conversation_id", flat=True)
    return {UUID(str(value)) for value in rows if value is not None}


async def _runs_without_submitted_at(ids: set[UUID]) -> set[UUID]:
    rows = await AgentRun.filter(
        conversation_id__in=list(ids), submitted_at__isnull=True
    ).values_list("conversation_id", flat=True)
    return {UUID(str(value)) for value in rows if value is not None}


async def _first_runs_by_conversation(ids: set[UUID]) -> dict[UUID, list[dict]]:
    """Return the earliest run(s) per conversation.

    Two queries: one grouped ``MIN(submitted_at)``, then the runs sitting on
    those timestamps. Runs whose ``submitted_at`` is NULL cannot be ordered and
    are excluded from the result so callers keep the conversation visible.
    """
    if not ids:
        return {}
    grouped = await (
        AgentRun.filter(conversation_id__in=list(ids))
        .annotate(first_submitted_at=Min("submitted_at"))
        .group_by("conversation_id")
        .values("conversation_id", "first_submitted_at")
    )
    first_at: dict[UUID, object] = {}
    for row in grouped:
        value = row.get("first_submitted_at")
        if value is None:
            continue
        first_at[UUID(str(row["conversation_id"]))] = value
    if not first_at:
        return {}

    runs = await AgentRun.filter(
        conversation_id__in=list(first_at),
        submitted_at__in=list(set(first_at.values())),
    ).values(
        "conversation_id",
        "submitted_at",
        "api_key_id",
        "mode",
        "worker_payload",
    )
    first_runs: dict[UUID, list[dict]] = {}
    for run in runs:
        conversation_id = UUID(str(run["conversation_id"]))
        expected = _timestamp_key(first_at.get(conversation_id))
        if _timestamp_key(run.get("submitted_at")) != expected:
            continue
        first_runs.setdefault(conversation_id, []).append(run)
    return first_runs


async def external_conversation_ids(
    conversation_ids: Iterable[UUID],
) -> set[UUID]:
    """Conversation ids that Chat history must hide.

    Only document-task conversations and conversations whose first run proves
    external API provenance are returned. Unknown provenance stays visible.
    """
    ids = {UUID(str(value)) for value in conversation_ids}
    if not ids:
        return set()

    hidden = await _document_task_conversation_ids(ids)
    unknown = await _runs_without_submitted_at(ids)
    first_runs = await _first_runs_by_conversation(ids - unknown)
    for conversation_id, runs in first_runs.items():
        if runs and all(run_is_external(run) for run in runs):
            hidden.add(conversation_id)
    return hidden


async def is_external_conversation(conversation_id: UUID) -> bool:
    """Whether one conversation is a document/API-originated Chat exclusion."""
    return UUID(str(conversation_id)) in await external_conversation_ids(
        [conversation_id]
    )
