"""Gemini GenerateContent protocol regressions using real SDK-shaped objects.

The fake client only replaces the network transport; responses, usage and
prompt feedback are constructed from ``google.genai.types`` so request/response
validation follows the installed SDK.
"""

from __future__ import annotations

import base64
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from google.genai import types

from app.llm.adapters.chat.gemini_adapter import GeminiAdapter
from app.llm.errors import InvalidRequestError, ProviderError
from app.llm.types import (
    FinishReason,
    FunctionCall,
    Message,
    MessageRole,
    StopReason,
    ToolCall,
)


def build_adapter(**overrides):
    values = {
        "provider": "gemini",
        "model_id": "gemini-3-pro-preview",
        "api_key": "test-key",
        "base_url": None,
        "config": {},
        "default_params": {},
        "max_output_tokens": None,
    }
    values.update(overrides)
    return GeminiAdapter(SimpleNamespace(**values))


class ErrorStream:
    def __init__(self, error):
        self.error = error

    def __aiter__(self):
        return self

    async def __anext__(self):
        raise self.error


class FakeClient:
    def __init__(self, *, result=None, stream=None, error=None):
        models = SimpleNamespace(
            generate_content=AsyncMock(return_value=result, side_effect=error),
            generate_content_stream=AsyncMock(return_value=stream, side_effect=error),
        )
        self.aio = SimpleNamespace(models=models, aclose=AsyncMock())


def install_client(monkeypatch, client):
    monkeypatch.setattr("google.genai.Client", lambda **kwargs: client)
    return client


def single_chunk_stream(*responses):
    async def iterate():
        for response in responses:
            yield response

    return iterate()


def sdk_response(parts, *, finish_reason, usage=None, prompt_feedback=None):
    return types.GenerateContentResponse(
        candidates=[
            types.Candidate(
                content=types.Content(role="model", parts=list(parts)),
                finish_reason=finish_reason,
            )
        ]
        if parts is not None
        else [],
        usage_metadata=usage,
        prompt_feedback=prompt_feedback,
    )


def function_part(name, *, args=None, provider_id=None, signature=None):
    return types.Part(
        function_call=types.FunctionCall(
            id=provider_id,
            name=name,
            args=args if args is not None else {},
        ),
        thought_signature=signature,
    )


async def collect(adapter, messages, **kwargs):
    return [chunk async for chunk in adapter.chat_stream(messages, **kwargs)]


