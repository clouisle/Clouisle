from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.llm.adapters.chat.anthropic_adapter import AnthropicAdapter
from app.llm.adapters.chat.gemini_adapter import GeminiAdapter
from app.llm.adapters.chat.openai_responses_adapter import OpenAIResponsesAdapter
from app.llm.adapters.chat.xai_adapter import (
    XAIAdapter,
    XAIResponsesAdapter,
    create_xai_chat_adapter,
)
from app.llm.errors import InvalidRequestError
from app.llm.types import (
    ContentPart,
    ContentType,
    FileContent,
    FinishReason,
    Message,
    MessageRole,
)


def model(name, params=None, url=None, identity="a"):
    return SimpleNamespace(
        model_id=name,
        id=identity,
        provider="test",
        base_url=url,
        api_key="test",
        config={},
        default_params=params or {},
        max_output_tokens=None,
    )


@pytest.mark.parametrize(
    ("name", "params", "url", "cls"),
    [
        ("grok-4.7", {}, None, XAIResponsesAdapter),
        ("grok-4.3", {}, "https://api.x.ai/v1", XAIResponsesAdapter),
        ("grok-4.7", {}, "https://proxy.example/v1", XAIAdapter),
        ("grok-4.7", {"chat_api": "chat_completions"}, None, XAIAdapter),
        (
            "grok-old",
            {"chat_api": "responses"},
            "https://proxy.example",
            XAIResponsesAdapter,
        ),
    ],
)
def test_xai_factory(name, params, url, cls):
    assert type(create_xai_chat_adapter(model(name, params, url))) is cls


@pytest.mark.parametrize(
    ("name", "effort", "thinking", "expected"),
    [
        ("grok-4.3", "high", None, "medium"),
        ("grok-4.3", "high", False, "none"),
        ("grok-4.7", "high", False, "low"),
        ("grok-4.7", "none", None, "low"),
        ("grok-4.5", "max", None, "high"),
        ("grok-4.7", "max", None, "xhigh"),
        ("grok-4.7", None, True, "medium"),
        ("grok-4.5", None, {"type": "enabled"}, "medium"),
    ],
)
def test_xai_reasoning(name, effort, thinking, expected):
    adapter = XAIResponsesAdapter(model(name))
    args = {"reasoning_effort": effort}
    if thinking is not None:
        args["thinking"] = thinking
    assert adapter._response_reasoning(args) == {"effort": expected}


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("events", "finish", "raw"),
    [
        ([], FinishReason.ERROR, "incomplete_stream"),
        ([("error", {"code": "server_error"})], FinishReason.ERROR, "server_error"),
        (
            [
                (
                    "response.failed",
                    {"status": "failed", "error": {"code": "server_error"}},
                )
            ],
            FinishReason.ERROR,
            "server_error",
        ),
        (
            [
                (
                    "response.incomplete",
                    {
                        "status": "incomplete",
                        "incomplete_details": {"reason": "max_output_tokens"},
                    },
                )
            ],
            FinishReason.LENGTH,
            "max_output_tokens",
        ),
        (
            [
                (
                    "response.incomplete",
                    {
                        "status": "incomplete",
                        "incomplete_details": {"reason": "content_filter"},
                    },
                )
            ],
            FinishReason.CONTENT_FILTER,
            "content_filter",
        ),
    ],
)
async def test_responses_terminal_stream(monkeypatch, events, finish, raw):
    async def stream():
        yield SimpleNamespace(
            type="response.created", response=SimpleNamespace(id="r1")
        )
        yield SimpleNamespace(type="response.output_text.delta", delta="partial")
        yield SimpleNamespace(type="response.function_call_arguments.delta", delta="{")
        for kind, response in events:
            if kind == "error":
                yield SimpleNamespace(type=kind, **response)
            else:
                yield SimpleNamespace(type=kind, response=response)

    adapter = OpenAIResponsesAdapter(model("gpt-test"))
    client = SimpleNamespace(
        responses=SimpleNamespace(create=AsyncMock(return_value=stream())),
        close=AsyncMock(),
    )
    monkeypatch.setattr(adapter, "_client", AsyncMock(return_value=client))
    chunks = [
        chunk
        async for chunk in adapter.chat_stream(
            [Message(role=MessageRole.USER, content="hi")]
        )
    ]
    assert any(chunk.delta.content == "partial" for chunk in chunks)
    assert chunks[-1].finish_reason == finish
    assert chunks[-1].stop_details.raw == raw
    client.close.assert_awaited_once()


