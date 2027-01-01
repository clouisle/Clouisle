"""Persistent service and sweeper for deterministic Colsland Bot triggers."""

from __future__ import annotations

import asyncio
import hashlib
import logging
import random
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5
from weakref import WeakKeyDictionary

import asyncpg
from tortoise import Tortoise, connections
from tortoise.exceptions import IntegrityError
from tortoise.expressions import Q, Subquery
from tortoise.transactions import in_transaction

from app.core.timezone import now_utc
from app.models.agent import Conversation
from app.models.bot_scheduled_event import (
    BotScheduledEvent,
    BotScheduledEventStatus,
    BotScheduleKind,
)
from app.models.bot_trigger import (
    BotTrigger,
    BotTriggerDelivery,
    BotTriggerKind,
    BotTriggerStatus,
)
from app.models.site_setting import BOT_TRIGGER_SETTING_DEFAULTS, SiteSetting
from app.models.user import User
from app.schemas.response import BusinessError, ResponseCode
from app.services.audit_log import AuditLogService
from app.services.bot_events import (
    BotEvent,
    BotEventSource,
    BotEventType,
    emit_bot_event,
)
from app.services.bot_scheduled_events import (
    INACTIVE_RESUMED_AT_KEY,
    INACTIVE_WARNED_AT_KEY,
    compute_next_cron_run_at,
    resolve_effective_timezone,
)
from app.services.bot_trigger_rules import (
    _is_sensitive_header,
    encrypt_rule_config,
    evaluate_rule,
    extract_value_async,
    fetch_rule_source,
    redact_rule_config,
    validate_rule_config,
)
from app.services.bot_trigger_script import (
    DEFAULT_MAX_SCRIPT_CODE_CHARS,
    DEFAULT_SCRIPT_TIMEOUT_SECONDS,
    execute_script_trigger,
    validate_script_config,
)

logger = logging.getLogger(__name__)

DEFAULT_SWEEP_LIMIT = 50
MIN_INTERVAL_SECONDS = 900
DEFAULT_INTERVAL_SECONDS = 1800
MAX_INTERVAL_SECONDS = 86_400 * 30
MAX_ACTIVE_PER_USER = 10
DEFAULT_SWEEP_CONCURRENCY = 5
DEFAULT_SCRIPT_CONCURRENCY = 2
DEFAULT_INACTIVE_PAUSE_DAYS = 30
DEFAULT_INACTIVE_GRACE_HOURS = 24
MAX_FAILURE_BACKOFF_SECONDS = 3600
MAX_INTERVAL_JITTER_SECONDS = 120
MAX_CRON_JITTER_SECONDS = 30
MAX_DRY_RUN_SCRIPT_TIMEOUT_SECONDS = 60
MAX_TRIGGERS_LIMIT = 10_000
MAX_COOLDOWN_SECONDS = 604_800
MAX_IDEMPOTENCY_KEY_CHARS = 128
_DRY_RUN_SEMAPHORE = asyncio.Semaphore(4)
_WARNED_STATE_KEY = "inactive_warned_at"
_STATE_MARKERS = (_WARNED_STATE_KEY, INACTIVE_RESUMED_AT_KEY)
_SWEEP_LOCK_KEY = int.from_bytes(
    hashlib.sha256(b"clouisle:bot_trigger:sweep").digest()[:8], "big", signed=True
)
_SQLITE_SWEEP_LOCKS: WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Lock] = (
    WeakKeyDictionary()
)


@asynccontextmanager
async def _sweep_singleflight_lock():
    """Serialize sweeper runs across workers; skip overlapping Beat ticks."""
    database = connections.get("default")
    if database.capabilities.dialect == "sqlite":
        loop = asyncio.get_running_loop()
        lock = _SQLITE_SWEEP_LOCKS.get(loop)
        if lock is None:
            lock = asyncio.Lock()
            _SQLITE_SWEEP_LOCKS[loop] = lock
        async with lock:
            yield True
        return

    connection = await asyncpg.connect(
        host=database.host,
        port=database.port,
        user=database.user,
        password=database.password,
        database=database.database,
        server_settings=database.server_settings,
        **database.extra,
    )
    acquired = False
    try:
        acquired = bool(
            await connection.fetchval(
                "SELECT pg_try_advisory_lock($1::bigint)", _SWEEP_LOCK_KEY
            )
        )
        yield acquired
    finally:
        try:
            if acquired:
                await connection.fetchval(
                    "SELECT pg_advisory_unlock($1::bigint)", _SWEEP_LOCK_KEY
                )
        finally:
            await connection.close()


def _strip_internal_state_markers(state: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in state.items() if key not in _STATE_MARKERS}


def _merge_internal_state_markers(
    base_state: dict[str, Any],
    fresh_state: dict[str, Any] | None,
) -> dict[str, Any]:
    merged = _strip_internal_state_markers(base_state)
    if isinstance(fresh_state, dict):
        for marker in _STATE_MARKERS:
            if marker in fresh_state:
                merged[marker] = fresh_state[marker]
    return merged


@dataclass(frozen=True, slots=True)
class BotTriggerPolicy:
    """Admin-configurable runtime policy loaded from ``site_settings``."""

    enabled: bool = True
    max_active_per_user: int = MAX_ACTIVE_PER_USER
    min_interval_seconds: int = MIN_INTERVAL_SECONDS
    default_interval_seconds: int = DEFAULT_INTERVAL_SECONDS
    sweep_batch_size: int = DEFAULT_SWEEP_LIMIT
    sweep_concurrency: int = DEFAULT_SWEEP_CONCURRENCY
    inactive_pause_days: int = DEFAULT_INACTIVE_PAUSE_DAYS
    inactive_grace_hours: int = DEFAULT_INACTIVE_GRACE_HOURS
    scripts_enabled: bool = True
    script_timeout_seconds: int = DEFAULT_SCRIPT_TIMEOUT_SECONDS
    script_allow_network: bool = False
    script_max_code_chars: int = DEFAULT_MAX_SCRIPT_CODE_CHARS


async def get_bot_trigger_policy() -> BotTriggerPolicy:
    """Load Bot watch-trigger limits and concurrency settings with safe defaults."""
    raw = await SiteSetting.get_values(BOT_TRIGGER_SETTING_DEFAULTS)
    enabled = bool(raw.get("bot_triggers_enabled", True))
    max_active = max(
        1,
        min(
            int(
                raw.get("bot_trigger_max_active_per_user", MAX_ACTIVE_PER_USER)
                or MAX_ACTIVE_PER_USER
            ),
            200,
        ),
    )
    min_interval = max(
        60,
        min(
            int(
                raw.get("bot_trigger_min_interval_seconds", MIN_INTERVAL_SECONDS)
                or MIN_INTERVAL_SECONDS
            ),
            86_400,
        ),
    )
    raw_default = int(
        raw.get("bot_trigger_default_interval_seconds", DEFAULT_INTERVAL_SECONDS)
        or DEFAULT_INTERVAL_SECONDS
    )
    default_interval = max(min_interval, min(raw_default, MAX_INTERVAL_SECONDS))
    batch_size = max(
        1,
        min(
            int(
                raw.get("bot_trigger_sweep_batch_size", DEFAULT_SWEEP_LIMIT)
                or DEFAULT_SWEEP_LIMIT
            ),
            500,
        ),
    )
    concurrency = max(
        1,
        min(
            int(
                raw.get("bot_trigger_sweep_concurrency", DEFAULT_SWEEP_CONCURRENCY)
                or DEFAULT_SWEEP_CONCURRENCY
            ),
            32,
        ),
    )
    raw_inactive = raw.get("bot_trigger_inactive_pause_days")
    inactive_pause_days = max(
        0,
        min(
            DEFAULT_INACTIVE_PAUSE_DAYS if raw_inactive is None else int(raw_inactive),
            365,
        ),
    )
    raw_grace = raw.get("bot_trigger_inactive_grace_hours")
    inactive_grace_hours = max(
        0,
        min(
            DEFAULT_INACTIVE_GRACE_HOURS if raw_grace is None else int(raw_grace),
            168,
        ),
    )
    scripts_enabled = bool(raw.get("bot_trigger_scripts_enabled", True))
    raw_script_timeout = raw.get("bot_trigger_script_timeout_seconds")
    script_timeout_seconds = max(
        1,
        min(
            DEFAULT_SCRIPT_TIMEOUT_SECONDS
            if raw_script_timeout is None
            else int(raw_script_timeout),
            600,
        ),
    )
    script_allow_network = bool(raw.get("bot_trigger_script_allow_network", False))
    raw_script_chars = raw.get("bot_trigger_script_max_code_chars")
    script_max_code_chars = max(
        200,
        min(
            DEFAULT_MAX_SCRIPT_CODE_CHARS
            if raw_script_chars is None
            else int(raw_script_chars),
            65_536,
        ),
    )
    return BotTriggerPolicy(
        enabled=enabled,
        max_active_per_user=max_active,
        min_interval_seconds=min_interval,
        default_interval_seconds=default_interval,
        sweep_batch_size=batch_size,
        sweep_concurrency=concurrency,
        inactive_pause_days=inactive_pause_days,
        inactive_grace_hours=inactive_grace_hours,
        scripts_enabled=scripts_enabled,
        script_timeout_seconds=script_timeout_seconds,
        script_allow_network=script_allow_network,
        script_max_code_chars=script_max_code_chars,
    )


