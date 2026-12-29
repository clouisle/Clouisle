import base64
import io
import wave
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import httpx2
import pytest

from app.llm.adapters.audio.openai_stt import OpenAISTTAdapter
from app.llm.adapters.audio.openai_tts import OpenAITTSAdapter
from app.llm.errors import AuthenticationError, InvalidRequestError, ProviderError
from app.llm.types import AudioContent, STTRequest, TTSRequest


class AsyncClient:
    def __init__(self, response=None, error=None, **_kwargs):
        self.response = response
        self.error = error
        self.post = AsyncMock(side_effect=error, return_value=response)
        self.get = AsyncMock(side_effect=error, return_value=response)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_args):
        return None


def model(model_id: str):
    return SimpleNamespace(api_key="mock-key", base_url=None, model_id=model_id)


@pytest.mark.anyio
async def test_azure_versioned_tts_routes_by_deployment_and_forwards_current_voice():
    settings = model("gpt-4o-mini-tts")
    settings.provider = "azure_openai"
    settings.base_url = "https://example.openai.azure.com"
    settings.config = {
        "deployment_name": "prod speech",
        "api_version": "2025-04-01-preview",
    }
    settings.default_params = {"voice": "marin", "instructions": "Speak gently"}
    client = AsyncClient(SimpleNamespace(status_code=200, content=b"audio"))

    with patch(
        "app.llm.adapters.audio.openai_tts.httpx2.AsyncClient", return_value=client
    ):
        await OpenAITTSAdapter(settings).synthesize(TTSRequest(text="Hello"))

    call = client.post.await_args
    assert call.args == (
        "https://example.openai.azure.com/openai/deployments/prod%20speech/audio/speech?api-version=2025-04-01-preview",
    )
    assert call.kwargs["headers"]["api-key"] == "mock-key"
    assert call.kwargs["json"]["voice"] == "marin"
    assert call.kwargs["json"]["instructions"] == "Speak gently"
    assert "model" not in call.kwargs["json"]


@pytest.mark.anyio
async def test_openai_realtime_speech_collects_audio_and_wraps_default_wav():
    connection = MagicMock()
    connection.session.update = AsyncMock()
    connection.conversation.item.create = AsyncMock()
    connection.response.create = AsyncMock()
    connection.recv = AsyncMock(
        side_effect=[
            SimpleNamespace(type="session.updated"),
            SimpleNamespace(type="response.output_audio.delta", delta="AQIDBA=="),
            SimpleNamespace(
                type="response.done", response=SimpleNamespace(status="completed")
            ),
        ]
    )
    websocket = MagicMock()
    websocket.__aenter__.return_value = connection
    client = MagicMock()
    client.realtime.connect.return_value = websocket
    client_context = MagicMock()
    client_context.__aenter__.return_value = client

    model_id = "gpt-realtime-2.1-mini"
    with patch(
        "app.llm.adapters.audio.openai_realtime_tts.AsyncOpenAI",
        return_value=client_context,
    ):
        result = await OpenAITTSAdapter(model(model_id)).synthesize(
            TTSRequest(text="Hello", voice="voice_test", instructions="Speak softly")
        )

    client.realtime.connect.assert_called_once_with(model=model_id, max_retries=0)
    session = connection.session.update.await_args.kwargs["session"]
    assert session["audio"]["output"]["voice"] == {"id": "voice_test"}
    assert "Speak softly" in session["instructions"]
    assert connection.conversation.item.create.await_args.kwargs["item"]["content"] == [
        {"type": "input_text", "text": "Hello"}
    ]
    assert result.audio.format == "wav"
    with wave.open(io.BytesIO(base64.b64decode(result.audio.base64)), "rb") as audio:
        assert audio.getframerate() == 24000
        assert audio.readframes(2) == b"\x01\x02\x03\x04"


@pytest.mark.anyio
async def test_tts_normalizes_options_and_returns_encoded_audio():
    client = AsyncClient(SimpleNamespace(status_code=200, content=b"audio"))
    adapter = OpenAITTSAdapter(model("tts-1"))

    with patch(
        "app.llm.adapters.audio.openai_tts.httpx2.AsyncClient", return_value=client
    ):
        result = await adapter.synthesize(
            TTSRequest(text="Hello", voice="unsupported", format="other", speed=1.25)
        )

    assert result.audio.base64 == "YXVkaW8="
    assert result.audio.format == "mp3"
    from app.llm.client_headers import build_llm_client_headers

    client.post.assert_awaited_once_with(
        "https://api.openai.com/v1/audio/speech",
        json={
            "model": "tts-1",
            "input": "Hello",
            "voice": "alloy",
            "response_format": "mp3",
            "speed": 1.25,
        },
        headers=build_llm_client_headers(
            {
                "Authorization": "Bearer mock-key",
                "Content-Type": "application/json",
            }
        ),
    )


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("response", "expected"),
    [
        (SimpleNamespace(status_code=401), AuthenticationError),
        (
            SimpleNamespace(
                status_code=400,
                json=lambda: {"error": {"message": "invalid text"}},
            ),
            InvalidRequestError,
        ),
        (SimpleNamespace(status_code=503, text="unavailable"), ProviderError),
    ],
)
async def test_tts_translates_provider_failures(response, expected):
    with patch(
        "app.llm.adapters.audio.openai_tts.httpx2.AsyncClient",
        return_value=AsyncClient(response),
    ):
        with pytest.raises(expected):
            await OpenAITTSAdapter(model("tts-1")).synthesize(TTSRequest(text="Hello"))


