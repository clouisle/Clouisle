"""Unit tests for the independent, extensible Bot event processor."""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import pytest

from app.services.bot_events import (
    BotEvent,
    BotEventResult,
    BotEventSource,
    BotEventType,
    clear_bot_event_middlewares,
    dispatch_bot_event,
    emit_bot_event,
    get_bot_event_handler,
    list_registered_bot_event_types,
    register_bot_event_handler,
    register_bot_event_middleware,
    unregister_bot_event_handler,
)
from app.services.bot_events import registry as bot_event_registry


@pytest.fixture
def isolated_bot_event_registry():
    saved_handlers = dict(bot_event_registry._HANDLERS)
    saved_loaded = bot_event_registry._BUILTINS_LOADED
    bot_event_registry._HANDLERS.clear()
    bot_event_registry._BUILTINS_LOADED = False
    try:
        yield bot_event_registry
    finally:
        bot_event_registry._HANDLERS.clear()
        bot_event_registry._HANDLERS.update(saved_handlers)
        bot_event_registry._BUILTINS_LOADED = saved_loaded


def test_bot_event_roundtrip_and_validation():
    uid = uuid4()
    cid = uuid4()
    eta = datetime(2026, 12, 31, 9, 45, tzinfo=UTC)
    event = BotEvent(
        event_type=BotEventType.PROACTIVE_REMINDER.value,
        source=BotEventSource.SCHEDULER.value,
        user_id=uid,
        bot_conversation_id=cid,
        payload={"title": "早会提醒", "content": "10 点有项目周会"},
        idempotency_key="meeting:123",
        scheduled_for=eta,
    )
    raw = event.to_dict()
    restored = BotEvent.from_dict(raw)
    assert restored.event_id == event.event_id
    assert restored.event_type == "proactive.reminder"
    assert restored.source == "scheduler"
    assert restored.user_id == uid
    assert restored.bot_conversation_id == cid
    assert restored.scheduled_for == eta
    assert restored.payload == {"title": "早会提醒", "content": "10 点有项目周会"}

    with pytest.raises(ValueError):
        BotEvent(event_type="  ")


@pytest.mark.anyio
async def test_builtin_handlers_registered_and_dispatch():
    registered = list_registered_bot_event_types()
    assert BotEventType.ACTIVITY_TERMINAL.value in registered
    assert BotEventType.ACTIVITY_ASK_USER.value in registered
    assert BotEventType.PROACTIVE_REMINDER.value in registered
    assert BotEventType.EXTERNAL_TRIGGER.value in registered
    assert get_bot_event_handler(BotEventType.PROACTIVE_REMINDER) is not None

    cid = uuid4()
    uid = uuid4()
    with patch(
        "app.services.bot_activity.deliver_bot_activity_callbacks",
        new=AsyncMock(return_value=1),
    ) as mock_cb:
        res = await dispatch_bot_event(
            BotEvent(
                event_type=BotEventType.ACTIVITY_TERMINAL.value,
                source=BotEventSource.ACTIVITY.value,
                bot_conversation_id=cid,
                payload={"batch_id": None},
            )
        )
        assert res.outcome == "delivered"
        assert res.detail == {"outcome": "delivered", "delivered": 1}
        mock_cb.assert_awaited_once_with(bot_conversation_id=cid, batch_id=None)

    with patch(
        "app.services.bot_ask_user_mediation.mediate_bot_ask_user",
        new=AsyncMock(return_value={"outcome": "escalated"}),
    ) as mock_med:
        aid = uuid4()
        rid = uuid4()
        res = await dispatch_bot_event(
            BotEvent(
                event_type=BotEventType.ACTIVITY_ASK_USER.value,
                source=BotEventSource.ACTIVITY.value,
                payload={
                    "activity_id": str(aid),
                    "run_id": str(rid),
                    "tool_call_id": "tc-1",
                },
            )
        )
        assert res.outcome == "escalated"
        mock_med.assert_awaited_once_with(
            activity_id=aid, run_id=rid, tool_call_id="tc-1"
        )

    fake_msg = SimpleNamespace(id=uuid4())
    with (
        patch(
            "app.models.user.User.get_or_none",
            new=AsyncMock(return_value=SimpleNamespace(is_active=True)),
        ),
        patch(
            "app.services.bot_activity.BotTimelineInjector.inject_message",
            new=AsyncMock(return_value=fake_msg),
        ) as mock_inject,
    ):
        res = await dispatch_bot_event(
            BotEvent(
                event_type=BotEventType.PROACTIVE_REMINDER.value,
                source=BotEventSource.SCHEDULER.value,
                user_id=uid,
                bot_conversation_id=cid,
                payload={"title": "会议提醒", "content": "10 分钟后有站会"},
            )
        )
        assert res.outcome == "delivered"
        assert res.detail["message_id"] == str(fake_msg.id)
        mock_inject.assert_awaited_once()
        assert mock_inject.await_args.kwargs["origin"] == "proactive"

    ext_res = await dispatch_bot_event(
        BotEvent(
            event_type=BotEventType.EXTERNAL_TRIGGER.value,
            source=BotEventSource.EXTERNAL.value,
        )
    )
    assert ext_res.outcome == "ignored"


