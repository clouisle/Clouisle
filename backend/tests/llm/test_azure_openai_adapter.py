import json
from types import SimpleNamespace
from unittest.mock import patch

import httpx2
import openai
import pytest

from app.llm.adapters.chat.azure_openai_adapter import AzureOpenAIAdapter
from app.llm.types import Message, MessageRole


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("base_url", "api_version", "expected_path", "expected_version"),
    [
        (
            "https://example.openai.azure.com",
            None,
            "/openai/v1/chat/completions",
            None,
        ),
        (
            "https://example.openai.azure.com/openai/v1/",
            "2024-10-21",
            "/openai/v1/chat/completions",
            None,
        ),
        (
            "https://example.openai.azure.com",
            "2024-10-21",
            "/openai/deployments/my-deployment/chat/completions",
            "2024-10-21",
        ),
    ],
)
async def test_azure_sdk_routes_chat_and_uses_deployment_name(
    base_url, api_version, expected_path, expected_version
):
    requests = []

    def fake_response(request):
        requests.append(request)
        return httpx2.Response(
            200,
            json={
                "id": "response-1",
                "object": "chat.completion",
                "created": 1,
                "model": "gpt-5.4",
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": "ok"},
                        "finish_reason": "stop",
                    }
                ],
            },
        )

    fixtures = (openai.AsyncOpenAI, openai.AsyncAzureOpenAI)
    mock_http = httpx2.AsyncClient(transport=httpx2.MockTransport(fake_response))
    adapter = AzureOpenAIAdapter(
        SimpleNamespace(
            model_id="gpt-5.4",
            api_key="test-key",
            base_url=base_url,
            config={"deployment_name": "my-deployment", "api_version": api_version},
            default_params={
                "reasoning_effort": "high",
                "temperature": 0.5,
                "max_tokens": 600,
            },
        )
    )

    with (
        patch(
            "openai.AsyncOpenAI",
            side_effect=lambda **kwargs: fixtures[0](**kwargs, http_client=mock_http),
        ),
        patch(
            "openai.AsyncAzureOpenAI",
            side_effect=lambda **kwargs: fixtures[1](**kwargs, http_client=mock_http),
        ),
    ):
        result = await adapter.chat([Message(role=MessageRole.USER, content="hi")])

    assert result.content == "ok"
    request = requests[0]
    assert request.url.path == expected_path
    assert request.url.params.get("api-version") == expected_version
    assert json.loads(request.content) == {
        "model": "my-deployment",
        "messages": [{"role": "user", "content": "hi"}],
        "reasoning_effort": "high",
        "max_completion_tokens": 600,
    }