@pytest.mark.anyio
async def test_tts_translates_transport_failures():
    request = httpx2.Request("POST", "https://api.openai.com")
    for error in (
        httpx2.TimeoutException("timed out", request=request),
        httpx2.RequestError("offline", request=request),
    ):
        with patch(
            "app.llm.adapters.audio.openai_tts.httpx2.AsyncClient",
            return_value=AsyncClient(error=error),
        ):
            with pytest.raises(ProviderError):
                await OpenAITTSAdapter(model("tts-1")).synthesize(
                    TTSRequest(text="Hello")
                )


@pytest.mark.anyio
async def test_stt_posts_audio_options_and_parses_verbose_response():
    response = SimpleNamespace(
        status_code=200,
        json=lambda: {
            "text": "Hello",
            "language": "en",
            "duration": 1.5,
            "segments": [{"id": 2, "start": 0, "end": 1.5, "text": "Hello"}],
            "words": [{"word": "Hello", "start": 0, "end": 1.5}],
        },
    )
    client = AsyncClient(response)
    adapter = OpenAISTTAdapter(model("whisper-1"))

    with patch(
        "app.llm.adapters.audio.openai_stt.httpx2.AsyncClient", return_value=client
    ):
        result = await adapter.transcribe(
            STTRequest(
                audio=AudioContent(base64="YXVkaW8="),
                language="en",
                prompt="Names",
                response_format="unsupported",
                timestamp_granularities=["word", "segment"],
            )
        )

    assert result.text == "Hello"
    assert result.language == "en"
    assert result.duration == 1.5
    assert result.segments and result.segments[0].id == 2
    assert result.words and result.words[0].word == "Hello"
    assert client.post.await_args.kwargs["data"] == {
        "model": "whisper-1",
        "response_format": "verbose_json",
        "language": "en",
        "prompt": "Names",
        "timestamp_granularities[]": ["word", "segment"],
    }


@pytest.mark.anyio
async def test_stt_handles_text_and_missing_audio():
    adapter = OpenAISTTAdapter(model("whisper-1"))
    adapter._get_audio_data = AsyncMock(return_value=b"audio")
    client = AsyncClient(SimpleNamespace(status_code=200, text="Transcript"))

    with patch(
        "app.llm.adapters.audio.openai_stt.httpx2.AsyncClient", return_value=client
    ):
        result = await adapter.transcribe(
            STTRequest(audio=AudioContent(base64="YQ=="), response_format="text")
        )
    assert result.text == "Transcript"

    adapter._get_audio_data = AsyncMock(return_value=None)
    with pytest.raises(InvalidRequestError):
        await adapter.transcribe(STTRequest(audio=AudioContent()))


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("response", "expected"),
    [
        (SimpleNamespace(status_code=401), AuthenticationError),
        (
            SimpleNamespace(
                status_code=400,
                json=lambda: {"error": {"message": "invalid audio"}},
            ),
            InvalidRequestError,
        ),
        (SimpleNamespace(status_code=503, text="unavailable"), ProviderError),
    ],
)
async def test_stt_translates_provider_failures(response, expected):
    adapter = OpenAISTTAdapter(model("whisper-1"))
    adapter._get_audio_data = AsyncMock(return_value=b"audio")
    with patch(
        "app.llm.adapters.audio.openai_stt.httpx2.AsyncClient",
        return_value=AsyncClient(response),
    ):
        with pytest.raises(expected):
            await adapter.transcribe(STTRequest(audio=AudioContent(base64="YQ==")))


@pytest.mark.anyio
async def test_stt_translates_transport_failures():
    adapter = OpenAISTTAdapter(model("whisper-1"))
    adapter._get_audio_data = AsyncMock(return_value=b"audio")
    request = httpx2.Request("POST", "https://api.openai.com")
    for error in (
        httpx2.TimeoutException("timed out", request=request),
        httpx2.RequestError("offline", request=request),
    ):
        with patch(
            "app.llm.adapters.audio.openai_stt.httpx2.AsyncClient",
            return_value=AsyncClient(error=error),
        ):
            with pytest.raises(ProviderError):
                await adapter.transcribe(STTRequest(audio=AudioContent(base64="YQ==")))


