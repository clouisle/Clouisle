from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.llm.adapters.image.luma import LumaImageAdapter
from app.llm.adapters.video.dashscope import DashScopeVideoAdapter
from app.llm.adapters.video.kling import KlingVideoAdapter
from app.llm.adapters.video.minimax import MiniMaxVideoAdapter
from app.llm.adapters.video.pika import PikaVideoAdapter
from app.llm.types import (
    ImageContent,
    ImageGenerationRequest,
    TaskStatus,
    VideoGenerationRequest,
)


def config(model_id, base_url=None):
    return SimpleNamespace(
        model_id=model_id,
        base_url=base_url,
        api_key="test",
        config={},
        default_params={},
    )


@pytest.mark.anyio
async def test_pika_25_media_job_and_legacy_endpoint():
    pika = PikaVideoAdapter(config("pika-2.5"))
    assert pika.client.base_url == "https://api.dev.pika.art/v1"
    assert pika.client._headers()["X-API-Key"] == "test"
    pika.client.create_generation = AsyncMock(return_value={"id": "job-1"})
    pika.client.get_generation = AsyncMock(
        return_value={
            "status": "completed",
            "output": {"video": {"url": "https://example.test/pika.mp4"}},
        }
    )

    result = await pika.generate(VideoGenerationRequest(prompt="Motion", duration=5))

    pika.client.create_generation.assert_awaited_once_with(
        "/v1/media/pika/pika-2.5/text-to-video",
        {"prompt": "Motion", "duration_s": 5, "aspect_ratio": "16:9"},
    )
    assert result.status is TaskStatus.COMPLETED
    assert result.video.url == "https://example.test/pika.mp4"
    assert not PikaVideoAdapter(config("pika-v1")).client.media_jobs


@pytest.mark.anyio
async def test_minimax_h3_uses_v2_task_and_direct_video_url():
    minimax = MiniMaxVideoAdapter(config("MiniMax-H3"))
    assert (
        minimax.client._build_url("/v2/video_generation")
        == "https://api.minimax.io/v2/video_generation"
    )
    minimax.client.request = AsyncMock(
        side_effect=[
            {"task_id": "h3-1"},
            {
                "task": {
                    "status": "Success",
                    "content": {"url": "https://example.test/h3.mp4"},
                }
            },
        ]
    )
    result = await minimax.generate(VideoGenerationRequest(prompt="Motion", duration=5))

    assert result.status is TaskStatus.COMPLETED
    assert result.video.url == "https://example.test/h3.mp4"
    create, query = minimax.client.request.await_args_list
    assert create.args == ("POST", "/v2/video_generation")
    assert create.kwargs["json"]["content"] == [{"type": "text", "text": "Motion"}]
    assert create.kwargs["json"]["resolution"] == "768P"
    assert query.args == ("GET", "/v2/query/video_generation/h3-1")


@pytest.mark.parametrize(
    "model_id",
    [
        "MiniMax-H3-Max",
        "MiniMax-H3-Max-Turbo",
        "MiniMax-H3-MG",
        "MiniMax-H3-NC",
        "H3-Max",
        "H3-Max-Turbo",
        "H3-MG",
        "H3-NC",
    ],
)
def test_minimax_h3_official_variants_use_h3_v2_api(model_id):
    from app.models.model import (
        ModelProvider,
        ModelType,
        get_effective_model_base_url,
    )

    adapter = MiniMaxVideoAdapter(config(model_id))
    assert adapter.h3_api is True
    assert adapter.client.base_url == "https://api.minimax.io/v2"
    payload = adapter._build_payload(VideoGenerationRequest(prompt="Ocean", duration=5))
    assert payload["model"] == model_id
    assert payload["content"] == [{"type": "text", "text": "Ocean"}]
    assert (
        get_effective_model_base_url(
            ModelProvider.MINIMAX,
            ModelType.TEXT_TO_VIDEO,
            None,
            model_id,
        )
        == "https://api.minimax.io/v2"
    )
    assert (
        get_effective_model_base_url(
            ModelProvider.MINIMAX,
            ModelType.TEXT_TO_VIDEO,
            None,
            "MiniMax-Hailuo-2.3",
        )
        == "https://api.minimax.cn/v1"
    )


