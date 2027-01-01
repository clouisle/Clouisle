from __future__ import annotations

from unittest.mock import AsyncMock, patch
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from tortoise import Tortoise

from app.api import deps
from app.main import app
from app.models.agent import Conversation, Message, MessageRole
from app.models.bot_activity import (
    BotActivity,
    BotActivityKind,
    BotActivityStatus,
    BotActivityTargetType,
)
from app.models.user import User
from app.services.colsland_bot import ensure_colsland_bot


async def _init_db() -> None:
    await Tortoise.init(
        db_url="sqlite://:memory:",
        modules={"models": ["app.models"]},
    )
    await Tortoise.generate_schemas()


async def _create_user(username: str) -> User:
    return await User.create(
        id=uuid4(),
        username=username,
        email=f"{username}@example.com",
        hashed_password="x",
        is_active=True,
        locale="en",
    )


@pytest.mark.anyio
async def test_bot_activities_api_crud_and_idor():
    await _init_db()
    try:
        alice = await _create_user("alice")
        bob = await _create_user("bob")
        _bot, bot_agent = await ensure_colsland_bot(alice)
        conv = await Conversation.create(
            id=uuid4(),
            agent_id=bot_agent.id,
            user_id=alice.id,
            title="Primary",
            is_internal_worker=False,
        )
        activity = await BotActivity.create(
            id=uuid4(),
            user_id=alice.id,
            bot_conversation_id=conv.id,
            target_type=BotActivityTargetType.DEFAULT_WORKER,
            target_id=bot_agent.id,
            status=BotActivityStatus.QUEUED,
            kind=BotActivityKind.TASK,
            title="Generate brief",
            instruction_summary="Draft a brief",
        )

        current_user_holder = {"user": alice}

        async def _override_user():
            return current_user_holder["user"]

        app.dependency_overrides[deps.get_current_active_user] = _override_user
        try:
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://test"
            ) as client:
                # List
                resp = await client.get(
                    f"/api/v1/colsland/bot/activities?conversation_id={conv.id}"
                )
                assert resp.status_code == 200
                body = resp.json()["data"]
                assert body["active_count"] == 1
                assert len(body["items"]) == 1
                assert body["items"][0]["id"] == str(activity.id)

                # Detail
                detail_resp = await client.get(
                    f"/api/v1/colsland/bot/activities/{activity.id}"
                )
                assert detail_resp.status_code == 200
                assert detail_resp.json()["data"]["title"] == "Generate brief"
                assert detail_resp.json()["data"]["worker_messages"] == []

                # IDOR: Bob cannot read or cancel Alice's activity
                current_user_holder["user"] = bob
                idor_detail = await client.get(
                    f"/api/v1/colsland/bot/activities/{activity.id}"
                )
                assert idor_detail.status_code == 404
                idor_cancel = await client.post(
                    f"/api/v1/colsland/bot/activities/{activity.id}/cancel"
                )
                assert idor_cancel.status_code == 404
                idor_list = await client.get(
                    f"/api/v1/colsland/bot/activities?conversation_id={conv.id}"
                )
                assert idor_list.status_code == 200
                assert idor_list.json()["data"]["items"] == []

                # Alice cancels
                current_user_holder["user"] = alice
                with (
                    patch(
                        "app.services.bot_activity.publish_bot_activity_event",
                        new=AsyncMock(),
                    ),
                    patch(
                        "app.services.audit_log.AuditLogService.log",
                        new=AsyncMock(),
                    ),
                ):
                    cancel_resp = await client.post(
                        f"/api/v1/colsland/bot/activities/{activity.id}/cancel"
                    )
                    assert cancel_resp.status_code == 200
                    assert cancel_resp.json()["data"]["status"] == "cancelled"
        finally:
            app.dependency_overrides.clear()
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_bot_activities_detail_worker_messages_steer_and_sse_stream():
    from app.api.v1.colsland.endpoints import bot as bot_endpoint

    await _init_db()
    try:
        alice = await _create_user("alice")
        _bot, bot_agent = await ensure_colsland_bot(alice)
        conv = await Conversation.create(
            id=uuid4(),
            agent_id=bot_agent.id,
            user_id=alice.id,
            title="Primary",
            is_internal_worker=False,
        )
        worker_conv = await Conversation.create(
            id=uuid4(),
            agent_id=bot_agent.id,
            user_id=alice.id,
            title="Worker",
            is_internal_worker=True,
        )
        await Message.create(
            id=uuid4(),
            conversation_id=worker_conv.id,
            role=MessageRole.ASSISTANT,
            content="Worker output",
            tool_name="search",
            is_active=True,
        )
        activity = await BotActivity.create(
            id=uuid4(),
            user_id=alice.id,
            bot_conversation_id=conv.id,
            worker_conversation_id=worker_conv.id,
            target_type=BotActivityTargetType.DEFAULT_WORKER,
            target_id=bot_agent.id,
            status=BotActivityStatus.RUNNING,
            kind=BotActivityKind.TASK,
            title="Running task",
        )

        # Detail includes worker messages
        detail = await bot_endpoint.get_my_bot_activity_detail(
            activity_id=activity.id,
            current_user=alice,
        )
        assert detail["data"].worker_messages[0]["content"] == "Worker output"
        assert detail["data"].worker_messages[0]["role"] == "assistant"
        assert detail["data"].worker_messages[0]["tool_name"] == "search"

        # List without conversation_id covers optional filter branch
        listed = await bot_endpoint.list_my_bot_activities(
            conversation_id=None,
            limit=50,
            current_user=alice,
        )
        assert listed["data"].active_count == 1

        # Steer endpoint delegates to steer_bot_activity
        with patch(
            "app.api.v1.colsland.endpoints.bot.steer_bot_activity",
            new=AsyncMock(
                return_value={"mode": "steered", "activity": {"id": str(activity.id)}}
            ),
        ) as mock_steer:
            steered = await bot_endpoint.steer_my_bot_activity(
                activity_id=activity.id,
                body=bot_endpoint.BotActivitySteerIn(instruction="Add summary"),
                current_user=alice,
            )
            assert steered["data"]["mode"] == "steered"
            mock_steer.assert_awaited_once()

        # SSE stream with Redis pubsub: valid bytes event, invalid JSON, non-dict, error -> fallback + keepalive
        class FakeRequest:
            def __init__(self, checks: int):
                self._left = checks

            async def is_disconnected(self) -> bool:
                if self._left <= 0:
                    return True
                self._left -= 1
                return False

        class FakePubSub:
            def __init__(self, items):
                self._items = list(items)
                self.closed = False

            async def subscribe(self, _channel: str) -> None:
                return None

            async def get_message(self, **_kwargs):
                if not self._items:
                    return None
                item = self._items.pop(0)
                if isinstance(item, Exception):
                    raise item
                return item

            async def close(self) -> None:
                self.closed = True

        pubsub = FakePubSub(
            [
                {"data": b'{"event": "activity_patch", "data": {"id": "1"}}'},
                {"data": "not-json"},
                {"data": '{"event": "bad", "data": ["list"]}'},
                None,
                RuntimeError("redis dropped"),
            ]
        )

        class FakeRedis:
            def pubsub(self):
                return pubsub

        async def _consume(response):
            chunks = []
            async for chunk in response.body_iterator:
                chunks.append(chunk.decode() if isinstance(chunk, bytes) else chunk)
            return "".join(chunks)

        with (
            patch("app.core.redis.get_redis", new=AsyncMock(return_value=FakeRedis())),
            patch("app.api.v1.colsland.endpoints.bot.asyncio.sleep", new=AsyncMock()),
        ):
            sse_resp = await bot_endpoint.stream_my_bot_activities(
                request=FakeRequest(15),
                conversation_id=None,
                current_user=alice,
            )
            output = await _consume(sse_resp)
            assert "event: snapshot" in output
            assert "event: activity_patch" in output
            assert ": keepalive" in output

        # Redis unavailable on connect falls back to polling DB reconciliation
        call_count = {"n": 0}
        orig_load = bot_endpoint._load_activities_payload

        async def _changing_load(user_id, conv_id, *, limit=50):
            call_count["n"] += 1
            data = await orig_load(user_id, conv_id, limit=limit)
            if call_count["n"] >= 2:
                data["items"] = [{"id": "changed"}]
            return data

        with (
            patch(
                "app.core.redis.get_redis",
                new=AsyncMock(side_effect=RuntimeError("no redis")),
            ),
            patch("app.api.v1.colsland.endpoints.bot.asyncio.sleep", new=AsyncMock()),
            patch(
                "app.api.v1.colsland.endpoints.bot._load_activities_payload",
                side_effect=_changing_load,
            ),
        ):
            sse_resp2 = await bot_endpoint.stream_my_bot_activities(
                request=FakeRequest(2),
                conversation_id=conv.id,
                current_user=alice,
            )
            output2 = await _consume(sse_resp2)
            assert output2.count("event: snapshot") >= 2
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_sse_scheduled_tasks_pubsub_event_updates_reconcile_signature():
    from app.api.v1.colsland.endpoints import bot as bot_endpoint

    await _init_db()
    try:
        alice = await _create_user("alice_sse_tasks")
        _bot, bot_agent = await ensure_colsland_bot(alice)
        conv = await Conversation.create(
            id=uuid4(),
            agent_id=bot_agent.id,
            user_id=alice.id,
            title="Primary",
            is_internal_worker=False,
        )

        class FakeRequest:
            def __init__(self, checks: int):
                self._left = checks

            async def is_disconnected(self) -> bool:
                if self._left <= 0:
                    return True
                self._left -= 1
                return False

        class FakePubSub:
            def __init__(self, items):
                self._items = list(items)

            async def subscribe(self, _channel: str) -> None:
                return None

            async def get_message(self, **_kwargs):
                if not self._items:
                    return None
                return self._items.pop(0)

            async def close(self) -> None:
                return None

        class FakeRedis:
            def pubsub(self):
                return FakePubSub(
                    [
                        {
                            "data": b'{"event": "scheduled_tasks_updated", "data": {"source": "trigger", "action": "updated"}}'
                        },
                        None,
                        None,
                    ]
                )

        signature_calls = {"n": 0}

        async def _signature(_user_id, _conversation_id):
            signature_calls["n"] += 1
            return "initial" if signature_calls["n"] == 1 else "updated"

        async def _consume(response):
            chunks = []
            async for chunk in response.body_iterator:
                chunks.append(chunk.decode() if isinstance(chunk, bytes) else chunk)
            return "".join(chunks)

        with (
            patch("app.core.redis.get_redis", new=AsyncMock(return_value=FakeRedis())),
            patch.object(
                bot_endpoint,
                "_scheduled_tasks_signature",
                new=AsyncMock(side_effect=_signature),
            ),
        ):
            sse_resp = await bot_endpoint.stream_my_bot_activities(
                request=FakeRequest(3),
                conversation_id=conv.id,
                current_user=alice,
            )
            output = await _consume(sse_resp)

        assert output.count("event: scheduled_tasks_updated") == 1
        assert signature_calls["n"] >= 3
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_bot_activities_active_count_and_latest_40_worker_messages():
    from datetime import datetime, timedelta, timezone

    from app.api.v1.colsland.endpoints import bot as bot_endpoint

    await _init_db()
    try:
        alice = await _create_user("alice_hist")
        _bot, bot_agent = await ensure_colsland_bot(alice)
        conv = await Conversation.create(
            id=uuid4(),
            agent_id=bot_agent.id,
            user_id=alice.id,
            title="Primary",
            is_internal_worker=False,
        )
        worker_conv = await Conversation.create(
            id=uuid4(),
            agent_id=bot_agent.id,
            user_id=alice.id,
            title="Worker",
            is_internal_worker=True,
        )
        base_time = datetime(2026, 1, 1, 0, 0, tzinfo=timezone.utc)
        # Active activity is OLDER than 5 newer terminal activities.
        active = await BotActivity.create(
            id=uuid4(),
            user_id=alice.id,
            bot_conversation_id=conv.id,
            worker_conversation_id=worker_conv.id,
            target_type=BotActivityTargetType.DEFAULT_WORKER,
            target_id=bot_agent.id,
            status=BotActivityStatus.RUNNING,
            kind=BotActivityKind.TASK,
            title="Long running",
            created_at=base_time,
        )
        await BotActivity.filter(id=active.id).update(created_at=base_time)
        for idx in range(5):
            row = await BotActivity.create(
                id=uuid4(),
                user_id=alice.id,
                bot_conversation_id=conv.id,
                target_type=BotActivityTargetType.DEFAULT_WORKER,
                target_id=bot_agent.id,
                status=BotActivityStatus.COMPLETED,
                kind=BotActivityKind.TASK,
                title=f"Done {idx}",
            )
            await BotActivity.filter(id=row.id).update(
                created_at=base_time + timedelta(minutes=idx + 1)
            )

        listed = await bot_endpoint.list_my_bot_activities(
            conversation_id=conv.id,
            limit=2,
            current_user=alice,
        )
        assert listed["data"].active_count == 1
        assert listed["data"].items[0].id == active.id
        # 1 active + 2 bounded history rows
        assert len(listed["data"].items) == 3

        # 45 worker messages -> detail returns latest 40 in chronological order
        for idx in range(45):
            msg = await Message.create(
                id=uuid4(),
                conversation_id=worker_conv.id,
                role=MessageRole.ASSISTANT,
                content=f"msg-{idx}",
                is_active=True,
            )
            await Message.filter(id=msg.id).update(
                created_at=base_time + timedelta(seconds=idx)
            )
        detail = await bot_endpoint.get_my_bot_activity_detail(
            activity_id=active.id,
            current_user=alice,
        )
        contents = [m["content"] for m in detail["data"].worker_messages]
        assert len(contents) == 40
        assert contents[0] == "msg-5"
        assert contents[-1] == "msg-44"
    finally:
        await Tortoise.close_connections()
