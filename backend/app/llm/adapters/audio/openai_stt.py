"""
OpenAI Whisper STT 语音识别适配器
"""

import base64
import mimetypes
from typing import Any
from urllib.parse import urlsplit

import httpx2
from pathlib import Path

from app.core.i18n import t
from app.llm.adapters.azure_media import azure_media_endpoint
from app.llm.client_headers import get_llm_client_headers
from app.models.model import Model
from app.llm.types import (
    AudioContent,
    STTRequest,
    STTResponse,
    TranscriptionSegment,
    TranscriptionWord,
)
from app.llm.errors import (
    AuthenticationError,
    RateLimitError,
    ProviderError,
    InvalidRequestError,
)
from .base import BaseSTTAdapter


class OpenAISTTAdapter(BaseSTTAdapter):
    """OpenAI and Azure OpenAI file transcription."""

    # 支持的响应格式
    SUPPORTED_FORMATS = ["json", "text", "srt", "verbose_json", "vtt"]

    def __init__(self, model_config: Model):
        self.model_config = model_config
        self.api_key = model_config.api_key
        self.base_url = (model_config.base_url or "https://api.openai.com/v1").rstrip(
            "/"
        )
        self.model_id = model_config.model_id
        provider = getattr(model_config, "provider", "openai")
        self.provider = getattr(provider, "value", provider)

    async def transcribe(self, request: STTRequest) -> STTResponse:
        """
        语音转文本

        Args:
            request: STT 请求

        Returns:
            STTResponse: 识别结果
        """
        # 获取音频数据
        audio_data = await self._get_audio_data(request)
        if not audio_data:
            raise InvalidRequestError(
                message=t("no_audio_data_provided"),
                provider=self.provider,
                model=self.model_id,
            )

        data = self._transcription_options(request)
        response_format = data["response_format"]
        filename, mime_type = self._audio_metadata(request.audio)
        files = {"file": (filename, audio_data, mime_type)}
        if self.provider == "azure_openai":
            url, deployment = azure_media_endpoint(
                self.model_config, "audio/transcriptions"
            )
            if deployment:
                data["model"] = deployment
            else:
                data.pop("model")
            auth = {"api-key": str(self.api_key)}
        else:
            url = f"{self.base_url}/audio/transcriptions"
            auth = {"Authorization": f"Bearer {self.api_key}"}
        headers = await get_llm_client_headers(auth)

        async with httpx2.AsyncClient(timeout=120.0) as client:
            try:
                response = await client.post(
                    url,
                    files=files,
                    data=data,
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

                # 解析响应
                if response_format in {"text", "srt", "vtt"}:
                    return STTResponse(
                        text=response.text,
                        model=self.model_id,
                    )

                result = response.json()

                # verbose_json 格式包含详细信息
                segments = None
                words = None
                duration = None
                language = None

                if response_format in {"verbose_json", "diarized_json"}:
                    duration = result.get("duration")
                    language = result.get("language")

                    if "segments" in result:
                        segments = [
                            TranscriptionSegment(
                                id=seg["id"] if isinstance(seg.get("id"), int) else i,
                                start=seg.get("start", 0),
                                end=seg.get("end", 0),
                                text=seg.get("text", ""),
                                speaker=seg.get("speaker"),
                            )
                            for i, seg in enumerate(result["segments"])
                        ]

                    if "words" in result:
                        words = [
                            TranscriptionWord(
                                word=w.get("word", ""),
                                start=w.get("start", 0),
                                end=w.get("end", 0),
                            )
                            for w in result["words"]
                        ]

                return STTResponse(
                    text=result.get("text", ""),
                    language=language,
                    languages=self._normalize_languages(result.get("languages")),
                    duration=duration,
                    segments=segments,
                    words=words,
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

    @staticmethod
    def _normalize_languages(value: Any) -> list[str] | None:
        if not isinstance(value, list):
            return None
        languages: list[str] = []
        for item in value:
            if isinstance(item, str):
                code = item
            elif isinstance(item, dict):
                code = item.get("code")
            else:
                code = None
            if isinstance(code, str) and code:
                languages.append(code)
        return languages or None

    def _transcription_options(self, request: STTRequest) -> dict[str, Any]:
        options: dict[str, Any] = {"model": self.model_id}
        response_format = request.response_format
        is_diarized = self.model_id.startswith("gpt-4o-transcribe-diarize")
        is_new_transcribe = (
            self.model_id == "gpt-transcribe"
            or self.model_id.startswith("gpt-transcribe-")
        )
        if is_diarized:
            options["chunking_strategy"] = "auto"
            if response_format not in {"json", "text", "diarized_json"}:
                response_format = "diarized_json"
        elif is_new_transcribe or self.model_id.startswith(
            ("gpt-4o-transcribe", "gpt-4o-mini-transcribe")
        ):
            response_format = "json"
        elif (
            request.timestamp_granularities
            or response_format not in self.SUPPORTED_FORMATS
        ):
            response_format = "verbose_json"

        options["response_format"] = response_format
        if is_new_transcribe:
            languages = request.languages or (
                [request.language] if request.language else []
            )
            if languages:
                options["languages[]"] = languages
            if request.keywords:
                options["keywords[]"] = request.keywords
        elif request.language:
            options["language"] = request.language

        if request.prompt and not is_diarized:
            options["prompt"] = request.prompt
        if request.timestamp_granularities and response_format == "verbose_json":
            options["timestamp_granularities[]"] = request.timestamp_granularities
        return options

    @staticmethod
    def _audio_metadata(audio: AudioContent) -> tuple[str, str]:
        filename = audio.filename or audio.file_path or urlsplit(audio.url or "").path
        filename = Path(filename).name
        mime_type = audio.mime_type or mimetypes.guess_type(filename)[0]
        inline_data = audio.base64 or audio.url or ""
        if not mime_type and inline_data.startswith("data:"):
            mime_type = inline_data[5:].split(";", 1)[0]
        if not filename or not Path(filename).suffix:
            suffix = mimetypes.guess_extension(mime_type) if mime_type else None
            if suffix == ".oga":
                suffix = ".ogg"
            filename = f"audio{suffix or ('.' + audio.format)}"
        return filename, mime_type or mimetypes.guess_type(filename)[
            0
        ] or "application/octet-stream"

    async def _get_audio_data(self, request: STTRequest) -> bytes | None:
        """获取音频数据"""
        audio = request.audio

        if audio.base64:
            return base64.b64decode(audio.base64.split(",", 1)[-1])

        if audio.url and audio.url.startswith("data:"):
            return base64.b64decode(audio.url.split(",", 1)[-1])

        if audio.file_path:
            path = Path(audio.file_path)
            if path.exists():
                return path.read_bytes()

        if audio.url:
            async with httpx2.AsyncClient(timeout=60.0) as client:
                response = await client.get(audio.url)
                if response.status_code == 200:
                    return response.content

        return None
