from __future__ import annotations

import base64
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import httpx2
import pytest

from app.llm.adapters.audio.openai_stt import OpenAISTTAdapter
from app.llm.adapters.chat.moonshot_adapter import MoonshotAdapter
from app.llm.adapters.chat.openai_responses_adapter import OpenAIResponsesAdapter
from app.llm.errors import InvalidRequestError
from app.llm.types import (
    AudioContent,
    ContentPart,
    ContentType,
    FileContent,
    ImageContent,
    Message,
    MessageRole,
    STTRequest,
    VideoContent,
)


def _cfg(provider: str, model_id: str, base_url: str | None = None, **extra):
    return SimpleNamespace(
        id="cfg-1",
        provider=provider,
        model_id=model_id,
        api_key="sk-fake",
        base_url=base_url,
        config=extra.get("config", {}),
        default_params=extra.get("default_params", {}),
        max_tokens=extra.get("max_tokens"),
        temperature=extra.get("temperature"),
        top_p=extra.get("top_p"),
        presence_penalty=None,
        frequency_penalty=None,
        thinking=extra.get("thinking"),
        reasoning_effort=extra.get("reasoning_effort"),
        extra_body=extra.get("extra_body", {}),
    )


def test_moonshot_adapter_remaining_branches():
    # Non-official API returns disabled by default; bool thinking; keep=all
    custom = MoonshotAdapter(
        _cfg("moonshot", "kimi-k2.5", base_url="https://proxy.example/v1")
    )
    assert custom._legacy_thinking() == {"type": "disabled"}
    assert custom._legacy_thinking(thinking=True) == {"type": "enabled"}
    assert custom._legacy_thinking(thinking={"type": "enabled", "keep": "all"}) == {
        "type": "enabled",
        "keep": "all",
    }

    # Official K3 with thinking.effort + non-canonical effort mapping + response_format
    k3 = MoonshotAdapter(
        _cfg(
            "moonshot",
            "kimi-k3",
            base_url="https://api.moonshot.ai/v1",
            default_params={"max_tokens": 512},
        )
    )
    params = k3._request_params(
        [Message(role=MessageRole.USER, content="hi")],
        None,
        thinking={"effort": "medium"},
        response_format={"type": "json_object"},
    )
    assert params["reasoning_effort"] == "high"
    assert params["max_completion_tokens"] == 512
    assert params["response_format"] == {"type": "json_object"}

    # K3 official rejects non-ms:// image URL & non-ms:// video URL
    with pytest.raises(InvalidRequestError, match="Moonshot file ID"):
        k3._convert_messages(
            [
                Message(
                    role=MessageRole.USER,
                    content=[
                        ContentPart(
                            type=ContentType.IMAGE,
                            image=ImageContent(url="https://example.com/a.png"),
                        )
                    ],
                )
            ]
        )
    with pytest.raises(InvalidRequestError, match="Moonshot file ID"):
        k3._convert_messages(
            [
                Message(
                    role=MessageRole.USER,
                    content=[
                        ContentPart(
                            type=ContentType.VIDEO,
                            video=VideoContent(url="https://example.com/v.mp4"),
                        )
                    ],
                )
            ]
        )
    ok_video = k3._convert_messages(
        [
            Message(
                role=MessageRole.USER,
                content=[
                    ContentPart(
                        type=ContentType.VIDEO,
                        video=VideoContent(url="ms://video-123"),
                    )
                ],
            )
        ]
    )
    assert ok_video[0]["content"][0]["video_url"]["url"] == "ms://video-123"

    # K3 with proxy accepts https:// image URL and dict parts
    k3_proxy = MoonshotAdapter(
        _cfg("moonshot", "kimi-k3", base_url="https://proxy.example/v1")
    )
    conv = k3_proxy._convert_messages(
        [
            Message(
                role=MessageRole.USER,
                content=[
                    ContentPart(
                        type=ContentType.IMAGE,
                        image=ImageContent(url="https://example.com/a.png"),
                    )
                ],
            )
        ]
    )
    assert conv[0]["content"][0]["image_url"]["url"] == "https://example.com/a.png"

    # Non-K3 with effective temperature/top_p
    k2 = MoonshotAdapter(
        _cfg(
            "moonshot",
            "moonshot-v1-8k",
            base_url="https://api.moonshot.cn/v1",
            default_params={"temperature": 0.3, "top_p": 0.9},
        )
    )
    k2_params = k2._request_params(
        [Message(role=MessageRole.USER, content="hi")],
        None,
    )
    assert k2_params["temperature"] == 0.3
    assert k2_params["top_p"] == 0.9


