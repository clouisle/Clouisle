"""Personal Colsland Bot endpoint."""

from __future__ import annotations

import asyncio
import json
from typing import Any, AsyncIterator
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import StreamingResponse
from tortoise.transactions import in_transaction

from app.api import deps
from app.models.agent import Agent, Conversation, Message
from app.models.bot_activity import (
    ACTIVE_BOT_ACTIVITY_STATUSES,
    BotActivity,
)
from app.models.colsland import ColslandBot
from app.models.user import User
from app.schemas.colsland import (
    BotActivityDetailOut,
    BotActivityListOut,
    BotActivityOut,
    BotActivitySteerIn,
    BotScheduledEventCreateIn,
    BotScheduledEventListOut,
    BotScheduledEventOut,
    BotTriggerCreateIn,
    BotTriggerDryRunIn,
    BotTriggerDryRunOut,
    BotTriggerListOut,
    BotTriggerOut,
    ColslandBotOut,
    ColslandBotUpdate,
)
from app.schemas.response import Response, success
from app.services.audit_log import AuditLogService
from app.services.bot_activity import (
    BOT_ACTIVITY_EVENTS_CHANNEL,
    cancel_bot_activity,
    get_owned_bot_activity,
    resolve_pending_interaction_for_activity,
    serialize_bot_activity,
    steer_bot_activity,
)
from app.services.colsland_bot import ensure_colsland_bot
from app.services.colsland_bot_avatars import (
    get_bot_avatar_url,
    purge_retired_bot_avatar,
    retire_bot_avatar,
)

router = APIRouter()


def _build_bot_out(
    bot: ColslandBot,
    agent: Agent,
    conversation_id: UUID | None,
) -> ColslandBotOut:
    return ColslandBotOut(
        id=bot.id,
        agent_id=agent.id,
        conversation_id=conversation_id,
        name=agent.name,
        system_prompt=agent.system_prompt,
        icon=agent.icon,
        avatar_url=agent.avatar_url,
        created_at=bot.created_at,
        updated_at=bot.updated_at,
    )


async def _latest_conversation_id(agent_id: UUID, user_id: UUID) -> UUID | None:
    conversation = (
        await Conversation.filter(
            agent_id=agent_id,
            user_id=user_id,
            api_key_id__isnull=True,
            is_internal_worker=False,
        )
        .order_by("-updated_at")
        .first()
    )
    return conversation.id if conversation else None


@router.get("", response_model=Response[ColslandBotOut])
async def get_my_colsland_bot(
    current_user: User = Depends(deps.get_current_active_user),
) -> Any:
    """Return the current user's unique Colsland Bot, creating it lazily once."""
    bot, agent = await ensure_colsland_bot(current_user)
    conversation_id = await _latest_conversation_id(agent.id, current_user.id)
    return success(data=_build_bot_out(bot, agent, conversation_id))


@router.patch("", response_model=Response[ColslandBotOut])
async def update_my_colsland_bot(
    data: ColslandBotUpdate,
    request: Request,
    current_user: User = Depends(deps.get_current_active_user),
) -> Any:
    """Update customizable fields on the current user's personal Colsland Bot."""
    bot, agent = await ensure_colsland_bot(current_user)
    updates = data.model_dump(exclude_unset=True, exclude={"avatar_asset_id"})
    retired_avatar_id = None

    async with in_transaction() as conn:
        agent = await Agent.filter(id=agent.id).using_db(conn).select_for_update().get()
        previous_avatar_url = agent.avatar_url
        if "avatar_asset_id" in data.model_fields_set:
            updates["avatar_url"] = (
                await get_bot_avatar_url(data.avatar_asset_id, current_user.id)
                if data.avatar_asset_id is not None
                else None
            )
        before = AuditLogService.snapshot(agent, "agent")
        for field_name, value in updates.items():
            setattr(agent, field_name, value)
        if updates:
            await agent.save(using_db=conn, update_fields=[*updates, "updated_at"])
        if previous_avatar_url != agent.avatar_url:
            retired_avatar_id = await retire_bot_avatar(
                previous_avatar_url, current_user.id
            )
        changes = AuditLogService.build_changes(
            before, AuditLogService.snapshot(agent, "agent")
        )
    await AuditLogService.log(
        user=current_user,
        action="update_colsland_bot",
        resource_type="agent",
        resource_id=agent.id,
        resource_name=agent.name,
        operation="update",
        status="success",
        request=request,
        changes=changes,
    )

    if retired_avatar_id is not None:
        await purge_retired_bot_avatar(retired_avatar_id)
    conversation_id = await _latest_conversation_id(agent.id, current_user.id)
    return success(data=_build_bot_out(bot, agent, conversation_id))


