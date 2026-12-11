"""Durable, ordered events used to replay one AgentRun conversation."""

from __future__ import annotations

from typing import TYPE_CHECKING
from uuid import UUID

from tortoise import fields, models

if TYPE_CHECKING:
    from app.models.agent_run import AgentRun


class AgentRunEvent(models.Model):
    run: fields.ForeignKeyRelation["AgentRun"] = fields.ForeignKeyField(
        "models.AgentRun",
        related_name="events",
        on_delete=fields.CASCADE,
    )
    run_id: UUID  # type: ignore[assignment]
    sequence = fields.BigIntField()
    stream_epoch = fields.UUIDField()
    event_type = fields.CharField(max_length=64)
    envelope: dict = fields.JSONField(default=dict)  # type: ignore[assignment]
    payload: dict = fields.JSONField(default=dict)  # type: ignore[assignment]
    created_at = fields.DatetimeField(auto_now_add=True)

    class Meta:
        table = "agent_run_events"
        unique_together = (("run", "sequence"),)
        indexes = (("run", "created_at"),)
