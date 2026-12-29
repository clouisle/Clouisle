from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.llm.adapters.chat.mistral_content import (
    append_mistral_chunks,
    split_mistral_content,
)
from app.llm.adapters.chat.openai_responses_adapter import OpenAIResponsesAdapter
from app.llm.adapters.chat.zhipu_adapter import ZhipuAdapter
from app.llm.errors import InvalidRequestError
from app.llm.types import (
    ContentPart,
    ContentType,
    FileContent,
    FinishReason,
    FunctionCall,
    FunctionDefinition,
    Message,
    MessageRole,
    ToolCall,
    ToolDefinition,
    VideoContent,
)


def _model_config(
    *,
    provider: str,
    model_id: str,
    base_url: str | None = None,
    config: dict | None = None,
    max_tokens: int | None = None,
    thinking: object = None,
    reasoning_effort: str | None = None,
):
    return SimpleNamespace(
        id="cfg-1",
        provider=provider,
        model_id=model_id,
        api_key="fake-key",
        base_url=base_url,
        config=config or {},
        default_params={
            **({"max_tokens": max_tokens} if max_tokens is not None else {}),
            **({"thinking": thinking} if thinking is not None else {}),
            **(
                {"reasoning_effort": reasoning_effort}
                if reasoning_effort is not None
                else {}
            ),
        },
        max_tokens=max_tokens,
        temperature=None,
        top_p=None,
        presence_penalty=None,
        frequency_penalty=None,
        thinking=thinking,
        reasoning_effort=reasoning_effort,
        extra_body={},
    )


def test_mistral_split_and_append_chunks():
    assert split_mistral_content("hello") == ("hello", None)
    assert split_mistral_content(None) == (None, None)
    assert split_mistral_content(
        [
            "ignore",
            {"type": "text", "text": "Answer "},
            {
                "type": "thinking",
                "thinking": [
                    "bad",
                    {"type": "text", "text": "Step 1"},
                    {"type": "other", "text": "skip"},
                ],
            },
            {"type": "text", "text": "done"},
        ]
    ) == ("Answer done", "Step 1")
    assert split_mistral_content([{"type": "unknown"}]) == (None, None)

    chunks: list[dict] = []
    append_mistral_chunks(chunks, None)
    append_mistral_chunks(chunks, "Hi ")
    append_mistral_chunks(chunks, "there")
    append_mistral_chunks(
        chunks,
        [
            "skip",
            {"type": "ignored"},
            {"type": "thinking", "thinking": [{"type": "text", "text": "a"}]},
            {
                "type": "thinking",
                "thinking": [{"type": "text", "text": "b"}],
                "signature": "sig",
            },
            {"type": "thinking", "thinking": [{"type": "text", "text": "c"}]},
        ],
    )
    assert chunks[0] == {"type": "text", "text": "Hi there"}
    assert chunks[1]["signature"] == "sig"
    assert len(chunks[1]["thinking"]) == 2
    assert chunks[2]["thinking"] == [{"type": "text", "text": "c"}]


