import asyncio
from enum import Enum
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx2
import pytest

from app.llm.adapters.image.openai import OpenAIImageAdapter
from app.llm.errors import (
    AuthenticationError,
    ContentFilterError,
    InvalidRequestError,
    ProviderError,
    RateLimitError,
)
from app.llm.adapters.image.openai_responses import OpenAIResponsesImageAdapter
from app.llm.types import ImageContent, ImageGenerationRequest


class Provider(Enum):
    OPENAI = "openai"


def adapter(model_id="gpt-image-1", **overrides):
    values = {
        "provider": Provider.OPENAI,
        "model_id": model_id,
        "api_key": "test-key",
        "base_url": None,
        "config": {},
        "default_params": {},
    }
    values.update(overrides)
    return OpenAIImageAdapter(SimpleNamespace(**values))


def run_generate(instance, response_or_error):
    client = AsyncMock()
    client.__aenter__.return_value = client
    if isinstance(response_or_error, Exception):
        client.post.side_effect = response_or_error
    else:
        client.post.return_value = response_or_error

    with patch(
        "app.llm.adapters.image.openai.httpx2.AsyncClient", return_value=client
    ) as factory:
        result = asyncio.run(
            instance.generate(ImageGenerationRequest(prompt="Draw a lighthouse"))
        )
    return result, client, factory


def test_constructor_validation_and_url_normalization():
    with pytest.raises(InvalidRequestError):
        adapter(provider="custom", base_url=None)

    instance = adapter(base_url="https://images.invalid/v1/")
    assert instance.provider == "openai"
    assert instance.base_url == "https://images.invalid/v1"
    assert instance._build_url("/v1/images/generations") == (
        "https://images.invalid/v1/images/generations"
    )
    assert instance._build_url("health") == "https://images.invalid/v1/health"
    assert adapter(base_url="https://images.invalid")._build_url(
        "/v1/images/generations"
    ) == ("https://images.invalid/v1/images/generations")
    assert adapter(provider="openai").base_url == "https://api.openai.com/v1"


def test_gpt_image_payload_precedence_and_passthrough():
    instance = adapter(
        default_params={
            "quality": "medium",
            "background": "opaque",
            "output_format": "png",
            "output_compression": 70,
        }
    )

    payload = instance._build_payload(
        ImageGenerationRequest(
            prompt="A lighthouse",
            negative_prompt="fog",
            width=1536,
            height=1024,
            extra_params={
                "quality": "high",
                "background": "transparent",
                "output_format": "webp",
                "output_compression": 85,
                "seed": 999,
                "style": "ignored",
                "user": "customer-1",
            },
        )
    )

    assert payload == {
        "model": "gpt-image-1",
        "prompt": "A lighthouse\n\nAvoid: fog",
        "n": 1,
        "size": "1536x1024",
        "quality": "high",
        "background": "transparent",
        "output_format": "webp",
        "output_compression": 85,
        "user": "customer-1",
    }

    explicit = instance._build_payload(
        ImageGenerationRequest(
            prompt="Square",
            quality="low",
            seed=0,
            extra_params={"quality": "high", "seed": 5},
        )
    )
    assert explicit["quality"] == "low"
    assert "seed" not in explicit


def test_dalle_payload_variants_and_size_defaults():
    dalle3 = adapter("dall-e-3", default_params={"style": "natural", "quality": "hd"})
    portrait = dalle3._build_payload(
        ImageGenerationRequest(prompt="Portrait", width=1024, height=1792)
    )
    landscape = dalle3._build_payload(
        ImageGenerationRequest(prompt="Landscape", width=1792, height=1024)
    )

    assert portrait["size"] == "1024x1792"
    assert landscape["size"] == "1792x1024"
    assert portrait["response_format"] == "url"
    assert portrait["style"] == "natural"
    assert portrait["quality"] == "hd"

    plain_dalle3 = adapter("dall-e-3")._build_payload(
        ImageGenerationRequest(prompt="Square")
    )
    assert plain_dalle3["size"] == "1024x1024"
    assert "style" not in plain_dalle3
    assert "quality" not in plain_dalle3
    assert adapter()._get_size(1024, 1536) == "1024x1536"

    dalle2 = adapter("dall-e-2")
    assert (
        dalle2._build_payload(
            ImageGenerationRequest(prompt="Small", width=256, height=1024)
        )["size"]
        == "256x256"
    )
    assert dalle2._get_size(512, 1024) == "512x512"
    assert dalle2._get_size(1024, 1024) == "1024x1024"
    assert dalle2._build_payload(ImageGenerationRequest(prompt="Plain")) == {
        "model": "dall-e-2",
        "prompt": "Plain",
        "n": 1,
        "size": "1024x1024",
        "response_format": "url",
    }


