import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from app.llm.adapters.chat.gemini_adapter import GeminiAdapter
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


def build_adapter(**overrides):
    values = {
        "provider": "gemini",
        "model_id": "gemini-2.0-flash",
        "api_key": "test-key",
        "base_url": "https://gemini.example.com",
        "config": {},
        "default_params": {},
        "max_output_tokens": None,
    }
    values.update(overrides)
    return GeminiAdapter(SimpleNamespace(**values))


@pytest.mark.parametrize(
    ("model", "thinking", "expected"),
    [
        (
            "gemini-4-neon",
            {"enabled": True, "level": "xhigh"},
            {"thinking_level": "XHIGH", "include_thoughts": True},
        ),
        (
            "gemini-3.1-pro-preview",
            {"enabled": True, "budget_tokens": 8192},
            {"include_thoughts": True},
        ),
        (
            "gemini-3.6-flash",
            {"enabled": False},
            {"thinking_level": "MINIMAL", "include_thoughts": False},
        ),
        (
            "gemini-3.8-flash",
            {"enabled": False},
            {"thinking_level": "LOW", "include_thoughts": False},
        ),
        ("gemini-2.5-pro", False, {"thinking_budget": 128}),
        (
            "gemini-2.5-flash",
            {"enabled": True, "budget_tokens": -1},
            {"thinking_budget": -1},
        ),
    ],
)
def test_generation_config_uses_native_thinking_controls(model, thinking, expected):
    adapter = build_adapter(model_id=model)
    assert (
        adapter._generation_config({"thinking": thinking})["thinking_config"]
        == expected
    )


@pytest.mark.anyio
async def test_versioned_gemini_endpoint_hits_the_sdk_version_path_once():
    import httpx2
    from google import genai

    requests = []

    def handle(request):
        requests.append(request)
        return httpx2.Response(
            200,
            json={
                "candidates": [
                    {"content": {"parts": [{"text": "ok"}]}, "finishReason": "STOP"}
                ]
            },
        )

    original = genai.Client
    mock_http = httpx2.AsyncClient(transport=httpx2.MockTransport(handle))

    def client(**kwargs):
        options = {**kwargs.pop("http_options"), "httpx_async_client": mock_http}
        return original(**kwargs, http_options=options)

    adapter = build_adapter(
        model_id="gemini-4-neon",
        base_url="https://generativelanguage.googleapis.com/v1beta",
        default_params={"thinking": {"enabled": True, "level": "xhigh"}},
    )
    with patch("google.genai.Client", side_effect=client):
        response = await adapter.chat([Message(role=MessageRole.USER, content="hi")])

    assert response.content == "ok"
    assert requests[0].url.path == "/v1beta/models/gemini-4-neon:generateContent"
    assert json.loads(requests[0].content)["generationConfig"]["thinkingConfig"] == {
        "thinking_level": "XHIGH",
        "include_thoughts": True,
    }


def part(**values):
    return SimpleNamespace(**values)


def response(parts=None, *, finish_reason="STOP", usage=True):
    candidates = (
        [
            SimpleNamespace(
                content=SimpleNamespace(parts=parts),
                finish_reason=finish_reason,
            )
        ]
        if parts is not None
        else []
    )
    metadata = (
        SimpleNamespace(
            prompt_token_count=7,
            candidates_token_count=3,
            total_token_count=10,
            cached_content_token_count=5,
        )
        if usage
        else None
    )
    return SimpleNamespace(candidates=candidates, usage_metadata=metadata)


def build_client(*, result=None, stream=None, error=None):
    generate_content = AsyncMock(return_value=result, side_effect=error)
    generate_content_stream = AsyncMock(return_value=stream)
    return SimpleNamespace(
        aio=SimpleNamespace(
            models=SimpleNamespace(
                generate_content=generate_content,
                generate_content_stream=generate_content_stream,
            )
        )
    )


class AsyncChunks:
    def __init__(self, chunks):
        self.chunks = iter(chunks)
        self.requested = 0

    def __aiter__(self):
        return self

    async def __anext__(self):
        self.requested += 1
        try:
            return next(self.chunks)
        except StopIteration:
            raise StopAsyncIteration from None


