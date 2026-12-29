from __future__ import annotations

from unittest.mock import AsyncMock, patch
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from tortoise import Tortoise

from app.api import deps
from app.main import app
from app.models.agent import Conversation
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
