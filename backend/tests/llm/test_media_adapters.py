import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from app.llm.adapters.image import create_image_adapter
from app.llm.adapters.image.google import GoogleImageAdapter
from app.llm.adapters.image.luma import LumaImageAdapter
from app.llm.adapters.image.minimax import MiniMaxImageAdapter
from app.llm.adapters.image.openai import OpenAIImageAdapter
from app.llm.adapters.image.openai_responses import OpenAIResponsesImageAdapter
from app.llm.adapters.image.runway import RunwayImageAdapter
from app.llm.adapters.image.siliconflow import SiliconFlowImageAdapter
from app.llm.adapters.image.stability import StabilityImageAdapter
from app.llm.adapters.image.volcengine import VolcengineImageAdapter
from app.llm.adapters.media_utils import (
    append_prompt_directives,
    closest_aspect_ratio,
    image_content_to_raw_base64,
    infer_format,
    infer_image_format_from_mime,
    media_content_to_data_uri,
    parse_image_data_url,
    require_remote_url,
)
from app.llm.adapters.video import create_video_adapter
from app.llm.adapters.video.dashscope import DashScopeVideoAdapter
from app.llm.adapters.video.kling import KlingVideoAdapter
from app.llm.adapters.video.luma import LumaVideoAdapter
from app.llm.adapters.video.minimax import MiniMaxVideoAdapter
from app.llm.adapters.video.pika import PikaVideoAdapter
from app.llm.adapters.video.runway import RunwayVideoAdapter
from app.llm.adapters.video.siliconflow import SiliconFlowVideoAdapter
from app.llm.adapters.video.volcengine import VolcengineVideoAdapter
from app.llm.errors import InvalidRequestError, ProviderError
from app.llm.manager import ModelManager
from app.llm.types import (
    ImageContent,
    ImageGenerationRequest,
    TaskStatus,
    VideoGenerationRequest,
    VideoGenerationResponse,
)
from app.models.model import ModelType


def build_model(provider: str, model_id: str, **extra):
    return SimpleNamespace(
        provider=provider,
        model_id=model_id,
        api_key="test-key",
        base_url=extra.pop("base_url", "https://example.com"),
        config=extra.pop("config", {}),
        default_params=extra.pop("default_params", {}),
        max_output_tokens=extra.pop("max_output_tokens", None),
        **extra,
    )


class TestMediaUtils:
    def test_prompt_format_and_ratio_helpers_handle_boundaries(self):
        assert append_prompt_directives("Base", None, "  ", "Style: clean") == (
            "Base\n\nStyle: clean"
        )
        assert closest_aspect_ratio(None, 720) == "1:1"
        assert closest_aspect_ratio(1920, 1080) == "16:9"
        assert infer_format("https://cdn.example.com/image.WEBP", "png") == "webp"
        assert parse_image_data_url("data:image/jpeg;base64,aW1hZ2U=") == (
            "aW1hZ2U=",
            "jpg",
        )
        assert parse_image_data_url("data:text/plain,not-base64") is None

    def test_media_content_to_data_uri_prefers_url_base64_and_file_path(self, tmp_path):
        image_path = tmp_path / "reference.webp"
        image_path.write_bytes(b"image")

        assert (
            media_content_to_data_uri(
                ImageContent(url="https://cdn.example.com/reference.png"),
                default_mime="image/png",
                provider="test",
                model="model",
                field_name="image",
            )
            == "https://cdn.example.com/reference.png"
        )
        assert (
            image_content_to_raw_base64(
                ImageContent(base64="aW1hZ2U=", format="jpeg"),
                provider="test",
                model="model",
                field_name="image",
            )
            == "aW1hZ2U="
        )
        assert (
            media_content_to_data_uri(
                ImageContent(file_path=str(image_path)),
                default_mime="image/png",
                provider="test",
                model="model",
                field_name="image",
            )
            == "data:image/webp;base64,aW1hZ2U="
        )

    def test_media_helpers_cover_default_and_passthrough_branches(self):
        assert append_prompt_directives("Base", None, "  ") == "Base"
        assert infer_format(None, "png") == "png"
        assert infer_format("https://cdn.example.com/image", "png") == "png"
        assert infer_image_format_from_mime(None) is None
        assert infer_image_format_from_mime("text/plain") is None
        assert infer_image_format_from_mime("image/webp; charset=utf-8") == "webp"
        assert parse_image_data_url("https://cdn.example.com/image.png") is None
        assert parse_image_data_url("data:image/png;base64") is None
        assert (
            image_content_to_raw_base64(
                ImageContent(url="https://cdn.example.com/reference.png"),
                provider="test",
                model="model",
                field_name="image",
            )
            == "https://cdn.example.com/reference.png"
        )
        assert (
            media_content_to_data_uri(
                ImageContent(base64="data:image/png;base64,aW1hZ2U="),
                default_mime="image/png",
                provider="test",
                model="model",
                field_name="image",
            )
            == "data:image/png;base64,aW1hZ2U="
        )
        assert (
            require_remote_url(
                ImageContent(url="https://cdn.example.com/reference.png"),
                provider="luma",
                model="ray-2",
                field_name="start_image",
            )
            == "https://cdn.example.com/reference.png"
        )

    def test_media_content_helpers_reject_missing_or_non_remote_content(self):
        with pytest.raises(InvalidRequestError) as exc_info:
            media_content_to_data_uri(
                ImageContent(),
                default_mime="image/png",
                provider="test",
                model="model",
                field_name="image",
            )

        assert exc_info.value.field == "image"

        with pytest.raises(InvalidRequestError) as exc_info:
            require_remote_url(
                ImageContent(base64="aW1hZ2U="),
                provider="luma",
                model="ray-2",
                field_name="start_image",
            )

        assert exc_info.value.field == "start_image"