def test_generate_posts_payload_and_parses_response_formats():
    instance = adapter(base_url="https://images.invalid/v1", config={"timeout": 12})
    response = httpx2.Response(
        200,
        json={
            "data": [
                {
                    "url": "https://cdn.invalid/image.png",
                    "revised_prompt": "A brighter lighthouse",
                },
                {"b64_json": "YmFzZTY0LTE="},
                {"base64": "YmFzZTY0LTI="},
            ]
        },
    )

    result, client, factory = run_generate(instance, response)

    factory.assert_called_once_with(timeout=12)
    call = client.post.await_args
    assert call.args == ("https://images.invalid/v1/images/generations",)
    assert call.kwargs["headers"]["Authorization"] == "Bearer test-key"
    assert call.kwargs["json"]["prompt"] == "Draw a lighthouse"
    assert result.model == "gpt-image-1"
    assert result.images[0].image.url == "https://cdn.invalid/image.png"
    assert result.images[0].revised_prompt == "A brighter lighthouse"
    assert result.images[1].image.base64 == "YmFzZTY0LTE="
    assert result.images[2].image.base64 == "YmFzZTY0LTI="


@pytest.mark.parametrize(
    ("response", "error_type", "message"),
    [
        (httpx2.Response(401), AuthenticationError, None),
        (httpx2.Response(429), RateLimitError, None),
        (
            httpx2.Response(400, json={"error": {"message": "content_policy"}}),
            ContentFilterError,
            "content_policy",
        ),
        (
            httpx2.Response(400, json={"error": {"message": "Safety rejection"}}),
            ContentFilterError,
            "Safety rejection",
        ),
        (httpx2.Response(400, json={"error": {}}), InvalidRequestError, None),
        (
            httpx2.Response(400, text="plain bad request"),
            InvalidRequestError,
            "plain bad request",
        ),
        (httpx2.Response(400, content=b""), InvalidRequestError, None),
        (httpx2.Response(503, text="offline"), ProviderError, "Image API error"),
        (
            httpx2.Response(200, content=b""),
            ProviderError,
            "non-JSON response.*empty body",
        ),
        (
            httpx2.Response(
                200,
                text="<html>bad gateway</html>",
                headers={"content-type": "text/html"},
            ),
            ProviderError,
            "non-JSON response.*content-type=text/html",
        ),
        (
            httpx2.Response(200, json=["not-a-dict"]),
            ProviderError,
            "unexpected JSON payload",
        ),
    ],
)
def test_generate_translates_http_errors(response, error_type, message):
    with pytest.raises(error_type, match=message):
        run_generate(adapter(), response)


@pytest.mark.parametrize(
    ("network_error", "message"),
    [
        (httpx2.ReadTimeout("slow"), "request_timeout"),
        (httpx2.ConnectError("offline"), "Request error: offline"),
    ],
)
def test_generate_translates_network_errors(network_error, message):
    with patch("app.llm.adapters.image.openai.t", side_effect=lambda key: key):
        with pytest.raises(ProviderError, match=message):
            run_generate(adapter(), network_error)


@pytest.mark.anyio
@pytest.mark.parametrize("provider", ["openai", "azure_openai"])
async def test_new_gpt_image_requests_use_custom_dimensions_and_native_edits(provider):
    model_config = SimpleNamespace(
        provider=provider,
        model_id="gpt-image-2.6-sunburst",
        api_key="test-key",
        base_url=None if provider == "openai" else "https://example.openai.azure.com",
        config={"deployment_name": "image-production"},
        default_params={"complexity": "medium", "output_format": "webp"},
    )
    instance = OpenAIImageAdapter(model_config)
    client = AsyncMock()
    client.__aenter__.return_value = client
    client.post.return_value = httpx2.Response(
        200, json={"data": [{"b64_json": "aW1hZ2U="}]}
    )
    with patch("app.llm.adapters.image.openai.httpx2.AsyncClient", return_value=client):
        result = await instance.generate(
            ImageGenerationRequest(
                prompt="Change the flowers",
                width=1536,
                height=864,
                quality="xhigh",
                images=[ImageContent(base64="aQ==")],
                extra_params={"input_fidelity": "high"},
            )
        )
    call = client.post.await_args
    assert "json" not in call.kwargs
    assert "Content-Type" not in call.kwargs["headers"]
    assert call.kwargs["data"]["size"] == "1536x864"
    assert call.kwargs["data"]["quality"] == "xhigh"
    assert call.kwargs["data"]["complexity"] == "medium"
    assert "input_fidelity" not in call.kwargs["data"]
    assert call.kwargs["files"] == [("image", ("image-0.png", b"i", "image/png"))]
    if provider == "azure_openai":
        assert call.args == ("https://example.openai.azure.com/openai/v1/images/edits",)
        assert call.kwargs["headers"]["api-key"] == "test-key"
        assert call.kwargs["data"]["model"] == "image-production"
    else:
        assert call.args == ("https://api.openai.com/v1/images/edits",)
        assert call.kwargs["headers"]["Authorization"] == "Bearer test-key"
        assert call.kwargs["data"]["model"] == model_config.model_id
    assert result.images[0].image.format == "webp"


