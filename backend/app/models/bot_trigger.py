"""Durable rule-based triggers for personal Colsland Bots.

Deterministic polling, extraction, state diffing, and threshold/dedup checks run
without invoking an LLM.  Only when a rule matches (or repeatedly fails) does
the trigger emit a ``BotEvent`` through the unified ``bot_events`` bus.
"""

from __future__ import annotations

from enum import Enum
from typing import TYPE_CHECKING
from uuid import UUID, uuid4

from tortoise import fields, models

if TYPE_CHECKING:
    from app.models.agent import Conversation
    from app.models.user import User


class BotTriggerKind(str, Enum):
    """Execution kind for a durable Bot trigger."""

    RULE = "rule"
    SCRIPT = "script"


class BotTriggerStatus(str, Enum):
    """Lifecycle state of a durable Bot trigger."""

    ACTIVE = "active"
    PAUSED = "paused"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


class BotTrigger(models.Model):
    """One persistent deterministic watch rule with saved state snapshot."""

    id = fields.UUIDField(primary_key=True, default=uuid4)

    user: fields.ForeignKeyRelation["User"] = fields.ForeignKeyField(
        "models.User",
        related_name="bot_triggers",
        on_delete=fields.CASCADE,
    )
    user_id: UUID  # type: ignore[assignment]

    bot_conversation: fields.ForeignKeyRelation["Conversation"] = (
        fields.ForeignKeyField(
            "models.Conversation",
            related_name="bot_triggers",
            on_delete=fields.CASCADE,
        )
    )
    bot_conversation_id: UUID  # type: ignore[assignment]

    title = fields.CharField(max_length=200)
    kind = fields.CharEnumField(
        BotTriggerKind,
        default=BotTriggerKind.RULE,
        description="Trigger execution kind ('rule' or 'script')",
    )

    schedule_mode = fields.CharField(
        max_length=16,
        default="interval",
        description="Scheduling mode: 'interval' or 'cron'",
    )
    interval_seconds = fields.IntField(
        null=True,
        description="Fixed polling interval in seconds when schedule_mode='interval'",
    )
    cron_expr = fields.CharField(
        max_length=120,
        null=True,
        description="Standard 5-field cron expression when schedule_mode='cron'",
    )
    timezone = fields.CharField(
        max_length=64,
        default="UTC",
        description="IANA timezone used for cron evaluation",
    )

    rule_config: dict = fields.JSONField(default=dict)  # type: ignore[assignment,arg-type]
    state: dict = fields.JSONField(default=dict)  # type: ignore[assignment,arg-type]
    delivery_mode = fields.CharField(
        max_length=16,
        default="bot",
        description="Delivery mode when triggered: 'bot' (notify user's Bot), 'template' (0 LLM direct), or 'agent' (L2 background task)",
    )

    status = fields.CharEnumField(
        BotTriggerStatus,
        default=BotTriggerStatus.ACTIVE,
        description="Lifecycle status",
    )
    next_run_at = fields.DatetimeField(
        null=True,
        description="Next UTC evaluation time scanned by Celery Beat",
    )
    last_run_at = fields.DatetimeField(null=True)
    last_triggered_at = fields.DatetimeField(null=True)
    last_status = fields.CharField(max_length=32, null=True)
    last_error = fields.TextField(null=True)

    run_count = fields.IntField(default=0)
    trigger_count = fields.IntField(default=0)
    max_triggers = fields.IntField(null=True)
    consecutive_failures = fields.IntField(default=0)
    cooldown_seconds = fields.IntField(default=0)
    expires_at = fields.DatetimeField(null=True)

    idempotency_key = fields.CharField(
        max_length=128,
        null=True,
        description="Optional per-user unique key preventing duplicate triggers",
    )

    created_at = fields.DatetimeField(auto_now_add=True)
    updated_at = fields.DatetimeField(auto_now=True)

    class Meta:
        table = "bot_triggers"
        unique_together = (("user", "idempotency_key"),)
        indexes = (
            ("status", "next_run_at"),
            ("user_id", "bot_conversation_id", "status"),
        )

    def __str__(self) -> str:
        return f"BotTrigger {self.id} ({self.kind.value}, {self.status.value})"


class BotTriggerDelivery(models.Model):
    """Durable outbox row for a matched or auto-paused ``BotTrigger`` event.

    Committed in the same transaction as the trigger baseline/count update so a
    broker interruption cannot permanently drop an accepted watch notification.
    """

    id = fields.UUIDField(primary_key=True)
    trigger: fields.ForeignKeyRelation["BotTrigger"] = fields.ForeignKeyField(
        "models.BotTrigger",
        related_name="deliveries",
        on_delete=fields.CASCADE,
    )
    trigger_id: UUID  # type: ignore[assignment]
    event: dict = fields.JSONField()  # type: ignore[assignment]
    retry_at = fields.DatetimeField()

    class Meta:
        table = "bot_trigger_deliveries"
        indexes = (("retry_at", "id"),)