async def _load_activities_payload(
    user_id: UUID,
    conversation_id: UUID | None,
    *,
    limit: int = 50,
) -> dict[str, Any]:
    base_query = BotActivity.filter(user_id=user_id)
    if conversation_id is not None:
        base_query = base_query.filter(bot_conversation_id=conversation_id)
    active_query = base_query.filter(status__in=ACTIVE_BOT_ACTIVITY_STATUSES)
    active_count = await active_query.count()
    active_rows = await active_query.order_by("-created_at")
    history_rows = (
        await base_query.exclude(status__in=ACTIVE_BOT_ACTIVITY_STATUSES)
        .order_by("-created_at")
        .limit(limit)
    )
    rows = [*active_rows, *history_rows]
    items: list[dict[str, Any]] = []
    for row in rows:
        pending = await resolve_pending_interaction_for_activity(row)
        items.append(serialize_bot_activity(row, pending_interaction=pending))
    return {"items": items, "active_count": active_count}


@router.get("/activities", response_model=Response[BotActivityListOut])
async def list_my_bot_activities(
    conversation_id: UUID | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    current_user: User = Depends(deps.get_current_active_user),
) -> Any:
    """List durable background activities for the current user's Colsland Bot."""
    payload = await _load_activities_payload(
        current_user.id,
        conversation_id,
        limit=limit,
    )
    return success(
        data=BotActivityListOut(
            items=[BotActivityOut.model_validate(item) for item in payload["items"]],
            active_count=payload["active_count"],
        )
    )


def _format_sse(event: str, data: dict[str, Any]) -> str:
    return (
        f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False, default=str)}\n\n"
    )


async def _scheduled_tasks_signature(
    user_id: UUID,
    conversation_id: UUID | None,
) -> str:
    from app.models.bot_scheduled_event import (
        BotScheduledEvent,
        BotScheduledEventStatus,
    )
    from app.models.bot_trigger import BotTrigger, BotTriggerStatus

    sched_q = BotScheduledEvent.filter(
        user_id=user_id,
        status__in=(BotScheduledEventStatus.ACTIVE, BotScheduledEventStatus.PAUSED),
    )
    trig_q = BotTrigger.filter(
        user_id=user_id,
        status__in=(BotTriggerStatus.ACTIVE, BotTriggerStatus.PAUSED),
    )
    if conversation_id is not None:
        sched_q = sched_q.filter(bot_conversation_id=conversation_id)
        trig_q = trig_q.filter(bot_conversation_id=conversation_id)
    sched_rows = await sched_q.order_by("id").values_list(
        "id", "status", "next_run_at", "run_count", "updated_at"
    )
    trig_rows = await trig_q.order_by("id").values_list(
        "id", "status", "next_run_at", "run_count", "last_status", "updated_at"
    )
    return json.dumps({"s": sched_rows, "t": trig_rows}, sort_keys=True, default=str)


