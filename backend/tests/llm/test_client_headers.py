"""Tests for shared outbound LLM client identity headers."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from app.llm import client_headers
from app.llm.adapters.chat.anthropic_adapter import AnthropicAdapter
from app.llm.adapters.chat.gemini_adapter import GeminiAdapter
from app.llm.adapters.embedding import (
    AzureOpenAIEmbeddingAdapter,
    GoogleEmbeddingAdapter,
    OpenAICompatibleEmbeddingAdapter,
)


@pytest.fixture(autouse=True)
def reset_header_caches():
    client_headers.clear_llm_site_url_cache()
    client_headers.get_llm_client_version.cache_clear()
    yield
    client_headers.clear_llm_site_url_cache()
    client_headers.get_llm_client_version.cache_clear()


def test_version_reads_package_metadata_and_falls_back():
    with patch("importlib.metadata.version", return_value="1.2.3"):
        assert client_headers.get_llm_client_version() == "1.2.3"
        assert client_headers.get_llm_user_agent() == "Clouisle/1.2.3"

    client_headers.get_llm_client_version.cache_clear()
    with patch("importlib.metadata.version", side_effect=RuntimeError("missing")):
        assert client_headers.get_llm_client_version() == "0.1.0"


def test_build_headers_merges_extra_and_normalizes_site_url():
    headers = client_headers.build_llm_client_headers(
        {"Authorization": "Bearer secret"},
        site_url="  https://clouisle.example.com/  ",
    )
    assert headers == {
        "User-Agent": client_headers.get_llm_user_agent(),
        "X-Title": "Clouisle",
        "HTTP-Referer": "https://clouisle.example.com",
        "Authorization": "Bearer secret",
    }


def test_build_headers_omits_empty_or_crlf_site_url():
    assert "HTTP-Referer" not in client_headers.build_llm_client_headers(site_url="")
    assert "HTTP-Referer" not in client_headers.build_llm_client_headers(
        site_url="https://bad.example\r\nX-Injected: 1"
    )
    assert "HTTP-Referer" not in client_headers.build_llm_client_headers(
        site_url="https://bad.example\nX-Injected: 1"
    )


@pytest.mark.asyncio
async def test_get_llm_site_url_caches_with_ttl_and_recovers_from_error():
    mock_get = AsyncMock(side_effect=RuntimeError("db down"))
    with patch.object(client_headers.SiteSetting, "get_value", mock_get):
        assert await client_headers.get_llm_site_url() == ""

    mock_get = AsyncMock(return_value="https://app.example.com/")
    with (
        patch.object(client_headers.SiteSetting, "get_value", mock_get),
        patch.object(
            client_headers.time, "monotonic", side_effect=[100.0, 120.0, 200.0]
        ),
    ):
        assert await client_headers.get_llm_site_url() == "https://app.example.com"
        assert await client_headers.get_llm_site_url() == "https://app.example.com"
        assert mock_get.await_count == 1
        # Sync builder reuses the warmed cache without touching the DB.
        assert (
            client_headers.build_llm_client_headers()["HTTP-Referer"]
            == "https://app.example.com"
        )
        # After TTL expires, refresh from SiteSetting again.
        assert await client_headers.get_llm_site_url() == "https://app.example.com"
        assert mock_get.await_count == 2


@pytest.mark.asyncio
async def test_get_llm_client_headers_refreshes_site_url():
    with patch.object(
        client_headers.SiteSetting,
        "get_value",
        AsyncMock(return_value="https://portal.example.com/"),
    ):
        headers = await client_headers.get_llm_client_headers(
            {"Content-Type": "application/json"}
        )

    assert headers == {
        "User-Agent": client_headers.get_llm_user_agent(),
        "X-Title": "Clouisle",
        "HTTP-Referer": "https://portal.example.com",
        "Content-Type": "application/json",
    }


def test_gemini_client_preserves_sdk_prefix_without_duplicate_user_agent():
    config = SimpleNamespace(
        provider="google",
        model_id="gemini-2.5-flash",
        api_key="dummy",
        base_url="https://gateway.example.com",
        default_params={},
        config={},
    )
    headers = client_headers.build_llm_client_headers(
        site_url="https://portal.example.com"
    )
    client = GeminiAdapter(config)._client(headers)
    built = client._api_client._http_options.headers
    ua_keys = [k for k in built if k.lower() == "user-agent"]
    assert ua_keys == ["user-agent"]
    assert built["user-agent"].startswith("google-genai-sdk/")
    assert built["user-agent"].endswith(client_headers.get_llm_user_agent())
    assert built["X-Title"] == "Clouisle"
    assert built["HTTP-Referer"] == "https://portal.example.com"


def test_anthropic_client_uses_default_headers():
    config = SimpleNamespace(
        provider="anthropic",
        model_id="claude-sonnet-4-5",
        api_key="dummy",
        base_url="https://gateway.example.com",
        default_params={},
        config={},
    )
    headers = client_headers.build_llm_client_headers(
        site_url="https://portal.example.com"
    )
    with patch("anthropic.AsyncAnthropic") as factory:
        AnthropicAdapter(config)._client(headers)
    assert factory.call_args.kwargs["default_headers"] == {
        **headers,
        "anthropic-version": "2026-10-21",
    }


@pytest.mark.asyncio
async def test_embedding_adapters_attach_headers():
    headers = client_headers.build_llm_client_headers(
        site_url="https://portal.example.com"
    )
    with patch(
        "app.llm.adapters.embedding.adapter.get_llm_client_headers",
        AsyncMock(return_value=headers),
    ):
        google_emb = GoogleEmbeddingAdapter(
            SimpleNamespace(
                provider="google",
                model_id="gemini-embedding-001",
                api_key="dummy",
                base_url=None,
                config={},
            )
        )
        fake_google_client = SimpleNamespace(
            aio=AsyncMock(
                models=SimpleNamespace(
                    embed_content=AsyncMock(
                        return_value=SimpleNamespace(
                            embeddings=[SimpleNamespace(values=[0.1, 0.2])]
                        )
                    )
                )
            )
        )
        fake_google_client.aio.__aenter__.return_value = fake_google_client.aio
        with patch("google.genai.Client", return_value=fake_google_client) as g_factory:
            await google_emb.embed(["hi"])
        assert g_factory.call_args.kwargs["http_options"].headers == headers

        azure_emb = AzureOpenAIEmbeddingAdapter(
            SimpleNamespace(
                provider="azure_openai",
                model_id="embed-deploy",
                api_key="dummy",
                base_url="https://example.openai.azure.com",
                config={},
            )
        )
        fake_azure_client = AsyncMock(
            embeddings=SimpleNamespace(
                create=AsyncMock(
                    return_value=SimpleNamespace(
                        data=[SimpleNamespace(index=0, embedding=[0.1, 0.2])],
                        usage=None,
                    )
                )
            )
        )
        with patch(
            "openai.AsyncAzureOpenAI", return_value=fake_azure_client
        ) as a_factory:
            await azure_emb.embed(["hi"])
        assert a_factory.call_args.kwargs["default_headers"] == headers

        openai_emb = OpenAICompatibleEmbeddingAdapter(
            SimpleNamespace(
                provider="openai",
                model_id="text-embedding-3-small",
                api_key="dummy",
                base_url="https://gateway.example.com/v1",
                config={},
            )
        )
        fake_response = SimpleNamespace(
            status_code=200,
            raise_for_status=lambda: None,
            json=lambda: {
                "data": [{"index": 0, "embedding": [0.1, 0.2]}],
                "usage": {"prompt_tokens": 1, "total_tokens": 1},
            },
        )
        fake_http = AsyncMock()
        fake_http.post = AsyncMock(return_value=fake_response)
        fake_http.__aenter__.return_value = fake_http
        fake_http.__aexit__.return_value = None
        with patch(
            "app.llm.adapters.embedding.adapter.httpx2.AsyncClient",
            return_value=fake_http,
        ):
            await openai_emb.embed(["hi"])
        sent_headers = fake_http.post.call_args.kwargs["headers"]
        assert sent_headers["User-Agent"] == headers["User-Agent"]
        assert sent_headers["X-Title"] == "Clouisle"
        assert sent_headers["HTTP-Referer"] == "https://portal.example.com"