def test_zhipu_adapter_thinking_effort_and_media_branches():
    adapter_bool = ZhipuAdapter(
        _model_config(
            provider="zhipu",
            model_id="glm-5.4",
            config={"thinking": True, "reasoning_effort": "high"},
        )
    )
    assert adapter_bool.thinking_enabled is True
    assert adapter_bool._thinking_payload() == {"type": "enabled"}
    opts = adapter_bool._provider_request_options(
        stream=True,
        tools=[{"type": "function"}],
    )
    assert opts["thinking"] == {"type": "enabled"}
    assert opts["reasoning_effort"] == "high"
    assert opts["tool_stream"] is True

    adapter_dict = ZhipuAdapter(
        _model_config(
            provider="zhipu",
            model_id="glm-5.2",
            config={"thinking": {"enabled": False, "clear_thinking": True}},
        )
    )
    assert adapter_dict.thinking_enabled is False
    assert adapter_dict._thinking_payload() == {
        "type": "disabled",
        "clear_thinking": True,
    }
    opts_legacy = adapter_dict._provider_request_options(
        stream=False,
        tools=None,
        thinking={"enabled": True, "effort": "medium"},
    )
    assert opts_legacy["reasoning_effort"] == "high"

    adapter_plain = ZhipuAdapter(_model_config(provider="zhipu", model_id="glm-4-air"))
    assert adapter_plain.thinking_enabled is False
    body = adapter_plain.get_passthrough_body()
    assert "thinking" not in body and "reasoning_effort" not in body

    with pytest.raises(InvalidRequestError, match="Video input is unsupported"):
        adapter_plain._format_video_part(VideoContent(url="https://example.com/v.mp4"))
    with pytest.raises(InvalidRequestError, match="File input is unsupported"):
        adapter_plain._format_file_part(
            FileContent(url="https://example.com/a.pdf", mime_type="application/pdf")
        )

    assert adapter_plain._format_file_part(
        FileContent(extracted_text="plain text", mime_type="text/plain")
    ) == {"type": "text", "text": "plain text"}

    assert adapter_bool._format_video_part(
        VideoContent(url="https://example.com/v.mp4")
    ) == {"type": "video_url", "video_url": {"url": "https://example.com/v.mp4"}}
    with pytest.raises(InvalidRequestError, match="requires a video URL"):
        adapter_bool._format_video_part(None)

    assert (
        adapter_bool._format_file_part(
            FileContent(
                base64="YWJj",
                mime_type="application/pdf",
                filename="doc.pdf",
            )
        )["file"]["filename"]
        == "doc.pdf"
    )
    assert (
        adapter_bool._format_file_part(
            FileContent(url="https://example.com/a.pdf", mime_type="application/pdf")
        )["file"]["file_url"]
        == "https://example.com/a.pdf"
    )
    with pytest.raises(InvalidRequestError, match="file data or a URL"):
        adapter_bool._format_file_part(FileContent(mime_type="application/pdf"))
    with pytest.raises(InvalidRequestError, match="requires a file payload"):
        adapter_bool._format_file_part(None)

    converted = adapter_bool._convert_messages(
        [
            Message(
                role=MessageRole.ASSISTANT,
                content="hi",
                reasoning_content="thought",
            )
        ]
    )
    assert converted[0]["reasoning_content"] == "thought"


