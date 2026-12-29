from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from app.llm.adapters.chat.openai_compatible_adapter import OpenAICompatibleAdapter
from app.llm.adapters.chat.zhipu_adapter import ZhipuAdapter
from app.llm.types import (
    ContentPart,
    ContentType,
    FinishReason,
    FunctionCall,
    FunctionDefinition,
    ImageContent,
    Message,
    MessageRole,
    ToolCall,
    ToolDefinition,
)


def build_model(provider="openai_compatible", model_id="compatible-model", **extra):
    return SimpleNamespace(
        provider=provider,
        model_id=model_id,
        api_key=extra.pop("api_key", "test-key"),
        base_url=extra.pop("base_url", "https://example.com/v1"),
        config=extra.pop("config", {}),
        default_params=extra.pop("default_params", {}),
        max_output_tokens=extra.pop("max_output_tokens", None),
        **extra,
    )


class FakeAsyncOpenAI:
    def __init__(self, response=None, error=None):
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=AsyncMock()))
        self.chat.completions.create.return_value = response
        if error:
            self.chat.completions.create.side_effect = error
        self.close = AsyncMock()


@pytest.mark.anyio
async def test_openrouter_stream_keeps_ordered_reasoning_details_for_same_model():
    reasoning = {"type": "reasoning.text", "index": 0, "text": "reasoning"}
    encrypted = {"type": "reasoning.encrypted", "index": 1, "data": "opaque"}

    async def stream():
        for content, details, finish in [
            (None, [reasoning], None),
            (None, [encrypted], None),
            ("Answer", [], "stop"),
        ]:
            delta = SimpleNamespace(content=content, reasoning_details=details)
            yield SimpleNamespace(
                choices=[SimpleNamespace(delta=delta, finish_reason=finish)]
            )

    model = build_model(
        provider="custom",
        model_id="vendor/model",
        base_url="https://openrouter.ai/api/v1",
        default_params={"reasoning_effort": "high"},
        id="config-1",
    )
    adapter = OpenAICompatibleAdapter(model, provider_hint="custom")
    client = FakeAsyncOpenAI(stream())
    with patch("openai.AsyncOpenAI", return_value=client):
        chunks = [
            chunk
            async for chunk in adapter.chat_stream(
                [Message(role=MessageRole.USER, content="Hello")]
            )
        ]

    assert client.chat.completions.create.await_args.kwargs["extra_body"] == {
        "reasoning": {"effort": "high"}
    }
    message = Message(
        role=MessageRole.ASSISTANT,
        content="Answer",
        provider_parts=chunks[-1].provider_parts,
    )
    assert adapter._convert_messages([message])[0]["reasoning_details"] == [
        reasoning,
        encrypted,
    ]
    other = OpenAICompatibleAdapter(
        build_model(base_url=model.base_url, id="config-2"), provider_hint="custom"
    )
    assert "reasoning_details" not in other._convert_messages([message])[0]


@pytest.mark.anyio
async def test_mistral_reasoning_chunks_are_separated_and_replayed():
    adapter = OpenAICompatibleAdapter(
        build_model(
            provider="mistral",
            model_id="mistral-large-4",
            default_params={"reasoning_effort": "none"},
        ),
        provider_hint="mistral",
    )

    async def stream():
        parts = [
            (
                [
                    {
                        "type": "thinking",
                        "thinking": [{"type": "text", "text": "Check "}],
                    }
                ],
                None,
            ),
            (
                [
                    {
                        "type": "thinking",
                        "thinking": [{"type": "text", "text": "this"}],
                        "signature": "signed",
                    }
                ],
                None,
            ),
            ([{"type": "text", "text": "Done."}], "stop"),
        ]
        for content, reason in parts:
            yield SimpleNamespace(
                choices=[
                    SimpleNamespace(
                        delta=SimpleNamespace(content=content), finish_reason=reason
                    )
                ]
            )

    client = FakeAsyncOpenAI(stream())
    with patch("openai.AsyncOpenAI", return_value=client):
        chunks = [
            chunk
            async for chunk in adapter.chat_stream(
                [Message(role=MessageRole.USER, content="Check")]
            )
        ]
    assert client.chat.completions.create.await_args.kwargs["reasoning_effort"] == "low"
    assert [chunk.delta.reasoning_content for chunk in chunks] == [
        "Check ",
        "this",
        None,
    ]
    assert chunks[-1].delta.content == "Done."
    assistant = Message(
        role=MessageRole.ASSISTANT,
        content="Done.",
        provider_parts=chunks[-1].provider_parts,
    )
    [history] = adapter._convert_messages([assistant])
    assert history["content"][0] == {
        "type": "thinking",
        "signature": "signed",
        "thinking": [
            {"type": "text", "text": "Check "},
            {"type": "text", "text": "this"},
        ],
    }


