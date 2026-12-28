from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import pytest

from app.llm.adapters.chat.anthropic_adapter import AnthropicAdapter
from app.llm.errors import InvalidRequestError
from app.llm.types import (
    ContentPart,
    ContentType,
    FileContent,
    FinishReason,
    FunctionCall,
    FunctionDefinition,
    ImageContent,
    Message,
    MessageRole,
    StopReason,
    ToolCall,
    ToolDefinition,
)


def build_adapter(**default_params):
    model = SimpleNamespace(
        provider="anthropic",
        model_id="claude-test",
        api_key="test-key",
        base_url="https://example.com",
        config={},
        default_params=default_params,
        max_output_tokens=None,
    )
    return AnthropicAdapter(model)


def build_client(*, response=None, stream=None):
    return SimpleNamespace(
        messages=SimpleNamespace(
            create=AsyncMock(return_value=response),
            stream=lambda **kwargs: stream,
        ),
        close=AsyncMock(),
    )


class AsyncStream:
    def __init__(self, events, error=None):
        self.events = list(events)
        self.error = error

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, traceback):
        return False

    def __aiter__(self):
        return self

    async def __anext__(self):
        if self.events:
            return self.events.pop(0)
        if self.error:
            error, self.error = self.error, None
            raise error
        raise StopAsyncIteration


@pytest.mark.anyio
async def test_chat_builds_request_and_normalizes_mixed_response():
    response = SimpleNamespace(
        id="message-1",
        stop_reason="tool_use",
        content=[
            SimpleNamespace(type="thinking", thinking="considering "),
            SimpleNamespace(type="text", text="answer "),
            SimpleNamespace(
                type="tool_use", id="call-1", name="lookup", input={"q": "docs"}
            ),
        ],
        usage=SimpleNamespace(
            input_tokens=9,
            output_tokens=4,
            cache_read_input_tokens=6,
            cache_creation_input_tokens=3,
        ),
    )
    client = build_client(response=response)
    adapter = build_adapter(
        temperature=0.2,
        top_p=0.8,
        max_tokens=4096,
        thinking={"enabled": True, "budget_tokens": 2048},
    )
    tools = [
        ToolDefinition(
            function=FunctionDefinition(
                name="lookup", description="Search docs", parameters={"type": "object"}
            )
        )
    ]

    with patch("anthropic.AsyncAnthropic", return_value=client):
        result = await adapter.chat(
            [
                Message(role=MessageRole.SYSTEM, content="Be concise"),
                Message(role=MessageRole.USER, content="Find docs"),
            ],
            tools=tools,
        )

    assert client.messages.create.await_args.kwargs == {
        "model": "claude-test",
        "messages": [{"role": "user", "content": "Find docs"}],
        "max_tokens": 4096,
        "system": "Be concise",
        "tools": [
            {
                "name": "lookup",
                "description": "Search docs",
                "input_schema": {"type": "object"},
            }
        ],
        "thinking": {"type": "enabled", "budget_tokens": 2048},
        "extra_body": None,
    }
    assert result.id == "message-1"
    assert result.content == "answer"
    assert result.reasoning_content == "considering"
    assert result.finish_reason is FinishReason.TOOL_CALLS
    assert result.tool_calls[0].function.arguments == '{"q": "docs"}'
    assert result.usage.model_dump() == {
        "prompt_tokens": 9,
        "completion_tokens": 4,
        "total_tokens": 22,
        "cache_read_tokens": 6,
        "cache_creation_tokens": 3,
        "total_input_tokens": 18,
    }
    client.close.assert_awaited_once()


@pytest.mark.anyio
async def test_chat_sends_output_config_with_thinking():
    response = SimpleNamespace(
        id="message-1",
        stop_reason="end_turn",
        content=[SimpleNamespace(type="text", text='{"ok":true}')],
        usage=None,
    )
    client = build_client(response=response)
    schema = {"type": "object", "properties": {"ok": {"type": "boolean"}}}
    original_schema = {"type": "object", "properties": {"ok": {"type": "boolean"}}}

    with patch("anthropic.AsyncAnthropic", return_value=client):
        result = await build_adapter(thinking=True).chat(
            [Message(role=MessageRole.USER, content="Reply as JSON")],
            response_format={"type": "json_schema", "json_schema": {"schema": schema}},
        )

    request = client.messages.create.await_args.kwargs
    assert request["output_config"] == {
        "format": {
            "type": "json_schema",
            "schema": {**schema, "additionalProperties": False},
        }
    }
    assert request["thinking"] == {"type": "enabled", "budget_tokens": 2048}
    assert schema == original_schema
    assert result.finish_reason is FinishReason.STOP
    assert result.usage.total_tokens == 0
    client.close.assert_awaited_once()


@pytest.mark.anyio
async def test_chat_closes_client_when_provider_fails():
    client = build_client()
    client.messages.create.side_effect = RuntimeError("provider failed")

    with (
        patch("anthropic.AsyncAnthropic", return_value=client),
        pytest.raises(RuntimeError, match="provider failed"),
    ):
        await build_adapter().chat([Message(role=MessageRole.USER, content="Hi")])

    client.close.assert_awaited_once()