@pytest.mark.anyio
async def test_openai_responses_adapter_branches():
    adapter = OpenAIResponsesAdapter(
        _model_config(
            provider="openai_responses",
            model_id="gpt-5",
            base_url="https://api.openai.com/v1",
            max_tokens=512,
            config={
                "thinking": {"enabled": True},
                "extra_body": {
                    "include": ["file_search_call.results"],
                    "reasoning": {"effort": "medium"},
                },
            },
        )
    )

    # _file_input branches
    with pytest.raises(InvalidRequestError):
        adapter._file_input(ContentPart(type=ContentType.FILE, file=None))
    assert adapter._file_input(
        ContentPart(
            type=ContentType.FILE,
            file=FileContent(extracted_text="hello", mime_type="text/plain"),
        )
    ) == {"type": "input_text", "text": "hello"}
    pdf_part = adapter._file_input(
        ContentPart(
            type=ContentType.FILE,
            file=FileContent(
                base64="JVBERg==",
                mime_type="application/pdf",
                filename="r.pdf",
            ),
        )
    )
    assert pdf_part["type"] == "input_file" and pdf_part["filename"] == "r.pdf"
    with pytest.raises(InvalidRequestError):
        adapter._file_input(
            ContentPart(
                type=ContentType.FILE,
                file=FileContent(url="https://x/y.pdf", mime_type="application/pdf"),
            )
        )

    # Missing tool_call_id error
    with pytest.raises(InvalidRequestError):
        adapter._response_input([Message(role=MessageRole.TOOL, content="out")])

    # Orphan replay falls back to normalized message
    orphan = Message(
        role=MessageRole.ASSISTANT,
        content="ok",
        tool_calls=[
            ToolCall(
                id="c2",
                function=FunctionCall(name="fn", arguments="{}"),
            )
        ],
        provider_parts=[
            {
                "type": "responses_output",
                "scope": adapter._replay_scope,
                "item": {
                    "type": "function_call",
                    "call_id": "c1",
                    "name": "fn",
                    "arguments": "{}",
                },
            }
        ],
    )
    assert adapter._replay(orphan) == []

    # _response_params covers tools, function tool_choice, json_schema
    params = adapter._response_params(
        [
            Message(role=MessageRole.USER, content="hi"),
            Message(role=MessageRole.TOOL, tool_call_id="c1", content="done"),
        ],
        [
            ToolDefinition(
                function=FunctionDefinition(
                    name="lookup",
                    description="Lookup",
                    parameters={"type": "object"},
                )
            )
        ],
        {
            "tool_choice": {"type": "function", "function": {"name": "lookup"}},
            "response_format": {
                "type": "json_schema",
                "json_schema": {"name": "ans", "schema": {"type": "object"}},
            },
        },
    )
    assert params["max_output_tokens"] == 512
    assert params["tool_choice"] == {"type": "function", "name": "lookup"}
    assert params["text"]["format"]["type"] == "json_schema"
    assert params["include"] == [
        "file_search_call.results",
        "reasoning.encrypted_content",
    ]
    assert params["reasoning"] == {"effort": "medium", "summary": "auto"}

    # _function_call validation
    with pytest.raises(InvalidRequestError):
        adapter._function_call({"call_id": None, "name": "fn"})

    # _result: refusal, incomplete, failed
    refusal = adapter._result(
        {
            "id": "r1",
            "status": "completed",
            "output": [
                {
                    "type": "message",
                    "content": [{"type": "refusal", "refusal": "nope"}],
                }
            ],
            "usage": None,
        }
    )
    assert refusal["finish_reason"] == FinishReason.CONTENT_FILTER
    incomplete = adapter._result(
        {
            "id": "r2",
            "status": "incomplete",
            "incomplete_details": {"reason": "max_output_tokens"},
            "output": [],
        }
    )
    assert incomplete["finish_reason"] == FinishReason.LENGTH
    failed = adapter._result(
        {"id": "r3", "status": "failed", "error": {"code": "boom"}, "output": []}
    )
    assert failed["finish_reason"] == FinishReason.ERROR

    # chat_stream: error event, tool_call_delta, incomplete stream fallback
    async def _gen_err():
        yield SimpleNamespace(type="error", code="rate_limit")

    async def _gen_incomplete():
        yield SimpleNamespace(
            type="response.created", response=SimpleNamespace(id="id1")
        )
        yield SimpleNamespace(
            type="response.output_item.added",
            item=SimpleNamespace(
                type="function_call", call_id="c1", name="fn", arguments="{}"
            ),
        )
        yield SimpleNamespace(type="response.function_call_arguments.delta")

    for stream_fn, expected_raw in [
        (_gen_err, "rate_limit"),
        (_gen_incomplete, "incomplete_stream"),
    ]:
        client = SimpleNamespace(
            responses=SimpleNamespace(create=AsyncMock(return_value=stream_fn())),
            close=AsyncMock(),
        )
        adapter._client = AsyncMock(return_value=client)  # type: ignore[method-assign]
        chunks = [
            chunk
            async for chunk in adapter.chat_stream(
                [Message(role=MessageRole.USER, content="hi")]
            )
        ]
        assert chunks[-1].finish_reason == FinishReason.ERROR
        assert chunks[-1].stop_details.raw == expected_raw
        client.close.assert_awaited_once()