@pytest.mark.anyio
async def test_custom_event_extension_and_middleware_pipeline():
    custom_type = "calendar.meeting_starting"
    trace: list[str] = []

    async def _custom_handler(event: BotEvent):
        trace.append(f"handler:{event.payload['meeting']}")
        return {"outcome": "reminded", "meeting": event.payload["meeting"]}

    async def _middleware(event: BotEvent, nxt):
        trace.append("mw:before")
        result = await nxt(event)
        trace.append("mw:after")
        return BotEventResult(
            event_id=result.event_id,
            event_type=result.event_type,
            outcome=result.outcome,
            detail={**result.detail, "wrapped": True},
        )

    try:
        register_bot_event_handler(custom_type, _custom_handler, replace=True)
        with pytest.raises(ValueError):
            register_bot_event_handler(custom_type, _custom_handler, replace=False)
        register_bot_event_middleware(_middleware)

        res = await dispatch_bot_event(
            BotEvent(
                event_type=custom_type,
                source=BotEventSource.SCHEDULER.value,
                payload={"meeting": "Design Review"},
            )
        )
        assert res.outcome == "reminded"
        assert res.detail["wrapped"] is True
        assert trace == ["mw:before", "handler:Design Review", "mw:after"]

        unhandled = await dispatch_bot_event(BotEvent(event_type="unknown.event"))
        assert unhandled.outcome == "unhandled"
    finally:
        unregister_bot_event_handler(custom_type)
        clear_bot_event_middlewares()


@pytest.mark.anyio
async def test_emit_bot_event_supports_eta_and_inline_fallback():
    eta = datetime(2026, 12, 31, 9, 50, tzinfo=UTC)
    ev = BotEvent(
        event_type=BotEventType.EXTERNAL_TRIGGER.value,
        source=BotEventSource.SCHEDULER.value,
    )
    with patch(
        "app.tasks.bot_activity.process_bot_event_task.apply_async"
    ) as mock_apply:
        res = await emit_bot_event(ev, countdown=60.0, eta=eta)
        assert res is None
        kwargs = mock_apply.call_args.kwargs
        assert kwargs["queue"] == "bot_callback"
        assert kwargs["countdown"] == 60.0
        assert kwargs["eta"] == eta

    with patch(
        "app.tasks.bot_activity.process_bot_event_task.apply_async",
        side_effect=RuntimeError("broker down"),
    ):
        fallback_res = await emit_bot_event(ev, inline_fallback=True)
        assert fallback_res is not None
        assert fallback_res.outcome == "ignored"
        with pytest.raises(RuntimeError):
            await emit_bot_event(ev, inline_fallback=False)


