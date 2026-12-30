"""Celery tasks for Colsland Bot asynchronous activity callbacks."""

from __future__ import annotations

import asyncio
import logging
from uuid import UUID

from celery import shared_task

logger = logging.getLogger(__name__)


def _run_async(coro):
    try:
        loop = asyncio.get_event_loop()
    except RuntimeError:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
    if loop.is_running():  # pragma: no cover - worker-thread safety
        return asyncio.run_coroutine_threadsafe(coro, loop).result()
    return loop.run_until_complete(coro)


@shared_task(
    name="app.tasks.bot_activity.deliver_bot_activity_callback",
    bind=True,
    max_retries=2,
    default_retry_delay=3,
)
def deliver_bot_activity_callback_task(
    self,
    *,
    bot_conversation_id: str,
    batch_id: str | None = None,
) -> dict:
    """Coalesce and deliver completed BotActivity callbacks into the Bot thread."""
    from app.services.bot_activity import deliver_bot_activity_callbacks

    conv_uuid = UUID(bot_conversation_id)
    batch_uuid = UUID(batch_id) if batch_id else None
    try:
        delivered = _run_async(
            deliver_bot_activity_callbacks(
                bot_conversation_id=conv_uuid,
                batch_id=batch_uuid,
            )
        )
        return {"delivered": delivered}
    except Exception as exc:
        logger.warning(
            "Bot activity callback delivery failed for conversation %s",
            bot_conversation_id,
            exc_info=True,
        )
        raise self.retry(exc=exc)


@shared_task(
    name="app.tasks.bot_activity.mediate_bot_ask_user",
    bind=True,
    max_retries=1,
    default_retry_delay=2,
)
def mediate_bot_ask_user_task(
    self,
    *,
    activity_id: str,
    run_id: str,
    tool_call_id: str,
) -> dict:
    """Mediate a waiting sub-agent ``ask_user`` call through the owning Bot."""
    from app.services.bot_ask_user_mediation import mediate_bot_ask_user

    try:
        return _run_async(
            mediate_bot_ask_user(
                activity_id=UUID(activity_id),
                run_id=UUID(run_id),
                tool_call_id=tool_call_id,
            )
        )
    except Exception as exc:
        logger.warning(
            "Bot ask_user mediation task failed for activity %s",
            activity_id,
            exc_info=True,
        )
        raise self.retry(exc=exc)


@shared_task(
    name="app.tasks.bot_activity.process_bot_event",
    bind=True,
    max_retries=2,
    default_retry_delay=3,
)
def process_bot_event_task(
    self,
    *,
    event_data: dict,
) -> dict:
    """Unified Celery entrypoint for the independent Bot event processor."""
    from app.services.bot_events import BotEvent, dispatch_bot_event

    event = BotEvent.from_dict(event_data)
    try:
        result = _run_async(dispatch_bot_event(event))
    except Exception as exc:
        logger.warning(
            "Bot event processing failed for type=%s id=%s",
            event.event_type,
            event.event_id,
            exc_info=True,
        )
        raise self.retry(exc=exc)
    if result.outcome == "mediation_busy":
        from app.services.bot_ask_user_mediation import MEDIATION_LEASE

        raise self.retry(countdown=MEDIATION_LEASE.total_seconds())
    return {
        "event_id": result.event_id,
        "event_type": result.event_type,
        "outcome": result.outcome,
        "detail": result.detail,
    }


@shared_task(
    name="app.tasks.bot_activity.sweep_due_bot_scheduled_events",
    bind=True,
    max_retries=0,
)
def sweep_due_bot_scheduled_events_task(self) -> dict:
    """Periodically sweep due one-shot and recurring Bot scheduled events."""
    from app.services.bot_scheduled_events import sweep_due_bot_scheduled_events

    dispatched = _run_async(sweep_due_bot_scheduled_events())
    return {"dispatched": dispatched}
