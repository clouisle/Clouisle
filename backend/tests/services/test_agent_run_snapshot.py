from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from app.services import agent_run_snapshot as snapshots


class Rows:
    def __init__(self, rows):
        self.rows = rows

    def order_by(self, *_args):
        return self

    def limit(self, _limit):
        return self

    def __await__(self):
        async def result():
            return self.rows

        return result().__await__()


@pytest.mark.asyncio
async def test_live_snapshot_without_and_with_registered_reader(monkeypatch):
    monkeypatch.setattr(snapshots, "_projection_reader", None)
    assert await snapshots.live_run_snapshot(uuid4()) is None

    reader = AsyncMock(return_value={"through_sequence": 4})
    snapshots.register_projection_reader(reader)
    run_id = uuid4()
    assert await snapshots.live_run_snapshot(run_id) == {"through_sequence": 4}
    reader.assert_awaited_once_with(run_id)
    monkeypatch.setattr(snapshots, "_projection_reader", None)


@pytest.mark.asyncio
async def test_durable_snapshot_missing_run_and_empty_projection(monkeypatch):
    monkeypatch.setattr(snapshots.AgentRun, "get_or_none", AsyncMock(return_value=None))
    assert await snapshots.durable_snapshot_floor(uuid4()) == ({}, 0)

    monkeypatch.setattr(
        snapshots.AgentRun,
        "get_or_none",
        AsyncMock(return_value=SimpleNamespace(active_projection=None)),
    )
    monkeypatch.setattr(snapshots.AgentRunEvent, "filter", lambda **_kwargs: Rows([]))
    assert await snapshots.durable_snapshot_floor(uuid4()) == ({}, 0)


@pytest.mark.asyncio
async def test_durable_snapshot_merges_consecutive_deltas(monkeypatch):
    monkeypatch.setattr(
        snapshots.AgentRun,
        "get_or_none",
        AsyncMock(
            return_value=SimpleNamespace(
                active_projection={
                    "through_sequence": 2,
                    "text": "a",
                    "reasoning": "",
                    "parts": [{"type": "text", "text": "a"}],
                }
            )
        ),
    )
    rows = [
        SimpleNamespace(
            sequence=3,
            event_type="content_delta",
            payload={"delta": "b"},
        ),
        SimpleNamespace(
            sequence=4,
            event_type="reasoning_delta",
            payload={"delta": "thought"},
        ),
    ]
    monkeypatch.setattr(snapshots.AgentRunEvent, "filter", lambda **_kwargs: Rows(rows))

    projection, through = await snapshots.durable_snapshot_floor(uuid4())

    assert projection["text"] == "ab"
    assert projection["reasoning"] == "thought"
    assert projection["parts"] == [
        {"type": "text", "text": "ab"},
        {"type": "reasoning", "text": "thought", "state": "streaming"},
    ]
    assert through == 4


@pytest.mark.asyncio
async def test_durable_snapshot_stops_at_boundary_and_rejects_gap(monkeypatch):
    monkeypatch.setattr(
        snapshots.AgentRun,
        "get_or_none",
        AsyncMock(return_value=SimpleNamespace(active_projection={})),
    )
    monkeypatch.setattr(
        snapshots.AgentRunEvent,
        "filter",
        lambda **_kwargs: Rows(
            [
                SimpleNamespace(
                    sequence=1,
                    event_type="tool_call",
                    payload={"tool_call_id": "call-1"},
                ),
                SimpleNamespace(
                    sequence=2,
                    event_type="content_delta",
                    payload={"delta": "ignored"},
                ),
            ]
        ),
    )
    assert await snapshots.durable_snapshot_floor(uuid4()) == ({}, 0)

    monkeypatch.setattr(
        snapshots.AgentRunEvent,
        "filter",
        lambda **_kwargs: Rows(
            [
                SimpleNamespace(
                    sequence=2,
                    event_type="content_delta",
                    payload={"delta": "gap"},
                )
            ]
        ),
    )
    with pytest.raises(RuntimeError, match="event gap"):
        await snapshots.durable_snapshot_floor(uuid4())


@pytest.mark.asyncio
async def test_durable_snapshot_cursor_matches_structured_parts(monkeypatch):
    monkeypatch.setattr(
        snapshots.AgentRun,
        "get_or_none",
        AsyncMock(
            return_value=SimpleNamespace(
                active_projection={
                    "through_sequence": 2,
                    "text": "a",
                    "parts": [{"type": "text", "text": "a"}],
                }
            )
        ),
    )
    monkeypatch.setattr(
        snapshots.AgentRunEvent,
        "filter",
        lambda **_kwargs: Rows(
            [
                SimpleNamespace(
                    sequence=3,
                    event_type="content_delta",
                    payload={"delta": "b"},
                ),
                SimpleNamespace(
                    sequence=4,
                    event_type="tool_call",
                    payload={"tool_call_id": "call-1"},
                ),
            ]
        ),
    )

    projection, through = await snapshots.durable_snapshot_floor(uuid4())

    assert projection["text"] == "ab"
    assert projection["parts"] == [{"type": "text", "text": "ab"}]
    # The tool_call is not in the projection, so SSE must replay it.
    assert through == 3


def test_filter_projection_visibility_strips_hidden_parts_and_reasoning():
    from app.services.agent_run_stream import BOT_HIDDEN_SSE_EVENT_TYPES

    assert "tool_progress" in BOT_HIDDEN_SSE_EVENT_TYPES
    projection = {
        "through_sequence": 9,
        "text": "visible",
        "reasoning": "secret",
        "parts": [
            {"type": "text", "text": "visible"},
            {"type": "reasoning", "text": "secret", "state": "done"},
            {"type": "tool_call", "payload": {"name": "lookup"}},
            {"type": "tool_result", "payload": {"result": "secret"}},
            {"type": "tool_progress", "payload": {"message": "working"}},
            {"type": "rag_context", "payload": {"documents": ["doc"]}},
        ],
    }

    filtered = snapshots.filter_projection_visibility(
        projection, BOT_HIDDEN_SSE_EVENT_TYPES
    )

    assert filtered["text"] == "visible"
    assert "reasoning" not in filtered
    assert [part["type"] for part in filtered["parts"]] == ["text", "rag_context"]
    # Filtering must not mutate the live projection owned by the worker.
    assert projection["reasoning"] == "secret"
    assert len(projection["parts"]) == 6
    assert snapshots.filter_projection_visibility(projection, frozenset()) is projection


@pytest.mark.asyncio
async def test_durable_snapshot_without_parts_keeps_cursor(monkeypatch):
    monkeypatch.setattr(
        snapshots.AgentRun,
        "get_or_none",
        AsyncMock(
            return_value=SimpleNamespace(
                active_projection={"through_sequence": 2, "text": "a"}
            )
        ),
    )
    monkeypatch.setattr(
        snapshots.AgentRunEvent,
        "filter",
        lambda **_kwargs: Rows(
            [
                SimpleNamespace(
                    sequence=3,
                    event_type="content_delta",
                    payload={"delta": "b"},
                )
            ]
        ),
    )

    assert await snapshots.durable_snapshot_floor(uuid4()) == (
        {"through_sequence": 2, "text": "a"},
        2,
    )
