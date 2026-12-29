from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.llm.adapters.chat.openai_responses_adapter import OpenAIResponsesAdapter
from app.llm.types import (
    FinishReason,
    FunctionDefinition,
    Message,
    MessageRole,
    ToolDefinition,
)
from app.services.harness_runtime import to_app_message, to_core_message


@pytest.mark.anyio
async def test_responses_stream_replays_tool_and_opaque_reasoning_through_harness(
    monkeypatch,
):
    model = SimpleNamespace(
        provider="openai_responses",
        id="model-a",
        model_id="gpt-6.2-sol",
        base_url=None,
        api_key="fake",
        default_params={"reasoning_effort": "high"},
        config={},
        max_output_tokens=8192,
    )
    adapter = OpenAIResponsesAdapter(model)
    reasoning = {
        "type": "reasoning",
        "id": "rs_1",
        "summary": [],
        "encrypted_content": "opaque",
    }
    function = {
        "type": "function_call",
        "id": "fc_1",
        "call_id": "call_1",
        "name": "lookup",
        "arguments": '{"q":"test"}',
    }
    first_response = {
        "id": "resp_1",
        "status": "completed",
        "output": [reasoning, function],
        "usage": {"input_tokens": 5, "output_tokens": 4},
    }

    async def stream():
        yield SimpleNamespace(
            type="response.reasoning_summary_text.delta", delta="Checking."
        )
        yield SimpleNamespace(
            type="response.output_item.added", item=SimpleNamespace(**function)
        )
        yield SimpleNamespace(type="response.completed", response=first_response)

    answer = {
        "id": "resp_2",
        "status": "completed",
        "output": [
            {
                "type": "message",
                "role": "assistant",
                "content": [{"type": "output_text", "text": "Found it."}],
            }
        ],
    }
    create = AsyncMock(side_effect=[stream(), answer])
    client = SimpleNamespace(
        responses=SimpleNamespace(create=create), close=AsyncMock()
    )
    monkeypatch.setattr(adapter, "_client", AsyncMock(return_value=client))
    user = Message(role=MessageRole.USER, content="Find it")
    tools = [
        ToolDefinition(
            function=FunctionDefinition(name="lookup", parameters={"type": "object"})
        )
    ]

    chunks = [chunk async for chunk in adapter.chat_stream([user], tools)]
    assert chunks[0].delta.reasoning_content == "Checking."
    assert chunks[1].delta.tool_call_starts[0].id == "call_1"
    final = chunks[-1]
    assert final.finish_reason is FinishReason.TOOL_CALLS
    assert final.usage.total_tokens == 9
    assistant = to_app_message(
        to_core_message(
            Message(
                role=MessageRole.ASSISTANT,
                tool_calls=final.delta.tool_calls,
                provider_parts=final.provider_parts,
            )
        )
    )
    tool_result = Message(
        role=MessageRole.TOOL, content="result", tool_call_id="call_1"
    )
    result = await adapter.chat([user, assistant, tool_result], tools)

    assert result.content == "Found it."
    sent = create.await_args.kwargs
    assert sent["store"] is False
    assert sent["include"] == ["reasoning.encrypted_content"]
    assert sent["max_output_tokens"] == 8192
    assert sent["reasoning"] == {"effort": "high", "summary": "auto"}
    assert sent["input"][1:] == [
        reasoning,
        function,
        {"type": "function_call_output", "call_id": "call_1", "output": "result"},
    ]

    other = OpenAIResponsesAdapter(SimpleNamespace(**(vars(model) | {"id": "model-b"})))
    assert reasoning not in other._response_input([user, assistant, tool_result])