def _normalize_trigger_kind(kind: str | BotTriggerKind | None) -> BotTriggerKind:
    if isinstance(kind, BotTriggerKind):
        return kind
    cleaned = str(kind or "rule").strip().lower()
    if cleaned == BotTriggerKind.RULE.value:
        return BotTriggerKind.RULE
    if cleaned == BotTriggerKind.SCRIPT.value:
        return BotTriggerKind.SCRIPT
    raise BusinessError(
        code=ResponseCode.VALIDATION_ERROR,
        msg_key="validation_error",
        status_code=400,
        data={"detail": f"Unsupported trigger kind: {cleaned}"},
    )


def _validate_config_for_kind(
    trigger_kind: BotTriggerKind,
    rule_config: dict[str, Any],
    policy: BotTriggerPolicy,
) -> dict[str, Any]:
    if trigger_kind == BotTriggerKind.SCRIPT:
        if not policy.scripts_enabled:
            raise BusinessError(
                code=ResponseCode.VALIDATION_ERROR,
                msg_key="validation_error",
                status_code=403,
                data={
                    "detail": "Script watch triggers are disabled by system settings"
                },
            )
        return validate_script_config(
            rule_config,
            max_code_chars=policy.script_max_code_chars,
            default_timeout_seconds=policy.script_timeout_seconds,
            allow_network=policy.script_allow_network,
        )
    return validate_rule_config(rule_config)


def is_recurring_limit(max_count: int | None) -> bool:
    """Return True for continuous/recurring rules (None or > 1); False for one-shot."""
    return max_count is None or max_count > 1


async def _run_bounded_dry_run_evaluation(
    *,
    trigger_kind: BotTriggerKind,
    normalized_rule: dict[str, Any],
    title: str,
    policy: BotTriggerPolicy,
    prev_state: dict[str, Any] | None = None,
    current: datetime | None = None,
) -> tuple[Any, Any]:
    """Execute one bounded dry-run evaluation shared by preview and create."""
    async with _DRY_RUN_SEMAPHORE:
        if trigger_kind == BotTriggerKind.SCRIPT:
            dry_timeout = min(
                int(
                    normalized_rule["script"].get("timeout_seconds")
                    or policy.script_timeout_seconds
                ),
                MAX_DRY_RUN_SCRIPT_TIMEOUT_SECONDS,
            )
            dry_config = {
                **normalized_rule,
                "script": {**normalized_rule["script"], "timeout_seconds": dry_timeout},
            }
            evaluation = await execute_script_trigger(
                dry_config,
                prev_state or {},
                title=title,
                allow_network=policy.script_allow_network,
                default_timeout_seconds=min(
                    policy.script_timeout_seconds, MAX_DRY_RUN_SCRIPT_TIMEOUT_SECONDS
                ),
                current=current,
            )
            return evaluation, evaluation.diff or evaluation.next_state

        raw_json, raw_text = await fetch_rule_source(normalized_rule["source"])
        extracted = await extract_value_async(
            raw_json, raw_text, normalized_rule["extract"]
        )
        evaluation = evaluate_rule(
            extracted,
            prev_state or {},
            normalized_rule,
            title=title,
        )
        preview = extracted[:10] if isinstance(extracted, list) else extracted
        return evaluation, preview


async def notify_scheduled_tasks_updated(
    user_id: UUID,
    bot_conversation_id: UUID,
    *,
    source: str = "trigger",
    action: str = "updated",
    item_id: UUID | None = None,
) -> None:
    """Best-effort Redis SSE signal so the Activity panel refreshes live."""
    try:
        from app.services.bot_activity import publish_bot_activity_event

        payload: dict[str, Any] = {"source": source, "action": action}
        if item_id is not None:
            payload["id"] = str(item_id)
        await publish_bot_activity_event(
            user_id=user_id,
            bot_conversation_id=bot_conversation_id,
            event_type="scheduled_tasks_updated",
            payload=payload,
        )
    except Exception:
        safe_user = str(user_id).replace("\r", "").replace("\n", "")
        safe_conv = str(bot_conversation_id).replace("\r", "").replace("\n", "")
        logger.debug(
            "Failed publishing scheduled_tasks_updated for user=%s conv=%s",
            safe_user,
            safe_conv,
            exc_info=True,
        )


async def count_active_recurring_bot_rules(
    user_id: UUID,
    *,
    conn: Any = None,
) -> int:
    """Count active recurring watch triggers + active recurring cron schedules.

    One-shot schedules (``schedule_kind='once'`` / ``max_runs=1``) and one-shot
    watch rules (``max_triggers=1``) are intentionally excluded.
    """
    trigger_q = BotTrigger.filter(
        user_id=user_id,
        status=BotTriggerStatus.ACTIVE,
    ).filter(Q(max_triggers__isnull=True) | Q(max_triggers__gt=1))
    schedule_q = BotScheduledEvent.filter(
        user_id=user_id,
        status=BotScheduledEventStatus.ACTIVE,
        schedule_kind=BotScheduleKind.CRON,
    ).filter(Q(max_runs__isnull=True) | Q(max_runs__gt=1))
    if conn is not None:
        trigger_q = trigger_q.using_db(conn)
        schedule_q = schedule_q.using_db(conn)
    return int(await trigger_q.count()) + int(await schedule_q.count())


async def _acquire_user_quota_lock(conn: Any, user_id: UUID) -> None:
    """Acquire a transaction-scoped PG advisory lock keyed on ``user_id``."""
    if conn is not None and getattr(conn, "capabilities", None) is not None:
        if conn.capabilities.dialect != "sqlite":
            import hashlib

            lock_key = int.from_bytes(
                hashlib.sha256(f"bot_quota:{user_id}".encode()).digest()[:8],
                "big",
                signed=True,
            )
            await conn.execute_query(
                "SELECT pg_advisory_xact_lock($1::bigint)", [lock_key]
            )


async def ensure_recurring_bot_rule_quota(
    user_id: UUID,
    *,
    max_active: int | None = None,
    conn: Any = None,
) -> None:
    """Enforce the per-user active recurring rule/schedule quota.

    On PostgreSQL, acquires a transaction-scoped advisory lock keyed on
    ``user_id`` when ``conn`` is supplied so concurrent creates/resumes/updates
    cannot race past ``max_active_per_user``.
    """
    await _acquire_user_quota_lock(conn, user_id)
    limit = (
        (await get_bot_trigger_policy()).max_active_per_user
        if max_active is None
        else max_active
    )
    active_count = await count_active_recurring_bot_rules(user_id, conn=conn)
    if active_count >= limit:
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="validation_error",
            status_code=400,
            data={
                "detail": (
                    f"Active recurring watch/schedule limit reached "
                    f"({active_count}/{limit}). One-shot reminders and one-shot "
                    "watches do not count toward this limit."
                )
            },
        )


def _compute_next_run_at(
    *,
    schedule_mode: str,
    interval_seconds: int | None,
    cron_expr: str | None,
    timezone: str,
    base_time: datetime,
    apply_jitter: bool = True,
) -> datetime:
    if schedule_mode == "interval":
        interval = int(interval_seconds or MIN_INTERVAL_SECONDS)
        next_at = base_time + timedelta(seconds=interval)
        if apply_jitter:
            max_jitter = min(int(interval * 0.05), MAX_INTERVAL_JITTER_SECONDS)
            if max_jitter > 0:
                next_at += timedelta(seconds=random.randint(0, max_jitter))
        return next_at
    assert cron_expr is not None
    next_at = compute_next_cron_run_at(cron_expr, timezone, base_time=base_time)
    if apply_jitter:
        next_at += timedelta(seconds=random.randint(0, MAX_CRON_JITTER_SECONDS))
    return next_at


def _normalize_schedule(
    *,
    schedule_mode: str,
    interval_seconds: int | None,
    cron_expr: str | None,
    timezone: str | None,
    min_interval_seconds: int = MIN_INTERVAL_SECONDS,
    default_interval_seconds: int = DEFAULT_INTERVAL_SECONDS,
) -> tuple[str, int | None, str | None, str]:
    mode = (schedule_mode or "interval").strip().lower()
    if mode not in {"interval", "cron"}:
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="validation_error",
            status_code=400,
            data={"detail": f"Invalid schedule_mode: {schedule_mode}"},
        )
    effective_tz = resolve_effective_timezone(timezone)
    if mode == "interval":
        effective_interval = (
            default_interval_seconds if interval_seconds is None else interval_seconds
        )
        if (
            isinstance(effective_interval, bool)
            or not isinstance(effective_interval, int)
            or effective_interval < min_interval_seconds
            or effective_interval > MAX_INTERVAL_SECONDS
        ):
            raise BusinessError(
                code=ResponseCode.VALIDATION_ERROR,
                msg_key="validation_error",
                status_code=400,
                data={
                    "detail": (
                        f"interval_seconds must be between {min_interval_seconds} "
                        f"and {MAX_INTERVAL_SECONDS}"
                    )
                },
            )
        return mode, effective_interval, None, effective_tz

    if not cron_expr or not cron_expr.strip():
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="validation_error",
            status_code=400,
            data={"detail": "cron_expr is required for cron mode"},
        )
    cleaned_cron = cron_expr.strip()
    prev_run = compute_next_cron_run_at(cleaned_cron, effective_tz)
    for _ in range(24):
        next_run = compute_next_cron_run_at(
            cleaned_cron, effective_tz, base_time=prev_run
        )
        if (next_run - prev_run).total_seconds() < min_interval_seconds:
            raise BusinessError(
                code=ResponseCode.VALIDATION_ERROR,
                msg_key="validation_error",
                status_code=400,
                data={
                    "detail": (
                        f"cron_expr interval must be at least {min_interval_seconds} seconds "
                        f"({min_interval_seconds // 60} minutes)"
                    )
                },
            )
        prev_run = next_run
    return mode, None, cleaned_cron, effective_tz