@pytest.mark.anyio
async def test_chat_stream_normalizes_text_thinking_tool_and_finish_reason():
    events = [
        SimpleNamespace(
            type="content_block_start",
            content_block=SimpleNamespace(type="thinking", thinking="", signature=""),
        ),
        SimpleNamespace(
            type="content_block_delta",
            delta=SimpleNamespace(type="thinking_delta", thinking="reasoning"),
        ),
        SimpleNamespace(
            type="content_block_delta",
            delta=SimpleNamespace(type="signature_delta", signature="sig-1"),
        ),
        SimpleNamespace(type="content_block_stop"),
        SimpleNamespace(
            type="content_block_start",
            content_block=SimpleNamespace(type="text", text=""),
        ),
        SimpleNamespace(
            type="content_block_delta",
            delta=SimpleNamespace(type="text_delta", text="answer"),
        ),
        SimpleNamespace(type="content_block_stop"),
        SimpleNamespace(
            type="content_block_start",
            content_block=SimpleNamespace(type="tool_use", id="call-1", name="lookup"),
        ),
        SimpleNamespace(
            type="content_block_delta",
            delta=SimpleNamespace(type="input_json_delta", partial_json='{"q":'),
        ),
        SimpleNamespace(
            type="content_block_delta",
            delta=SimpleNamespace(type="input_json_delta", partial_json='"docs"}'),
        ),
        SimpleNamespace(type="content_block_stop"),
        SimpleNamespace(
            type="message_delta", delta=SimpleNamespace(stop_reason="tool_use")
        ),
        SimpleNamespace(type="message_stop"),
    ]
    stream = AsyncStream(events)
    client = build_client(stream=stream)

    with patch("anthropic.AsyncAnthropic", return_value=client):
        chunks = [
            chunk
            async for chunk in build_adapter().chat_stream(
                [Message(role=MessageRole.USER, content="Hi")]
            )
        ]

    assert chunks[0].delta.reasoning_content == "reasoning"
    assert chunks[1].delta.content == "answer"
    assert chunks[2].delta.stream_activity is True
    assert chunks[3].delta.stream_activity is True
    assert chunks[4].delta.stream_activity is True
    assert chunks[-1].finish_reason is FinishReason.TOOL_CALLS
    assert chunks[-1].delta.tool_calls[0].id == "call-1"
    assert chunks[-1].delta.tool_calls[0].function.name == "lookup"
    assert chunks[-1].delta.tool_calls[0].function.arguments == '{"q":"docs"}'
    assert chunks[-1].provider_parts == [
        {"type": "thinking", "thinking": "reasoning", "signature": "sig-1"},
        {"type": "text", "text": "answer"},
        {
            "type": "tool_use",
            "id": "call-1",
            "name": "lookup",
            "input": {"q": "docs"},
        },
    ]
    assert len({chunk.id for chunk in chunks}) == 1
    client.close.assert_awaited_once()


@pytest.mark.anyio
async def test_chat_stream_closes_client_when_iteration_fails():
    stream = AsyncStream([], error=RuntimeError("stream failed"))
    client = build_client(stream=stream)

    with (
        patch("anthropic.AsyncAnthropic", return_value=client),
        pytest.raises(RuntimeError, match="stream failed"),
    ):
        async for _ in build_adapter().chat_stream(
            [Message(role=MessageRole.USER, content="Hi")]
        ):
            pass

    client.close.assert_awaited_once()


@pytest.mark.anyio
async def test_chat_stream_captures_usage_from_message_delta():
    events = [
        SimpleNamespace(
            type="content_block_start",
            content_block=SimpleNamespace(type="text", text=""),
        ),
        SimpleNamespace(
            type="content_block_delta",
            delta=SimpleNamespace(type="text_delta", text="answer"),
        ),
        SimpleNamespace(type="content_block_stop"),
        SimpleNamespace(
            type="message_delta",
            delta=SimpleNamespace(stop_reason="end_turn"),
            usage=SimpleNamespace(
                input_tokens=9,
                output_tokens=4,
                cache_read_input_tokens=6,
                cache_creation_input_tokens=3,
            ),
        ),
        SimpleNamespace(type="message_stop"),
    ]
    stream = AsyncStream(events)
    client = build_client(stream=stream)

    with patch("anthropic.AsyncAnthropic", return_value=client):
        chunks = [
            chunk
            async for chunk in build_adapter().chat_stream(
                [Message(role=MessageRole.USER, content="Hi")]
            )
        ]

    assert chunks[-1].finish_reason is FinishReason.STOP
    assert chunks[-1].usage.model_dump() == {
        "prompt_tokens": 9,
        "completion_tokens": 4,
        "total_tokens": 22,
        "cache_read_tokens": 6,
        "cache_creation_tokens": 3,
        "total_input_tokens": 18,
    }
    client.close.assert_awaited_once()


@pytest.mark.anyio
async def test_chat_stream_captures_usage_from_message_start_and_delta():
    events = [
        SimpleNamespace(
            type="message_start",
            message=SimpleNamespace(
                usage=SimpleNamespace(
                    input_tokens=9,
                    cache_read_input_tokens=6,
                    cache_creation_input_tokens=3,
                )
            ),
        ),
        SimpleNamespace(
            type="message_delta",
            delta=SimpleNamespace(stop_reason="end_turn"),
            usage=SimpleNamespace(output_tokens=4),
        ),
        SimpleNamespace(type="message_stop"),
    ]
    stream = AsyncStream(events)
    client = build_client(stream=stream)

    with patch("anthropic.AsyncAnthropic", return_value=client):
        chunks = [
            chunk
            async for chunk in build_adapter().chat_stream(
                [Message(role=MessageRole.USER, content="Hi")]
            )
        ]

    assert chunks[-1].usage.model_dump() == {
        "prompt_tokens": 9,
        "completion_tokens": 4,
        "total_tokens": 22,
        "cache_read_tokens": 6,
        "cache_creation_tokens": 3,
        "total_input_tokens": 18,
    }
    client.close.assert_awaited_once()


@pytest.mark.anyio
async def test_chat_stream_emits_usage_without_terminal_delta():
    events = [
        SimpleNamespace(
            type="message_start",
            message=SimpleNamespace(
                usage=SimpleNamespace(
                    input_tokens=9,
                    cache_read_input_tokens=6,
                    cache_creation_input_tokens=3,
                )
            ),
        ),
        SimpleNamespace(
            type="message_delta",
            delta=None,
            usage=SimpleNamespace(output_tokens=4),
        ),
        SimpleNamespace(type="message_stop"),
    ]
    stream = AsyncStream(events)
    client = build_client(stream=stream)

    with patch("anthropic.AsyncAnthropic", return_value=client):
        chunks = [
            chunk
            async for chunk in build_adapter().chat_stream(
                [Message(role=MessageRole.USER, content="Hi")]
            )
        ]

    assert len(chunks) == 1
    assert chunks[0].finish_reason is FinishReason.ERROR
    assert chunks[0].stop_details.reason.value == "other"
    assert chunks[0].usage.model_dump() == {
        "prompt_tokens": 9,
        "completion_tokens": 4,
        "total_tokens": 22,
        "cache_read_tokens": 6,
        "cache_creation_tokens": 3,
        "total_input_tokens": 18,
    }
    client.close.assert_awaited_once()