@pytest.mark.parametrize(
    ("provider", "model_id", "defaults", "expected_effort", "expected_extra"),
    [
        (
            "qwen",
            "qwen3.8-max",
            {
                "thinking": {"enabled": True, "budget_tokens": 2048},
                "enable_search": True,
            },
            None,
            {
                "enable_thinking": True,
                "thinking_budget": 2048,
                "preserve_thinking": True,
                "enable_search": True,
            },
        ),
        (
            "qwen",
            "qwen3.8-omni-flash",
            {
                "thinking": {"enabled": True, "budget_tokens": 1024},
                "reasoning_effort": "xhigh",
            },
            "xhigh",
            {"enable_thinking": True},
        ),
        (
            "siliconflow",
            "deepseek-ai/DeepSeek-V4-Pro",
            {"reasoning_effort": "max"},
            "max",
            None,
        ),
        (
            "siliconflow",
            "other-model",
            {"thinking": False, "reasoning_effort": "max"},
            None,
            {"enable_thinking": False},
        ),
        ("minimax", "MiniMax-M4", {"reasoning_effort": "xhigh"}, "xhigh", None),
        ("minimax", "MiniMax-M4", {"reasoning_effort": "none"}, None, None),
        (
            "minimax",
            "MiniMax-M4",
            {"thinking": False, "reasoning_effort": "xhigh"},
            None,
            None,
        ),
        (
            "minimax",
            "MiniMax-M4",
            {"thinking": {"type": "disabled"}, "reasoning_effort": "xhigh"},
            None,
            None,
        ),
        ("minimax", "DeepSeek-Flash", {"reasoning_effort": "none"}, "none", None),
        (
            "volcengine",
            "doubao-seed",
            {"thinking": False},
            None,
            {"thinking": {"type": "disabled"}},
        ),
        ("volcengine", "doubao-seed", {"reasoning_effort": "high"}, "high", None),
    ],
)
def test_native_compatible_thinking_contracts(
    provider, model_id, defaults, expected_effort, expected_extra
):
    adapter = OpenAICompatibleAdapter(
        build_model(provider, model_id, default_params=defaults), provider_hint=provider
    )
    body = adapter._build_request(
        [Message(role=MessageRole.USER, content="Hi")], None, stream=False
    )
    assert body.get("reasoning_effort") == expected_effort
    assert body["extra_body"] == expected_extra


@pytest.mark.anyio
async def test_chat_builds_zhipu_request_and_normalizes_tool_response():
    response = SimpleNamespace(
        id="response-1",
        choices=[
            SimpleNamespace(
                finish_reason="tool_calls",
                message=SimpleNamespace(
                    content=None,
                    reasoning_content="Need to search.",
                    model_extra=None,
                    tool_calls=[
                        SimpleNamespace(
                            id="call-1",
                            function=SimpleNamespace(
                                name="lookup", arguments='{"query":"docs"}'
                            ),
                        )
                    ],
                ),
            )
        ],
        usage=SimpleNamespace(prompt_tokens=3, completion_tokens=5, total_tokens=8),
    )
    client = FakeAsyncOpenAI(response)
    adapter = ZhipuAdapter(
        build_model(
            model_id="glm-5.4",
            default_params={
                "temperature": 0.2,
                "top_p": 0.7,
                "max_tokens": 128,
                "thinking": {"type": "enabled", "effort": "high"},
                "extra_body": {"provider": {"order": ["zhipu"]}, "model": "ignored"},
            },
        ),
    )
    tools = [
        ToolDefinition(
            function=FunctionDefinition(
                name="lookup", description="Search docs", parameters={"type": "object"}
            )
        )
    ]

    with patch("openai.AsyncOpenAI", return_value=client):
        result = await adapter.chat(
            [Message(role=MessageRole.USER, content="Find docs")],
            tools=tools,
            response_format={"type": "json_object"},
        )

    assert client.chat.completions.create.await_args.kwargs == {
        "model": "glm-5.4",
        "messages": [{"role": "user", "content": "Find docs"}],
        "temperature": 0.2,
        "top_p": 0.7,
        "max_tokens": 128,
        "tools": [
            {
                "type": "function",
                "function": {
                    "name": "lookup",
                    "description": "Search docs",
                    "parameters": {"type": "object"},
                },
            }
        ],
        "reasoning_effort": "high",
        "response_format": {"type": "json_object"},
        "extra_body": {
            "provider": {"order": ["zhipu"]},
            "thinking": {"type": "enabled"},
        },
    }
    assert result.id == "response-1"
    assert result.reasoning_content == "Need to search."
    assert result.finish_reason is FinishReason.TOOL_CALLS
    assert result.tool_calls[0].function.arguments == '{"query":"docs"}'
    assert result.usage.total_tokens == 8
    client.close.assert_awaited_once()