class TestImageFactory:
    def test_request_timeout_defaults_to_five_minutes_and_allows_config_override(self):
        default_adapter = OpenAIImageAdapter(build_model("openai", "gpt-image-1"))
        configured_adapter = OpenAIImageAdapter(
            build_model("openai", "gpt-image-1", config={"timeout": 420})
        )

        assert default_adapter._get_request_timeout() == 300
        assert configured_adapter._get_request_timeout() == 420

    @pytest.mark.parametrize("timeout", ["bad", 0, -1, float("nan"), float("inf")])
    def test_request_timeout_rejects_invalid_values(self, timeout):
        adapter = OpenAIImageAdapter(
            build_model("openai", "gpt-image-1", config={"timeout": timeout})
        )

        with pytest.raises(InvalidRequestError):
            adapter._get_request_timeout()

    def test_supports_custom_and_task_based_image_providers(self):
        assert isinstance(
            create_image_adapter(
                build_model(
                    "custom", "image-model", base_url="https://custom.example/v1"
                )
            ),
            OpenAIImageAdapter,
        )
        assert isinstance(
            create_image_adapter(build_model("runway", "gen4_image")),
            RunwayImageAdapter,
        )
        assert isinstance(
            create_image_adapter(build_model("luma", "photon-1")),
            LumaImageAdapter,
        )
        assert isinstance(
            create_image_adapter(build_model("stability", "stable-image-core")),
            StabilityImageAdapter,
        )
        assert isinstance(
            create_image_adapter(build_model("google", "gemini-2.5-flash-image")),
            GoogleImageAdapter,
        )
        assert isinstance(
            create_image_adapter(
                build_model("siliconflow", "black-forest-labs/flux-1-schnell")
            ),
            SiliconFlowImageAdapter,
        )
        assert isinstance(
            create_image_adapter(build_model("volcengine", "doubao-seedream")),
            VolcengineImageAdapter,
        )
        assert isinstance(
            create_image_adapter(build_model("minimax", "image-01")),
            MiniMaxImageAdapter,
        )

    def test_custom_image_provider_requires_base_url(self):
        with pytest.raises(InvalidRequestError):
            create_image_adapter(build_model("custom", "image-model", base_url=None))


class TestOpenAIResponsesImageAdapter:
    def test_factory_keeps_responses_and_images_protocols_separate(self):
        assert isinstance(
            create_image_adapter(build_model("openai_responses", "gpt-5")),
            OpenAIResponsesImageAdapter,
        )
        assert isinstance(
            create_image_adapter(build_model("openai", "gpt-image-1")),
            OpenAIImageAdapter,
        )

    def test_builds_prompt_only_responses_payload(self):
        adapter = OpenAIResponsesImageAdapter(
            build_model(
                "openai_responses",
                "gpt-5",
                default_params={
                    "background": "transparent",
                    "output_format": "webp",
                    "output_compression": 60,
                    "quality": "medium",
                },
            )
        )

        payload, output_format = adapter._build_payload(
            ImageGenerationRequest(
                prompt="A product shot",
                quality="high",
                extra_params={"output_compression": 85, "seed": 7},
            )
        )

        content = payload["input"][0]["content"]
        assert content == [{"type": "input_text", "text": "A product shot"}]
        assert payload["tool_choice"] == {"type": "image_generation"}
        assert payload["tools"] == [
            {
                "type": "image_generation",
                "size": "1024x1024",
                "quality": "high",
                "background": "transparent",
                "output_format": "webp",
                "output_compression": 85,
            }
        ]
        assert output_format == "webp"
        assert "seed" not in payload["tools"][0]

    def test_builds_optional_reference_images(self):
        adapter = OpenAIResponsesImageAdapter(build_model("openai_responses", "gpt-5"))

        payload, _ = adapter._build_payload(
            ImageGenerationRequest(
                prompt="Edit these",
                images=[
                    ImageContent(url="https://example.com/reference.png"),
                    ImageContent(base64="aW1hZ2U=", format="jpeg"),
                ],
            )
        )

        assert payload["input"][0]["content"][1:] == [
            {
                "type": "input_image",
                "image_url": "https://example.com/reference.png",
                "detail": "auto",
            },
            {
                "type": "input_image",
                "image_url": "data:image/jpeg;base64,aW1hZ2U=",
                "detail": "auto",
            },
        ]

    def test_generates_requested_count_and_parses_image_output(self):
        adapter = OpenAIResponsesImageAdapter(build_model("openai_responses", "gpt-5"))
        client = SimpleNamespace(
            responses=SimpleNamespace(
                create=AsyncMock(
                    side_effect=[
                        SimpleNamespace(
                            output=[
                                SimpleNamespace(
                                    type="image_generation_call", result="image-1"
                                )
                            ]
                        ),
                        SimpleNamespace(
                            output=[
                                SimpleNamespace(
                                    type="image_generation_call", result="image-2"
                                )
                            ]
                        ),
                    ]
                )
            ),
            close=AsyncMock(),
        )

        with patch("openai.AsyncOpenAI", return_value=client):
            response = asyncio.run(
                adapter.generate(
                    ImageGenerationRequest(prompt="Two images", num_images=2)
                )
            )

        assert [image.image.base64 for image in response.images] == [
            "image-1",
            "image-2",
        ]
        assert client.responses.create.await_count == 2
        client.close.assert_awaited_once()

    def test_rejects_response_without_generated_image(self):
        adapter = OpenAIResponsesImageAdapter(build_model("openai_responses", "gpt-5"))
        client = SimpleNamespace(
            responses=SimpleNamespace(
                create=AsyncMock(return_value=SimpleNamespace(output=[]))
            ),
            close=AsyncMock(),
        )

        with (
            patch("openai.AsyncOpenAI", return_value=client),
            pytest.raises(InvalidRequestError, match="no generated image"),
        ):
            asyncio.run(adapter.generate(ImageGenerationRequest(prompt="No image")))


class TestOpenAIImageAdapter:
    def test_gpt_image_payload_uses_default_params_and_request_overrides(self):
        adapter = OpenAIImageAdapter(
            build_model(
                "openai",
                "gpt-image-1",
                default_params={
                    "background": "transparent",
                    "output_format": "webp",
                    "output_compression": 60,
                    "quality": "medium",
                },
            )
        )

        payload = adapter._build_payload(
            ImageGenerationRequest(
                prompt="A product shot",
                width=1024,
                height=1024,
                quality="high",
                extra_params={"output_compression": 85},
            )
        )

        assert payload["quality"] == "high"
        assert payload["background"] == "transparent"
        assert payload["output_format"] == "webp"
        assert payload["output_compression"] == 85

    def test_dalle_payload_preserves_existing_behavior(self):
        adapter = OpenAIImageAdapter(build_model("openai", "dall-e-3"))

        payload = adapter._build_payload(
            ImageGenerationRequest(
                prompt="An illustrated city",
                width=1024,
                height=1792,
                style="vivid",
                quality="hd",
                extra_params={"background": "transparent"},
            )
        )

        assert payload["response_format"] == "url"
        assert payload["style"] == "vivid"
        assert payload["quality"] == "hd"
        assert "background" not in payload

    def test_explicit_openai_fields_override_extra_params(self):
        adapter = OpenAIImageAdapter(build_model("openai", "gpt-image-1"))

        payload = adapter._build_payload(
            ImageGenerationRequest(
                prompt="A product shot",
                width=1024,
                height=1024,
                quality="high",
                extra_params={
                    "quality": "low",
                    "background": "opaque",
                    "output_format": "jpeg",
                    "seed": 999,
                    "user": "abc",
                },
                seed=7,
            )
        )

        assert payload["quality"] == "high"
        assert payload["background"] == "opaque"
        assert payload["output_format"] == "jpeg"
        assert "seed" not in payload
        assert payload["user"] == "abc"