@pytest.mark.anyio
async def test_chat_stream_treats_unnamed_tool_start_as_activity():
    stream = AsyncStream(
        [
            SimpleNamespace(
                type="content_block_start",
                content_block=SimpleNamespace(type="tool_use", id="call-1", name=""),
            )
        ]
    )
    client = build_client(stream=stream)

    with patch("anthropic.AsyncAnthropic", return_value=client):
        chunks = [
            chunk
            async for chunk in build_adapter().chat_stream(
                [Message(role=MessageRole.USER, content="Hi")]
            )
        ]

    assert len(chunks) == 2
    assert chunks[0].delta.stream_activity is True
    assert chunks[0].delta.tool_calls is None
    assert chunks[1].finish_reason is FinishReason.ERROR
    client.close.assert_awaited_once()


LONG_TEXT = "cache me " * 2000  # cl100k 估算远超 1024 token 缓存门槛


def test_cache_prefix_floor_uses_model_specific_minimum():
    adapter = build_adapter()
    assert adapter._min_cache_prefix_tokens() == 1280

    adapter.model_config.model_id = "claude-3-haiku-20240307"
    assert adapter._min_cache_prefix_tokens() == 2304

    adapter.model_config.model_id = "claude-3-5-haiku-20241022"
    assert adapter._min_cache_prefix_tokens() == 1280


def test_message_text_serializes_tool_result_content_blocks():
    adapter = build_adapter()

    assert (
        adapter._message_text(
            {
                "content": [
                    {
                        "type": "tool_result",
                        "content": [{"type": "text", "text": "done"}],
                    }
                ]
            }
        )
        == '[{"type": "text", "text": "done"}]'
    )


def test_message_helpers_ignore_nontext_content_and_tool_result_wrappers():
    adapter = build_adapter()

    assert adapter._message_text({"content": {"type": "text"}}) == ""
    assert (
        adapter._message_text(
            {
                "content": [
                    None,
                    {"type": "image"},
                    {"type": "tool_result", "content": "done"},
                ]
            }
        )
        == "done"
    )
    assert not adapter._is_real_user_message(
        {
            "role": "user",
            "content": [{"type": "tool_result", "content": "done"}],
        }
    )


def test_message_cache_breakpoint_skips_nontext_blocks_before_marking_text():
    adapter = build_adapter()
    message = {
        "content": [
            None,
            {"type": "image"},
            {"type": "text", "text": "history"},
        ]
    }

    adapter._mark_message_cache_breakpoint(message)

    assert "cache_control" not in message["content"][1]
    assert message["content"][2]["cache_control"] == {"type": "ephemeral"}


def test_cache_breakpoints_mark_system_without_real_user_messages():
    system, messages, _ = build_adapter()._apply_cache_breakpoints(
        LONG_TEXT,
        [{"role": "assistant", "content": "assistant reply"}],
        None,
    )

    assert system == [
        {"type": "text", "text": LONG_TEXT, "cache_control": {"type": "ephemeral"}}
    ]
    assert messages == [{"role": "assistant", "content": "assistant reply"}]


def _tool_def():
    return ToolDefinition(
        type="function",
        function=FunctionDefinition(
            name="lookup",
            description="lookup",
            parameters={"type": "object", "properties": {"q": {"type": "string"}}},
        ),
    )


def _tool_use_message():
    return Message(
        role=MessageRole.ASSISTANT,
        content="first answer",
        tool_calls=[
            ToolCall(
                id="call-1",
                type="function",
                function=FunctionCall(name="lookup", arguments='{"q":"x"}'),
            )
        ],
    )


def _tool_result_message():
    return Message(role=MessageRole.TOOL, tool_call_id="call-1", content="tool result")


@pytest.mark.anyio
async def test_chat_adds_cache_breakpoints_to_system_tools_and_history():
    messages = [
        Message(role=MessageRole.SYSTEM, content=LONG_TEXT),
        Message(role=MessageRole.USER, content="first question " + LONG_TEXT),
        _tool_use_message(),
        _tool_result_message(),
        Message(role=MessageRole.USER, content="second question " + LONG_TEXT),
        _tool_use_message(),
        _tool_result_message(),
        Message(role=MessageRole.USER, content="third question " + LONG_TEXT),
    ]
    response = SimpleNamespace(
        id="response-1",
        content=[SimpleNamespace(type="text", text="done")],
        stop_reason="end_turn",
        usage=SimpleNamespace(input_tokens=9, output_tokens=4),
    )
    client = build_client(response=response)
    adapter = build_adapter()

    with patch("anthropic.AsyncAnthropic", return_value=client):
        await adapter.chat(messages, tools=[_tool_def()])

    request = client.messages.create.await_args.kwargs
    # system → 块数组 + cache_control
    assert request["system"] == [
        {"type": "text", "text": LONG_TEXT, "cache_control": {"type": "ephemeral"}}
    ]
    # tools → 最后一个工具带 cache_control
    assert request["tools"][-1]["cache_control"] == {"type": "ephemeral"}
    # 第一条 + 倒数第二条真 user 消息打点，当前请求的最后一条 user 不打点
    user_contents = [
        msg["content"] for msg in request["messages"] if msg["role"] == "user"
    ]
    assert len(user_contents) == 5  # 3 真 user + 2 tool_result
    assert user_contents[0][0]["cache_control"] == {"type": "ephemeral"}
    assert user_contents[2][0]["cache_control"] == {"type": "ephemeral"}
    assert "cache_control" not in user_contents[3][0]  # tool_result 不打点
    assert "cache_control" not in user_contents[4][0]  # 当前请求 user 不打点
    client.close.assert_awaited_once()