@pytest.mark.anyio
@pytest.mark.parametrize("streaming", [False, True])
async def test_parallel_calls_preserve_provider_ids_signature_and_order(
    monkeypatch, streaming
):
    signature = b"\x00\xffgemini-signature"
    provider_response = sdk_response(
        [
            types.Part(thought=True, text="thinking"),
            function_part(
                "lookup",
                args={"query": "a"},
                provider_id="gemini-call-1",
                signature=signature,
            ),
            function_part(
                "lookup",
                args={"query": "b"},
                provider_id="gemini-call-2",
            ),
            types.Part(text="answer"),
        ],
        finish_reason=types.FinishReason.STOP,
    )
    client = install_client(
        monkeypatch,
        FakeClient(
            result=provider_response,
            stream=single_chunk_stream(provider_response),
        ),
    )
    adapter = build_adapter()
    messages = [Message(role=MessageRole.USER, content="search both")]

    if streaming:
        chunks = await collect(adapter, messages)
        calls = chunks[-1].delta.tool_calls
        assert chunks[-1].finish_reason is FinishReason.TOOL_CALLS
        assert chunks[-1].provider_parts is None
    else:
        response = await adapter.chat(messages)
        calls = response.tool_calls
        assert response.finish_reason is FinishReason.TOOL_CALLS
        assert response.provider_parts is None

    assert [call.function.name for call in calls] == ["lookup", "lookup"]
    assert [json.loads(call.function.arguments) for call in calls] == [
        {"query": "a"},
        {"query": "b"},
    ]
    assert [call.provider_id for call in calls] == ["gemini-call-1", "gemini-call-2"]
    assert calls[0].thought_signature == base64.b64encode(signature).decode("ascii")
    assert calls[1].thought_signature is None
    # Metadata is protocol-only and never leaks into tool arguments.
    for call in calls:
        assert set(json.loads(call.function.arguments)) == {"query"}

    # Persisted metadata survives the app JSON round trip.
    restored = [ToolCall.model_validate(call.model_dump()) for call in calls]
    assert restored[0].provider_id == "gemini-call-1"
    assert restored[0].thought_signature == calls[0].thought_signature

    # Replay: outputs must pair with the provider id even though the internal
    # ids generated by the adapter differ from the Gemini call ids.
    history = [
        Message(role=MessageRole.USER, content="search both"),
        Message(role=MessageRole.ASSISTANT, tool_calls=calls),
        Message(role=MessageRole.TOOL, content='{"hits": 1}', tool_call_id=calls[0].id),
        Message(role=MessageRole.TOOL, content='{"hits": 2}', tool_call_id=calls[1].id),
    ]
    _, contents = build_adapter()._convert_messages(history)

    assert contents[0] == {"role": "user", "parts": [{"text": "search both"}]}
    assistant_parts = contents[1]["parts"]
    assert [part["function_call"]["id"] for part in assistant_parts] == [
        "gemini-call-1",
        "gemini-call-2",
    ]
    replay_part = types.Part.model_validate(assistant_parts[0])
    assert replay_part.thought_signature == signature
    assert "thought_signature" not in assistant_parts[1]

    # Parallel responses are grouped in one user turn and keep their order.
    assert contents[2]["role"] == "user"
    assert contents[2]["parts"] == [
        {
            "function_response": {
                "name": "lookup",
                "response": {"hits": 1},
                "id": "gemini-call-1",
            }
        },
        {
            "function_response": {
                "name": "lookup",
                "response": {"hits": 2},
                "id": "gemini-call-2",
            }
        },
    ]
    for content in contents:
        types.Content.model_validate(content)
    assert client.aio.models.generate_content_stream.await_count == (
        1 if streaming else 0
    )


@pytest.mark.anyio
async def test_tool_result_payload_shapes_are_sdk_valid():
    adapter = build_adapter()
    call = ToolCall(
        id="internal-1",
        function=FunctionCall(name="lookup", arguments="{}"),
        provider_id="gemini-1",
        thought_signature="AQI=",
    )
    cases = [
        ('{"pages": [1, 2]}', {"pages": [1, 2]}),
        ("[1, 2]", {"result": [1, 2]}),
        ('"text"', {"result": "text"}),
        ("null", {"result": None}),
        ("42", {"result": 42}),
        ("plain result", {"result": "plain result"}),
        ("", {}),
    ]
    for content, expected in cases:
        _, contents = adapter._convert_messages(
            [
                Message(role=MessageRole.ASSISTANT, tool_calls=[call]),
                Message(
                    role=MessageRole.TOOL,
                    content=content,
                    tool_call_id=call.id,
                ),
            ]
        )
        part = contents[-1]["parts"][0]
        assert part["function_response"]["response"] == expected
        assert part["function_response"]["name"] == "lookup"
        assert part["function_response"]["id"] == "gemini-1"
        types.Part.model_validate(part)


@pytest.mark.anyio
async def test_streamed_parallel_calls_keep_chunk_order_and_signature(
    monkeypatch,
):
    signature = b"first-call-signature"
    chunks = single_chunk_stream(
        sdk_response(
            [
                function_part(
                    "first",
                    args={"n": 1},
                    provider_id="p1",
                    signature=signature,
                )
            ],
            finish_reason=None,
        ),
        sdk_response(
            [function_part("second", args={"n": 2}, provider_id="p2")],
            finish_reason=types.FinishReason.STOP,
        ),
    )
    install_client(monkeypatch, FakeClient(stream=chunks))

    result = await collect(
        build_adapter(), [Message(role=MessageRole.USER, content="two calls")]
    )
    terminal = result[-1]

    assert terminal.finish_reason is FinishReason.TOOL_CALLS
    assert [call.provider_id for call in terminal.delta.tool_calls] == ["p1", "p2"]
    assert terminal.delta.tool_calls[0].thought_signature == base64.b64encode(
        signature
    ).decode("ascii")
    assert terminal.delta.tool_calls[1].thought_signature is None


