"""
OpenAI TTS 语音合成适配器
"""

import base64
import httpx2

from app.core.i18n import t
from app.llm.adapters.azure_media import azure_media_endpoint
from app.llm.client_headers import get_llm_client_headers
from app.models.model import Model
from app.llm.types import TTSRequest, TTSResponse, AudioContent
from app.llm.errors import (
    AuthenticationError,
    RateLimitError,
    ProviderError,
    InvalidRequestError,
)
from .base import BaseTTSAdapter
from .openai_realtime_tts import synthesize_realtime


class OpenAITTSAdapter(BaseTTSAdapter):
    """OpenAI TTS 语音合成适配器"""

    # OpenAI TTS 支持的声音
    LEGACY_VOICES = {
        "alloy",
        "ash",
        "coral",
        "echo",
        "fable",
        "onyx",
        "nova",
        "sage",
        "shimmer",
    }

    # 支持的格式
    SUPPORTED_FORMATS = ["mp3", "opus", "aac", "flac", "wav", "pcm"]

    def __init__(self, model_config: Model):
        self.model_config = model_config
        self.api_key = model_config.api_key
        self.base_url = (model_config.base_url or "https://api.openai.com/v1").rstrip(
            "/"
        )
        self.model_id = model_config.model_id
        provider = getattr(model_config, "provider", "openai")
        self.provider = getattr(provider, "value", provider)
        self.default_params = getattr(model_config, "default_params", None) or {}
        self.config = getattr(model_config, "config", None) or {}

    async def synthesize(self, request: TTSRequest) -> TTSResponse:
        """
        文本转语音

        Args:
            request: TTS 请求

        Returns:
            TTSResponse: 合成结果
        """
        voice = request.voice or self.default_params.get("voice") or "alloy"
        instructions = request.instructions or self.default_params.get("instructions")
        speed = (
            request.speed
            if "speed" in request.model_fields_set
            else float(self.default_params.get("speed", request.speed))
        )
        audio_format = (
            request.format
            if "format" in request.model_fields_set
            else self.default_params.get("format")
        )
        if self.provider == "openai" and self.model_id.startswith("gpt-realtime"):
            return await synthesize_realtime(
                self.model_config,
                request.text,
                voice,
                instructions,
                speed,
                audio_format,
            )

        is_legacy = self.model_id in {"tts-1", "tts-1-hd"}
        if is_legacy and voice not in self.LEGACY_VOICES:
            voice = "alloy"
        elif isinstance(voice, str) and voice.startswith("voice_"):
            voice = {"id": voice}
        if audio_format not in self.SUPPORTED_FORMATS:
            audio_format = "mp3"

        payload = {
            "model": self.model_id,
            "input": request.text,
            "voice": voice,
            "response_format": audio_format,
            "speed": speed,
        }
        if not is_legacy and instructions:
            payload["instructions"] = instructions

        if self.provider == "azure_openai":
            url, deployment = azure_media_endpoint(self.model_config, "audio/speech")
            if deployment:
                payload["model"] = deployment
            else:
                payload.pop("model")
            auth = {"api-key": str(self.api_key)}
        else:
            url = f"{self.base_url}/audio/speech"
            auth = {"Authorization": f"Bearer {self.api_key}"}
        headers = await get_llm_client_headers(
            {**auth, "Content-Type": "application/json"}
        )

        async with httpx2.AsyncClient(timeout=60.0) as client:
            try:
                response = await client.post(
                    url,
                    json=payload,
                    headers=headers,
                )

                if response.status_code == 401:
                    raise AuthenticationError(
                        message=t("invalid_api_key"),
                        provider=self.provider,
                        model=self.model_id,
                    )
                elif response.status_code == 429:
                    raise RateLimitError(
                        message=t("rate_limit_exceeded"),
                        provider=self.provider,
                        model=self.model_id,
                    )
                elif response.status_code == 400:
                    error_data = response.json()
                    error_msg = error_data.get("error", {}).get(
                        "message", t("bad_request")
                    )
                    raise InvalidRequestError(
                        message=error_msg,
                        provider=self.provider,
                        model=self.model_id,
                    )
                elif response.status_code != 200:
                    raise ProviderError(
                        message=f"OpenAI API error: {response.text}",
                        status_code=response.status_code,
                        provider=self.provider,
                        model=self.model_id,
                    )

                # 响应是音频二进制数据
                audio_data = response.content
                audio_base64 = base64.b64encode(audio_data).decode("utf-8")

                return TTSResponse(
                    audio=AudioContent(
                        base64=audio_base64,
                        format=audio_format,
                    ),
                    model=self.model_id,
                )

            except httpx2.TimeoutException:
                raise ProviderError(
                    message=t("request_timeout"),
                    provider=self.provider,
                    model=self.model_id,
                )
            except httpx2.RequestError as e:
                raise ProviderError(
                    message=f"Request error: {str(e)}",
                    provider=self.provider,
                    model=self.model_id,
                )
