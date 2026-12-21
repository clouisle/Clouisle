"""
Tests for native embedding adapters and usage metering
"""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import httpx2
import pytest

from app.llm.adapters.embedding import (
    AzureOpenAIEmbeddingAdapter,
    GoogleEmbeddingAdapter,
    OpenAICompatibleEmbeddingAdapter,
    create_embedding_adapter,
)
from app.llm.types import EmbeddingResponse
from app.models.model import ModelProvider


@pytest.mark.asyncio
async def test_openai_compatible_embedding_adapter_captures_usage():
    config = SimpleNamespace(
        provider=ModelProvider.OPENAI,
        model_id="text-embedding-3-small",
        api_key="sk-test",
        base_url="https://api.openai.com/v1",
        config={},
    )
    adapter = create_embedding_adapter(config)
    assert isinstance(adapter, OpenAICompatibleEmbeddingAdapter)

    fake_response = SimpleNamespace(
        status_code=200,
        raise_for_status=MagicMock(),
        json=lambda: {
            "data": [
                {"index": 1, "embedding": [0.3, 0.4]},
                {"index": 0, "embedding": [0.1, 0.2]},
            ],
            "usage": {"prompt_tokens": 10, "total_tokens": 10},
        },
    )

    client_instance = AsyncMock()
    client_instance.post = AsyncMock(return_value=fake_response)
    client_instance.__aenter__.return_value = client_instance
    client_instance.__aexit__.return_value = None

    with patch(
        "app.llm.adapters.embedding.adapter.httpx2.AsyncClient",
        return_value=client_instance,
    ):
        result = await adapter.embed(["hello", "world"])

    assert isinstance(result, EmbeddingResponse)
    assert result.embeddings == [[0.1, 0.2], [0.3, 0.4]]
    assert result.usage.total_tokens == 10
    assert result.usage.prompt_tokens == 10
    fake_response.raise_for_status.assert_called_once()


@pytest.mark.asyncio
async def test_openai_compatible_embedding_adapter_propagates_http_error():
    config = SimpleNamespace(
        provider=ModelProvider.OPENAI,
        model_id="text-embedding-3-small",
        api_key="sk-test",
        base_url="https://api.openai.com/v1",
        config={},
    )
    adapter = create_embedding_adapter(config)

    request = httpx2.Request("POST", "https://api.openai.com/v1/embeddings")
    error_response = httpx2.Response(500, request=request)

    client_instance = AsyncMock()
    client_instance.post = AsyncMock(return_value=error_response)
    client_instance.__aenter__.return_value = client_instance
    client_instance.__aexit__.return_value = None

    with (
        patch(
            "app.llm.adapters.embedding.adapter.httpx2.AsyncClient",
            return_value=client_instance,
        ),
        pytest.raises(httpx2.HTTPStatusError),
    ):
        await adapter.embed(["test non 200"])


@pytest.mark.asyncio
async def test_openai_compatible_embedding_adapter_rejects_incompatible_payload():
    config = SimpleNamespace(
        provider=ModelProvider.OPENAI,
        model_id="text-embedding-3-small",
        api_key="sk-test",
        base_url="https://api.openai.com/v1",
        config={},
    )
    adapter = create_embedding_adapter(config)

    fake_response = SimpleNamespace(
        status_code=200,
        raise_for_status=MagicMock(),
        json=lambda: "unexpected-string-payload",
    )

    client_instance = AsyncMock()
    client_instance.post = AsyncMock(return_value=fake_response)
    client_instance.__aenter__.return_value = client_instance
    client_instance.__aexit__.return_value = None

    with (
        patch(
            "app.llm.adapters.embedding.adapter.httpx2.AsyncClient",
            return_value=client_instance,
        ),
        pytest.raises(ValueError, match="Incompatible embedding response"),
    ):
        await adapter.embed(["hello"])


@pytest.mark.asyncio
async def test_openai_compatible_embedding_adapter_rejects_cardinality_mismatch():
    config = SimpleNamespace(
        provider=ModelProvider.OPENAI,
        model_id="text-embedding-3-small",
        api_key="test-key",
        base_url="https://api.openai.com/v1",
        config={},
    )
    adapter = OpenAICompatibleEmbeddingAdapter(config)

    fake_response = SimpleNamespace(
        status_code=200,
        raise_for_status=MagicMock(),
        json=lambda: {
            "data": [{"embedding": [0.1], "index": 0}],
            "usage": {"prompt_tokens": 5, "total_tokens": 5},
        },
    )

    client_instance = AsyncMock()
    client_instance.post = AsyncMock(return_value=fake_response)
    client_instance.__aenter__.return_value = client_instance
    client_instance.__aexit__.return_value = None

    with (
        patch(
            "app.llm.adapters.embedding.adapter.httpx2.AsyncClient",
            return_value=client_instance,
        ),
        pytest.raises(ValueError, match="cardinality"),
    ):
        await adapter.embed(["text1", "text2"])


@pytest.mark.asyncio
async def test_openai_compatible_embedding_adapter_empty_input():
    config = SimpleNamespace(
        provider=ModelProvider.OPENAI,
        model_id="text-embedding-3-small",
        api_key="sk-test",
        base_url=None,
        config={},
    )
    adapter = create_embedding_adapter(config)
    result = await adapter.embed([])
    assert result.embeddings == []
    assert result.usage.total_tokens == 0