@pytest.mark.anyio
async def test_signature_on_non_function_part_is_not_reassigned(monkeypatch):
    """Only function-call parts are carried by ToolCall metadata.

    Gemini may place a signature on an empty text part; that exact Part is not
    representable in ToolCall, so it must not be moved onto an unrelated call.
    """
    provider_response = sdk_response(
        [
            types.Part(text="", thought_signature=b"non-function-signature"),
            function_part("lookup", provider_id="p1"),
        ],
        finish_reason=types.FinishReason.STOP,
    )
    install_client(monkeypatch, FakeClient(result=provider_response))

    response = await build_adapter().chat(
        [Message(role=MessageRole.USER, content="hi")]
    )

    assert response.tool_calls[0].provider_id == "p1"
    assert response.tool_calls[0].thought_signature is None
    assert response.provider_parts == [
        {
            "text": "",
            "thought_signature": base64.b64encode(b"non-function-signature").decode(
                "ascii"
            ),
        },
        {"function_call": {"name": "lookup", "args": {}, "id": "p1"}},
    ]


@pytest.mark.anyio
async def test_exact_non_function_signature_parts_replay_verbatim(monkeypatch):
    part_signature = b"\x01part-signature"
    call_signature = b"\x02call-signature"
    provider_response = sdk_response(
        [
            types.Part(text="", thought_signature=part_signature),
            function_part(
                "lookup",
                args={"q": "x"},
                provider_id="p1",
                signature=call_signature,
            ),
        ],
        finish_reason=types.FinishReason.STOP,
    )
    install_client(monkeypatch, FakeClient(result=provider_response))
    adapter = build_adapter()

    response = await adapter.chat([Message(role=MessageRole.USER, content="hi")])

    assert response.tool_calls[0].thought_signature == base64.b64encode(
        call_signature
    ).decode("ascii")
    assert response.provider_parts == [
        {
            "text": "",
            "thought_signature": base64.b64encode(part_signature).decode("ascii"),
        },
        {
            "function_call": {"name": "lookup", "args": {"q": "x"}, "id": "p1"},
            "thought_signature": base64.b64encode(call_signature).decode("ascii"),
        },
    ]

    _, contents = adapter._convert_messages(
        [
            Message(role=MessageRole.USER, content="hi"),
            Message(
                role=MessageRole.ASSISTANT,
                content=response.content,
                reasoning_content=response.reasoning_content,
                tool_calls=response.tool_calls,
                provider_parts=response.provider_parts,
            ),
            Message(
                role=MessageRole.TOOL,
                name="lookup",
                content='{"hits": 1}',
                tool_call_id=response.tool_calls[0].id,
            ),
        ]
    )

    assert contents[1] == {"role": "model", "parts": response.provider_parts}
    replay_content = types.Content.model_validate(contents[1])
    assert replay_content.parts[0].thought_signature == part_signature
    assert replay_content.parts[1].thought_signature == call_signature
    assert replay_content.parts[1].function_call.id == "p1"
    # Exact replay is authoritative; normal parts are not emitted twice.
    assert len(replay_content.parts) == 2


@pytest.mark.anyio
async def test_thought_signature_text_part_replays_without_duplication(
    monkeypatch,
):
    signature = b"thought-signature"
    provider_response = sdk_response(
        [
            types.Part(
                thought=True,
                text="reasoning",
                thought_signature=signature,
            ),
            function_part("lookup", provider_id="p1"),
        ],
        finish_reason=types.FinishReason.STOP,
    )
    install_client(monkeypatch, FakeClient(result=provider_response))
    adapter = build_adapter()

    response = await adapter.chat([Message(role=MessageRole.USER, content="hi")])
    assert response.reasoning_content == "reasoning"
    assert response.provider_parts[0] == {
        "thought": True,
        "text": "reasoning",
        "thought_signature": base64.b64encode(signature).decode("ascii"),
    }

    _, contents = adapter._convert_messages(
        [
            Message(role=MessageRole.USER, content="hi"),
            Message(
                role=MessageRole.ASSISTANT,
                reasoning_content=response.reasoning_content,
                tool_calls=response.tool_calls,
                provider_parts=response.provider_parts,
            ),
        ]
    )
    parts = contents[1]["parts"]
    assert parts == response.provider_parts
    assert [part.get("thought") for part in parts] == [True, None]