@pytest.mark.anyio
async def test_chat_stream_adds_cache_breakpoints():
    events = [
        SimpleNamespace(
            type="content_block_start",
            content_block=SimpleNamespace(type="text", text=""),
        ),
        SimpleNamespace(
            type="content_block_delta",
            delta=SimpleNamespace(type="text_delta", text="answer"),
        ),
        SimpleNamespace(type="content_block_stop"),
        SimpleNamespace(
            type="message_delta",
            delta=SimpleNamespace(stop_reason="end_turn"),
            usage=SimpleNamespace(input_tokens=9, output_tokens=4),
        ),
        SimpleNamespace(type="message_stop"),
    ]
    stream = AsyncStream(events)
    client = build_client(stream=stream)
    client.messages.stream = Mock(return_value=stream)

    with patch("anthropic.AsyncAnthropic", return_value=client):
        chunks = [
            chunk
            async for chunk in build_adapter().chat_stream(
                [
                    Message(role=MessageRole.SYSTEM, content=LONG_TEXT),
                    Message(
                        role=MessageRole.USER,
                        content="historical question " + LONG_TEXT,
                    ),
                    Message(
                        role=MessageRole.USER, content="current question " + LONG_TEXT
                    ),
                ],
                tools=[_tool_def()],
            )
        ]

    request = client.messages.stream.call_args.kwargs
    assert request["system"] == [
        {"type": "text", "text": LONG_TEXT, "cache_control": {"type": "ephemeral"}}
    ]
    assert request["tools"][-1]["cache_control"] == {"type": "ephemeral"}
    assert request["messages"][0]["content"][0]["cache_control"] == {
        "type": "ephemeral"
    }
    assert "cache_control" not in request["messages"][1]["content"][0]
    assert chunks[-1].finish_reason is FinishReason.STOP
    client.close.assert_awaited_once()


@pytest.mark.anyio
async def test_chat_skips_cache_breakpoints_when_disabled_or_too_short():
    # 开关关闭：即使长前缀也不打点
    adapter = build_adapter()
    adapter.model_config.config = {"cache_control": False}
    response = SimpleNamespace(
        id="response-1",
        content=[SimpleNamespace(type="text", text="done")],
        stop_reason="end_turn",
        usage=SimpleNamespace(input_tokens=9, output_tokens=4),
    )
    client = build_client(response=response)
    with patch("anthropic.AsyncAnthropic", return_value=client):
        await adapter.chat(
            [
                Message(role=MessageRole.SYSTEM, content=LONG_TEXT),
                Message(role=MessageRole.USER, content="question"),
            ]
        )
    request = client.messages.create.await_args.kwargs
    assert request["system"] == LONG_TEXT
    assert "cache_control" not in request["messages"][0]["content"]
    client.close.assert_awaited_once()

    # 前缀过短：即使开关开启也不打点
    client = build_client(response=response)
    with patch("anthropic.AsyncAnthropic", return_value=client):
        await build_adapter().chat(
            [
                Message(role=MessageRole.SYSTEM, content="short"),
                Message(role=MessageRole.USER, content="hi"),
            ]
        )
    request = client.messages.create.await_args.kwargs
    assert request["system"] == "short"
    assert request["messages"][0]["content"] == "hi"
    client.close.assert_awaited_once()


@pytest.mark.anyio
async def test_chat_preserves_signed_parts_and_groups_parallel_tool_results():
    response = SimpleNamespace(
        id="message-1",
        stop_reason="tool_use",
        content=[
            SimpleNamespace(type="thinking", thinking="reason", signature="signed-1"),
            SimpleNamespace(type="redacted_thinking", data="opaque-data"),
            SimpleNamespace(type="text", text="calling"),
            SimpleNamespace(
                type="tool_use", id="call-1", name="lookup", input={"q": "a"}
            ),
            SimpleNamespace(
                type="tool_use", id="call-2", name="lookup", input={"q": "b"}
            ),
        ],
        usage=None,
    )
    client = build_client(response=response)

    with patch("anthropic.AsyncAnthropic", return_value=client):
        result = await build_adapter().chat(
            [Message(role=MessageRole.USER, content="find")]
        )

    expected_parts = [
        {"type": "thinking", "thinking": "reason", "signature": "signed-1"},
        {"type": "redacted_thinking", "data": "opaque-data"},
        {"type": "text", "text": "calling"},
        {"type": "tool_use", "id": "call-1", "name": "lookup", "input": {"q": "a"}},
        {"type": "tool_use", "id": "call-2", "name": "lookup", "input": {"q": "b"}},
    ]
    assert result.provider_parts == expected_parts
    assert [call.id for call in result.tool_calls] == ["call-1", "call-2"]

    _, converted = build_adapter()._convert_messages(
        [
            Message(
                role=MessageRole.ASSISTANT,
                content="ignored reconstruction",
                provider_parts=expected_parts,
                tool_calls=result.tool_calls,
            ),
            Message(role=MessageRole.TOOL, tool_call_id="call-1", content="a"),
            Message(role=MessageRole.TOOL, tool_call_id="call-2", content="b"),
        ]
    )

    assert converted[0] == {"role": "assistant", "content": expected_parts}
    assert converted[1] == {
        "role": "user",
        "content": [
            {"type": "tool_result", "tool_use_id": "call-1", "content": "a"},
            {"type": "tool_result", "tool_use_id": "call-2", "content": "b"},
        ],
    }


