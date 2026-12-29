"""Volcengine OpenSpeech HTTP SSE text-to-speech adapter."""

from __future__ import annotations

import base64
import json
from typing import Any
from urllib.parse import quote
from uuid import uuid4

import httpx2

from app.core.i18n import t
from app.llm.client_headers import build_llm_client_headers, get_llm_client_headers
from app.llm.errors import (
    AuthenticationError,
    InvalidRequestError,
    ProviderError,
    RateLimitError,
)
from app.llm.types import AudioContent, TTSRequest, TTSResponse
from app.models.model import Model, ModelType, get_effective_model_base_url

from .base import BaseTTSAdapter


class VolcengineTTSAdapter(BaseTTSAdapter):
    """Doubao TTS through OpenSpeech's documented SSE endpoint."""

    provider = "volcengine"
    supported_formats = {"mp3", "ogg_opus", "pcm"}
    completion_code = 20000000

    def __init__(self, model_config: Model):
        self.model_config = model_config
        self.model_id = model_config.model_id
        self.api_key = model_config.api_key
        self.seed_tts_3 = self.model_id.strip().lower() == "doubao-seed-tts-3.0"
        base_url = get_effective_model_base_url(
            self.provider, ModelType.TTS, model_config.base_url, self.model_id
        )
        assert base_url is not None
        self.base_url = base_url.rstrip("/")
        self.default_params = getattr(model_config, "default_params", None) or {}
        self.config = getattr(model_config, "config", None) or {}

    async def synthesize(self, request: TTSRequest) -> TTSResponse:
        payload, audio_format = self._build_payload(request)
        url = self.base_url
        if self.seed_tts_3:
            speaker = self._value("speaker", request.voice) or self._value("voice")
            url = url.replace("{voice_id}", quote(str(speaker), safe=""))
        chunks: list[bytes] = []
        completed = False

        headers = await get_llm_client_headers(self._headers())
        try:
            async with httpx2.AsyncClient(timeout=self._timeout()) as client:
                async with client.stream(
                    "POST",
                    url,
                    json=payload,
                    headers=headers,
                ) as response:
                    if response.status_code >= 400:
                        await response.aread()
                    self._raise_for_status(response)
                    event = ""
                    data_lines: list[str] = []
                    async for line in response.aiter_lines():
                        if self.seed_tts_3:
                            new_chunks, finished = self._consume_event("", line)
                            chunks.extend(new_chunks)
                            completed = completed or finished
                            continue
                        if line:
                            if line.startswith("event:"):
                                event = line[6:].strip()
                            elif line.startswith("data:"):
                                data_lines.append(line[5:].strip())
                            continue

                        event_chunks, event_completed = self._consume_event(
                            event, "\n".join(data_lines)
                        )
                        chunks.extend(event_chunks)
                        completed = completed or event_completed
                        event = ""
                        data_lines = []

                    if data_lines:
                        event_chunks, event_completed = self._consume_event(
                            event, "\n".join(data_lines)
                        )
                        chunks.extend(event_chunks)
                        completed = completed or event_completed
        except httpx2.TimeoutException as exc:
            raise ProviderError(
                message=t("volcengine_request_timeout"),
                provider=self.provider,
                model=self.model_id,
            ) from exc
        except httpx2.RequestError as exc:
            raise ProviderError(
                message=f"Volcengine request failed: {exc}",
                provider=self.provider,
                model=self.model_id,
            ) from exc

        if not completed:
            raise ProviderError(
                message="Volcengine TTS stream ended before completion",
                provider=self.provider,
                model=self.model_id,
            )
        if not chunks:
            raise ProviderError(
                message="Volcengine TTS returned no audio",
                provider=self.provider,
                model=self.model_id,
            )

        return TTSResponse(
            audio=AudioContent(
                base64=base64.b64encode(b"".join(chunks)).decode(),
                format=audio_format,
            ),
            model=self.model_id,
        )

    def _build_payload(self, request: TTSRequest) -> tuple[dict[str, Any], str]:
        if not self.api_key:
            raise AuthenticationError(
                message=t("invalid_volcengine_api_key"),
                provider=self.provider,
                model=self.model_id,
            )
        if not self.model_id:
            raise InvalidRequestError(
                message="Volcengine TTS resource ID is required",
                field="model_id",
                provider=self.provider,
                model=self.model_id,
            )

        speaker = self._value("speaker", request.voice) or self._value("voice")
        if not speaker:
            raise InvalidRequestError(
                message="Volcengine TTS speaker is required",
                field="speaker",
                provider=self.provider,
                model=self.model_id,
            )

        audio_format = (
            request.format
            if "format" in request.model_fields_set
            else self._value("format", default=request.format)
        )
        if audio_format not in self.supported_formats:
            raise InvalidRequestError(
                message=f"Unsupported Volcengine TTS format: {audio_format}",
                field="format",
                provider=self.provider,
                model=self.model_id,
            )

        speed = (
            request.speed
            if "speed" in request.model_fields_set
            else float(self._value("speed", default=request.speed))
        )
        if not 0.5 <= speed <= 2:
            raise InvalidRequestError(
                message="Volcengine TTS speed must be between 0.5 and 2.0",
                field="speed",
                provider=self.provider,
                model=self.model_id,
            )
        sample_rates = {8000, 16000, 22050, 24000, 32000, 44100, 48000}
        if audio_format == "ogg_opus":
            sample_rates = {48000}
        sample_rate = int(
            self._value(
                "sample_rate", default=48000 if audio_format == "ogg_opus" else 24000
            )
        )
        if sample_rate not in sample_rates:
            raise InvalidRequestError(
                message=f"Unsupported Volcengine TTS sample rate: {sample_rate}",
                field="sample_rate",
                provider=self.provider,
                model=self.model_id,
            )
        if self.seed_tts_3:
            return self._build_seed_tts_3_payload(
                request, audio_format, sample_rate, speed
            ), audio_format

        audio_params: dict[str, Any] = {
            "format": audio_format,
            "sample_rate": sample_rate,
            "speech_rate": round((speed - 1) * 100),
        }
        for key in ("bit_rate", "emotion", "emotion_scale", "loudness_rate"):
            value = self._value(key)
            if value is not None:
                audio_params[key] = value

        req_params: dict[str, Any] = {
            "text": request.text,
            "speaker": str(speaker),
            "audio_params": audio_params,
        }
        model_variant = self._value("model")
        if model_variant:
            req_params["model"] = model_variant
        additions = self._value("additions")
        if request.instructions and self.model_id == "seed-tts-2.0":
            additions = (
                json.loads(additions)
                if isinstance(additions, str)
                else dict(additions or {})
            )
            additions["context_texts"] = [request.instructions]
        if additions:
            req_params["additions"] = (
                json.dumps(additions, ensure_ascii=False)
                if isinstance(additions, dict)
                else additions
            )
        return {
            "user": {"uid": str(self._value("uid", default="clouisle"))},
            "req_params": req_params,
        }, audio_format

    def _build_seed_tts_3_payload(
        self, request: TTSRequest, audio_format: str, sample_rate: int, speed: float
    ) -> dict[str, Any]:
        output_format = {"format": audio_format, "sample_rate": sample_rate}
        bit_rate = self._value("bit_rate")
        if bit_rate is not None and audio_format != "pcm":
            output_format["bit_rate"] = bit_rate
        voice_settings = {**self._value("voice_settings", default={}), "speed": speed}
        if request.instructions:
            voice_settings["instructions"] = [request.instructions]
        payload: dict[str, Any] = {
            "text": request.text,
            "model_id": self.model_id,
            "output_format": output_format,
            "voice_settings": voice_settings,
        }
        for key in (
            "language_code",
            "pronunciation_dictionary",
            "session_id",
            "watermark",
            "text_normalization",
        ):
            value = self._value(key)
            if value is not None:
                payload[key] = value
        return payload

    def _headers(self) -> dict[str, str]:
        if self.seed_tts_3:
            return {
                "Content-Type": "application/json",
                "X-Api-Key": str(self.api_key),
                "X-Request-Id": str(uuid4()),
            }
        return build_llm_client_headers(
            {
                "Content-Type": "application/json",
                "Accept": "text/event-stream",
                "X-Api-Key": str(self.api_key),
                "X-Api-Resource-Id": self.model_id.removeprefix("doubao-"),
                "X-Api-Request-Id": str(uuid4()),
            }
        )

    def _consume_event(self, event: str, data: str) -> tuple[list[bytes], bool]:
        if not data:
            return [], False
        try:
            payload = json.loads(data)
        except json.JSONDecodeError as exc:
            raise ProviderError(
                message="Invalid Volcengine TTS stream payload"
                if self.seed_tts_3
                else "Invalid Volcengine TTS SSE payload",
                provider=self.provider,
                model=self.model_id,
            ) from exc
        if not isinstance(payload, dict):
            raise ProviderError(
                message="Invalid Volcengine TTS stream payload",
                provider=self.provider,
                model=self.model_id,
            )
        if self.seed_tts_3:
            return self._consume_seed_tts_3_event(payload)

        code = payload.get("code")
        if code == self.completion_code:
            return [], True
        if code != 0:
            raise ProviderError(
                message=str(payload.get("message") or "Volcengine TTS failed"),
                provider=self.provider,
                model=self.model_id,
            )
        if event == "352" and payload.get("data"):
            return [self._decode_chunk(payload["data"])], False
        return [], False

    def _consume_seed_tts_3_event(
        self, payload: dict[str, Any]
    ) -> tuple[list[bytes], bool]:
        event = payload.get("event")
        if event == "audio":
            return [self._decode_chunk(payload.get("audio"))], False
        if event == "final":
            return [], payload.get("is_final") is True
        if event == "error":
            error = payload.get("error")
            detail = error.get("message") if isinstance(error, dict) else None
            raise ProviderError(
                message=detail or "Volcengine TTS failed",
                provider=self.provider,
                model=self.model_id,
            )
        return [], False

    def _decode_chunk(self, data: Any) -> bytes:
        try:
            return base64.b64decode(data, validate=True)
        except (TypeError, ValueError) as exc:
            raise ProviderError(
                message="Invalid Volcengine TTS audio payload",
                provider=self.provider,
                model=self.model_id,
            ) from exc

    def _raise_for_status(self, response: httpx2.Response) -> None:
        if response.status_code == 401:
            raise AuthenticationError(
                message=t("invalid_volcengine_api_key"),
                provider=self.provider,
                model=self.model_id,
            )
        if response.status_code == 429:
            raise RateLimitError(
                message=t("volcengine_rate_limit_exceeded"),
                provider=self.provider,
                model=self.model_id,
            )
        if response.status_code >= 400:
            raise ProviderError(
                message=f"Volcengine TTS API error: {response.text}",
                status_code=response.status_code,
                provider=self.provider,
                model=self.model_id,
            )

    def _value(self, key: str, explicit: Any = None, default: Any = None) -> Any:
        if explicit not in (None, ""):
            return explicit
        value = self.default_params.get(key)
        if value not in (None, ""):
            return value
        value = self.config.get(key)
        return default if value in (None, "") else value

    def _timeout(self) -> float:
        return float(self.config.get("timeout", 180))