@pytest.mark.anyio
async def test_streamed_non_function_signature_emits_exact_parts(monkeypatch):
    signature = b"stream-part-signature"
    stream = single_chunk_stream(
        sdk_response(
            [types.Part(text="", thought_signature=signature)],
            finish_reason=None,
        ),
        sdk_response(
            [function_part("lookup", args={"q": 1}, provider_id="p1")],
            finish_reason=types.FinishReason.STOP,
        ),
    )
    install_client(monkeypatch, FakeClient(stream=stream))

    chunks = await collect(
        build_adapter(), [Message(role=MessageRole.USER, content="hi")]
    )
    terminal = chunks[-1]

    expected = [
        {
            "text": "",
            "thought_signature": base64.b64encode(signature).decode("ascii"),
        },
        {"function_call": {"name": "lookup", "args": {"q": 1}, "id": "p1"}},
    ]
    assert terminal.provider_parts == expected
    # Only the terminal chunk carries the replay payload.
    assert all(chunk.provider_parts is None for chunk in chunks[:-1])

    _, contents = build_adapter()._convert_messages(
        [
            Message(role=MessageRole.USER, content="hi"),
            Message(
                role=MessageRole.ASSISTANT,
                tool_calls=terminal.delta.tool_calls,
                provider_parts=terminal.provider_parts,
            ),
        ]
    )
    assert contents[1] == {"role": "model", "parts": expected}
    types.Content.model_validate(contents[1])


@pytest.mark.anyio
async def test_provider_parts_keep_calls_around_signed_text_part(monkeypatch):
    """Complete ordered parts: calls before and after a signed text part."""
    signature = b"middle-signature"
    provider_response = sdk_response(
        [
            function_part("first", provider_id="p1"),
            types.Part(text="", thought_signature=signature),
            function_part("second", provider_id="p2"),
        ],
        finish_reason=types.FinishReason.STOP,
    )
    install_client(monkeypatch, FakeClient(result=provider_response))
    adapter = build_adapter()

    response = await adapter.chat([Message(role=MessageRole.USER, content="two calls")])
    assert [call.provider_id for call in response.tool_calls] == ["p1", "p2"]

    expected = [
        {"function_call": {"name": "first", "args": {}, "id": "p1"}},
        {
            "text": "",
            "thought_signature": base64.b64encode(signature).decode("ascii"),
        },
        {"function_call": {"name": "second", "args": {}, "id": "p2"}},
    ]
    assert response.provider_parts == expected

    _, contents = adapter._convert_messages(
        [
            Message(role=MessageRole.USER, content="two calls"),
            Message(
                role=MessageRole.ASSISTANT,
                tool_calls=response.tool_calls,
                provider_parts=response.provider_parts,
            ),
        ]
    )
    assert contents[1] == {"role": "model", "parts": expected}
    types.Content.model_validate(contents[1])


def test_tool_result_rewritten_id_never_guesses_provider_id():
    adapter = build_adapter()
    call = ToolCall(
        id="internal-1",
        function=FunctionCall(name="lookup", arguments="{}"),
        provider_id="gemini-1",
    )
    # The resumed run lost/rewrote the internal id but kept the tool name.
    _, contents = adapter._convert_messages(
        [
            Message(role=MessageRole.ASSISTANT, tool_calls=[call]),
            Message(
                role=MessageRole.TOOL,
                name="lookup",
                content="{}",
                tool_call_id="rewritten-id",
            ),
        ]
    )
    assert contents[-1]["parts"][0]["function_response"] == {
        "name": "lookup",
        "response": {},
    }


def test_tool_result_missing_name_fails_explicitly():
    adapter = build_adapter()
    with pytest.raises(InvalidRequestError, match="missing a function name"):
        adapter._convert_messages(
            [
                Message(
                    role=MessageRole.TOOL,
                    content="{}",
                    tool_call_id="unknown-call",
                )
            ]
        )


