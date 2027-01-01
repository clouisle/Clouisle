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
from app.models.agent import Agent, AgentStatus, Conversation, Message
from app.models.agent_run import AgentRun, AgentRunMode, AgentRunStatus
from app.models.bot_activity import BotActivity, BotActivityStatus
from app.models.bot_scheduled_event import (
    BotScheduledDelivery,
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


@pytest.mark.anyio
@pytest.mark.parametrize(
    "interruption", [OSError("temporary failure"), KeyboardInterrupt()]
)
async def test_scheduled_delivery_retries_after_schedule_commit(interruption):
    await _init_db()
    try:
        user, _, _, conv = await _create_fixture()
        scheduled_at = datetime.now(UTC) + timedelta(minutes=1)
        schedule = await svc.create_scheduled_event(
            user=user,
            bot_conversation_id=conv.id,
            title="Reminder",
            run_at=scheduled_at,
        )

        async def interrupt_after_delivery(event):
            await dispatch_bot_event(event)
            raise interruption

        with patch.object(svc, "dispatch_bot_event", interrupt_after_delivery):
            if isinstance(interruption, KeyboardInterrupt):
                with pytest.raises(KeyboardInterrupt):
                    await svc.sweep_due_bot_scheduled_events(now=scheduled_at)
            else:
                assert await svc.sweep_due_bot_scheduled_events(now=scheduled_at) == 0

        await schedule.refresh_from_db()
        assert schedule.status == BotScheduledEventStatus.COMPLETED
        occurrence = await BotScheduledDelivery.get(schedule_id=schedule.id)
        assert await svc.sweep_due_bot_scheduled_events(now=scheduled_at) == 0
        assert await svc.sweep_due_bot_scheduled_events(now=occurrence.retry_at) == 1
        assert not await BotScheduledDelivery.exists(id=occurrence.id)
        messages = await Message.filter(conversation_id=conv.id, origin="proactive")
        assert [message.id for message in messages] == [occurrence.id]
    finally:
        await Tortoise.close_connections()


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


@pytest.mark.anyio
@pytest.mark.parametrize("failure_stage", ["prepare", "publish", "worker_loss"])
async def test_scheduled_task_retries_the_same_prepared_run(failure_stage):
    from app.services.agent_run_store import claim_queued_run
    from app.services.agent_submission import RunSubmission

    await _init_db()
    try:
        user, _, agent, conv = await _create_fixture()
        due = datetime.now(UTC) + timedelta(minutes=1)
        schedule = await svc.create_scheduled_event(
            user=user,
            bot_conversation_id=conv.id,
            title="Report",
            run_at=due,
            event_type=BotEventType.PROACTIVE_TASK.value,
            instruction="Draft a report",
        )
        preparations = 0

        async def prepare(**kwargs):
            nonlocal preparations
            preparations += 1
            run = await AgentRun.create(
                agent=agent,
                conversation_id=kwargs["conversation_id"],
                user=user,
                mode=AgentRunMode.SEND,
                status=AgentRunStatus.QUEUED,
            )
            if preparations == 1 and failure_stage == "prepare":
                raise OSError("startup failure")
            return RunSubmission(
                run=run,
                payload={"run_id": str(run.id)},
                agent_id=agent.id,
                conversation_id=run.conversation_id,
                user_message_id=uuid4(),
                stream_url="",
                prepared=kwargs["chat_in"],
            )

        attempts = 0

        async def publish(payload, run):
            nonlocal attempts
            attempts += 1
            if attempts == 1 and failure_stage == "publish":
                raise OSError("broker unavailable")
            if attempts == 1 and failure_stage == "worker_loss":
                raise KeyboardInterrupt
            assert await claim_queued_run(
                run.id, expected_generation=payload["bot_dispatch_generation"]
            )
            assert (
                await claim_queued_run(
                    run.id, expected_generation=payload["bot_dispatch_generation"]
                )
                is None
            )

        with (
            patch(
                "app.services.bot_activity._resolve_target_agent",
                new=AsyncMock(return_value=agent),
            ),
            patch("app.services.agent_submission.submit_chat_run", prepare),
            patch("app.services.agent_submission.dispatch_run", publish),
        ):
            if failure_stage == "worker_loss":
                with pytest.raises(KeyboardInterrupt):
                    await svc.sweep_due_bot_scheduled_events(now=due)
            else:
                assert await svc.sweep_due_bot_scheduled_events(now=due) == 0
            delivery = await BotScheduledDelivery.get(schedule_id=schedule.id)
            if failure_stage == "prepare":
                assert not await BotActivity.exists(user_id=user.id)
                assert not await AgentRun.exists(user_id=user.id)
            else:
                pending = await BotActivity.get(user_id=user.id)
                assert pending.status == BotActivityStatus.QUEUED
                assert await AgentRun.exists(
                    id=pending.underlying_run_id, status=AgentRunStatus.QUEUED
                )
            assert await svc.sweep_due_bot_scheduled_events(now=delivery.retry_at) == 1
            # Redelivery of a pre-outbox Celery payload uses the same activity key.
            await dispatch_bot_event(BotEvent.from_dict(delivery.event))

        assert preparations == (2 if failure_stage == "prepare" else 1)
        assert attempts == (1 if failure_stage == "prepare" else 2)
        assert not await BotScheduledDelivery.exists(id=delivery.id)
        assert await BotActivity.filter(user_id=user.id).count() == 1
        assert (
            await AgentRun.filter(
                user_id=user.id, status=AgentRunStatus.RUNNING
            ).count()
            == 1
        )
    finally:
        await Tortoise.close_connections()


def test_resolve_effective_timezone_precedence(monkeypatch):
    monkeypatch.setattr(settings, "TIMEZONE", "America/New_York")

    assert svc.resolve_effective_timezone("Asia/Tokyo") == "Asia/Tokyo"
    assert svc.resolve_effective_timezone(None) == "America/New_York"
    assert svc.resolve_effective_timezone("   ") == "America/New_York"

    monkeypatch.setattr(settings, "TIMEZONE", "Invalid/Zone")
    assert svc.resolve_effective_timezone(None) == "UTC"

    monkeypatch.setattr(settings, "TIMEZONE", "/etc/passwd")
    assert svc.resolve_effective_timezone(None) == "UTC"

    for invalid in ("Bad/Timezone", "/etc/passwd", "../UTC"):
        with pytest.raises(BusinessError) as exc:
            svc.resolve_effective_timezone(invalid)
        assert exc.value.status_code == 400

    # Non-string explicit timezone must fail validation, not AttributeError.
    with pytest.raises(BusinessError) as exc:
        svc.resolve_effective_timezone(123)  # type: ignore[arg-type]
    assert exc.value.status_code == 400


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

        with patch("app.services.audit_log.AuditLogService.log", new=AsyncMock()):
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
            "app.services.bot_scheduled_events.dispatch_bot_event",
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
            "app.services.bot_scheduled_events.dispatch_bot_event",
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
        with patch("app.services.audit_log.AuditLogService.log", new=AsyncMock()):
            created = json.loads(
                await execute_coordinator_tool(
                    COORDINATOR_SCHEDULE_TOOL,
                    {
                        "title": "明日跟进任务",
                        "schedule_kind": "once",
                        "run_at": (datetime.now(UTC) + timedelta(days=1)).isoformat(),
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

        # Switch away to a sibling reply -> deactivates proactive_msg on old branch.
        alt_reply = await Message.create(
            conversation_id=conv.id,
            role=MessageRole.ASSISTANT,
            content="另一种回复",
            branch_parent_id=user_msg.id,
            round_id=uuid4(),
            round_index=1,
            round_role=MessageRoundRole.ASSISTANT_FINAL,
            is_round_canonical=True,
            is_active=True,
        )
        await activate_conversation_branch(conv.id, [user_msg, alt_reply])
        assert (await Message.get(id=proactive_msg.id)).is_active is False

        # Switching back to the original branch MUST re-activate its proactive child.
        await activate_conversation_branch(conv.id, [user_msg, reply_msg])
        assert (await Message.get(id=proactive_msg.id)).is_active is True

        # Regenerating a proactive message must keep only the selected version active.
        regenerated = await Message.create(
            conversation_id=conv.id,
            role=MessageRole.ASSISTANT,
            content="21:07 线上站会提醒（更新版）",
            parent_id=proactive_msg.id,
            version_number=2,
            branch_parent_id=reply_msg.id,
            round_id=uuid4(),
            round_index=1,
            round_role=MessageRoundRole.ASSISTANT_FINAL,
            is_round_canonical=True,
            is_active=True,
            origin="proactive",
        )
        await activate_conversation_branch(conv.id, [user_msg, reply_msg, regenerated])
        assert (await Message.get(id=regenerated.id)).is_active is True
        assert (await Message.get(id=proactive_msg.id)).is_active is False

        # When multiple unanchored injected versions share a parent, only newest activates.
        await activate_conversation_branch(conv.id, [user_msg, reply_msg])
        assert (await Message.get(id=regenerated.id)).is_active is True
        assert (await Message.get(id=proactive_msg.id)).is_active is False

        # Even if a higher version is returned before a lower version, newest wins.
        alt_v2 = await Message.create(
            conversation_id=conv.id,
            role=MessageRole.ASSISTANT,
            content="新版本提醒",
            parent_id=proactive_msg.id,
            version_number=3,
            branch_parent_id=reply_msg.id,
            round_id=uuid4(),
            round_index=1,
            round_role=MessageRoundRole.ASSISTANT_FINAL,
            is_round_canonical=True,
            is_active=True,
            origin="proactive",
        )
        alt_v1 = await Message.create(
            conversation_id=conv.id,
            role=MessageRole.ASSISTANT,
            content="旧版本提醒",
            parent_id=proactive_msg.id,
            version_number=1,
            branch_parent_id=reply_msg.id,
            round_id=uuid4(),
            round_index=1,
            round_role=MessageRoundRole.ASSISTANT_FINAL,
            is_round_canonical=True,
            is_active=True,
            origin="proactive",
        )
        await activate_conversation_branch(conv.id, [user_msg, reply_msg])
        assert (await Message.get(id=alt_v2.id)).is_active is True
        assert (await Message.get(id=alt_v1.id)).is_active is False
        assert (await Message.get(id=regenerated.id)).is_active is False
        assert (await Message.get(id=proactive_msg.id)).is_active is False
    finally:
        await Tortoise.close_connections()


def test_cron_dom_dow_or_semantics_and_dec_rollover_and_steps():
    # Both DOM and DOW restricted -> standard Vixie cron OR semantics:
    # 2026-12-30 is Wednesday (DOW=3). Restrict DOM=15 OR DOW=4 (Thu) -> 2026-12-31.
    base = datetime(2026, 12, 30, 8, 0, tzinfo=UTC)
    nxt = svc.compute_next_cron_run_at("0 9 15 * 4", "UTC", base_time=base)
    assert nxt == datetime(2026, 12, 31, 9, 0, tzinfo=UTC)

    # Dec -> Jan year rollover.
    rollover = svc.compute_next_cron_run_at(
        "0 9 2 1 *", "UTC", base_time=datetime(2026, 12, 30, 12, 0, tzinfo=UTC)
    )
    assert rollover == datetime(2027, 1, 2, 9, 0, tzinfo=UTC)

    # Step & range parsing.
    step_next = svc.compute_next_cron_run_at(
        "*/15 9-10 * * 1,3,5",
        "UTC",
        base_time=datetime(2026, 12, 30, 9, 14, tzinfo=UTC),
    )
    assert step_next == datetime(2026, 12, 30, 9, 15, tzinfo=UTC)

    # Leading-wildcard stepped DOM still uses AND matching with DOW (cronie semantics).
    wildcard_and = svc.compute_next_cron_run_at(
        "0 9 */1 * 1",
        "UTC",
        base_time=datetime(2026, 12, 28, 10, 0, tzinfo=UTC),
    )
    assert wildcard_and == datetime(2027, 1, 4, 9, 0, tzinfo=UTC)

    with pytest.raises(BusinessError):
        svc.compute_next_cron_run_at("*/0 * * * *", "UTC", base_time=base)
    with pytest.raises(BusinessError):
        svc.compute_next_cron_run_at("61 * * * *", "UTC", base_time=base)


def test_cron_dst_fallback_preserves_repeated_hour():
    # America/New_York falls back at 2026-11-01 02:00 EDT (06:00 UTC) -> 01:00 EST (fold=1).
    base = datetime(2026, 11, 1, 5, 50, tzinfo=UTC)  # 01:50 EDT
    nxt = svc.compute_next_cron_run_at(
        "*/15 * * * *", "America/New_York", base_time=base
    )
    # Must fire at 01:00 EST (06:00 UTC), NOT skip to 02:00 EST (07:00 UTC).
    assert nxt == datetime(2026, 11, 1, 6, 0, tzinfo=UTC)


def test_cron_dst_sub_hour_spring_forward():
    # Australia/Lord_Howe springs forward 30 minutes at 2026-10-04 02:00
    # (+10:30 -> +11:00), so 02:00-02:29 local does not exist and 02:30 is
    # the first valid local time in that hour.
    base = datetime(2026, 10, 3, 14, 0, tzinfo=UTC)  # 2026-10-04 00:30 +10:30
    nxt = svc.compute_next_cron_run_at(
        "30 2 * * *", "Australia/Lord_Howe", base_time=base
    )
    assert nxt == datetime(2026, 10, 3, 15, 30, tzinfo=UTC)


def test_cron_dst_sub_hour_fall_back_excludes_hour_one():
    # Australia/Lord_Howe falls back 30 minutes at 2026-04-05 02:00
    # (+11:00 -> +10:30). Excluding hour 1 must advance cleanly to 02:00 +10:30.
    base = datetime(2026, 4, 4, 13, 59, tzinfo=UTC)  # 2026-04-05 00:59 +11:00
    assert svc.compute_next_cron_run_at(
        "0 2 * * *", "Australia/Lord_Howe", base_time=base
    ) == datetime(2026, 4, 4, 15, 30, tzinfo=UTC)
    assert svc.compute_next_cron_run_at(
        "0 9 5 4 *", "Australia/Lord_Howe", base_time=base
    ) == datetime(2026, 4, 4, 22, 30, tzinfo=UTC)


def test_cron_multi_hour_dst_fallback_never_moves_backwards():
    # Antarctica/Troll falls back 2 hours at 2026-10-25 01:00 UTC
    # (+02:00 -> +00:00), repeating local 01:00-02:59.
    base = datetime(2026, 10, 25, 0, 30, tzinfo=UTC)  # 02:30 +02:00
    nxt = svc.compute_next_cron_run_at("0 2 * * *", "Antarctica/Troll", base_time=base)
    assert nxt == datetime(2026, 10, 25, 2, 0, tzinfo=UTC)
    assert nxt > base


def test_cron_multi_hour_dst_fallback_preserves_repeated_hour():
    # Local 01:00 already passed at 23:00 UTC (+02:00); its repeated
    # occurrence at 01:00 UTC (+00:00) must not be skipped.
    base = datetime(2026, 10, 24, 23, 30, tzinfo=UTC)  # 01:30 +02:00
    nxt = svc.compute_next_cron_run_at("0 1 * * *", "Antarctica/Troll", base_time=base)
    assert nxt == datetime(2026, 10, 25, 1, 0, tzinfo=UTC)
    assert nxt > base


@pytest.mark.anyio
async def test_sweep_isolates_broken_row_and_rejects_non_bot_conversation():
    await _init_db()
    try:
        user, _other, _agent, bot_conv = await _create_fixture()
        regular_agent = await Agent.create(
            name="Regular Agent",
            status=AgentStatus.PUBLISHED,
            is_colsland_bot=False,
            created_by=user,
        )
        regular_conv = await Conversation.create(
            agent=regular_agent,
            user=user,
            title="Not a bot chat",
            is_internal_worker=False,
        )

        # Reject non-Bot conversation IDs (Medium #7).
        with pytest.raises(BusinessError) as exc:
            await svc.create_scheduled_event(
                user=user,
                bot_conversation_id=regular_conv.id,
                title="bad target",
                schedule_kind=BotScheduleKind.ONCE,
                run_at=datetime.now(UTC) + timedelta(minutes=5),
            )
        assert exc.value.status_code == 404

        due = datetime.now(UTC) - timedelta(seconds=5)
        bad = await BotScheduledEvent.create(
            id=uuid4(),
            user=user,
            bot_conversation=bot_conv,
            schedule_kind=BotScheduleKind.CRON,
            cron_expr="invalid cron",
            timezone="UTC",
            event_type=BotEventType.PROACTIVE_REMINDER.value,
            title="Broken cron",
            payload={"title": "Broken cron", "content": "x"},
            status=BotScheduledEventStatus.ACTIVE,
            next_run_at=due,
        )
        good = await BotScheduledEvent.create(
            id=uuid4(),
            user=user,
            bot_conversation=bot_conv,
            schedule_kind=BotScheduleKind.ONCE,
            run_at=due,
            timezone="UTC",
            event_type=BotEventType.PROACTIVE_REMINDER.value,
            title="Good reminder",
            payload={"title": "Good reminder", "content": "ok"},
            status=BotScheduledEventStatus.ACTIVE,
            next_run_at=due,
        )

        with patch(
            "app.services.bot_scheduled_events.dispatch_bot_event",
            new=AsyncMock(),
        ) as mock_emit:
            count = await svc.sweep_due_bot_scheduled_events()

        assert count == 1
        mock_emit.assert_awaited_once()
        assert (await BotScheduledEvent.get(id=bad.id)).status == (
            BotScheduledEventStatus.PAUSED
        )
        assert (await BotScheduledEvent.get(id=bad.id)).next_run_at is None
        assert (await BotScheduledEvent.get(id=good.id)).status == (
            BotScheduledEventStatus.COMPLETED
        )
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_cancel_clears_pending_deliveries_and_sweep_skips_cancelled():
    await _init_db()
    try:
        user, _other, _agent, conv = await _create_fixture()
        now = datetime.now(UTC)

        def _event() -> dict:
            return BotEvent(
                event_type=BotEventType.PROACTIVE_REMINDER.value,
                source="scheduler",
                user_id=user.id,
                bot_conversation_id=conv.id,
                payload={"title": "Ping", "content": "Ping"},
            ).to_dict()

        with patch("app.services.audit_log.AuditLogService.log", new=AsyncMock()):
            schedule = await svc.create_scheduled_event(
                user=user,
                bot_conversation_id=conv.id,
                title="Ping",
                schedule_kind=BotScheduleKind.ONCE,
                run_at=now + timedelta(minutes=5),
            )
        delivery = await BotScheduledDelivery.create(
            id=uuid4(),
            schedule_id=schedule.id,
            event=_event(),
            retry_at=now - timedelta(seconds=1),
        )
        with patch(
            "app.services.audit_log.AuditLogService.log", new=AsyncMock()
        ) as mock_audit:
            cancelled = await svc.cancel_scheduled_event(
                event_id=schedule.id, user=user
            )
            assert cancelled.status == BotScheduledEventStatus.CANCELLED
            assert not await BotScheduledDelivery.exists(id=delivery.id)
        mock_audit.assert_awaited_once()

        # A stale pending row on a cancelled schedule must never dispatch.
        stale = await BotScheduledDelivery.create(
            id=uuid4(),
            schedule_id=schedule.id,
            event=_event(),
            retry_at=now - timedelta(seconds=1),
        )
        with patch(
            "app.services.bot_scheduled_events.dispatch_bot_event",
            new=AsyncMock(),
        ) as mock_dispatch:
            assert await svc.sweep_due_bot_scheduled_events(now=now) == 0
        mock_dispatch.assert_not_awaited()
        assert await BotScheduledDelivery.exists(id=stale.id)

        # COMPLETED schedule without pending deliveries keeps existing no-op behavior.
        completed = await BotScheduledEvent.create(
            id=uuid4(),
            user=user,
            bot_conversation=conv,
            schedule_kind=BotScheduleKind.ONCE,
            run_at=now - timedelta(minutes=1),
            timezone="UTC",
            event_type=BotEventType.PROACTIVE_REMINDER.value,
            title="Completed",
            payload={"title": "Completed", "content": "Completed"},
            status=BotScheduledEventStatus.COMPLETED,
            next_run_at=None,
            run_count=1,
        )
        with patch(
            "app.services.audit_log.AuditLogService.log", new=AsyncMock()
        ) as mock_audit:
            noop = await svc.cancel_scheduled_event(event_id=completed.id, user=user)
            assert noop.status == BotScheduledEventStatus.COMPLETED
        mock_audit.assert_not_awaited()

        pending_completed = await BotScheduledDelivery.create(
            id=uuid4(),
            schedule_id=completed.id,
            event=_event(),
            retry_at=now - timedelta(seconds=1),
        )
        with patch(
            "app.services.audit_log.AuditLogService.log", new=AsyncMock()
        ) as mock_audit:
            transitioned = await svc.cancel_scheduled_event(
                event_id=completed.id, user=user
            )
            assert transitioned.status == BotScheduledEventStatus.CANCELLED
            assert not await BotScheduledDelivery.exists(id=pending_completed.id)
        mock_audit.assert_awaited_once()
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_sweep_rechecks_claimed_delivery_after_concurrent_change():
    await _init_db()
    try:
        user, _other, _agent, conv = await _create_fixture()
        now = datetime.now(UTC)

        def _event() -> dict:
            return BotEvent(
                event_type=BotEventType.PROACTIVE_REMINDER.value,
                source="scheduler",
                user_id=user.id,
                bot_conversation_id=conv.id,
                payload={"title": "Race", "content": "Race"},
            ).to_dict()

        class _QueryAfterClaim:
            def __init__(self, queryset, after_update):
                self._queryset = queryset
                self._after_update = after_update

            def __getattr__(self, name):
                return getattr(self._queryset, name)

            async def update(self, **kwargs):
                updated = await self._queryset.update(**kwargs)
                if updated:
                    await self._after_update()
                return updated

        class _DeliveryAfterClaim:
            def __init__(self, after_update):
                self._after_update = after_update

            def filter(self, *args, **kwargs):
                return _QueryAfterClaim(
                    BotScheduledDelivery.filter(*args, **kwargs),
                    self._after_update,
                )

            def __getattr__(self, name):
                return getattr(BotScheduledDelivery, name)

        with patch("app.services.audit_log.AuditLogService.log", new=AsyncMock()):
            schedule = await svc.create_scheduled_event(
                user=user,
                bot_conversation_id=conv.id,
                title="Race",
                schedule_kind=BotScheduleKind.ONCE,
                run_at=now + timedelta(minutes=5),
            )
        delivery = await BotScheduledDelivery.create(
            id=uuid4(),
            schedule_id=schedule.id,
            event=_event(),
            retry_at=now - timedelta(seconds=1),
        )

        async def cancel_after_claim():
            await BotScheduledEvent.filter(id=schedule.id).update(
                status=BotScheduledEventStatus.CANCELLED,
                next_run_at=None,
            )

        with (
            patch.object(
                svc,
                "BotScheduledDelivery",
                _DeliveryAfterClaim(cancel_after_claim),
            ),
            patch(
                "app.services.bot_scheduled_events.dispatch_bot_event",
                new=AsyncMock(),
            ) as mock_dispatch,
        ):
            assert await svc.sweep_due_bot_scheduled_events(now=now) == 0
        mock_dispatch.assert_not_awaited()
        assert not await BotScheduledDelivery.exists(id=delivery.id)

        await BotScheduledEvent.filter(id=schedule.id).update(
            status=BotScheduledEventStatus.ACTIVE,
            next_run_at=now + timedelta(minutes=5),
        )
        deleted_delivery = await BotScheduledDelivery.create(
            id=uuid4(),
            schedule_id=schedule.id,
            event=_event(),
            retry_at=now - timedelta(seconds=1),
        )

        async def delete_after_claim():
            await BotScheduledDelivery.filter(id=deleted_delivery.id).delete()

        with (
            patch.object(
                svc,
                "BotScheduledDelivery",
                _DeliveryAfterClaim(delete_after_claim),
            ),
            patch(
                "app.services.bot_scheduled_events.dispatch_bot_event",
                new=AsyncMock(),
            ) as mock_dispatch,
        ):
            assert await svc.sweep_due_bot_scheduled_events(now=now) == 0
        mock_dispatch.assert_not_awaited()
        assert not await BotScheduledDelivery.exists(id=deleted_delivery.id)
    finally:
        await Tortoise.close_connections()


def test_sweep_due_bot_scheduled_events_task_wrapper():
    from app.tasks.bot_activity import sweep_due_bot_scheduled_events_task

    with patch(
        "app.services.bot_scheduled_events.sweep_due_bot_scheduled_events",
        new=AsyncMock(return_value=3),
    ):
        assert sweep_due_bot_scheduled_events_task.run() == {"dispatched": 3}


def test_schema_normalizes_idempotency_key():
    from app.schemas.colsland import BotScheduledEventCreateIn

    assert BotScheduledEventCreateIn(title="x").idempotency_key is None
    assert (
        BotScheduledEventCreateIn(title="x", idempotency_key="").idempotency_key is None
    )
    assert (
        BotScheduledEventCreateIn(title="x", idempotency_key="   ").idempotency_key
        is None
    )
    assert (
        BotScheduledEventCreateIn(title="x", idempotency_key=" key ").idempotency_key
        == "key"
    )


@pytest.mark.anyio
async def test_schedule_rest_endpoints():
    from app.api.v1.colsland.endpoints import bot as bot_api
    from app.schemas.colsland import BotScheduledEventCreateIn

    await _init_db()
    try:
        user, _other, bot_agent, bot_conv = await _create_fixture()
        with (
            patch(
                "app.services.colsland_bot.ensure_colsland_bot",
                new=AsyncMock(return_value=(None, bot_agent)),
            ),
            patch("app.services.audit_log.AuditLogService.log", new=AsyncMock()),
        ):
            created = await bot_api.create_my_bot_scheduled_event(
                body=BotScheduledEventCreateIn(
                    title="API reminder",
                    schedule_kind="once",
                    run_at=datetime.now(UTC) + timedelta(minutes=10),
                    content="Check in",
                ),
                current_user=user,
            )
            event_id = created["data"].id
            assert created["data"].bot_conversation_id == bot_conv.id

            listed = await bot_api.list_my_bot_scheduled_events(
                conversation_id=bot_conv.id,
                include_inactive=False,
                limit=50,
                offset=0,
                current_user=user,
            )
            assert len(listed["data"].items) == 1
            assert listed["data"].total == 1

            cancelled = await bot_api.cancel_my_bot_scheduled_event(
                event_id=event_id,
                current_user=user,
            )
            assert cancelled["data"].status == "cancelled"

            # Explicit conversation_id bypasses lookup.
            explicit = await bot_api.create_my_bot_scheduled_event(
                body=BotScheduledEventCreateIn(
                    conversation_id=bot_conv.id,
                    title="Explicit conv reminder",
                    schedule_kind="once",
                    run_at=datetime.now(UTC) + timedelta(minutes=15),
                    content="Ping",
                ),
                current_user=user,
            )
            assert explicit["data"].bot_conversation_id == bot_conv.id

        # Missing latest conversation returns 404.
        with (
            patch(
                "app.services.colsland_bot.ensure_colsland_bot",
                new=AsyncMock(return_value=(None, bot_agent)),
            ),
            patch(
                "app.api.v1.colsland.endpoints.bot._latest_conversation_id",
                new=AsyncMock(return_value=None),
            ),
        ):
            with pytest.raises(BusinessError) as exc:
                await bot_api.create_my_bot_scheduled_event(
                    body=BotScheduledEventCreateIn(
                        title="No conv",
                        schedule_kind="once",
                        run_at=datetime.now(UTC) + timedelta(minutes=10),
                        content="x",
                    ),
                    current_user=user,
                )
            assert exc.value.status_code == 404
    finally:
        await Tortoise.close_connections()


def test_parse_iso_and_cron_error_branches():
    # Z suffix and naive datetime use tz_name.
    z_dt = svc._parse_iso_to_utc("2026-12-31T08:00:00Z", "UTC")
    assert z_dt == datetime(2026, 12, 31, 8, 0, tzinfo=UTC)
    naive_dt = svc._parse_iso_to_utc("2026-12-31T16:00:00", "Asia/Shanghai")
    assert naive_dt == datetime(2026, 12, 31, 8, 0, tzinfo=UTC)
    with pytest.raises(BusinessError):
        svc._parse_iso_to_utc("not-a-date", "UTC")

    # Wrong field count, empty part, reversed range, and impossible date hitting deadline.
    with pytest.raises(BusinessError):
        svc.compute_next_cron_run_at("0 9 * *", "UTC")
    with pytest.raises(BusinessError):
        svc.compute_next_cron_run_at("1,,2 * * * *", "UTC")
    with pytest.raises(BusinessError):
        svc.compute_next_cron_run_at("5-2 * * * *", "UTC")
    with pytest.raises(BusinessError):
        svc.compute_next_cron_run_at(
            "0 9 31 2 *", "UTC", base_time=datetime(2026, 1, 1, 0, 0, tzinfo=UTC)
        )

    # Non-December month jump and cron DOW=7 (Sunday).
    nxt = svc.compute_next_cron_run_at(
        "0 9 1 6 *", "UTC", base_time=datetime(2026, 1, 10, 0, 0, tzinfo=UTC)
    )
    assert nxt == datetime(2026, 6, 1, 9, 0, tzinfo=UTC)
    sun = svc.compute_next_cron_run_at(
        "0 9 * * 7", "UTC", base_time=datetime(2026, 12, 30, 8, 0, tzinfo=UTC)
    )
    assert sun.weekday() == 6


@pytest.mark.anyio
async def test_scheduled_event_validation_idempotency_cancel_and_max_runs():
    from tortoise.exceptions import IntegrityError

    await _init_db()
    try:
        user, _other, _agent, bot_conv = await _create_fixture()
        # Blank title.
        with pytest.raises(BusinessError):
            await svc.create_scheduled_event(
                user=user,
                bot_conversation_id=bot_conv.id,
                title="   ",
            )
        # Invalid schedule_kind.
        with pytest.raises(BusinessError):
            await svc.create_scheduled_event(
                user=user,
                bot_conversation_id=bot_conv.id,
                title="bad kind",
                schedule_kind="weekly",
            )
        # Unsupported event_type.
        with pytest.raises(BusinessError):
            await svc.create_scheduled_event(
                user=user,
                bot_conversation_id=bot_conv.id,
                title="bad type",
                event_type="custom.unknown",
            )
        # ONCE missing run_at / past run_at.
        with pytest.raises(BusinessError):
            await svc.create_scheduled_event(
                user=user,
                bot_conversation_id=bot_conv.id,
                title="missing run_at",
                schedule_kind=BotScheduleKind.ONCE,
                run_at="  ",
            )
        with pytest.raises(BusinessError):
            await svc.create_scheduled_event(
                user=user,
                bot_conversation_id=bot_conv.id,
                title="past run_at",
                schedule_kind=BotScheduleKind.ONCE,
                run_at=datetime.now(UTC) - timedelta(minutes=5),
            )
        # CRON missing cron_expr.
        with pytest.raises(BusinessError):
            await svc.create_scheduled_event(
                user=user,
                bot_conversation_id=bot_conv.id,
                title="missing cron",
                schedule_kind=BotScheduleKind.CRON,
                cron_expr="  ",
            )
        # PROACTIVE_TASK missing instruction and content.
        with pytest.raises(BusinessError):
            await svc.create_scheduled_event(
                user=user,
                bot_conversation_id=bot_conv.id,
                title="empty task",
                schedule_kind=BotScheduleKind.ONCE,
                run_at=datetime.now(UTC) + timedelta(minutes=5),
                event_type=BotEventType.PROACTIVE_TASK.value,
            )
        # Non-int, bool, and < 1 max_runs values are rejected.
        for bad_max_runs in (0, -1, "2", 2.5, True):
            with pytest.raises(BusinessError) as max_exc:
                await svc.create_scheduled_event(
                    user=user,
                    bot_conversation_id=bot_conv.id,
                    title="bad max_runs",
                    schedule_kind=BotScheduleKind.CRON,
                    cron_expr="0 9 * * *",
                    max_runs=bad_max_runs,
                )
            assert max_exc.value.status_code == 400

        with patch(
            "app.services.audit_log.AuditLogService.log", new=AsyncMock()
        ) as mock_audit:
            created = await svc.create_scheduled_event(
                user=user,
                bot_conversation_id=bot_conv.id,
                title="Idempotent reminder",
                schedule_kind=BotScheduleKind.ONCE,
                run_at=datetime.now(UTC) + timedelta(minutes=5),
                idempotency_key="idem-1",
            )
            again = await svc.create_scheduled_event(
                user=user,
                bot_conversation_id=bot_conv.id,
                title="Idempotent reminder",
                schedule_kind=BotScheduleKind.ONCE,
                run_at=datetime.now(UTC) + timedelta(minutes=5),
                idempotency_key="idem-1",
            )
            assert again.id == created.id

            # Blank/whitespace idempotency keys normalize to None and never
            # collide on the nullable UNIQUE(user, idempotency_key) constraint.
            blank_first = await svc.create_scheduled_event(
                user=user,
                bot_conversation_id=bot_conv.id,
                title="Blank key one",
                schedule_kind=BotScheduleKind.ONCE,
                run_at=datetime.now(UTC) + timedelta(minutes=5),
                idempotency_key="",
            )
            blank_second = await svc.create_scheduled_event(
                user=user,
                bot_conversation_id=bot_conv.id,
                title="Blank key two",
                schedule_kind=BotScheduleKind.ONCE,
                run_at=datetime.now(UTC) + timedelta(minutes=5),
                idempotency_key="   ",
            )
            assert blank_second.id != blank_first.id
            assert blank_first.idempotency_key is None
            assert blank_second.idempotency_key is None

            # IntegrityError race falls back to existing idempotency row.
            orig_get_or_none = BotScheduledEvent.get_or_none
            lookup_calls = 0

            async def _raced_lookup(*args, **kwargs):
                nonlocal lookup_calls
                if kwargs.get("idempotency_key") == "idem-race":
                    lookup_calls += 1
                    if lookup_calls == 1:
                        return None
                    return created
                return await orig_get_or_none(*args, **kwargs)

            mock_create = AsyncMock(side_effect=IntegrityError("dup"))
            with (
                patch(
                    "app.services.bot_scheduled_events.BotScheduledEvent.get_or_none",
                    side_effect=_raced_lookup,
                ),
                patch(
                    "app.services.bot_scheduled_events.BotScheduledEvent.create",
                    new=mock_create,
                ),
            ):
                raced = await svc.create_scheduled_event(
                    user=user,
                    bot_conversation_id=bot_conv.id,
                    title="Idempotent reminder",
                    schedule_kind=BotScheduleKind.ONCE,
                    run_at=datetime.now(UTC) + timedelta(minutes=5),
                    idempotency_key="idem-race",
                )
                assert raced.id == created.id
                mock_create.assert_awaited_once()
                assert lookup_calls == 2

            # IntegrityError without idempotency_key or without matching row re-raises.
            with patch(
                "app.services.bot_scheduled_events.BotScheduledEvent.create",
                new=AsyncMock(side_effect=IntegrityError("dup")),
            ):
                with pytest.raises(IntegrityError):
                    await svc.create_scheduled_event(
                        user=user,
                        bot_conversation_id=bot_conv.id,
                        title="No key dup",
                        schedule_kind=BotScheduleKind.ONCE,
                        run_at=datetime.now(UTC) + timedelta(minutes=5),
                    )
                with pytest.raises(IntegrityError):
                    await svc.create_scheduled_event(
                        user=user,
                        bot_conversation_id=bot_conv.id,
                        title="Missing key dup",
                        schedule_kind=BotScheduleKind.ONCE,
                        run_at=datetime.now(UTC) + timedelta(minutes=5),
                        idempotency_key="nonexistent-key",
                    )

            # cancel_scheduled_event 404 and already-cancelled no-op.
            with pytest.raises(BusinessError) as not_found:
                await svc.cancel_scheduled_event(event_id=uuid4(), user=user)
            assert not_found.value.status_code == 404

            await svc.cancel_scheduled_event(event_id=created.id, user=user)
            noop = await svc.cancel_scheduled_event(event_id=created.id, user=user)
            assert noop.status == BotScheduledEventStatus.CANCELLED
            assert [
                call.kwargs.get("action") for call in mock_audit.await_args_list
            ].count("cancel_bot_scheduled_event") == 1

            # list_scheduled_events with include_inactive=True and no conversation filter.
            all_rows = await svc.list_scheduled_events(
                user_id=user.id,
                bot_conversation_id=None,
                include_inactive=True,
            )
            assert any(row.id == created.id for row in all_rows)

        # Empty sweep returns 0.
        assert await svc.sweep_due_bot_scheduled_events() == 0

        # Cron row reaching max_runs transitions to COMPLETED.
        due = datetime.now(UTC) - timedelta(seconds=5)
        limited = await BotScheduledEvent.create(
            id=uuid4(),
            user=user,
            bot_conversation=bot_conv,
            schedule_kind=BotScheduleKind.CRON,
            cron_expr="0 9 * * *",
            timezone="UTC",
            event_type=BotEventType.PROACTIVE_REMINDER.value,
            title="Last cron run",
            payload={"title": "Last cron run", "content": "final"},
            status=BotScheduledEventStatus.ACTIVE,
            next_run_at=due,
            run_count=0,
            max_runs=1,
        )
        with patch(
            "app.services.bot_scheduled_events.dispatch_bot_event", new=AsyncMock()
        ):
            assert await svc.sweep_due_bot_scheduled_events() == 1
        refreshed = await BotScheduledEvent.get(id=limited.id)
        assert refreshed.status == BotScheduledEventStatus.COMPLETED
        assert refreshed.next_run_at is None
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_scheduled_event_pagination_and_total_counts():
    from app.models.bot_scheduled_event import (
        BotScheduledEvent,
        BotScheduledEventStatus,
    )
    from app.services import bot_scheduled_events as svc

    await _init_db()
    try:
        user, _other, _agent, conv = await _create_fixture()
        base = datetime.now(UTC) + timedelta(minutes=10)
        first = await BotScheduledEvent.create(
            id=uuid4(),
            user=user,
            bot_conversation=conv,
            schedule_kind=BotScheduleKind.ONCE,
            run_at=base,
            timezone="UTC",
            event_type=BotEventType.PROACTIVE_REMINDER.value,
            title="First",
            payload={"content": "First"},
            status=BotScheduledEventStatus.ACTIVE,
            next_run_at=base,
        )
        second = await BotScheduledEvent.create(
            id=uuid4(),
            user=user,
            bot_conversation=conv,
            schedule_kind=BotScheduleKind.ONCE,
            run_at=base,
            timezone="UTC",
            event_type=BotEventType.PROACTIVE_REMINDER.value,
            title="Second",
            payload={"content": "Second"},
            status=BotScheduledEventStatus.ACTIVE,
            next_run_at=base,
        )
        cancelled = await BotScheduledEvent.create(
            id=uuid4(),
            user=user,
            bot_conversation=conv,
            schedule_kind=BotScheduleKind.ONCE,
            run_at=base,
            timezone="UTC",
            event_type=BotEventType.PROACTIVE_REMINDER.value,
            title="Cancelled",
            payload={"content": "Cancelled"},
            status=BotScheduledEventStatus.CANCELLED,
            next_run_at=None,
        )
        await BotScheduledEvent.filter(id=first.id).update(created_at=base)
        await BotScheduledEvent.filter(id=second.id).update(
            created_at=base + timedelta(seconds=1)
        )
        await BotScheduledEvent.filter(id=cancelled.id).update(
            created_at=base + timedelta(seconds=2)
        )

        page0 = await svc.list_scheduled_events(
            user_id=user.id, bot_conversation_id=conv.id, limit=1, offset=0
        )
        page1 = await svc.list_scheduled_events(
            user_id=user.id, bot_conversation_id=conv.id, limit=1, offset=1
        )
        assert [row.id for row in page0] == [second.id]
        assert [row.id for row in page1] == [first.id]
        assert (
            await svc.count_scheduled_events(
                user_id=user.id, bot_conversation_id=conv.id
            )
            == 2
        )
        assert (
            await svc.count_scheduled_events(
                user_id=user.id,
                bot_conversation_id=conv.id,
                include_inactive=True,
            )
            == 3
        )
        all_rows = await svc.list_scheduled_events(
            user_id=user.id,
            bot_conversation_id=conv.id,
            include_inactive=True,
            limit=10,
            offset=0,
        )
        assert {row.id for row in all_rows} == {first.id, second.id, cancelled.id}
    finally:
        await Tortoise.close_connections()
