"""PostgreSQL-model event log behavior exercised on the SQLite test backend."""

from __future__ import annotations

import asyncio
from uuid import uuid4

import pytest
from tortoise import Tortoise

from app.models.agent import Agent, Conversation
from app.models.agent_run import AgentRun, AgentRunMode, AgentRunStatus
from app.models.agent_run_event import AgentRunEvent
from app.models.user import Team, User
from app.services import agent_run_stream


async def _database(
    *,
    is_colsland_bot: bool = False,
    is_internal_worker: bool = False,
):
    await Tortoise.init(
        db_url="sqlite://:memory:",
        modules={"models": ["app.models"]},
    )
    await Tortoise.generate_schemas()
    user = await User.create(
        id=uuid4(),
        username=f"event_{uuid4().hex[:8]}",
        email=f"{uuid4().hex}@event.test",
        hashed_password="x",
    )
    team = await Team.create(id=uuid4(), name=f"event_{uuid4().hex[:8]}")
    agent = await Agent.create(
        id=uuid4(),
        team_id=team.id,
        name="event-agent",
        is_colsland_bot=is_colsland_bot,
    )
    conversation = await Conversation.create(
        id=uuid4(),
        agent_id=agent.id,
        user_id=user.id,
        is_internal_worker=is_internal_worker,
    )
    return await AgentRun.create(
        id=uuid4(),
        agent_id=agent.id,
        conversation_id=conversation.id,
        user_id=user.id,
        mode=AgentRunMode.SEND,
        status=AgentRunStatus.QUEUED,
        stream_epoch=uuid4(),
    )


@pytest.mark.asyncio
async def test_persisted_events_replay_by_epoch_and_sequence(monkeypatch):
    run = await _database()
    try:

        async def no_redis():
            raise ConnectionError("redis unavailable")

        monkeypatch.setattr(agent_run_stream, "get_redis", no_redis)
        stream = agent_run_stream.AgentRunStream(run.id, run.worker_generation)
        await stream.publish(
            "run_start",
            {"status": "running"},
            round_id=run.active_round_id,
            message_id=run.canonical_message_id,
        )
        await stream.publish("content_delta", {"delta": "first"})
        await stream.publish("content_delta", {"delta": " second"})
        await AgentRun.filter(id=run.id).update(status=AgentRunStatus.COMPLETED)
        await stream.publish("run_end", {"status": "completed"})

        updated = await AgentRun.get(id=run.id)
        assert updated.stream_sequence == 4
        rows = await AgentRunEvent.filter(run_id=run.id).order_by("sequence")
        assert [row.sequence for row in rows] == [1, 2, 3, 4]
        assert all(str(row.stream_epoch) == str(run.stream_epoch) for row in rows)

        replayed = [
            event
            async for event in stream.subscribe(
                from_sequence=1,
                known_sequence=1,
                stream_epoch=run.stream_epoch,
            )
        ]
        assert [event["sequence"] for event in replayed] == [2, 3, 4]
        assert all(event["stream_epoch"] == str(run.stream_epoch) for event in replayed)
    finally:
        await Tortoise.close_connections()


@pytest.mark.asyncio
async def test_stale_worker_and_epoch_cursors_are_rejected(monkeypatch):
    run = await _database()
    try:

        async def no_redis():
            raise ConnectionError("redis unavailable")

        monkeypatch.setattr(agent_run_stream, "get_redis", no_redis)
        stream = agent_run_stream.AgentRunStream(run.id, run.worker_generation)
        await stream.publish("run_start", {"status": "running"})
        await AgentRun.filter(id=run.id).update(
            worker_generation=run.worker_generation + 1
        )

        with pytest.raises(agent_run_stream.StaleRunWorker):
            await stream.publish("content_delta", {"delta": "stale"})
        with pytest.raises(agent_run_stream.RunEventBufferUnavailable):
            _ = [
                event
                async for event in agent_run_stream.AgentRunStream(run.id).subscribe(
                    from_sequence=0,
                    stream_epoch=uuid4(),
                )
            ]
        with pytest.raises(
            agent_run_stream.RunEventBufferUnavailable,
            match="requires its stream epoch",
        ):
            _ = [
                event
                async for event in agent_run_stream.AgentRunStream(run.id).subscribe(
                    known_sequence=1
                )
            ]
        with pytest.raises(
            agent_run_stream.RunEventBufferUnavailable,
            match="cursor is ahead",
        ):
            _ = [
                event
                async for event in agent_run_stream.AgentRunStream(run.id).subscribe(
                    from_sequence=run.stream_sequence + 2,
                    stream_epoch=run.stream_epoch,
                )
            ]
    finally:
        await Tortoise.close_connections()