@pytest.mark.anyio
async def test_gpt_image_edits_reject_remote_mixed_and_nested_multipart_fields():
    instance = adapter("gpt-image-2.6-sunburst")
    client = AsyncMock()
    client.__aenter__.return_value = client
    client.post.return_value = httpx2.Response(
        200, json={"data": [{"b64_json": "aW1hZ2U="}]}
    )
    with patch("app.llm.adapters.image.openai.httpx2.AsyncClient", return_value=client):
        await instance.generate(
            ImageGenerationRequest(
                prompt="Blend both",
                images=[
                    ImageContent(base64="aQ==", format="png"),
                    ImageContent(base64="ag==", format="jpeg"),
                ],
            )
        )
    multi_call = client.post.await_args
    assert "Content-Type" not in multi_call.kwargs["headers"]
    assert multi_call.kwargs["files"] == [
        ("image[]", ("image-0.png", b"i", "image/png")),
        ("image[]", ("image-1.jpeg", b"j", "image/jpeg")),
    ]

    client.post.reset_mock()
    with (
        patch(
            "app.llm.adapters.image.openai.httpx2.AsyncClient", return_value=client
        ),
        pytest.raises(InvalidRequestError, match="uploaded or inline image"),
    ):
        await instance.generate(
            ImageGenerationRequest(
                prompt="Edit remote",
                images=[ImageContent(url="https://example.com/source.png")],
            )
        )
    client.post.assert_not_awaited()

    with (
        patch(
            "app.llm.adapters.image.openai.httpx2.AsyncClient", return_value=client
        ),
        pytest.raises(InvalidRequestError, match="uploaded or inline image"),
    ):
        await instance.generate(
            ImageGenerationRequest(
                prompt="Mixed refs",
                images=[
                    ImageContent(base64="aQ==", format="png"),
                    ImageContent(url="https://example.com/source.png"),
                ],
            )
        )
    client.post.assert_not_awaited()

    with (
        patch(
            "app.llm.adapters.image.openai.httpx2.AsyncClient", return_value=client
        ),
        pytest.raises(
            InvalidRequestError, match="unsupported nested field: input_image_mask"
        ),
    ):
        await instance.generate(
            ImageGenerationRequest(
                prompt="Masked edit",
                images=[ImageContent(base64="aQ==", format="png")],
                extra_params={
                    "input_image_mask": {"image": "data:image/png;base64,aQ=="}
                },
            )
        )
    client.post.assert_not_awaited()


def test_responses_image_model_uses_new_quality_and_respects_actual_output_format():
    instance = OpenAIResponsesImageAdapter(
        SimpleNamespace(
            provider="openai_responses",
            model_id="gpt-6.3-astra",
            api_key="key",
            base_url=None,
            default_params={
                "image_model": "gpt-image-2.6-flare",
                "input_fidelity": "high",
            },
        )
    )
    payload, output_format = instance._build_payload(
        ImageGenerationRequest(prompt="Render", width=2048, height=1152, quality="max")
    )
    assert payload["model"] == "gpt-6.3-astra"
    assert payload["tools"] == [
        {
            "type": "image_generation",
            "model": "gpt-image-2.6-flare",
            "size": "2048x1152",
            "quality": "max",
        }
    ]
    result = instance._parse_images(
        SimpleNamespace(
            output=[
                {
                    "type": "image_generation_call",
                    "result": "aW1hZ2U=",
                    "output_format": "webp",
                    "revised_prompt": "Reframed",
                }
            ]
        ),
        output_format,
    )
    assert result[0].image.format == "webp"
    assert result[0].revised_prompt == "Reframed"