def _normalize_optional_utc(
    raw: datetime | str | None, tz_name: str
) -> datetime | None:
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return None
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
                data={"detail": f"Invalid expires_at datetime: {raw}"},
            ) from exc
    if dt.tzinfo is None:
        from zoneinfo import ZoneInfo

        dt = dt.replace(tzinfo=ZoneInfo(tz_name))
    return dt.astimezone(UTC)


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


def serialize_bot_trigger(item: BotTrigger) -> dict[str, Any]:
    """Serialize a ``BotTrigger`` with sensitive rule headers masked."""
    return {
        "id": str(item.id),
        "user_id": str(item.user_id),
        "bot_conversation_id": str(item.bot_conversation_id),
        "title": item.title,
        "kind": item.kind.value if hasattr(item.kind, "value") else str(item.kind),
        "schedule_mode": item.schedule_mode,
        "interval_seconds": item.interval_seconds,
        "cron_expr": item.cron_expr,
        "timezone": item.timezone,
        "rule_config": redact_rule_config(item.rule_config or {}),
        "delivery_mode": item.delivery_mode,
        "status": (
            item.status.value if hasattr(item.status, "value") else str(item.status)
        ),
        "next_run_at": item.next_run_at.isoformat() if item.next_run_at else None,
        "last_run_at": item.last_run_at.isoformat() if item.last_run_at else None,
        "last_triggered_at": (
            item.last_triggered_at.isoformat() if item.last_triggered_at else None
        ),
        "last_status": item.last_status,
        "last_error": item.last_error,
        "run_count": int(item.run_count or 0),
        "trigger_count": int(item.trigger_count or 0),
        "max_triggers": item.max_triggers,
        "consecutive_failures": int(item.consecutive_failures or 0),
        "cooldown_seconds": int(item.cooldown_seconds or 0),
        "expires_at": item.expires_at.isoformat() if item.expires_at else None,
        "created_at": item.created_at.isoformat() if item.created_at else None,
        "updated_at": item.updated_at.isoformat() if item.updated_at else None,
    }


async def dry_run_bot_trigger_rule(
    *,
    title: str,
    rule_config: dict[str, Any],
    prev_state: dict[str, Any] | None = None,
    kind: str = "rule",
) -> dict[str, Any]:
    """Validate and execute a rule or script once without persisting or emitting."""
    trigger_kind = _normalize_trigger_kind(kind)
    policy = await get_bot_trigger_policy()
    if not policy.enabled:
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="validation_error",
            status_code=403,
            data={"detail": "Bot watch rules are disabled by system settings"},
        )
    normalized = _validate_config_for_kind(trigger_kind, rule_config, policy)
    cleaned_title = title.strip()[:200] or "Watch Rule"
    try:
        evaluation, preview = await _run_bounded_dry_run_evaluation(
            trigger_kind=trigger_kind,
            normalized_rule=normalized,
            title=cleaned_title,
            policy=policy,
            prev_state=prev_state,
        )
    except BusinessError:
        raise
    except Exception as exc:
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="validation_error",
            status_code=400,
            data={"detail": f"Rule dry-run failed: {exc}"},
        ) from exc
    return {
        "ok": True,
        "would_emit": evaluation.should_emit,
        "is_baseline": evaluation.is_baseline,
        "rendered_title": evaluation.summary_title,
        "rendered_body": evaluation.summary_body,
        "diff": evaluation.diff,
        "next_state": evaluation.next_state,
        "extracted_preview": preview,
    }


async def create_bot_trigger(
    *,
    user: User,
    bot_conversation_id: UUID,
    title: str,
    rule_config: dict[str, Any],
    kind: str = "rule",
    schedule_mode: str = "interval",
    interval_seconds: int | None = None,
    cron_expr: str | None = None,
    timezone: str | None = None,
    max_triggers: int | None = None,
    cooldown_seconds: int = 0,
    expires_at: datetime | str | None = None,
    idempotency_key: str | None = None,
    dry_run: bool = True,
) -> BotTrigger:
    """Create a persistent Bot watch trigger (declarative rule or sandbox script)."""
    await _ensure_bot_conversation_owned(bot_conversation_id, user.id)
    policy = await get_bot_trigger_policy()
    if not policy.enabled:
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="validation_error",
            status_code=403,
            data={"detail": "Bot watch rules are disabled by system settings"},
        )
    trigger_kind = _normalize_trigger_kind(kind)

    cleaned_title = title.strip()[:200]
    if not cleaned_title:
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="validation_error",
            status_code=400,
            data={"detail": "title must not be empty"},
        )

    cleaned_key = (idempotency_key or "").strip() or None
    if cleaned_key and len(cleaned_key) > MAX_IDEMPOTENCY_KEY_CHARS:
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="validation_error",
            status_code=400,
            data={
                "detail": (
                    "idempotency_key must be at most "
                    f"{MAX_IDEMPOTENCY_KEY_CHARS} characters"
                )
            },
        )
    if cleaned_key:
        existing = await BotTrigger.get_or_none(
            user_id=user.id,
            idempotency_key=cleaned_key,
        )
        if existing is not None:
            return existing

    if max_triggers is not None and (
        isinstance(max_triggers, bool)
        or not isinstance(max_triggers, int)
        or max_triggers < 1
        or max_triggers > MAX_TRIGGERS_LIMIT
    ):
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="validation_error",
            status_code=400,
            data={
                "detail": (
                    f"max_triggers must be an integer between 1 and "
                    f"{MAX_TRIGGERS_LIMIT}"
                )
            },
        )
    if (
        isinstance(cooldown_seconds, bool)
        or not isinstance(cooldown_seconds, int)
        or cooldown_seconds < 0
        or cooldown_seconds > MAX_COOLDOWN_SECONDS
    ):
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="validation_error",
            status_code=400,
            data={
                "detail": (
                    f"cooldown_seconds must be an integer between 0 and "
                    f"{MAX_COOLDOWN_SECONDS}"
                )
            },
        )

    if not cleaned_key and is_recurring_limit(max_triggers):
        await ensure_recurring_bot_rule_quota(
            user.id, max_active=policy.max_active_per_user
        )

    mode, effective_interval, effective_cron, effective_tz = _normalize_schedule(
        schedule_mode=schedule_mode,
        interval_seconds=interval_seconds,
        cron_expr=cron_expr,
        timezone=timezone,
        min_interval_seconds=policy.min_interval_seconds,
        default_interval_seconds=policy.default_interval_seconds,
    )
    expires_utc = _normalize_optional_utc(expires_at, effective_tz)
    current = now_utc()
    if expires_utc is not None and expires_utc <= current:
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="validation_error",
            status_code=400,
            data={"detail": "expires_at must be in the future"},
        )

    normalized_rule = _validate_config_for_kind(trigger_kind, rule_config, policy)
    initial_state: dict[str, Any] = {}
    last_status: str | None = None
    last_run_at: datetime | None = None
    if dry_run:
        try:
            evaluation, _ = await _run_bounded_dry_run_evaluation(
                trigger_kind=trigger_kind,
                normalized_rule=normalized_rule,
                title=cleaned_title,
                policy=policy,
                current=current,
            )
        except BusinessError:
            raise
        except Exception as exc:
            raise BusinessError(
                code=ResponseCode.VALIDATION_ERROR,
                msg_key="validation_error",
                status_code=400,
                data={"detail": f"Rule dry-run failed: {exc}"},
            ) from exc
        if not evaluation.should_emit:
            initial_state = _strip_internal_state_markers(evaluation.next_state)
            last_status = "baseline"
            last_run_at = current

    next_run_at = _compute_next_run_at(
        schedule_mode=mode,
        interval_seconds=effective_interval,
        cron_expr=effective_cron,
        timezone=effective_tz,
        base_time=current,
    )
    delivery_mode = normalized_rule["delivery"]["mode"]

    stored_rule = encrypt_rule_config(normalized_rule)
    try:
        async with in_transaction() as conn:
            if is_recurring_limit(max_triggers) or cleaned_key:
                await _acquire_user_quota_lock(conn, user.id)
            if cleaned_key:
                existing = (
                    await BotTrigger.filter(
                        user_id=user.id,
                        idempotency_key=cleaned_key,
                    )
                    .using_db(conn)
                    .first()
                )
                if existing is not None:
                    return existing
            if is_recurring_limit(max_triggers):
                await ensure_recurring_bot_rule_quota(
                    user.id,
                    max_active=policy.max_active_per_user,
                    conn=conn,
                )
            item = await BotTrigger.create(
                id=uuid4(),
                user_id=user.id,
                bot_conversation_id=bot_conversation_id,
                title=cleaned_title,
                kind=trigger_kind,
                schedule_mode=mode,
                interval_seconds=effective_interval,
                cron_expr=effective_cron,
                timezone=effective_tz,
                rule_config=stored_rule,
                state=initial_state,
                delivery_mode=delivery_mode,
                status=BotTriggerStatus.ACTIVE,
                next_run_at=next_run_at,
                last_run_at=last_run_at,
                last_status=last_status,
                max_triggers=max_triggers,
                cooldown_seconds=cooldown_seconds,
                expires_at=expires_utc,
                idempotency_key=cleaned_key,
                using_db=conn,
            )
    except IntegrityError:
        if cleaned_key:
            existing = await BotTrigger.get_or_none(
                user_id=user.id,
                idempotency_key=cleaned_key,
            )
            if existing is not None:
                return existing
        raise

    await AuditLogService.log(
        user=user,
        action="create_bot_trigger",
        resource_type="bot_trigger",
        resource_id=item.id,
        resource_name=item.title,
        operation="create",
        status="success",
        changes=AuditLogService.build_changes(
            {},
            {
                "kind": trigger_kind.value,
                "status": item.status.value,
                "schedule_mode": mode,
                "delivery_mode": delivery_mode,
                "condition_type": (
                    normalized_rule["script"]["language"]
                    if trigger_kind == BotTriggerKind.SCRIPT
                    else normalized_rule["condition"]["type"]
                ),
                "next_run_at": next_run_at.isoformat(),
            },
        ),
    )
    await notify_scheduled_tasks_updated(
        user.id,
        bot_conversation_id,
        source="trigger",
        action="created",
        item_id=item.id,
    )
    return item


