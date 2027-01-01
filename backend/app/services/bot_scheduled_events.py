"""Persistent scheduler service for one-shot and recurring Colsland Bot events.

Timezone resolution follows strict precedence:
1. Explicit ``timezone`` argument (validated IANA name)
2. Backend system configuration (``settings.TIMEZONE``)
3. ``UTC`` fallback if no configured value is valid
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from tortoise import Tortoise
from tortoise.exceptions import IntegrityError
from tortoise.transactions import in_transaction

from app.core.config import settings
from app.core.timezone import now_utc
from app.models.agent import Conversation
from app.models.bot_scheduled_event import (
    BotScheduledDelivery,
    BotScheduledEvent,
    BotScheduledEventStatus,
    BotScheduleKind,
)
from app.models.user import User
from app.schemas.response import BusinessError, ResponseCode
from app.services.audit_log import AuditLogService
from app.services.bot_events import (
    BotEvent,
    BotEventSource,
    BotEventType,
    dispatch_bot_event,
)

logger = logging.getLogger(__name__)

DEFAULT_SWEEP_LIMIT = 50
INACTIVE_RESUMED_AT_KEY = "_inactive_resumed_at"
INACTIVE_WARNED_AT_KEY = "_inactive_warned_at"
ALLOWED_SCHEDULED_EVENT_TYPES: frozenset[str] = frozenset(
    {
        BotEventType.PROACTIVE_REMINDER.value,
        BotEventType.PROACTIVE_TASK.value,
    }
)


def _try_zone(raw: Any) -> str | None:
    if not isinstance(raw, str) or not raw.strip():
        return None
    name = raw.strip()
    try:
        ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        return None
    return name


def resolve_effective_timezone(
    explicit_timezone: str | None = None,
) -> str:
    """Resolve IANA timezone: explicit > system config > UTC."""
    if explicit_timezone is not None:
        if not isinstance(explicit_timezone, str):
            raise BusinessError(
                code=ResponseCode.VALIDATION_ERROR,
                msg_key="validation_error",
                status_code=400,
                data={"detail": f"Invalid timezone: {explicit_timezone}"},
            )
        if explicit_timezone.strip():
            valid = _try_zone(explicit_timezone)
            if valid is None:
                raise BusinessError(
                    code=ResponseCode.VALIDATION_ERROR,
                    msg_key="validation_error",
                    status_code=400,
                    data={"detail": f"Invalid timezone: {explicit_timezone}"},
                )
            return valid

    system_tz = _try_zone(getattr(settings, "TIMEZONE", None))
    if system_tz:
        return system_tz

    return "UTC"


def _parse_iso_to_utc(raw: str | datetime, tz_name: str) -> datetime:
    if isinstance(raw, datetime):
        dt = raw
    else:
        text = raw.strip()
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        try:
            dt = datetime.fromisoformat(text)
        except ValueError as exc:
            raise BusinessError(
                code=ResponseCode.VALIDATION_ERROR,
                msg_key="validation_error",
                status_code=400,
                data={"detail": f"Invalid run_at datetime: {raw}"},
            ) from exc
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=ZoneInfo(tz_name))
    return dt.astimezone(UTC)


def _parse_cron_field(token: str, minimum: int, maximum: int) -> frozenset[int]:
    values: set[int] = set()
    for part in token.split(","):
        part = part.strip()
        if not part:
            raise ValueError("empty cron field part")
        if "/" in part:
            range_part, step_part = part.split("/", 1)
            step = int(step_part)
            if step <= 0:
                raise ValueError("step must be positive")
        else:
            range_part, step = part, 1
        if range_part == "*":
            start, end = minimum, maximum
        elif "-" in range_part:
            raw_start, raw_end = range_part.split("-", 1)
            start, end = int(raw_start), int(raw_end)
        else:
            start = end = int(range_part)
        if start < minimum or end > maximum or start > end:
            raise ValueError("cron value out of range")
        values.update(range(start, end + 1, step))
    if not values:
        raise ValueError("empty cron field")
    return frozenset(values)


def compute_next_cron_run_at(
    cron_expr: str,
    tz_name: str,
    *,
    base_time: datetime | None = None,
) -> datetime:
    """Compute the next UTC trigger time for a 5-field cron expression."""
    parts = cron_expr.strip().split()
    if len(parts) != 5:
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="validation_error",
            status_code=400,
            data={"detail": f"Invalid cron expression: {cron_expr}"},
        )
    try:
        minutes = _parse_cron_field(parts[0], 0, 59)
        hours = _parse_cron_field(parts[1], 0, 23)
        days = _parse_cron_field(parts[2], 1, 31)
        months = _parse_cron_field(parts[3], 1, 12)
        raw_dow = _parse_cron_field(parts[4], 0, 7)
        # Convert cron DOW (0/7=Sun, 1=Mon..6=Sat) to Python weekday (0=Mon..6=Sun).
        weekdays = frozenset(6 if d in (0, 7) else d - 1 for d in raw_dow)
    except ValueError as exc:
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="validation_error",
            status_code=400,
            data={"detail": f"Invalid cron expression: {cron_expr}"},
        ) from exc

    dom_restricted = not parts[2].strip().startswith("*")
    dow_restricted = not parts[4].strip().startswith("*")
    zone = ZoneInfo(tz_name)
    anchor_local = (base_time or now_utc()).astimezone(zone)
    candidate = anchor_local.replace(second=0, microsecond=0).astimezone(
        UTC
    ) + timedelta(minutes=1)
    deadline = candidate + timedelta(days=366 * 4)
    while candidate <= deadline:
        local = candidate.astimezone(zone)
        if local.month not in months:
            if local.month == 12:
                year, month = local.year + 1, 1
            else:
                year, month = local.year, local.month + 1
            candidate = datetime(year, month, 1, tzinfo=zone).astimezone(UTC)
            continue
        dom_match = local.day in days
        dow_match = local.weekday() in weekdays
        day_matches = (
            (dom_match or dow_match)
            if (dom_restricted and dow_restricted)
            else (dom_match and dow_match)
        )
        if not day_matches:
            next_date = local.date() + timedelta(days=1)
            candidate = datetime(
                next_date.year, next_date.month, next_date.day, tzinfo=zone
            ).astimezone(UTC)
            continue
        if local.hour not in hours:
            # Multi-hour DST fallbacks (e.g. Antarctica/Troll's 2h shift) can
            # make naive wall-clock hour advancement move backwards or jump
            # past a repeated hour. Only accept a strict 0 < delta <= 1h.
            next_hour = local.replace(
                minute=0, second=0, microsecond=0, fold=0
            ) + timedelta(hours=1)
            next_utc = next_hour.astimezone(UTC)
            if next_utc <= candidate or next_utc - candidate > timedelta(hours=1):
                candidate += timedelta(minutes=1)
            else:
                candidate = next_utc
            continue
        if local.minute not in minutes:
            candidate += timedelta(minutes=1)
            continue
        return candidate

    raise BusinessError(
        code=ResponseCode.VALIDATION_ERROR,
        msg_key="validation_error",
        status_code=400,
        data={"detail": f"Cron expression has no upcoming run: {cron_expr}"},
    )


def serialize_scheduled_event(item: BotScheduledEvent) -> dict[str, Any]:
    return {
        "id": str(item.id),
        "user_id": str(item.user_id),
        "bot_conversation_id": str(item.bot_conversation_id),
        "schedule_kind": (
            item.schedule_kind.value
            if hasattr(item.schedule_kind, "value")
            else str(item.schedule_kind)
        ),
        "run_at": item.run_at.isoformat() if item.run_at else None,
        "cron_expr": item.cron_expr,
        "timezone": item.timezone,
        "event_type": item.event_type,
        "title": item.title,
        "payload": {
            k: v
            for k, v in dict(item.payload or {}).items()
            if not str(k).startswith("_inactive_")
        },
        "status": (
            item.status.value if hasattr(item.status, "value") else str(item.status)
        ),
        "next_run_at": item.next_run_at.isoformat() if item.next_run_at else None,
        "last_run_at": item.last_run_at.isoformat() if item.last_run_at else None,
        "run_count": int(item.run_count or 0),
        "max_runs": item.max_runs,
        "created_at": item.created_at.isoformat() if item.created_at else None,
        "updated_at": item.updated_at.isoformat() if item.updated_at else None,
    }


async def _ensure_bot_conversation_owned(
    bot_conversation_id: UUID,
    user_id: UUID,
) -> None:
    exists = await Conversation.filter(
        id=bot_conversation_id,
        user_id=user_id,
        is_internal_worker=False,
        agent__is_colsland_bot=True,
    ).exists()
    if not exists:
        raise BusinessError(
            code=ResponseCode.CONVERSATION_NOT_FOUND,
            msg_key="conversation_not_found",
            status_code=404,
        )


async def create_scheduled_event(
    *,
    user: User,
    bot_conversation_id: UUID,
    title: str,
    schedule_kind: BotScheduleKind | str = BotScheduleKind.ONCE,
    run_at: str | datetime | None = None,
    cron_expr: str | None = None,
    timezone: str | None = None,
    event_type: str = BotEventType.PROACTIVE_REMINDER.value,
    content: str | None = None,
    instruction: str | None = None,
    payload: dict[str, Any] | None = None,
    max_runs: int | None = None,
    idempotency_key: str | None = None,
) -> BotScheduledEvent:
    """Create a persistent one-shot or recurring Bot scheduled event."""
    await _ensure_bot_conversation_owned(bot_conversation_id, user.id)

    idempotency_key = (idempotency_key or "").strip() or None

    cleaned_title = title.strip()[:200]
    if not cleaned_title:
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="validation_error",
            status_code=400,
            data={"detail": "title must not be empty"},
        )

    if max_runs is not None and (
        isinstance(max_runs, bool) or not isinstance(max_runs, int) or max_runs < 1
    ):
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="validation_error",
            status_code=400,
            data={"detail": f"max_runs must be a positive integer: {max_runs!r}"},
        )

    if idempotency_key:
        existing = await BotScheduledEvent.get_or_none(
            user_id=user.id,
            idempotency_key=idempotency_key,
        )
        if existing is not None:
            return existing

    try:
        kind = (
            schedule_kind
            if isinstance(schedule_kind, BotScheduleKind)
            else BotScheduleKind(str(schedule_kind).strip().lower())
        )
    except ValueError as exc:
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="validation_error",
            status_code=400,
            data={"detail": f"Invalid schedule_kind: {schedule_kind}"},
        ) from exc

    normalized_type = str(event_type or BotEventType.PROACTIVE_REMINDER.value).strip()
    if normalized_type not in ALLOWED_SCHEDULED_EVENT_TYPES:
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="validation_error",
            status_code=400,
            data={"detail": f"Unsupported event_type: {normalized_type}"},
        )

    effective_tz = resolve_effective_timezone(timezone)
    run_at_utc: datetime | None = None
    next_run_at: datetime | None = None
    cleaned_cron: str | None = None
    effective_max_runs = max_runs

    if kind == BotScheduleKind.ONCE:
        if run_at is None or (isinstance(run_at, str) and not run_at.strip()):
            raise BusinessError(
                code=ResponseCode.VALIDATION_ERROR,
                msg_key="validation_error",
                status_code=400,
                data={"detail": "run_at is required for once schedules"},
            )
        run_at_utc = _parse_iso_to_utc(run_at, effective_tz)
        if run_at_utc <= now_utc():
            raise BusinessError(
                code=ResponseCode.VALIDATION_ERROR,
                msg_key="validation_error",
                status_code=400,
                data={"detail": "run_at must be in the future"},
            )
        next_run_at = run_at_utc
        effective_max_runs = 1
    else:
        if not cron_expr or not cron_expr.strip():
            raise BusinessError(
                code=ResponseCode.VALIDATION_ERROR,
                msg_key="validation_error",
                status_code=400,
                data={"detail": "cron_expr is required for cron schedules"},
            )
        cleaned_cron = cron_expr.strip()
        next_run_at = compute_next_cron_run_at(cleaned_cron, effective_tz)
        if (
            effective_max_runs is None or effective_max_runs > 1
        ) and not idempotency_key:
            from app.services.bot_triggers import ensure_recurring_bot_rule_quota

            await ensure_recurring_bot_rule_quota(user.id)

    merged_payload: dict[str, Any] = {
        key: value
        for key, value in (payload or {}).items()
        if key not in (INACTIVE_RESUMED_AT_KEY, INACTIVE_WARNED_AT_KEY)
    }
    merged_payload.setdefault("title", cleaned_title)
    if content is not None and content.strip():
        merged_payload["content"] = content.strip()
    if instruction is not None and instruction.strip():
        merged_payload["instruction"] = instruction.strip()
    if (
        normalized_type == BotEventType.PROACTIVE_REMINDER.value
        and not merged_payload.get("content")
    ):
        merged_payload["content"] = cleaned_title
    if (
        normalized_type == BotEventType.PROACTIVE_TASK.value
        and not merged_payload.get("instruction")
        and not merged_payload.get("content")
    ):
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="validation_error",
            status_code=400,
            data={"detail": "instruction or content is required for proactive.task"},
        )

    try:
        async with in_transaction() as conn:
            is_recurring = kind == BotScheduleKind.CRON and (
                effective_max_runs is None or effective_max_runs > 1
            )
            if is_recurring or idempotency_key:
                from app.services.bot_triggers import _acquire_user_quota_lock

                await _acquire_user_quota_lock(conn, user.id)
            if idempotency_key:
                existing = (
                    await BotScheduledEvent.filter(
                        user_id=user.id,
                        idempotency_key=idempotency_key,
                    )
                    .using_db(conn)
                    .first()
                )
                if existing is not None:
                    return existing
            if is_recurring:
                from app.services.bot_triggers import ensure_recurring_bot_rule_quota

                await ensure_recurring_bot_rule_quota(user.id, conn=conn)
            item = await BotScheduledEvent.create(
                id=uuid4(),
                user_id=user.id,
                bot_conversation_id=bot_conversation_id,
                schedule_kind=kind,
                run_at=run_at_utc,
                cron_expr=cleaned_cron,
                timezone=effective_tz,
                event_type=normalized_type,
                title=cleaned_title,
                payload=merged_payload,
                status=BotScheduledEventStatus.ACTIVE,
                next_run_at=next_run_at,
                max_runs=effective_max_runs,
                idempotency_key=idempotency_key,
                using_db=conn,
            )
    except IntegrityError:
        if idempotency_key:
            existing = await BotScheduledEvent.get_or_none(
                user_id=user.id,
                idempotency_key=idempotency_key,
            )
            if existing is not None:
                return existing
        raise

    await AuditLogService.log(
        user=user,
        action="create_bot_scheduled_event",
        resource_type="bot_scheduled_event",
        resource_id=item.id,
        resource_name=item.title,
        operation="create",
        status="success",
        changes=AuditLogService.build_changes(
            {},
            {
                "status": item.status.value,
                "schedule_kind": kind.value,
                "event_type": normalized_type,
                "timezone": effective_tz,
                "next_run_at": next_run_at.isoformat() if next_run_at else None,
            },
        ),
        metadata={
            "schedule_kind": kind.value,
            "event_type": normalized_type,
            "timezone": effective_tz,
            "next_run_at": next_run_at.isoformat() if next_run_at else None,
        },
    )
    from app.services.bot_triggers import notify_scheduled_tasks_updated

    await notify_scheduled_tasks_updated(
        user.id,
        bot_conversation_id,
        source="schedule",
        action="created",
        item_id=item.id,
    )
    return item


async def list_scheduled_events(
    *,
    user_id: UUID,
    bot_conversation_id: UUID | None = None,
    include_inactive: bool = False,
    limit: int = 50,
    offset: int = 0,
) -> list[BotScheduledEvent]:
    """List scheduled Bot events owned by ``user_id``."""
    query = BotScheduledEvent.filter(user_id=user_id)
    if bot_conversation_id is not None:
        query = query.filter(bot_conversation_id=bot_conversation_id)
    if not include_inactive:
        query = query.filter(
            status__in=(
                BotScheduledEventStatus.ACTIVE,
                BotScheduledEventStatus.PAUSED,
            )
        )
    return list(
        await query.order_by("-created_at", "-id")
        .offset(max(0, int(offset)))
        .limit(max(1, min(limit, 100)))
    )


async def count_scheduled_events(
    *,
    user_id: UUID,
    bot_conversation_id: UUID | None = None,
    include_inactive: bool = False,
) -> int:
    """Count scheduled Bot events owned by ``user_id``."""
    query = BotScheduledEvent.filter(user_id=user_id)
    if bot_conversation_id is not None:
        query = query.filter(bot_conversation_id=bot_conversation_id)
    if not include_inactive:
        query = query.filter(
            status__in=(
                BotScheduledEventStatus.ACTIVE,
                BotScheduledEventStatus.PAUSED,
            )
        )
    return int(await query.count())


async def cancel_scheduled_event(
    *,
    event_id: UUID,
    user: User,
) -> BotScheduledEvent:
    """Cancel a scheduled Bot event owned by ``user``."""
    dialect = Tortoise.get_connection("default").capabilities.dialect
    before: dict[str, Any] | None = None
    async with in_transaction() as conn:
        query = BotScheduledEvent.filter(id=event_id, user_id=user.id).using_db(conn)
        if dialect != "sqlite":
            query = query.select_for_update()
        item = await query.first()
        if item is None:
            raise BusinessError(
                code=ResponseCode.NOT_FOUND,
                msg_key="not_found",
                status_code=404,
            )

        pending_deleted = await (
            BotScheduledDelivery.filter(schedule_id=item.id).using_db(conn).delete()
        )
        if item.status == BotScheduledEventStatus.CANCELLED or (
            item.status == BotScheduledEventStatus.COMPLETED and not pending_deleted
        ):
            return item

        before = {
            "status": item.status.value,
            "next_run_at": item.next_run_at.isoformat() if item.next_run_at else None,
        }
        item.status = BotScheduledEventStatus.CANCELLED
        item.next_run_at = None
        await item.save(
            using_db=conn, update_fields=["status", "next_run_at", "updated_at"]
        )

    assert before is not None
    after = {"status": item.status.value, "next_run_at": None}
    await AuditLogService.log(
        user=user,
        action="cancel_bot_scheduled_event",
        resource_type="bot_scheduled_event",
        resource_id=item.id,
        resource_name=item.title,
        operation="update",
        status="success",
        changes=AuditLogService.build_changes(before, after),
    )
    from app.services.bot_triggers import notify_scheduled_tasks_updated

    await notify_scheduled_tasks_updated(
        user.id,
        item.bot_conversation_id,
        source="schedule",
        action="cancelled",
        item_id=item.id,
    )
    return item


async def resume_scheduled_event(*, event_id: UUID, user: User) -> BotScheduledEvent:
    """Resume a paused cron schedule from its next future occurrence."""
    from app.services.bot_triggers import (
        ensure_recurring_bot_rule_quota,
        is_recurring_limit,
        notify_scheduled_tasks_updated,
    )

    dialect = Tortoise.get_connection("default").capabilities.dialect
    async with in_transaction() as conn:
        query = BotScheduledEvent.filter(id=event_id, user_id=user.id).using_db(conn)
        if dialect != "sqlite":
            query = query.select_for_update()
        item = await query.first()
        if item is None:
            raise BusinessError(
                code=ResponseCode.NOT_FOUND, msg_key="not_found", status_code=404
            )
        if item.status == BotScheduledEventStatus.ACTIVE:
            return item
        if (
            item.status != BotScheduledEventStatus.PAUSED
            or item.schedule_kind != BotScheduleKind.CRON
            or not item.cron_expr
            or (item.max_runs is not None and item.run_count >= item.max_runs)
        ):
            raise BusinessError(
                code=ResponseCode.VALIDATION_ERROR,
                msg_key="validation_error",
                status_code=400,
                data={
                    "detail": "Only paused recurring schedules with runs remaining can be resumed"
                },
            )
        if is_recurring_limit(item.max_runs):
            await ensure_recurring_bot_rule_quota(user.id, conn=conn)
        current = now_utc()
        before = AuditLogService.snapshot(item, "bot_scheduled_event")
        item.next_run_at = compute_next_cron_run_at(
            item.cron_expr, item.timezone, base_time=current
        )
        item.status = BotScheduledEventStatus.ACTIVE
        payload = dict(item.payload or {})
        payload.pop(INACTIVE_WARNED_AT_KEY, None)
        payload[INACTIVE_RESUMED_AT_KEY] = current.isoformat()
        item.payload = payload
        await item.save(
            using_db=conn,
            update_fields=["status", "next_run_at", "payload", "updated_at"],
        )

    await AuditLogService.log(
        user=user,
        action="resume_bot_scheduled_event",
        resource_type="bot_scheduled_event",
        resource_id=item.id,
        resource_name=item.title,
        operation="update",
        status="success",
        changes=AuditLogService.build_changes(
            before, AuditLogService.snapshot(item, "bot_scheduled_event")
        ),
    )
    await notify_scheduled_tasks_updated(
        user.id,
        item.bot_conversation_id,
        source="schedule",
        action="resumed",
        item_id=item.id,
    )
    return item


async def sweep_due_bot_scheduled_events(
    *,
    limit: int = DEFAULT_SWEEP_LIMIT,
    now: datetime | None = None,
) -> int:
    """Record due occurrences durably, then attempt pending deliveries."""
    current = (now or now_utc()).astimezone(UTC)
    dialect = Tortoise.get_connection("default").capabilities.dialect

    # Lazily pause long-inactive owners of due recurring cron schedules outside
    # the row-locking transaction so LLM synthesis never holds DB locks.
    from tortoise.expressions import Q

    from app.services.bot_triggers import (
        get_bot_trigger_policy,
        pause_user_recurring_bot_rules_if_inactive,
    )

    policy = await get_bot_trigger_policy()
    if policy.inactive_pause_days > 0:
        due_cron_user_ids = list(
            await BotScheduledEvent.filter(
                status=BotScheduledEventStatus.ACTIVE,
                schedule_kind=BotScheduleKind.CRON,
                next_run_at__lte=current,
            )
            .filter(Q(max_runs__isnull=True) | Q(max_runs__gt=1))
            .distinct()
            .values_list("user_id", flat=True)
        )
        for uid in due_cron_user_ids:
            await pause_user_recurring_bot_rules_if_inactive(
                uid,
                current=current,
                policy=policy,
            )

    advanced_notifications: list[tuple[UUID, UUID, UUID, str]] = []
    async with in_transaction() as conn:
        query = (
            BotScheduledEvent.filter(
                status=BotScheduledEventStatus.ACTIVE,
                next_run_at__lte=current,
            )
            .using_db(conn)
            .order_by("next_run_at")
            .limit(limit)
        )
        if dialect != "sqlite":
            query = query.select_for_update(skip_locked=True)
        due_rows = list(await query)

        for row in due_rows:
            next_count = int(row.run_count or 0) + 1
            if row.schedule_kind == BotScheduleKind.CRON and row.cron_expr:
                if row.max_runs is not None and next_count >= int(row.max_runs):
                    row.status = BotScheduledEventStatus.COMPLETED
                    row.next_run_at = None
                else:
                    try:
                        row.next_run_at = compute_next_cron_run_at(
                            row.cron_expr,
                            row.timezone,
                            base_time=current,
                        )
                    except Exception:
                        logger.warning(
                            "Pausing broken scheduled event %s (cron=%r tz=%r)",
                            row.id,
                            row.cron_expr,
                            row.timezone,
                            exc_info=True,
                        )
                        row.status = BotScheduledEventStatus.PAUSED
                        row.next_run_at = None
                        await row.save(
                            using_db=conn,
                            update_fields=["status", "next_run_at", "updated_at"],
                        )
                        advanced_notifications.append(
                            (row.user_id, row.bot_conversation_id, row.id, "paused")
                        )
                        continue
            else:
                row.status = BotScheduledEventStatus.COMPLETED
                row.next_run_at = None
            row.last_run_at = current
            row.run_count = next_count
            await row.save(
                using_db=conn,
                update_fields=[
                    "status",
                    "next_run_at",
                    "last_run_at",
                    "run_count",
                    "updated_at",
                ],
            )
            advanced_notifications.append(
                (row.user_id, row.bot_conversation_id, row.id, "advanced")
            )
            event = BotEvent(
                event_type=row.event_type,
                source=BotEventSource.SCHEDULER.value,
                user_id=row.user_id,
                bot_conversation_id=row.bot_conversation_id,
                payload={
                    k: v
                    for k, v in (row.payload or {}).items()
                    if not k.startswith("_inactive_")
                },
                idempotency_key=f"scheduled:{row.id}:{next_count}",
                scheduled_for=current,
            )
            await BotScheduledDelivery.create(
                id=UUID(event.event_id),
                schedule_id=row.id,
                event=event.to_dict(),
                retry_at=current,
                using_db=conn,
            )

    if advanced_notifications:
        from app.services.bot_triggers import notify_scheduled_tasks_updated

        for uid, cid, item_id, action in advanced_notifications:
            await notify_scheduled_tasks_updated(
                uid,
                cid,
                source="schedule",
                action=action,
                item_id=item_id,
            )

    pending = (
        await BotScheduledDelivery.filter(
            retry_at__lte=current,
            schedule__status__in=(
                BotScheduledEventStatus.ACTIVE,
                BotScheduledEventStatus.PAUSED,
                BotScheduledEventStatus.COMPLETED,
            ),
        )
        .order_by("retry_at", "id")
        .limit(limit)
    )
    delivered = 0
    for row in pending:
        # Claim without holding database locks while a handler performs I/O.
        lease_until = max(current, now_utc()) + timedelta(minutes=2)
        claim = BotScheduledDelivery.filter(id=row.id, retry_at=row.retry_at)
        if await claim.update(retry_at=lease_until) != 1:
            continue
        owned = BotScheduledDelivery.filter(id=row.id, retry_at=lease_until)
        try:
            # A concurrent cancel may have deleted the leased delivery row and
            # marked the schedule CANCELLED after it was claimed above.
            schedule_statuses = await BotScheduledEvent.filter(
                id=row.schedule_id
            ).values_list("status", flat=True)
            schedule_status = schedule_statuses[0] if schedule_statuses else None
            status_value = (
                schedule_status.value
                if hasattr(schedule_status, "value")
                else schedule_status
            )
            if (
                status_value is None
                or status_value == BotScheduledEventStatus.CANCELLED.value
                or not await owned.exists()
            ):
                await owned.delete()
                continue
            await dispatch_bot_event(BotEvent.from_dict(row.event))
        except Exception:
            logger.warning(
                "Failed delivering scheduled Bot event %s", row.id, exc_info=True
            )
            await owned.update(retry_at=max(current, now_utc()) + timedelta(seconds=30))
        else:
            await owned.delete()
            delivered += 1
    return delivered


__all__ = [
    "ALLOWED_SCHEDULED_EVENT_TYPES",
    "cancel_scheduled_event",
    "compute_next_cron_run_at",
    "count_scheduled_events",
    "create_scheduled_event",
    "list_scheduled_events",
    "resolve_effective_timezone",
    "resume_scheduled_event",
    "serialize_scheduled_event",
    "sweep_due_bot_scheduled_events",
]