@pytest.mark.asyncio
async def test_terminal_event_closes_replay(monkeypatch):
    run = await _database()
    try:

        async def no_redis():
            return SimpleRedis()

        monkeypatch.setattr(agent_run_stream, "get_redis", no_redis)
        stream = agent_run_stream.AgentRunStream(run.id, run.worker_generation)
        await stream.publish("run_start", {"status": "running"})
        await AgentRun.filter(id=run.id).update(status=AgentRunStatus.COMPLETED)
        await stream.publish("error", {"code": "late", "msg": "saved for UI"})
        await stream.publish("run_end", {"status": "completed"})

        replayed = [
            event async for event in agent_run_stream.AgentRunStream(run.id).subscribe()
        ]
        assert [event["type"] for event in replayed] == [
            "run_start",
            "error",
            "run_end",
        ]
        for event_type, payload in (
            ("content_delta", {"delta": "late"}),
            ("run_end", None),
            ("run_end", {"status": "stopped"}),
        ):
            with pytest.raises(agent_run_stream.StaleRunWorker):
                await stream.publish(event_type, payload)
    finally:
        await Tortoise.close_connections()


@pytest.mark.asyncio
async def test_missing_run_and_sequence_seeding_paths(monkeypatch):
    run = await _database()
    missing_run_id = uuid4()
    try:

        async def no_redis():
            raise ConnectionError("redis unavailable")

        monkeypatch.setattr(agent_run_stream, "get_redis", no_redis)
        missing = agent_run_stream.AgentRunStream(missing_run_id)
        await missing.seed_sequence()
        assert missing._sequence == 0
        with pytest.raises(LookupError, match="does not exist"):
            await missing.publish("run_start", {"status": "running"})
        assert [
            event
            async for event in agent_run_stream.AgentRunStream(
                missing_run_id
            ).subscribe()
        ] == []

        stream = agent_run_stream.AgentRunStream(run.id)
        await stream.publish("run_start", {"status": "running"})
        resumed = agent_run_stream.AgentRunStream(run.id)
        await resumed.seed_sequence()
        assert resumed._sequence == 1
    finally:
        await Tortoise.close_connections()


@pytest.mark.asyncio
async def test_known_cursor_ahead_and_async_pubsub_are_handled(monkeypatch):
    run = await _database()
    try:
        stream = agent_run_stream.AgentRunStream(run.id)
        await stream.publish("run_end", {"status": "queued"})
        await AgentRun.filter(id=run.id).update(status=AgentRunStatus.COMPLETED)

        with pytest.raises(
            agent_run_stream.RunEventBufferUnavailable,
            match="Known AgentRun event is unavailable",
        ):
            _ = [
                event
                async for event in agent_run_stream.AgentRunStream(run.id).subscribe(
                    known_sequence=2,
                    stream_epoch=run.stream_epoch,
                )
            ]
    finally:
        await Tortoise.close_connections()


