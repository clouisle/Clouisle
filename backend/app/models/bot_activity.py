"""Durable background activity records for personal Colsland Bots.

Each ``BotActivity`` represents one asynchronous task dispatched by the L1
Colsland Bot Coordinator to the L2 execution plane (default bot worker, team
Agent, or Workflow). It is the authoritative source of truth for the Bot
right-panel Activity tab, inline task cards, out-of-band approval prompts,
and coalesced terminal callback summaries.
"""

from __future__ import annotations

from enum import Enum
from typing import TYPE_CHECKING
from uuid import UUID, uuid4

from tortoise import fields, models

if TYPE_CHECKING:
    from app.models.agent import Conversation
    from app.models.user import User


class BotActivityStatus(str, Enum):
    """Lifecycle status of an asynchronous Bot activity."""

    QUEUED = "queued"
    RUNNING = "running"
    WAITING_APPROVAL = "waiting_approval"
    WAITING_INPUT = "waiting_input"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


class BotActivityTargetType(str, Enum):
    """Execution target kind dispatched by the Coordinator."""

    DEFAULT_WORKER = "default_worker"
    AGENT = "agent"
    WORKFLOW = "workflow"


class BotActivityKind(str, Enum):
    """UI category for Activity tab icon rendering."""

    TASK = "task"
    FILE = "file"
    AUDIO = "audio"
    WORKFLOW = "workflow"
    AGENT = "agent"


class BotActivityCallbackStatus(str, Enum):
    """Terminal callback delivery state back to the primary Bot conversation."""

    PENDING = "pending"
    COALESCING = "coalescing"
    DELIVERED = "delivered"
    SUPPRESSED = "suppressed"


ACTIVE_BOT_ACTIVITY_STATUSES: tuple[BotActivityStatus, ...] = (
    BotActivityStatus.QUEUED,
    BotActivityStatus.RUNNING,
    BotActivityStatus.WAITING_APPROVAL,
    BotActivityStatus.WAITING_INPUT,
)

TERMINAL_BOT_ACTIVITY_STATUSES: tuple[BotActivityStatus, ...] = (
    BotActivityStatus.COMPLETED,
    BotActivityStatus.FAILED,
    BotActivityStatus.CANCELLED,
)


class BotActivity(models.Model):
    """One durable asynchronous background activity owned by a user's Bot."""

    id = fields.UUIDField(primary_key=True, default=uuid4)

    user: fields.ForeignKeyRelation["User"] = fields.ForeignKeyField(
        "models.User",
        related_name="bot_activities",
        on_delete=fields.CASCADE,
    )
    user_id: UUID  # type: ignore[assignment]

    bot_conversation: fields.ForeignKeyRelation["Conversation"] = (
        fields.ForeignKeyField(
            "models.Conversation",
            related_name="bot_activities",
            on_delete=fields.CASCADE,
        )
    )
    bot_conversation_id: UUID  # type: ignore[assignment]

    source_message_id = fields.UUIDField(
        null=True,
        description="User message in the primary conversation that triggered dispatch",
    )
    card_message_id = fields.UUIDField(
        null=True,
        description="Assistant message in the primary conversation associated with this activity",
    )

    target_type = fields.CharEnumField(
        BotActivityTargetType,
        default=BotActivityTargetType.DEFAULT_WORKER,
        description="Execution plane target type",
    )
    target_id = fields.UUIDField(
        null=True,
        description="Target Agent ID or Workflow ID (null for default worker)",
    )

    worker_conversation_id = fields.UUIDField(
        null=True,
        index=True,
        description="Isolated internal worker conversation id (never locks primary thread)",
    )
    underlying_run_type = fields.CharField(
        max_length=32,
        null=True,
        description="Underlying run kind: agent_run or workflow_run",
    )
    underlying_run_id = fields.UUIDField(
        null=True,
        index=True,
        description="Underlying AgentRun or WorkflowRun id",
    )

    status = fields.CharEnumField(
        BotActivityStatus,
        default=BotActivityStatus.QUEUED,
        description="Current activity lifecycle status",
    )
    kind = fields.CharEnumField(
        BotActivityKind,
        default=BotActivityKind.TASK,
        description="Activity display category",
    )

    title = fields.CharField(max_length=200)
    instruction_summary = fields.TextField(null=True)
    progress_summary = fields.TextField(null=True)
    result_summary = fields.TextField(null=True)
    error_message = fields.TextField(null=True)

    artifact_refs: list[dict] = fields.JSONField(default=list)  # type: ignore[assignment]
    budget_policy: dict = fields.JSONField(default=dict)  # type: ignore[assignment]

    batch_id = fields.UUIDField(
        null=True,
        index=True,
        description="Coalescing group for activities dispatched in the same turn",
    )
    idempotency_key = fields.CharField(
        max_length=128,
        null=True,
        description="Per-user unique key preventing duplicate dispatch",
    )

    callback_status = fields.CharEnumField(
        BotActivityCallbackStatus,
        default=BotActivityCallbackStatus.PENDING,
        description="Terminal callback delivery status",
    )

    worker_generation = fields.BigIntField(default=0)
    heartbeat_at = fields.DatetimeField(null=True)

    parent_activity_id = fields.UUIDField(
        null=True,
        index=True,
        description="Optional parent BotActivity when spawned via platform_call_agent",
    )
    mediation_state = fields.CharField(
        max_length=32,
        default="none",
        description="ask_user mediation state: none, mediating, auto_answered, escalated",
    )
    auto_answer_count = fields.IntField(
        default=0,
        description="Number of ask_user prompts automatically answered by the Bot",
    )
    last_mediated_tool_call_id = fields.CharField(
        max_length=128,
        null=True,
        description="Idempotency key for the last ask_user tool_call_id mediated",
    )
    mediation_lease_until = fields.DatetimeField(null=True)
    mediation_history: list[dict] = fields.JSONField(default=list)  # type: ignore[assignment]

    created_at = fields.DatetimeField(auto_now_add=True)
    started_at = fields.DatetimeField(null=True)
    finished_at = fields.DatetimeField(null=True)
    updated_at = fields.DatetimeField(auto_now=True)

    class Meta:
        table = "bot_activities"
        unique_together = (("user", "idempotency_key"),)
        indexes = (
            ("user_id", "bot_conversation_id", "created_at"),
            ("bot_conversation_id", "status"),
            ("underlying_run_id",),
        )

    def __str__(self) -> str:
        return f"BotActivity {self.id} ({self.status.value})"
