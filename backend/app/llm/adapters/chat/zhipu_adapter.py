"""Zhipu GLM's OpenAI-compatible Chat Completions extensions."""

from typing import Any

from app.llm.errors import InvalidRequestError
from app.llm.types import FileContent, Message, MessageRole, VideoContent

from .openai_compatible_adapter import OpenAICompatibleAdapter


class ZhipuAdapter(OpenAICompatibleAdapter):
    """Serialize GLM's thinking controls, reasoning history, and media parts."""

    _ALWAYS_THINKING = ("glm-5.4", "glm-5.3")
    _THINKING_MODELS = ("glm-5", "glm-4.7", "glm-4.6", "glm-4.5", "glm-4.1v")
    _TOOL_STREAM_MODELS = ("glm-5", "glm-4.7", "glm-4.6")
    _MULTIMODAL_MODELS = (
        "glm-5.4",
        "glm-5.3-flash",
        "glm-5v-turbo",
        "glm-4.6v",
        "glm-4.5v",
        "glm-4v",
    )
    _LEGACY_EFFORT = {
        "none": "none",
        "minimal": "none",
        "low": "high",
        "medium": "high",
        "high": "high",
        "xhigh": "max",
        "max": "max",
    }

    def __init__(self, model_config: Any):
        super().__init__(model_config, provider_hint="zhipu")

    def _thinking_payload(self, **kwargs: Any) -> dict[str, Any]:
        model_id = self.model_id.lower()
        thinking = self.get_effective_thinking(**kwargs)
        if thinking is None:
            thinking = self.extra_body.get("thinking")

        payload: dict[str, Any] = {}
        if isinstance(thinking, dict):
            mode = thinking.get("type")
            if mode in ("enabled", "disabled"):
                payload["type"] = mode
            elif isinstance(thinking.get("enabled"), bool):
                payload["type"] = "enabled" if thinking["enabled"] else "disabled"

            clear_thinking = thinking.get("clear_thinking")
            if isinstance(clear_thinking, bool):
                payload["clear_thinking"] = clear_thinking
        elif isinstance(thinking, bool):
            payload["type"] = "enabled" if thinking else "disabled"

        if model_id.startswith(self._ALWAYS_THINKING) and payload:
            payload["type"] = "enabled"
        return payload

    @property
    def thinking_enabled(self) -> bool:
        model_id = self.model_id.lower()
        if not model_id.startswith(self._THINKING_MODELS):
            return False
        return self._thinking_payload().get("type") != "disabled"

    def get_passthrough_body(self) -> dict[str, Any]:
        body = super().get_passthrough_body()
        body.pop("thinking", None)
        body.pop("reasoning_effort", None)
        return body

    def _provider_request_options(
        self, *, stream: bool, tools: list[dict] | None, **kwargs: Any
    ) -> dict[str, Any]:
        options: dict[str, Any] = {}
        model_id = self.model_id.lower()
        if model_id.startswith(self._THINKING_MODELS):
            thinking = self._thinking_payload(**kwargs)
            if thinking:
                options["thinking"] = thinking

            if thinking.get("type") != "disabled":
                effort = kwargs.get("reasoning_effort")
                runtime_thinking = kwargs.get("thinking")
                if effort is None and isinstance(runtime_thinking, dict):
                    effort = runtime_thinking.get("effort") or runtime_thinking.get(
                        "reasoning_effort"
                    )
                if effort is None:
                    effort = self.reasoning_effort or self.extra_body.get(
                        "reasoning_effort"
                    )
                if isinstance(effort, str):
                    effort = effort.strip().lower()
                    if model_id.startswith(self._ALWAYS_THINKING):
                        if effort in {"low", "high", "max"}:
                            options["reasoning_effort"] = effort
                    elif (
                        model_id.startswith("glm-5.2") and effort in self._LEGACY_EFFORT
                    ):
                        options["reasoning_effort"] = self._LEGACY_EFFORT[effort]

        if stream and tools and model_id.startswith(self._TOOL_STREAM_MODELS):
            options["tool_stream"] = self.extra_body.get("tool_stream", True)
        return options

    def _convert_messages(self, messages: list[Message]) -> list[dict[str, Any]]:
        payload = super()._convert_messages(messages)
        if self.model_id.lower().startswith(self._THINKING_MODELS):
            for original, converted in zip(messages, payload, strict=True):
                if (
                    original.role == MessageRole.ASSISTANT
                    and original.reasoning_content is not None
                ):
                    converted["reasoning_content"] = original.reasoning_content
        return payload

    def _format_video_part(self, video: VideoContent | None) -> dict[str, Any]:
        if not self.model_id.lower().startswith(self._MULTIMODAL_MODELS):
            raise InvalidRequestError(
                message="Video input is unsupported by this GLM model"
            )
        if (
            video is None
            or video.asset_ref
            or not (video.url or "").startswith(("https://", "http://"))
        ):
            raise InvalidRequestError(message="GLM video input requires a video URL")
        return {"type": "video_url", "video_url": {"url": video.url}}

    def _format_file_part(self, file: FileContent | None) -> dict[str, Any]:
        if file is not None and file.extracted_text:
            return {"type": "text", "text": file.extracted_text}
        if not self.model_id.lower().startswith(self._MULTIMODAL_MODELS):
            raise InvalidRequestError(
                message="File input is unsupported by this GLM model"
            )
        if file is None or file.asset_ref:
            raise InvalidRequestError(message="GLM file input requires a file payload")
        if file.base64:
            payload = {"file_data": self._payload_data_uri(file)}
        elif file.url:
            payload = {"file_url": file.url}
        else:
            raise InvalidRequestError(
                message="GLM file input requires file data or a URL"
            )
        if file.filename:
            payload["filename"] = file.filename
        return {"type": "file", "file": payload}