@router.get("/activities/stream")
async def stream_my_bot_activities(
    request: Request,
    conversation_id: UUID | None = Query(default=None),
    current_user: User = Depends(deps.get_current_active_user),
) -> StreamingResponse:
    """Stream real-time activity snapshots, patches, and timeline updates via SSE."""

    async def event_generator() -> AsyncIterator[str]:
        target_conv_id = conversation_id
        if target_conv_id is None:
            _bot, agent = await ensure_colsland_bot(current_user)
            target_conv_id = await _latest_conversation_id(agent.id, current_user.id)

        initial = await _load_activities_payload(current_user.id, target_conv_id)
        last_signature = json.dumps(initial["items"], sort_keys=True, default=str)
        last_tasks_signature = await _scheduled_tasks_signature(
            current_user.id, target_conv_id
        )
        yield _format_sse("snapshot", initial)

        pubsub = None
        if target_conv_id is not None:
            try:
                from app.core.redis import get_redis

                redis_client = await get_redis()
                pubsub = redis_client.pubsub()
                await pubsub.subscribe(
                    f"{BOT_ACTIVITY_EVENTS_CHANNEL}:{current_user.id}:{target_conv_id}"
                )
            except Exception:
                pubsub = None

        ticks = 0
        try:
            while not await request.is_disconnected():
                emitted = False
                if pubsub is not None:
                    try:
                        msg = await pubsub.get_message(
                            ignore_subscribe_messages=True, timeout=1.0
                        )
                    except Exception:
                        pubsub = None
                        msg = None
                    if msg and isinstance(msg.get("data"), (str, bytes)):
                        raw_data = (
                            msg["data"].decode("utf-8", errors="ignore")
                            if isinstance(msg["data"], bytes)
                            else msg["data"]
                        )
                        try:
                            parsed = json.loads(raw_data)
                            evt_name = str(parsed.get("event") or "activity_patch")
                            evt_data = parsed.get("data") or {}
                            if isinstance(evt_data, dict):
                                if evt_name == "scheduled_tasks_updated":
                                    last_tasks_signature = (
                                        await _scheduled_tasks_signature(
                                            current_user.id, target_conv_id
                                        )
                                    )
                                yield _format_sse(evt_name, evt_data)
                                emitted = True
                        except json.JSONDecodeError:
                            pass
                else:
                    await asyncio.sleep(1.0)

                ticks += 1
                # Periodic DB reconciliation covers Redis loss or missed wakeups.
                if not emitted and (pubsub is None or ticks % 3 == 0):
                    current = await _load_activities_payload(
                        current_user.id, target_conv_id
                    )
                    signature = json.dumps(
                        current["items"], sort_keys=True, default=str
                    )
                    if signature != last_signature:
                        last_signature = signature
                        yield _format_sse("snapshot", current)
                    tasks_sig = await _scheduled_tasks_signature(
                        current_user.id, target_conv_id
                    )
                    if tasks_sig != last_tasks_signature:
                        last_tasks_signature = tasks_sig
                        yield _format_sse(
                            "scheduled_tasks_updated",
                            {"source": "reconcile", "action": "updated"},
                        )
                if ticks % 15 == 0:
                    yield ": keepalive\n\n"
        finally:
            if pubsub is not None:
                try:
                    await pubsub.close()
                except Exception:
                    pass

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.get("/activities/{activity_id}", response_model=Response[BotActivityDetailOut])
async def get_my_bot_activity_detail(
    activity_id: UUID,
    current_user: User = Depends(deps.get_current_active_user),
) -> Any:
    """Return full detail for one owned Bot activity including worker messages."""
    activity = await get_owned_bot_activity(activity_id, current_user.id)
    pending = await resolve_pending_interaction_for_activity(activity)
    data = serialize_bot_activity(activity, pending_interaction=pending)
    worker_messages: list[dict[str, Any]] = []
    if activity.worker_conversation_id:
        msgs = list(
            await Message.filter(
                conversation_id=activity.worker_conversation_id,
                is_active=True,
            )
            .order_by("-created_at")
            .limit(40)
        )
        msgs.reverse()
        for msg in msgs:
            worker_messages.append(
                {
                    "id": str(msg.id),
                    "role": msg.role.value
                    if hasattr(msg.role, "value")
                    else str(msg.role),
                    "content": msg.content,
                    "tool_name": msg.tool_name,
                    "created_at": msg.created_at.isoformat()
                    if msg.created_at
                    else None,
                }
            )
    data["worker_messages"] = worker_messages
    return success(data=BotActivityDetailOut.model_validate(data))


@router.post(
    "/activities/{activity_id}/cancel", response_model=Response[BotActivityOut]
)
async def cancel_my_bot_activity(
    activity_id: UUID,
    current_user: User = Depends(deps.get_current_active_user),
) -> Any:
    """Cancel an active or waiting Bot activity owned by the current user."""
    activity = await cancel_bot_activity(activity_id=activity_id, user=current_user)
    return success(data=BotActivityOut.model_validate(serialize_bot_activity(activity)))


@router.post("/activities/{activity_id}/steer")
async def steer_my_bot_activity(
    activity_id: UUID,
    body: BotActivitySteerIn,
    current_user: User = Depends(deps.get_current_active_user),
) -> Any:
    """Send a follow-up correction or continuation instruction to a Bot activity."""
    result = await steer_bot_activity(
        activity_id=activity_id,
        user=current_user,
        instruction=body.instruction,
    )
    return success(data=result)


