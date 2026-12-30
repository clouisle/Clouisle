"""Core types for the independent Colsland Bot event processor."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Any
from uuid import UUID, uuid4

from app.core.timezone import now_utc


class BotEventType(str, Enum):
    """Canonical event types handled by the Bot event processor.

    Custom integrations may register additional string event types without
    modifying this enum.
    """

    ACTIVITY_TERMINAL = "activity.terminal"
    ACTIVITY_ASK_USER = "activity.ask_user"
    PROACTIVE_REMINDER = "proactive.reminder"
    PROACTIVE_TASK = "proactive.task"
    EXTERNAL_TRIGGER = "external.trigger"


class BotEventSource(str, Enum):
    """Origin subsystem that emitted a ``BotEvent``."""

    ACTIVITY = "activity"
    SCHEDULER = "scheduler"
    EXTERNAL = "external"
    SYSTEM = "system"


def _normalize_str(value: str | Enum) -> str:
    return str(value.value if isinstance(value, Enum) else value).strip()


def _parse_optional_uuid(raw: Any) -> UUID | None:
    if raw is None or raw == "":
        return None
    if isinstance(raw, UUID):
        return raw
    return UUID(str(raw))


def _parse_optional_datetime(raw: Any) -> datetime | None:
    if raw is None or raw == "":
        return None
    if isinstance(raw, datetime):
        return raw
    return datetime.fromisoformat(str(raw))


@dataclass(frozen=True, slots=True)
class BotEvent:
    """JSON-serializable event envelope routed through the Bot event bus."""

    event_type: str
    source: str = BotEventSource.SYSTEM.value
    payload: dict[str, Any] = field(default_factory=dict)
    user_id: UUID | None = None
    bot_conversation_id: UUID | None = None
    idempotency_key: str | None = None
    scheduled_for: datetime | None = None
    event_id: str = field(default_factory=lambda: str(uuid4()))
    created_at: datetime = field(default_factory=now_utc)

    def __post_init__(self) -> None:
        normalized_type = _normalize_str(self.event_type)
        if not normalized_type:
            raise ValueError("BotEvent.event_type must not be empty")
        object.__setattr__(self, "event_type", normalized_type)
        object.__setattr__(self, "source", _normalize_str(self.source) or "system")

    def to_dict(self) -> dict[str, Any]:
        """Serialize this event to a JSON-safe dictionary for Celery transport."""
        return {
            "event_id": self.event_id,
            "event_type": self.event_type,
            "source": self.source,
            "user_id": str(self.user_id) if self.user_id else None,
            "bot_conversation_id": (
                str(self.bot_conversation_id) if self.bot_conversation_id else None
            ),
            "payload": dict(self.payload),
            "idempotency_key": self.idempotency_key,
            "scheduled_for": (
                self.scheduled_for.isoformat() if self.scheduled_for else None
            ),
            "created_at": self.created_at.isoformat(),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "BotEvent":
        """Reconstruct a ``BotEvent`` from its serialized dictionary form."""
        created_raw = data.get("created_at")
        created_at = _parse_optional_datetime(created_raw) or now_utc()
        payload = data.get("payload")
        return cls(
            event_id=str(data.get("event_id") or uuid4()),
            event_type=_normalize_str(data.get("event_type") or ""),
            source=_normalize_str(
                data.get("source") or BotEventSource.SYSTEM.value
            ),
            user_id=_parse_optional_uuid(data.get("user_id")),
            bot_conversation_id=_parse_optional_uuid(data.get("bot_conversation_id")),
            payload=dict(payload) if isinstance(payload, dict) else {},
            idempotency_key=(
                str(data["idempotency_key"])
                if data.get("idempotency_key") is not None
                else None
            ),
            scheduled_for=_parse_optional_datetime(data.get("scheduled_for")),
            created_at=created_at,
        )


@dataclass(frozen=True, slots=True)
class BotEventResult:
    """Normalized execution result returned by ``dispatch_bot_event``."""

    event_id: str
    event_type: str
    outcome: str
    detail: dict[str, Any] = field(default_factory=dict)
    error: str | None = None


BotEventHandler = Callable[[BotEvent], Awaitable[dict[str, Any]]]
BotEventMiddleware = Callable[
    [BotEvent, Callable[[BotEvent], Awaitable[BotEventResult]]],
    Awaitable[BotEventResult],
]

__all__ = [
    "BotEvent",
    "BotEventHandler",
    "BotEventMiddleware",
    "BotEventResult",
    "BotEventSource",
    "BotEventType",
]
