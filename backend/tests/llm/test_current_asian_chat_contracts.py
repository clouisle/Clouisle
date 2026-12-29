import json
from types import SimpleNamespace

import httpx
import pytest
from openai import AsyncOpenAI

from app.llm.adapters.chat.baichuan_adapter import BaichuanAdapter
from app.llm.adapters.chat.deepseek_adapter import DeepSeekAdapter
from app.llm.adapters.chat.moonshot_adapter import MoonshotAdapter
from app.llm.adapters.chat.zhipu_adapter import ZhipuAdapter
from app.llm.errors import InvalidRequestError
from app.llm.types import (
    ContentPart,
    ContentType,
    FileContent,
    FunctionDefinition,
    Message,
    MessageRole,
    ToolDefinition,
)


def model(model_id, default_params=None, base_url=None):
    return SimpleNamespace(
        model_id=model_id,
        api_key="test",
        base_url=base_url,
        config={},
        default_params=default_params or {},
        max_output_tokens=None,
    )


def install_sdk_transport(monkeypatch):
    requests = []

    def handle_request(request):
        body = json.loads(request.content)
        requests.append(body)
        return httpx.Response(
            200,
            json={
                "id": "response-test",
                "object": "chat.completion",
                "created": 0,
                "model": body["model"],
                "choices": [
                    {
                        "index": 0,
                        "finish_reason": "stop",
                        "message": {"role": "assistant", "content": "OK"},
                    }
                ],
            },
        )

    def create_client(**kwargs):
        transport = httpx.MockTransport(handle_request)
        return AsyncOpenAI(**kwargs, http_client=httpx.AsyncClient(transport=transport))

    monkeypatch.setattr("openai.AsyncOpenAI", create_client)
    return requests


@pytest.mark.anyio
async def test_deepseek_canonical_effort_and_full_assistant_tool_history(monkeypatch):
    requests = install_sdk_transport(monkeypatch)
    adapter = DeepSeekAdapter(model("deepseek-flash", {"reasoning_effort": "minimal"}))
    messages = [
        Message(role=MessageRole.USER, content="A question"),
        Message(
            role=MessageRole.ASSISTANT,
            content="Earlier answer",
            reasoning_content="Earlier thinking",
        ),
        Message(role=MessageRole.ASSISTANT, content="Imported plain answer"),
        Message(role=MessageRole.USER, content="A follow-up"),
    ]
    tools = [ToolDefinition(function=FunctionDefinition(name="lookup"))]
    await adapter.chat(messages, tools=tools)

    request = requests[0]
    assert request["reasoning_effort"] == "low"
    assert "thinking" not in request
    assert request["messages"][1]["reasoning_content"] == "Earlier thinking"
    assert request["messages"][2]["reasoning_content"] == ""


@pytest.mark.parametrize(
    ("model_id", "settings", "base_url", "wire_id", "wire_thinking", "wire_effort"),
    [
        ("deepseek-chat", {}, None, "deepseek-flash", "disabled", None),
        ("deepseek-reasoner", {}, None, "deepseek-flash", "enabled", None),
        ("deepseek-v4-flash", {}, None, "deepseek-v4-flash", None, None),
        (
            "deepseek-reasoner",
            {},
            "https://other.test",
            "deepseek-reasoner",
            "disabled",
            None,
        ),
        (
            "deepseek-v4-pro",
            {"reasoning_effort": "none"},
            None,
            "deepseek-v4-pro",
            None,
            "none",
        ),
        (
            "deepseek-v4-pro",
            {"thinking": False, "reasoning_effort": "high"},
            None,
            "deepseek-v4-pro",
            "disabled",
            None,
        ),
        (
            "deepseek-v4-pro",
            {"thinking": {"type": "enabled", "effort": "ultra"}},
            None,
            "deepseek-v4-pro",
            "enabled",
            "max",
        ),
    ],
)
def test_deepseek_preserves_explicit_mode_and_supported_model_ids(
    model_id, settings, base_url, wire_id, wire_thinking, wire_effort
):
    adapter = DeepSeekAdapter(model(model_id, settings, base_url))
    request = adapter._request_params([], None)
    assert request["model"] == wire_id
    assert (request["extra_body"] or {}).get("thinking") == (
        {"type": wire_thinking} if wire_thinking else None
    )
    assert request.get("reasoning_effort") == wire_effort