def test_tool_result_ambiguous_name_never_guesses_provider_id():
    adapter = build_adapter()
    calls = [
        ToolCall(
            id="internal-1",
            function=FunctionCall(name="lookup", arguments="{}"),
            provider_id="gemini-1",
        ),
        ToolCall(
            id="internal-2",
            function=FunctionCall(name="lookup", arguments="{}"),
            provider_id="gemini-2",
        ),
    ]
    _, contents = adapter._convert_messages(
        [
            Message(role=MessageRole.ASSISTANT, tool_calls=calls),
            Message(
                role=MessageRole.TOOL,
                name="lookup",
                content="{}",
                tool_call_id="unknown-id",
            ),
        ]
    )
    assert contents[-1]["parts"][0]["function_response"] == {
        "name": "lookup",
        "response": {},
    }


def test_multiple_system_instructions_are_joined_in_order():
    adapter = build_adapter()
    _, contents = adapter._convert_messages(
        [
            Message(role=MessageRole.SYSTEM, content="first policy"),
            Message(role=MessageRole.SYSTEM, content="second policy"),
            Message(role=MessageRole.SYSTEM, content="third policy"),
            Message(role=MessageRole.USER, content="hi"),
        ]
    )
    system, _ = adapter._convert_messages(
        [
            Message(role=MessageRole.SYSTEM, content="first policy"),
            Message(role=MessageRole.SYSTEM, content="second policy"),
            Message(role=MessageRole.SYSTEM, content="third policy"),
            Message(role=MessageRole.USER, content="hi"),
        ]
    )
    assert system == "first policy\n\nsecond policy\n\nthird policy"
    assert contents == [{"role": "user", "parts": [{"text": "hi"}]}]


@pytest.mark.anyio
@pytest.mark.parametrize("streaming", [False, True])
async def test_json_schema_uses_sdk_response_json_schema(monkeypatch, streaming):
    schema = {
        "type": "object",
        "properties": {"value": {"oneOf": [{"type": "integer"}, {"type": "string"}]}},
        "required": ["value"],
        "additionalProperties": False,
    }
    provider_response = sdk_response(
        [types.Part(text='{"value": 1}')],
        finish_reason=types.FinishReason.STOP,
    )
    client = install_client(
        monkeypatch,
        FakeClient(
            result=provider_response,
            stream=single_chunk_stream(provider_response),
        ),
    )
    adapter = build_adapter()
    response_format = {
        "type": "json_schema",
        "json_schema": {"name": "answer", "schema": schema},
    }
    messages = [Message(role=MessageRole.USER, content="return json")]

    if streaming:
        await collect(adapter, messages, response_format=response_format)
        request = client.aio.models.generate_content_stream.await_args.kwargs
    else:
        await adapter.chat(messages, response_format=response_format)
        request = client.aio.models.generate_content.await_args.kwargs

    assert request["config"]["response_json_schema"] == schema
    assert request["config"]["response_mime_type"] == "application/json"
    assert "response_schema" not in request["config"]
    # The raw JSON Schema contains oneOf/addtionalProperties keys the SDK's
    # Schema model rejects; response_json_schema must still validate.
    types.GenerateContentConfig.model_validate(request["config"])


@pytest.mark.anyio
@pytest.mark.parametrize("streaming", [False, True])
async def test_usage_includes_thought_tokens(monkeypatch, streaming):
    usage = types.GenerateContentResponseUsageMetadata(
        prompt_token_count=10,
        candidates_token_count=3,
        thoughts_token_count=4,
        tool_use_prompt_token_count=2,
        total_token_count=19,
        cached_content_token_count=1,
    )
    provider_response = sdk_response(
        [types.Part(text="answer")],
        finish_reason=types.FinishReason.STOP,
        usage=usage,
    )
    install_client(
        monkeypatch,
        FakeClient(
            result=provider_response,
            stream=single_chunk_stream(provider_response),
        ),
    )
    adapter = build_adapter()
    messages = [Message(role=MessageRole.USER, content="hi")]

    if streaming:
        chunks = await collect(adapter, messages)
        result_usage = chunks[-1].usage
    else:
        result_usage = (await adapter.chat(messages)).usage

    assert result_usage.prompt_tokens == 10
    assert result_usage.completion_tokens == 7  # candidates + thoughts
    assert result_usage.total_tokens == 19
    assert result_usage.total_input_tokens == 12  # prompt + tool results
    assert result_usage.cache_read_tokens == 1


