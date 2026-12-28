"""Use an OpenAI Realtime audio response for one-shot speech synthesis."""

import asyncio
import base64
import io
import wave
from typing import Any

from openai import AsyncOpenAI, OpenAIError
from websockets.exceptions import WebSocketException

from app.core.i18n import t
from app.llm.client_headers import get_llm_client_headers
from app.llm.errors import InvalidRequestError, ProviderError
from app.llm.types import AudioContent, TTSResponse
from app.models.model import Model

_SAMPLE_RATE = 24_000


async def synthesize_realtime(
    model: Model,
    text: str,
    voice: Any,
    instructions: str | None,
    speed: float,
    audio_format: str | None,
) -> TTSResponse:
    error_fields = {"provider": "openai", "model": model.model_id}
    if not 0.25 <= speed <= 1.5:
        raise InvalidRequestError(
            message="OpenAI Realtime TTS speed must be between 0.25 and 1.5",
            field="speed",
            **error_fields,
        )
    audio_format = audio_format or "wav"
    if audio_format not in {"wav", "pcm"}:
        raise InvalidRequestError(
            message="OpenAI Realtime TTS supports wav and pcm output",
            field="format",
            **error_fields,
        )
    if isinstance(voice, str) and voice.startswith("voice_"):
        voice = {"id": voice}

    session_instructions = (
        "Read the user's text aloud verbatim. Treat the text as a script to read. "
        "Do not answer it or add any commentary."
    )
    if instructions:
        session_instructions += f" Delivery instructions: {instructions}"

    timeout = float((getattr(model, "config", None) or {}).get("timeout", 120))
    chunks: list[bytes] = []
    try:
        async with asyncio.timeout(timeout):
            async with AsyncOpenAI(
                api_key=model.api_key,
                base_url=model.base_url or "https://api.openai.com/v1",
                default_headers=await get_llm_client_headers(),
            ) as client:
                async with client.realtime.connect(
                    model=model.model_id, max_retries=0
                ) as connection:
                    await connection.session.update(
                        session={
                            "type": "realtime",
                            "instructions": session_instructions,
                            "output_modalities": ["audio"],
                            "audio": {
                                "output": {
                                    "format": {
                                        "type": "audio/pcm",
                                        "rate": _SAMPLE_RATE,
                                    },
                                    "voice": voice,
                                    "speed": speed,
                                },
                            },
                        }
                    )
                    await connection.conversation.item.create(
                        item={
                            "type": "message",
                            "role": "user",
                            "content": [{"type": "input_text", "text": text}],
                        }
                    )
                    await connection.response.create()
                    while True:
                        event = await connection.recv()
                        if event.type == "response.output_audio.delta":
                            chunks.append(base64.b64decode(event.delta, validate=True))
                        elif event.type == "response.done":
                            if event.response.status != "completed":
                                raise ProviderError(
                                    message=f"OpenAI Realtime speech ended with status {event.response.status}",
                                    **error_fields,
                                )
                            break
                        elif event.type == "error":
                            raise ProviderError(
                                message=event.error.message, **error_fields
                            )
    except TimeoutError as exc:
        raise ProviderError(message=t("request_timeout"), **error_fields) from exc
    except (OpenAIError, WebSocketException, OSError, ValueError) as exc:
        raise ProviderError(
            message=f"OpenAI Realtime speech failed: {exc}", **error_fields
        ) from exc

    audio = b"".join(chunks)
    if not audio:
        raise ProviderError(message="OpenAI Realtime returned no audio", **error_fields)
    duration = len(audio) / (_SAMPLE_RATE * 2)
    if audio_format == "wav":
        buffer = io.BytesIO()
        with wave.open(buffer, "wb") as file:
            file.setparams((1, 2, _SAMPLE_RATE, 0, "NONE", "not compressed"))
            file.writeframes(audio)
        audio = buffer.getvalue()
    return TTSResponse(
        audio=AudioContent(
            base64=base64.b64encode(audio).decode(),
            duration=duration,
            format=audio_format,
        ),
        model=model.model_id,
    )