@router.get("/schedules", response_model=Response[BotScheduledEventListOut])
async def list_my_bot_scheduled_events(
    conversation_id: UUID | None = None,
    include_inactive: bool = False,
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    current_user: User = Depends(deps.get_current_active_user),
) -> Any:
    """List scheduled reminders and recurring tasks owned by the current user."""
    from app.services.bot_scheduled_events import (
        count_scheduled_events,
        list_scheduled_events,
        serialize_scheduled_event,
    )

    items = await list_scheduled_events(
        user_id=current_user.id,
        bot_conversation_id=conversation_id,
        include_inactive=include_inactive,
        limit=limit,
        offset=offset,
    )
    total = await count_scheduled_events(
        user_id=current_user.id,
        bot_conversation_id=conversation_id,
        include_inactive=include_inactive,
    )
    return success(
        data=BotScheduledEventListOut(
            items=[
                BotScheduledEventOut.model_validate(serialize_scheduled_event(item))
                for item in items
            ],
            total=total,
        )
    )


@router.post("/schedules", response_model=Response[BotScheduledEventOut])
async def create_my_bot_scheduled_event(
    body: BotScheduledEventCreateIn,
    current_user: User = Depends(deps.get_current_active_user),
) -> Any:
    """Create a one-shot or recurring Bot scheduled event."""
    from app.services.bot_scheduled_events import (
        create_scheduled_event,
        serialize_scheduled_event,
    )
    from app.services.colsland_bot import ensure_colsland_bot

    conv_id = body.conversation_id
    if conv_id is None:
        _bot, agent = await ensure_colsland_bot(current_user)
        conv_id = await _latest_conversation_id(agent.id, current_user.id)
    if conv_id is None:
        from app.schemas.response import BusinessError, ResponseCode

        raise BusinessError(
            code=ResponseCode.CONVERSATION_NOT_FOUND,
            msg_key="conversation_not_found",
            status_code=404,
        )
    item = await create_scheduled_event(
        user=current_user,
        bot_conversation_id=conv_id,
        title=body.title,
        schedule_kind=body.schedule_kind,
        run_at=body.run_at,
        cron_expr=body.cron_expr,
        timezone=body.timezone,
        event_type=body.event_type,
        content=body.content,
        instruction=body.instruction,
        max_runs=body.max_runs,
        idempotency_key=body.idempotency_key,
    )
    return success(
        data=BotScheduledEventOut.model_validate(serialize_scheduled_event(item))
    )


@router.post(
    "/schedules/{event_id}/cancel", response_model=Response[BotScheduledEventOut]
)
async def cancel_my_bot_scheduled_event(
    event_id: UUID,
    current_user: User = Depends(deps.get_current_active_user),
) -> Any:
    """Cancel a scheduled event owned by the current user."""
    from app.services.bot_scheduled_events import (
        cancel_scheduled_event,
        serialize_scheduled_event,
    )

    item = await cancel_scheduled_event(event_id=event_id, user=current_user)
    return success(
        data=BotScheduledEventOut.model_validate(serialize_scheduled_event(item))
    )


@router.post(
    "/schedules/{event_id}/resume", response_model=Response[BotScheduledEventOut]
)
async def resume_my_bot_scheduled_event(
    event_id: UUID,
    current_user: User = Depends(deps.get_current_active_user),
) -> Any:
    """Resume a recurring schedule owned by the current user."""
    from app.services.bot_scheduled_events import (
        resume_scheduled_event,
        serialize_scheduled_event,
    )

    item = await resume_scheduled_event(event_id=event_id, user=current_user)
    return success(
        data=BotScheduledEventOut.model_validate(serialize_scheduled_event(item))
    )


