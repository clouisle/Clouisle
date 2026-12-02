"""Classify AgentRun exceptions into user-friendly fallbacks and diagnostic details.

Two-tier error handling for agent conversations:
1. User-facing message: localized, reassuring fallback text that never exposes
   raw SDK errors (e.g. ``Connection error.``), stack traces, or credentials.
2. Operator diagnostic detail: bounded exception chain, error code/status,
   provider, and model stored on ``AgentRun.error_detail`` for admin
   observability and agent log drawers.
"""

from __future__ import annotations

import asyncio
from typing import Any

from app.core.i18n import t
from app.llm.errors import (
    AuthenticationError,
    ContentFilterError,
    ContextLengthError,
    InsufficientQuotaError,
    LLMError,
    ModelDisabledError,
    ModelNotFoundError,
    QuotaExceededError,
    RateLimitError,
    TimeoutError as LLMTimeoutError,
)
from app.schemas.response import BusinessError

MAX_ERROR_DETAIL_LENGTH = 4000

_REDACTED_DETAIL_KEYS = {
    "api_key",
    "apikey",
    "authorization",
    "secret",
    "password",
    "token",
    "access_token",
    "refresh_token",
}

_TIMEOUT_TYPE_NAMES = {
    "TimeoutError",
    "APITimeoutError",
    "TimeoutException",
    "ReadTimeout",
    "ConnectTimeout",
    "WriteTimeout",
    "PoolTimeout",
}

_CONNECTION_TYPE_NAMES = {
    "APIConnectionError",
    "ConnectError",
    "ConnectionError",
    "ConnectionRefusedError",
    "ConnectionResetError",
    "BrokenPipeError",
    "NetworkError",
    "RemoteProtocolError",
    "ProxyError",
}

_CONNECTION_MESSAGE_MARKERS = (
    "connection error",
    "connection refused",
    "connection reset",
    "connection aborted",
    "connection closed",
    "failed to establish a new connection",
    "name or service not known",
    "nodename nor servname provided",
    "temporary failure in name resolution",
    "network is unreachable",
    "ssl",
    "certificate verify failed",
    "eof occurred in violation of protocol",
    "server disconnected",
)

_TIMEOUT_MESSAGE_MARKERS = (
    "timed out",
    "timeout",
    "deadline exceeded",
)


def _iter_exception_chain(exc: BaseException) -> list[BaseException]:
    chain: list[BaseException] = []
    seen: set[int] = set()
    current: BaseException | None = exc
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        chain.append(current)
        next_exc = current.__cause__
        if next_exc is None and not current.__suppress_context__:
            next_exc = current.__context__
        current = next_exc
    return chain


def _sanitize_detail_dict(raw: dict[str, Any]) -> dict[str, Any]:
    sanitized: dict[str, Any] = {}
    for key, value in raw.items():
        if str(key).lower() in _REDACTED_DETAIL_KEYS:
            sanitized[str(key)] = "[redacted]"
        elif value is not None:
            sanitized[str(key)] = value
    return sanitized


def _format_single_exception(err: BaseException) -> str:
    err_type = type(err).__name__
    raw_msg = str(err).replace("\x00", "").strip()
    parts = [f"{err_type}: {raw_msg}" if raw_msg else err_type]

    if isinstance(err, LLMError):
        if err.provider:
            parts.append(f"provider={err.provider}")
        if err.model:
            parts.append(f"model={err.model}")
        if err.code:
            parts.append(f"code={err.code}")
        if err.details:
            safe_details = _sanitize_detail_dict(err.details)
            for key, value in safe_details.items():
                parts.append(f"{key}={value}")
    else:
        status = getattr(err, "status_code", None)
        if status is None:
            response = getattr(err, "response", None)
            status = getattr(response, "status_code", None)
        if status is not None:
            parts.append(f"HTTP {status}")
        code = getattr(err, "code", None)
        if code is not None:
            parts.append(f"code={code}")
        if isinstance(err, BusinessError) and err.msg_key:
            parts.append(f"msg_key={err.msg_key}")

    return " | ".join(parts)


def build_error_detail(exc: BaseException) -> str:
    """Build a bounded, credential-free diagnostic summary for operators."""
    chain = _iter_exception_chain(exc)
    segments = [_format_single_exception(item) for item in chain]
    detail = " <- ".join(segment for segment in segments if segment)
    detail = detail.replace("\x00", "").strip()
    if len(detail) > MAX_ERROR_DETAIL_LENGTH:
        return detail[: MAX_ERROR_DETAIL_LENGTH - 3] + "..."
    return detail


def _matches_type_name(err: BaseException, names: set[str]) -> bool:
    return any(cls.__name__ in names for cls in type(err).__mro__)


def _is_timeout_exception(chain: list[BaseException]) -> bool:
    for item in chain:
        if isinstance(item, (LLMTimeoutError, asyncio.TimeoutError, TimeoutError)):
            return True
        if _matches_type_name(item, _TIMEOUT_TYPE_NAMES):
            return True
        lowered = str(item).lower()
        if any(marker in lowered for marker in _TIMEOUT_MESSAGE_MARKERS):
            return True
    return False


def _is_connection_exception(chain: list[BaseException]) -> bool:
    for item in chain:
        if isinstance(item, ConnectionError):
            return True
        if _matches_type_name(item, _CONNECTION_TYPE_NAMES):
            return True
        lowered = str(item).lower()
        if any(marker in lowered for marker in _CONNECTION_MESSAGE_MARKERS):
            return True
    return False


def classify_and_format_agent_error(
    exc: BaseException,
    *,
    locale: str | None = None,
) -> tuple[str, str, str]:
    """Return ``(error_code, user_message, error_detail)`` for a failed run."""
    error_code = type(exc).__name__[:100]
    detail = build_error_detail(exc)

    if isinstance(exc, BusinessError) and exc.msg_key:
        return error_code, t(exc.msg_key, lang=locale, **exc.kwargs), detail

    if isinstance(exc, ContextLengthError):
        return error_code, t("context_budget_exceeded", lang=locale), detail

    if isinstance(exc, AuthenticationError):
        return error_code, t("agent_run_auth_error", lang=locale), detail

    if isinstance(exc, RateLimitError):
        return error_code, t("agent_run_rate_limit_error", lang=locale), detail

    if isinstance(exc, (QuotaExceededError, InsufficientQuotaError)):
        return error_code, t("agent_run_quota_error", lang=locale), detail

    if isinstance(exc, (ModelNotFoundError, ModelDisabledError)):
        return error_code, t("agent_run_model_unavailable", lang=locale), detail

    if isinstance(exc, ContentFilterError):
        return error_code, t("agent_run_content_filter", lang=locale), detail

    chain = _iter_exception_chain(exc)
    if _is_timeout_exception(chain):
        return error_code, t("agent_run_timeout_error", lang=locale), detail

    if _is_connection_exception(chain):
        return error_code, t("agent_run_connection_error", lang=locale), detail

    return error_code, t("agent_run_service_unavailable", lang=locale), detail


def friendly_enqueue_error(locale: str | None = None) -> str:
    return t("agent_run_enqueue_failed", lang=locale)


def friendly_task_crash_error(locale: str | None = None) -> str:
    return t("agent_run_task_crashed", lang=locale)


def friendly_context_lost_error(locale: str | None = None) -> str:
    return t("agent_run_context_lost", lang=locale)


def friendly_lock_busy_error(locale: str | None = None) -> str:
    return t("agent_run_lock_busy", lang=locale)


def friendly_worker_loss_error(locale: str | None = None) -> str:
    return t("agent_run_worker_lost", lang=locale)