def test_converts_deepseek_multimodal_history_and_tool_results():
    adapter = OpenAICompatibleAdapter(build_model(model_id="deepseek-chat"))

    result = adapter._convert_messages(
        [
            Message(
                role=MessageRole.USER,
                content=[
                    ContentPart(type=ContentType.TEXT, text="Look"),
                    ContentPart(
                        type=ContentType.IMAGE,
                        image=ImageContent(base64="YWJj", format="jpeg"),
                    ),
                ],
            ),
            Message(
                role=MessageRole.ASSISTANT,
                content=None,
                reasoning_content="Need a tool",
                tool_calls=[
                    ToolCall(
                        id="call-1",
                        function=FunctionCall(name="lookup", arguments="{}"),
                    )
                ],
            ),
            Message(role=MessageRole.TOOL, content="Found", tool_call_id="call-1"),
        ]
    )

    assert result == [
        {
            "role": "user",
            "content": [
                {"type": "text", "text": "Look"},
                {
                    "type": "image_url",
                    "image_url": {"url": "data:image/jpeg;base64,YWJj"},
                },
            ],
        },
        {
            "role": "assistant",
            "content": "",
            "reasoning_content": "Need a tool",
            "tool_calls": [
                {
                    "id": "call-1",
                    "type": "function",
                    "function": {"name": "lookup", "arguments": "{}"},
                }
            ],
        },
        {"role": "tool", "content": "Found", "tool_call_id": "call-1"},
    ]


@pytest.mark.anyio
async def test_chat_stream_normalizes_activity_reasoning_and_tool_calls():
    async def stream():
        yield SimpleNamespace(choices=[])
        yield SimpleNamespace(
            choices=[
                SimpleNamespace(
                    delta=SimpleNamespace(
                        content=None,
                        reasoning_content="Thinking",
                        model_extra=None,
                        tool_calls=None,
                    ),
                    finish_reason=None,
                )
            ]
        )
        yield SimpleNamespace(
            choices=[
                SimpleNamespace(
                    delta=SimpleNamespace(
                        content=None,
                        model_extra=None,
                        tool_calls=[
                            SimpleNamespace(
                                index=0,
                                id="call-1",
                                type="function",
                                function=SimpleNamespace(
                                    name="look", arguments='{"query":'
                                ),
                            )
                        ],
                    ),
                    finish_reason=None,
                )
            ]
        )
        yield SimpleNamespace(
            choices=[
                SimpleNamespace(
                    delta=SimpleNamespace(
                        content="Answer",
                        model_extra=None,
                        tool_calls=[
                            SimpleNamespace(
                                index=0,
                                id=None,
                                type=None,
                                function=SimpleNamespace(
                                    name="up", arguments='"docs"}'
                                ),
                            )
                        ],
                    ),
                    finish_reason="tool_calls",
                )
            ]
        )

    client = FakeAsyncOpenAI(stream())
    adapter = ZhipuAdapter(
        build_model(
            model_id="glm-5.4",
            default_params={"thinking": {"enabled": True, "effort": "low"}},
        ),
    )

    with patch("openai.AsyncOpenAI", return_value=client):
        chunks = [
            chunk
            async for chunk in adapter.chat_stream(
                [Message(role=MessageRole.USER, content="Hi")]
            )
        ]

    request = client.chat.completions.create.await_args.kwargs
    assert request["stream"] is True
    assert request["extra_body"]["thinking"] == {"type": "enabled"}
    assert request["reasoning_effort"] == "low"
    assert [chunk.delta.stream_activity for chunk in chunks] == [
        True,
        False,
        True,
        False,
    ]
    assert chunks[1].delta.reasoning_content == "Thinking"
    assert chunks[3].delta.content == "Answer"
    assert chunks[3].finish_reason is FinishReason.TOOL_CALLS
    assert chunks[3].delta.tool_calls[0].function.name == "lookup"
    assert chunks[3].delta.tool_calls[0].function.arguments == '{"query":"docs"}'
    assert len({chunk.id for chunk in chunks}) == 1
    client.close.assert_awaited_once()