@router.get("/triggers", response_model=Response[BotTriggerListOut])
async def list_my_bot_triggers(
    conversation_id: UUID | None = None,
    include_inactive: bool = False,
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    current_user: User = Depends(deps.get_current_active_user),
) -> Any:
    """List deterministic watch rule triggers owned by the current user."""
    from app.services.bot_triggers import (
        count_bot_triggers,
        list_bot_triggers,
        serialize_bot_trigger,
    )

    items = await list_bot_triggers(
        user_id=current_user.id,
        bot_conversation_id=conversation_id,
        include_inactive=include_inactive,
        limit=limit,
        offset=offset,
    )
    total = await count_bot_triggers(
        user_id=current_user.id,
        bot_conversation_id=conversation_id,
        include_inactive=include_inactive,
    )
    return success(
        data=BotTriggerListOut(
            items=[
                BotTriggerOut.model_validate(serialize_bot_trigger(item))
                for item in items
            ],
            total=total,
        )
    )


@router.post("/triggers/dry-run", response_model=Response[BotTriggerDryRunOut])
async def dry_run_my_bot_trigger(
    body: BotTriggerDryRunIn,
    current_user: User = Depends(deps.get_current_active_user),
) -> Any:
    """Validate and preview a watch rule without persisting or emitting."""
    _ = current_user
    from app.services.bot_triggers import dry_run_bot_trigger_rule

    preview = await dry_run_bot_trigger_rule(
        title=body.title,
        kind=body.kind,
        rule_config=body.rule_config,
        prev_state=body.prev_state,
    )
    return success(data=BotTriggerDryRunOut.model_validate(preview))


@router.post("/triggers", response_model=Response[BotTriggerOut])
async def create_my_bot_trigger(
    body: BotTriggerCreateIn,
    current_user: User = Depends(deps.get_current_active_user),
) -> Any:
    """Create a deterministic watch rule trigger."""
    from app.services.bot_triggers import create_bot_trigger, serialize_bot_trigger
    from app.services.colsland_bot import ensure_colsland_bot

    conv_id = body.conversation_id
    if conv_id is None:
        _bot, agent = await ensure_colsland_bot(current_user)
        conv_id = await _latest_conversation_id(agent.id, current_user.id)
    if conv_id is None:
        from app.schemas.response import BusinessError, ResponseCode

        raise BusinessError(
            code=ResponseCode.CONVERSATION_NOT_FOUND,
            msg_key="conversation_not_found",
            status_code=404,
        )
    item = await create_bot_trigger(
        user=current_user,
        bot_conversation_id=conv_id,
        title=body.title,
        kind=body.kind,
        rule_config=body.rule_config,
        schedule_mode=body.schedule_mode,
        interval_seconds=body.interval_seconds,
        cron_expr=body.cron_expr,
        timezone=body.timezone,
        max_triggers=body.max_triggers,
        cooldown_seconds=body.cooldown_seconds,
        expires_at=body.expires_at,
        idempotency_key=body.idempotency_key,
        dry_run=body.dry_run,
    )
    return success(data=BotTriggerOut.model_validate(serialize_bot_trigger(item)))


@router.post("/triggers/{trigger_id}/pause", response_model=Response[BotTriggerOut])
async def pause_my_bot_trigger(
    trigger_id: UUID,
    current_user: User = Depends(deps.get_current_active_user),
) -> Any:
    """Pause a watch rule trigger owned by the current user."""
    from app.services.bot_triggers import pause_bot_trigger, serialize_bot_trigger

    item = await pause_bot_trigger(trigger_id=trigger_id, user=current_user)
    return success(data=BotTriggerOut.model_validate(serialize_bot_trigger(item)))


@router.post("/triggers/{trigger_id}/resume", response_model=Response[BotTriggerOut])
async def resume_my_bot_trigger(
    trigger_id: UUID,
    current_user: User = Depends(deps.get_current_active_user),
) -> Any:
    """Resume a paused watch rule trigger owned by the current user."""
    from app.services.bot_triggers import resume_bot_trigger, serialize_bot_trigger

    item = await resume_bot_trigger(trigger_id=trigger_id, user=current_user)
    return success(data=BotTriggerOut.model_validate(serialize_bot_trigger(item)))


@router.post("/triggers/{trigger_id}/cancel", response_model=Response[BotTriggerOut])
async def cancel_my_bot_trigger(
    trigger_id: UUID,
    current_user: User = Depends(deps.get_current_active_user),
) -> Any:
    """Cancel a watch rule trigger owned by the current user."""
    from app.services.bot_triggers import cancel_bot_trigger, serialize_bot_trigger

    item = await cancel_bot_trigger(trigger_id=trigger_id, user=current_user)
    return success(data=BotTriggerOut.model_validate(serialize_bot_trigger(item)))