def test_minimax_h3_resolution_default_and_generate_audio_key():
    adapter = MiniMaxVideoAdapter(config("MiniMax-H3"))
    default_payload = adapter._build_payload(
        VideoGenerationRequest(
            prompt="Ocean",
            duration=5,
            extra_params={"audio": True, "generate_audio": False},
        )
    )
    assert default_payload["resolution"] == "768P"
    assert default_payload["generate_audio"] is False
    assert "audio" not in default_payload

    override_payload = adapter._build_payload(
        VideoGenerationRequest(
            prompt="Ocean",
            duration=5,
            start_image=ImageContent(url="https://example.test/start.png"),
            extra_params={"resolution": "2K"},
        )
    )
    assert override_payload["resolution"] == "2K"
    assert override_payload["ratio"] == "adaptive"


def test_kling_media_promotes_audio_setting_not_sound():
    kling = KlingVideoAdapter(config("kling-4.5-preview"))
    payload = kling._build_payload(
        VideoGenerationRequest(
            prompt="Motion",
            duration=5,
            extra_params={"audio": True, "sound": False, "resolution": "720P"},
        )
    )
    assert payload["settings"]["audio"] is True
    assert payload["settings"]["resolution"] == "720P"
    assert "sound" not in payload["settings"]


@pytest.mark.anyio
async def test_kling_45_uses_regional_media_task():
    kling = KlingVideoAdapter(config("kling-4.5-preview"))
    assert kling.client.base_url == "https://api-singapore.klingai.com"
    kling.client.create_task = AsyncMock(return_value={"id": "task-1"})
    kling.client.get_media_task = AsyncMock(
        return_value={
            "status": "succeeded",
            "outputs": [{"type": "video", "url": "https://example.test/kling.mp4"}],
        }
    )
    result = await kling.generate(VideoGenerationRequest(prompt="Motion", duration=5))

    assert result.task_id == "media:task-1"
    assert result.status is TaskStatus.COMPLETED
    assert result.video.url == "https://example.test/kling.mp4"
    kling.client.get_media_task.assert_awaited_once_with("task-1")
    create = kling.client.create_task.await_args
    assert create.args[0] == "/text-to-video/kling-4.5-preview"
    assert create.args[1]["settings"]["duration"] == 5


@pytest.mark.anyio
async def test_luma_agents_image_uses_native_reference_and_signed_output():
    luma = LumaImageAdapter(config("uni-1"))
    assert luma.client.base_url == "https://agents.lumalabs.ai/v1"
    luma.client.create_generation = AsyncMock(return_value={"id": "image-1"})
    luma.client.wait_for_generation = AsyncMock(
        return_value={
            "state": "completed",
            "assets": {"image": "https://example.test/generated.webp?signature=sample"},
        }
    )
    result = await luma.generate(
        ImageGenerationRequest(
            prompt="Image", images=[ImageContent(base64="aW1n", format="png")]
        )
    )

    assert result.images[0].image.format == "webp"
    path, body = luma.client.create_generation.await_args.args
    assert path == "/v1/generations"
    assert body["type"] == "image"
    assert body["image_ref"] == [{"data": "aW1n", "media_type": "image/png"}]


def test_wan_27_preserves_workspace_and_uses_media_array():
    workspace = "https://example.cn-beijing.maas.aliyuncs.com/api/v1"
    wan = DashScopeVideoAdapter(config("wan2.7-i2v", workspace))
    assert wan.client.base_url == workspace
    payload = wan._build_payload(
        VideoGenerationRequest(
            prompt="Motion",
            start_image=ImageContent(url="https://example.test/frame.png"),
        )
    )
    assert payload["input"]["media"] == [
        {"type": "first_frame", "url": "https://example.test/frame.png"}
    ]