@pytest.mark.asyncio
async def test_terminal_grace_replays_run_end_appended_after_status(monkeypatch):
    run = await _database()
    try:

        async def no_redis():
            raise ConnectionError("redis unavailable")

        monkeypatch.setattr(agent_run_stream, "get_redis", no_redis)
        monkeypatch.setattr(agent_run_stream, "TERMINAL_EVENT_GRACE_SECONDS", 2.0)
        monkeypatch.setattr(agent_run_stream, "POLL_INTERVAL_SECONDS", 0.01)

        stream = agent_run_stream.AgentRunStream(run.id, run.worker_generation)
        await stream.publish("run_start", {"status": "running"})
        await stream.publish("content_delta", {"delta": "hi"})
        # A worker can commit the terminal status before appending run_end.
        await AgentRun.filter(id=run.id).update(status=AgentRunStatus.COMPLETED)

        async def append_run_end():
            await asyncio.sleep(0.05)
            await agent_run_stream.AgentRunStream(
                run.id, run.worker_generation
            ).publish("run_end", {"status": "completed"})

        task = asyncio.create_task(append_run_end())
        events = [
            event async for event in agent_run_stream.AgentRunStream(run.id).subscribe()
        ]
        await task

        assert [event["type"] for event in events] == [
            "run_start",
            "content_delta",
            "run_end",
        ]
    finally:
        await Tortoise.close_connections()


@pytest.mark.asyncio
async def test_subscribe_awaits_async_pubsub(monkeypatch):
    run = await _database()
    try:

        async def async_redis():
            return AsyncRedis()

        monkeypatch.setattr(agent_run_stream, "get_redis", async_redis)
        await AgentRunEvent.create(
            run_id=run.id,
            sequence=1,
            stream_epoch=run.stream_epoch,
            event_type="run_end",
            envelope={
                "run_id": str(run.id),
                "sequence": 1,
                "stream_epoch": str(run.stream_epoch),
            },
            payload={"status": "queued"},
        )
        await AgentRun.filter(id=run.id).update(
            stream_sequence=1,
            status=AgentRunStatus.COMPLETED,
        )

        events = [
            event async for event in agent_run_stream.AgentRunStream(run.id).subscribe()
        ]
        assert [event["type"] for event in events] == ["run_end"]
    finally:
        await Tortoise.close_connections()


@pytest.mark.asyncio
async def test_subscribe_pages_through_large_log(monkeypatch):
    run = await _database()
    try:
        rows = [
            AgentRunEvent(
                run_id=run.id,
                sequence=sequence,
                stream_epoch=run.stream_epoch,
                event_type="content_delta",
                envelope={
                    "run_id": str(run.id),
                    "sequence": sequence,
                    "stream_epoch": str(run.stream_epoch),
                },
                payload={"delta": "."},
            )
            for sequence in range(1, 257)
        ]
        rows.append(
            AgentRunEvent(
                run_id=run.id,
                sequence=257,
                stream_epoch=run.stream_epoch,
                event_type="run_end",
                envelope={
                    "run_id": str(run.id),
                    "sequence": 257,
                    "stream_epoch": str(run.stream_epoch),
                },
                payload={"status": "completed"},
            )
        )
        await AgentRunEvent.bulk_create(rows)
        await AgentRun.filter(id=run.id).update(
            stream_sequence=257,
            status=AgentRunStatus.COMPLETED,
        )

        async def no_redis():
            raise ConnectionError("redis unavailable")

        monkeypatch.setattr(agent_run_stream, "get_redis", no_redis)
        events = [
            event async for event in agent_run_stream.AgentRunStream(run.id).subscribe()
        ]
        assert len(events) == 257
        assert events[-1]["type"] == "run_end"
    finally:
        await Tortoise.close_connections()


@pytest.mark.asyncio
async def test_subscribe_rejects_sequence_gap(monkeypatch):
    run = await _database()
    try:
        await AgentRunEvent.create(
            run_id=run.id,
            sequence=2,
            stream_epoch=run.stream_epoch,
            event_type="content_delta",
            envelope={
                "run_id": str(run.id),
                "sequence": 2,
                "stream_epoch": str(run.stream_epoch),
            },
            payload={"delta": "gap"},
        )
        await AgentRun.filter(id=run.id).update(stream_sequence=2)

        async def no_redis():
            raise ConnectionError("redis unavailable")

        monkeypatch.setattr(agent_run_stream, "get_redis", no_redis)
        with pytest.raises(
            agent_run_stream.RunEventBufferUnavailable,
            match="sequence has a gap",
        ):
            _ = [
                event
                async for event in agent_run_stream.AgentRunStream(run.id).subscribe()
            ]
    finally:
        await Tortoise.close_connections()


