import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from app.models.agent_run import AgentRunStatus
from app.services import conversation_feed as feed


class FakeQuery:
    def __init__(self, result):
        self.result = result

    def order_by(self, *_args):
        return self

    def __await__(self):
        async def result():
            return self.result

        return result().__await__()

    async def values_list(self, *_args, **_kwargs):
        return self.result


@pytest.mark.asyncio
async def test_snapshot_filters_external_and_unowned_runs(monkeypatch):
    agent_id, user_id = uuid4(), uuid4()
    visible, external, unowned, legacy_key = (uuid4() for _ in range(4))
    runs = [
        SimpleNamespace(
            id=uuid4(),
            conversation_id=conversation_id,
            status=AgentRunStatus.RUNNING,
            api_key_id=None,
            worker_payload=payload,
        )
        for conversation_id, payload in [
            (visible, {}),
            (visible, {}),
            (external, {}),
            (unowned, {}),
            (legacy_key, {"api_key_id": str(uuid4())}),
        ]
    ]
    monkeypatch.setattr(feed.AgentRun, "filter", lambda **_kwargs: FakeQuery(runs))

    def conversation_filter(**kwargs):
        assert kwargs["user_id"] == user_id
        assert kwargs["api_key_id__isnull"] is True
        assert legacy_key not in kwargs["id__in"]
        return FakeQuery([visible, external])

    monkeypatch.setattr(feed.Conversation, "filter", conversation_filter)
    monkeypatch.setattr(
        feed, "external_conversation_ids", AsyncMock(return_value={external})
    )
    items = await feed.active_conversation_snapshot(
        agent_id, SimpleNamespace(id=user_id)
    )
    assert items == [
        {
            "conversation_id": str(visible),
            "run_id": str(runs[0].id),
            "status": "running",
        }
    ]


@pytest.mark.asyncio
async def test_feed_subscribes_before_snapshot_and_follows_changes(monkeypatch):
    agent_id, user_id = uuid4(), uuid4()
    queue = asyncio.Queue(maxsize=1)
    order = []

    async def subscribe(_scope):
        order.append("subscribe")
        return queue

    async def snapshot(_agent_id, _user):
        order.append("snapshot")
        return []

    unsubscribe = AsyncMock()
    monkeypatch.setattr(feed.hub, "subscribe", subscribe)
    monkeypatch.setattr(feed.hub, "unsubscribe", unsubscribe)
    monkeypatch.setattr(feed, "active_conversation_snapshot", snapshot)
    stream = feed.conversation_feed(agent_id, SimpleNamespace(id=user_id))
    assert '"changed": false' in await anext(stream)
    assert order == ["subscribe", "snapshot"]
    queue.put_nowait("conversation")
    assert '"changed": true' in await anext(stream)
    queue.put_nowait("closed")
    with pytest.raises(StopAsyncIteration):
        await anext(stream)
    unsubscribe.assert_awaited_once()


class FakeListener:
    def __init__(self):
        self.listener = None
        self.termination_listener = None
        self.closed = False
        self.close_calls = 0
        self.add_listener_calls = 0

    def is_closed(self):
        return self.closed

    def add_termination_listener(self, callback):
        self.termination_listener = callback

    async def add_listener(self, channel, callback):
        assert channel == feed.CHANNEL
        self.listener = callback
        self.add_listener_calls += 1
        await asyncio.sleep(0)

    async def close(self):
        self.close_calls += 1
        self.closed = True
        if self.termination_listener:
            self.termination_listener(self)


def listener_database():
    return SimpleNamespace(
        host="localhost",
        port=5432,
        user="test",
        password="test",
        database="test",
        server_settings={},
        extra={},
    )


@pytest.mark.asyncio
async def test_concurrent_subscribers_share_listener_and_cleanup(monkeypatch):
    listener = FakeListener()
    connect = AsyncMock(return_value=listener)
    monkeypatch.setattr(feed.Tortoise, "get_connection", lambda _: listener_database())
    monkeypatch.setattr(feed.asyncpg, "connect", connect)
    hub = feed.ConversationFeedHub()
    first, second, other = await asyncio.gather(
        hub.subscribe("user:agent"),
        hub.subscribe("user:agent"),
        hub.subscribe("other:agent"),
    )
    connect.assert_awaited_once()
    assert listener.add_listener_calls == 1

    listener.listener(listener, 1, feed.CHANNEL, "user:agent:agent_runs")
    listener.listener(listener, 1, feed.CHANNEL, "user:agent:conversations")
    listener.listener(listener, 1, feed.CHANNEL, "user:agent:agent_runs")
    assert first.get_nowait() == "conversation"
    assert second.get_nowait() == "conversation"
    assert other.empty()

    await hub.unsubscribe("user:agent", first)
    await hub.unsubscribe("user:agent", second)
    assert listener.close_calls == 0
    await hub.unsubscribe("other:agent", other)
    assert listener.close_calls == 1
    assert hub._subscribers == {}


