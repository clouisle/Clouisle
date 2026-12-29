import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx2
import pytest

from app.llm.adapters.audio.volcengine_generation import (
    VolcengineAudioGenerationAdapter,
)
from app.llm.adapters.audio.volcengine_tts import VolcengineTTSAdapter
from app.llm.adapters.video.kling import KlingVideoAdapter
from app.llm.adapters.video.luma import LumaVideoAdapter
from app.llm.adapters.video.minimax import MiniMaxVideoAdapter
from app.llm.adapters.video.pika import PikaVideoAdapter
from app.llm.errors import InvalidRequestError, ProviderError
from app.llm.types import (
    AudioGenerationRequest,
    ImageContent,
    TaskStatus,
    VideoGenerationRequest,
)


def config(model):
    return SimpleNamespace(
        model_id=model, api_key="key", base_url=None, config={}, default_params={}
    )


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("response", "status", "error"),
    [
        (
            {"task": {"status": "Success", "content": {"url": 4}}},
            TaskStatus.FAILED,
            "MiniMax video task completed without video output",
        ),
        (
            {"task": {"status": "Fail", "error": {"message": "blocked"}}},
            TaskStatus.FAILED,
            "blocked",
        ),
        (
            {"status": "Fail", "error": "bad"},
            TaskStatus.FAILED,
            "MiniMax video generation failed",
        ),
    ],
)
async def test_h3_status_unusable_output_and_failure(response, status, error):
    adapter = MiniMaxVideoAdapter(config("MiniMax-H3"))
    adapter.client.request = AsyncMock(return_value=response)
    result = await adapter.get_status("a/b")
    adapter.client.request.assert_awaited_once_with(
        "GET", "/v2/query/video_generation/a%2Fb", task_id="a/b"
    )
    assert result.status == status
    assert result.error == error
    assert result.video is None


@pytest.mark.anyio
async def test_h3_missing_task_id():
    adapter = MiniMaxVideoAdapter(config("MiniMax-H3"))
    adapter.client.request = AsyncMock(return_value={})
    with pytest.raises(ProviderError):
        await adapter.generate(VideoGenerationRequest(prompt="test"))


@pytest.mark.anyio
async def test_kling_media_missing_id_and_wrapped_failure():
    adapter = KlingVideoAdapter(config("kling-4.5-preview"))
    adapter.client.create_task = AsyncMock(return_value={"data": {"task_id": "legacy"}})
    with pytest.raises(ProviderError):
        await adapter.generate(VideoGenerationRequest(prompt="test"))
    adapter.client.get_media_task = AsyncMock(
        return_value={"status": "failed", "message": {"code": "blocked"}}
    )
    result = await adapter.get_status("media:abc")
    assert result.status == TaskStatus.FAILED
    assert "blocked" in result.error
    assert adapter._decode_task_id("media:") == ("text2video", "media:")


def test_pika_media_invalid_model_and_inline_image():
    adapter = PikaVideoAdapter(config("pika-2.5"))
    with pytest.raises(InvalidRequestError):
        adapter._build_media_job(
            VideoGenerationRequest(
                prompt="test", start_image=ImageContent(base64="YQ==")
            )
        )
    adapter.model_id = "../invalid"
    with pytest.raises(InvalidRequestError):
        adapter._build_media_job(VideoGenerationRequest(prompt="test"))


@pytest.mark.anyio
async def test_luma_agents_failure_and_reference_validation():
    adapter = LumaVideoAdapter(config("ray-3"))
    adapter.agents_api = True
    adapter.client.get_generation = AsyncMock(
        return_value={"state": "failed", "error": {"code": "blocked"}}
    )
    result = await adapter.get_status("id")
    assert result.status == TaskStatus.FAILED
    assert result.error == "blocked"
    with pytest.raises(InvalidRequestError):
        adapter._build_payload(
            VideoGenerationRequest(prompt="test", start_image=ImageContent())
        )


def test_seed_audio_ark_references_and_format_validation(tmp_path):
    adapter = VolcengineAudioGenerationAdapter(config("doubao-seed-audio-1-5"))
    path = tmp_path / "reference.wav"
    path.write_bytes(b"abc")
    from app.llm.types import AudioContent

    payload, fmt = adapter._build_payload(
        AudioGenerationRequest(
            prompt="test", audio_references=[AudioContent(file_path=str(path))]
        )
    )
    assert fmt == "wav"
    assert payload["content"][1]["audio_url"]["url"] == "data:audio/wav;base64,YWJj"
    with pytest.raises(InvalidRequestError):
        adapter._build_payload(AudioGenerationRequest(prompt="test", format="invalid"))
    with pytest.raises(InvalidRequestError):
        adapter._reference(ImageContent(file_path=str(path)), "image")


def test_seed_tts_3_stream_failure_shapes():
    adapter = VolcengineTTSAdapter(config("doubao-seed-tts-3.0"))
    for data in [
        "[]",
        "not-json",
        json.dumps({"event": "audio", "audio": "%%%"}),
        json.dumps({"event": "error", "error": {"message": "blocked"}}),
    ]:
        with pytest.raises(ProviderError):
            adapter._consume_event("", data)
    assert adapter._consume_event("", '{"event":"final","is_final":false}') == (
        [],
        False,
    )


@pytest.mark.anyio
async def test_seed_audio_ark_missing_urls(monkeypatch):
    real_client = httpx2.AsyncClient
    transport = httpx2.MockTransport(
        lambda request: httpx2.Response(
            200,
            json={
                "content": {"audios": [None, {"url": ""}]},
                "usage": {"duration_ms": 200},
            },
        )
    )
    monkeypatch.setattr(
        httpx2,
        "AsyncClient",
        lambda **kwargs: real_client(transport=transport, **kwargs),
    )
    adapter = VolcengineAudioGenerationAdapter(config("doubao-seed-audio-1-5"))
    with pytest.raises(ProviderError, match="no audio"):
        await adapter.generate(AudioGenerationRequest(prompt="test"))
