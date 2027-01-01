"""Unit and integration tests for durable Colsland Bot watch triggers."""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import pytest
from tortoise import Tortoise

from app.core.bot_activity_migration import init_bot_activity_schema
from app.models.agent import Agent, AgentStatus, Conversation, Message
from app.models.bot_trigger import BotTrigger, BotTriggerDelivery, BotTriggerStatus
from app.models.user import User
from app.schemas.response import BusinessError
from app.services import bot_triggers as svc
from app.services.bot_events import (
    BotEvent,
    BotEventSource,
    BotEventType,
    dispatch_bot_event,
)
from app.services.colsland_bot_coordinator_tools import (
    COORDINATOR_CANCEL_TRIGGER_TOOL,
    COORDINATOR_CREATE_TRIGGER_TOOL,
    COORDINATOR_LIST_TRIGGERS_TOOL,
    execute_coordinator_tool,
    get_coordinator_tool_display_names,
    is_colsland_bot_coordinator_tool,
)


async def _init_db() -> None:
    await Tortoise.init(
        db_url="sqlite://:memory:",
        modules={"models": ["app.models"]},
    )
    await Tortoise.generate_schemas()


async def _create_fixture():
    user = await User.create(
        id=uuid4(),
        username=f"user-{uuid4().hex[:8]}",
        email=f"{uuid4().hex[:8]}@example.com",
        hashed_password="x",
        is_active=True,
    )
    agent = await Agent.create(
        id=uuid4(),
        name="Personal Bot",
        status=AgentStatus.PUBLISHED,
        is_colsland_bot=True,
    )
    conv = await Conversation.create(
        id=uuid4(),
        agent=agent,
        user=user,
        title="Bot Chat",
        is_internal_worker=False,
    )
    return user, agent, conv


def _price_rule(*, delivery_mode: str = "template", instruction: str | None = None):
    delivery: dict = {"mode": delivery_mode}
    if instruction:
        delivery["instruction"] = instruction
    return {
        "source": {
            "url": "https://api.example.com/item",
            "headers": {"Authorization": "Bearer top-secret"},
        },
        "extract": {"mode": "json_path", "path": "price"},
        "condition": {"type": "changed"},
        "delivery": delivery,
    }


@pytest.mark.anyio
async def test_auto_paused_schedule_resumes_and_runs_without_a_chat_message():
    from app.api.v1.colsland.endpoints.bot import resume_my_bot_scheduled_event
    from app.models.bot_scheduled_event import (
        BotScheduledEvent,
        BotScheduledEventStatus,
    )
    from app.services.bot_scheduled_events import sweep_due_bot_scheduled_events
    from app.services.colsland_bot_coordinator_tools import (
        COORDINATOR_RESUME_SCHEDULE_TOOL,
    )

    await _init_db()
    try:
        user, _, conv = await _create_fixture()
        other_user, _, _ = await _create_fixture()
        current = datetime.now(UTC)
        policy = svc.BotTriggerPolicy(inactive_grace_hours=0)
        schedule = await BotScheduledEvent.create(
            user=user,
            bot_conversation=conv,
            title="Daily check",
            schedule_kind="cron",
            cron_expr="0 9 * * *",
            timezone="UTC",
            next_run_at=current,
            run_count=2,
            max_runs=4,
            payload={"content": "Check", "_inactive_warned_at": current.isoformat()},
        )
        await BotScheduledEvent.filter(id=schedule.id).update(
            created_at=current - timedelta(days=45)
        )
        with (
            patch.object(
                svc, "get_bot_trigger_policy", new=AsyncMock(return_value=policy)
            ),
            patch.object(svc, "emit_bot_event", new=AsyncMock()),
            patch("app.services.bot_scheduled_events.now_utc", return_value=current),
            patch(
                "app.services.bot_scheduled_events.dispatch_bot_event", new=AsyncMock()
            ) as dispatch,
            patch.object(
                svc, "notify_scheduled_tasks_updated", new=AsyncMock()
            ) as notify,
        ):
            assert await sweep_due_bot_scheduled_events(now=current) == 0
            await schedule.refresh_from_db()
            assert schedule.status == BotScheduledEventStatus.PAUSED
            assert schedule.next_run_at is None
            with pytest.raises(BusinessError) as exc:
                await resume_my_bot_scheduled_event(
                    schedule.id, current_user=other_user
                )
            assert exc.value.status_code == 404

            result = json.loads(
                await execute_coordinator_tool(
                    COORDINATOR_RESUME_SCHEDULE_TOOL,
                    {"event_id": str(schedule.id)},
                    user=user,
                    bot_conversation_id=conv.id,
                )
            )
            assert result["status"] == "active"
            assert result["run_count"] == 2
            assert result["payload"] == {"content": "Check"}
            await schedule.refresh_from_db()
            assert schedule.next_run_at is not None and schedule.next_run_at > current
            assert "_inactive_warned_at" not in schedule.payload
            notify.assert_awaited_with(
                user.id,
                conv.id,
                source="schedule",
                action="resumed",
                item_id=schedule.id,
            )
            assert await sweep_due_bot_scheduled_events(now=schedule.next_run_at) == 1
            assert dispatch.await_args.args[0].payload == {"content": "Check"}
            await schedule.refresh_from_db()
            assert schedule.run_count == 3
            assert schedule.status == BotScheduledEventStatus.ACTIVE
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_script_sweep_caps_concurrency_without_blocking_rule_slots():
    await _init_db()
    try:
        user, _, conv = await _create_fixture()
        current = datetime.now(UTC)
        scripts = [
            await BotTrigger.create(
                user=user,
                bot_conversation=conv,
                title=f"Script {index}",
                kind="script",
                interval_seconds=900,
                next_run_at=current - timedelta(seconds=1),
            )
            for index in range(5)
        ]
        rule = await BotTrigger.create(
            user=user,
            bot_conversation=conv,
            title="Rule",
            interval_seconds=900,
            next_run_at=current,
        )
        rule_started = asyncio.Event()
        evaluated = set()
        completed_scripts = set()
        active_scripts = peak = 0

        async def evaluate(*, row, **_kwargs):
            nonlocal active_scripts, peak
            evaluated.add(row.id)
            if row.id == rule.id:
                rule_started.set()
                return 0
            active_scripts += 1
            peak = max(peak, active_scripts)
            try:
                await asyncio.wait_for(rule_started.wait(), timeout=2)
                await asyncio.sleep(0)
                completed_scripts.add(row.id)
                return 0
            finally:
                active_scripts -= 1

        with patch.object(svc, "_evaluate_and_emit_claimed_trigger", new=evaluate):
            await svc.sweep_due_bot_triggers(now=current, limit=6, concurrency=5)
        assert peak == svc.DEFAULT_SCRIPT_CONCURRENCY
        assert evaluated == {rule.id, *(row.id for row in scripts)}
        assert completed_scripts == {row.id for row in scripts}
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
@pytest.mark.parametrize("fetch_fails", [False, True])
async def test_update_during_evaluation_discards_stale_result_even_with_same_lease(
    fetch_fails,
):
    await _init_db()
    try:
        user, _, conv = await _create_fixture()
        current = datetime.now(UTC)
        trigger = await svc.create_bot_trigger(
            user=user,
            bot_conversation_id=conv.id,
            title="Price watch",
            rule_config=_price_rule()
            | {"guard": {"emit_on_first_run": True, "fail_threshold": 1}},
            dry_run=False,
        )
        await BotTrigger.filter(id=trigger.id).update(next_run_at=current)
        lease = svc._compute_row_lease_until(trigger, current, svc.BotTriggerPolicy())

        async def fetch_after_update(_source):
            # Force the new next_run_at to equal the lease to exercise the updated_at guard.
            with patch.object(svc, "_compute_next_run_at", return_value=lease):
                await svc.update_bot_trigger(
                    trigger_id=trigger.id, user=user, max_triggers=1
                )
            if fetch_fails:
                raise RuntimeError("old fetch failed")
            return {"price": 10}, ""

        with (
            patch.object(svc, "fetch_rule_source", new=fetch_after_update),
            patch.object(svc, "emit_bot_event", new=AsyncMock()) as emit,
        ):
            assert await svc.sweep_due_bot_triggers(now=current) == 0
            emit.assert_not_awaited()
        await trigger.refresh_from_db()
        assert trigger.status == BotTriggerStatus.ACTIVE
        assert trigger.max_triggers == 1
        assert trigger.next_run_at == lease
        assert (
            trigger.run_count
            == trigger.trigger_count
            == trigger.consecutive_failures
            == 0
        )
        assert not await BotTriggerDelivery.filter(trigger_id=trigger.id).exists()

        with (
            patch.object(
                svc,
                "fetch_rule_source",
                new=AsyncMock(return_value=({"price": 10}, "")),
            ),
            patch.object(svc, "emit_bot_event", new=AsyncMock()) as emit,
        ):
            assert await svc.sweep_due_bot_triggers(now=lease) == 1
            emit.assert_awaited_once()
        await trigger.refresh_from_db()
        assert trigger.status == BotTriggerStatus.COMPLETED
        assert trigger.trigger_count == 1
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_disabled_owner_rules_do_not_run_and_do_not_consume_sweep_budget():
    await _init_db()
    try:
        disabled, _, disabled_conv = await _create_fixture()
        active, _, active_conv = await _create_fixture()
        current = datetime.now(UTC)
        disabled_rule = await svc.create_bot_trigger(
            user=disabled,
            bot_conversation_id=disabled_conv.id,
            title="Disabled owner",
            rule_config=_price_rule(),
            dry_run=False,
        )
        active_rule = await svc.create_bot_trigger(
            user=active,
            bot_conversation_id=active_conv.id,
            title="Active owner",
            rule_config=_price_rule(),
            dry_run=False,
        )
        disabled_due = current - timedelta(seconds=1)
        await BotTrigger.filter(id=disabled_rule.id).update(next_run_at=disabled_due)
        await BotTrigger.filter(id=active_rule.id).update(next_run_at=current)
        await User.filter(id=disabled.id).update(is_active=False)
        with patch.object(
            svc, "fetch_rule_source", new=AsyncMock(return_value=({"price": 10}, ""))
        ) as fetch:
            await svc.sweep_due_bot_triggers(now=current, limit=1)
            fetch.assert_awaited_once()
        await disabled_rule.refresh_from_db()
        await active_rule.refresh_from_db()
        assert (
            disabled_rule.run_count == 0 and disabled_rule.next_run_at == disabled_due
        )
        assert active_rule.run_count == 1
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_rule_config_audit_tracks_sensitive_updates_without_recording_values():
    from app.models.audit_log import AuditLog

    await _init_db()
    try:
        user, _, conv = await _create_fixture()
        item = await svc.create_bot_trigger(
            user=user,
            bot_conversation_id=conv.id,
            title="Price watch",
            rule_config=_price_rule(),
            timezone="UTC",
            dry_run=False,
        )
        source = {
            "url": "https://api.example.com/item?token=private-query",
            "method": "POST",
            "headers": {"Authorization": "Bearer private-header"},
            "body": {"session": "private-body"},
        }
        await svc.update_bot_trigger(
            trigger_id=item.id,
            user=user,
            rule_config=_price_rule() | {"source": source},
            timezone="Asia/Shanghai",
            expires_at=datetime.now(UTC) + timedelta(days=1),
        )
        audit = await AuditLog.get(resource_id=item.id, action="update_bot_trigger")
        assert audit.changes is not None
        assert audit.changes["before"]["rule_config.source.method"] == "GET"
        assert audit.changes["after"]["rule_config.source.method"] == "POST"
        assert audit.changes["after"]["timezone"] == "Asia/Shanghai"
        assert audit.changes["after"]["expires_at"]
        for field in ("url", "headers", "body"):
            assert (
                audit.changes["after"][f"rule_config.source.{field}"] == "*** (updated)"
            )
        assert "private-" not in json.dumps(audit.changes)
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_migration_creates_bot_triggers_table_idempotently():
    await _init_db()
    try:
        conn = Tortoise.get_connection("default")
        await conn.execute_query("DROP TABLE IF EXISTS bot_triggers")
        await init_bot_activity_schema()
        await init_bot_activity_schema()
        _, rows = await conn.execute_query(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='bot_triggers'"
        )
        assert len(rows) == 1
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_create_dry_run_list_pause_resume_cancel_and_validation():
    await _init_db()
    try:
        user, _agent, conv = await _create_fixture()
        other_user, _, _ = await _create_fixture()

        with patch(
            "app.services.bot_triggers.fetch_rule_source",
            new=AsyncMock(return_value=({"price": 199}, '{"price":199}')),
        ):
            preview = await svc.dry_run_bot_trigger_rule(
                title="GPU Price",
                rule_config=_price_rule(),
            )
            assert preview["ok"] is True
            assert preview["is_baseline"] is True
            assert preview["would_emit"] is False
            assert preview["extracted_preview"] == 199

            trigger = await svc.create_bot_trigger(
                user=user,
                bot_conversation_id=conv.id,
                title="GPU Price",
                rule_config=_price_rule(),
                interval_seconds=900,
                cooldown_seconds=60,
                max_triggers=2,
                idempotency_key="gpu-watch",
                dry_run=True,
            )
            assert trigger.last_status == "baseline"
            assert trigger.state == {"initialized": True, "value": 199}

            # Idempotent create returns existing row
            same = await svc.create_bot_trigger(
                user=user,
                bot_conversation_id=conv.id,
                title="GPU Price Duplicate",
                rule_config=_price_rule(),
                idempotency_key="gpu-watch",
                dry_run=False,
            )
            assert same.id == trigger.id

        # Serialized output masks sensitive headers
        serialized = svc.serialize_bot_trigger(trigger)
        assert serialized["rule_config"]["source"]["headers"]["Authorization"] == "***"

        # Cron mode create without dry-run
        cron_trigger = await svc.create_bot_trigger(
            user=user,
            bot_conversation_id=conv.id,
            title="Daily Hot",
            rule_config=_price_rule(),
            schedule_mode="cron",
            cron_expr="0 9 * * *",
            timezone="UTC",
            dry_run=False,
        )
        assert cron_trigger.schedule_mode == "cron"
        assert cron_trigger.interval_seconds is None

        # Multi-tenant isolation
        assert await svc.list_bot_triggers(user_id=other_user.id) == []
        assert (
            len(
                await svc.list_bot_triggers(
                    user_id=user.id, bot_conversation_id=conv.id
                )
            )
            == 2
        )

        with pytest.raises(BusinessError):
            await svc.pause_bot_trigger(trigger_id=trigger.id, user=other_user)

        paused = await svc.pause_bot_trigger(trigger_id=trigger.id, user=user)
        assert paused.status == BotTriggerStatus.PAUSED
        assert paused.next_run_at is None
        # Idempotent pause
        assert (
            await svc.pause_bot_trigger(trigger_id=trigger.id, user=user)
        ).status == BotTriggerStatus.PAUSED

        resumed = await svc.resume_bot_trigger(trigger_id=trigger.id, user=user)
        assert resumed.status == BotTriggerStatus.ACTIVE
        assert resumed.next_run_at is not None

        cancelled = await svc.cancel_bot_trigger(trigger_id=trigger.id, user=user)
        assert cancelled.status == BotTriggerStatus.CANCELLED
        assert cancelled.next_run_at is None

        # Cannot resume after cancel
        with pytest.raises(BusinessError):
            await svc.resume_bot_trigger(trigger_id=trigger.id, user=user)

        # Inactive excluded by default, included when requested
        assert len(await svc.list_bot_triggers(user_id=user.id)) == 1
        assert (
            len(await svc.list_bot_triggers(user_id=user.id, include_inactive=True))
            == 2
        )

        # Validation errors
        for kwargs in [
            {"title": "   ", "rule_config": _price_rule()},
            {"title": "T", "rule_config": _price_rule(), "schedule_mode": "weekly"},
            {"title": "T", "rule_config": _price_rule(), "interval_seconds": 300},
            {
                "title": "T",
                "rule_config": _price_rule(),
                "schedule_mode": "cron",
                "cron_expr": "* * * * *",
            },
            {
                "title": "T",
                "rule_config": _price_rule(),
                "schedule_mode": "cron",
                "cron_expr": "*/5 * * * *",
            },
            {
                "title": "T",
                "rule_config": _price_rule(),
                "schedule_mode": "cron",
                "cron_expr": "",
            },
            {"title": "T", "rule_config": _price_rule(), "max_triggers": 0},
            {"title": "T", "rule_config": _price_rule(), "cooldown_seconds": -1},
            {
                "title": "T",
                "rule_config": _price_rule(),
                "expires_at": (datetime.now(UTC) - timedelta(hours=1)).isoformat(),
            },
            {
                "title": "T",
                "rule_config": _price_rule(),
                "expires_at": "not-a-date",
            },
        ]:
            with pytest.raises(BusinessError):
                await svc.create_bot_trigger(
                    user=user, bot_conversation_id=conv.id, dry_run=False, **kwargs
                )

        # Dry-run failure surfaces as BusinessError
        with (
            patch(
                "app.services.bot_triggers.fetch_rule_source",
                new=AsyncMock(side_effect=RuntimeError("boom")),
            ),
            pytest.raises(BusinessError),
        ):
            await svc.create_bot_trigger(
                user=user,
                bot_conversation_id=conv.id,
                title="Fail",
                rule_config=_price_rule(),
                dry_run=True,
            )

        # Non-owned conversation rejected
        with pytest.raises(BusinessError):
            await svc.create_bot_trigger(
                user=other_user,
                bot_conversation_id=conv.id,
                title="IDOR",
                rule_config=_price_rule(),
                dry_run=False,
            )
    finally:
        await Tortoise.close_connections()