class TestVolcengineImageAdapter:
    def test_builds_seedream_payload_with_references_and_named_size(self):
        adapter = VolcengineImageAdapter(
            build_model(
                "volcengine",
                "doubao-seedream",
                default_params={"size": "2K", "watermark": False},
            )
        )

        payload = adapter._build_payload(
            ImageGenerationRequest(
                prompt="A product shot",
                num_images=3,
                images=[
                    ImageContent(url="https://example.com/reference.png"),
                    ImageContent(base64="aW1hZ2U=", format="jpeg"),
                ],
                extra_params={
                    "optimize_prompt_options": {"mode": "fast"},
                    "sequential_image_generation": "auto",
                },
                seed=7,
            )
        )

        assert payload["model"] == "doubao-seedream"
        assert payload["size"] == "2K"
        assert payload["watermark"] is False
        assert payload["seed"] == 7
        assert payload["image"] == [
            "https://example.com/reference.png",
            "data:image/jpeg;base64,aW1hZ2U=",
        ]
        assert payload["optimize_prompt_options"] == {"mode": "fast"}
        assert payload["sequential_image_generation_options"] == {"max_images": 3}

    def test_multi_image_request_enables_sequential_generation_by_default(self):
        adapter = VolcengineImageAdapter(build_model("volcengine", "doubao-seedream"))

        payload = adapter._build_payload(
            ImageGenerationRequest(prompt="Three images", num_images=3)
        )

        assert payload["sequential_image_generation"] == "auto"
        assert payload["sequential_image_generation_options"] == {"max_images": 3}

    def test_parses_url_and_base64_seedream_outputs(self):
        adapter = VolcengineImageAdapter(build_model("volcengine", "doubao-seedream"))
        adapter.client = SimpleNamespace(
            generate_image=AsyncMock(
                return_value={
                    "data": [
                        {
                            "url": "https://example.com/generated.png",
                            "revised_prompt": "Improved prompt",
                            "seed": 9,
                        },
                        {"b64_json": "aW1hZ2U="},
                    ]
                }
            )
        )

        response = asyncio.run(
            adapter.generate(ImageGenerationRequest(prompt="A product shot"))
        )

        assert response.images[0].image.url == "https://example.com/generated.png"
        assert response.images[0].revised_prompt == "Improved prompt"
        assert response.images[0].seed == 9
        assert response.images[1].image.base64 == "aW1hZ2U="

    def test_rejects_invalid_seedream_options_and_empty_output(self):
        adapter = VolcengineImageAdapter(build_model("volcengine", "doubao-seedream"))

        with pytest.raises(InvalidRequestError):
            adapter._build_payload(
                ImageGenerationRequest(
                    prompt="A product shot",
                    extra_params={"response_format": "binary"},
                )
            )

        with pytest.raises(InvalidRequestError):
            adapter._build_payload(
                ImageGenerationRequest(
                    prompt="A product shot",
                    extra_params={"sequential_image_generation_options": "invalid"},
                )
            )

        adapter.client = SimpleNamespace(
            generate_image=AsyncMock(return_value={"data": []})
        )
        with pytest.raises(ProviderError, match="generated images"):
            asyncio.run(adapter.generate(ImageGenerationRequest(prompt="No output")))


class TestRunwayImageAdapter:
    def test_builds_text_to_image_task_payload(self):
        adapter = RunwayImageAdapter(build_model("runway", "gen4_image"))
        adapter.client = SimpleNamespace(
            create_task=AsyncMock(return_value={"id": "task-1"})
        )

        task_id = asyncio.run(
            adapter._create_task(
                ImageGenerationRequest(
                    prompt="A dramatic skyline",
                    negative_prompt="blurry",
                    width=1536,
                    height=1024,
                    style="cinematic",
                    seed=7,
                    extra_params={"guidanceScale": 6.5},
                ),
                index=1,
            )
        )

        assert task_id == "task-1"
        path, payload = adapter.client.create_task.await_args.args
        assert path == "/v1/text_to_image"
        assert payload["model"] == "gen4_image"
        assert (
            payload["promptText"]
            == "A dramatic skyline\n\nStyle: cinematic\nAvoid: blurry"
        )
        assert payload["ratio"] == "1440:1080"
        assert payload["seed"] == 8
        assert payload["guidanceScale"] == 6.5

    def test_parses_runway_task_output(self):
        adapter = RunwayImageAdapter(build_model("runway", "gen4_image"))

        images = adapter._parse_images(
            {
                "status": "SUCCEEDED",
                "output": [
                    "https://example.com/generated-1.png",
                    {"url": "https://example.com/generated-2.png"},
                ],
            }
        )

        assert [image.image.url for image in images] == [
            "https://example.com/generated-1.png",
            "https://example.com/generated-2.png",
        ]
        assert all(image.image.format == "png" for image in images)


class TestLumaImageAdapter:
    def test_builds_image_generation_payload(self):
        adapter = LumaImageAdapter(build_model("luma", "photon-1"))
        adapter.client = SimpleNamespace(
            create_generation=AsyncMock(return_value={"id": "generation-1"})
        )

        generation_id = asyncio.run(
            adapter._create_generation(
                ImageGenerationRequest(
                    prompt="A portrait",
                    negative_prompt="blurry",
                    width=1024,
                    height=1792,
                    style="natural",
                    seed=11,
                    extra_params={"guidance_scale": 7},
                )
            )
        )

        assert generation_id == "generation-1"
        path, payload = adapter.client.create_generation.await_args.args
        assert path == "/generations/image"
        assert payload["model"] == "photon-1"
        assert payload["prompt"] == "A portrait\n\nStyle: natural\nAvoid: blurry"
        assert payload["aspect_ratio"] == "9:16"
        assert payload["seed"] == 11
        assert payload["guidance_scale"] == 7

    def test_parses_luma_generation_asset(self):
        adapter = LumaImageAdapter(build_model("luma", "photon-1"))

        image = adapter._parse_image(
            {
                "state": "completed",
                "assets": {"image": "https://example.com/generated.png"},
            }
        )

        assert image.image.url == "https://example.com/generated.png"
        assert image.image.format == "png"