def test_converts_multimodal_history_tool_results_and_declarations():
    adapter = build_adapter()
    tool_call = ToolCall(
        id="call-1",
        function=FunctionCall(name="lookup", arguments="not-json"),
    )
    messages = [
        Message(
            role=MessageRole.SYSTEM,
            content=[ContentPart(type=ContentType.TEXT, text="Be concise")],
        ),
        Message(
            role=MessageRole.USER,
            content=[
                ContentPart(type=ContentType.TEXT, text="Describe"),
                ContentPart(
                    type=ContentType.IMAGE,
                    image=ImageContent(base64="aW1hZ2U=", format="jpeg"),
                ),
                ContentPart(
                    type=ContentType.IMAGE,
                    image=ImageContent(url="https://example.com/image.png"),
                ),
            ],
        ),
        Message(
            role=MessageRole.ASSISTANT,
            content="Working",
            reasoning_content="Inspect image",
            tool_calls=[tool_call],
        ),
        Message(
            role=MessageRole.TOOL,
            name="lookup",
            content="plain result",
            tool_call_id="lookup",
        ),
    ]

    system, contents = adapter._convert_messages(messages)

    assert system == "Be concise"
    assert contents == [
        {
            "role": "user",
            "parts": [
                {"text": "Describe"},
                {
                    "inline_data": {
                        "mime_type": "image/jpeg",
                        "data": "aW1hZ2U=",
                    }
                },
                {
                    "file_data": {
                        "mime_type": "image/png",
                        "file_uri": "https://example.com/image.png",
                    }
                },
            ],
        },
        {
            "role": "model",
            "parts": [
                {"thought": True, "text": "Inspect image"},
                {"text": "Working"},
                {"function_call": {"name": "lookup", "args": {}}},
            ],
        },
        {
            "role": "user",
            "parts": [
                {
                    "function_response": {
                        "name": "lookup",
                        "response": {"result": "plain result"},
                    }
                }
            ],
        },
    ]
    assert adapter.convert_tools(
        [
            ToolDefinition(
                function=FunctionDefinition(
                    name="lookup",
                    description="Search docs",
                    parameters={"type": "object"},
                )
            )
        ]
    ) == [
        {
            "function_declarations": [
                {
                    "name": "lookup",
                    "description": "Search docs",
                    "parameters_json_schema": {"type": "object"},
                }
            ]
        }
    ]


@pytest.mark.anyio
@pytest.mark.parametrize("streaming", [False, True])
async def test_edit_tool_request_passes_real_sdk_validation(streaming, monkeypatch):
    from google.genai import types
    from app.llm.tools.registry import ToolRegistry
    from app.llm.tools import sandbox_files
    from app.llm.tools.sandbox_files import register_sandbox_file_tools

    tool_registry = ToolRegistry()
    monkeypatch.setattr(sandbox_files, "tool_registry", tool_registry)
    register_sandbox_file_tools()
    tool = ToolDefinition.model_validate(
        tool_registry.to_openai_sandbox_tools(["edit"])[0]
    )
    client = build_client(result=response([]), stream=AsyncChunks([]))
    adapter = build_adapter(max_output_tokens=650, default_params={"thinking": False})

    with patch("google.genai.Client", return_value=client):
        if streaming:
            _ = [
                chunk
                async for chunk in adapter.chat_stream(
                    [Message(role=MessageRole.USER, content="Edit the file")],
                    tools=[tool],
                )
            ]
            request = client.aio.models.generate_content_stream.await_args.kwargs
        else:
            await adapter.chat(
                [Message(role=MessageRole.USER, content="Edit the file")], tools=[tool]
            )
            request = client.aio.models.generate_content.await_args.kwargs

    config = types.GenerateContentConfig.model_validate(request["config"])
    declaration = config.tools[0].function_declarations[0]
    properties = declaration.parameters_json_schema["properties"]["edits"]["items"][
        "properties"
    ]
    for name in ("line", "end_line"):
        assert [option["type"] for option in properties[name]["oneOf"]] == [
            "integer",
            "string",
        ]
    assert config.max_output_tokens == 650
    assert config.thinking_config.thinking_budget == 0


