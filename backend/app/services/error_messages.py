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
    re.compile(r"\billegal header (?:name|value)\b", re.IGNORECASE),
    re.compile(r"(?i)\b[a-z]:\\"),
)
_URL_OR_PATH = re.compile(
    r"https?://[^\s\"'<>]+|(?<![\w/])/(?=[^\s/\"'<>])", re.IGNORECASE
)
_SECRET_PATTERNS = (
    (re.compile(r"(?i)\b(Bearer|Basic)\s+[A-Za-z0-9._~+/=-]+"), r"\1 [redacted]"),
    (re.compile(r"\b(?:sk|ak|pk|rk)-[A-Za-z0-9_-]{8,}\b"), "[redacted]"),
    (re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}\b"), "[redacted]"),
    (re.compile(r"\bAIza[0-9A-Za-z_-]{20,}\b"), "[redacted]"),
    (re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b"), "[redacted]"),
    (
        re.compile(
            r"(?i)\b(api[_-]?key|access[_-]?token|auth[_-]?token|client[_-]?secret|"
            r"token|secret|password|key)\b([\"']?[^\S\r\n]*[=:][^\S\r\n]*)"
            r"(?:\"(?:\\.|[^\"\\])*\"|'(?:\\.|[^'\\])*'|\S+)"
        ),
        r"\1\2[redacted]",
    ),
)
_MAX_USER_ERROR_CHARS = 400
_MAX_CONTEXT_VALUE_CHARS = 64


def _redact_secrets(message: str) -> str:
    for pattern, replacement in _SECRET_PATTERNS:
        message = pattern.sub(replacement, message)
    return message


def _has_unsafe_text(message: str) -> bool:
    return any(pattern.search(message) for pattern in _UNSAFE_ERROR_PATTERNS) or any(
        match.group() == "/" for match in _URL_OR_PATH.finditer(message)
    )


def is_safe_user_visible_error(message: str | None) -> bool:
    if not message:
        return False

    normalized = _redact_secrets(message.strip())
    if not normalized:
        return False

    if len(normalized) > 400:
        return False

    if len(normalized.splitlines()) > 1:
        return False

    if _TRANSLATION_KEY_PATTERN.fullmatch(normalized):
        return False

    return not _has_unsafe_text(normalized)


def sanitize_error_detail(
    message: str | None,
    *,
    max_chars: int = 2000,
) -> str | None:
    """Redact and bound an operator-facing persisted error string.

    Unlike the chat-facing resolver this keeps longer messages, but still
    removes credentials and refuses stack traces or internal paths.
    """
    if not message:
        return None

    normalized = " ".join(_redact_secrets(message).split())
    if not normalized:
        return None
    if _has_unsafe_text(normalized):
        return None
    if len(normalized) > max_chars:
        normalized = normalized[: max_chars - 3].rstrip() + "..."
    return normalized


def resolve_user_visible_error(
    message: str | None,
    *,
    fallback_key: str = "tool_execution_failed",
) -> str:
    if not message:
        return t(fallback_key)

    if len(message.strip().splitlines()) > 1:
        return t(fallback_key)
    normalized = _redact_secrets(message.strip())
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
    raw_message = error.message or ""
    message = (
        t(fallback_key)
        if len(raw_message.splitlines()) > 1
        else _redact_secrets(raw_message.strip())
    )

    if has_translation(message):
        message = t(message)
    if not is_safe_user_visible_error(message):
        message = t(fallback_key)

    context: list[str] = []
    for name, value in (
        ("provider", error.provider),
        ("model", error.model),
        ("status", getattr(error, "status_code", None)),
        ("code", error.code or None),
    ):
        if value in (None, ""):
            continue
        text = _redact_secrets(" ".join(str(value).split()))
        if not text or _has_unsafe_text(text):
            continue
        if len(text) > _MAX_CONTEXT_VALUE_CHARS:
            text = text[: _MAX_CONTEXT_VALUE_CHARS - 3] + "..."
        context.append(f"{name}={text}")

    result = f"{message} ({', '.join(context)})" if context else message
    if len(result) > _MAX_USER_ERROR_CHARS:
        result = result[: _MAX_USER_ERROR_CHARS - 3].rstrip() + "..."
    return result