@pytest.mark.asyncio
async def test_subscribe_degrades_when_pubsub_setup_fails(monkeypatch):
    run = await _database()
    try:
        await AgentRunEvent.create(
            run_id=run.id,
            sequence=1,
            stream_epoch=run.stream_epoch,
            event_type="run_end",
            envelope={
                "run_id": str(run.id),
                "sequence": 1,
                "stream_epoch": str(run.stream_epoch),
            },
            payload={"status": "completed"},
        )
        await AgentRun.filter(id=run.id).update(stream_sequence=1)

        class BrokenRedis(SimpleRedis):
            def pubsub(self):
                return BrokenPubSub()

        async def broken_redis():
            return BrokenRedis()

        monkeypatch.setattr(agent_run_stream, "get_redis", broken_redis)
        events = [
            event async for event in agent_run_stream.AgentRunStream(run.id).subscribe()
        ]
        assert [event["type"] for event in events] == ["run_end"]
    finally:
        await Tortoise.close_connections()


_TRACE_EVENTS = [
    ("run_start", {"status": "running"}),
    ("reasoning_start", {}),
    ("reasoning_delta", {"delta": "secret thought"}),
    ("reasoning_end", {}),
    ("tool_call", {"tool_call_id": "call-1", "name": "lookup"}),
    ("tool_result", {"tool_call_id": "call-1", "result": "secret"}),
    ("tool_progress", {"tool_call_id": "call-1", "message": "working"}),
    ("content_delta", {"delta": "visible answer"}),
]


async def _publish_trace_events(monkeypatch, run):
    async def no_redis():
        raise ConnectionError("redis unavailable")

    monkeypatch.setattr(agent_run_stream, "get_redis", no_redis)
    stream = agent_run_stream.AgentRunStream(run.id, run.worker_generation)
    for event_type, payload in _TRACE_EVENTS:
        await stream.publish(event_type, payload)
    await AgentRun.filter(id=run.id).update(status=AgentRunStatus.COMPLETED)
    await stream.publish("run_end", {"status": "completed"})


async def _sse_event_types(run_id):
    chunks = [chunk async for chunk in agent_run_stream.sse_events(run_id)]
    return [
        line.removeprefix("event: ")
        for chunk in chunks
        for line in chunk.splitlines()
        if line.startswith("event: ")
    ]


def _run_route_stubs(monkeypatch, run):
    from unittest.mock import AsyncMock

    from app.api.v1.endpoints import chat

    monkeypatch.setattr(chat.deps, "check_api_key_agent_access", AsyncMock())
    monkeypatch.setattr(chat, "_load_owned_run", AsyncMock(return_value=run))
    return chat


@pytest.mark.asyncio
async def test_foreground_bot_hides_trace_events_and_snapshot_parts(monkeypatch):
    from app.services import agent_run_snapshot as snapshots

    run = await _database(is_colsland_bot=True)
    try:
        await _publish_trace_events(monkeypatch, run)
        assert await _sse_event_types(run.id) == [
            "run_start",
            "content_delta",
            "run_end",
        ]

        user = await User.get(id=run.user_id)
        chat = _run_route_stubs(monkeypatch, run)
        events_result = await chat.get_run_events(
            run.agent_id, run.id, auth_result=(user, None), limit=200
        )
        assert [event.type for event in events_result["data"]] == [
            "run_start",
            "content_delta",
            "run_end",
        ]

        updated = await AgentRun.get(id=run.id)
        await AgentRun.filter(id=run.id).update(
            active_projection={
                "through_sequence": updated.stream_sequence,
                "message_id": None,
                "text": "visible answer",
                "reasoning": "secret thought",
                "parts": [
                    {"type": "text", "text": "visible answer"},
                    {"type": "reasoning", "text": "secret thought", "state": "done"},
                    {"type": "tool_call", "payload": {"name": "lookup"}},
                    {"type": "tool_result", "payload": {"result": "secret"}},
                    {"type": "tool_progress", "payload": {"message": "working"}},
                    {"type": "rag_context", "payload": {"documents": ["doc"]}},
                ],
            }
        )
        monkeypatch.setattr(snapshots, "_projection_reader", None)
        snapshot = await chat.get_run_snapshot(
            run.agent_id, run.id, auth_result=(user, None)
        )
        data = snapshot["data"]
        assert data["text"] == "visible answer"
        assert "reasoning" not in data
        assert [part["type"] for part in data["parts"]] == ["text", "rag_context"]
        assert data["parts"][1]["payload"] == {"documents": ["doc"]}
    finally:
        await Tortoise.close_connections()


