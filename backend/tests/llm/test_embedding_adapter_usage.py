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
    fake_client = AsyncMock(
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
        aio=AsyncMock(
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
    fake_client.aio.__aenter__.return_value = fake_client.aio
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


@pytest.mark.asyncio
async def test_google_embedding_2_sends_one_content_per_vector():
    config = SimpleNamespace(
        provider=ModelProvider.GOOGLE,
        model_id="models/gemini-embedding-2",
        api_key="google-key",
        base_url=None,
        config={"dimensions": 768},
    )
    aio = AsyncMock()
    aio.__aenter__.return_value = aio
    aio.models.embed_content.return_value = SimpleNamespace(
        embeddings=[SimpleNamespace(values=[0.1]), SimpleNamespace(values=[0.2])]
    )
    with patch("google.genai.Client", return_value=SimpleNamespace(aio=aio)):
        result = await create_embedding_adapter(config).embed(["first", "second"])

    request = aio.models.embed_content.call_args.kwargs
    assert [item.parts[0].text for item in request["contents"]] == ["first", "second"]
    assert request["config"].output_dimensionality == 768
    assert result.embeddings == [[0.1], [0.2]]
    aio.__aexit__.assert_awaited_once()


@pytest.mark.asyncio
async def test_azure_v1_uses_deployment_name_without_a_dated_api_version():
    config = SimpleNamespace(
        provider=ModelProvider.AZURE_OPENAI,
        model_id="my-embedding-deployment",
        api_key="azure-key",
        base_url="https://example.openai.azure.com/openai/v1/",
        config={"dimensions": 768},
    )
    client = AsyncMock()
    client.embeddings.create.return_value = SimpleNamespace(
        data=[SimpleNamespace(index=0, embedding=[0.1])], usage=None
    )
    with patch("openai.AsyncOpenAI", return_value=client) as factory:
        result = await create_embedding_adapter(config).embed(["first"])

    assert factory.call_args.kwargs["base_url"].endswith("/openai/v1")
    assert "api_version" not in factory.call_args.kwargs
    client.embeddings.create.assert_awaited_once_with(
        model="my-embedding-deployment", input=["first"], dimensions=768
    )
    assert result.embeddings == [[0.1]]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("provider", "base_url", "endpoint", "dimension_key"),
    [
        (
            ModelProvider.MISTRAL,
            None,
            "https://api.mistral.ai/v1/embeddings",
            "output_dimension",
        ),
        (
            ModelProvider.OLLAMA,
            "http://ollama:11434/",
            "http://ollama:11434/v1/embeddings",
            "dimensions",
        ),
        (
            ModelProvider.CUSTOM,
            "https://proxy.example/embeddings",
            "https://proxy.example/embeddings",
            "dimensions",
        ),
    ],
)
async def test_compatible_embedding_normalizes_provider_url_and_dimensions(
    provider, base_url, endpoint, dimension_key
):
    config = SimpleNamespace(
        provider=provider,
        model_id="embedding-model",
        api_key="key",
        base_url=base_url,
        config={"dimensions": 768},
        default_params={"dimensions": 512},
    )
    response = httpx2.Response(
        200,
        json={"data": [{"index": 0, "embedding": [0.5]}]},
        request=httpx2.Request("POST", endpoint),
    )
    client = AsyncMock()
    client.__aenter__.return_value = client
    client.post.return_value = response
    with patch(
        "app.llm.adapters.embedding.adapter.httpx2.AsyncClient", return_value=client
    ):
        result = await create_embedding_adapter(config).embed(["first"])

    assert client.post.call_args.args == (endpoint,)
    assert client.post.call_args.kwargs["json"] == {
        "model": "embedding-model",
        "input": ["first"],
        dimension_key: 512,
    }
    assert result.embeddings == [[0.5]]


def test_custom_embedding_never_falls_back_to_openai_without_an_endpoint():
    config = SimpleNamespace(
        provider=ModelProvider.CUSTOM,
        model_id="private",
        api_key="secret",
        base_url=None,
        config={},
    )
    with pytest.raises(ValueError, match="requires base_url"):
        create_embedding_adapter(config)._get_base_url()


@pytest.mark.asyncio
async def test_ark_vision_embedding_keeps_vectors_separate_and_totals_usage():
    config = SimpleNamespace(
        provider=ModelProvider.VOLCENGINE,
        model_id="doubao-embedding-vision-251215",
        api_key="key",
        base_url=None,
        config={"dimensions": 1024},
    )
    client = AsyncMock()
    client.__aenter__.return_value = client

    async def post(endpoint, *, json, headers):
        assert (
            endpoint == "https://ark.cn-beijing.volces.com/api/v3/embeddings/multimodal"
        )
        assert headers["Authorization"] == "Bearer key"
        assert json["dimensions"] == 1024
        [item] = json["input"]
        assert item["type"] == "text"
        index = int(item["text"])
        return httpx2.Response(
            200,
            request=httpx2.Request("POST", endpoint),
            json={
                "data": {"embedding": [index]},
                "usage": {"total_tokens": index},
            },
        )

    client.post.side_effect = post
    with patch(
        "app.llm.adapters.embedding.adapter.httpx2.AsyncClient", return_value=client
    ):
        adapter = create_embedding_adapter(config)
        assert (await adapter.embed([])).embeddings == []
        result = await adapter.embed(["1", "2", "3", "4", "5", "6"])

    assert result.embeddings == [[1], [2], [3], [4], [5], [6]]
    assert result.usage.total_tokens == 21
    config.base_url = "https://ark.cn-beijing.volces.com/api/coding/v3"
    assert type(create_embedding_adapter(config)) is OpenAICompatibleEmbeddingAdapter