async def list_bot_triggers(
    *,
    user_id: UUID,
    bot_conversation_id: UUID | None = None,
    include_inactive: bool = False,
    limit: int = 50,
    offset: int = 0,
) -> list[BotTrigger]:
    """List deterministic watch triggers owned by ``user_id``."""
    query = BotTrigger.filter(user_id=user_id)
    if bot_conversation_id is not None:
        query = query.filter(bot_conversation_id=bot_conversation_id)
    if not include_inactive:
        query = query.filter(
            status__in=(BotTriggerStatus.ACTIVE, BotTriggerStatus.PAUSED)
        )
    return list(
        await query.order_by("-created_at", "-id")
        .offset(max(0, int(offset)))
        .limit(max(1, min(limit, 100)))
    )


async def count_bot_triggers(
    *,
    user_id: UUID,
    bot_conversation_id: UUID | None = None,
    include_inactive: bool = False,
) -> int:
    """Count deterministic watch triggers owned by ``user_id``."""
    query = BotTrigger.filter(user_id=user_id)
    if bot_conversation_id is not None:
        query = query.filter(bot_conversation_id=bot_conversation_id)
    if not include_inactive:
        query = query.filter(
            status__in=(BotTriggerStatus.ACTIVE, BotTriggerStatus.PAUSED)
        )
    return int(await query.count())


def _merge_masked_headers(
    new_rule: dict[str, Any],
    existing_rule: dict[str, Any],
) -> dict[str, Any]:
    """Preserve existing encrypted sensitive headers when caller passes ``***``."""
    old_headers = (existing_rule.get("source") or {}).get("headers") or {}
    new_headers = (new_rule.get("source") or {}).get("headers")
    if isinstance(new_headers, dict) and isinstance(old_headers, dict):
        old_by_lower = {str(k).lower(): str(v) for k, v in old_headers.items()}
        merged: dict[str, str] = {}
        for k, v in new_headers.items():
            key = str(k)
            low = key.lower()
            if _is_sensitive_header(key) and v == "***" and low in old_by_lower:
                merged[key] = old_by_lower[low]
            else:
                merged[key] = str(v)
        new_rule["source"]["headers"] = merged
    return new_rule


def _add_rule_config_audit_changes(
    before: dict[str, Any],
    after: dict[str, Any],
    old_config: dict[str, Any],
    new_config: dict[str, Any],
) -> None:
    visible_fields = {
        "source": {"type", "method", "timeout_seconds", "max_response_bytes"},
        "extract": {"mode"},
        "condition": {"type"},
        "guard": {"emit_on_first_run", "fail_threshold"},
        "delivery": {"mode"},
        "script": {"language", "network_mode", "timeout_seconds"},
    }
    for section in visible_fields:
        old_fields = old_config.get(section)
        new_fields = new_config.get(section)
        old_fields = old_fields if isinstance(old_fields, dict) else {}
        new_fields = new_fields if isinstance(new_fields, dict) else {}
        for field in old_fields.keys() | new_fields.keys():
            old_value = old_fields.get(field)
            new_value = new_fields.get(field)
            if old_value == new_value:
                continue
            key = f"rule_config.{section}.{field}"
            if field in visible_fields[section]:
                before[key], after[key] = old_value, new_value
            else:
                before[key] = "***" if old_value is not None else None
                after[key] = "*** (updated)" if new_value is not None else None


