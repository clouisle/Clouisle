"""Public facade for the independent Colsland Bot event processor."""

from app.services.bot_events.registry import (
    clear_bot_event_middlewares,
    dispatch_bot_event,
    emit_bot_event,
    get_bot_event_handler,
    list_registered_bot_event_types,
    register_bot_event_handler,
    register_bot_event_middleware,
    unregister_bot_event_handler,
)
from app.services.bot_events.types import (
    BotEvent,
    BotEventHandler,
    BotEventMiddleware,
    BotEventResult,
    BotEventSource,
    BotEventType,
)

__all__ = [
    "BotEvent",
    "BotEventHandler",
    "BotEventMiddleware",
    "BotEventResult",
    "BotEventSource",
    "BotEventType",
    "clear_bot_event_middlewares",
    "dispatch_bot_event",
    "emit_bot_event",
    "get_bot_event_handler",
    "list_registered_bot_event_types",
    "register_bot_event_handler",
    "register_bot_event_middleware",
    "unregister_bot_event_handler",
]