@pytest.mark.anyio
async def test_chat_stream_preserves_signed_parts_and_parallel_tool_calls():
    events = [
        SimpleNamespace(
            type="content_block_start",
            content_block=SimpleNamespace(type="thinking", thinking="", signature=""),
        ),
        SimpleNamespace(
            type="content_block_delta",
            delta=SimpleNamespace(type="thinking_delta", thinking="reason"),
        ),
        SimpleNamespace(
            type="content_block_delta",
            delta=SimpleNamespace(type="signature_delta", signature="signed-1"),
        ),
        SimpleNamespace(type="content_block_stop"),
        SimpleNamespace(
            type="content_block_start",
            content_block=SimpleNamespace(type="redacted_thinking", data="opaque-data"),
        ),
        SimpleNamespace(type="content_block_stop"),
        SimpleNamespace(
            type="content_block_start",
            content_block=SimpleNamespace(type="tool_use", id="call-1", name="lookup"),
        ),
        SimpleNamespace(
            type="content_block_delta",
            delta=SimpleNamespace(type="input_json_delta", partial_json='{"q":"a"}'),
        ),
        SimpleNamespace(type="content_block_stop"),
        SimpleNamespace(
            type="content_block_start",
            content_block=SimpleNamespace(type="tool_use", id="call-2", name="lookup"),
        ),
        SimpleNamespace(
            type="content_block_delta",
            delta=SimpleNamespace(type="input_json_delta", partial_json='{"q":"b"}'),
        ),
        SimpleNamespace(type="content_block_stop"),
        SimpleNamespace(
            type="message_delta", delta=SimpleNamespace(stop_reason="tool_use")
        ),
        SimpleNamespace(type="message_stop"),
    ]
    stream = AsyncStream(events)
    client = build_client(stream=stream)

    with patch("anthropic.AsyncAnthropic", return_value=client):
        chunks = [
            chunk
            async for chunk in build_adapter().chat_stream(
                [Message(role=MessageRole.USER, content="find")]
            )
        ]

    assert chunks[-1].finish_reason is FinishReason.TOOL_CALLS
    assert [call.id for call in chunks[-1].delta.tool_calls] == [
        "call-1",
        "call-2",
    ]
    assert chunks[-1].provider_parts == [
        {"type": "thinking", "thinking": "reason", "signature": "signed-1"},
        {"type": "redacted_thinking", "data": "opaque-data"},
        {"type": "tool_use", "id": "call-1", "name": "lookup", "input": {"q": "a"}},
        {"type": "tool_use", "id": "call-2", "name": "lookup", "input": {"q": "b"}},
    ]


@pytest.mark.parametrize(
    ("reason", "details", "finish", "detail_reason", "raw"),
    [
        ("end_turn", None, FinishReason.STOP, None, None),
        (
            "stop_sequence",
            None,
            FinishReason.STOP,
            StopReason.STOP,
            "stop_sequence",
        ),
        (
            "pause_turn",
            None,
            FinishReason.STOP,
            StopReason.PAUSE_TURN,
            "pause_turn",
        ),
        (
            "refusal",
            SimpleNamespace(category="cyber"),
            FinishReason.CONTENT_FILTER,
            StopReason.CONTENT_FILTER,
            "refusal:cyber",
        ),
        (
            "model_context_window_exceeded",
            None,
            FinishReason.LENGTH,
            StopReason.LENGTH,
            "model_context_window_exceeded",
        ),
        (
            "unexpected",
            None,
            FinishReason.ERROR,
            StopReason.OTHER,
            "unexpected",
        ),
        (None, None, FinishReason.ERROR, StopReason.OTHER, None),
    ],
)
def test_stop_outcome_mapping(reason, details, finish, detail_reason, raw):
    finish_reason, stop_details = build_adapter()._stop_outcome(reason, details)

    assert finish_reason is finish
    if detail_reason is None:
        assert stop_details is None
    else:
        assert stop_details.reason is detail_reason
        assert stop_details.raw == raw


@pytest.mark.anyio
async def test_chat_pause_turn_keeps_provider_parts_without_tool_calls():
    response = SimpleNamespace(
        id="message-1",
        stop_reason="pause_turn",
        content=[
            SimpleNamespace(type="text", text="partial"),
            SimpleNamespace(
                type="tool_use", id="call-1", name="lookup", input={"q": "a"}
            ),
        ],
        usage=None,
    )
    client = build_client(response=response)

    with patch("anthropic.AsyncAnthropic", return_value=client):
        result = await build_adapter().chat(
            [Message(role=MessageRole.USER, content="find")]
        )

    assert result.finish_reason is FinishReason.STOP
    assert result.stop_details.reason is StopReason.PAUSE_TURN
    assert result.tool_calls is None
    assert result.provider_parts == [
        {"type": "text", "text": "partial"},
        {
            "type": "tool_use",
            "id": "call-1",
            "name": "lookup",
            "input": {"q": "a"},
        },
    ]


@pytest.mark.anyio
async def test_chat_rejects_truncated_and_invalid_tool_calls():
    truncated = SimpleNamespace(
        id="message-1",
        stop_reason="max_tokens",
        content=[
            SimpleNamespace(
                type="tool_use", id="call-1", name="lookup", input={"q": "a"}
            )
        ],
        usage=None,
    )
    client = build_client(response=truncated)
    with patch("anthropic.AsyncAnthropic", return_value=client):
        result = await build_adapter().chat(
            [Message(role=MessageRole.USER, content="find")]
        )
    assert result.finish_reason is FinishReason.LENGTH
    assert result.tool_calls is None
    assert result.provider_parts is None

    invalid = SimpleNamespace(
        id="message-2",
        stop_reason="tool_use",
        content=[
            SimpleNamespace(
                type="tool_use", id="call-1", name="lookup", input="not-json"
            )
        ],
        usage=None,
    )
    client = build_client(response=invalid)
    with patch("anthropic.AsyncAnthropic", return_value=client):
        result = await build_adapter().chat(
            [Message(role=MessageRole.USER, content="find")]
        )
    assert result.finish_reason is FinishReason.ERROR
    assert result.stop_details.raw == "invalid_tool_input"
    assert result.tool_calls is None
    assert result.provider_parts is None