async def update_bot_trigger(
    *,
    trigger_id: UUID,
    user: User,
    title: str | None = None,
    rule_config: dict[str, Any] | None = None,
    schedule_mode: str | None = None,
    interval_seconds: int | None = None,
    cron_expr: str | None = None,
    timezone: str | None = None,
    max_triggers: int | None = None,
    cooldown_seconds: int | None = None,
    expires_at: datetime | str | None = None,
    clear_max_triggers: bool = False,
    clear_expires_at: bool = False,
) -> BotTrigger:
    """Update an existing watch trigger owned by ``user`` with validation & audit."""
    policy = await get_bot_trigger_policy()
    dialect = Tortoise.get_connection("default").capabilities.dialect
    async with in_transaction() as conn:
        query = BotTrigger.filter(id=trigger_id, user_id=user.id).using_db(conn)
        if dialect != "sqlite":
            query = query.select_for_update()
        item = await query.first()
        if item is None:
            raise BusinessError(
                code=ResponseCode.NOT_FOUND,
                msg_key="not_found",
                status_code=404,
            )
        if item.status in (BotTriggerStatus.CANCELLED, BotTriggerStatus.COMPLETED):
            raise BusinessError(
                code=ResponseCode.VALIDATION_ERROR,
                msg_key="validation_error",
                status_code=400,
                data={"detail": f"Cannot update trigger in status {item.status.value}"},
            )
        before = AuditLogService.snapshot(item, "bot_trigger")
        old_rule_config = item.rule_config or {}
        update_fields: list[str] = []

        if title is not None:
            cleaned = title.strip()[:200]
            if not cleaned:
                raise BusinessError(
                    code=ResponseCode.VALIDATION_ERROR,
                    msg_key="validation_error",
                    status_code=400,
                    data={"detail": "title must not be empty"},
                )
            item.title = cleaned
            update_fields.append("title")

        if rule_config is not None:
            item_kind = _normalize_trigger_kind(item.kind)
            normalized = _validate_config_for_kind(item_kind, rule_config, policy)
            normalized = _merge_masked_headers(normalized, old_rule_config)
            encrypted_new = encrypt_rule_config(normalized)
            eval_keys = ("source", "extract", "condition", "script")
            # Compare decrypted/normalized fields ignoring freshly encrypted ciphertexts
            old_eval_redacted = {
                k: redact_rule_config(old_rule_config).get(k) for k in eval_keys
            }
            new_eval_redacted = {
                k: redact_rule_config(normalized).get(k) for k in eval_keys
            }
            old_headers = ((old_rule_config.get("source") or {}).get("headers")) or {}
            new_headers = ((normalized.get("source") or {}).get("headers")) or {}
            eval_changed = (
                old_eval_redacted != new_eval_redacted
                or set(old_headers.keys()) != set(new_headers.keys())
                or any(
                    str(old_headers.get(k)) != str(new_headers.get(k))
                    and not (
                        _is_sensitive_header(str(k))
                        and str(
                            (rule_config.get("source") or {}).get("headers", {}).get(k)
                        )
                        == "***"
                    )
                    for k in new_headers
                )
            )
            item.rule_config = encrypted_new
            item.delivery_mode = normalized["delivery"]["mode"]
            update_fields.extend(["rule_config", "delivery_mode"])
            if eval_changed:
                preserved_state: dict[str, Any] = {}
                old_state = item.state if isinstance(item.state, dict) else {}
                for marker in (_WARNED_STATE_KEY, INACTIVE_RESUMED_AT_KEY):
                    if marker in old_state:
                        preserved_state[marker] = old_state[marker]
                item.state = preserved_state
                item.last_status = None
                update_fields.extend(["state", "last_status"])

        new_max = item.max_triggers
        if clear_max_triggers:
            new_max = None
        elif max_triggers is not None:
            if (
                isinstance(max_triggers, bool)
                or not isinstance(max_triggers, int)
                or max_triggers < 1
                or max_triggers > MAX_TRIGGERS_LIMIT
            ):
                raise BusinessError(
                    code=ResponseCode.VALIDATION_ERROR,
                    msg_key="validation_error",
                    status_code=400,
                    data={
                        "detail": (
                            f"max_triggers must be an integer between 1 and "
                            f"{MAX_TRIGGERS_LIMIT}"
                        )
                    },
                )
            new_max = max_triggers
        if new_max != item.max_triggers:
            if (
                item.status == BotTriggerStatus.ACTIVE
                and not is_recurring_limit(item.max_triggers)
                and is_recurring_limit(new_max)
            ):
                await ensure_recurring_bot_rule_quota(
                    user.id, max_active=policy.max_active_per_user, conn=conn
                )
            item.max_triggers = new_max
            update_fields.append("max_triggers")

        if cooldown_seconds is not None:
            if (
                isinstance(cooldown_seconds, bool)
                or not isinstance(cooldown_seconds, int)
                or cooldown_seconds < 0
                or cooldown_seconds > MAX_COOLDOWN_SECONDS
            ):
                raise BusinessError(
                    code=ResponseCode.VALIDATION_ERROR,
                    msg_key="validation_error",
                    status_code=400,
                    data={
                        "detail": (
                            f"cooldown_seconds must be an integer between 0 and "
                            f"{MAX_COOLDOWN_SECONDS}"
                        )
                    },
                )
            item.cooldown_seconds = cooldown_seconds
            update_fields.append("cooldown_seconds")

        schedule_changed = any(
            val is not None
            for val in (schedule_mode, interval_seconds, cron_expr, timezone)
        )
        if schedule_changed:
            target_mode = (
                schedule_mode if schedule_mode is not None else item.schedule_mode
            )
            target_interval = (
                interval_seconds
                if interval_seconds is not None
                else (item.interval_seconds if target_mode == "interval" else None)
            )
            target_cron = (
                cron_expr
                if cron_expr is not None
                else (item.cron_expr if target_mode == "cron" else None)
            )
            target_tz = timezone if timezone is not None else item.timezone
            mode, eff_interval, eff_cron, eff_tz = _normalize_schedule(
                schedule_mode=target_mode,
                interval_seconds=target_interval,
                cron_expr=target_cron,
                timezone=target_tz,
                min_interval_seconds=policy.min_interval_seconds,
                default_interval_seconds=policy.default_interval_seconds,
            )
            item.schedule_mode = mode
            item.interval_seconds = eff_interval
            item.cron_expr = eff_cron
            item.timezone = eff_tz
            update_fields.extend(
                ["schedule_mode", "interval_seconds", "cron_expr", "timezone"]
            )

        if clear_expires_at:
            item.expires_at = None
            update_fields.append("expires_at")
        elif expires_at is not None:
            exp_utc = _normalize_optional_utc(expires_at, item.timezone)
            if exp_utc is not None and exp_utc <= now_utc():
                raise BusinessError(
                    code=ResponseCode.VALIDATION_ERROR,
                    msg_key="validation_error",
                    status_code=400,
                    data={"detail": "expires_at must be in the future"},
                )
            item.expires_at = exp_utc
            update_fields.append("expires_at")

        if item.max_triggers is not None and item.trigger_count >= item.max_triggers:
            item.status = BotTriggerStatus.COMPLETED
            item.next_run_at = None
            update_fields.extend(["status", "next_run_at"])
        elif update_fields and item.status == BotTriggerStatus.ACTIVE:
            # Replace the old schedule or in-flight lease after any evaluation input changes.
            item.next_run_at = _compute_next_run_at(
                schedule_mode=item.schedule_mode,
                interval_seconds=item.interval_seconds,
                cron_expr=item.cron_expr,
                timezone=item.timezone,
                base_time=now_utc(),
            )
            update_fields.append("next_run_at")
        if update_fields:
            await item.save(using_db=conn, update_fields=[*update_fields, "updated_at"])
        after = AuditLogService.snapshot(item, "bot_trigger")
        if rule_config is not None:
            _add_rule_config_audit_changes(
                before, after, old_rule_config, item.rule_config
            )
    await AuditLogService.log(
        user=user,
        action="update_bot_trigger",
        resource_type="bot_trigger",
        resource_id=item.id,
        resource_name=item.title,
        operation="update",
        status="success",
        changes=AuditLogService.build_changes(before, after),
    )
    await notify_scheduled_tasks_updated(
        user.id,
        item.bot_conversation_id,
        source="trigger",
        action="updated",
        item_id=item.id,
    )
    return item


async def _transition_trigger_status(
    *,
    trigger_id: UUID,
    user: User,
    target_status: BotTriggerStatus,
    action: str,
) -> BotTrigger:
    dialect = Tortoise.get_connection("default").capabilities.dialect
    before: dict[str, Any] | None = None
    async with in_transaction() as conn:
        query = BotTrigger.filter(id=trigger_id, user_id=user.id).using_db(conn)
        if dialect != "sqlite":
            query = query.select_for_update()
        item = await query.first()
        if item is None:
            raise BusinessError(
                code=ResponseCode.NOT_FOUND,
                msg_key="not_found",
                status_code=404,
            )
        if item.status == target_status:
            return item
        if item.status in (BotTriggerStatus.CANCELLED, BotTriggerStatus.COMPLETED):
            raise BusinessError(
                code=ResponseCode.VALIDATION_ERROR,
                msg_key="validation_error",
                status_code=400,
                data={"detail": f"Cannot transition trigger from {item.status.value}"},
            )
        before = {
            "status": item.status.value,
            "next_run_at": item.next_run_at.isoformat() if item.next_run_at else None,
        }
        item.status = target_status
        transition_fields = [
            "status",
            "next_run_at",
            "consecutive_failures",
            "last_error",
            "updated_at",
        ]
        if target_status == BotTriggerStatus.ACTIVE:
            current = now_utc()
            if item.expires_at is not None and item.expires_at <= current:
                raise BusinessError(
                    code=ResponseCode.VALIDATION_ERROR,
                    msg_key="validation_error",
                    status_code=400,
                    data={"detail": "Trigger has expired and cannot be resumed"},
                )
            policy = await get_bot_trigger_policy()
            if not policy.enabled:
                raise BusinessError(
                    code=ResponseCode.VALIDATION_ERROR,
                    msg_key="validation_error",
                    status_code=403,
                    data={"detail": "Bot watch rules are disabled by system settings"},
                )
            if is_recurring_limit(item.max_triggers):
                await ensure_recurring_bot_rule_quota(
                    user.id, max_active=policy.max_active_per_user, conn=conn
                )
            item.consecutive_failures = 0
            item.last_error = None
            resumed_state = dict(item.state or {})
            resumed_state.pop(_WARNED_STATE_KEY, None)
            resumed_state[INACTIVE_RESUMED_AT_KEY] = current.isoformat()
            item.state = resumed_state
            transition_fields.append("state")
            item.next_run_at = _compute_next_run_at(
                schedule_mode=item.schedule_mode,
                interval_seconds=item.interval_seconds,
                cron_expr=item.cron_expr,
                timezone=item.timezone,
                base_time=current,
            )
        else:
            item.next_run_at = None
            if target_status == BotTriggerStatus.CANCELLED:
                await (
                    BotTriggerDelivery.filter(trigger_id=item.id)
                    .using_db(conn)
                    .delete()
                )
        await item.save(
            using_db=conn,
            update_fields=transition_fields,
        )

    assert before is not None
    after = {
        "status": item.status.value,
        "next_run_at": item.next_run_at.isoformat() if item.next_run_at else None,
    }
    await AuditLogService.log(
        user=user,
        action=action,
        resource_type="bot_trigger",
        resource_id=item.id,
        resource_name=item.title,
        operation="update",
        status="success",
        changes=AuditLogService.build_changes(before, after),
    )
    await notify_scheduled_tasks_updated(
        user.id,
        item.bot_conversation_id,
        source="trigger",
        action=target_status.value,
        item_id=item.id,
    )
    return item


async def pause_bot_trigger(*, trigger_id: UUID, user: User) -> BotTrigger:
    """Pause an active watch trigger owned by ``user``."""
    return await _transition_trigger_status(
        trigger_id=trigger_id,
        user=user,
        target_status=BotTriggerStatus.PAUSED,
        action="pause_bot_trigger",
    )


async def resume_bot_trigger(*, trigger_id: UUID, user: User) -> BotTrigger:
    """Resume a paused watch trigger owned by ``user``."""
    return await _transition_trigger_status(
        trigger_id=trigger_id,
        user=user,
        target_status=BotTriggerStatus.ACTIVE,
        action="resume_bot_trigger",
    )


async def cancel_bot_trigger(*, trigger_id: UUID, user: User) -> BotTrigger:
    """Cancel a watch trigger owned by ``user``."""
    return await _transition_trigger_status(
        trigger_id=trigger_id,
        user=user,
        target_status=BotTriggerStatus.CANCELLED,
        action="cancel_bot_trigger",
    )