def test_responses_pdf_and_scope():
    adapter = OpenAIResponsesAdapter(model("gpt-test"))
    pdf = ContentPart(
        type=ContentType.FILE,
        file=FileContent(mime_type="application/pdf", base64="YWJj"),
    )
    assert adapter._file_input(pdf)["file_data"] == "data:application/pdf;base64,YWJj"
    text = ContentPart(
        type=ContentType.FILE,
        file=FileContent(mime_type="text/plain", extracted_text="hello"),
    )
    assert adapter._file_input(text) == {"type": "input_text", "text": "hello"}
    bad = ContentPart(
        type=ContentType.FILE,
        file=FileContent(mime_type="application/pdf", url="https://example.org/a.pdf"),
    )
    with pytest.raises(InvalidRequestError):
        adapter._file_input(bad)
    result = adapter._result(
        {
            "status": "completed",
            "output": [
                {
                    "type": "reasoning",
                    "id": "rs",
                    "summary": [],
                    "encrypted_content": "opaque",
                }
            ],
        }
    )
    message = Message(
        role=MessageRole.ASSISTANT, provider_parts=result["provider_parts"]
    )
    assert adapter._response_input([message])[0]["encrypted_content"] == "opaque"
    other = OpenAIResponsesAdapter(model("gpt-test", identity="b"))
    assert other._response_input([message]) == [{"role": "assistant", "content": ""}]


@pytest.mark.parametrize(
    ("name", "expected_top_p"),
    [("claude-haiku-4-5", 0.95), ("claude-sonnet-4-6", None)],
)
def test_anthropic_legacy_thinking_top_p_only_before_4_6(name, expected_top_p):
    adapter = AnthropicAdapter(
        model(
            name,
            {
                "anthropic_version": "2023-06-01",
                "top_p": 0.8,
                "thinking": {"enabled": True, "budget_tokens": 2048},
            },
        )
    )
    params = adapter._request_params(
        [Message(role=MessageRole.USER, content="Hi")], None, {}
    )
    assert params["thinking"] == {"type": "enabled", "budget_tokens": 2048}
    assert params.get("top_p") == expected_top_p


@pytest.mark.parametrize(
    ("name", "thinking", "expected"),
    [
        ("claude-opus-5-5", False, ({"type": "adaptive", "display": "omitted"}, "low")),
        ("claude-sonnet-5-5", False, ({"type": "between_tools"}, None)),
        ("claude-opus-4-6", False, ({"type": "disabled"}, None)),
    ],
)
def test_claude_disabled_modes(name, thinking, expected):
    assert (
        AnthropicAdapter(model(name))._thinking_request_config(
            {"thinking": thinking}, 8192
        )
        == expected
    )


def test_claude_legacy_saved_budget_and_explicit_rejection():
    adapter = AnthropicAdapter(
        model(
            "claude-opus-5-5", {"thinking": {"type": "enabled", "budget_tokens": 2048}}
        )
    )
    assert adapter._thinking_request_config({}, 8192) == ({"type": "adaptive"}, None)
    with pytest.raises(InvalidRequestError):
        adapter._thinking_request_config(
            {"thinking": {"type": "enabled", "budget_tokens": 2048}}, 8192
        )


@pytest.mark.parametrize(
    ("name", "thinking", "expected"),
    [
        (
            "gemini-3-pro-preview",
            False,
            {"include_thoughts": False, "thinking_level": "LOW"},
        ),
        (
            "gemini-3.1-flash-lite",
            False,
            {"include_thoughts": False, "thinking_level": "MINIMAL"},
        ),
        ("gemini-2.5-pro", False, {"thinking_budget": 128}),
        ("gemini-2.5-flash", False, {"thinking_budget": 0}),
        (
            "gemini-3-pro-preview",
            {"level": "high"},
            {"include_thoughts": True, "thinking_level": "HIGH"},
        ),
    ],
)
def test_gemini_thinking_modes(name, thinking, expected):
    assert (
        GeminiAdapter(model(name))._thinking_config({"thinking": thinking}) == expected
    )