@pytest.mark.anyio
async def test_chat_builds_request_and_normalizes_reasoning_tool_and_usage():
    adapter = build_adapter(
        default_params={
            "temperature": 0.2,
            "top_p": 0.8,
            "thinking": {"enabled": True, "budget_tokens": 2048},
        },
        max_output_tokens=321,
    )
    provider_response = response(
        [
            part(thought=True, text="consider"),
            part(thought=False, text=" result "),
            part(
                thought=False,
                function_call=part(name="lookup", args={"query": "docs"}),
            ),
        ],
        finish_reason="STOP",
    )
    client = build_client(result=provider_response)
    tool = ToolDefinition(
        function=FunctionDefinition(name="lookup", parameters={"type": "object"})
    )
    schema = {"type": "object", "properties": {"answer": {"type": "string"}}}

    with patch("google.genai.Client", return_value=client) as client_class:
        result = await adapter.chat(
            [
                Message(role=MessageRole.SYSTEM, content="Follow policy"),
                Message(role=MessageRole.USER, content="Find docs"),
            ],
            tools=[tool],
            response_format={"type": "json_schema", "json_schema": {"schema": schema}},
        )

    from app.llm.client_headers import build_llm_client_headers

    client_class.assert_called_once_with(
        api_key="test-key",
        http_options={
            "base_url": "https://gemini.example.com",
            "headers": build_llm_client_headers(),
        },
    )
    request = client.aio.models.generate_content.await_args.kwargs
    assert request == {
        "model": "gemini-2.0-flash",
        "contents": [{"role": "user", "parts": [{"text": "Find docs"}]}],
        "config": {
            "system_instruction": "Follow policy",
            "temperature": 0.2,
            "top_p": 0.8,
            "max_output_tokens": 321,
            "thinking_config": {"thinking_budget": 2048},
            "response_json_schema": schema,
            "response_mime_type": "application/json",
            "tools": [
                {
                    "function_declarations": [
                        {
                            "name": "lookup",
                            "description": "",
                            "parameters_json_schema": {"type": "object"},
                        }
                    ]
                }
            ],
        },
    }
    assert result.content == "result"
    assert result.reasoning_content == "consider"
    assert result.finish_reason is FinishReason.TOOL_CALLS
    assert result.tool_calls[0].function.name == "lookup"
    assert json.loads(result.tool_calls[0].function.arguments) == {"query": "docs"}
    assert result.usage.model_dump() == {
        "prompt_tokens": 7,
        "completion_tokens": 3,
        "total_tokens": 10,
        "cache_read_tokens": 5,
        "cache_creation_tokens": 0,
        "total_input_tokens": 7,
    }


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("provider_reason", "expected"),
    [
        ("MAX_TOKENS", FinishReason.LENGTH),
        ("SAFETY", FinishReason.CONTENT_FILTER),
        ("FUNCTION_CALL", FinishReason.TOOL_CALLS),
        (None, FinishReason.STOP),
        (("UNKNOWN", FinishReason.ERROR)),
    ],
)
async def test_chat_maps_finish_reasons_and_empty_responses(provider_reason, expected):
    provider_response = response([], finish_reason=provider_reason, usage=False)
    client = build_client(result=provider_response)

    with patch("google.genai.Client", return_value=client):
        result = await build_adapter(base_url=None).chat(
            [Message(role=MessageRole.USER, content="Hi")]
        )

    assert result.content is None
    assert result.reasoning_content is None
    assert result.tool_calls is None
    assert result.finish_reason is expected
    assert result.usage.total_tokens == 0


@pytest.mark.anyio
async def test_chat_propagates_provider_failure():
    client = build_client(error=RuntimeError("provider failed"))

    with (
        patch("google.genai.Client", return_value=client),
        pytest.raises(RuntimeError, match="provider failed"),
    ):
        await build_adapter().chat([Message(role=MessageRole.USER, content="Hi")])


@pytest.mark.anyio
async def test_chat_stream_normalizes_reasoning_content_tool_activity_and_finish():
    stream = AsyncChunks(
        [
            SimpleNamespace(candidates=[]),
            response([part(thought=True, text="think")], finish_reason=None),
            response(
                [
                    part(
                        thought=False,
                        function_call=part(name="lookup", args={"query": "docs"}),
                    )
                ],
                finish_reason=None,
            ),
            response([part(thought=False, text="answer")], finish_reason="STOP"),
        ]
    )
    client = build_client(stream=stream)
    adapter = build_adapter(default_params={"thinking": False})

    with patch("google.genai.Client", return_value=client):
        chunks = [
            chunk
            async for chunk in adapter.chat_stream(
                [Message(role=MessageRole.USER, content="Hi")],
                response_format={"type": "json_object"},
            )
        ]

    request = client.aio.models.generate_content_stream.await_args.kwargs
    assert request["config"] == {
        "thinking_config": {"thinking_budget": 0},
        "response_mime_type": "application/json",
    }
    assert chunks[0].delta.reasoning_content == "think"
    assert chunks[1].delta.stream_activity is True
    assert chunks[2].delta.content == "answer"
    assert chunks[3].finish_reason is FinishReason.TOOL_CALLS
    assert chunks[3].delta.tool_calls[0].function.name == "lookup"
    assert json.loads(chunks[3].delta.tool_calls[0].function.arguments) == {
        "query": "docs"
    }
    assert len({chunk.id for chunk in chunks}) == 1


