"""Unit and integration tests for persistent scheduled Bot events."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import pytest
from tortoise import Tortoise

from app.core.config import settings
from app.models.agent import Agent, AgentStatus, Conversation
from app.models.bot_scheduled_event import (
    BotScheduledEvent,
    BotScheduledEventStatus,
    BotScheduleKind,
)
from app.models.user import User
from app.schemas.response import BusinessError
from app.services import bot_scheduled_events as svc
from app.services.bot_events import BotEvent, BotEventType, dispatch_bot_event
from app.services.colsland_bot_coordinator_tools import (
    COORDINATOR_CANCEL_SCHEDULE_TOOL,
    COORDINATOR_LIST_SCHEDULES_TOOL,
    COORDINATOR_SCHEDULE_TOOL,
    execute_coordinator_tool,
)


async def _init_db() -> None:
    await Tortoise.init(
        db_url="sqlite://:memory:",
        modules={"models": ["app.models"]},
    )
    await Tortoise.generate_schemas()


async def _create_fixture():
    suffix = uuid4().hex[:8]
    user = await User.create(
        username=f"sched_{suffix}",
        email=f"sched_{suffix}@example.com",
        hashed_password="x",
        is_active=True,
        locale="zh",
    )
    other = await User.create(
        username=f"other_{suffix}",
        email=f"other_{suffix}@example.com",
        hashed_password="x",
        is_active=True,
    )
    agent = await Agent.create(
        name=f"Bot {suffix}",
        status=AgentStatus.PUBLISHED,
        is_colsland_bot=True,
        created_by=user,
    )
    conv = await Conversation.create(
        agent=agent,
        user=user,
        title="Bot chat",
        is_internal_worker=False,
    )
    return user, other, agent, conv


def test_resolve_effective_timezone_precedence(monkeypatch):
    monkeypatch.setattr(settings, "TIMEZONE", "America/New_York")
    user_with_tz = SimpleNamespace(timezone="Europe/London")
    user_without_tz = SimpleNamespace(timezone=None)

    assert svc.resolve_effective_timezone(user_with_tz, "Asia/Tokyo") == "Asia/Tokyo"
    assert svc.resolve_effective_timezone(user_with_tz, None) == "Europe/London"
    assert svc.resolve_effective_timezone(user_without_tz, None) == "America/New_York"

    monkeypatch.setattr(settings, "TIMEZONE", "Invalid/Zone")
    assert svc.resolve_effective_timezone(user_without_tz, None) == "UTC"

    with pytest.raises(BusinessError):
        svc.resolve_effective_timezone(user_without_tz, "Bad/Timezone")


def test_compute_next_cron_run_at_respects_timezone():
    base = datetime(2026, 12, 30, 0, 30, tzinfo=UTC)  # 08:30 in Asia/Shanghai
    nxt = svc.compute_next_cron_run_at("0 9 * * *", "Asia/Shanghai", base_time=base)
    assert nxt == datetime(2026, 12, 30, 1, 0, tzinfo=UTC)

    with pytest.raises(BusinessError):
        svc.compute_next_cron_run_at("not a cron", "UTC", base_time=base)


@pytest.mark.anyio
async def test_create_list_cancel_and_sweep_once_and_cron():
    await _init_db()
    try:
        user, other, _agent, conv = await _create_fixture()
        due_time = datetime.now(UTC) + timedelta(minutes=2)

        with pytest.raises(BusinessError) as past_exc:
            await svc.create_scheduled_event(
                user=user,
                bot_conversation_id=conv.id,
                title="过去时间测试",
                schedule_kind=BotScheduleKind.ONCE,
                run_at=datetime.now(UTC) - timedelta(minutes=1),
            )
        assert past_exc.value.status_code == 400

        with patch(
            "app.services.audit_log.AuditLogService.log", new=AsyncMock()
        ):
            once_item = await svc.create_scheduled_event(
                user=user,
                bot_conversation_id=conv.id,
                title="明早 10 点会议提醒",
                schedule_kind=BotScheduleKind.ONCE,
                run_at=due_time,
                content="10 点有项目评审会，还有 15 分钟开始",
                idempotency_key="meeting:1",
            )
            # Duplicate idempotency_key returns the same row.
            dup = await svc.create_scheduled_event(
                user=user,
                bot_conversation_id=conv.id,
                title="重复",
                schedule_kind=BotScheduleKind.ONCE,
                run_at=due_time,
                idempotency_key="meeting:1",
            )
            assert dup.id == once_item.id

            cron_item = await svc.create_scheduled_event(
                user=user,
                bot_conversation_id=conv.id,
                title="每日跟进",
                schedule_kind=BotScheduleKind.CRON,
                cron_expr="0 9 * * *",
                timezone="Asia/Shanghai",
                event_type=BotEventType.PROACTIVE_TASK.value,
                instruction="检查今天的待办并主动询问进展",
                max_runs=2,
            )
            # Force cron due for sweep test.
            cron_item.next_run_at = due_time
            await cron_item.save(update_fields=["next_run_at"])

            # IDOR guard: other user cannot cancel user's event.
            with pytest.raises(BusinessError) as exc:
                await svc.cancel_scheduled_event(event_id=once_item.id, user=other)
            assert exc.value.status_code == 404

        listed = await svc.list_scheduled_events(
            user_id=user.id, bot_conversation_id=conv.id
        )
        assert {it.id for it in listed} == {once_item.id, cron_item.id}

        with patch(
            "app.services.bot_scheduled_events.emit_bot_event",
            new=AsyncMock(),
        ) as mock_emit:
            count = await svc.sweep_due_bot_scheduled_events(
                now=due_time + timedelta(seconds=1)
            )
        assert count == 2
        assert mock_emit.await_count == 2

        refreshed_once = await BotScheduledEvent.get(id=once_item.id)
        assert refreshed_once.status == BotScheduledEventStatus.COMPLETED
        assert refreshed_once.next_run_at is None
        assert refreshed_once.run_count == 1

        refreshed_cron = await BotScheduledEvent.get(id=cron_item.id)
        assert refreshed_cron.status == BotScheduledEventStatus.ACTIVE
        assert refreshed_cron.run_count == 1
        assert refreshed_cron.next_run_at is not None

        # Second sweep triggers max_runs completion.
        with patch(
            "app.services.bot_scheduled_events.emit_bot_event",
            new=AsyncMock(),
        ):
            count2 = await svc.sweep_due_bot_scheduled_events(
                now=refreshed_cron.next_run_at + timedelta(seconds=1)
            )
        assert count2 == 1
        final_cron = await BotScheduledEvent.get(id=cron_item.id)
        assert final_cron.status == BotScheduledEventStatus.COMPLETED
        assert final_cron.run_count == 2
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_proactive_task_handler_dispatches_activity():
    await _init_db()
    try:
        user, _other, _agent, conv = await _create_fixture()
        fake_activity = SimpleNamespace(id=uuid4())
        with patch(
            "app.services.bot_activity.dispatch_bot_activity",
            new=AsyncMock(return_value=fake_activity),
        ) as mock_dispatch:
            res = await dispatch_bot_event(
                BotEvent(
                    event_type=BotEventType.PROACTIVE_TASK.value,
                    user_id=user.id,
                    bot_conversation_id=conv.id,
                    payload={
                        "title": "明日跟进",
                        "instruction": "询问用户昨天的调研要不要继续推进",
                    },
                )
            )
        assert res.outcome == "dispatched"
        assert res.detail["activity_id"] == str(fake_activity.id)
        mock_dispatch.assert_awaited_once()
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_coordinator_schedule_tools_roundtrip():
    await _init_db()
    try:
        user, _other, _agent, conv = await _create_fixture()
        with patch(
            "app.services.audit_log.AuditLogService.log", new=AsyncMock()
        ):
            created = json.loads(
                await execute_coordinator_tool(
                    COORDINATOR_SCHEDULE_TOOL,
                    {
                        "title": "明日跟进任务",
                        "schedule_kind": "once",
                        "run_at": "2026-12-31T09:45:00+08:00",
                        "content": "昨天布置的报告要继续推进吗？",
                    },
                    user=user,
                    bot_conversation_id=conv.id,
                )
            )
            event_id = created["id"]
            assert created["status"] == "active"

            listed = json.loads(
                await execute_coordinator_tool(
                    COORDINATOR_LIST_SCHEDULES_TOOL,
                    {},
                    user=user,
                    bot_conversation_id=conv.id,
                )
            )
            assert len(listed["items"]) == 1

            cancelled = json.loads(
                await execute_coordinator_tool(
                    COORDINATOR_CANCEL_SCHEDULE_TOOL,
                    {"event_id": event_id},
                    user=user,
                    bot_conversation_id=conv.id,
                )
            )
            assert cancelled["status"] == "cancelled"
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_activate_branch_preserves_concurrent_proactive_message():
    from app.models.agent import Message, MessageRole, MessageRoundRole
    from app.services.message_branching import activate_conversation_branch

    await _init_db()
    try:
        user, _other, _agent, conv = await _create_fixture()
        user_msg = await Message.create(
            conversation_id=conv.id,
            role=MessageRole.USER,
            content="我等下 21:07 有站会",
            round_id=uuid4(),
            round_index=0,
            round_role=MessageRoundRole.USER_INPUT,
            is_round_canonical=True,
            is_active=True,
            origin="user",
        )
        reply_msg = await Message.create(
            conversation_id=conv.id,
            role=MessageRole.ASSISTANT,
            content="好的，21:05 我喊你。",
            branch_parent_id=user_msg.id,
            round_id=uuid4(),
            round_index=1,
            round_role=MessageRoundRole.ASSISTANT_FINAL,
            is_round_canonical=True,
            is_active=True,
        )
        proactive_msg = await Message.create(
            conversation_id=conv.id,
            role=MessageRole.ASSISTANT,
            content="21:07 的线上站会马上开始了！",
            branch_parent_id=reply_msg.id,
            round_id=uuid4(),
            round_index=1,
            round_role=MessageRoundRole.ASSISTANT_FINAL,
            is_round_canonical=True,
            is_active=True,
            origin="proactive",
        )

        # Re-activating the finishing L1 reply MUST keep its proactive child active.
        await activate_conversation_branch(conv.id, [user_msg, reply_msg])
        refreshed = await Message.get(id=proactive_msg.id)
        assert refreshed.is_active is True
    finally:
        await Tortoise.close_connections()