def test_openai_compatible_embedding_adapter_provider_default_base_url():
    config = SimpleNamespace(
        provider=ModelProvider.DEEPSEEK,
        model_id="deepseek-embed",
        api_key="sk-ds",
        base_url="",
        config={},
    )
    adapter = OpenAICompatibleEmbeddingAdapter(config)
    assert adapter._get_base_url() == "https://api.deepseek.com/v1"

    config_invalid = SimpleNamespace(
        provider="invalid_provider_name",
        model_id="custom-embed",
        api_key=None,
        base_url=None,
        config={},
    )
    adapter_invalid = OpenAICompatibleEmbeddingAdapter(config_invalid)
    assert adapter_invalid._get_base_url() == "https://api.openai.com/v1"


@pytest.mark.asyncio
async def test_azure_openai_embedding_adapter_covers_usage_empty_and_mismatch():
    config = SimpleNamespace(
        provider=ModelProvider.AZURE_OPENAI,
        model_id="my-embed-deploy",
        api_key="azure-key",
        base_url="https://example.openai.azure.com",
        config={"azure": {"api_version": "2024-06-01"}},
    )
    adapter = create_embedding_adapter(config)
    assert isinstance(adapter, AzureOpenAIEmbeddingAdapter)

    empty = await adapter.embed([])
    assert empty.embeddings == []
    assert empty.usage.total_tokens == 0

    fake_response = SimpleNamespace(
        data=[
            SimpleNamespace(index=1, embedding=[0.3, 0.4]),
            SimpleNamespace(index=0, embedding=[0.1, 0.2]),
        ],
        usage=SimpleNamespace(prompt_tokens=6, total_tokens=6),
    )
    fake_client = SimpleNamespace(
        embeddings=SimpleNamespace(create=AsyncMock(return_value=fake_response))
    )
    with patch("openai.AsyncAzureOpenAI", return_value=fake_client) as factory:
        result = await adapter.embed(["a", "b"])

    assert result.embeddings == [[0.1, 0.2], [0.3, 0.4]]
    assert result.usage.prompt_tokens == 6
    assert result.usage.total_tokens == 6
    assert factory.call_args.kwargs["api_version"] == "2024-06-01"
    assert factory.call_args.kwargs["azure_deployment"] == "my-embed-deploy"

    # Without usage attribute
    fake_response_no_usage = SimpleNamespace(
        data=[SimpleNamespace(index=0, embedding=[0.5])],
        usage=None,
    )
    fake_client.embeddings.create = AsyncMock(return_value=fake_response_no_usage)
    with patch("openai.AsyncAzureOpenAI", return_value=fake_client):
        result_no_usage = await adapter.embed(["only"])
    assert result_no_usage.usage.total_tokens == 0

    # Cardinality mismatch
    fake_client.embeddings.create = AsyncMock(return_value=fake_response_no_usage)
    with (
        patch("openai.AsyncAzureOpenAI", return_value=fake_client),
        pytest.raises(ValueError, match="cardinality"),
    ):
        await adapter.embed(["one", "two"])


@pytest.mark.asyncio
async def test_google_embedding_adapter_covers_validation_empty_and_mismatch():
    missing_key_config = SimpleNamespace(
        provider="google",
        model_id="gemini-embedding-001",
        api_key=None,
        base_url=None,
        config={},
    )
    with pytest.raises(ValueError, match="Google requires api_key"):
        create_embedding_adapter(missing_key_config)

    config = SimpleNamespace(
        provider=ModelProvider.GOOGLE,
        model_id="gemini-embedding-001",
        api_key="google-key",
        base_url="https://gateway.example.com",
        config={},
    )
    adapter = create_embedding_adapter(config)
    assert isinstance(adapter, GoogleEmbeddingAdapter)

    empty = await adapter.embed([])
    assert empty.embeddings == []
    assert empty.usage.total_tokens == 0

    fake_client = SimpleNamespace(
        aio=SimpleNamespace(
            models=SimpleNamespace(
                embed_content=AsyncMock(
                    return_value=SimpleNamespace(
                        embeddings=[
                            SimpleNamespace(values=[0.1, 0.2]),
                            SimpleNamespace(values=[0.3, 0.4]),
                        ]
                    )
                )
            )
        )
    )
    with patch("google.genai.Client", return_value=fake_client) as factory:
        result = await adapter.embed(["a", "b"])

    assert result.embeddings == [[0.1, 0.2], [0.3, 0.4]]
    assert result.usage.total_tokens == 0
    assert factory.call_args.kwargs["api_key"] == "google-key"

    # Cardinality mismatch
    fake_client.aio.models.embed_content = AsyncMock(
        return_value=SimpleNamespace(embeddings=[SimpleNamespace(values=[0.1])])
    )
    with (
        patch("google.genai.Client", return_value=fake_client),
        pytest.raises(ValueError, match="cardinality"),
    ):
        await adapter.embed(["a", "b"])


def test_create_embedding_adapter_rejects_unsupported_provider():
    config = SimpleNamespace(
        provider="invalid_provider",
        model_id="unknown-embed",
        api_key=None,
        base_url=None,
        config={},
    )
    with pytest.raises(ValueError, match="Unsupported provider"):
        create_embedding_adapter(config)