@pytest.mark.anyio
async def test_kimi_k3_wire_uses_effort_without_legacy_controls(monkeypatch):
    requests = install_sdk_transport(monkeypatch)
    adapter = MoonshotAdapter(
        model(
            "kimi-k3.1-pro",
            {
                "thinking": False,
                "reasoning_effort": "low",
                "temperature": 0.4,
                "top_p": 0.55,
                "max_tokens": 16000,
                "extra_body": {"thinking": {"type": "disabled"}, "n": 2},
            },
        )
    )
    messages = [
        Message(role=MessageRole.USER, content="Hello"),
        Message(role=MessageRole.ASSISTANT, content="Hi", reasoning_content="Think"),
        Message(role=MessageRole.USER, content="Continue"),
    ]
    await adapter.chat(messages)

    request = requests[0]
    assert request["reasoning_effort"] == "low"
    assert request["max_completion_tokens"] == 16000
    assert request["messages"][1]["reasoning_content"] == "Think"
    assert not {"thinking", "temperature", "top_p", "max_tokens", "n"} & request.keys()


@pytest.mark.anyio
async def test_glm_wire_preserves_reasoning_and_serializes_native_file(monkeypatch):
    requests = install_sdk_transport(monkeypatch)
    adapter = ZhipuAdapter(
        model(
            "glm-5.4",
            {
                "thinking": {"type": "disabled", "clear_thinking": False},
                "reasoning_effort": "low",
            },
        )
    )
    messages = [
        Message(
            role=MessageRole.ASSISTANT, content="Earlier", reasoning_content="Think"
        ),
        Message(
            role=MessageRole.USER,
            content=[
                ContentPart(
                    type=ContentType.FILE,
                    file=FileContent(
                        base64="cGRm",
                        mime_type="application/pdf",
                        filename="document.pdf",
                    ),
                ),
            ],
        ),
    ]
    tools = [ToolDefinition(function=FunctionDefinition(name="lookup"))]
    await adapter.chat(messages, tools=tools)

    request = requests[0]
    assert request["thinking"] == {"type": "enabled", "clear_thinking": False}
    assert request["reasoning_effort"] == "low"
    assert request["messages"][0]["reasoning_content"] == "Think"
    assert request["messages"][1]["content"] == [
        {
            "type": "file",
            "file": {
                "file_data": "data:application/pdf;base64,cGRm",
                "filename": "document.pdf",
            },
        },
    ]
    stream = adapter._build_request(messages, tools, stream=True)
    assert stream["extra_body"]["tool_stream"] is True


@pytest.mark.parametrize(
    ("model_id", "effort", "expected"),
    [
        ("glm-5.2", "minimal", "none"),
        ("glm-5.2", "low", "high"),
        ("glm-5.2", "xhigh", "max"),
        ("glm-5.3-flash", "high", "high"),
        ("glm-5.1", "high", None),
    ],
)
def test_glm_effort_depends_on_model(model_id, effort, expected):
    adapter = ZhipuAdapter(model(model_id, {"reasoning_effort": effort}))
    request = adapter._build_request([], None, stream=False)
    assert request.get("reasoning_effort") == expected


def test_baichuan_m3_sends_native_budget_without_effort():
    adapter = BaichuanAdapter(
        model(
            "Baichuan-M3",
            {
                "max_tokens": 4096,
                "thinking": {"enabled": True, "budget_tokens": 2048},
                "reasoning_effort": "high",
            },
        )
    )
    request = adapter._build_request([], None, stream=True)
    assert request["extra_body"] == {"thinking": {"budget_tokens": 2048}}
    assert "reasoning_effort" not in request

    with pytest.raises(InvalidRequestError, match="lower than max_tokens"):
        adapter._build_request([], None, stream=False, thinking={"budget_tokens": 4096})
