from unittest.mock import MagicMock

import pytest

from app.llm.errors import ProviderError
from app.schemas.response import BusinessError
from app.services import error_messages


@pytest.mark.parametrize(
    "message, expected",
    [
        (None, False),
        ("   ", False),
        ("x" * 400, True),
        ("x" * 401, False),
        ("safe message", True),
        ("line one\nline two", False),
        ("tool.execution_failed", False),
        ("Traceback: boom", False),
        ('File "/tmp/app.py", line 2', False),
        ("Exception: boom", True),
        ("at worker.py:2:3", False),
        ("failed in /private/data", False),
        (r"failed in C:\\temp", False),
    ],
)
def test_is_safe_user_visible_error_boundaries(message, expected):
    assert error_messages.is_safe_user_visible_error(message) is expected


def test_resolve_user_visible_error_uses_fallback_for_missing_and_unsafe(monkeypatch):
    translate = MagicMock(side_effect=lambda key: f"translated:{key}")
    monkeypatch.setattr(error_messages, "t", translate)
    monkeypatch.setattr(
        error_messages, "has_translation", MagicMock(return_value=False)
    )

    assert error_messages.resolve_user_visible_error(None) == (
        "translated:tool_execution_failed"
    )
    assert error_messages.resolve_user_visible_error(
        "   ", fallback_key="fallback"
    ) == ("translated:fallback")
    assert error_messages.resolve_user_visible_error("Traceback: secret") == (
        "translated:tool_execution_failed"
    )


def test_resolve_user_visible_error_translates_known_key(monkeypatch):
    translate = MagicMock(return_value="Localized failure")
    has_translation = MagicMock(return_value=True)
    monkeypatch.setattr(error_messages, "t", translate)
    monkeypatch.setattr(error_messages, "has_translation", has_translation)

    assert error_messages.resolve_user_visible_error(" tool.execution_failed ") == (
        "Localized failure"
    )
    has_translation.assert_called_once_with("tool.execution_failed")
    translate.assert_called_once_with("tool.execution_failed")


def test_resolve_user_visible_error_returns_safe_message(monkeypatch):
    translate = MagicMock()
    monkeypatch.setattr(error_messages, "t", translate)
    monkeypatch.setattr(
        error_messages, "has_translation", MagicMock(return_value=False)
    )

    assert error_messages.resolve_user_visible_error("  Provider unavailable  ") == (
        "Provider unavailable"
    )
    translate.assert_not_called()


def test_exception_to_user_message_translates_business_error(monkeypatch):
    translate = MagicMock(return_value="Localized failure")
    monkeypatch.setattr(error_messages, "t", translate)

    error = BusinessError(msg_key="http_tool_url_invalid", status_code=400)

    assert error_messages.exception_to_user_message(error) == "Localized failure"
    translate.assert_called_once_with("http_tool_url_invalid")


def test_exception_to_user_message_translates_business_error_with_kwargs(monkeypatch):
    translate = MagicMock(return_value="Localized provider message")
    monkeypatch.setattr(error_messages, "t", translate)

    error = BusinessError(
        msg_key="media_provider_not_allowed_for_agent", provider="openai"
    )

    assert (
        error_messages.exception_to_user_message(error) == "Localized provider message"
    )
    translate.assert_called_once_with(
        "media_provider_not_allowed_for_agent", provider="openai"
    )


@pytest.mark.parametrize(
    "error",
    [
        RuntimeError("Traceback: secret paths"),
        RuntimeError("sqlite3.OperationalError: no such table: users"),
        BusinessError(),
        BusinessError(msg="raw business message"),
    ],
)
def test_exception_to_user_message_never_exposes_exception_text(monkeypatch, error):
    translate = MagicMock(side_effect=lambda key: f"translated:{key}")
    monkeypatch.setattr(error_messages, "t", translate)

    assert error_messages.exception_to_user_message(
        error, fallback_key="tool_execution_failed"
    ) == ("translated:tool_execution_failed")
    translate.assert_called_once_with("tool_execution_failed")


def test_exception_to_user_message_surfaces_llm_error_cause_and_context(monkeypatch):
    monkeypatch.setattr(error_messages, "has_translation", lambda _: False)

    error = ProviderError(
        message="All connection attempts failed",
        status_code=503,
        provider="openai",
        model="gpt-image-1",
    )

    message = error_messages.exception_to_user_message(error)

    assert message.startswith("All connection attempts failed")
    assert "provider=openai" in message
    assert "model=gpt-image-1" in message
    assert "status=503" in message
    assert "code=provider_error" in message


def test_exception_to_user_message_redacts_llm_error_secrets(monkeypatch):
    monkeypatch.setattr(error_messages, "has_translation", lambda _: False)

    error = ProviderError(
        message=(
            "rejected sk-abcdef123456 "
            "Authorization: Bearer header-token api_key=secret-value"
        ),
        provider="openai",
    )

    message = error_messages.exception_to_user_message(error)

    assert "sk-abcdef123456" not in message
    assert "header-token" not in message
    assert "secret-value" not in message
    assert "[redacted]" in message


def test_exception_to_user_message_keeps_llm_context_when_message_is_unsafe(
    monkeypatch,
):
    monkeypatch.setattr(error_messages, "t", lambda key: f"translated:{key}")
    monkeypatch.setattr(error_messages, "has_translation", lambda _: False)

    error = ProviderError(message="Traceback: boom", provider="siliconflow")

    message = error_messages.exception_to_user_message(
        error, fallback_key="tool_execution_failed"
    )

    assert message.startswith("translated:tool_execution_failed")
    assert "provider=siliconflow" in message


