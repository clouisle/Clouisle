"""Extensible handler registry, middleware pipeline, and dispatcher for Bot events."""

from __future__ import annotations

import logging
import threading
from collections.abc import Awaitable, Callable
from datetime import datetime
from enum import Enum

from app.services.bot_events.types import (
    BotEvent,
    BotEventHandler,
    BotEventMiddleware,
    BotEventResult,
)

logger = logging.getLogger(__name__)

_HANDLERS: dict[str, BotEventHandler] = {}
_MIDDLEWARES: list[BotEventMiddleware] = []
_BUILTINS_LOADED = False
_BUILTINS_LOCK = threading.RLock()
_LOADING_STATE = threading.local()


def _key(event_type: str | Enum) -> str:
    raw = event_type.value if isinstance(event_type, Enum) else event_type
    return str(raw).strip()


def _ensure_builtin_handlers() -> None:
    global _BUILTINS_LOADED
    if _BUILTINS_LOADED or getattr(_LOADING_STATE, "active", False):
        return
    with _BUILTINS_LOCK:
        if _BUILTINS_LOADED or getattr(_LOADING_STATE, "active", False):
            return
        _LOADING_STATE.active = True
        try:
            from app.services.bot_events.handlers import (
                register_builtin_bot_event_handlers,
            )

            register_builtin_bot_event_handlers()
            _BUILTINS_LOADED = True
        finally:
            _LOADING_STATE.active = False


def register_bot_event_handler(
    event_type: str | Enum,
    handler: BotEventHandler,
    *,
    replace: bool = False,
) -> BotEventHandler:
    """Register an async handler for one ``BotEvent`` type."""
    normalized = _key(event_type)
    if not normalized:
        raise ValueError("event_type must not be empty")
    _ensure_builtin_handlers()
    if normalized in _HANDLERS and not replace:
        raise ValueError(f"Bot event handler already registered for '{normalized}'")
    _HANDLERS[normalized] = handler
    return handler


def unregister_bot_event_handler(event_type: str | Enum) -> None:
    """Remove a registered handler (useful for plugins and tests)."""
    _ensure_builtin_handlers()
    _HANDLERS.pop(_key(event_type), None)


def get_bot_event_handler(event_type: str | Enum) -> BotEventHandler | None:
    _ensure_builtin_handlers()
    return _HANDLERS.get(_key(event_type))


def list_registered_bot_event_types() -> list[str]:
    _ensure_builtin_handlers()
    return sorted(_HANDLERS)


def register_bot_event_middleware(middleware: BotEventMiddleware) -> BotEventMiddleware:
    """Append a middleware wrapping event dispatch (rate-limits, quiet hours, audit)."""
    _MIDDLEWARES.append(middleware)
    return middleware


def clear_bot_event_middlewares() -> None:
    """Clear registered middlewares (primarily for isolated tests)."""
    _MIDDLEWARES.clear()


async def dispatch_bot_event(event: BotEvent) -> BotEventResult:
    """Run registered middlewares and invoke the handler for ``event.event_type``."""
    _ensure_builtin_handlers()

    async def _invoke(current: BotEvent) -> BotEventResult:
        handler = _HANDLERS.get(current.event_type)
        if handler is None:
            logger.info(
                "No handler registered for BotEvent type=%s id=%s",
                current.event_type,
                current.event_id,
            )
            return BotEventResult(
                event_id=current.event_id,
                event_type=current.event_type,
                outcome="unhandled",
            )
        detail = await handler(current)
        outcome = str(detail.get("outcome") or "handled")
        return BotEventResult(
            event_id=current.event_id,
            event_type=current.event_type,
            outcome=outcome,
            detail=detail,
        )

    pipeline: Callable[[BotEvent], Awaitable[BotEventResult]] = _invoke
    for middleware in reversed(_MIDDLEWARES):
        next_step = pipeline

        async def _wrapped(
            current: BotEvent,
            _mw: BotEventMiddleware = middleware,
            _next: Callable[[BotEvent], Awaitable[BotEventResult]] = next_step,
        ) -> BotEventResult:
            return await _mw(current, _next)

        pipeline = _wrapped

    return await pipeline(event)


async def emit_bot_event(
    event: BotEvent,
    *,
    queue: str = "bot_callback",
    countdown: float | None = None,
    eta: datetime | None = None,
    inline_fallback: bool = True,
) -> BotEventResult | None:
    """Enqueue ``event`` onto the async Bot event processor queue.

    Supports ``countdown`` and ``eta`` so future proactive triggers (meeting
    reminders, deadline checks, delayed follow-ups) reuse the exact same bus.
    Falls back to inline execution if enqueue fails and ``inline_fallback=True``.
    """
    try:
        from app.tasks.bot_activity import process_bot_event_task

        apply_kwargs: dict[str, object] = {
            "kwargs": {"event_data": event.to_dict()},
            "queue": queue,
        }
        if countdown is not None:
            apply_kwargs["countdown"] = countdown
        if eta is not None:
            apply_kwargs["eta"] = eta
        process_bot_event_task.apply_async(**apply_kwargs)
        return None
    except Exception:
        logger.warning(
            "Failed to enqueue BotEvent type=%s id=%s",
            event.event_type,
            event.event_id,
            exc_info=True,
        )
        if not inline_fallback:
            raise
        return await dispatch_bot_event(event)


__all__ = [
    "clear_bot_event_middlewares",
    "dispatch_bot_event",
    "emit_bot_event",
    "get_bot_event_handler",
    "list_registered_bot_event_types",
    "register_bot_event_handler",
    "register_bot_event_middleware",
    "unregister_bot_event_handler",
]
