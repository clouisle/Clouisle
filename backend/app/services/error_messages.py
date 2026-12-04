from __future__ import annotations

import re
from typing import TYPE_CHECKING

from app.core.i18n import has_translation, t
from app.schemas.response import BusinessError

if TYPE_CHECKING:
    from app.llm.errors import LLMError


_TRANSLATION_KEY_PATTERN = re.compile(r"^[a-z0-9]+(?:[._-][a-z0-9]+)+$", re.IGNORECASE)
_UNSAFE_ERROR_PATTERNS = (
    re.compile(r"\bTraceback\b", re.IGNORECASE),
    re.compile(r"\bFile \".+\", line \d+"),
    re.compile(r"\bException:\b"),
    re.compile(r"\bat .+:\d+:\d+\b"),
    re.compile(r"(/private/|/tmp/|[A-Z]:\\\\)"),
)
_SECRET_PATTERNS = (
    (re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]+"), "Bearer [redacted]"),
    (re.compile(r"\bsk-[A-Za-z0-9_-]{8,}\b"), "[redacted]"),
    (
        re.compile(
            r"(?i)\b(api[_-]?key|access[_-]?token|secret|password)\s*[=:]\s*\S+"
        ),
        r"\1=[redacted]",
    ),
)


def _redact_secrets(message: str) -> str:
    for pattern, replacement in _SECRET_PATTERNS:
        message = pattern.sub(replacement, message)
    return message


def is_safe_user_visible_error(message: str | None) -> bool:
    if not message:
        return False

    normalized = _redact_secrets(message.strip())
    if not normalized:
        return False

    if len(normalized) > 400:
        return False

    if "\n" in normalized:
        return False

    if _TRANSLATION_KEY_PATTERN.fullmatch(normalized):
        return False

    return not any(pattern.search(normalized) for pattern in _UNSAFE_ERROR_PATTERNS)


def resolve_user_visible_error(
    message: str | None,
    *,
    fallback_key: str = "tool_execution_failed",
) -> str:
    if not message:
        return t(fallback_key)

    normalized = message.strip()
    if not normalized:
        return t(fallback_key)

    if has_translation(normalized):
        return t(normalized)

    if is_safe_user_visible_error(normalized):
        return normalized

    return t(fallback_key)


def exception_to_user_message(
    e: BaseException,
    *,
    fallback_key: str = "tool_execution_failed",
) -> str:
    """Map an exception to a user-safe message.

    ``BusinessError`` messages and typed ``LLMError`` failures are surfaced so
    the operator can act on the real cause. LLM messages are sanitized and
    annotated with provider/model/status context; any other raw exception text
    is replaced with the localized fallback. Full details belong in server logs.
    """
    if isinstance(e, BusinessError) and e.msg_key:
        return t(e.msg_key, **e.kwargs)
    from app.llm.errors import LLMError

    if isinstance(e, LLMError):
        return _llm_error_to_user_message(e, fallback_key=fallback_key)
    return t(fallback_key)


def tool_error_message(
    e: BaseException,
    *,
    fallback_key: str = "tool_execution_failed",
) -> str:
    """Map a tool execution exception to a user-visible message.

    Typed failures keep their sanitized cause and context. Untyped exceptions
    are surfaced only when :func:`resolve_user_visible_error` deems their text
    safe; otherwise the localized fallback is used.
    """
    if isinstance(e, BusinessError):
        return exception_to_user_message(e, fallback_key=fallback_key)
    from app.llm.errors import LLMError

    if isinstance(e, LLMError):
        return _llm_error_to_user_message(e, fallback_key=fallback_key)
    return resolve_user_visible_error(str(e), fallback_key=fallback_key)


def _llm_error_to_user_message(error: "LLMError", *, fallback_key: str) -> str:
    message = _redact_secrets(" ".join((error.message or "").split()))

    if has_translation(message):
        message = t(message)
    if not is_safe_user_visible_error(message):
        message = t(fallback_key)

    context = [
        f"{name}={value}"
        for name, value in (
            ("provider", error.provider),
            ("model", error.model),
            ("status", getattr(error, "status_code", None)),
            ("code", error.code or None),
        )
        if value
    ]
    return f"{message} ({', '.join(context)})" if context else message