def _deterministic_event_id(trigger_id: UUID, tag: str) -> str:
    return str(uuid5(NAMESPACE_URL, f"clouisle:bot_trigger:{trigger_id}:{tag}"))


def _compute_row_lease_until(
    row: BotTrigger,
    current: datetime,
    policy: BotTriggerPolicy,
) -> datetime:
    """Compute a per-row lease longer than worst-case HTTP fetch + sandbox execution."""
    cfg = row.rule_config or {}
    source_timeout = float((cfg.get("source") or {}).get("timeout_seconds") or 10.0)
    if _normalize_trigger_kind(row.kind) == BotTriggerKind.SCRIPT:
        script_timeout = float(
            (cfg.get("script") or {}).get("timeout_seconds")
            or policy.script_timeout_seconds
        )
        lease_seconds = max(120.0, source_timeout + script_timeout + 90.0)
    else:
        lease_seconds = max(120.0, source_timeout + 60.0)
    return current + timedelta(seconds=lease_seconds)


async def _deliver_trigger_outbox_row(
    delivery: BotTriggerDelivery,
    *,
    current: datetime,
) -> int:
    """Claim and publish one durable ``BotTriggerDelivery`` outbox row."""
    lease_until = max(current, now_utc()) + timedelta(minutes=2)
    claimed = await BotTriggerDelivery.filter(
        id=delivery.id, retry_at=delivery.retry_at
    ).update(retry_at=lease_until)
    if claimed != 1:
        return 0
    trigger_row = (
        await BotTrigger.filter(id=delivery.trigger_id)
        .only("id", "user_id", "bot_conversation_id", "status")
        .first()
    )
    if trigger_row is None or trigger_row.status == BotTriggerStatus.CANCELLED:
        await BotTriggerDelivery.filter(id=delivery.id).delete()
        return 0
    event = BotEvent.from_dict(dict(delivery.event))
    err_prefix = f"Event enqueue failed ({event.event_id}):"
    try:
        await emit_bot_event(event, inline_fallback=False)
    except Exception as exc:
        logger.warning(
            "Failed enqueueing BotTrigger event %s",
            event.event_id,
            exc_info=True,
        )
        retry_at = max(current, now_utc()) + timedelta(minutes=1)
        await BotTriggerDelivery.filter(id=delivery.id, retry_at=lease_until).update(
            retry_at=retry_at
        )
        await BotTrigger.filter(id=delivery.trigger_id).update(
            last_status="emit_failed",
            last_error=f"{err_prefix} {str(exc)[:260]}",
            updated_at=now_utc(),
        )
        return 0
    await BotTriggerDelivery.filter(id=delivery.id).delete()
    recovered_status = (
        "error"
        if str(event.payload.get("kind") or "") == "trigger_failed"
        else "triggered"
    )
    reconciled = await BotTrigger.filter(
        id=delivery.trigger_id,
        last_status="emit_failed",
        last_error__startswith=err_prefix,
    ).update(
        last_status=recovered_status,
        last_error=None,
        updated_at=now_utc(),
    )
    if reconciled == 1:
        await notify_scheduled_tasks_updated(
            trigger_row.user_id,
            trigger_row.bot_conversation_id,
            source="trigger",
            action=recovered_status,
            item_id=trigger_row.id,
        )
    return 1


async def _drain_pending_trigger_deliveries(
    *,
    limit: int,
    current: datetime,
) -> int:
    pending = list(
        await BotTriggerDelivery.filter(retry_at__lte=current)
        .order_by("retry_at", "id")
        .limit(limit)
    )
    emitted = 0
    for delivery in pending:
        emitted += await _deliver_trigger_outbox_row(delivery, current=current)
    return emitted


async def sweep_due_bot_triggers(
    *,
    limit: int | None = None,
    concurrency: int | None = None,
    now: datetime | None = None,
) -> int:
    """Claim due watch triggers as slots become free and drain the durable outbox."""
    async with _sweep_singleflight_lock() as acquired:
        if not acquired:
            return 0
        return await _sweep_due_bot_triggers_unlocked(
            limit=limit, concurrency=concurrency, now=now
        )


async def _sweep_due_bot_triggers_unlocked(
    *,
    limit: int | None = None,
    concurrency: int | None = None,
    now: datetime | None = None,
) -> int:
    policy = await get_bot_trigger_policy()
    if not policy.enabled:
        return 0
    effective_limit = policy.sweep_batch_size if limit is None else max(1, int(limit))
    effective_concurrency = (
        policy.sweep_concurrency if concurrency is None else max(1, int(concurrency))
    )
    max_script_slots = max(1, min(DEFAULT_SCRIPT_CONCURRENCY, effective_concurrency))
    current = (now or now_utc()).astimezone(UTC)
    dialect = Tortoise.get_connection("default").capabilities.dialect

    # First retry any previously committed outbox events whose broker push failed.
    retried_emitted = await _drain_pending_trigger_deliveries(
        limit=effective_limit, current=current
    )

    remaining_budget = effective_limit
    active_script_slots = 0
    claim_lock = asyncio.Lock()
    skipped_ids: set[UUID] = set()

    async def _claim_next_due() -> tuple[BotTrigger, datetime | None, bool] | None:
        nonlocal remaining_budget, active_script_slots
        while remaining_budget > 0:
            allow_script = active_script_slots < max_script_slots
            async with in_transaction() as conn:
                query = BotTrigger.filter(
                    status=BotTriggerStatus.ACTIVE,
                    next_run_at__lte=current,
                    user_id__in=Subquery(User.filter(is_active=True).values("id")),
                )
                if skipped_ids:
                    query = query.filter(id__not_in=list(skipped_ids))
                if not allow_script:
                    query = query.filter(kind=BotTriggerKind.RULE)
                query = query.using_db(conn).order_by("next_run_at").limit(1)
                if dialect != "sqlite":
                    query = query.select_for_update(skip_locked=True)
                due_rows = list(await query)
                if not due_rows:
                    return None
                row = due_rows[0]
                if row.expires_at is not None and row.expires_at <= current:
                    row.status = BotTriggerStatus.COMPLETED
                    row.next_run_at = None
                    row.last_status = "expired"
                    await row.save(
                        using_db=conn,
                        update_fields=[
                            "status",
                            "next_run_at",
                            "last_status",
                            "updated_at",
                        ],
                    )
                    remaining_budget -= 1
                    return row, None, False
                else:
                    row_lease_until = _compute_row_lease_until(row, current, policy)
                    updated = (
                        await BotTrigger.filter(
                            id=row.id,
                            status=BotTriggerStatus.ACTIVE,
                            next_run_at=row.next_run_at,
                        )
                        .using_db(conn)
                        .update(next_run_at=row_lease_until)
                    )
                    if updated != 1:
                        skipped_ids.add(row.id)
                        continue
                    is_script = (
                        _normalize_trigger_kind(row.kind) == BotTriggerKind.SCRIPT
                    )
                    remaining_budget -= 1
                    if is_script:
                        active_script_slots += 1
                    return row, row_lease_until, is_script
        return None

    async def _worker_loop() -> int:
        nonlocal active_script_slots
        emitted_count = 0
        while True:
            # Checking and reserving a script slot must span the asynchronous claim.
            async with claim_lock:
                claimed_item = await _claim_next_due()
            if claimed_item is None:
                return emitted_count
            row, row_lease_until, is_script = claimed_item
            if row_lease_until is None:
                await notify_scheduled_tasks_updated(
                    row.user_id,
                    row.bot_conversation_id,
                    source="trigger",
                    action="expired",
                    item_id=row.id,
                )
                continue
            try:
                emitted_count += await _evaluate_and_emit_claimed_trigger(
                    row=row,
                    current=current,
                    lease_until=row_lease_until,
                    policy=policy,
                )
            except Exception:
                logger.warning(
                    "Failed evaluating Bot trigger %s during sweep",
                    row.id,
                    exc_info=True,
                )
            finally:
                if is_script:
                    active_script_slots -= 1

    worker_count = max(1, min(effective_concurrency, effective_limit))
    results = await asyncio.gather(
        *(_worker_loop() for _ in range(worker_count)),
        return_exceptions=True,
    )
    total = retried_emitted
    for result in results:
        if isinstance(result, BaseException):
            logger.warning(
                "Bot trigger sweep worker failed: %s", result, exc_info=result
            )
            continue
        total += result
    return total