class TestSiliconFlowImageAdapter:
    def test_builds_payload_with_siliconflow_field_mapping(self):
        adapter = SiliconFlowImageAdapter(
            build_model(
                "siliconflow",
                "black-forest-labs/flux-1-schnell",
                default_params={
                    "negative_prompt": "blurry",
                    "num_inference_steps": 20,
                    "guidance_scale": 7.5,
                },
            )
        )

        payload = adapter._build_payload(
            ImageGenerationRequest(
                prompt="A product shot",
                width=1536,
                height=1024,
                num_images=2,
                style="cinematic",
                seed=7,
                extra_params={
                    "cfg": 1.5,
                    "guidance_scale": 6.0,
                    "image_size": "wrong",
                    "batch_size": 99,
                    "response_format": "url",
                },
            )
        )

        assert payload["model"] == "black-forest-labs/flux-1-schnell"
        assert payload["prompt"] == "A product shot\n\nStyle: cinematic"
        assert payload["image_size"] == "1536x1024"
        assert "batch_size" not in payload
        assert payload["negative_prompt"] == "blurry"
        assert payload["num_inference_steps"] == 20
        assert payload["guidance_scale"] == 6.0
        assert payload["cfg"] == 1.5
        assert payload["seed"] == 7
        assert payload["response_format"] == "url"

    def test_maps_reference_images_to_image_fields(self):
        adapter = SiliconFlowImageAdapter(
            build_model("siliconflow", "Qwen/Qwen-Image-Edit-2509")
        )

        payload = adapter._build_payload(
            ImageGenerationRequest(
                prompt="Edit this image",
                images=[
                    ImageContent(url="https://example.com/primary.png"),
                    ImageContent(base64="aGVsbG8="),
                ],
                extra_params={"image": "https://example.com/ignored.png"},
            )
        )

        assert payload["images"] == [
            {"url": "https://example.com/primary.png"},
            {"url": "data:image/png;base64,aGVsbG8="},
        ]
        assert "image" not in payload

    def test_parses_siliconflow_image_response(self):
        adapter = SiliconFlowImageAdapter(
            build_model("siliconflow", "black-forest-labs/flux-1-schnell")
        )

        result = adapter._parse_response_data(
            {
                "images": [
                    {"url": "https://example.com/generated.webp"},
                    {"url": "https://example.com/generated-2.png"},
                ],
                "seed": 42,
            }
        )

        assert len(result.images) == 2
        assert result.images[0].image.url == "https://example.com/generated.webp"
        assert result.images[0].image.format == "webp"
        assert result.images[0].seed == 42
        assert result.images[1].image.format == "png"

    def test_raises_for_too_many_reference_images(self):
        adapter = SiliconFlowImageAdapter(
            build_model("siliconflow", "Qwen/Qwen-Image-Edit-2509")
        )

        with pytest.raises(InvalidRequestError):
            adapter._build_payload(
                ImageGenerationRequest(
                    prompt="Edit this image",
                    images=[
                        ImageContent(url="https://example.com/1.png"),
                        ImageContent(url="https://example.com/2.png"),
                        ImageContent(url="https://example.com/3.png"),
                        ImageContent(url="https://example.com/4.png"),
                    ],
                )
            )


class TestStabilityImageAdapter:
    def test_selects_endpoint_from_model_id(self):
        assert (
            StabilityImageAdapter(
                build_model("stability", "stable-image-ultra")
            )._build_path()
            == "/v2beta/stable-image/generate/ultra"
        )
        assert (
            StabilityImageAdapter(
                build_model("stability", "stable-image-core")
            )._build_path()
            == "/v2beta/stable-image/generate/core"
        )
        assert (
            StabilityImageAdapter(build_model("stability", "sd3.5-large"))._build_path()
            == "/v2beta/stable-image/generate/sd3"
        )

    def test_builds_sd3_form_payload(self):
        adapter = StabilityImageAdapter(
            build_model(
                "stability", "sd3.5-large", base_url="https://api.stability.ai/v1"
            )
        )

        payload = adapter._build_form_data(
            ImageGenerationRequest(
                prompt="A dramatic city skyline",
                negative_prompt="blurry",
                width=1536,
                height=1024,
                style="photographic",
                seed=7,
                extra_params={"cfg_scale": 6, "output_format": "webp"},
            ),
            output_format="webp",
            seed_offset=1,
        )

        assert adapter._build_url(adapter._build_path()) == (
            "https://api.stability.ai/v2beta/stable-image/generate/sd3"
        )
        assert payload["model"] == "sd3.5-large"
        assert payload["aspect_ratio"] == "3:2"
        assert payload["style_preset"] == "photographic"
        assert payload["negative_prompt"] == "blurry"
        assert payload["cfg_scale"] == 6
        assert payload["output_format"] == "webp"
        assert payload["seed"] == 8

    def test_uses_default_params_for_style_preset_and_output_format(self):
        adapter = StabilityImageAdapter(
            build_model(
                "stability",
                "stable-image-core",
                default_params={
                    "style_preset": "cinematic",
                    "output_format": "jpeg",
                },
            )
        )

        payload = adapter._build_form_data(
            ImageGenerationRequest(
                prompt="A mountain landscape",
                width=1024,
                height=1024,
            ),
            output_format="jpeg",
            seed_offset=0,
        )

        assert payload["style_preset"] == "cinematic"
        assert payload["output_format"] == "jpeg"

    def test_explicit_stability_fields_override_extra_params(self):
        adapter = StabilityImageAdapter(build_model("stability", "sd3.5-large"))

        output_format = adapter._get_output_format(
            ImageGenerationRequest(
                prompt="A dramatic city skyline",
                quality="png",
                extra_params={"output_format": "webp"},
            )
        )
        payload = adapter._build_form_data(
            ImageGenerationRequest(
                prompt="A dramatic city skyline",
                width=1536,
                height=1024,
                style="photographic",
                seed=7,
                extra_params={
                    "style_preset": "anime",
                    "aspect_ratio": "1:1",
                    "seed": 999,
                    "cfg_scale": 6,
                    "model": "wrong-model",
                },
            ),
            output_format=output_format,
            seed_offset=1,
        )

        assert output_format == "webp"
        assert payload["style_preset"] == "photographic"
        assert payload["aspect_ratio"] == "3:2"
        assert payload["seed"] == 8
        assert payload["model"] == "sd3.5-large"
        assert payload["cfg_scale"] == 6