@pytest.mark.parametrize(
    ("provider_reason", "expected"),
    [
        (types.FinishReason.STOP, FinishReason.STOP),
        (types.FinishReason.MAX_TOKENS, FinishReason.LENGTH),
        (types.FinishReason.SAFETY, FinishReason.CONTENT_FILTER),
        (types.FinishReason.RECITATION, FinishReason.CONTENT_FILTER),
        (types.FinishReason.BLOCKLIST, FinishReason.CONTENT_FILTER),
        (types.FinishReason.PROHIBITED_CONTENT, FinishReason.CONTENT_FILTER),
        (types.FinishReason.SPII, FinishReason.CONTENT_FILTER),
        (types.FinishReason.IMAGE_SAFETY, FinishReason.CONTENT_FILTER),
        (types.FinishReason.MALFORMED_FUNCTION_CALL, FinishReason.ERROR),
        (types.FinishReason.UNEXPECTED_TOOL_CALL, FinishReason.ERROR),
        (types.FinishReason.LANGUAGE, FinishReason.ERROR),
        (types.FinishReason.OTHER, FinishReason.ERROR),
        (types.FinishReason.NO_IMAGE, FinishReason.ERROR),
        (types.FinishReason.IMAGE_OTHER, FinishReason.ERROR),
        (types.FinishReason.FINISH_REASON_UNSPECIFIED, FinishReason.ERROR),
        ("UNKNOWN", FinishReason.ERROR),
        (None, FinishReason.STOP),
    ],
)
def test_explicit_finish_reason_mapping(provider_reason, expected):
    adapter = build_adapter()
    assert adapter._map_finish_reason(provider_reason) is expected


@pytest.mark.anyio
@pytest.mark.parametrize("streaming", [False, True])
@pytest.mark.parametrize(
    ("provider_reason", "expected"),
    [
        (types.FinishReason.MAX_TOKENS, FinishReason.LENGTH),
        (types.FinishReason.SAFETY, FinishReason.CONTENT_FILTER),
        (types.FinishReason.MALFORMED_FUNCTION_CALL, FinishReason.ERROR),
        (types.FinishReason.UNEXPECTED_TOOL_CALL, FinishReason.ERROR),
        (types.FinishReason.OTHER, FinishReason.ERROR),
    ],
)
async def test_abnormal_finish_never_dispatches_tools(
    monkeypatch, streaming, provider_reason, expected
):
    provider_response = sdk_response(
        [function_part("ask_user", args={"questions": []}, provider_id="p1")],
        finish_reason=provider_reason,
    )
    install_client(
        monkeypatch,
        FakeClient(
            result=provider_response,
            stream=single_chunk_stream(provider_response),
        ),
    )
    adapter = build_adapter()
    messages = [Message(role=MessageRole.USER, content="hi")]

    if streaming:
        chunks = await collect(adapter, messages)
        assert chunks[-1].finish_reason is expected
        assert chunks[-1].delta.tool_calls is None
        assert all(chunk.delta.tool_calls is None for chunk in chunks)
        details = chunks[-1].stop_details
    else:
        response = await adapter.chat(messages)
        assert response.finish_reason is expected
        assert response.tool_calls is None
        details = response.stop_details

    assert details is not None
    assert details.raw == provider_reason.value
    assert details.reason is (
        StopReason.OTHER
        if expected is FinishReason.ERROR
        else StopReason(expected.value)
    )