@pytest.mark.anyio
async def test_chat_stream_tolerates_incomplete_terminal_usage():
    async def stream():
        yield SimpleNamespace(
            choices=[],
            usage=SimpleNamespace(
                prompt_tokens=None,
                completion_tokens=None,
                total_tokens=None,
            ),
        )

    client = FakeAsyncOpenAI(stream())
    with patch("openai.AsyncOpenAI", return_value=client):
        chunks = [
            chunk
            async for chunk in OpenAICompatibleAdapter(build_model()).chat_stream(
                [Message(role=MessageRole.USER, content="Hi")]
            )
        ]

    assert chunks[-1].usage.model_dump() == {
        "prompt_tokens": 0,
        "completion_tokens": 0,
        "total_tokens": 0,
        "cache_read_tokens": 0,
        "cache_creation_tokens": 0,
        "total_input_tokens": 0,
    }
    client.close.assert_awaited_once()


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("provider_reason", "expected"),
    [
        ("stop", FinishReason.STOP),
        ("length", FinishReason.LENGTH),
        ("content_filter", FinishReason.CONTENT_FILTER),
        ("unknown", FinishReason.STOP),
    ],
)
async def test_chat_maps_finish_reason_without_usage(provider_reason, expected):
    response = SimpleNamespace(
        id="response-1",
        choices=[
            SimpleNamespace(
                finish_reason=provider_reason,
                message=SimpleNamespace(
                    content="done", tool_calls=None, model_extra=None
                ),
            )
        ],
        usage=None,
    )
    client = FakeAsyncOpenAI(response)

    with patch("openai.AsyncOpenAI", return_value=client):
        result = await OpenAICompatibleAdapter(build_model()).chat(
            [Message(role=MessageRole.USER, content="Hi")]
        )

    assert result.finish_reason is expected
    assert result.usage.total_tokens == 0
    client.close.assert_awaited_once()


@pytest.mark.anyio
async def test_chat_stream_captures_usage_on_choice_finish_chunk():
    async def stream():
        yield SimpleNamespace(
            choices=[
                SimpleNamespace(
                    delta=SimpleNamespace(
                        content="ok", tool_calls=None, model_extra=None
                    ),
                    finish_reason="stop",
                )
            ],
            usage=SimpleNamespace(
                prompt_tokens=1102,
                completion_tokens=16,
                total_tokens=1118,
                prompt_tokens_details=SimpleNamespace(cached_tokens=1024),
            ),
        )

    client = FakeAsyncOpenAI(stream())
    with patch("openai.AsyncOpenAI", return_value=client):
        chunks = [
            chunk
            async for chunk in OpenAICompatibleAdapter(build_model()).chat_stream(
                [Message(role=MessageRole.USER, content="Hi")]
            )
        ]

    assert len(chunks) == 1
    assert chunks[0].usage is not None
    assert chunks[0].usage.cache_read_tokens == 1024
    assert chunks[0].usage.prompt_tokens == 1102
    client.close.assert_awaited_once()


@pytest.mark.anyio
async def test_chat_closes_client_when_request_fails():
    client = FakeAsyncOpenAI(error=RuntimeError("provider unavailable"))

    with (
        patch("openai.AsyncOpenAI", return_value=client),
        pytest.raises(RuntimeError, match="provider unavailable"),
    ):
        await OpenAICompatibleAdapter(build_model()).chat(
            [Message(role=MessageRole.USER, content="Hi")]
        )

    client.close.assert_awaited_once()