@pytest.mark.anyio
@pytest.mark.parametrize("terminal_parts", [None, []])
async def test_chat_stream_dispatches_tool_call_on_empty_terminal_chunk(terminal_parts):
    stream = AsyncChunks(
        [
            response([part(thought=True, text="Calling tool")], finish_reason=None),
            response(
                [part(function_call=part(name="ask_user", args={"questions": []}))],
                finish_reason=None,
            ),
            SimpleNamespace(
                candidates=[
                    part(
                        content=part(parts=terminal_parts)
                        if terminal_parts is not None
                        else None,
                        finish_reason="STOP",
                    )
                ],
                usage_metadata=part(
                    prompt_token_count=7, candidates_token_count=3, total_token_count=10
                ),
            ),
        ]
    )
    with patch("google.genai.Client", return_value=build_client(stream=stream)):
        chunks = [
            chunk
            async for chunk in build_adapter().chat_stream(
                [Message(role=MessageRole.USER, content="Hi")]
            )
        ]

    assert chunks[-1].finish_reason is FinishReason.TOOL_CALLS
    assert chunks[-1].delta.tool_calls[0].function.name == "ask_user"
    assert chunks[-1].usage.total_tokens == 10


@pytest.mark.anyio
@pytest.mark.parametrize(
    "reason, expected",
    [("MAX_TOKENS", FinishReason.LENGTH), ("SAFETY", FinishReason.CONTENT_FILTER)],
)
async def test_chat_stream_does_not_dispatch_tool_on_abnormal_finish(reason, expected):
    stream = AsyncChunks(
        [
            response(
                [part(function_call=part(name="ask_user", args={}))], finish_reason=None
            ),
            SimpleNamespace(
                candidates=[part(content=None, finish_reason=reason)],
                usage_metadata=None,
            ),
        ]
    )
    with patch("google.genai.Client", return_value=build_client(stream=stream)):
        chunks = [
            chunk
            async for chunk in build_adapter().chat_stream(
                [Message(role=MessageRole.USER, content="Hi")]
            )
        ]

    assert chunks[-1].finish_reason is expected
    assert chunks[-1].delta.tool_calls is None


@pytest.mark.anyio
async def test_chat_stream_can_be_closed_after_first_chunk():
    stream = AsyncChunks(
        [
            response([part(thought=False, text="first")], finish_reason=None),
            response([part(thought=False, text="second")], finish_reason="STOP"),
        ]
    )
    client = build_client(stream=stream)
    generator = build_adapter().chat_stream(
        [Message(role=MessageRole.USER, content="Hi")]
    )

    with patch("google.genai.Client", return_value=client):
        first = await anext(generator)
        await generator.aclose()

    assert first.delta.content == "first"
    assert stream.requested == 1


@pytest.mark.anyio
@pytest.mark.parametrize("mode", ["chat", "terminal", "usage_only"])
async def test_nullable_sdk_usage_does_not_abort_response(mode):
    from google.genai.types import GenerateContentResponseUsageMetadata

    metadata = GenerateContentResponseUsageMetadata(
        prompt_token_count=7,
        candidates_token_count=None,
        total_token_count=7,
        cached_content_token_count=None,
    )
    provider_response = response([part(text="answer")], usage=False)
    provider_response.usage_metadata = metadata
    if mode == "usage_only":
        provider_response.candidates = []
    client = build_client(
        result=provider_response, stream=AsyncChunks([provider_response])
    )
    with patch("google.genai.Client", return_value=client):
        if mode == "chat":
            usage = (
                await build_adapter().chat(
                    [Message(role=MessageRole.USER, content="Hi")]
                )
            ).usage
        else:
            chunks = [
                chunk
                async for chunk in build_adapter().chat_stream(
                    [Message(role=MessageRole.USER, content="Hi")]
                )
            ]
            usage = chunks[-1].usage

    assert usage.prompt_tokens == 7
    assert usage.total_input_tokens == 7
    assert usage.completion_tokens == 0
    assert usage.cache_read_tokens == 0
    assert usage.total_tokens == 7


@pytest.mark.anyio
async def test_chat_stream_captures_usage_metadata_from_terminal_chunk():
    stream = AsyncChunks(
        [
            response([part(thought=False, text="answer")], finish_reason="STOP"),
        ]
    )
    client = build_client(stream=stream)

    with patch("google.genai.Client", return_value=client):
        chunks = [
            chunk
            async for chunk in build_adapter().chat_stream(
                [Message(role=MessageRole.USER, content="Hi")]
            )
        ]

    assert chunks[-1].finish_reason is FinishReason.STOP
    assert chunks[-1].usage.model_dump() == {
        "prompt_tokens": 7,
        "completion_tokens": 3,
        "total_tokens": 10,
        "cache_read_tokens": 5,
        "cache_creation_tokens": 0,
        "total_input_tokens": 7,
    }