async def _dispatch_inline(ev, **_kw):
    return await dispatch_bot_event(ev)


@pytest.mark.anyio
async def test_sweep_zero_llm_unchanged_triggered_cooldown_max_and_expiry():
    await _init_db()
    try:
        user, _agent, conv = await _create_fixture()
        now = datetime.now(UTC)

        with patch(
            "app.services.bot_triggers.fetch_rule_source",
            new=AsyncMock(return_value=({"price": 100}, "")),
        ):
            trigger = await svc.create_bot_trigger(
                user=user,
                bot_conversation_id=conv.id,
                title="Item Price",
                rule_config=_price_rule(),
                interval_seconds=900,
                cooldown_seconds=120,
                max_triggers=2,
                dry_run=True,
            )

        # Make due: unchanged value emits nothing (0 messages)
        await BotTrigger.filter(id=trigger.id).update(
            next_run_at=now - timedelta(seconds=1)
        )
        with patch(
            "app.services.bot_triggers.fetch_rule_source",
            new=AsyncMock(return_value=({"price": 100}, "")),
        ):
            assert await svc.sweep_due_bot_triggers(now=now) == 0
        t = await BotTrigger.get(id=trigger.id)
        assert t.last_status == "unchanged"
        assert await Message.filter(conversation_id=conv.id).count() == 0

        # Price drops to 90 -> emits proactive message directly (0 LLM)
        await BotTrigger.filter(id=trigger.id).update(next_run_at=now)
        with (
            patch(
                "app.services.bot_triggers.fetch_rule_source",
                new=AsyncMock(return_value=({"price": 90}, "")),
            ),
            patch(
                "app.services.bot_triggers.emit_bot_event",
                new=AsyncMock(side_effect=_dispatch_inline),
            ),
        ):
            assert await svc.sweep_due_bot_triggers(now=now + timedelta(seconds=5)) == 1
        msgs = await Message.filter(conversation_id=conv.id).all()
        assert len(msgs) == 1
        assert msgs[0].origin == "proactive"
        assert "100 -> 90" in msgs[0].content

        # Change again inside cooldown -> suppressed
        await BotTrigger.filter(id=trigger.id).update(next_run_at=now)
        with patch(
            "app.services.bot_triggers.fetch_rule_source",
            new=AsyncMock(return_value=({"price": 80}, "")),
        ):
            assert (
                await svc.sweep_due_bot_triggers(now=now + timedelta(seconds=30)) == 0
            )
        assert (await BotTrigger.get(id=trigger.id)).last_status == "cooldown"

        # Change after cooldown -> 2nd trigger hits max_triggers and completes
        await BotTrigger.filter(id=trigger.id).update(next_run_at=now)
        with (
            patch(
                "app.services.bot_triggers.fetch_rule_source",
                new=AsyncMock(return_value=({"price": 70}, "")),
            ),
            patch(
                "app.services.bot_triggers.emit_bot_event",
                new=AsyncMock(side_effect=_dispatch_inline),
            ),
        ):
            assert (
                await svc.sweep_due_bot_triggers(now=now + timedelta(seconds=200)) == 1
            )
        t = await BotTrigger.get(id=trigger.id)
        assert t.status == BotTriggerStatus.COMPLETED
        assert t.next_run_at is None
        assert t.trigger_count == 2

        # Expired trigger completes without fetching
        expired = await svc.create_bot_trigger(
            user=user,
            bot_conversation_id=conv.id,
            title="Expired Watch",
            rule_config=_price_rule(),
            expires_at=now + timedelta(hours=1),
            dry_run=False,
        )
        await BotTrigger.filter(id=expired.id).update(next_run_at=now)
        assert await svc.sweep_due_bot_triggers(now=now + timedelta(hours=2)) == 0
        exp_after = await BotTrigger.get(id=expired.id)
        assert exp_after.status == BotTriggerStatus.COMPLETED
        assert exp_after.last_status == "expired"
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_sweep_consecutive_failures_auto_pauses_and_alerts():
    await _init_db()
    try:
        user, _agent, conv = await _create_fixture()
        now = datetime.now(UTC)
        cfg = _price_rule()
        cfg["guard"] = {"fail_threshold": 2}
        trigger = await svc.create_bot_trigger(
            user=user,
            bot_conversation_id=conv.id,
            title="Broken API",
            rule_config=cfg,
            interval_seconds=900,
            dry_run=False,
        )

        # First failure backs off and stays active
        await BotTrigger.filter(id=trigger.id).update(next_run_at=now)
        with patch(
            "app.services.bot_triggers.fetch_rule_source",
            new=AsyncMock(side_effect=RuntimeError("HTTP 500")),
        ):
            assert await svc.sweep_due_bot_triggers(now=now) == 0
        t1 = await BotTrigger.get(id=trigger.id)
        assert t1.status == BotTriggerStatus.ACTIVE
        assert t1.consecutive_failures == 1

        # Failure alert routes through bot mode (with fallback content when LLM unavailable)
        await BotTrigger.filter(id=trigger.id).update(next_run_at=now)
        with (
            patch(
                "app.services.bot_triggers.fetch_rule_source",
                new=AsyncMock(side_effect=RuntimeError("HTTP 500")),
            ),
            patch(
                "app.services.bot_triggers.emit_bot_event",
                new=AsyncMock(side_effect=_dispatch_inline),
            ) as mock_emit,
            patch(
                "app.services.bot_activity.synthesize_coordinator_trigger_reply",
                new=AsyncMock(
                    return_value=(
                        "你的监控规则「Broken API」连续失败 2 次，我已经先帮你暂停了。",
                        "test-model",
                        {"prompt": 50, "completion": 20},
                        120,
                    )
                ),
            ) as mock_synth,
        ):
            assert await svc.sweep_due_bot_triggers(now=now + timedelta(minutes=1)) == 1
        assert mock_emit.await_args.kwargs["inline_fallback"] is False
        assert mock_emit.await_args.args[0].idempotency_key.endswith(":failed:2")
        t2 = await BotTrigger.get(id=trigger.id)
        assert t2.status == BotTriggerStatus.PAUSED
        assert t2.next_run_at is None
        msgs = await Message.filter(conversation_id=conv.id).all()
        assert len(msgs) == 1
        assert "我已经先帮你暂停了" in msgs[0].content
        assert mock_synth.await_args.kwargs["kind"] == "trigger_failed"
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_external_trigger_handler_agent_mode_and_guard_cases():
    await _init_db()
    try:
        user, _agent, conv = await _create_fixture()

        # Non-trigger source keeps default ignored behavior
        ignored = await dispatch_bot_event(
            BotEvent(
                event_type=BotEventType.EXTERNAL_TRIGGER, source=BotEventSource.EXTERNAL
            )
        )
        assert ignored.outcome == "ignored"

        # Incomplete payload skipped
        skipped = await dispatch_bot_event(
            BotEvent(
                event_type=BotEventType.EXTERNAL_TRIGGER, source=BotEventSource.TRIGGER
            )
        )
        assert skipped.outcome == "skipped"

        # Empty template content skipped
        empty = await dispatch_bot_event(
            BotEvent(
                event_type=BotEventType.EXTERNAL_TRIGGER,
                source=BotEventSource.TRIGGER,
                user_id=user.id,
                bot_conversation_id=conv.id,
                payload={"delivery_mode": "template", "content": ""},
            )
        )
        assert empty.outcome == "skipped"

        # Agent delivery mode dispatches BotActivity with structured diff
        fake_activity = type("Act", (), {"id": uuid4()})()
        with (
            patch(
                "app.services.bot_activity.dispatch_bot_activity",
                new=AsyncMock(return_value=fake_activity),
            ) as mock_dispatch,
            patch(
                "app.services.bot_activity.dispatch_prepared_bot_activity",
                new=AsyncMock(),
            ) as mock_prepared,
        ):
            res = await dispatch_bot_event(
                BotEvent(
                    event_type=BotEventType.EXTERNAL_TRIGGER,
                    source=BotEventSource.TRIGGER,
                    user_id=user.id,
                    bot_conversation_id=conv.id,
                    idempotency_key="trigger:1:1",
                    payload={
                        "kind": "trigger_matched",
                        "delivery_mode": "agent",
                        "title": "Model Change",
                        "content": "Added (1): acme/x",
                        "instruction": "Compare against my config",
                        "diff": {"added": ["acme/x"]},
                    },
                )
            )
        assert res.outcome == "dispatched"
        assert res.detail["activity_id"] == str(fake_activity.id)
        assert "acme/x" in mock_dispatch.await_args.kwargs["instruction"]
        assert mock_dispatch.await_args.kwargs["defer_dispatch"] is True
        mock_prepared.assert_awaited_once_with(fake_activity)

        # Bot delivery mode hands fired event to coordinator Bot synthesis
        with patch(
            "app.services.bot_activity.synthesize_coordinator_trigger_reply",
            new=AsyncMock(
                return_value=(
                    "检测到新模型 acme/x 上线了。",
                    "gpt-test",
                    {"prompt": 40, "completion": 15},
                    95,
                )
            ),
        ) as mock_synth:
            bot_res = await dispatch_bot_event(
                BotEvent(
                    event_type=BotEventType.EXTERNAL_TRIGGER,
                    source=BotEventSource.TRIGGER,
                    user_id=user.id,
                    bot_conversation_id=conv.id,
                    payload={
                        "kind": "trigger_matched",
                        "delivery_mode": "bot",
                        "title": "Model Change",
                        "content": "Added (1): acme/x",
                        "diff": {"added": ["acme/x"]},
                    },
                )
            )
        assert bot_res.outcome == "delivered"
        assert bot_res.detail["delivery_mode"] == "bot"
        assert mock_synth.await_args.kwargs["title"] == "Model Change"
        bot_msg = await Message.get(id=bot_res.detail["message_id"])
        assert bot_msg.origin == "proactive"
        assert bot_msg.content == "检测到新模型 acme/x 上线了。"
        assert bot_msg.model_used == "gpt-test"
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_coordinator_watch_rule_tools():
    await _init_db()
    try:
        user, _agent, conv = await _create_fixture()
        assert is_colsland_bot_coordinator_tool(COORDINATOR_CREATE_TRIGGER_TOOL)
        assert COORDINATOR_CREATE_TRIGGER_TOOL in get_coordinator_tool_display_names(
            "zh"
        )
        assert COORDINATOR_CREATE_TRIGGER_TOOL in get_coordinator_tool_display_names(
            "en"
        )

        created_raw = await execute_coordinator_tool(
            tool_name=COORDINATOR_CREATE_TRIGGER_TOOL,
            arguments={
                "title": "API Watch",
                "rule_config": _price_rule(),
                "dry_run": False,
            },
            user=user,
            bot_conversation_id=conv.id,
        )
        created = json.loads(created_raw)
        assert created["ok"] is True
        assert created["title"] == "API Watch"
        assert created["action"] == "created"
        assert "rule_config" not in created

        listed_raw = await execute_coordinator_tool(
            tool_name=COORDINATOR_LIST_TRIGGERS_TOOL,
            arguments={},
            user=user,
            bot_conversation_id=conv.id,
        )
        listed = json.loads(listed_raw)
        assert len(listed["items"]) == 1
        assert listed["items"][0]["interval_seconds"] == 1800
        assert (
            listed["items"][0]["rule_config"]["source"]["headers"]["Authorization"]
            == "***"
        )

        cancelled_raw = await execute_coordinator_tool(
            tool_name=COORDINATOR_CANCEL_TRIGGER_TOOL,
            arguments={"trigger_id": created["id"]},
            user=user,
            bot_conversation_id=conv.id,
        )
        assert json.loads(cancelled_raw)["status"] == "cancelled"

        # Guard cases
        assert "error" in json.loads(
            await execute_coordinator_tool(
                tool_name=COORDINATOR_CREATE_TRIGGER_TOOL,
                arguments={"title": "X", "rule_config": _price_rule()},
                user=user,
                bot_conversation_id=None,
            )
        )
        assert "error" in json.loads(
            await execute_coordinator_tool(
                tool_name=COORDINATOR_CREATE_TRIGGER_TOOL,
                arguments={"title": "X", "rule_config": "bad"},
                user=user,
                bot_conversation_id=conv.id,
            )
        )
        assert "error" in json.loads(
            await execute_coordinator_tool(
                tool_name=COORDINATOR_CANCEL_TRIGGER_TOOL,
                arguments={},
                user=user,
                bot_conversation_id=conv.id,
            )
        )
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_trigger_edge_cases_for_high_coverage():
    await _init_db()
    try:
        user, _agent, conv = await _create_fixture()
        now = datetime.now(UTC)

        # expires_at parsing with Z suffix and naive timestamp
        assert svc._normalize_optional_utc(None, "UTC") is None
        assert svc._normalize_optional_utc("2099-01-01T00:00:00Z", "UTC") is not None
        assert svc._normalize_optional_utc("2099-01-01T00:00:00", "UTC") is not None

        # dry_run propagates BusinessError directly (e.g., SSRF block)
        with (
            patch(
                "app.services.bot_triggers.fetch_rule_source",
                new=AsyncMock(
                    side_effect=BusinessError(msg_key="http_tool_url_host_not_allowed")
                ),
            ),
            pytest.raises(BusinessError),
        ):
            await svc.create_bot_trigger(
                user=user,
                bot_conversation_id=conv.id,
                title="SSRF Blocked",
                rule_config=_price_rule(),
                dry_run=True,
            )

        # dry_run for dedup_new (emit_on_first_run=True) leaves state empty so first run delivers
        dedup_cfg = {
            "source": {"url": "https://news.example.com/hot"},
            "extract": {"mode": "json_list", "path": "items", "id_field": "id"},
            "condition": {"type": "dedup_new"},
        }
        with patch(
            "app.services.bot_triggers.fetch_rule_source",
            new=AsyncMock(return_value=({"items": [{"id": "1", "title": "Hot"}]}, "")),
        ):
            hot = await svc.create_bot_trigger(
                user=user,
                bot_conversation_id=conv.id,
                title="Hot Feed",
                rule_config=dedup_cfg,
                dry_run=True,
            )
        assert hot.state == {}

        # Sweep baseline branch when created with dry_run=False
        base_trigger = await svc.create_bot_trigger(
            user=user,
            bot_conversation_id=conv.id,
            title="Baseline On Sweep",
            rule_config=_price_rule(),
            dry_run=False,
        )
        await BotTrigger.filter(id=base_trigger.id).update(next_run_at=now)
        with patch(
            "app.services.bot_triggers.fetch_rule_source",
            new=AsyncMock(return_value=({"price": 50}, "")),
        ):
            assert await svc.sweep_due_bot_triggers(now=now) == 0
        assert (await BotTrigger.get(id=base_trigger.id)).last_status == "baseline"

        # Dispatch error is logged without crashing sweep
        await BotTrigger.filter(id=base_trigger.id).update(next_run_at=now)
        with (
            patch(
                "app.services.bot_triggers.fetch_rule_source",
                new=AsyncMock(return_value=({"price": 45}, "")),
            ),
            patch(
                "app.services.bot_triggers.emit_bot_event",
                new=AsyncMock(side_effect=RuntimeError("bus error")),
            ),
        ):
            assert (
                await svc.sweep_due_bot_triggers(now=now + timedelta(seconds=10)) == 0
            )
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_create_integrity_race_and_sweep_cancel_races():
    from tortoise.exceptions import IntegrityError

    await _init_db()
    try:
        user, _agent, conv = await _create_fixture()
        now = datetime.now(UTC)

        # IntegrityError race with idempotency_key returns the concurrent winner
        existing = await svc.create_bot_trigger(
            user=user,
            bot_conversation_id=conv.id,
            title="Existing",
            rule_config=_price_rule(),
            idempotency_key="seed-race-key",
            dry_run=False,
        )
        assert "BotTrigger" in str(existing)
        create_mock = AsyncMock(side_effect=IntegrityError("dup"))
        get_mock = AsyncMock(side_effect=[None, existing])
        with (
            patch.object(BotTrigger, "get_or_none", new=get_mock),
            patch.object(BotTrigger, "create", new=create_mock),
        ):
            raced = await svc.create_bot_trigger(
                user=user,
                bot_conversation_id=conv.id,
                title="Raced",
                rule_config=_price_rule(),
                idempotency_key="race-key",
                dry_run=False,
            )
        assert raced.id == existing.id
        create_mock.assert_awaited_once()
        assert get_mock.await_count == 2

        # IntegrityError without idempotency_key re-raises
        with (
            patch.object(
                BotTrigger, "create", new=AsyncMock(side_effect=IntegrityError("dup"))
            ),
            pytest.raises(IntegrityError),
        ):
            await svc.create_bot_trigger(
                user=user,
                bot_conversation_id=conv.id,
                title="No Key",
                rule_config=_price_rule(),
                dry_run=False,
            )

        # Concurrent cancel during sweep (success path) skips update and emits nothing
        t_ok = await svc.create_bot_trigger(
            user=user,
            bot_conversation_id=conv.id,
            title="Cancel During Ok",
            rule_config=_price_rule(),
            dry_run=False,
        )
        await BotTrigger.filter(id=t_ok.id).update(next_run_at=now)

        async def _fetch_then_cancel(_source):
            await BotTrigger.filter(id=t_ok.id).update(
                status=BotTriggerStatus.CANCELLED, next_run_at=None
            )
            return {"price": 123}, ""

        with (
            patch(
                "app.services.bot_triggers.fetch_rule_source",
                new=_fetch_then_cancel,
            ),
            patch(
                "app.services.bot_triggers.emit_bot_event",
                new=AsyncMock(),
            ) as mock_dispatch,
        ):
            assert await svc.sweep_due_bot_triggers(now=now) == 0
        mock_dispatch.assert_not_awaited()

        # Concurrent cancel during sweep (error path) skips failure update
        t_err = await svc.create_bot_trigger(
            user=user,
            bot_conversation_id=conv.id,
            title="Cancel During Err",
            rule_config=_price_rule(),
            dry_run=False,
        )
        await BotTrigger.filter(id=t_err.id).update(next_run_at=now)

        async def _fail_then_cancel(_source):
            await BotTrigger.filter(id=t_err.id).update(
                status=BotTriggerStatus.CANCELLED, next_run_at=None
            )
            raise RuntimeError("boom")

        with patch(
            "app.services.bot_triggers.fetch_rule_source",
            new=_fail_then_cancel,
        ):
            assert await svc.sweep_due_bot_triggers(now=now) == 0
        assert (await BotTrigger.get(id=t_err.id)).consecutive_failures == 0

        # Concurrent lease claim contention (updated == 0) skips evaluation
        t_claim = await svc.create_bot_trigger(
            user=user,
            bot_conversation_id=conv.id,
            title="Lease Contended",
            rule_config=_price_rule(),
            dry_run=False,
        )
        await BotTrigger.filter(id=t_claim.id).update(next_run_at=now)

        class _ContendedQuery:
            def using_db(self, _conn):
                return self

            async def update(self, **_kwargs):
                return 0

        orig_filter = BotTrigger.filter

        def _fake_filter(*args, **kwargs):
            if kwargs.get("id") == t_claim.id and "next_run_at" in kwargs:
                return _ContendedQuery()
            return orig_filter(*args, **kwargs)

        with (
            patch.object(BotTrigger, "filter", side_effect=_fake_filter),
            patch(
                "app.services.bot_triggers.fetch_rule_source",
                new=AsyncMock(),
            ) as mock_fetch,
        ):
            assert await svc.sweep_due_bot_triggers(now=now) == 0
        mock_fetch.assert_not_awaited()
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_postgres_select_for_update_branches():
    from contextlib import asynccontextmanager
    from unittest.mock import MagicMock

    await _init_db()
    try:
        user, _agent, conv = await _create_fixture()
        trigger = await svc.create_bot_trigger(
            user=user,
            bot_conversation_id=conv.id,
            title="PG Branch",
            rule_config=_price_rule(),
            dry_run=False,
        )

        fake_conn = MagicMock()
        fake_conn.capabilities.dialect = "postgres"
        orig_get_conn = Tortoise.get_connection

        def _get_conn(name="default"):
            return fake_conn if name == "default" else orig_get_conn(name)

        class _DummyQuery:
            def __init__(self, result=None):
                self.select_for_update_calls: list[dict] = []
                self._result = result

            def using_db(self, _conn):
                return self

            def only(self, *_args):
                return self

            def order_by(self, *_args):
                return self

            def limit(self, *_args):
                return self

            def select_for_update(self, **kwargs):
                self.select_for_update_calls.append(kwargs)
                return self

            async def first(self):
                return self._result

            def __await__(self):
                async def _empty():
                    return []

                return _empty().__await__()

        transition_q = _DummyQuery(result=None)
        sweep_q = _DummyQuery()

        @asynccontextmanager
        async def _fake_tx():
            yield None

        with (
            patch.object(svc.Tortoise, "get_connection", side_effect=_get_conn),
            patch.object(svc, "in_transaction", _fake_tx),
            patch.object(BotTrigger, "filter", return_value=transition_q),
            pytest.raises(BusinessError),
        ):
            await svc.pause_bot_trigger(trigger_id=trigger.id, user=user)
        assert transition_q.select_for_update_calls == [{}]

        with (
            patch.object(svc.Tortoise, "get_connection", side_effect=_get_conn),
            patch.object(svc, "in_transaction", _fake_tx),
            patch.object(BotTrigger, "filter", return_value=sweep_q),
        ):
            assert await svc.sweep_due_bot_triggers() == 0
        assert sweep_q.select_for_update_calls
        assert all(
            call == {"skip_locked": True} for call in sweep_q.select_for_update_calls
        )

        update_q = _DummyQuery(result=trigger)
        with (
            patch.object(svc.Tortoise, "get_connection", side_effect=_get_conn),
            patch.object(svc, "in_transaction", _fake_tx),
            patch.object(BotTrigger, "filter", return_value=update_q),
            patch.object(trigger, "save", new=AsyncMock()),
            patch.object(svc.AuditLogService, "log", new=AsyncMock()),
            patch.object(svc, "notify_scheduled_tasks_updated", new=AsyncMock()),
        ):
            updated = await svc.update_bot_trigger(
                trigger_id=trigger.id, user=user, title="PG Updated"
            )
        assert updated.title == "PG Updated"
        assert update_q.select_for_update_calls == [{}]

        marker_q = _DummyQuery(result=trigger)
        with (
            patch.object(svc.Tortoise, "get_connection", side_effect=_get_conn),
            patch.object(svc, "in_transaction", _fake_tx),
            patch.object(BotTrigger, "filter", return_value=marker_q),
            patch.object(trigger, "save", new=AsyncMock()),
        ):
            await svc._patch_json_marker(BotTrigger, trigger.id, "state", "k", "v")
        assert marker_q.select_for_update_calls == [{}]
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_celery_task_and_bot_trigger_api_endpoints():
    from app.api.v1.colsland.endpoints import bot as bot_ep
    from app.schemas.colsland import BotTriggerCreateIn, BotTriggerDryRunIn
    from app.tasks.bot_activity import sweep_due_bot_triggers_task

    await _init_db()
    try:
        user, agent, conv = await _create_fixture()

        # Celery task delegates to sweep_due_bot_triggers
        with (
            patch(
                "app.services.bot_triggers.sweep_due_bot_triggers",
                new=AsyncMock(return_value=3),
            ),
            patch(
                "app.tasks.bot_activity._run_async",
                side_effect=lambda coro: (coro.close(), 3)[1],
            ),
        ):
            assert sweep_due_bot_triggers_task.run() == {"emitted": 3}

        # Idempotency key normalization in schema
        assert (
            BotTriggerCreateIn(
                title="K", rule_config=_price_rule(), idempotency_key="   "
            ).idempotency_key
            is None
        )

        # Dry-run endpoint
        with patch(
            "app.services.bot_triggers.fetch_rule_source",
            new=AsyncMock(return_value=({"price": 88}, "")),
        ):
            dry = await bot_ep.dry_run_my_bot_trigger(
                body=BotTriggerDryRunIn(title="API Price", rule_config=_price_rule()),
                current_user=user,
            )
            assert dry["data"].ok is True
            assert dry["data"].extracted_preview == 88

            # Create via explicit conversation_id
            created = await bot_ep.create_my_bot_trigger(
                body=BotTriggerCreateIn(
                    conversation_id=conv.id,
                    title="API Price",
                    rule_config=_price_rule(),
                    interval_seconds=900,
                    dry_run=True,
                ),
                current_user=user,
            )
            trigger_id = created["data"].id
            assert (
                created["data"].rule_config["source"]["headers"]["Authorization"]
                == "***"
            )

        # List, pause, resume, cancel
        listed = await bot_ep.list_my_bot_triggers(
            conversation_id=conv.id,
            include_inactive=False,
            limit=50,
            offset=0,
            current_user=user,
        )
        assert len(listed["data"].items) == 1
        assert listed["data"].total == 1

        paused = await bot_ep.pause_my_bot_trigger(
            trigger_id=trigger_id, current_user=user
        )
        assert paused["data"].status == "paused"

        resumed = await bot_ep.resume_my_bot_trigger(
            trigger_id=trigger_id, current_user=user
        )
        assert resumed["data"].status == "active"

        cancelled = await bot_ep.cancel_my_bot_trigger(
            trigger_id=trigger_id, current_user=user
        )
        assert cancelled["data"].status == "cancelled"

        # Create without conversation_id resolves latest conversation or raises 404
        with (
            patch(
                "app.services.colsland_bot.ensure_colsland_bot",
                new=AsyncMock(return_value=(None, agent)),
            ),
            patch.object(
                bot_ep, "_latest_conversation_id", new=AsyncMock(return_value=None)
            ),
            pytest.raises(BusinessError),
        ):
            await bot_ep.create_my_bot_trigger(
                body=BotTriggerCreateIn(
                    title="Missing Conv",
                    rule_config=_price_rule(),
                    dry_run=False,
                ),
                current_user=user,
            )
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_bot_trigger_admin_site_settings_policy_and_quota():
    from app.api.v1.admin.endpoints.site_settings import _validate_setting_value
    from app.models.site_setting import SiteSetting

    await _init_db()
    try:
        user, _agent, conv = await _create_fixture()

        # Admin validator enforces types, bounds, and default >= min cross-field rule
        await _validate_setting_value("bot_triggers_enabled", False)
        await _validate_setting_value("bot_trigger_max_active_per_user", 5)
        await _validate_setting_value(
            "bot_trigger_default_interval_seconds",
            1800,
            {"bot_trigger_min_interval_seconds": 900},
        )
        for bad_key, bad_val, pending in [
            ("bot_triggers_enabled", "yes", None),
            ("bot_trigger_max_active_per_user", 0, None),
            ("bot_trigger_max_active_per_user", True, None),
            ("bot_trigger_min_interval_seconds", 30, None),
            (
                "bot_trigger_default_interval_seconds",
                600,
                {"bot_trigger_min_interval_seconds": 900},
            ),
            (
                "bot_trigger_min_interval_seconds",
                3600,
                {"bot_trigger_default_interval_seconds": 1800},
            ),
            ("bot_trigger_sweep_concurrency", 99, None),
        ]:
            with pytest.raises(BusinessError):
                await _validate_setting_value(bad_key, bad_val, pending)

        # Configure tight quota + custom lower min interval (admin choice!) + concurrency
        await SiteSetting.set_value(
            "bot_trigger_max_active_per_user", 1, value_type="int", category="bot"
        )
        await SiteSetting.set_value(
            "bot_trigger_min_interval_seconds", 60, value_type="int", category="bot"
        )
        await SiteSetting.set_value(
            "bot_trigger_default_interval_seconds",
            120,
            value_type="int",
            category="bot",
        )
        await SiteSetting.set_value(
            "bot_trigger_sweep_batch_size", 10, value_type="int", category="bot"
        )
        await SiteSetting.set_value(
            "bot_trigger_sweep_concurrency", 2, value_type="int", category="bot"
        )

        policy = await svc.get_bot_trigger_policy()
        assert policy.max_active_per_user == 1
        assert policy.min_interval_seconds == 60
        assert policy.default_interval_seconds == 120
        assert policy.sweep_batch_size == 10
        assert policy.sweep_concurrency == 2

        # First rule uses admin default (120s)
        first = await svc.create_bot_trigger(
            user=user,
            bot_conversation_id=conv.id,
            title="Rule 1",
            rule_config=_price_rule(),
            dry_run=False,
        )
        assert first.interval_seconds == 120

        # Second rule blocked by per-user active quota (1/1)
        with pytest.raises(BusinessError) as exc_info:
            await svc.create_bot_trigger(
                user=user,
                bot_conversation_id=conv.id,
                title="Rule 2",
                rule_config=_price_rule(),
                interval_seconds=60,
                dry_run=False,
            )
        assert "limit reached" in exc_info.value.data["detail"]

        # One-shot watch (max_triggers=1) and one-shot scheduled reminder do NOT count toward quota!
        from app.services.bot_scheduled_events import create_scheduled_event

        one_shot_watch = await svc.create_bot_trigger(
            user=user,
            bot_conversation_id=conv.id,
            title="One-shot Price Watch",
            rule_config=_price_rule(),
            interval_seconds=60,
            max_triggers=1,
            dry_run=False,
        )
        assert one_shot_watch.max_triggers == 1

        one_shot_reminder = await create_scheduled_event(
            user=user,
            bot_conversation_id=conv.id,
            title="One-shot Reminder",
            schedule_kind="once",
            run_at=datetime.now(UTC) + timedelta(hours=2),
            content="Ping once",
        )
        assert one_shot_reminder.schedule_kind.value == "once"

        one_shot_cron = await create_scheduled_event(
            user=user,
            bot_conversation_id=conv.id,
            title="Single-run Cron",
            schedule_kind="cron",
            cron_expr="0 9 * * *",
            max_runs=1,
            content="Run once",
        )
        assert one_shot_cron.max_runs == 1

        # Recurring cron schedule shares the exact same 1/1 quota and is blocked
        with pytest.raises(BusinessError) as cron_exc:
            await create_scheduled_event(
                user=user,
                bot_conversation_id=conv.id,
                title="Recurring Daily Cron",
                schedule_kind="cron",
                cron_expr="0 9 * * *",
                content="Daily ping",
            )
        assert "limit reached" in cron_exc.value.data["detail"]

        # Pausing Rule 1 frees quota so Rule 2 can be created; resuming Rule 1 is blocked
        await svc.pause_bot_trigger(trigger_id=first.id, user=user)
        second = await svc.create_bot_trigger(
            user=user,
            bot_conversation_id=conv.id,
            title="Rule 2",
            rule_config=_price_rule(),
            interval_seconds=60,
            dry_run=False,
        )
        assert second.interval_seconds == 60
        with pytest.raises(BusinessError):
            await svc.resume_bot_trigger(trigger_id=first.id, user=user)

        # Global disable switch blocks create, resume, and sweep
        await SiteSetting.set_value(
            "bot_triggers_enabled", False, value_type="bool", category="bot"
        )
        with pytest.raises(BusinessError):
            await svc.create_bot_trigger(
                user=user,
                bot_conversation_id=conv.id,
                title="Blocked",
                rule_config=_price_rule(),
                dry_run=False,
            )
        with pytest.raises(BusinessError):
            await svc.resume_bot_trigger(trigger_id=first.id, user=user)
        assert await svc.sweep_due_bot_triggers() == 0
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_lazy_inactive_pause_on_trigger_and_schedule_fire():
    from app.models.agent import MessageRole
    from app.models.bot_scheduled_event import (
        BotScheduledDelivery,
        BotScheduledEvent,
        BotScheduledEventStatus,
    )
    from app.models.site_setting import SiteSetting
    from app.services.bot_scheduled_events import (
        create_scheduled_event,
        sweep_due_bot_scheduled_events,
    )

    await _init_db()
    try:
        now = datetime.now(UTC)
        old_ts = now - timedelta(days=45)

        # Disabled when inactive_pause_days == 0
        await SiteSetting.set_value(
            "bot_trigger_inactive_pause_days", 0, value_type="int", category="bot"
        )
        u_disabled, _agent, _conv_dis = await _create_fixture()
        assert (
            await svc.pause_user_recurring_bot_rules_if_inactive(
                u_disabled.id, current=now
            )
            is False
        )
        await SiteSetting.set_value(
            "bot_trigger_inactive_pause_days", 30, value_type="int", category="bot"
        )
        await SiteSetting.set_value(
            "bot_trigger_inactive_grace_hours", 0, value_type="int", category="bot"
        )

        # User A: inactive (last Bot message 45d ago) -> lazy pause on sweep_due_bot_triggers
        # skips HTTP fetch, pauses ALL recurring rules & cron schedules, preserves one-shot!
        u_idle, _, conv_a = await _create_fixture()
        await User.filter(id=u_idle.id).update(last_login=now)
        rec_trigger = await svc.create_bot_trigger(
            user=u_idle,
            bot_conversation_id=conv_a.id,
            title="Idle Watch",
            rule_config=_price_rule(),
            dry_run=False,
        )
        await BotTrigger.filter(id=rec_trigger.id).update(
            created_at=old_ts, next_run_at=now
        )
        oneshot_trigger = await svc.create_bot_trigger(
            user=u_idle,
            bot_conversation_id=conv_a.id,
            title="Oneshot Watch",
            rule_config=_price_rule(),
            max_triggers=1,
            dry_run=False,
        )
        await BotTrigger.filter(id=oneshot_trigger.id).update(created_at=old_ts)
        rec_sched = await create_scheduled_event(
            user=u_idle,
            bot_conversation_id=conv_a.id,
            title="Idle Cron",
            schedule_kind="cron",
            cron_expr="0 9 * * *",
            content="Daily check",
        )
        await BotScheduledEvent.filter(id=rec_sched.id).update(created_at=old_ts)
        await BotScheduledDelivery.create(
            id=uuid4(), schedule=rec_sched, event={"x": 1}, retry_at=now
        )
        oneshot_sched = await create_scheduled_event(
            user=u_idle,
            bot_conversation_id=conv_a.id,
            title="Oneshot Reminder",
            schedule_kind="once",
            run_at=now + timedelta(days=2),
            content="Ping once",
        )
        await BotScheduledEvent.filter(id=oneshot_sched.id).update(created_at=old_ts)
        old_msg = await Message.create(
            id=uuid4(),
            conversation=conv_a,
            role=MessageRole.USER,
            content="long ago",
        )
        await Message.filter(id=old_msg.id).update(created_at=old_ts)

        # User B: recent Bot message -> NOT paused and fetch proceeds normally
        u_active, _, conv_b = await _create_fixture()
        tb = await svc.create_bot_trigger(
            user=u_active,
            bot_conversation_id=conv_b.id,
            title="Bot Active",
            rule_config=_price_rule(),
            dry_run=False,
        )
        await BotTrigger.filter(id=tb.id).update(created_at=old_ts, next_run_at=now)
        await Message.create(
            id=uuid4(),
            conversation=conv_b,
            role=MessageRole.USER,
            content="still chatting with bot",
        )

        # User C: non-Bot conversation activity does NOT keep Bot rules alive
        u_nonbot, _, conv_c = await _create_fixture()
        other_agent = await Agent.create(
            id=uuid4(),
            name="Other Agent",
            status=AgentStatus.PUBLISHED,
            is_colsland_bot=False,
        )
        other_conv = await Conversation.create(
            id=uuid4(),
            agent=other_agent,
            user=u_nonbot,
            title="Other",
            is_internal_worker=False,
        )
        tc = await svc.create_bot_trigger(
            user=u_nonbot,
            bot_conversation_id=conv_c.id,
            title="Only Other Agent",
            rule_config=_price_rule(),
            dry_run=False,
        )
        await BotTrigger.filter(id=tc.id).update(created_at=old_ts, next_run_at=now)
        await Message.create(
            id=uuid4(),
            conversation=other_conv,
            role=MessageRole.USER,
            content="chatting elsewhere",
        )

        with (
            patch(
                "app.services.bot_triggers.fetch_rule_source",
                new=AsyncMock(return_value=({"price": 10}, "")),
            ) as mock_fetch,
            patch(
                "app.services.bot_activity.synthesize_coordinator_trigger_reply",
                new=AsyncMock(
                    return_value=(
                        "检测到你超过 30 天未和助理对话，已帮你暂停长期监控和定时任务。",
                        "test-model",
                        {"prompt": 30, "completion": 20},
                        80,
                    )
                ),
            ) as mock_synth,
        ):
            await svc.sweep_due_bot_triggers(now=now)

        # Only active user's trigger performed HTTP fetch!
        assert mock_fetch.await_count == 1
        assert mock_synth.await_args.kwargs["kind"] == "inactive_auto_paused"
        assert (
            await BotTrigger.get(id=rec_trigger.id)
        ).status == BotTriggerStatus.PAUSED
        assert (
            await BotTrigger.get(id=rec_trigger.id)
        ).last_status == "inactive_paused"
        assert (await BotTrigger.get(id=tc.id)).status == BotTriggerStatus.PAUSED
        assert (
            await BotTrigger.get(id=oneshot_trigger.id)
        ).status == BotTriggerStatus.ACTIVE
        assert (
            await BotScheduledEvent.get(id=rec_sched.id)
        ).status == BotScheduledEventStatus.PAUSED
        assert await BotScheduledDelivery.filter(schedule_id=rec_sched.id).count() == 0
        assert (
            await BotScheduledEvent.get(id=oneshot_sched.id)
        ).status == BotScheduledEventStatus.ACTIVE
        assert (await BotTrigger.get(id=tb.id)).status == BotTriggerStatus.ACTIVE
        msgs_a = await Message.filter(
            conversation_id=conv_a.id, origin="proactive"
        ).all()
        assert len(msgs_a) == 1
        assert "已帮你暂停" in msgs_a[0].content

        # User D: lazy pause also fires via sweep_due_bot_scheduled_events on due cron
        u_cron, _, conv_d = await _create_fixture()
        old_cron = await create_scheduled_event(
            user=u_cron,
            bot_conversation_id=conv_d.id,
            title="Idle Cron Only",
            schedule_kind="cron",
            cron_expr="0 9 * * *",
            content="Daily",
        )
        await BotScheduledEvent.filter(id=old_cron.id).update(
            created_at=old_ts, next_run_at=now
        )
        with patch(
            "app.services.bot_activity.synthesize_coordinator_trigger_reply",
            new=AsyncMock(return_value=("已自动暂停。", "m", None, 10)),
        ):
            assert await sweep_due_bot_scheduled_events(now=now) == 0
        assert (
            await BotScheduledEvent.get(id=old_cron.id)
        ).status == BotScheduledEventStatus.PAUSED
        assert (
            await Message.filter(conversation_id=conv_d.id, origin="proactive").count()
            == 1
        )
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_inactive_grace_period_encrypt_headers_jitter_and_lifecycle_tools():
    from app.core.tool_secrets import is_envelope
    from app.models.agent import MessageRole
    from app.models.site_setting import SiteSetting
    from app.services.bot_trigger_rules import decrypt_rule_config_headers
    from app.services.colsland_bot_coordinator_tools import (
        COORDINATOR_PAUSE_TRIGGER_TOOL,
        COORDINATOR_RESUME_TRIGGER_TOOL,
        COORDINATOR_UPDATE_TRIGGER_TOOL,
    )

    await _init_db()
    try:
        user, _agent, conv = await _create_fixture()
        now = datetime.now(UTC)
        old_ts = now - timedelta(days=45)

        # 1. Sensitive header is encrypted at rest, decrypted on fetch, masked on serialize
        created_raw = await execute_coordinator_tool(
            tool_name=COORDINATOR_CREATE_TRIGGER_TOOL,
            arguments={
                "title": "Encrypted Header Watch",
                "rule_config": _price_rule(),
                "dry_run": False,
            },
            user=user,
            bot_conversation_id=conv.id,
        )
        created_json = json.loads(created_raw)
        assert created_json["ok"] is True
        assert "rule_config" not in created_json
        tid = created_json["id"]
        listed_json = json.loads(
            await execute_coordinator_tool(
                tool_name=COORDINATOR_LIST_TRIGGERS_TOOL,
                arguments={},
                user=user,
                bot_conversation_id=conv.id,
            )
        )
        assert (
            listed_json["items"][0]["rule_config"]["source"]["headers"]["Authorization"]
            == "***"
        )
        db_row = await BotTrigger.get(id=tid)
        stored_auth = db_row.rule_config["source"]["headers"]["Authorization"]
        assert is_envelope(stored_auth)
        assert stored_auth != "Bearer top-secret"
        decrypted = decrypt_rule_config_headers(db_row.rule_config["source"]["headers"])
        assert decrypted["Authorization"] == "Bearer top-secret"

        # 2. update_watch_rule preserves masked encrypted header when passing '***'
        updated_raw = await execute_coordinator_tool(
            tool_name=COORDINATOR_UPDATE_TRIGGER_TOOL,
            arguments={
                "trigger_id": tid,
                "title": "Updated Watch",
                "rule_config": _price_rule()
                | {
                    "source": {
                        "url": "https://api.example.com/item-v2",
                        "headers": {"Authorization": "***"},
                    }
                },
                "interval_seconds": 1800,
                "cooldown_seconds": 120,
            },
            user=user,
            bot_conversation_id=conv.id,
        )
        assert json.loads(updated_raw)["title"] == "Updated Watch"
        db_row = await BotTrigger.get(id=tid)
        assert db_row.rule_config["source"]["headers"]["Authorization"] == stored_auth

        # 3. pause_watch_rule & resume_watch_rule coordinator tools
        paused_raw = await execute_coordinator_tool(
            tool_name=COORDINATOR_PAUSE_TRIGGER_TOOL,
            arguments={"trigger_id": tid},
            user=user,
            bot_conversation_id=conv.id,
        )
        assert json.loads(paused_raw)["status"] == "paused"
        resumed_raw = await execute_coordinator_tool(
            tool_name=COORDINATOR_RESUME_TRIGGER_TOOL,
            arguments={"trigger_id": tid},
            user=user,
            bot_conversation_id=conv.id,
        )
        assert json.loads(resumed_raw)["status"] == "active"

        # 4. Schedule jitter stays within expected bounded window
        jittered_interval = svc._compute_next_run_at(
            schedule_mode="interval",
            interval_seconds=1800,
            cron_expr=None,
            timezone="UTC",
            base_time=now,
        )
        delta_s = (jittered_interval - now).total_seconds()
        assert 1800 <= delta_s <= 1890

        jittered_cron = svc._compute_next_run_at(
            schedule_mode="cron",
            interval_seconds=None,
            cron_expr="0 9 * * *",
            timezone="UTC",
            base_time=now,
        )
        base_cron = svc._compute_next_run_at(
            schedule_mode="cron",
            interval_seconds=None,
            cron_expr="0 9 * * *",
            timezone="UTC",
            base_time=now,
            apply_jitter=False,
        )
        assert 0 <= (jittered_cron - base_cron).total_seconds() <= 30

        # 5. Pre-pause warning + grace period state machine
        await SiteSetting.set_value(
            "bot_trigger_inactive_pause_days", 30, value_type="int", category="bot"
        )
        await SiteSetting.set_value(
            "bot_trigger_inactive_grace_hours", 24, value_type="int", category="bot"
        )
        await BotTrigger.filter(id=tid).update(created_at=old_ts, state={})
        emitted_events: list = []

        async def _capture_emit(event):
            emitted_events.append(event)

        with patch("app.services.bot_triggers.emit_bot_event", new=_capture_emit):
            # First inactive hit: warns only, does NOT pause
            assert (
                await svc.pause_user_recurring_bot_rules_if_inactive(
                    user.id, current=now
                )
                is False
            )
            assert (await BotTrigger.get(id=tid)).status == BotTriggerStatus.ACTIVE
            assert len(emitted_events) == 1
            assert emitted_events[0].payload["kind"] == "inactive_warning"

            # Inside grace window (10h later): still NOT paused, no duplicate warning
            assert (
                await svc.pause_user_recurring_bot_rules_if_inactive(
                    user.id, current=now + timedelta(hours=10)
                )
                is False
            )
            assert (await BotTrigger.get(id=tid)).status == BotTriggerStatus.ACTIVE
            assert len(emitted_events) == 1

            # User replies -> clears warning marker and keeps rule active
            msg = await Message.create(
                id=uuid4(), conversation=conv, role=MessageRole.USER, content="keep it"
            )
            assert (
                await svc.pause_user_recurring_bot_rules_if_inactive(
                    user.id, current=now + timedelta(hours=12)
                )
                is False
            )
            assert "inactive_warned_at" not in (await BotTrigger.get(id=tid)).state

            # Remove reply and expire full grace window -> warns, then after 24h pauses!
            await Message.filter(id=msg.id).delete()
            assert (
                await svc.pause_user_recurring_bot_rules_if_inactive(
                    user.id, current=now + timedelta(hours=13)
                )
                is False
            )
            assert (
                await svc.pause_user_recurring_bot_rules_if_inactive(
                    user.id, current=now + timedelta(hours=38)
                )
                is True
            )
            assert (await BotTrigger.get(id=tid)).status == BotTriggerStatus.PAUSED
            assert emitted_events[-1].payload["kind"] == "inactive_auto_paused"
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_update_trigger_validation_grace_schedule_and_error_branches():
    from app.models.bot_scheduled_event import (
        BotScheduledEvent,
        BotScheduledEventStatus,
        BotScheduleKind,
    )
    from app.models.site_setting import SiteSetting
    from app.services.bot_trigger_rules import decrypt_rule_config_headers

    await _init_db()
    try:
        user, _agent, conv = await _create_fixture()
        now = datetime.now(UTC)
        old_ts = now - timedelta(days=45)

        # _parse_iso_dt edge cases
        assert svc._parse_iso_dt(None) is None
        assert svc._parse_iso_dt("   ") is None
        assert svc._parse_iso_dt("not-a-date") is None
        assert svc._parse_iso_dt("2026-01-01T00:00:00") is not None

        # _compute_next_run_at non-jitter and zero-max-jitter interval branches
        base_int = svc._compute_next_run_at(
            schedule_mode="interval",
            interval_seconds=1800,
            cron_expr=None,
            timezone="UTC",
            base_time=now,
            apply_jitter=False,
        )
        assert base_int == now + timedelta(seconds=1800)
        tiny_int = svc._compute_next_run_at(
            schedule_mode="interval",
            interval_seconds=10,
            cron_expr=None,
            timezone="UTC",
            base_time=now,
            apply_jitter=True,
        )
        assert tiny_int == now + timedelta(seconds=10)

        # _merge_masked_headers: no headers in new_rule, and rotating to a new secret
        no_hdr = {"source": {"url": "https://a.example"}}
        assert svc._merge_masked_headers(no_hdr, {"source": {}}) == no_hdr

        # Missing trigger -> 404
        with pytest.raises(BusinessError) as exc_nf:
            await svc.update_bot_trigger(trigger_id=uuid4(), user=user, title="Nope")
        assert exc_nf.value.status_code == 404

        # Create active one-shot trigger (max_triggers=1)
        trigger = await svc.create_bot_trigger(
            user=user,
            bot_conversation_id=conv.id,
            title="One Shot",
            rule_config=_price_rule(),
            max_triggers=1,
            dry_run=False,
        )

        # Empty title
        with pytest.raises(BusinessError):
            await svc.update_bot_trigger(trigger_id=trigger.id, user=user, title="   ")

        # Invalid max_triggers
        for bad_max in (0, True, "bad"):
            with pytest.raises(BusinessError):
                await svc.update_bot_trigger(
                    trigger_id=trigger.id,
                    user=user,
                    max_triggers=bad_max,  # type: ignore[arg-type]
                )

        # Invalid cooldown_seconds
        for bad_cd in (-1, True, "bad"):
            with pytest.raises(BusinessError):
                await svc.update_bot_trigger(
                    trigger_id=trigger.id,
                    user=user,
                    cooldown_seconds=bad_cd,  # type: ignore[arg-type]
                )

        # Past expires_at
        with pytest.raises(BusinessError):
            await svc.update_bot_trigger(
                trigger_id=trigger.id,
                user=user,
                expires_at=now - timedelta(hours=1),
            )

        # Update replacing sensitive header + valid future expires_at + upgrade to recurring via max_triggers
        updated = await svc.update_bot_trigger(
            trigger_id=trigger.id,
            user=user,
            rule_config=_price_rule()
            | {
                "source": {
                    "url": "https://api.example.com/item-v3",
                    "headers": {"Authorization": "Bearer rotated-secret"},
                }
            },
            max_triggers=3,
            expires_at=now + timedelta(days=7),
        )
        assert updated.max_triggers == 3
        assert updated.expires_at is not None
        assert (
            decrypt_rule_config_headers(updated.rule_config["source"]["headers"])[
                "Authorization"
            ]
            == "Bearer rotated-secret"
        )

        # Clear max_triggers & expires_at, and switch schedule to cron while paused
        await svc.pause_bot_trigger(trigger_id=trigger.id, user=user)
        cleared = await svc.update_bot_trigger(
            trigger_id=trigger.id,
            user=user,
            clear_max_triggers=True,
            clear_expires_at=True,
            schedule_mode="cron",
            cron_expr="0 10 * * *",
            timezone="UTC",
        )
        assert cleared.max_triggers is None
        assert cleared.expires_at is None
        assert cleared.schedule_mode == "cron"
        assert cleared.next_run_at is None

        # Cancel trigger -> further updates rejected
        await svc.cancel_bot_trigger(trigger_id=trigger.id, user=user)
        with pytest.raises(BusinessError):
            await svc.update_bot_trigger(trigger_id=trigger.id, user=user, title="X")

        # Inactivity check with zero recurring rules -> False
        await SiteSetting.set_value(
            "bot_trigger_inactive_pause_days", 30, value_type="int", category="bot"
        )
        await SiteSetting.set_value(
            "bot_trigger_inactive_grace_hours", 24, value_type="int", category="bot"
        )
        assert (
            await svc.pause_user_recurring_bot_rules_if_inactive(user.id, current=now)
            is False
        )

        # Recurring BotScheduledEvent grace warning + emit failure logging + clear + pause
        sched = await BotScheduledEvent.create(
            id=uuid4(),
            user=user,
            bot_conversation=conv,
            title="Daily Digest",
            schedule_kind=BotScheduleKind.CRON,
            cron_expr="0 9 * * *",
            timezone="UTC",
            status=BotScheduledEventStatus.ACTIVE,
            next_run_at=now + timedelta(hours=1),
            payload={"prompt": "Digest"},
        )
        await BotScheduledEvent.filter(id=sched.id).update(created_at=old_ts)

        with patch(
            "app.services.bot_triggers.emit_bot_event",
            new=AsyncMock(side_effect=RuntimeError("warn bus down")),
        ):
            assert (
                await svc.pause_user_recurring_bot_rules_if_inactive(
                    user.id, current=now
                )
                is False
            )
        sched_warned = await BotScheduledEvent.get(id=sched.id)
        assert "_inactive_warned_at" in (sched_warned.payload or {})

        # Clear warning marker when user is active again
        await svc._clear_inactive_warning_markers(
            [], [{"id": sched.id, "payload": dict(sched_warned.payload or {})}]
        )
        assert "_inactive_warned_at" not in (
            (await BotScheduledEvent.get(id=sched.id)).payload or {}
        )

        # Re-warn then expire grace window with failing emit_bot_event on auto-pause
        await BotScheduledEvent.filter(id=sched.id).update(
            payload={"prompt": "Digest", "_inactive_warned_at": old_ts.isoformat()}
        )
        with patch(
            "app.services.bot_triggers.emit_bot_event",
            new=AsyncMock(side_effect=RuntimeError("pause bus down")),
        ):
            assert (
                await svc.pause_user_recurring_bot_rules_if_inactive(
                    user.id, current=now
                )
                is True
            )
        assert (
            await BotScheduledEvent.get(id=sched.id)
        ).status == BotScheduledEventStatus.PAUSED
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_review_fix_regressions_sse_grace_lease_headers_and_dry_run():
    from app.models.bot_trigger import BotTriggerKind
    from app.models.site_setting import SiteSetting
    from app.services import bot_trigger_rules as rules_svc
    from app.services import bot_trigger_script as script_svc

    await _init_db()
    try:
        user, _agent, conv = await _create_fixture()
        now = datetime.now(UTC)

        # #1 notify_scheduled_tasks_updated uses (user_id, bot_conversation_id, event_type, payload)
        with patch(
            "app.services.bot_activity.publish_bot_activity_event",
            new=AsyncMock(),
        ) as mock_pub:
            await svc.notify_scheduled_tasks_updated(
                user.id, conv.id, source="trigger", action="paused"
            )
        mock_pub.assert_awaited_once_with(
            user_id=user.id,
            bot_conversation_id=conv.id,
            event_type="scheduled_tasks_updated",
            payload={"source": "trigger", "action": "paused"},
        )

        # #2 inactive_warned_at survives a normal rule evaluation sweep
        trigger = await svc.create_bot_trigger(
            user=user,
            bot_conversation_id=conv.id,
            title="Grace Keep",
            rule_config=_price_rule(),
            dry_run=False,
        )
        old_ts = now - timedelta(days=45)
        await BotTrigger.filter(id=trigger.id).update(
            created_at=old_ts, next_run_at=now - timedelta(seconds=5)
        )
        with (
            patch("app.services.bot_triggers.emit_bot_event", new=AsyncMock()),
            patch(
                "app.services.bot_triggers.fetch_rule_source",
                new=AsyncMock(return_value=({"price": 100}, "")),
            ),
        ):
            assert await svc.sweep_due_bot_triggers(now=now) == 0
        after_warn = await BotTrigger.get(id=trigger.id)
        assert "inactive_warned_at" in (after_warn.state or {})
        assert after_warn.state.get("value") == 100

        # #3 dynamic lease covers 600s script trigger
        script_row = BotTrigger(
            id=uuid4(),
            user_id=user.id,
            bot_conversation_id=conv.id,
            title="Long Script",
            kind=BotTriggerKind.SCRIPT,
            rule_config={"script": {"language": "python", "timeout_seconds": 600}},
        )
        lease = svc._compute_row_lease_until(script_row, now, svc.BotTriggerPolicy())
        assert (lease - now).total_seconds() >= 690

        # #4 fetch_rule_source pins resolved IP + Host header + TLS SNI
        from app.core.network_security import _ValidatedExternalUrl

        captured_req: dict = {}

        class _FakeResp:
            status_code = 200
            encoding = "utf-8"

            async def __aenter__(self):
                return self

            async def __aexit__(self, *_a):
                return None

            async def aiter_bytes(self):
                yield b'{"ok":true}'

        class _FakeClient:
            def stream(self, method, url, **kwargs):
                captured_req.update({"method": method, "url": url, **kwargs})
                return _FakeResp()

        validated = _ValidatedExternalUrl(
            "https://api.example.com/v1/items",
            host="api.example.com",
            resolved_ips=("93.184.216.34",),
        )
        with patch(
            "app.services.bot_trigger_rules.ensure_external_http_url_allowed",
            new=AsyncMock(return_value=validated),
        ):
            parsed, _ = await rules_svc.fetch_rule_source(
                {
                    "url": "https://api.example.com/v1/items",
                    "headers": {"Host": "evil"},
                },
                client=_FakeClient(),
            )
        assert parsed == {"ok": True}
        assert "93.184.216.34" in captured_req["url"]
        assert captured_req["headers"]["Host"] == "api.example.com"
        assert captured_req["extensions"] == {"sni_hostname": "api.example.com"}

        # #5 dry_run respects bot_triggers_enabled=False
        await SiteSetting.set_value(
            "bot_triggers_enabled", False, value_type="bool", category="bot"
        )
        with pytest.raises(BusinessError) as exc_off:
            await svc.dry_run_bot_trigger_rule(
                title="Disabled", rule_config=_price_rule()
            )
        assert exc_off.value.status_code == 403
        await SiteSetting.set_value(
            "bot_triggers_enabled", True, value_type="bool", category="bot"
        )

        # #6 regex timeout guard (real backtracking pattern terminated by regex engine)
        with pytest.raises(ValueError, match="timed out"):
            await rules_svc.extract_value_async(
                None,
                "a" * 40 + "!",
                {"mode": "regex", "pattern": r"^(.*?a){25}b$"},
                regex_timeout_seconds=0.05,
            )

        # #7 emit failure sets last_status='emit_failed'
        await BotTrigger.filter(id=trigger.id).update(
            next_run_at=now + timedelta(seconds=1),
            state={"initialized": True, "value": 100},
        )
        with (
            patch(
                "app.services.bot_triggers.fetch_rule_source",
                new=AsyncMock(return_value=({"price": 90}, "")),
            ),
            patch(
                "app.services.bot_triggers.emit_bot_event",
                new=AsyncMock(side_effect=RuntimeError("redis down")),
            ),
        ):
            assert await svc.sweep_due_bot_triggers(now=now + timedelta(seconds=2)) == 0
        failed_emit = await BotTrigger.get(id=trigger.id)
        assert failed_emit.last_status == "emit_failed"
        from app.models.bot_trigger import BotTriggerDelivery

        assert await BotTriggerDelivery.filter(trigger_id=trigger.id).count() == 1
        # Next sweep after broker recovery retries and clears the durable outbox row.
        with patch(
            "app.services.bot_triggers.emit_bot_event",
            new=AsyncMock(side_effect=_dispatch_inline),
        ):
            assert await svc.sweep_due_bot_triggers(now=now + timedelta(minutes=2)) == 1
        assert await BotTriggerDelivery.filter(trigger_id=trigger.id).count() == 0

        # Varying cron spacings below min_interval are rejected (not just first pair).
        with pytest.raises(BusinessError):
            svc._normalize_schedule(
                schedule_mode="cron",
                interval_seconds=None,
                cron_expr="0,1 0 * * *",
                timezone="UTC",
                min_interval_seconds=900,
                default_interval_seconds=1800,
            )

        # #12 case-insensitive _merge_masked_headers
        merged = svc._merge_masked_headers(
            {"source": {"headers": {"authorization": "***"}}},
            {"source": {"headers": {"Authorization": "enc:secret"}}},
        )
        assert merged["source"]["headers"]["authorization"] == "enc:secret"

        # #14 strict emit_on_first_run & is_baseline validation
        with pytest.raises(BusinessError):
            rules_svc.validate_rule_config(
                {
                    "source": {"url": "https://api.example.com/list"},
                    "extract": {"mode": "json_list", "path": "items", "id_field": "id"},
                    "condition": {"type": "list_diff"},
                    "guard": {"emit_on_first_run": True},
                }
            )
        with pytest.raises(ValueError, match="boolean"):
            script_svc.validate_script_output(
                {"should_emit": False, "is_baseline": "yes"}, title="T"
            )
        # Emitting script result without summary_body gets non-empty fallback for bot/template.
        fallback_eval = script_svc.validate_script_output(
            {"should_emit": True, "diff": {"price": 80}},
            title="Price Watch",
            delivery_mode="bot",
        )
        assert fallback_eval.summary_body == "Price Watch"
        diff_eval = script_svc.validate_script_output(
            {"should_emit": True, "summary_title": "", "diff": {"price": 80}},
            title="Price Watch",
            delivery_mode="template",
        )
        assert '"price": 80' in diff_eval.summary_body
        with pytest.raises(ValueError, match="non-empty summary_body or diff"):
            script_svc.validate_script_output(
                {"should_emit": True, "summary_title": ""},
                title="Price Watch",
                delivery_mode="bot",
            )
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_ci_coverage_rotation_migration_orphan_and_json_marker():
    from app.core.bot_activity_migration import _migrate_script_max_code_chars_setting
    from app.core.tool_secret_rotation import (
        _rotate_bot_trigger_headers,
    )
    from app.core.tool_secrets import ToolSecretError
    from app.models.bot_activity import BotActivity, BotActivityStatus
    from app.models.site_setting import SiteSetting

    await _init_db()
    try:
        user, _agent, conv = await _create_fixture()

        # 1. _rotate_bot_trigger_headers: cover every branch with batch_size=1
        await BotTrigger.create(
            user=user,
            bot_conversation=conv,
            title="no-headers",
            rule_config={"source": {"url": "https://a.com"}},
        )
        await BotTrigger.create(
            user=user,
            bot_conversation=conv,
            title="public-headers",
            rule_config={
                "source": {"url": "https://a.com", "headers": {"Accept": "*/*"}}
            },
        )
        t_unchanged = await BotTrigger.create(
            user=user,
            bot_conversation=conv,
            title="unchanged",
            rule_config={
                "source": {
                    "url": "https://a.com",
                    "headers": {"Authorization": "enc:same"},
                }
            },
        )
        t_rotate = await BotTrigger.create(
            user=user,
            bot_conversation=conv,
            title="rotate",
            rule_config={
                "source": {
                    "url": "https://a.com",
                    "headers": {"Authorization": "enc:old", "X-Other": "1"},
                }
            },
        )
        t_fail = await BotTrigger.create(
            user=user,
            bot_conversation=conv,
            title="fail",
            rule_config={
                "source": {
                    "url": "https://a.com",
                    "headers": {"X-Api-Key": "enc:bad"},
                }
            },
        )

        def _fake_reencrypt(val: str) -> tuple[str, bool]:
            if val == "enc:bad":
                raise ToolSecretError("bad key")
            if val == "enc:old":
                return "enc:new", True
            return val, False

        with patch(
            "app.core.tool_secret_rotation.reencrypt_tool_secret",
            side_effect=_fake_reencrypt,
        ):
            dry_stats = await _rotate_bot_trigger_headers(dry_run=True, batch_size=1)
        assert (
            dry_stats.scanned,
            dry_stats.rotated,
            dry_stats.unchanged,
            dry_stats.failed,
        ) == (
            3,
            1,
            1,
            1,
        )
        assert dry_stats.failures == [str(t_fail.id)]

        with patch(
            "app.core.tool_secret_rotation.reencrypt_tool_secret",
            side_effect=_fake_reencrypt,
        ):
            live_stats = await _rotate_bot_trigger_headers(dry_run=False, batch_size=1)
        assert (live_stats.rotated, live_stats.conflicts) == (1, 0)
        refreshed = await BotTrigger.get(id=t_rotate.id)
        assert refreshed.rule_config["source"]["headers"]["Authorization"] == "enc:new"

        # CAS conflict branch (updated == 0)
        class _ZeroQuery:
            async def update(self, **_kw):
                return 0

        real_filter = BotTrigger.filter

        def _conflict_filter(*args, **kwargs):
            if "rule_config" in kwargs:
                return _ZeroQuery()
            return real_filter(*args, **kwargs)

        with (
            patch(
                "app.core.tool_secret_rotation.reencrypt_tool_secret",
                return_value=("enc:newer", True),
            ),
            patch.object(BotTrigger, "filter", side_effect=_conflict_filter),
        ):
            conflict_stats = await _rotate_bot_trigger_headers(
                dry_run=False, batch_size=10
            )
        assert conflict_stats.conflicts >= 1

        # 2. _migrate_script_max_code_chars_setting (SQLite + Postgres branches)
        conn = Tortoise.get_connection("default")
        await SiteSetting.filter(
            key__in=(
                "bot_trigger_script_max_code_bytes",
                "bot_trigger_script_max_code_chars",
            )
        ).delete()
        await SiteSetting.create(
            key="bot_trigger_script_max_code_bytes",
            value="16384",
            value_type="int",
            category="bot",
            description="legacy",
        )
        await _migrate_script_max_code_chars_setting(conn, sqlite=True)
        assert await SiteSetting.get_value("bot_trigger_script_max_code_chars") == 10000
        assert (
            await SiteSetting.filter(key="bot_trigger_script_max_code_bytes").count()
            == 0
        )

        # Invalid value + existing target key
        await SiteSetting.filter(key="bot_trigger_script_max_code_chars").delete()
        await SiteSetting.create(
            key="bot_trigger_script_max_code_bytes",
            value="invalid",
            value_type="int",
            category="bot",
            description="legacy",
        )
        await _migrate_script_max_code_chars_setting(conn, sqlite=True)
        assert await SiteSetting.get_value("bot_trigger_script_max_code_chars") == 10000

        # Existing new key skips insert and removes old key
        await SiteSetting.create(
            key="bot_trigger_script_max_code_bytes",
            value="8192",
            value_type="int",
            category="bot",
            description="legacy",
        )
        await _migrate_script_max_code_chars_setting(conn, sqlite=True)
        assert (
            await SiteSetting.filter(key="bot_trigger_script_max_code_bytes").count()
            == 0
        )

        # Postgres branch
        pg_queries: list[str] = []

        async def _pg_exec(sql: str, *_args):
            pg_queries.append(sql)
            if "information_schema.tables" in sql:
                return (1, [(1,)])
            return (0, [])

        async def _pg_dict(sql: str):
            if "max_code_bytes" in sql:
                return [{"value": "8192"}]
            return []

        fake_pg = type(
            "PG",
            (),
            {
                "execute_query": AsyncMock(side_effect=_pg_exec),
                "execute_query_dict": AsyncMock(side_effect=_pg_dict),
            },
        )()
        with patch(
            "app.core.bot_activity_migration.execute_startup_migration_query",
            new=AsyncMock(),
        ) as mock_pg_mig:
            await _migrate_script_max_code_chars_setting(fake_pg, sqlite=False)
        assert any("ON CONFLICT (key) DO NOTHING" in q for q in pg_queries)
        mock_pg_mig.assert_awaited_once()

        # 3. _handle_external_trigger removes orphan FAILED placeholder before retry
        orphan = await BotActivity.create(
            user_id=user.id,
            bot_conversation_id=conv.id,
            title="Orphan",
            status=BotActivityStatus.FAILED,
            idempotency_key="trigger:orphan:1",
            underlying_run_id=None,
        )
        fake_act = type("Act", (), {"id": uuid4()})()
        with (
            patch(
                "app.services.bot_activity.dispatch_bot_activity",
                new=AsyncMock(return_value=fake_act),
            ),
            patch(
                "app.services.bot_activity.dispatch_prepared_bot_activity",
                new=AsyncMock(),
            ),
        ):
            res = await dispatch_bot_event(
                BotEvent(
                    event_type=BotEventType.EXTERNAL_TRIGGER,
                    source=BotEventSource.TRIGGER,
                    user_id=user.id,
                    bot_conversation_id=conv.id,
                    idempotency_key="trigger:orphan:1",
                    payload={
                        "kind": "trigger_matched",
                        "delivery_mode": "agent",
                        "title": "Orphan",
                        "content": "summary",
                        "instruction": "do work",
                    },
                )
            )
        assert res.outcome == "dispatched"
        assert await BotActivity.get_or_none(id=orphan.id) is None

        # 4. _patch_json_marker missing row, absent clear, same value, set & clear
        await svc._patch_json_marker(BotTrigger, uuid4(), "state", "k", "v")
        await svc._patch_json_marker(BotTrigger, t_unchanged.id, "state", "k", None)
        await svc._patch_json_marker(BotTrigger, t_unchanged.id, "state", "k", "1")
        assert (await BotTrigger.get(id=t_unchanged.id)).state["k"] == "1"
        await svc._patch_json_marker(BotTrigger, t_unchanged.id, "state", "k", "1")
        assert (await BotTrigger.get(id=t_unchanged.id)).state["k"] == "1"
        await svc._patch_json_marker(BotTrigger, t_unchanged.id, "state", "k", None)
        assert "k" not in ((await BotTrigger.get(id=t_unchanged.id)).state or {})

        # 5. Extra branch coverage across touched helpers (SSE log sanitization,
        # list/count filters, agent mode without idempotency key, rules helpers,
        # and rotate_tool_secrets batch_size guard).
        with patch(
            "app.services.bot_activity.publish_bot_activity_event",
            new=AsyncMock(side_effect=RuntimeError("redis offline")),
        ):
            await svc.notify_scheduled_tasks_updated(
                user.id,
                conv.id,
                source="trigger",
                action="updated",
                item_id=t_rotate.id,
            )
        assert await svc.count_bot_triggers(user_id=user.id, include_inactive=True) >= 1
        assert (
            len(await svc.list_bot_triggers(user_id=user.id, include_inactive=True))
            >= 1
        )
        with (
            patch(
                "app.services.bot_activity.dispatch_bot_activity",
                new=AsyncMock(return_value=fake_act),
            ),
            patch(
                "app.services.bot_activity.dispatch_prepared_bot_activity",
                new=AsyncMock(),
            ),
        ):
            res_no_key = await dispatch_bot_event(
                BotEvent(
                    event_type=BotEventType.EXTERNAL_TRIGGER,
                    source=BotEventSource.TRIGGER,
                    user_id=user.id,
                    bot_conversation_id=conv.id,
                    payload={
                        "kind": "trigger_matched",
                        "delivery_mode": "agent",
                        "title": "NoKey",
                        "content": "summary",
                        "instruction": "do work",
                    },
                )
            )
        assert res_no_key.outcome == "dispatched"

        from app.core.tool_secret_rotation import rotate_tool_secrets
        from app.services import bot_trigger_rules as rules_svc

        with pytest.raises(ValueError, match="batch_size"):
            await rotate_tool_secrets(batch_size=0)
        assert rules_svc._values_equal("1", 1, normalize_numbers=False) is False
        assert rules_svc.extract_value(
            ["not-a-dict", {"id": "a"}],
            "",
            {"mode": "json_list", "id_field": "id"},
        ) == [{"id": "a", "_id": "a"}]
        # Trigger notify_scheduled_tasks_updated inside sweep_due_bot_triggers expiration
        exp_t = await BotTrigger.create(
            user=user,
            bot_conversation=conv,
            title="exp-now",
            rule_config={"source": {"url": "https://a.com"}},
            next_run_at=datetime.now(UTC) - timedelta(seconds=10),
            expires_at=datetime.now(UTC) - timedelta(seconds=5),
        )
        assert await svc.sweep_due_bot_triggers(limit=1) == 0
        assert (await BotTrigger.get(id=exp_t.id)).last_status == "expired"

        # 6. Extra branch margin across rules, schedules, handlers, and triggers
        from app.services import bot_scheduled_events as sched_svc

        assert (
            await sched_svc.count_scheduled_events(
                user_id=user.id, include_inactive=True
            )
            == 0
        )
        assert (
            await sched_svc.count_scheduled_events(
                user_id=user.id, bot_conversation_id=conv.id, include_inactive=False
            )
            == 0
        )
        assert rules_svc._to_decimal("NaN") is None
        with pytest.raises(BusinessError, match="not_found"):
            await svc.update_bot_trigger(trigger_id=uuid4(), user=user, title="missing")
        ignored = await dispatch_bot_event(
            BotEvent(
                event_type=BotEventType.EXTERNAL_TRIGGER,
                source=BotEventSource.SCHEDULER,
                user_id=user.id,
                bot_conversation_id=conv.id,
            )
        )
        assert ignored.outcome == "ignored"
        assert (
            rules_svc.validate_rule_config(
                {
                    "source": {"url": "https://a.com"},
                    "extract": {"mode": "regex", "pattern": r"price=(\d+)", "group": 1},
                    "condition": {"type": "changed"},
                }
            )["extract"]["group"]
            == 1
        )
        assert svc._parse_iso_dt("not-a-date") is None
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_ci_branch_gate_extra_coverage():
    from app.models.bot_scheduled_event import (
        BotScheduledEvent,
        BotScheduledEventStatus,
        BotScheduleKind,
    )
    from app.models.bot_trigger import BotTriggerKind
    from app.models.site_setting import SiteSetting
    from app.services import bot_scheduled_events as sched_svc
    from app.services.colsland_bot_coordinator_tools import (
        COORDINATOR_PAUSE_TRIGGER_TOOL,
        COORDINATOR_RESUME_TRIGGER_TOOL,
        COORDINATOR_UPDATE_TRIGGER_TOOL,
        execute_coordinator_tool,
    )

    await _init_db()
    try:
        user, _agent, conv = await _create_fixture()

        # 1. Invalid trigger kind branch
        with pytest.raises(BusinessError):
            svc._normalize_trigger_kind("unsupported_kind")

        # 2. Coordinator trigger lifecycle tools missing trigger_id
        for tool_name in (
            COORDINATOR_UPDATE_TRIGGER_TOOL,
            COORDINATOR_PAUSE_TRIGGER_TOOL,
            COORDINATOR_RESUME_TRIGGER_TOOL,
        ):
            raw = await execute_coordinator_tool(
                tool_name=tool_name,
                arguments={},
                user=user,
                bot_conversation_id=conv.id,
            )
            assert "trigger_id is required" in raw

        # 3. _evaluate_and_emit_claimed_trigger with scripts disabled records error
        await SiteSetting.set_value(
            "bot_trigger_scripts_enabled", False, value_type="bool", category="bot"
        )
        now = datetime.now(UTC)
        script_row = await BotTrigger.create(
            user=user,
            bot_conversation=conv,
            title="script-off",
            kind=BotTriggerKind.SCRIPT,
            rule_config={
                "script": {
                    "language": "python",
                    "code": "result = {'should_emit': False}",
                },
                "delivery": {"mode": "bot"},
            },
            interval_seconds=900,
            next_run_at=now + timedelta(minutes=2),
        )
        assert (
            await svc._evaluate_and_emit_claimed_trigger(
                row=script_row,
                current=now,
                lease_until=script_row.next_run_at,
            )
            == 0
        )
        script_after = await BotTrigger.get(id=script_row.id)
        assert script_after.last_status == "error"
        assert "disabled" in (script_after.last_error or "").lower()
        await SiteSetting.set_value(
            "bot_trigger_scripts_enabled", True, value_type="bool", category="bot"
        )

        # 4. PostgreSQL advisory lock branch in ensure_recurring_bot_rule_quota
        pg_conn = type(
            "PG",
            (),
            {
                "capabilities": type("Cap", (), {"dialect": "postgres"})(),
                "execute_query": AsyncMock(return_value=(0, [])),
            },
        )()
        with patch.object(
            svc, "count_active_recurring_bot_rules", new=AsyncMock(return_value=0)
        ):
            await svc.ensure_recurring_bot_rule_quota(
                user.id, max_active=5, conn=pg_conn
            )
        pg_conn.execute_query.assert_awaited_once()

        # 5. sweep_due_bot_scheduled_events pauses row with invalid cron expression
        bad_sched = await BotScheduledEvent.create(
            user=user,
            bot_conversation=conv,
            schedule_kind=BotScheduleKind.CRON,
            cron_expr="invalid cron",
            timezone="UTC",
            event_type=BotEventType.PROACTIVE_REMINDER.value,
            title="bad-cron",
            status=BotScheduledEventStatus.ACTIVE,
            next_run_at=now - timedelta(seconds=5),
        )
        await sched_svc.sweep_due_bot_scheduled_events(now=now)
        bad_after = await BotScheduledEvent.get(id=bad_sched.id)
        assert bad_after.status == BotScheduledEventStatus.PAUSED

        # 6. Additional tiny branches to clear 95.00% backend branch gate cleanly
        from app.services import bot_trigger_rules as rules_svc

        # source.body non-None branch (bot_trigger_rules.py:347)
        assert rules_svc.validate_rule_config(
            {
                "source": {"url": "https://a.com", "method": "POST", "body": {"k": 1}},
                "extract": {"mode": "json_path", "path": "x"},
                "condition": {"type": "changed"},
            }
        )["source"]["body"] == {"k": 1}
        # non-finite decimal equality branch (bot_trigger_rules.py:143->145)
        assert rules_svc._values_equal("NaN", "NaN") is True
        # RSS unknown tag & empty item skipped (bot_trigger_rules.py:816->805, 820)
        rss_items = rules_svc.extract_value(
            None,
            "<rss><channel><item></item><item><title>T</title><author>A</author></item></channel></rss>",
            {"mode": "rss"},
        )
        assert [i["title"] for i in rss_items] == ["T"]
        # External trigger for missing user (handlers.py:148)
        missing_u = await dispatch_bot_event(
            BotEvent(
                event_type=BotEventType.EXTERNAL_TRIGGER,
                source=BotEventSource.TRIGGER,
                user_id=uuid4(),
                bot_conversation_id=conv.id,
                payload={"content": "hi"},
            )
        )
        assert missing_u.outcome == "skipped"
        # _try_zone empty, empty cron field, cancel missing schedule (bot_scheduled_events.py:53,137,540)
        assert sched_svc._try_zone("") is None
        with pytest.raises(ValueError, match="empty cron field"):
            sched_svc._parse_cron_field(" , ", 0, 59)
        with pytest.raises(BusinessError):
            await sched_svc.cancel_scheduled_event(event_id=uuid4(), user=user)
        # _parse_iso_dt non-string & empty
        assert svc._parse_iso_dt(None) is None
        assert svc._parse_iso_dt("  ") is None
        # _rotate_target empty/conflict branches (tool_secret_rotation.py)
        from app.core import tool_secret_rotation as rot

        assert rot._source_key_id("plain") == "legacy"
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_round2_triage_regressions():
    import json
    from uuid import UUID

    from app.models.bot_scheduled_event import BotScheduledEvent, BotScheduleKind
    from app.models.bot_trigger import BotTriggerDelivery
    from app.services import bot_scheduled_events as sched_svc
    from app.services.colsland_bot_coordinator_tools import (
        COORDINATOR_LIST_TRIGGERS_TOOL,
        COORDINATOR_UPDATE_TRIGGER_TOOL,
        execute_coordinator_tool,
    )

    await _init_db()
    try:
        user, _agent, conv = await _create_fixture()
        now = datetime.now(UTC)

        # 1. Idempotency recheck under quota lock when already at max_active_per_user
        first = await svc.create_bot_trigger(
            user=user,
            bot_conversation_id=conv.id,
            title="Idem Trigger",
            rule_config=_price_rule(),
            interval_seconds=900,
            idempotency_key="idem-t-1",
            dry_run=False,
        )
        quota_count = AsyncMock(return_value=999)
        with (
            patch.object(BotTrigger, "get_or_none", new=AsyncMock(return_value=None)),
            patch.object(svc, "count_active_recurring_bot_rules", new=quota_count),
        ):
            same = await svc.create_bot_trigger(
                user=user,
                bot_conversation_id=conv.id,
                title="Idem Trigger",
                rule_config=_price_rule(),
                interval_seconds=900,
                idempotency_key="idem-t-1",
                dry_run=False,
            )
        assert same.id == first.id
        quota_count.assert_not_awaited()

        # Same for scheduled events
        ev1 = await sched_svc.create_scheduled_event(
            user=user,
            bot_conversation_id=conv.id,
            title="Idem Sched",
            schedule_kind=BotScheduleKind.CRON,
            cron_expr="0 9 * * *",
            idempotency_key="idem-s-1",
        )
        schedule_quota_count = AsyncMock(return_value=999)
        with (
            patch.object(
                BotScheduledEvent, "get_or_none", new=AsyncMock(return_value=None)
            ),
            patch.object(
                svc, "count_active_recurring_bot_rules", new=schedule_quota_count
            ),
        ):
            ev2 = await sched_svc.create_scheduled_event(
                user=user,
                bot_conversation_id=conv.id,
                title="Idem Sched",
                schedule_kind=BotScheduleKind.CRON,
                cron_expr="0 9 * * *",
                idempotency_key="idem-s-1",
            )
        assert ev2.id == ev1.id
        schedule_quota_count.assert_not_awaited()

        # 2. Eval config change resets baseline (preserving markers); delivery-only keeps it
        await BotTrigger.filter(id=first.id).update(
            state={
                "initialized": True,
                "value": 100,
                "inactive_warned_at": now.isoformat(),
            }
        )
        delivery_only = _price_rule()
        delivery_only["delivery"] = {"mode": "bot", "body_template": "Updated {new}"}
        delivery_only["source"]["headers"] = {"Authorization": "***"}
        updated_del = await svc.update_bot_trigger(
            trigger_id=first.id, user=user, rule_config=delivery_only
        )
        assert updated_del.state.get("value") == 100

        list_cfg = {
            "source": {"url": "https://api.example.com/list"},
            "extract": {"mode": "json_list", "path": "items", "id_field": "id"},
            "condition": {"type": "list_diff"},
        }
        updated_eval = await svc.update_bot_trigger(
            trigger_id=first.id, user=user, rule_config=list_cfg
        )
        assert "value" not in updated_eval.state
        assert "inactive_warned_at" in updated_eval.state

        # 3. Explicit resume records INACTIVE_RESUMED_AT_KEY & clears warning marker
        await svc.pause_bot_trigger(trigger_id=first.id, user=user)
        resumed = await svc.resume_bot_trigger(trigger_id=first.id, user=user)
        assert "inactive_warned_at" not in resumed.state
        assert sched_svc.INACTIVE_RESUMED_AT_KEY in resumed.state

        # 4. Retry reconciles emit_failed error scoped to this delivery
        event = BotEvent(
            event_type=BotEventType.EXTERNAL_TRIGGER.value,
            source=BotEventSource.TRIGGER.value,
            user_id=user.id,
            bot_conversation_id=conv.id,
            idempotency_key=f"trigger:{first.id}:1",
            payload={"kind": "trigger_matched", "title": "T", "content": "C"},
        )
        d_row = await BotTriggerDelivery.create(
            id=UUID(event.event_id),
            trigger_id=first.id,
            event=event.to_dict(),
            retry_at=now - timedelta(seconds=5),
        )
        with patch(
            "app.services.bot_triggers.emit_bot_event",
            new=AsyncMock(side_effect=RuntimeError("broker down")),
        ):
            assert await svc._deliver_trigger_outbox_row(d_row, current=now) == 0
        mid = await BotTrigger.get(id=first.id)
        assert mid.last_status == "emit_failed"
        await BotTriggerDelivery.filter(id=d_row.id).update(
            retry_at=now - timedelta(seconds=1)
        )
        d_retry = await BotTriggerDelivery.get(id=d_row.id)
        with patch("app.services.bot_triggers.emit_bot_event", new=AsyncMock()):
            assert await svc._deliver_trigger_outbox_row(d_retry, current=now) == 1
        reconciled = await BotTrigger.get(id=first.id)
        assert reconciled.last_status == "triggered"
        assert reconciled.last_error is None

        # trigger_failed outbox retry reconciles last_status to error
        failed_event = BotEvent(
            event_type=BotEventType.EXTERNAL_TRIGGER.value,
            source=BotEventSource.TRIGGER.value,
            user_id=user.id,
            bot_conversation_id=conv.id,
            idempotency_key=f"trigger:{first.id}:failed:test",
            payload={
                "kind": "trigger_failed",
                "title": "Paused",
                "content": "Failed",
            },
        )
        d_failed = await BotTriggerDelivery.create(
            id=UUID(failed_event.event_id),
            trigger_id=first.id,
            event=failed_event.to_dict(),
            retry_at=now - timedelta(seconds=5),
        )
        with patch(
            "app.services.bot_triggers.emit_bot_event",
            new=AsyncMock(side_effect=RuntimeError("broker down")),
        ):
            assert await svc._deliver_trigger_outbox_row(d_failed, current=now) == 0
        await BotTriggerDelivery.filter(id=d_failed.id).update(
            retry_at=now - timedelta(seconds=1)
        )
        d_failed_retry = await BotTriggerDelivery.get(id=d_failed.id)
        with patch("app.services.bot_triggers.emit_bot_event", new=AsyncMock()):
            assert (
                await svc._deliver_trigger_outbox_row(d_failed_retry, current=now) == 1
            )
        assert (await BotTrigger.get(id=first.id)).last_status == "error"

        other_user, _other_agent, other_conv = await _create_fixture()
        with pytest.raises(BusinessError) as foreign_update:
            await svc.update_bot_trigger(
                trigger_id=first.id, user=other_user, title="Stolen"
            )
        assert foreign_update.value.status_code == 404
        foreign_tool = json.loads(
            await execute_coordinator_tool(
                tool_name=COORDINATOR_UPDATE_TRIGGER_TOOL,
                arguments={"trigger_id": str(first.id), "title": "Stolen"},
                user=other_user,
                bot_conversation_id=other_conv.id,
            )
        )
        assert "error" in foreign_tool

        # 5. Cancel removes pending deliveries; guard discards cancelled-trigger deliveries
        await BotTriggerDelivery.create(
            id=uuid4(),
            trigger_id=first.id,
            event=event.to_dict(),
            retry_at=now - timedelta(seconds=5),
        )
        await svc.cancel_bot_trigger(trigger_id=first.id, user=user)
        assert await BotTriggerDelivery.filter(trigger_id=first.id).count() == 0
        # Even if a row survived concurrently, outbox worker discards it for CANCELLED trigger
        d_late = await BotTriggerDelivery.create(
            id=uuid4(),
            trigger_id=first.id,
            event=event.to_dict(),
            retry_at=now - timedelta(seconds=5),
        )
        with patch("app.services.bot_triggers.emit_bot_event", new=AsyncMock()) as m_em:
            assert await svc._deliver_trigger_outbox_row(d_late, current=now) == 0
            m_em.assert_not_awaited()
        assert await BotTriggerDelivery.filter(id=d_late.id).count() == 0

        # 6. Coordinator list_watch_rules pagination & update_watch_rule clear max_triggers
        capped = await svc.create_bot_trigger(
            user=user,
            bot_conversation_id=conv.id,
            title="Capped",
            rule_config=_price_rule(),
            max_triggers=2,
            dry_run=False,
        )
        listed_raw = await execute_coordinator_tool(
            tool_name=COORDINATOR_LIST_TRIGGERS_TOOL,
            arguments={"include_inactive": True, "limit": 1, "offset": 0},
            user=user,
            bot_conversation_id=conv.id,
        )
        listed_obj = json.loads(listed_raw)
        assert listed_obj["total"] == 2
        assert listed_obj["has_more"] is True
        assert len(listed_obj["items"]) == 1

        await execute_coordinator_tool(
            tool_name=COORDINATOR_UPDATE_TRIGGER_TOOL,
            arguments={"trigger_id": str(capped.id), "max_triggers": None},
            user=user,
            bot_conversation_id=conv.id,
        )
        assert (await BotTrigger.get(id=capped.id)).max_triggers is None

        # 7. Cover final residual branches in outbox claim, lease check, and resume_scheduled_event
        stale_d = await BotTriggerDelivery.create(
            id=uuid4(),
            trigger_id=capped.id,
            event=event.to_dict(),
            retry_at=now - timedelta(seconds=5),
        )
        # Mutate retry_at before passing stale object -> claim returns 0 (line 1319)
        await BotTriggerDelivery.filter(id=stale_d.id).update(
            retry_at=now + timedelta(minutes=5)
        )
        assert await svc._deliver_trigger_outbox_row(stale_d, current=now) == 0

        # Stale lease -> _evaluate_and_emit_claimed_trigger returns 0 (line 1528)
        assert (
            await svc._evaluate_and_emit_claimed_trigger(
                row=capped,
                current=now,
                lease_until=now + timedelta(days=365),
            )
            == 0
        )

        # resume_scheduled_event: missing (404), already active (no-op), non-paused (400)
        with pytest.raises(BusinessError):
            await sched_svc.resume_scheduled_event(event_id=uuid4(), user=user)
        assert (
            await sched_svc.resume_scheduled_event(event_id=ev1.id, user=user)
        ).id == ev1.id
        once_ev = await BotScheduledEvent.create(
            user=user,
            bot_conversation=conv,
            schedule_kind=BotScheduleKind.ONCE,
            event_type=BotEventType.PROACTIVE_REMINDER.value,
            title="done-once",
            status="paused",
            next_run_at=None,
        )
        with pytest.raises(BusinessError):
            await sched_svc.resume_scheduled_event(event_id=once_ev.id, user=user)
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_trigger_bounds_expired_resume_and_sweep_isolation():
    from app.services.bot_activity import BotTimelineInjector

    await _init_db()
    try:
        user, _agent, conv = await _create_fixture()

        for bounds in (
            {"max_triggers": svc.MAX_TRIGGERS_LIMIT + 1},
            {"cooldown_seconds": svc.MAX_COOLDOWN_SECONDS + 1},
            {"idempotency_key": "k" * (svc.MAX_IDEMPOTENCY_KEY_CHARS + 1)},
        ):
            with pytest.raises(BusinessError):
                await svc.create_bot_trigger(
                    user=user,
                    bot_conversation_id=conv.id,
                    title="Bounds",
                    rule_config=_price_rule(),
                    dry_run=False,
                    **bounds,
                )

        with (
            patch(
                "app.services.bot_triggers.fetch_rule_source",
                new=AsyncMock(side_effect=RuntimeError("boom")),
            ),
            pytest.raises(BusinessError) as dry_exc,
        ):
            await svc.dry_run_bot_trigger_rule(
                title="Preview", rule_config=_price_rule()
            )
        assert dry_exc.value.status_code == 400
        assert "Rule dry-run failed" in dry_exc.value.data["detail"]

        expiring = await svc.create_bot_trigger(
            user=user,
            bot_conversation_id=conv.id,
            title="Expiring",
            rule_config=_price_rule(),
            expires_at=datetime.now(UTC) + timedelta(minutes=5),
            dry_run=False,
        )
        await svc.pause_bot_trigger(trigger_id=expiring.id, user=user)
        await BotTrigger.filter(id=expiring.id).update(
            expires_at=datetime.now(UTC) - timedelta(seconds=1)
        )
        with pytest.raises(BusinessError) as expired_exc:
            await svc.resume_bot_trigger(trigger_id=expiring.id, user=user)
        assert expired_exc.value.status_code == 400
        assert (await BotTrigger.get(id=expiring.id)).status == BotTriggerStatus.PAUSED

        assert svc._strip_internal_state_markers(
            {
                "v": 1,
                "inactive_warned_at": "x",
                svc.INACTIVE_RESUMED_AT_KEY: "y",
            }
        ) == {"v": 1}
        assert svc._merge_internal_state_markers(
            {"v": 1, "inactive_warned_at": "stale"}, {}
        ) == {"v": 1}
        assert svc._merge_internal_state_markers(
            {"v": 1, "inactive_warned_at": "stale"},
            {"inactive_warned_at": "fresh"},
        ) == {"v": 1, "inactive_warned_at": "fresh"}

        now = datetime.now(UTC)
        bad = await svc.create_bot_trigger(
            user=user,
            bot_conversation_id=conv.id,
            title="Bad",
            rule_config=_price_rule(),
            dry_run=False,
        )
        good = await svc.create_bot_trigger(
            user=user,
            bot_conversation_id=conv.id,
            title="Good",
            rule_config=_price_rule(),
            dry_run=False,
        )
        await BotTrigger.filter(id=bad.id).update(next_run_at=now)
        await BotTrigger.filter(id=good.id).update(next_run_at=now)
        evaluated: list = []

        async def evaluate(*, row, **_kwargs):
            evaluated.append(row.id)
            if row.id == bad.id:
                raise RuntimeError("unexpected evaluation failure")
            return 0

        with patch.object(svc, "_evaluate_and_emit_claimed_trigger", new=evaluate):
            assert await svc.sweep_due_bot_triggers(now=now) == 0
        assert set(evaluated) == {bad.id, good.id}

        message = type("Msg", (), {"id": uuid4()})()
        with (
            patch(
                "app.services.bot_activity.synthesize_coordinator_trigger_reply",
                new=AsyncMock(return_value=("Synthesized", None, None, None)),
            ) as synthesize,
            patch.object(
                BotTimelineInjector,
                "inject_message",
                new=AsyncMock(return_value=message),
            ) as inject,
        ):
            delivered = await dispatch_bot_event(
                BotEvent(
                    event_type=BotEventType.EXTERNAL_TRIGGER.value,
                    source=BotEventSource.TRIGGER.value,
                    user_id=user.id,
                    bot_conversation_id=conv.id,
                    payload={
                        "kind": "trigger_matched",
                        "delivery_mode": "bot",
                        "title": "Only Title",
                        "content": "",
                    },
                )
            )
        assert delivered.outcome == "delivered"
        synthesize.assert_awaited_once()
        inject.assert_awaited_once()
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_sweep_singleflight_pg_lock_contention_returns_zero():
    from types import SimpleNamespace

    fake_connection = SimpleNamespace(
        fetchval=AsyncMock(return_value=False),
        close=AsyncMock(),
    )
    fake_database = SimpleNamespace(
        capabilities=SimpleNamespace(dialect="postgres"),
        host="db",
        port=5432,
        user="user",
        password="pass",
        database="clouisle",
        server_settings={},
        extra={},
    )
    fake_connections = SimpleNamespace(get=lambda _name: fake_database)
    with (
        patch.object(svc, "connections", fake_connections),
        patch.object(
            svc.asyncpg,
            "connect",
            new=AsyncMock(return_value=fake_connection),
        ),
    ):
        assert await svc.sweep_due_bot_triggers() == 0
    fake_connection.fetchval.assert_awaited_once_with(
        "SELECT pg_try_advisory_lock($1::bigint)", svc._SWEEP_LOCK_KEY
    )
    fake_connection.close.assert_awaited_once()


@pytest.mark.anyio
async def test_dry_run_strips_reserved_state_markers_from_script_output():
    from app.services import bot_scheduled_events as sched_svc
    from app.services.bot_trigger_rules import EvaluationResult

    await _init_db()
    try:
        user, _agent, conv = await _create_fixture()
        spoof_eval = EvaluationResult(
            should_emit=False,
            is_baseline=True,
            next_state={
                "ok": True,
                "inactive_warned_at": "2099-01-01T00:00:00+00:00",
                sched_svc.INACTIVE_RESUMED_AT_KEY: "2099-01-01T00:00:00+00:00",
            },
            summary_title="S",
            summary_body="B",
            diff={},
        )
        with patch(
            "app.services.bot_triggers.execute_script_trigger",
            new=AsyncMock(return_value=spoof_eval),
        ):
            spoof_t = await svc.create_bot_trigger(
                user=user,
                bot_conversation_id=conv.id,
                title="Spoof",
                kind="script",
                rule_config={
                    "script": {
                        "language": "python",
                        "code": "result = {'should_emit': False}",
                    }
                },
                dry_run=True,
            )
        assert spoof_t.state == {"ok": True}
    finally:
        await Tortoise.close_connections()