@pytest.mark.anyio
@pytest.mark.parametrize("streaming", [False, True])
async def test_prompt_feedback_block_sets_content_filter(monkeypatch, streaming):
    feedback = types.GenerateContentResponsePromptFeedback(
        block_reason=types.BlockedReason.SAFETY,
        block_reason_message="blocked by safety",
    )
    blocked_response = types.GenerateContentResponse(
        candidates=[],
        prompt_feedback=feedback,
    )
    install_client(
        monkeypatch,
        FakeClient(
            result=blocked_response,
            stream=single_chunk_stream(blocked_response),
        ),
    )
    adapter = build_adapter()
    messages = [Message(role=MessageRole.USER, content="hi")]

    if streaming:
        chunks = await collect(adapter, messages)
        terminal = chunks[-1]
        assert terminal.finish_reason is FinishReason.CONTENT_FILTER
        assert terminal.delta.tool_calls is None
        details = terminal.stop_details
    else:
        response = await adapter.chat(messages)
        assert response.finish_reason is FinishReason.CONTENT_FILTER
        assert response.tool_calls is None
        details = response.stop_details

    assert details is not None
    assert details.reason is StopReason.CONTENT_FILTER
    assert details.raw == "SAFETY"


@pytest.mark.anyio
@pytest.mark.parametrize("streaming", [False, True])
async def test_client_is_closed_on_success(monkeypatch, streaming):
    provider_response = sdk_response(
        [types.Part(text="done")], finish_reason=types.FinishReason.STOP
    )
    client = install_client(
        monkeypatch,
        FakeClient(
            result=provider_response,
            stream=single_chunk_stream(provider_response),
        ),
    )
    adapter = build_adapter()
    messages = [Message(role=MessageRole.USER, content="hi")]

    if streaming:
        await collect(adapter, messages)
    else:
        await adapter.chat(messages)

    client.aio.aclose.assert_awaited_once()


@pytest.mark.anyio
@pytest.mark.parametrize("streaming", [False, True])
async def test_client_is_closed_on_provider_failure(monkeypatch, streaming):
    error = RuntimeError("provider failed")
    stream = ErrorStream(error) if streaming else None
    client = install_client(
        monkeypatch,
        FakeClient(
            stream=stream,
            error=error if not streaming else None,
        ),
    )
    if streaming:
        client.aio.models.generate_content_stream.side_effect = None
        client.aio.models.generate_content_stream.return_value = stream
    adapter = build_adapter()
    messages = [Message(role=MessageRole.USER, content="hi")]

    with pytest.raises(RuntimeError, match="provider failed"):
        if streaming:
            await collect(adapter, messages)
        else:
            await adapter.chat(messages)

    client.aio.aclose.assert_awaited_once()


@pytest.mark.anyio
async def test_stream_close_releases_stream_and_client(monkeypatch):
    provider_response = sdk_response(
        [types.Part(text="first")], finish_reason=types.FinishReason.STOP
    )

    class ClosableStream:
        def __init__(self):
            self._done = False
            self.aclose = AsyncMock()

        def __aiter__(self):
            return self

        async def __anext__(self):
            if self._done:
                raise StopAsyncIteration
            self._done = True
            return provider_response

    stream = ClosableStream()
    client = install_client(monkeypatch, FakeClient(stream=stream))
    generator = build_adapter().chat_stream(
        [Message(role=MessageRole.USER, content="hi")]
    )

    first = await anext(generator)
    assert first.delta.content == "first"
    await generator.aclose()

    stream.aclose.assert_awaited_once()
    client.aio.aclose.assert_awaited_once()


@pytest.mark.anyio
async def test_incomplete_stream_with_calls_raises_provider_error(monkeypatch):
    stream = single_chunk_stream(
        sdk_response(
            [function_part("lookup", provider_id="p1")],
            finish_reason=None,
        )
    )
    install_client(monkeypatch, FakeClient(stream=stream))

    with pytest.raises(ProviderError, match="without a finish reason"):
        await collect(build_adapter(), [Message(role=MessageRole.USER, content="hi")])


@pytest.mark.anyio
async def test_early_close_with_pending_calls_does_not_raise(monkeypatch):
    pending = sdk_response(
        [function_part("lookup", provider_id="p1")],
        finish_reason=None,
    )

    class ClosableStream:
        def __init__(self):
            self._done = False
            self.aclose = AsyncMock()

        def __aiter__(self):
            return self

        async def __anext__(self):
            if self._done:
                raise StopAsyncIteration
            self._done = True
            return pending

    stream = ClosableStream()
    client = install_client(monkeypatch, FakeClient(stream=stream))
    generator = build_adapter().chat_stream(
        [Message(role=MessageRole.USER, content="hi")]
    )

    first = await anext(generator)
    assert first.delta.tool_call_starts[0].provider_id == "p1"
    await generator.aclose()

    stream.aclose.assert_awaited_once()
    client.aio.aclose.assert_awaited_once()