@pytest.mark.asyncio
async def test_foreground_bot_pagination_skips_hidden_event_types(monkeypatch):
    run = await _database(is_colsland_bot=True)
    try:
        await _publish_trace_events(monkeypatch, run)
        user = await User.get(id=run.user_id)
        chat = _run_route_stubs(monkeypatch, run)

        first_page = await chat.get_run_events(
            run.agent_id, run.id, auth_result=(user, None), limit=2
        )
        assert [event.type for event in first_page["data"]] == [
            "run_start",
            "content_delta",
        ]
        last_sequence = first_page["data"][-1].sequence

        second_page = await chat.get_run_events(
            run.agent_id,
            run.id,
            after_sequence=last_sequence,
            auth_result=(user, None),
            limit=2,
        )
        assert [event.type for event in second_page["data"]] == ["run_end"]
        assert second_page["data"][0].sequence > last_sequence
    finally:
        await Tortoise.close_connections()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("is_colsland_bot", "is_internal_worker"),
    [(False, False), (True, True)],
)
async def test_regular_and_internal_worker_runs_keep_trace_events(
    monkeypatch, is_colsland_bot, is_internal_worker
):
    from app.services import agent_run_snapshot as snapshots

    run = await _database(
        is_colsland_bot=is_colsland_bot,
        is_internal_worker=is_internal_worker,
    )
    try:
        await _publish_trace_events(monkeypatch, run)
        assert (
            await agent_run_stream._resolve_excluded_sse_event_types(run.id)
            == frozenset()
        )
        expected_types = [*[event_type for event_type, _ in _TRACE_EVENTS], "run_end"]
        assert await _sse_event_types(run.id) == expected_types

        user = await User.get(id=run.user_id)
        chat = _run_route_stubs(monkeypatch, run)
        events_result = await chat.get_run_events(
            run.agent_id, run.id, auth_result=(user, None), limit=200
        )
        assert [event.type for event in events_result["data"]] == expected_types

        updated = await AgentRun.get(id=run.id)
        await AgentRun.filter(id=run.id).update(
            active_projection={
                "through_sequence": updated.stream_sequence,
                "text": "visible answer",
                "reasoning": "visible thought",
                "parts": [
                    {"type": "text", "text": "visible answer"},
                    {"type": "reasoning", "text": "visible thought", "state": "done"},
                    {"type": "tool_progress", "payload": {"message": "working"}},
                ],
            }
        )
        monkeypatch.setattr(snapshots, "_projection_reader", None)
        snapshot = await chat.get_run_snapshot(
            run.agent_id, run.id, auth_result=(user, None)
        )
        assert snapshot["data"]["reasoning"] == "visible thought"
        assert [part["type"] for part in snapshot["data"]["parts"]] == [
            "text",
            "reasoning",
            "tool_progress",
        ]
    finally:
        await Tortoise.close_connections()


class SimpleRedis:
    async def publish(self, _channel, _message):
        return 1

    def pubsub(self):
        return SimplePubSub()


class SimplePubSub:
    async def subscribe(self, _channel):
        return None

    async def listen(self):
        await asyncio.Event().wait()
        yield None

    async def unsubscribe(self, _channel):
        return None

    async def close(self):
        return None


class AsyncRedis(SimpleRedis):
    def pubsub(self):
        return AwaitablePubSub()


class AwaitablePubSub(SimplePubSub):
    def __await__(self):
        async def resolve():
            return self

        return resolve().__await__()


class BrokenPubSub(SimplePubSub):
    async def subscribe(self, _channel):
        raise ConnectionError("pubsub unavailable")