async def _evaluate_and_emit_claimed_trigger(
    *,
    row: BotTrigger,
    current: datetime,
    lease_until: datetime,
    policy: BotTriggerPolicy | None = None,
) -> int:
    effective_policy = policy or await get_bot_trigger_policy()
    dialect = Tortoise.get_connection("default").capabilities.dialect
    lease = BotTrigger.filter(
        id=row.id,
        status=BotTriggerStatus.ACTIVE,
        next_run_at=lease_until,
        updated_at=row.updated_at,
        user_id__in=Subquery(User.filter(id=row.user_id, is_active=True).values("id")),
    )
    if not await lease.exists():
        return 0
    if (
        is_recurring_limit(row.max_triggers)
        and effective_policy.inactive_pause_days > 0
    ):
        paused = await pause_user_recurring_bot_rules_if_inactive(
            row.user_id,
            current=current,
            policy=effective_policy,
        )
        if paused:
            return 0

    pending_event: BotEvent | None = None
    next_run_at = _compute_next_run_at(
        schedule_mode=row.schedule_mode,
        interval_seconds=row.interval_seconds,
        cron_expr=row.cron_expr,
        timezone=row.timezone,
        base_time=current,
    )
    try:
        trigger_state = _strip_internal_state_markers(dict(row.state or {}))
        if _normalize_trigger_kind(row.kind) == BotTriggerKind.SCRIPT:
            if not effective_policy.scripts_enabled:
                raise RuntimeError(
                    "Script watch triggers are disabled by system settings"
                )
            evaluation = await execute_script_trigger(
                row.rule_config or {},
                trigger_state,
                title=row.title,
                trigger_id=row.id,
                run_count=int(row.run_count or 0),
                allow_network=effective_policy.script_allow_network,
                default_timeout_seconds=effective_policy.script_timeout_seconds,
                current=current,
            )
        else:
            raw_json, raw_text = await fetch_rule_source(row.rule_config["source"])
            extracted = await extract_value_async(
                raw_json, raw_text, row.rule_config["extract"]
            )
            evaluation = evaluate_rule(
                extracted,
                trigger_state,
                row.rule_config,
                title=row.title,
            )
    except Exception as exc:
        failures = int(row.consecutive_failures or 0) + 1
        next_run_count = int(row.run_count or 0) + 1
        fail_threshold = int(
            (row.rule_config.get("guard") or {}).get("fail_threshold", 3)
        )
        update_fields: dict[str, Any] = {
            "last_run_at": current,
            "last_status": "error",
            "last_error": str(exc)[:500],
            "run_count": next_run_count,
            "consecutive_failures": failures,
            "updated_at": now_utc(),
        }
        if failures >= fail_threshold:
            update_fields["status"] = BotTriggerStatus.PAUSED
            update_fields["next_run_at"] = None
            pending_event = BotEvent(
                event_id=_deterministic_event_id(row.id, f"failed:{next_run_count}"),
                event_type=BotEventType.EXTERNAL_TRIGGER.value,
                source=BotEventSource.TRIGGER.value,
                user_id=row.user_id,
                bot_conversation_id=row.bot_conversation_id,
                idempotency_key=f"trigger:{row.id}:failed:{next_run_count}",
                payload={
                    "kind": "trigger_failed",
                    "trigger_id": str(row.id),
                    "delivery_mode": "bot",
                    "title": f"Watch paused: {row.title}",
                    "content": (
                        f"Rule '{row.title}' failed {failures} times in a row "
                        f"and has been paused.\nLast error: {str(exc)[:300]}"
                    ),
                },
            )
        else:
            backoff = min(300 * (2 ** (failures - 1)), MAX_FAILURE_BACKOFF_SECONDS)
            update_fields["next_run_at"] = max(
                next_run_at, current + timedelta(seconds=backoff)
            )
        async with in_transaction() as conn:
            updated = await lease.using_db(conn).update(**update_fields)
            if updated != 1:
                return 0
            created_delivery: BotTriggerDelivery | None = None
            if pending_event is not None:
                created_delivery = await BotTriggerDelivery.create(
                    id=UUID(pending_event.event_id),
                    trigger_id=row.id,
                    event=pending_event.to_dict(),
                    retry_at=current,
                    using_db=conn,
                )
    else:
        next_run_count = int(row.run_count or 0) + 1
        next_trigger_count = int(row.trigger_count or 0)
        in_cooldown = (
            evaluation.should_emit
            and int(row.cooldown_seconds or 0) > 0
            and row.last_triggered_at is not None
            and (current - row.last_triggered_at).total_seconds()
            < int(row.cooldown_seconds)
        )
        # Internal inactivity markers are persisted from the fresh DB row inside
        # the update transaction so script/rule output can never resurrect them.
        update_fields = {
            "last_run_at": current,
            "last_error": None,
            "run_count": next_run_count,
            "consecutive_failures": 0,
            "next_run_at": next_run_at,
            "updated_at": now_utc(),
        }
        if evaluation.should_emit and not in_cooldown:
            next_trigger_count += 1
            update_fields["trigger_count"] = next_trigger_count
            update_fields["last_triggered_at"] = current
            update_fields["last_status"] = "triggered"
            if row.max_triggers is not None and next_trigger_count >= int(
                row.max_triggers
            ):
                update_fields["status"] = BotTriggerStatus.COMPLETED
                update_fields["next_run_at"] = None
            pending_event = BotEvent(
                event_id=_deterministic_event_id(
                    row.id, f"matched:{next_trigger_count}"
                ),
                event_type=BotEventType.EXTERNAL_TRIGGER.value,
                source=BotEventSource.TRIGGER.value,
                user_id=row.user_id,
                bot_conversation_id=row.bot_conversation_id,
                idempotency_key=f"trigger:{row.id}:{next_trigger_count}",
                payload={
                    "kind": "trigger_matched",
                    "trigger_id": str(row.id),
                    "delivery_mode": row.delivery_mode,
                    "title": evaluation.summary_title,
                    "content": evaluation.summary_body,
                    "instruction": (row.rule_config.get("delivery") or {}).get(
                        "instruction"
                    ),
                    "diff": evaluation.diff,
                },
            )
        elif in_cooldown:
            update_fields["last_status"] = "cooldown"
        elif evaluation.is_baseline:
            update_fields["last_status"] = "baseline"
        else:
            update_fields["last_status"] = "unchanged"

        async with in_transaction() as conn:
            fresh_query = BotTrigger.filter(id=row.id).using_db(conn).only("state")
            if dialect != "sqlite":
                fresh_query = fresh_query.select_for_update()
            fresh_row = await fresh_query.first()
            fresh_state = fresh_row.state if fresh_row is not None else None
            update_fields["state"] = _merge_internal_state_markers(
                evaluation.next_state, fresh_state
            )
            updated = await lease.using_db(conn).update(**update_fields)
            if updated != 1:
                return 0
            created_delivery = None
            if pending_event is not None:
                created_delivery = await BotTriggerDelivery.create(
                    id=UUID(pending_event.event_id),
                    trigger_id=row.id,
                    event=pending_event.to_dict(),
                    retry_at=current,
                    using_db=conn,
                )

    await notify_scheduled_tasks_updated(
        row.user_id,
        row.bot_conversation_id,
        source="trigger",
        action=str(update_fields.get("last_status") or "updated"),
        item_id=row.id,
    )
    if created_delivery is not None:
        return await _deliver_trigger_outbox_row(created_delivery, current=current)
    return 0


async def is_user_active_since(
    user_id: UUID,
    cutoff: datetime,
    *,
    latest_rule_created_at: datetime | None = None,
) -> bool:
    """Return True if the user sent a Bot message (or created a rule) since ``cutoff``.

    Uses a single targeted lookup on the user's personal Bot conversation so
    offline inactivity sweeps stay minimal and cheap.
    """
    from app.models.agent import Message, MessageRole

    if latest_rule_created_at is not None and latest_rule_created_at >= cutoff:
        return True

    return await Message.filter(
        conversation__user_id=user_id,
        conversation__agent__is_colsland_bot=True,
        conversation__is_internal_worker=False,
        role=MessageRole.USER,
        created_at__gte=cutoff,
    ).exists()


def _parse_iso_dt(raw: Any) -> datetime | None:
    if not isinstance(raw, str) or not raw.strip():
        return None
    try:
        dt = datetime.fromisoformat(raw.strip())
    except ValueError:
        return None
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=UTC)


async def _patch_json_marker(
    model_cls: Any,
    row_id: UUID,
    field_name: str,
    marker_key: str,
    marker_value: str | None,
) -> None:
    """Atomically set or clear one marker key inside a JSON column without clobbering sibling keys."""
    dialect = Tortoise.get_connection("default").capabilities.dialect
    async with in_transaction() as conn:
        query = model_cls.filter(id=row_id).using_db(conn)
        if dialect != "sqlite":
            query = query.select_for_update()
        row = await query.first()
        if row is None:
            return
        current_map = dict(getattr(row, field_name) or {})
        changed = False
        if marker_value is None:
            if marker_key in current_map:
                current_map.pop(marker_key, None)
                changed = True
        elif current_map.get(marker_key) != marker_value:
            current_map[marker_key] = marker_value
            changed = True
        if changed:
            setattr(row, field_name, current_map)
            await row.save(using_db=conn, update_fields=[field_name])


async def _clear_inactive_warning_markers(
    trigger_rows: list[dict[str, Any]],
    schedule_rows: list[dict[str, Any]],
) -> None:
    for row in trigger_rows:
        if _WARNED_STATE_KEY in (row.get("state") or {}):
            await _patch_json_marker(
                BotTrigger, row["id"], "state", _WARNED_STATE_KEY, None
            )
    for row in schedule_rows:
        if INACTIVE_WARNED_AT_KEY in (row.get("payload") or {}):
            await _patch_json_marker(
                BotScheduledEvent, row["id"], "payload", INACTIVE_WARNED_AT_KEY, None
            )