class TestGoogleImageAdapter:
    def test_prefers_first_class_reference_images_field(self):
        adapter = GoogleImageAdapter(build_model("google", "gemini-2.5-flash-image"))

        reference_images, overrides = adapter._split_extra_params(
            ImageGenerationRequest(
                prompt="Edit this image",
                images=[ImageContent(url="https://example.com/primary.png")],
                extra_params={
                    "images": [{"url": "https://example.com/legacy.png"}],
                    "person_generation": "ALLOW_ALL",
                },
            )
        )

        assert [image.url for image in reference_images] == [
            "https://example.com/primary.png"
        ]
        assert "images" not in overrides
        assert overrides["person_generation"] == "ALLOW_ALL"

    def test_supports_legacy_reference_images_from_extra_params(self):
        adapter = GoogleImageAdapter(build_model("google", "gemini-2.5-flash-image"))

        reference_images, overrides = adapter._split_extra_params(
            ImageGenerationRequest(
                prompt="Edit this image",
                extra_params={
                    "images": [{"url": "https://example.com/legacy.png"}],
                    "person_generation": "ALLOW_ALL",
                },
            )
        )

        assert [image.url for image in reference_images] == [
            "https://example.com/legacy.png"
        ]
        assert "images" not in overrides
        assert overrides["person_generation"] == "ALLOW_ALL"

    def test_builds_generation_config_for_nano_banana_models(self):
        adapter = GoogleImageAdapter(
            build_model("google", "gemini-3-pro-image-preview")
        )

        config = adapter._build_generation_config(
            ImageGenerationRequest(
                prompt="A crisp product shot",
                negative_prompt="low quality",
                width=2048,
                height=1024,
                seed=11,
                extra_params={
                    "person_generation": "ALLOW_ADULT",
                    "response_modalities": ["IMAGE"],
                },
            ),
            seed_offset=1,
            overrides={
                "person_generation": "ALLOW_ADULT",
                "response_modalities": ["IMAGE"],
            },
        )

        assert config["seed"] == 12
        assert config["response_modalities"] == ["TEXT", "IMAGE"]
        assert config["image_config"]["aspect_ratio"] == "16:9"
        assert config["image_config"]["image_size"] == "2K"
        assert config["image_config"]["person_generation"] == "ALLOW_ADULT"

    def test_uses_default_params_for_google_image_config(self):
        adapter = GoogleImageAdapter(
            build_model(
                "google",
                "gemini-3-pro-image-preview",
                default_params={
                    "aspect_ratio": "9:16",
                    "image_size": "4K",
                    "person_generation": "ALLOW_ALL",
                    "prominent_people": "ALLOW_ADULT",
                    "output_mime_type": "image/jpeg",
                    "output_compression_quality": 72,
                },
            )
        )

        config = adapter._build_generation_config(
            ImageGenerationRequest(
                prompt="A portrait",
                width=1024,
                height=1024,
            ),
            seed_offset=0,
            overrides=adapter._split_extra_params(
                ImageGenerationRequest(prompt="A portrait")
            )[1],
        )

        assert config["image_config"]["aspect_ratio"] == "9:16"
        assert config["image_config"]["image_size"] == "4K"
        assert config["image_config"]["person_generation"] == "ALLOW_ALL"
        assert config["image_config"]["prominent_people"] == "ALLOW_ADULT"
        assert config["image_config"]["output_mime_type"] == "image/jpeg"
        assert config["image_config"]["output_compression_quality"] == 72

    def test_parses_google_image_response(self):
        adapter = GoogleImageAdapter(build_model("google", "gemini-2.5-flash-image"))
        response = SimpleNamespace(
            candidates=[
                SimpleNamespace(
                    finish_reason="STOP",
                    content=SimpleNamespace(
                        parts=[
                            SimpleNamespace(text="Refined prompt", inline_data=None),
                            SimpleNamespace(
                                text=None,
                                inline_data=SimpleNamespace(
                                    data=b"png-bytes",
                                    mime_type="image/png",
                                ),
                            ),
                        ]
                    ),
                )
            ]
        )

        images = adapter._parse_generated_images(response, fallback_seed=9)

        assert len(images) == 1
        assert images[0].revised_prompt == "Refined prompt"
        assert images[0].seed == 9
        assert images[0].image.format == "png"


class TestVideoFactory:
    def test_supports_runway_and_luma_video_providers(self):
        assert isinstance(
            create_video_adapter(build_model("runway", "gen4.5")),
            RunwayVideoAdapter,
        )
        assert isinstance(
            create_video_adapter(build_model("luma", "ray-2")),
            LumaVideoAdapter,
        )

    def test_supports_kling_and_pika_video_providers(self):
        assert isinstance(
            create_video_adapter(build_model("kling", "kling-v1")),
            KlingVideoAdapter,
        )
        assert isinstance(
            create_video_adapter(build_model("pika", "pika-v1")),
            PikaVideoAdapter,
        )

    def test_supports_siliconflow_volcengine_qwen_video_providers(self):
        assert isinstance(
            create_video_adapter(build_model("siliconflow", "Wan2.1-T2V-14B")),
            SiliconFlowVideoAdapter,
        )
        assert isinstance(
            create_video_adapter(build_model("volcengine", "seedance-1-lite")),
            VolcengineVideoAdapter,
        )
        assert isinstance(
            create_video_adapter(build_model("qwen", "wan2.1-t2v-plus")),
            DashScopeVideoAdapter,
        )
        assert isinstance(
            create_video_adapter(build_model("minimax", "MiniMax-Hailuo-2.3")),
            MiniMaxVideoAdapter,
        )


