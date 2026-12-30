"""Durable one-shot and recurring scheduled events for personal Colsland Bots.

PostgreSQL is the single source of truth so future reminders, follow-ups, and
recurring tasks survive broker restarts and can be queried, paused, or
cancelled by either the user or the Bot.  Celery Beat periodically sweeps due
rows with row-level locking and emits them through ``bot_events``.
"""

from __future__ import annotations

from enum import Enum
from typing import TYPE_CHECKING
from uuid import UUID, uuid4

from tortoise import fields, models

if TYPE_CHECKING:
    from app.models.agent import Conversation
    from app.models.user import User


class BotScheduleKind(str, Enum):
    """Recurrence kind for a scheduled Bot event."""

    ONCE = "once"
    CRON = "cron"


class BotScheduledEventStatus(str, Enum):
    """Lifecycle state of a scheduled Bot event."""

    ACTIVE = "active"
    PAUSED = "paused"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


class BotScheduledEvent(models.Model):
    """One persistent one-shot or cron-scheduled proactive Bot event."""

    id = fields.UUIDField(primary_key=True, default=uuid4)

    user: fields.ForeignKeyRelation["User"] = fields.ForeignKeyField(
        "models.User",
        related_name="bot_scheduled_events",
        on_delete=fields.CASCADE,
    )
    user_id: UUID  # type: ignore[assignment]

    bot_conversation: fields.ForeignKeyRelation["Conversation"] = (
        fields.ForeignKeyField(
            "models.Conversation",
            related_name="bot_scheduled_events",
            on_delete=fields.CASCADE,
        )
    )
    bot_conversation_id: UUID  # type: ignore[assignment]

    schedule_kind = fields.CharEnumField(
        BotScheduleKind,
        default=BotScheduleKind.ONCE,
        description="One-shot ('once') or recurring ('cron')",
    )
    run_at = fields.DatetimeField(
        null=True,
        description="Scheduled UTC timestamp for one-shot events",
    )
    cron_expr = fields.CharField(
        max_length=120,
        null=True,
        description="Standard 5-field cron expression for recurring events",
    )
    timezone = fields.CharField(
        max_length=64,
        default="UTC",
        description="IANA timezone resolved from user preference or backend config",
    )

    event_type = fields.CharField(
        max_length=64,
        default="proactive.reminder",
        description="BotEventType emitted when due (e.g. proactive.reminder, proactive.task)",
    )
    title = fields.CharField(max_length=200)
    payload: dict = fields.JSONField(default=dict)  # type: ignore[assignment]

    status = fields.CharEnumField(
        BotScheduledEventStatus,
        default=BotScheduledEventStatus.ACTIVE,
        description="Lifecycle status",
    )
    next_run_at = fields.DatetimeField(
        null=True,
        index=True,
        description="Next UTC trigger time scanned by Celery Beat",
    )
    last_run_at = fields.DatetimeField(null=True)
    run_count = fields.IntField(default=0)
    max_runs = fields.IntField(null=True)

    idempotency_key = fields.CharField(
        max_length=128,
        null=True,
        description="Optional per-user unique key preventing duplicate schedules",
    )

    created_at = fields.DatetimeField(auto_now_add=True)
    updated_at = fields.DatetimeField(auto_now=True)

    class Meta:
        table = "bot_scheduled_events"
        unique_together = (("user", "idempotency_key"),)
        indexes = (
            ("status", "next_run_at"),
            ("user_id", "bot_conversation_id", "status"),
        )

    def __str__(self) -> str:
        return f"BotScheduledEvent {self.id} ({self.schedule_kind.value}, {self.status.value})"


class BotScheduledDelivery(models.Model):
    """An occurrence persisted in the same transaction as its schedule advance."""

    id = fields.UUIDField(primary_key=True)
    schedule: fields.ForeignKeyRelation[BotScheduledEvent] = fields.ForeignKeyField(
        "models.BotScheduledEvent",
        related_name="pending_deliveries",
        on_delete=fields.CASCADE,
    )
    event: dict = fields.JSONField()  # type: ignore[assignment]
    retry_at = fields.DatetimeField(index=True)

    class Meta:
        table = "bot_scheduled_deliveries"