@pytest.mark.anyio
async def test_chat_stream_invalid_tool_json_and_incomplete_stream_are_errors():
    invalid_events = [
        SimpleNamespace(
            type="content_block_start",
            content_block=SimpleNamespace(type="tool_use", id="call-1", name="lookup"),
        ),
        SimpleNamespace(
            type="content_block_delta",
            delta=SimpleNamespace(type="input_json_delta", partial_json="not-json"),
        ),
        SimpleNamespace(type="content_block_stop"),
        SimpleNamespace(
            type="message_delta", delta=SimpleNamespace(stop_reason="tool_use")
        ),
        SimpleNamespace(type="message_stop"),
    ]
    client = build_client(stream=AsyncStream(invalid_events))
    with patch("anthropic.AsyncAnthropic", return_value=client):
        chunks = [
            chunk
            async for chunk in build_adapter().chat_stream(
                [Message(role=MessageRole.USER, content="find")]
            )
        ]
    assert chunks[-1].finish_reason is FinishReason.ERROR
    assert chunks[-1].stop_details.raw == "invalid_tool_input"
    assert chunks[-1].delta.tool_calls is None
    assert chunks[-1].provider_parts is None

    incomplete_events = [
        SimpleNamespace(
            type="content_block_delta",
            delta=SimpleNamespace(type="text_delta", text="partial"),
        ),
    ]
    client = build_client(stream=AsyncStream(incomplete_events))
    with patch("anthropic.AsyncAnthropic", return_value=client):
        chunks = [
            chunk
            async for chunk in build_adapter().chat_stream(
                [Message(role=MessageRole.USER, content="find")]
            )
        ]
    assert chunks[-1].finish_reason is FinishReason.ERROR
    assert chunks[-1].stop_details.raw == "incomplete_stream"
    assert chunks[-1].provider_parts is None


def test_thinking_configuration_validation_and_adaptive_effort():
    adapter = build_adapter(
        thinking={"type": "adaptive", "effort": "high"}, max_tokens=4096
    )
    adapter.model_config.model_id = "claude-opus-4-6"
    params = adapter._request_params(
        [Message(role=MessageRole.USER, content="hi")], None, {}
    )
    assert params["thinking"] == {"type": "adaptive"}
    assert params["output_config"] == {"effort": "high"}

    adapter.model_config.model_id = "claude-opus-4-7"
    with pytest.raises(InvalidRequestError, match="adaptive"):
        adapter._request_params(
            [Message(role=MessageRole.USER, content="hi")],
            None,
            {"thinking": {"type": "enabled", "budget_tokens": 2048}},
        )

    adapter.model_config.model_id = "claude-sonnet-4-5"
    with pytest.raises(InvalidRequestError, match="4.6"):
        adapter._request_params(
            [Message(role=MessageRole.USER, content="hi")],
            None,
            {"thinking": {"type": "adaptive"}},
        )

    adapter.model_config.model_id = "claude-opus-4-6"
    with pytest.raises(InvalidRequestError, match="budget_tokens"):
        adapter._request_params(
            [Message(role=MessageRole.USER, content="hi")],
            None,
            {"thinking": {"type": "adaptive", "budget_tokens": 2048}},
        )

    with pytest.raises(InvalidRequestError, match="at least 1024"):
        build_adapter(
            thinking={"enabled": True, "budget_tokens": 512}, max_tokens=4096
        )._request_params([Message(role=MessageRole.USER, content="hi")], None, {})

    with pytest.raises(InvalidRequestError, match="less than max_tokens"):
        build_adapter(
            thinking={"enabled": True, "budget_tokens": 2048}, max_tokens=2048
        )._request_params([Message(role=MessageRole.USER, content="hi")], None, {})

    unspecified = build_adapter()._request_params(
        [Message(role=MessageRole.USER, content="hi")], None, {}
    )
    assert "thinking" not in unspecified

    disabled = build_adapter(
        thinking={"enabled": False}, max_tokens=4096
    )._request_params([Message(role=MessageRole.USER, content="hi")], None, {})
    assert disabled["thinking"] == {"type": "disabled"}


def test_structured_output_transforms_nested_schema_without_mutation():
    schema = {
        "type": "object",
        "properties": {
            "items": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {"name": {"type": "string"}},
                },
            }
        },
    }
    params = build_adapter()._request_params(
        [Message(role=MessageRole.USER, content="hi")],
        None,
        {
            "response_format": {
                "type": "json_schema",
                "json_schema": {"schema": schema},
            }
        },
    )
    transformed = params["output_config"]["format"]["schema"]

    assert transformed["additionalProperties"] is False
    assert transformed["properties"]["items"]["items"]["additionalProperties"] is False
    assert "additionalProperties" not in schema
    assert "additionalProperties" not in schema["properties"]["items"]["items"]

    json_object_params = build_adapter()._request_params(
        [Message(role=MessageRole.USER, content="hi")],
        None,
        {"response_format": {"type": "json_object"}},
    )
    assert "output_config" not in json_object_params
    assert "JSON object" in json_object_params["system"]


def test_system_messages_and_media_mime_are_preserved():
    _, converted = build_adapter()._convert_messages(
        [
            Message(role=MessageRole.SYSTEM, content="first"),
            Message(role=MessageRole.SYSTEM, content="second"),
            Message(
                role=MessageRole.USER,
                content=[
                    ContentPart(
                        type=ContentType.IMAGE,
                        image=ImageContent(base64="aW1n", format="jpg"),
                    ),
                    ContentPart(
                        type=ContentType.FILE,
                        file=FileContent(
                            mime_type="application/pdf; charset=binary",
                            base64="cGRm",
                        ),
                    ),
                ],
            ),
        ]
    )

    assert converted[0]["content"] == [
        {
            "type": "image",
            "source": {
                "type": "base64",
                "media_type": "image/jpeg",
                "data": "aW1n",
            },
        },
        {
            "type": "document",
            "source": {
                "type": "base64",
                "media_type": "application/pdf",
                "data": "cGRm",
            },
        },
    ]
    system, _ = build_adapter()._convert_messages(
        [
            Message(role=MessageRole.SYSTEM, content="first"),
            Message(role=MessageRole.SYSTEM, content="second"),
        ]
    )
    assert system == "first\nsecond"