def test_tool_error_message_surfaces_safe_untyped_cause(monkeypatch):
    monkeypatch.setattr(error_messages, "has_translation", lambda _: False)

    message = error_messages.tool_error_message(
        RuntimeError("Connection refused by the tool endpoint")
    )

    assert message == "Connection refused by the tool endpoint"


def test_tool_error_message_hides_unsafe_untyped_cause(monkeypatch):
    monkeypatch.setattr(error_messages, "t", lambda key: f"translated:{key}")
    monkeypatch.setattr(error_messages, "has_translation", lambda _: False)

    message = error_messages.tool_error_message(
        RuntimeError('Traceback (most recent call last): File "/tmp/x.py", line 4')
    )

    assert message == "translated:tool_execution_failed"


def test_resolve_user_visible_error_returns_redacted_text(monkeypatch):
    monkeypatch.setattr(error_messages, "has_translation", lambda _: False)

    message = error_messages.resolve_user_visible_error(
        "upstream rejected api_key=secret-value for sk-abcdef123456"
    )

    assert "secret-value" not in message
    assert "sk-abcdef123456" not in message
    assert "[redacted]" in message


def test_llm_error_context_is_sanitized_and_bounded(monkeypatch):
    monkeypatch.setattr(error_messages, "has_translation", lambda _: False)
    error = ProviderError(
        message="provider failed",
        provider="openai",
        model="m" * 500,
    )

    message = error_messages.exception_to_user_message(error)

    assert len(message) <= error_messages._MAX_USER_ERROR_CHARS
    assert "provider=openai" in message
    assert "model=" in message
    assert "..." in message


def test_llm_error_assembled_message_is_bounded(monkeypatch):
    monkeypatch.setattr(error_messages, "has_translation", lambda _: False)
    error = ProviderError(
        message="x" * 300,
        provider="openai",
        model="m" * 80,
        status_code=500,
    )

    message = error_messages.exception_to_user_message(error)

    assert len(message) <= error_messages._MAX_USER_ERROR_CHARS
    assert "provider=openai" in message
    assert "model=" in message


def test_llm_error_context_redacts_credentials(monkeypatch):
    monkeypatch.setattr(error_messages, "has_translation", lambda _: False)
    error = ProviderError(message="provider failed", model="sk-abcdef123456789")

    message = error_messages.exception_to_user_message(error)

    assert "sk-abcdef123456789" not in message
    assert "model=[redacted]" in message


def test_llm_error_multiline_message_falls_back(monkeypatch):
    monkeypatch.setattr(error_messages, "t", lambda key: f"translated:{key}")
    monkeypatch.setattr(error_messages, "has_translation", lambda _: False)
    error = ProviderError(message="first line\nsecond line", provider="openai")

    message = error_messages.exception_to_user_message(error)

    assert message.startswith("translated:tool_execution_failed")
    assert "provider=openai" in message


def test_llm_error_unicode_line_separator_falls_back(monkeypatch):
    monkeypatch.setattr(error_messages, "t", lambda key: f"translated:{key}")
    monkeypatch.setattr(error_messages, "has_translation", lambda _: False)
    error = ProviderError(message="first\u2028second", provider="openai")

    message = error_messages.exception_to_user_message(error)

    assert message.startswith("translated:tool_execution_failed")


def test_sanitize_error_detail_redacts_bounds_and_rejects_tracebacks():
    assert error_messages.sanitize_error_detail("  bearer token=abc  ") is not None
    assert "abc" not in (error_messages.sanitize_error_detail("token=abc") or "")
    assert error_messages.sanitize_error_detail("Traceback: boom") is None
    assert error_messages.sanitize_error_detail("/srv/app/config.toml") is None
    bounded = error_messages.sanitize_error_detail("x" * 3000, max_chars=100)
    assert bounded is not None
    assert len(bounded) == 100
    assert bounded.endswith("...")


def test_unquoted_credential_value_is_fully_redacted(monkeypatch):
    monkeypatch.setattr(error_messages, "has_translation", lambda _: False)

    message = error_messages.resolve_user_visible_error("password=demo,tail")

    assert message == "password=[redacted]"


@pytest.mark.parametrize(
    "message",
    [
        '{"api_key": "example-value"}',
        '{"authToken": "example-value"}',
        "Authorization: Basic example-value",
    ],
)
def test_provider_error_masks_structured_credentials(message):
    public = error_messages.exception_to_user_message(ProviderError(message))
    assert "example-value" not in public
    assert "[redacted]" in public


@pytest.mark.parametrize("separator", ["\r", "\u2028", "\u2029"])
def test_untyped_tool_errors_reject_multiline_text(separator):
    assert error_messages.tool_error_message(
        RuntimeError(f"Connection failed{separator}private diagnostic")
    ) == error_messages.t("tool_execution_failed")


def test_error_detail_distinguishes_filesystem_paths_from_urls():
    message = "Permission denied: '/mnt/example/config.json'"
    assert error_messages.sanitize_error_detail(message) is None
    assert error_messages.tool_error_message(
        PermissionError(message)
    ) == error_messages.t("tool_execution_failed")
    message = "Connection failed for https://example.test/mnt/example/config.json"
    assert error_messages.sanitize_error_detail(message) == message
    assert error_messages.tool_error_message(RuntimeError(message)) == message