class TestModelManagerVideoRouting:
    def test_generate_video_uses_text_to_video_without_input_image(self):
        manager = ModelManager()
        fake_model = build_model(
            "runway", "gen4.5", id="model-1", name="Runway", is_enabled=True
        )
        fake_response = VideoGenerationResponse(
            task_id="task-1",
            status=TaskStatus.PENDING,
            model="gen4.5",
        )
        fake_adapter = SimpleNamespace(generate=AsyncMock(return_value=fake_response))

        with (
            patch.object(
                manager, "_get_model_config", AsyncMock(return_value=fake_model)
            ) as mock_get_model,
            patch("app.llm.manager.create_video_adapter", return_value=fake_adapter),
        ):
            result = asyncio.run(
                manager.generate_video({"prompt": "A robot walking in rain"})
            )

        assert result.task_id == "task-1"
        mock_get_model.assert_awaited_once_with(None, ModelType.TEXT_TO_VIDEO)

    def test_generate_video_rejects_legacy_image_input(self):
        manager = ModelManager()
        with pytest.raises(InvalidRequestError):
            asyncio.run(
                manager.generate_video(
                    {
                        "prompt": "Animate this still image",
                        "image": {"url": "https://example.com/input.png"},
                    }
                )
            )

    def test_video_adapter_base_guard_rejects_start_image(self):
        adapter = RunwayVideoAdapter(build_model("runway", "gen4.5"))
        with pytest.raises(InvalidRequestError):
            adapter._ensure_reference_images_supported(
                VideoGenerationRequest(
                    prompt="Animate this still image",
                    start_image=ImageContent(base64="cmVm", format="png"),
                )
            )

    def test_video_adapter_base_guard_allows_missing_start_image(self):
        adapter = RunwayVideoAdapter(build_model("runway", "gen4.5"))
        adapter._ensure_reference_images_supported(
            VideoGenerationRequest(prompt="No reference image")
        )

    def test_video_factory_rejects_unsupported_provider(self):
        from app.llm.errors import UnsupportedOperationError

        with pytest.raises(UnsupportedOperationError) as exc_info:
            create_video_adapter(build_model("unsupported", "nope"))

        assert exc_info.value.operation == "generate_video"

    def test_image_factory_supports_azure_openai_provider(self):
        assert isinstance(
            create_image_adapter(build_model("azure_openai", "gpt-image-1")),
            OpenAIImageAdapter,
        )


class TestRunwayVideoAdapter:
    def test_builds_text_to_video_request_for_supported_model(self):
        adapter = RunwayVideoAdapter(build_model("runway", "gen4.5"))

        path, payload = adapter._build_request(
            VideoGenerationRequest(
                prompt="A drifting spaceship", duration=5, aspect_ratio="16:9"
            )
        )

        assert path == "/v1/text_to_video"
        assert payload["ratio"] == "1280:720"
        assert payload["duration"] == 5

    def test_builds_image_to_video_request_with_prompt_image(self):
        adapter = RunwayVideoAdapter(build_model("runway", "gen4_turbo"))

        path, payload = adapter._build_request(
            VideoGenerationRequest(
                prompt="A drifting spaceship",
                duration=5,
                aspect_ratio="16:9",
                start_image=ImageContent(base64="cmVm", format="png"),
            )
        )

        assert path == "/v1/image_to_video"
        assert payload["promptImage"] == "data:image/png;base64,cmVm"
        assert payload["ratio"] == "1280:720"
        assert payload["duration"] == 5

    def test_rejects_image_request_for_non_image_video_model(self):
        adapter = RunwayVideoAdapter(build_model("runway", "veo3"))

        with pytest.raises(InvalidRequestError):
            adapter._build_request(
                VideoGenerationRequest(
                    prompt="Use this image",
                    start_image=ImageContent(base64="cmVm", format="png"),
                )
            )

    def test_rejects_text_request_for_non_text_video_model(self):
        adapter = RunwayVideoAdapter(build_model("runway", "gen4_turbo"))

        with pytest.raises(InvalidRequestError):
            adapter._build_request(VideoGenerationRequest(prompt="No image provided"))


class TestKlingVideoAdapter:
    def test_builds_legacy_payload_with_string_duration(self):
        adapter = KlingVideoAdapter(build_model("kling", "kling-v1"))

        payload = adapter._build_payload(
            VideoGenerationRequest(
                prompt="A sunset over mountains", duration=5.7, aspect_ratio="16:9"
            )
        )

        assert payload["model_name"] == "kling-v1"
        assert payload["prompt"] == "A sunset over mountains"
        assert payload["duration"] == "6"
        assert payload["aspect_ratio"] == "16:9"

    def test_builds_payload_with_start_image(self):
        adapter = KlingVideoAdapter(build_model("kling", "kling-v1"))

        payload = adapter._build_payload(
            VideoGenerationRequest(
                prompt="A sunset over mountains",
                duration=5,
                aspect_ratio="16:9",
                start_image=ImageContent(base64="cmVm", format="png"),
            )
        )

        assert payload["image"] == "cmVm"

    def test_encodes_image_to_video_task_ids(self):
        adapter = KlingVideoAdapter(build_model("kling", "kling-v1"))

        assert adapter._encode_task_id("task-1", "text2video") == "task-1"
        assert adapter._encode_task_id("task-1", "image2video") == "image2video:task-1"
        assert adapter._decode_task_id("task-1") == ("text2video", "task-1")
        assert adapter._decode_task_id("image2video:task-1") == (
            "image2video",
            "task-1",
        )

    def test_maps_kling_statuses(self):
        adapter = KlingVideoAdapter(build_model("kling", "kling-v1"))

        assert adapter._map_status("submitted") == TaskStatus.PENDING
        assert adapter._map_status("processing") == TaskStatus.PROCESSING
        assert adapter._map_status("succeed") == TaskStatus.COMPLETED
        assert adapter._map_status("failed") == TaskStatus.FAILED
        assert adapter._map_status(None) == TaskStatus.PROCESSING

    def test_extracts_video_url_from_task_result(self):
        adapter = KlingVideoAdapter(build_model("kling", "kling-v1"))

        task = {"task_result": {"videos": [{"url": "https://cdn.kling.ai/video.mp4"}]}}
        assert adapter._extract_video_url(task) == "https://cdn.kling.ai/video.mp4"

        assert adapter._extract_video_url({}) is None
        assert adapter._extract_video_url({"task_result": {}}) is None

    def test_extracts_error_from_task_status_msg(self):
        adapter = KlingVideoAdapter(build_model("kling", "kling-v1"))

        assert (
            adapter._extract_error({"task_status_msg": "Content policy violation"})
            == "Content policy violation"
        )
        assert adapter._extract_error({}) is None


class TestLumaVideoAdapter:
    def test_builds_payload_with_remote_start_image_keyframe(self):
        adapter = LumaVideoAdapter(build_model("luma", "ray-2"))

        payload = adapter._build_payload(
            VideoGenerationRequest(
                prompt="A cinematic reveal",
                start_image=ImageContent(url="https://cdn.example.com/start.png"),
            )
        )

        assert payload["keyframes"] == {
            "frame0": {
                "type": "image",
                "url": "https://cdn.example.com/start.png",
            }
        }

    def test_rejects_base64_start_image_for_direct_luma(self):
        adapter = LumaVideoAdapter(build_model("luma", "ray-2"))

        with pytest.raises(InvalidRequestError):
            adapter._build_payload(
                VideoGenerationRequest(
                    prompt="A cinematic reveal",
                    start_image=ImageContent(base64="cmVm", format="png"),
                )
            )