@pytest.mark.anyio
async def test_usage_includes_cache_and_nested_cache_creation():
    response = SimpleNamespace(
        id="message-1",
        stop_reason="end_turn",
        content=[SimpleNamespace(type="text", text="ok")],
        usage=SimpleNamespace(
            input_tokens=2,
            output_tokens=3,
            cache_read_input_tokens=4,
            cache_creation=SimpleNamespace(
                ephemeral_5m_input_tokens=5,
                ephemeral_1h_input_tokens=6,
            ),
        ),
    )
    client = build_client(response=response)

    with patch("anthropic.AsyncAnthropic", return_value=client):
        result = await build_adapter().chat(
            [Message(role=MessageRole.USER, content="hi")]
        )

    assert result.usage.model_dump() == {
        "prompt_tokens": 2,
        "completion_tokens": 3,
        "total_tokens": 20,
        "cache_read_tokens": 4,
        "cache_creation_tokens": 11,
        "total_input_tokens": 17,
    }


@pytest.mark.anyio
async def test_stream_without_message_stop_is_incomplete_even_with_stop_reason():
    events = [
        SimpleNamespace(
            type="content_block_start",
            content_block=SimpleNamespace(type="tool_use", id="call-1", name="lookup"),
        ),
        SimpleNamespace(
            type="content_block_delta",
            delta=SimpleNamespace(type="input_json_delta", partial_json='{"q":"x"}'),
        ),
        SimpleNamespace(type="content_block_stop"),
        SimpleNamespace(
            type="message_delta", delta=SimpleNamespace(stop_reason="tool_use")
        ),
    ]
    client = build_client(stream=AsyncStream(events))

    with patch("anthropic.AsyncAnthropic", return_value=client):
        chunks = [
            chunk
            async for chunk in build_adapter().chat_stream(
                [Message(role=MessageRole.USER, content="find")]
            )
        ]

    assert all(chunk.finish_reason is None for chunk in chunks[:-1])
    assert chunks[-1].finish_reason is FinishReason.ERROR
    assert chunks[-1].stop_details.raw == "incomplete_stream"
    assert chunks[-1].delta.tool_calls is None
    assert chunks[-1].provider_parts is None

    complete_events = [*events, SimpleNamespace(type="message_stop")]
    client = build_client(stream=AsyncStream(complete_events))

    with patch("anthropic.AsyncAnthropic", return_value=client):
        chunks = [
            chunk
            async for chunk in build_adapter().chat_stream(
                [Message(role=MessageRole.USER, content="find")]
            )
        ]

    assert chunks[-1].finish_reason is FinishReason.TOOL_CALLS
    assert chunks[-1].delta.tool_calls[0].id == "call-1"


def test_sampling_parameters_are_dropped_while_thinking_is_active():
    enabled = build_adapter(
        temperature=0.2,
        top_p=0.8,
        thinking={"enabled": True, "budget_tokens": 2048},
    )._request_params([Message(role=MessageRole.USER, content="hi")], None, {})
    assert "temperature" not in enabled
    assert "top_p" not in enabled
    assert enabled["thinking"] == {"type": "enabled", "budget_tokens": 2048}

    legacy = build_adapter(
        temperature=0.2,
        top_p=0.8,
        anthropic_version="2023-06-01",
        thinking={"enabled": True, "budget_tokens": 2048},
    )
    legacy.model_config.model_id = "claude-haiku-4-5"
    legacy_params = legacy._request_params(
        [Message(role=MessageRole.USER, content="hi")], None, {}
    )
    assert "temperature" not in legacy_params
    assert legacy_params["top_p"] == 0.95

    adaptive = build_adapter(temperature=0.2, top_p=0.8, thinking={"type": "adaptive"})
    adaptive.model_config.model_id = "claude-opus-4-6"
    adaptive_params = adaptive._request_params(
        [Message(role=MessageRole.USER, content="hi")], None, {}
    )
    assert "temperature" not in adaptive_params
    assert "top_p" not in adaptive_params

    disabled = build_adapter(
        temperature=0.2, top_p=0.8, thinking={"enabled": False}
    )._request_params([Message(role=MessageRole.USER, content="hi")], None, {})
    assert "temperature" not in disabled
    assert "top_p" not in disabled

    unspecified = build_adapter(temperature=0.2, top_p=0.8)._request_params(
        [Message(role=MessageRole.USER, content="hi")], None, {}
    )
    assert "temperature" not in unspecified
    assert "top_p" not in unspecified


@pytest.mark.parametrize(
    ("model", "thinking", "expected", "effort"),
    [
        (
            "claude-opus-4-8",
            {"enabled": True, "budget_tokens": 2048},
            {"type": "adaptive"},
            None,
        ),
        ("claude-sonnet-5-6", False, {"type": "adaptive", "display": "omitted"}, "low"),
        ("claude-sonnet-5-5", False, {"type": "between_tools"}, None),
        ("claude-haiku-5-5", False, {"type": "disabled"}, None),
    ],
)
def test_new_claude_models_use_supported_saved_thinking_mode(
    model, thinking, expected, effort
):
    adapter = build_adapter(
        thinking=thinking,
        temperature=0.2,
        top_p=0.8,
        extra_body={"top_k": 5},
    )
    adapter.model_config.model_id = model
    params = adapter._request_params(
        [Message(role=MessageRole.USER, content="hi")], None, {}
    )

    assert params["thinking"] == expected
    assert params.get("output_config", {}).get("effort") == effort
    assert "temperature" not in params
    assert "top_p" not in params
    assert params["extra_body"] is None