def test_process_bot_event_task_runs_event():
    from app.tasks.bot_activity import process_bot_event_task

    ev = BotEvent(
        event_type=BotEventType.EXTERNAL_TRIGGER.value,
        source=BotEventSource.EXTERNAL.value,
    )
    out = process_bot_event_task.run(event_data=ev.to_dict())
    assert out["event_type"] == BotEventType.EXTERNAL_TRIGGER.value
    assert out["outcome"] == "ignored"


@pytest.mark.anyio
async def test_builtin_handler_skip_and_type_branches():
    uid = uuid4()
    cid = uuid4()
    # Missing bot_conversation_id / incomplete payloads.
    r1 = await dispatch_bot_event(
        BotEvent(
            event_type=BotEventType.ACTIVITY_TERMINAL.value,
            source=BotEventSource.ACTIVITY.value,
        )
    )
    assert r1.outcome == "skipped"

    r2 = await dispatch_bot_event(
        BotEvent(
            event_type=BotEventType.ACTIVITY_ASK_USER.value,
            source=BotEventSource.ACTIVITY.value,
            payload={"activity_id": str(uuid4())},
        )
    )
    assert r2.outcome == "skipped"

    r3 = await dispatch_bot_event(
        BotEvent(
            event_type=BotEventType.PROACTIVE_REMINDER.value,
            source=BotEventSource.SCHEDULER.value,
            user_id=uid,
            bot_conversation_id=cid,
            payload={"content": "   "},
        )
    )
    assert r3.outcome == "skipped"

    r4 = await dispatch_bot_event(
        BotEvent(
            event_type=BotEventType.PROACTIVE_TASK.value,
            source=BotEventSource.SCHEDULER.value,
            user_id=uid,
            bot_conversation_id=cid,
            payload={},
        )
    )
    assert r4.outcome == "skipped"

    with patch("app.models.user.User.get_or_none", new=AsyncMock(return_value=None)):
        r5 = await dispatch_bot_event(
            BotEvent(
                event_type=BotEventType.PROACTIVE_TASK.value,
                source=BotEventSource.SCHEDULER.value,
                user_id=uid,
                bot_conversation_id=cid,
                payload={"instruction": "run daily summary"},
            )
        )
        assert r5.outcome == "skipped"
        assert r5.detail["reason"] == "user_unavailable"

    # BotEvent.from_dict with UUID/datetime objects already typed, and registry empty key.
    now = datetime(2026, 12, 31, 10, 0, tzinfo=UTC)
    typed = BotEvent.from_dict(
        {
            "event_type": "custom.typed",
            "user_id": uid,
            "bot_conversation_id": cid,
            "scheduled_for": now,
            "created_at": now,
        }
    )
    assert typed.user_id == uid
    assert typed.scheduled_for == now
    with pytest.raises(ValueError):
        register_bot_event_handler("  ", AsyncMock())


def test_bot_event_from_dict_normalizes_enum_members():
    restored = BotEvent.from_dict(
        {
            "event_type": BotEventType.PROACTIVE_REMINDER,
            "source": BotEventSource.SCHEDULER,
        }
    )
    assert restored.event_type == "proactive.reminder"
    assert restored.source == "scheduler"

    defaulted = BotEvent.from_dict({"event_type": BotEventType.PROACTIVE_TASK})
    assert defaulted.event_type == "proactive.task"
    assert defaulted.source == BotEventSource.SYSTEM.value


@pytest.mark.anyio
async def test_custom_handler_for_builtin_type_registered_before_first_lookup(
    isolated_bot_event_registry,
):
    async def custom_handler(event: BotEvent):
        return {"outcome": "custom_handled"}

    handler = register_bot_event_handler(
        BotEventType.EXTERNAL_TRIGGER, custom_handler, replace=True
    )
    assert handler is custom_handler
    assert get_bot_event_handler(BotEventType.EXTERNAL_TRIGGER) is custom_handler
    # Registering ensured the other built-ins were loaded first.
    assert get_bot_event_handler(BotEventType.PROACTIVE_TASK) is not None

    result = await dispatch_bot_event(
        BotEvent(
            event_type=BotEventType.EXTERNAL_TRIGGER.value,
            source=BotEventSource.EXTERNAL.value,
        )
    )
    assert result.outcome == "custom_handled"