class TestPikaVideoAdapter:
    def test_builds_payload_with_camel_case_aspect_ratio(self):
        adapter = PikaVideoAdapter(build_model("pika", "pika-v1"))

        payload = adapter._build_payload(
            VideoGenerationRequest(
                prompt="A robot dancing", duration=4, aspect_ratio="9:16"
            )
        )

        assert payload["model"] == "pika-v1"
        assert payload["prompt"] == "A robot dancing"
        assert payload["duration"] == 4
        assert payload["aspectRatio"] == "9:16"

    def test_builds_default_start_image_field(self):
        adapter = PikaVideoAdapter(build_model("pika", "pika-v1"))

        payload = adapter._build_payload(
            VideoGenerationRequest(
                prompt="A robot dancing",
                start_image=ImageContent(base64="cmVm", format="png"),
            )
        )

        assert payload["image_url"] == "data:image/png;base64,cmVm"

    def test_builds_configured_start_image_field(self):
        adapter = PikaVideoAdapter(
            build_model("pika", "pika-v1", config={"start_image_field": "image_url"})
        )

        payload = adapter._build_payload(
            VideoGenerationRequest(
                prompt="A robot dancing",
                start_image=ImageContent(base64="cmVm", format="png"),
            )
        )

        assert payload["image_url"] == "data:image/png;base64,cmVm"

    def test_maps_pika_statuses(self):
        adapter = PikaVideoAdapter(build_model("pika", "pika-v1"))

        assert adapter._map_status("pending") == TaskStatus.PENDING
        assert adapter._map_status("processing") == TaskStatus.PROCESSING
        assert adapter._map_status("finished") == TaskStatus.COMPLETED
        assert adapter._map_status("failed") == TaskStatus.FAILED
        assert adapter._map_status(None) == TaskStatus.PROCESSING

    def test_extracts_video_url_from_result(self):
        adapter = PikaVideoAdapter(build_model("pika", "pika-v1"))

        generation = {"videos": [{"resultUrl": "https://cdn.pika.art/video.mp4"}]}
        assert (
            adapter._extract_video_url(generation) == "https://cdn.pika.art/video.mp4"
        )

        assert adapter._extract_video_url({}) is None
        assert adapter._extract_video_url({"videos": []}) is None

    def test_extracts_error_from_message(self):
        adapter = PikaVideoAdapter(build_model("pika", "pika-v1"))

        assert (
            adapter._extract_error({"message": "Generation failed"})
            == "Generation failed"
        )
        assert adapter._extract_error({"error": "timeout"}) == "timeout"
        assert adapter._extract_error({}) is None


class TestSiliconFlowVideoAdapter:
    def test_builds_payload_with_image_size(self):
        adapter = SiliconFlowVideoAdapter(build_model("siliconflow", "Wan2.1-T2V-14B"))

        payload = adapter._build_payload(
            VideoGenerationRequest(
                prompt="A cat playing piano", duration=5, aspect_ratio="16:9"
            )
        )

        assert payload["model"] == "Wan2.1-T2V-14B"
        assert payload["prompt"] == "A cat playing piano"
        assert payload["image_size"] == "1280x720"

    def test_builds_payload_with_start_image(self):
        adapter = SiliconFlowVideoAdapter(
            build_model("siliconflow", "Wan-AI/Wan2.2-I2V-A14B")
        )

        payload = adapter._build_payload(
            VideoGenerationRequest(
                prompt="A cat playing piano",
                aspect_ratio="16:9",
                start_image=ImageContent(base64="cmVm", format="png"),
            )
        )

        assert payload["image"] == "data:image/png;base64,cmVm"

    def test_rejects_start_image_for_text_video_model(self):
        adapter = SiliconFlowVideoAdapter(build_model("siliconflow", "Wan2.1-T2V-14B"))

        with pytest.raises(InvalidRequestError):
            adapter._build_payload(
                VideoGenerationRequest(
                    prompt="A cat playing piano",
                    start_image=ImageContent(base64="cmVm", format="png"),
                )
            )

    def test_maps_siliconflow_statuses(self):
        adapter = SiliconFlowVideoAdapter(build_model("siliconflow", "Wan2.1-T2V-14B"))

        assert adapter._map_status("InProgress") == TaskStatus.PROCESSING
        assert adapter._map_status("Succeed") == TaskStatus.COMPLETED
        assert adapter._map_status("Failed") == TaskStatus.FAILED
        assert adapter._map_status(None) == TaskStatus.PENDING

    def test_extracts_video_url_from_results(self):
        adapter = SiliconFlowVideoAdapter(build_model("siliconflow", "Wan2.1-T2V-14B"))

        task = {
            "results": {"videos": [{"url": "https://cdn.siliconflow.cn/video.mp4"}]}
        }
        assert (
            adapter._extract_video_url(task) == "https://cdn.siliconflow.cn/video.mp4"
        )

        assert adapter._extract_video_url({}) is None
        assert adapter._extract_video_url({"results": {}}) is None

    def test_extracts_error_from_reason(self):
        adapter = SiliconFlowVideoAdapter(build_model("siliconflow", "Wan2.1-T2V-14B"))

        assert (
            adapter._extract_error({"reason": "Content violation"})
            == "Content violation"
        )
        assert adapter._extract_error({}) is None