def test_json_object_mode_uses_instruction_instead_of_unrestricted_schema():
    params = build_adapter()._request_params(
        [
            Message(role=MessageRole.SYSTEM, content="Be precise"),
            Message(role=MessageRole.USER, content="hi"),
        ],
        None,
        {"response_format": {"type": "json_object"}},
    )

    assert "output_config" not in params
    assert params["system"] == (
        "Be precise\n\nRespond with a single valid JSON object and no other text."
    )

    schema_params = build_adapter()._request_params(
        [Message(role=MessageRole.USER, content="hi")],
        None,
        {
            "response_format": {
                "type": "json_schema",
                "json_schema": {"schema": {"type": "object"}},
            }
        },
    )
    assert schema_params["output_config"]["format"]["type"] == "json_schema"


def test_json_object_instruction_appends_after_cached_system_blocks():
    params = build_adapter()._request_params(
        [
            Message(role=MessageRole.SYSTEM, content=LONG_TEXT),
            Message(role=MessageRole.USER, content="hi"),
        ],
        None,
        {"response_format": {"type": "json_object"}},
    )

    assert params["system"][0]["cache_control"] == {"type": "ephemeral"}
    assert params["system"][-1] == {
        "type": "text",
        "text": "Respond with a single valid JSON object and no other text.",
    }


def _gemini_parts():
    return [
        {"text": "switched from Gemini"},
        {"function_call": {"name": "lookup", "args": {"q": "x"}}},
    ]


def test_convert_messages_rebuilds_foreign_provider_parts_from_normalized_fields():
    _, converted = build_adapter()._convert_messages(
        [
            Message(
                role=MessageRole.ASSISTANT,
                content="switched from Gemini",
                reasoning_content="gemini thought",
                provider_parts=_gemini_parts(),
                tool_calls=[
                    ToolCall(
                        id="call-1",
                        type="function",
                        function=FunctionCall(name="lookup", arguments='{"q":"x"}'),
                    )
                ],
            )
        ]
    )

    assert converted == [
        {
            "role": "assistant",
            "content": [
                {"type": "text", "text": "switched from Gemini"},
                {
                    "type": "tool_use",
                    "id": "call-1",
                    "name": "lookup",
                    "input": {"q": "x"},
                },
            ],
        }
    ]


def test_convert_messages_drops_unsigned_anthropic_thinking_parts():
    _, converted = build_adapter()._convert_messages(
        [
            Message(
                role=MessageRole.ASSISTANT,
                content="answer",
                reasoning_content="unsigned thought",
                provider_parts=[
                    {"type": "thinking", "thinking": "unsigned thought"},
                    {"type": "text", "text": "answer"},
                ],
            )
        ]
    )

    assert converted == [
        {"role": "assistant", "content": [{"type": "text", "text": "answer"}]}
    ]


def test_convert_messages_rejects_unsigned_tool_history_when_thinking_enabled():
    adapter = build_adapter(thinking={"enabled": True, "budget_tokens": 2048})
    with pytest.raises(InvalidRequestError, match="signed thinking provider_parts"):
        adapter._convert_messages(
            [
                Message(
                    role=MessageRole.ASSISTANT,
                    content="answer",
                    reasoning_content="gemini thought",
                    provider_parts=_gemini_parts(),
                    tool_calls=[
                        ToolCall(
                            id="call-1",
                            type="function",
                            function=FunctionCall(name="lookup", arguments="{}"),
                        )
                    ],
                )
            ]
        )


def _unsigned_tool_history():
    return [
        Message(role=MessageRole.USER, content="question"),
        Message(
            role=MessageRole.ASSISTANT,
            content="rebuilt answer",
            reasoning_content="gemini thought",
            provider_parts=_gemini_parts(),
            tool_calls=[
                ToolCall(
                    id="call-1",
                    type="function",
                    function=FunctionCall(name="lookup", arguments='{"q":"x"}'),
                )
            ],
        ),
    ]


def test_request_params_accepts_unsigned_tool_history_when_thinking_disabled():
    adapter = build_adapter(thinking={"type": "disabled"})

    params = adapter._request_params(_unsigned_tool_history(), None, {})

    assert params["thinking"] == {"type": "disabled"}
    assert params["messages"][-1] == {
        "role": "assistant",
        "content": [
            {"type": "text", "text": "rebuilt answer"},
            {
                "type": "tool_use",
                "id": "call-1",
                "name": "lookup",
                "input": {"q": "x"},
            },
        ],
    }


def test_request_params_rejects_unsigned_tool_history_when_thinking_enabled():
    with pytest.raises(InvalidRequestError, match="signed thinking provider_parts"):
        build_adapter()._request_params(
            _unsigned_tool_history(),
            None,
            {"thinking": {"type": "enabled", "budget_tokens": 2048}},
        )


def test_request_params_thinking_override_controls_history_validation():
    enabled_adapter = build_adapter(thinking={"enabled": True, "budget_tokens": 2048})
    params = enabled_adapter._request_params(
        _unsigned_tool_history(), None, {"thinking": {"type": "disabled"}}
    )
    assert params["thinking"] == {"type": "disabled"}
    assert params["messages"][-1]["content"][-1]["type"] == "tool_use"

    with pytest.raises(InvalidRequestError, match="signed thinking provider_parts"):
        build_adapter(thinking={"type": "disabled"})._request_params(
            _unsigned_tool_history(),
            None,
            {"thinking": {"enabled": True, "budget_tokens": 2048}},
        )


def test_convert_messages_replays_signed_native_parts_only():
    signed = [
        {"type": "thinking", "thinking": "reason", "signature": "sig-1"},
        {"type": "text", "text": "answer"},
    ]
    _, converted = build_adapter()._convert_messages(
        [
            Message(
                role=MessageRole.ASSISTANT,
                content="normalized text is ignored",
                provider_parts=signed,
            )
        ]
    )
    assert converted == [{"role": "assistant", "content": signed}]