async def pause_user_recurring_bot_rules_if_inactive(
    user_id: UUID,
    *,
    current: datetime | None = None,
    policy: BotTriggerPolicy | None = None,
) -> bool:
    """Lazily check one user's Bot activity with optional pre-pause grace period.

    Returns ``True`` only when the user's active recurring watch rules & cron
    schedules have actually been paused. When ``inactive_grace_hours > 0``, the
    first inactive hit sends a warning via ``emit_bot_event`` and waits for the
    grace window; any Bot message from the user clears the warning automatically.
    """
    from app.models.bot_scheduled_event import BotScheduledDelivery

    effective_policy = policy or await get_bot_trigger_policy()
    if not effective_policy.enabled or effective_policy.inactive_pause_days <= 0:
        return False

    now_ts = (current or now_utc()).astimezone(UTC)
    cutoff = now_ts - timedelta(days=effective_policy.inactive_pause_days)

    trigger_rows = list(
        await BotTrigger.filter(user_id=user_id, status=BotTriggerStatus.ACTIVE)
        .filter(Q(max_triggers__isnull=True) | Q(max_triggers__gt=1))
        .values("id", "bot_conversation_id", "title", "created_at", "state")
    )
    schedule_rows = list(
        await BotScheduledEvent.filter(
            user_id=user_id,
            status=BotScheduledEventStatus.ACTIVE,
            schedule_kind=BotScheduleKind.CRON,
        )
        .filter(Q(max_runs__isnull=True) | Q(max_runs__gt=1))
        .values("id", "bot_conversation_id", "title", "created_at", "payload")
    )
    if not trigger_rows and not schedule_rows:
        return False

    created_dates = [
        r["created_at"]
        for r in (*trigger_rows, *schedule_rows)
        if r.get("created_at") is not None
    ]
    created_dates.extend(
        resumed_at
        for row in schedule_rows
        if (
            resumed_at := _parse_iso_dt(
                (row.get("payload") or {}).get(INACTIVE_RESUMED_AT_KEY)
            )
        )
        is not None
    )
    created_dates.extend(
        resumed_at
        for row in trigger_rows
        if (
            resumed_at := _parse_iso_dt(
                (row.get("state") or {}).get(INACTIVE_RESUMED_AT_KEY)
            )
        )
        is not None
    )
    latest_created = max(created_dates, default=None)
    if await is_user_active_since(
        user_id, cutoff, latest_rule_created_at=latest_created
    ):
        await _clear_inactive_warning_markers(trigger_rows, schedule_rows)
        return False

    t_ids = [r["id"] for r in trigger_rows]
    s_ids = [r["id"] for r in schedule_rows]
    t_titles = [str(r["title"]) for r in trigger_rows]
    s_titles = [str(r["title"]) for r in schedule_rows]
    target_conv_id = (
        trigger_rows[0]["bot_conversation_id"]
        if trigger_rows
        else schedule_rows[0]["bot_conversation_id"]
    )

    grace_hours = int(effective_policy.inactive_grace_hours or 0)
    if grace_hours > 0:
        warned_times = [
            dt
            for r in trigger_rows
            if (dt := _parse_iso_dt((r.get("state") or {}).get(_WARNED_STATE_KEY)))
            is not None
        ] + [
            dt
            for r in schedule_rows
            if (
                dt := _parse_iso_dt(
                    (r.get("payload") or {}).get(INACTIVE_WARNED_AT_KEY)
                )
            )
            is not None
        ]
        if not warned_times:
            warn_iso = now_ts.isoformat()
            for r in trigger_rows:
                await _patch_json_marker(
                    BotTrigger, r["id"], "state", _WARNED_STATE_KEY, warn_iso
                )
            for r in schedule_rows:
                await _patch_json_marker(
                    BotScheduledEvent,
                    r["id"],
                    "payload",
                    INACTIVE_WARNED_AT_KEY,
                    warn_iso,
                )
            warn_lines = [
                f"No assistant messages for {effective_policy.inactive_pause_days}+ days. "
                f"These recurring rules will be paused in {grace_hours} hour(s) unless you reply:"
            ]
            if t_titles:
                warn_lines.append("Watch rules: " + ", ".join(t_titles))
            if s_titles:
                warn_lines.append("Recurring tasks: " + ", ".join(s_titles))
            warn_event = BotEvent(
                event_id=_deterministic_event_id(
                    user_id, f"inactive_warn:{now_ts.date().isoformat()}"
                ),
                event_type=BotEventType.EXTERNAL_TRIGGER.value,
                source=BotEventSource.TRIGGER.value,
                user_id=user_id,
                bot_conversation_id=target_conv_id,
                idempotency_key=f"inactive_warn:{user_id}:{now_ts.date().isoformat()}",
                payload={
                    "kind": "inactive_warning",
                    "delivery_mode": "bot",
                    "title": "Recurring rules will pause soon",
                    "content": "\n".join(warn_lines),
                },
            )
            try:
                await emit_bot_event(warn_event)
            except Exception:
                logger.warning(
                    "Failed enqueueing inactive warning for user %s",
                    user_id,
                    exc_info=True,
                )
            return False

        earliest_warn = min(warned_times)
        if (now_ts - earliest_warn) < timedelta(hours=grace_hours):
            return False

    async with in_transaction() as conn:
        t_updated = 0
        s_updated = 0
        if t_ids:
            t_updated = (
                await BotTrigger.filter(id__in=t_ids, status=BotTriggerStatus.ACTIVE)
                .using_db(conn)
                .update(
                    status=BotTriggerStatus.PAUSED,
                    next_run_at=None,
                    last_status="inactive_paused",
                    updated_at=now_ts,
                )
            )
        if s_ids:
            s_updated = (
                await BotScheduledEvent.filter(
                    id__in=s_ids, status=BotScheduledEventStatus.ACTIVE
                )
                .using_db(conn)
                .update(
                    status=BotScheduledEventStatus.PAUSED,
                    next_run_at=None,
                    updated_at=now_ts,
                )
            )
            await (
                BotScheduledDelivery.filter(schedule_id__in=s_ids)
                .using_db(conn)
                .delete()
            )

    if t_updated == 0 and s_updated == 0:
        return True

    await _clear_inactive_warning_markers(trigger_rows, schedule_rows)

    summary_lines = [
        f"Inactive for {effective_policy.inactive_pause_days}+ days; paused to avoid idle background runs."
    ]
    if t_titles:
        summary_lines.append("Paused watch rules: " + ", ".join(t_titles))
    if s_titles:
        summary_lines.append("Paused recurring tasks: " + ", ".join(s_titles))
    summary = "\n".join(summary_lines)

    owner = await User.get_or_none(id=user_id)
    if owner is not None:
        await AuditLogService.log(
            user=owner,
            action="auto_pause_inactive_bot_rules",
            resource_type="bot_trigger",
            resource_id=user_id,
            resource_name="inactive_cleanup",
            operation="update",
            status="success",
            metadata={
                "inactive_pause_days": effective_policy.inactive_pause_days,
                "inactive_grace_hours": grace_hours,
                "triggers_paused": t_updated,
                "schedules_paused": s_updated,
            },
        )

    event = BotEvent(
        event_id=_deterministic_event_id(
            user_id, f"inactive:{now_ts.date().isoformat()}:{t_updated}:{s_updated}"
        ),
        event_type=BotEventType.EXTERNAL_TRIGGER.value,
        source=BotEventSource.TRIGGER.value,
        user_id=user_id,
        bot_conversation_id=target_conv_id,
        idempotency_key=f"inactive:{user_id}:{now_ts.date().isoformat()}",
        payload={
            "kind": "inactive_auto_paused",
            "delivery_mode": "bot",
            "title": "Recurring rules paused due to inactivity",
            "content": summary,
        },
    )
    try:
        await emit_bot_event(event)
    except Exception:
        logger.warning(
            "Failed enqueueing inactive auto-pause notice for user %s",
            user_id,
            exc_info=True,
        )
    await notify_scheduled_tasks_updated(
        user_id,
        target_conv_id,
        source="trigger",
        action="inactive_paused",
    )
    return True


__all__ = [
    "BotTriggerPolicy",
    "DEFAULT_INACTIVE_GRACE_HOURS",
    "DEFAULT_INACTIVE_PAUSE_DAYS",
    "DEFAULT_INTERVAL_SECONDS",
    "DEFAULT_SWEEP_CONCURRENCY",
    "MAX_ACTIVE_PER_USER",
    "MAX_INTERVAL_SECONDS",
    "MIN_INTERVAL_SECONDS",
    "cancel_bot_trigger",
    "count_active_recurring_bot_rules",
    "create_bot_trigger",
    "dry_run_bot_trigger_rule",
    "ensure_recurring_bot_rule_quota",
    "get_bot_trigger_policy",
    "is_recurring_limit",
    "is_user_active_since",
    "list_bot_triggers",
    "pause_bot_trigger",
    "pause_user_recurring_bot_rules_if_inactive",
    "resume_bot_trigger",
    "serialize_bot_trigger",
    "sweep_due_bot_triggers",
    "update_bot_trigger",
]