@pytest.mark.asyncio
async def test_listener_loss_wakes_all_subscribers_and_new_listener_survives_stale_callback(
    monkeypatch,
):
    old, new = FakeListener(), FakeListener()
    connect = AsyncMock(side_effect=[old, new])
    monkeypatch.setattr(feed.Tortoise, "get_connection", lambda _: listener_database())
    monkeypatch.setattr(feed.asyncpg, "connect", connect)
    hub = feed.ConversationFeedHub()
    first = await hub.subscribe("a:b")
    second = await hub.subscribe("c:d")
    old.listener(old, 1, feed.CHANNEL, "a:b:conversations")
    old.termination_listener(old)
    assert first.get_nowait() == "closed"
    assert second.get_nowait() == "closed"

    third = await hub.subscribe("e:f")
    old.termination_listener(old)
    new.listener(new, 1, feed.CHANNEL, "e:f:agent_runs")
    assert third.get_nowait() == "run"
    assert hub._connection is new
    await hub.unsubscribe("a:b", first)
    await hub.unsubscribe("c:d", second)
    await hub.unsubscribe("e:f", third)
    assert new.close_calls == 1


@pytest.mark.asyncio
async def test_listener_setup_failure_closes_connection(monkeypatch):
    listener = FakeListener()
    listener.add_listener = AsyncMock(side_effect=OSError("connection lost"))
    monkeypatch.setattr(feed.Tortoise, "get_connection", lambda _: listener_database())
    monkeypatch.setattr(feed.asyncpg, "connect", AsyncMock(return_value=listener))
    hub = feed.ConversationFeedHub()
    with pytest.raises(OSError, match="connection lost"):
        await hub.subscribe("user:agent")
    assert listener.close_calls == 1
    assert hub._subscribers == {}


@pytest.mark.asyncio
async def test_no_active_runs_avoids_history_query(monkeypatch):
    monkeypatch.setattr(feed.AgentRun, "filter", lambda **_: FakeQuery([]))

    def unexpected(**_kwargs):
        pytest.fail("empty active runs should not query conversation history")

    monkeypatch.setattr(feed.Conversation, "filter", unexpected)
    assert (
        await feed.active_conversation_snapshot(uuid4(), SimpleNamespace(id=uuid4()))
        == []
    )


@pytest.mark.asyncio
async def test_cancelled_feed_releases_subscription(monkeypatch):
    queue = asyncio.Queue(maxsize=1)
    unsubscribe = AsyncMock()
    monkeypatch.setattr(feed.hub, "subscribe", AsyncMock(return_value=queue))
    monkeypatch.setattr(feed.hub, "unsubscribe", unsubscribe)
    monkeypatch.setattr(
        feed, "active_conversation_snapshot", AsyncMock(return_value=[])
    )
    stream = feed.conversation_feed(uuid4(), SimpleNamespace(id=uuid4()))
    await anext(stream)
    pending = asyncio.create_task(anext(stream))
    await asyncio.sleep(0)
    pending.cancel()
    with pytest.raises(asyncio.CancelledError):
        await pending
    unsubscribe.assert_awaited_once()


@pytest.mark.asyncio
async def test_migration_only_executes_postgres_ddl(monkeypatch):
    from app.core import conversation_feed_migration

    database = SimpleNamespace(
        capabilities=SimpleNamespace(dialect="sqlite"), execute_script=AsyncMock()
    )
    monkeypatch.setattr(
        conversation_feed_migration.Tortoise, "get_connection", lambda _: database
    )
    await conversation_feed_migration.migrate_conversation_feed()
    database.execute_script.assert_not_awaited()
    database.capabilities.dialect = "postgres"
    await conversation_feed_migration.migrate_conversation_feed()
    database.execute_script.assert_awaited_once()