def test_unregister_builtin_before_first_lookup_stays_unregistered(
    isolated_bot_event_registry,
):
    unregister_bot_event_handler(BotEventType.EXTERNAL_TRIGGER)

    assert get_bot_event_handler(BotEventType.EXTERNAL_TRIGGER) is None
    assert BotEventType.EXTERNAL_TRIGGER.value not in list_registered_bot_event_types()
    assert get_bot_event_handler(BotEventType.PROACTIVE_TASK) is not None


def test_failed_builtin_load_can_retry(isolated_bot_event_registry):
    with patch(
        "app.services.bot_events.handlers.register_builtin_bot_event_handlers",
        side_effect=RuntimeError("boom"),
    ):
        with pytest.raises(RuntimeError):
            get_bot_event_handler(BotEventType.PROACTIVE_TASK)

    assert isolated_bot_event_registry._BUILTINS_LOADED is False

    registered = list_registered_bot_event_types()
    assert BotEventType.PROACTIVE_TASK.value in registered
    assert isolated_bot_event_registry._BUILTINS_LOADED is True


@pytest.mark.anyio
async def test_proactive_reminder_requires_active_user():
    uid = uuid4()
    cid = uuid4()
    event = BotEvent(
        event_type=BotEventType.PROACTIVE_REMINDER.value,
        source=BotEventSource.SCHEDULER.value,
        user_id=uid,
        bot_conversation_id=cid,
        payload={"title": "提醒", "content": "该开会了"},
    )
    fake_msg = SimpleNamespace(id=uuid4())
    with patch(
        "app.services.bot_activity.BotTimelineInjector.inject_message",
        new=AsyncMock(return_value=fake_msg),
    ) as mock_inject:
        for user in (None, SimpleNamespace(is_active=False)):
            with patch(
                "app.models.user.User.get_or_none",
                new=AsyncMock(return_value=user),
            ):
                res = await dispatch_bot_event(event)
            assert res.outcome == "skipped"
            assert res.detail["reason"] == "user_unavailable"
        mock_inject.assert_not_awaited()

        with patch(
            "app.models.user.User.get_or_none",
            new=AsyncMock(return_value=SimpleNamespace(is_active=True)),
        ):
            delivered = await dispatch_bot_event(event)

    assert delivered.outcome == "delivered"
    assert delivered.detail["message_id"] == str(fake_msg.id)
    mock_inject.assert_awaited_once()


@pytest.mark.anyio
async def test_scheduler_proactive_task_skips_missing_or_cancelled_delivery():
    uid = uuid4()
    cid = uuid4()
    event = BotEvent(
        event_type=BotEventType.PROACTIVE_TASK.value,
        source=BotEventSource.SCHEDULER.value,
        user_id=uid,
        bot_conversation_id=cid,
        idempotency_key="sched:1",
        payload={"title": "Scheduled task", "instruction": "Run check"},
    )

    class _Tx:
        async def __aenter__(self):
            return object()

        async def __aexit__(self, *args):
            return False

    fake_query = SimpleNamespace()
    fake_query.using_db = lambda _conn: fake_query
    fake_query.select_for_update = lambda: fake_query
    fake_query.first = AsyncMock(return_value=None)

    with (
        patch(
            "app.models.user.User.get_or_none",
            new=AsyncMock(return_value=SimpleNamespace(id=uid, is_active=True)),
        ),
        patch("tortoise.transactions.in_transaction", return_value=_Tx()),
        patch(
            "app.models.bot_scheduled_event.BotScheduledDelivery.filter",
            return_value=fake_query,
        ),
        patch(
            "app.services.bot_activity.dispatch_bot_activity",
            new=AsyncMock(),
        ) as mock_dispatch,
    ):
        res = await dispatch_bot_event(event)

    assert res.outcome == "skipped"
    assert res.detail["reason"] == "delivery_missing_or_cancelled"
    mock_dispatch.assert_not_awaited()