@pytest.mark.anyio
async def test_openai_stt_remaining_branches(tmp_path):
    # gpt-4o-transcribe-diarize defaults to diarized_json
    diarize = OpenAISTTAdapter(_cfg("openai", "gpt-4o-transcribe-diarize"))
    opts = diarize._transcription_options(
        STTRequest(audio=AudioContent(base64="AA=="), response_format="vtt")
    )
    assert opts["response_format"] == "diarized_json"
    assert opts["chunking_strategy"] == "auto"

    # audio metadata: data URI mime inference + .oga -> .ogg normalization
    fn, mime = OpenAISTTAdapter._audio_metadata(
        AudioContent(url="data:audio/ogg;base64,AA==", format="ogg")
    )
    assert fn == "audio.ogg" and mime == "audio/ogg"

    # _get_audio_data: base64, data URI, file_path, remote URL (200 & 404 -> None)
    assert (
        await diarize._get_audio_data(
            STTRequest(
                audio=AudioContent(
                    base64="data:audio/wav;base64," + base64.b64encode(b"123").decode()
                )
            )
        )
        == b"123"
    )
    assert (
        await diarize._get_audio_data(
            STTRequest(
                audio=AudioContent(
                    url="data:audio/wav;base64," + base64.b64encode(b"456").decode()
                )
            )
        )
        == b"456"
    )
    wav_file = tmp_path / "sample.wav"
    wav_file.write_bytes(b"789")
    assert (
        await diarize._get_audio_data(
            STTRequest(audio=AudioContent(file_path=str(wav_file)))
        )
        == b"789"
    )
    assert (
        await diarize._get_audio_data(
            STTRequest(audio=AudioContent(file_path=str(tmp_path / "missing.wav")))
        )
        is None
    )

    mock_http = MagicMock()
    mock_http.__aenter__ = AsyncMock(return_value=mock_http)
    mock_http.__aexit__ = AsyncMock(return_value=False)
    mock_http.get = AsyncMock(
        return_value=httpx2.Response(
            200,
            content=b"remote",
            request=httpx2.Request("GET", "https://audio.example/a.wav"),
        )
    )
    with patch(
        "app.llm.adapters.audio.openai_stt.httpx2.AsyncClient", return_value=mock_http
    ):
        assert (
            await diarize._get_audio_data(
                STTRequest(audio=AudioContent(url="https://audio.example/a.wav"))
            )
            == b"remote"
        )

    # azure_openai without deployment pops model
    azure = OpenAISTTAdapter(
        _cfg(
            "azure_openai",
            "whisper",
            base_url="https://my.openai.azure.com/openai/v1",
        )
    )
    mock_post = MagicMock()
    mock_post.__aenter__ = AsyncMock(return_value=mock_post)
    mock_post.__aexit__ = AsyncMock(return_value=False)
    mock_post.post = AsyncMock(
        return_value=httpx2.Response(
            200,
            json={"text": "hello"},
            request=httpx2.Request("POST", "https://my.openai.azure.com"),
        )
    )
    with (
        patch(
            "app.llm.adapters.audio.openai_stt.azure_media_endpoint",
            return_value=(
                "https://my.openai.azure.com/openai/v1/audio/transcriptions",
                None,
            ),
        ),
        patch(
            "app.llm.adapters.audio.openai_stt.httpx2.AsyncClient",
            return_value=mock_post,
        ),
        patch(
            "app.llm.adapters.audio.openai_stt.get_llm_client_headers",
            new=AsyncMock(return_value={"api-key": "k"}),
        ),
    ):
        res = await azure.transcribe(
            STTRequest(
                audio=AudioContent(base64=base64.b64encode(b"x").decode()),
                response_format="json",
            )
        )
        assert res.text == "hello"
        assert "model" not in mock_post.post.await_args.kwargs["data"]


def test_openai_responses_input_content_list_branches():
    adapter = OpenAIResponsesAdapter(
        _cfg("openai_responses", "gpt-5", base_url="https://api.openai.com/v1")
    )
    parts = adapter._input_content(
        Message(
            role=MessageRole.USER,
            content=[
                ContentPart(type=ContentType.TEXT, text="Look"),
                ContentPart(
                    type=ContentType.FILE,
                    file=FileContent(extracted_text="doc", mime_type="text/plain"),
                ),
                ContentPart(
                    type=ContentType.IMAGE,
                    image=ImageContent(url="https://example.com/cat.png"),
                ),
            ],
        )
    )
    assert isinstance(parts, list) and len(parts) == 3
    assert parts[0] == {"type": "input_text", "text": "Look"}
    assert parts[1] == {"type": "input_text", "text": "doc"}
    assert parts[2]["type"] == "input_image"