@pytest.mark.anyio
async def test_stt_loads_audio_from_file_and_url(tmp_path):
    audio_file = tmp_path / "audio.mp3"
    audio_file.write_bytes(b"file-audio")
    adapter = OpenAISTTAdapter(model("whisper-1"))

    assert (
        await adapter._get_audio_data(
            STTRequest(audio=AudioContent(file_path=str(audio_file)))
        )
        == b"file-audio"
    )

    client = AsyncClient(SimpleNamespace(status_code=200, content=b"url-audio"))
    with patch(
        "app.llm.adapters.audio.openai_stt.httpx2.AsyncClient", return_value=client
    ):
        assert (
            await adapter._get_audio_data(
                STTRequest(audio=AudioContent(url="https://example.test/audio"))
            )
            == b"url-audio"
        )


@pytest.mark.anyio
async def test_azure_v1_stt_uses_real_file_metadata_and_gpt_transcribe_fields():
    settings = model("gpt-transcribe")
    settings.provider = "azure_openai"
    settings.base_url = "https://example.openai.azure.com/openai/v1/"
    settings.config = {"deployment_name": "team-transcriber"}
    response = SimpleNamespace(
        status_code=200, json=lambda: {"text": "Hello", "languages": ["en", "fr"]}
    )
    client = AsyncClient(response)
    with patch(
        "app.llm.adapters.audio.openai_stt.httpx2.AsyncClient", return_value=client
    ):
        result = await OpenAISTTAdapter(settings).transcribe(
            STTRequest(
                audio=AudioContent(base64="YQ==", filename="meeting.wav"),
                language="en",
                languages=["en", "fr"],
                keywords=["Clouisle", "GPT"],
            )
        )
    call = client.post.await_args
    assert call.args == (
        "https://example.openai.azure.com/openai/v1/audio/transcriptions",
    )
    assert call.kwargs["headers"]["api-key"] == "mock-key"
    filename, chunk, mime_type = call.kwargs["files"]["file"]
    assert (filename, chunk) == ("meeting.wav", b"a")
    assert mime_type in {"audio/wav", "audio/x-wav"}
    assert call.kwargs["data"] == {
        "model": "team-transcriber",
        "response_format": "json",
        "languages[]": ["en", "fr"],
        "keywords[]": ["Clouisle", "GPT"],
    }
    assert result.languages == ["en", "fr"]


@pytest.mark.anyio
async def test_stt_normalizes_language_objects_to_codes():
    settings = model("gpt-transcribe")
    response = SimpleNamespace(
        status_code=200,
        json=lambda: {
            "text": "Hello",
            "languages": [{"code": "en"}, {"code": "fr"}, "de", None, {}],
        },
    )
    client = AsyncClient(response)
    with patch(
        "app.llm.adapters.audio.openai_stt.httpx2.AsyncClient", return_value=client
    ):
        result = await OpenAISTTAdapter(settings).transcribe(
            STTRequest(audio=AudioContent(base64="YQ=="))
        )
    assert result.languages == ["en", "fr", "de"]
    assert OpenAISTTAdapter._normalize_languages("en") is None
    assert OpenAISTTAdapter._normalize_languages([]) is None


@pytest.mark.anyio
async def test_diarization_keeps_speakers_and_whisper_subtitles_are_plain_text():
    client = AsyncClient(
        SimpleNamespace(
            status_code=200,
            json=lambda: {
                "text": "Hello",
                "segments": [
                    {
                        "id": "segment-1",
                        "speaker": "A",
                        "start": 0,
                        "end": 1,
                        "text": "Hello",
                    }
                ],
            },
        )
    )
    request = STTRequest(
        audio=AudioContent(base64="YQ=="),
        response_format="diarized_json",
        prompt="Should not be sent to diarization",
    )
    with patch(
        "app.llm.adapters.audio.openai_stt.httpx2.AsyncClient", return_value=client
    ):
        result = await OpenAISTTAdapter(model("gpt-4o-transcribe-diarize")).transcribe(
            request
        )
    assert result.segments[0].speaker == "A"
    assert client.post.await_args.kwargs["data"] == {
        "model": "gpt-4o-transcribe-diarize",
        "response_format": "diarized_json",
        "chunking_strategy": "auto",
    }

    subtitle = "WEBVTT\n\n00:00.000 --> 00:01.000\nHello"
    client = AsyncClient(SimpleNamespace(status_code=200, text=subtitle))
    with patch(
        "app.llm.adapters.audio.openai_stt.httpx2.AsyncClient", return_value=client
    ):
        result = await OpenAISTTAdapter(model("whisper-1")).transcribe(
            STTRequest(audio=AudioContent(base64="YQ=="), response_format="vtt")
        )
    assert result.text == subtitle
