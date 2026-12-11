"""Read a live in-process run projection without losing its cursor boundary."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from app.models.agent_run import AgentRun
from app.models.agent_run_event import AgentRunEvent

_projection_reader: Any = None


def register_projection_reader(reader: Any) -> None:
    """Register the collector method used by the current worker process."""
    global _projection_reader
    _projection_reader = reader


async def live_run_snapshot(run_id: UUID) -> dict[str, Any] | None:
    reader = _projection_reader
    if reader is None:
        return None
    return await reader(run_id)


async def durable_snapshot_floor(run_id: UUID) -> tuple[dict[str, Any], int]:
    """Return a consistent persisted projection and the event page to follow."""
    run = await AgentRun.get_or_none(id=run_id)
    if run is None:
        return {}, 0
    projection = dict(run.active_projection or {})
    through = int(projection.get("through_sequence") or 0)
    stored_parts = projection.get("parts")
    parts = (
        [dict(part) if isinstance(part, dict) else part for part in stored_parts]
        if isinstance(stored_parts, list)
        else None
    )
    if parts is not None:
        projection["parts"] = parts
    rows = await (
        AgentRunEvent.filter(run_id=run_id, sequence__gt=through)
        .order_by("sequence")
        .limit(256)
    )
    last_sequence = through
    for row in rows:
        if row.sequence != last_sequence + 1:
            raise RuntimeError("AgentRun projection has an event gap")
        if parts is None:
            # Without structured parts deltas cannot be merged consistently, so
            # return the untouched projection and let SSE replay every event.
            return projection, through
        payload = row.payload or {}
        if row.event_type == "content_delta":
            delta = str(payload.get("delta") or "")
            projection["text"] = str(projection.get("text") or "") + delta
            last_part = parts[-1] if parts else None
            if isinstance(last_part, dict) and last_part.get("type") == "text":
                last_part["text"] = str(last_part.get("text") or "") + delta
            else:
                parts.append({"type": "text", "text": delta})
        elif row.event_type == "reasoning_delta":
            delta = str(payload.get("delta") or "")
            projection["reasoning"] = str(projection.get("reasoning") or "") + delta
            last_part = parts[-1] if parts else None
            if isinstance(last_part, dict) and last_part.get("type") == "reasoning":
                last_part["text"] = str(last_part.get("text") or "") + delta
            else:
                parts.append({"type": "reasoning", "text": delta, "state": "streaming"})
        else:
            # A non-delta event is not represented in the projection. Return
            # the deltas that were, and let SSE replay this event onwards.
            return projection, last_sequence
        last_sequence = row.sequence
    return projection, last_sequence