class TestVolcengineVideoAdapter:
    def test_builds_payload_with_content_array(self):
        adapter = VolcengineVideoAdapter(build_model("volcengine", "seedance-1-lite"))

        payload = adapter._build_payload(
            VideoGenerationRequest(
                prompt="Ocean waves at sunset", duration=5, aspect_ratio="16:9"
            )
        )

        assert payload["model"] == "seedance-1-lite"
        assert payload["content"] == [{"type": "text", "text": "Ocean waves at sunset"}]
        assert payload["duration"] == 5
        assert payload["ratio"] == "16:9"
        assert "parameters" not in payload

    def test_preserves_supported_extras_without_overriding_required_fields(self):
        adapter = VolcengineVideoAdapter(
            build_model(
                "volcengine",
                "seedance-1-lite",
                default_params={"resolution": "1080p", "watermark": False},
            )
        )

        payload = adapter._build_payload(
            VideoGenerationRequest(
                prompt="Ocean waves at sunset",
                duration=6,
                aspect_ratio="9:16",
                seed=3,
                extra_params={
                    "generate_audio": True,
                    "model": "wrong-model",
                    "content": [],
                    "duration": 99,
                },
            )
        )

        assert payload["model"] == "seedance-1-lite"
        assert payload["content"] == [{"type": "text", "text": "Ocean waves at sunset"}]
        assert payload["duration"] == 6
        assert payload["ratio"] == "9:16"
        assert payload["seed"] == 3
        assert payload["resolution"] == "1080p"
        assert payload["watermark"] is False
        assert payload["generate_audio"] is True

    def test_builds_payload_with_start_image_content(self):
        adapter = VolcengineVideoAdapter(build_model("volcengine", "seedance-1-lite"))

        payload = adapter._build_payload(
            VideoGenerationRequest(
                prompt="Ocean waves at sunset",
                start_image=ImageContent(base64="cmVm", format="png"),
            )
        )

        assert payload["content"] == [
            {"type": "text", "text": "Ocean waves at sunset"},
            {
                "type": "image_url",
                "image_url": {"url": "data:image/png;base64,cmVm"},
                "role": "first_frame",
            },
        ]

    def test_maps_volcengine_statuses(self):
        adapter = VolcengineVideoAdapter(build_model("volcengine", "seedance-1-lite"))

        assert adapter._map_status("running") == TaskStatus.PROCESSING
        assert adapter._map_status("succeeded") == TaskStatus.COMPLETED
        assert adapter._map_status("failed") == TaskStatus.FAILED
        assert adapter._map_status("expired") == TaskStatus.FAILED
        assert adapter._map_status("cancelled") == TaskStatus.CANCELLED
        assert adapter._map_status(None) == TaskStatus.PENDING

    def test_extracts_video_url_from_content(self):
        adapter = VolcengineVideoAdapter(build_model("volcengine", "seedance-1-lite"))

        assert (
            adapter._extract_video_url(
                {"content": {"video_url": "https://cdn.volces.com/current.mp4"}}
            )
            == "https://cdn.volces.com/current.mp4"
        )
        task = {"content": [{"video_url": {"url": "https://cdn.volces.com/video.mp4"}}]}
        assert adapter._extract_video_url(task) == "https://cdn.volces.com/video.mp4"

        assert adapter._extract_video_url({}) is None
        assert adapter._extract_video_url({"content": []}) is None

    def test_completed_task_without_video_is_reported_as_failed(self):
        adapter = VolcengineVideoAdapter(build_model("volcengine", "seedance-1-lite"))
        adapter.client = SimpleNamespace(
            get_task=AsyncMock(return_value={"status": "succeeded", "content": {}})
        )

        response = asyncio.run(adapter.get_status("task-1"))

        assert response.status == TaskStatus.FAILED
        assert response.video is None
        assert response.error

    def test_extracts_error_from_error_dict(self):
        adapter = VolcengineVideoAdapter(build_model("volcengine", "seedance-1-lite"))

        assert (
            adapter._extract_error({"error": {"message": "Quota exceeded"}})
            == "Quota exceeded"
        )
        assert adapter._extract_error({"error": "timeout"}) == "timeout"
        assert adapter._extract_error({}) is None


class TestDashScopeVideoAdapter:
    def test_builds_payload_with_input_parameters(self):
        adapter = DashScopeVideoAdapter(build_model("qwen", "wan2.1-t2v-plus"))

        payload = adapter._build_payload(
            VideoGenerationRequest(
                prompt="A futuristic city", duration=4, aspect_ratio="16:9"
            )
        )

        assert payload["model"] == "wan2.1-t2v-plus"
        assert payload["input"]["prompt"] == "A futuristic city"
        assert payload["parameters"]["duration"] == 4
        assert payload["parameters"]["size"] == "1280*720"

    def test_builds_payload_with_start_image(self):
        adapter = DashScopeVideoAdapter(build_model("qwen", "wan2.6-i2v-flash"))

        payload = adapter._build_payload(
            VideoGenerationRequest(
                prompt="A futuristic city",
                start_image=ImageContent(base64="cmVm", format="png"),
            )
        )

        assert payload["input"]["img_url"] == "data:image/png;base64,cmVm"

    def test_uses_image_to_video_endpoint_for_start_image(self):
        adapter = DashScopeVideoAdapter(build_model("qwen", "wan2.6-i2v-flash"))
        adapter.client = SimpleNamespace(
            create_task=AsyncMock(return_value={"output": {"task_id": "task-1"}})
        )
        adapter.get_status = AsyncMock(
            return_value=VideoGenerationResponse(
                task_id="task-1",
                status=TaskStatus.PENDING,
                model="wan2.6-i2v-flash",
            )
        )

        asyncio.run(
            adapter.generate(
                VideoGenerationRequest(
                    prompt="A futuristic city",
                    start_image=ImageContent(base64="cmVm", format="png"),
                )
            )
        )

        _, kwargs = adapter.client.create_task.await_args
        assert kwargs["path"] == "/services/aigc/video-generation/video-synthesis"

    def test_rejects_start_image_for_text_video_model(self):
        adapter = DashScopeVideoAdapter(build_model("qwen", "wan2.1-t2v-plus"))

        with pytest.raises(InvalidRequestError):
            adapter._build_payload(
                VideoGenerationRequest(
                    prompt="A futuristic city",
                    start_image=ImageContent(base64="cmVm", format="png"),
                )
            )

    def test_maps_dashscope_statuses(self):
        adapter = DashScopeVideoAdapter(build_model("qwen", "wan2.1-t2v-plus"))

        assert adapter._map_status("PENDING") == TaskStatus.PENDING
        assert adapter._map_status("RUNNING") == TaskStatus.PROCESSING
        assert adapter._map_status("SUCCEEDED") == TaskStatus.COMPLETED
        assert adapter._map_status("FAILED") == TaskStatus.FAILED
        assert adapter._map_status(None) == TaskStatus.PENDING

    def test_extracts_video_url_from_output(self):
        adapter = DashScopeVideoAdapter(build_model("qwen", "wan2.1-t2v-plus"))

        task = {"output": {"video_url": "https://cdn.dashscope.com/video.mp4"}}
        assert adapter._extract_video_url(task) == "https://cdn.dashscope.com/video.mp4"

        assert adapter._extract_video_url({}) is None
        assert adapter._extract_video_url({"output": {}}) is None

    def test_extracts_error_from_output_message(self):
        adapter = DashScopeVideoAdapter(build_model("qwen", "wan2.1-t2v-plus"))

        assert (
            adapter._extract_error({"output": {"message": "Generation failed"}})
            == "Generation failed"
        )
        assert adapter._extract_error({"message": "Server error"}) == "Server error"
        assert adapter._extract_error({}) is None