@pytest.mark.anyio
async def test_unspecified_finish_is_error_and_drops_tools(monkeypatch):
    provider_response = sdk_response(
        [function_part("lookup", provider_id="p1")],
        finish_reason=types.FinishReason.FINISH_REASON_UNSPECIFIED,
    )
    install_client(monkeypatch, FakeClient(result=provider_response))

    response = await build_adapter().chat(
        [Message(role=MessageRole.USER, content="hi")]
    )

    assert response.finish_reason is FinishReason.ERROR
    assert response.tool_calls is None


def test_media_mime_types_are_sdk_valid():
    from app.llm.types import (
        AudioContent,
        ContentPart,
        ContentType,
        ImageContent,
        VideoContent,
    )

    adapter = build_adapter()
    _, contents = adapter._convert_messages(
        [
            Message(
                role=MessageRole.USER,
                content=[
                    ContentPart(
                        type=ContentType.IMAGE,
                        image=ImageContent(base64="aW1n", format="jpg"),
                    ),
                    ContentPart(
                        type=ContentType.IMAGE,
                        image=ImageContent(
                            base64="data:image/webp;base64,d2VicA==",
                        ),
                    ),
                    ContentPart(
                        type=ContentType.AUDIO,
                        audio=AudioContent(base64="YXVkaW8="),
                    ),
                    ContentPart(
                        type=ContentType.VIDEO,
                        video=VideoContent(url="https://video.invalid/clip.mp4"),
                    ),
                    ContentPart(
                        type=ContentType.IMAGE,
                        image=ImageContent(url="https://img.invalid/photo.jpg"),
                    ),
                ],
            )
        ]
    )
    parts = contents[0]["parts"]
    assert parts[0]["inline_data"] == {
        "mime_type": "image/jpeg",
        "data": "aW1n",
    }
    assert parts[1]["inline_data"] == {
        "mime_type": "image/webp",
        "data": "d2VicA==",
    }
    assert parts[2]["inline_data"] == {
        "mime_type": "audio/mpeg",
        "data": "YXVkaW8=",
    }
    assert parts[3]["file_data"] == {
        "mime_type": "video/mp4",
        "file_uri": "https://video.invalid/clip.mp4",
    }
    assert parts[4]["file_data"] == {
        "mime_type": "image/jpeg",
        "file_uri": "https://img.invalid/photo.jpg",
    }
    for part in parts:
        types.Part.model_validate(part)


def test_url_media_without_extension_or_mime_fails_explicitly():
    from app.llm.types import ContentPart, ContentType, ImageContent

    adapter = build_adapter()
    with pytest.raises(
        InvalidRequestError,
        match="Unable to determine image MIME type for URL",
    ):
        adapter._convert_messages(
            [
                Message(
                    role=MessageRole.USER,
                    content=[
                        ContentPart(
                            type=ContentType.IMAGE,
                            image=ImageContent(url="https://cdn.invalid/asset"),
                        )
                    ],
                )
            ]
        )

    # An explicitly supplied format is evidence; the model default is not.
    _, contents = adapter._convert_messages(
        [
            Message(
                role=MessageRole.USER,
                content=[
                    ContentPart(
                        type=ContentType.IMAGE,
                        image=ImageContent(
                            url="https://cdn.invalid/asset", format="webp"
                        ),
                    )
                ],
            )
        ]
    )
    assert contents[0]["parts"][0]["file_data"] == {
        "mime_type": "image/webp",
        "file_uri": "https://cdn.invalid/asset",
    }

    _, contents = adapter._convert_messages(
        [
            Message(
                role=MessageRole.USER,
                content=[
                    ContentPart(
                        type=ContentType.IMAGE,
                        image=ImageContent(
                            url="https://cdn.invalid/asset",
                            mime_type="image/gif",
                        ),
                    )
                ],
            )
        ]
    )
    assert contents[0]["parts"][0]["file_data"]["mime_type"] == "image/gif"
