"""MiniMax asynchronous video-generation adapter."""

from __future__ import annotations

from typing import Any
from urllib.parse import quote

from app.core.i18n import t
from app.llm.errors import ProviderError
from app.llm.types import (
    TaskStatus,
    VideoContent,
    VideoGenerationRequest,
    VideoGenerationResponse,
)
from app.models.model import Model, ModelType

from ..media_utils import append_prompt_directives, image_content_to_data_uri
from ..minimax_client import MiniMaxClient
from .base import BaseVideoAdapter

_MINIMAX_VIDEO_EXTRA_KEYS = {
    "aigc_watermark",
    "fast_pretreatment",
    "prompt_optimizer",
    "resolution",
}
_MINIMAX_H3_MODELS = {"minimax-h3", "minimax-h3-highspeed", "minimax-h3-lite"}
_MINIMAX_H3_EXTRA_KEYS = {
    "aigc_watermark",
    "callback_url",
    "duration",
    "generate_audio",
    "prompt_optimizer",
    "ratio",
    "resolution",
    "response_format",
}


class MiniMaxVideoAdapter(BaseVideoAdapter):
    """Generate and query MiniMax video tasks."""

    def __init__(self, model_config: Model):
        self.model_config = model_config
        self.client = MiniMaxClient(model_config, model_type=ModelType.TEXT_TO_VIDEO)
        self.model_id = model_config.model_id
        self.h3_api = self.model_id.strip().lower() in _MINIMAX_H3_MODELS
        self.provider = "minimax"

    async def generate(
        self, request: VideoGenerationRequest
    ) -> VideoGenerationResponse:
        path = "/v2/video_generation" if self.h3_api else "/video_generation"
        data = await self.client.request(
            "POST", path, json=self._build_payload(request)
        )
        task_id = data.get("task_id")
        if not task_id:
            raise ProviderError(
                message=t("minimax_task_missing_id"),
                provider=self.provider,
                model=self.model_id,
            )
        return await self.get_status(str(task_id))

    async def get_status(self, task_id: str) -> VideoGenerationResponse:
        if self.h3_api:
            return await self._get_h3_status(task_id)
        task = await self.client.request(
            "GET",
            "/query/video_generation",
            params={"task_id": task_id},
            task_id=task_id,
        )
        status = self._map_status(task.get("status"))
        video = None
        error = None

        if status == TaskStatus.COMPLETED:
            file_id = task.get("file_id")
            if file_id:
                file_data = await self.client.request(
                    "GET",
                    "/files/retrieve",
                    params={"file_id": file_id},
                    task_id=task_id,
                )
                video_url = self._extract_video_url(file_data)
                if video_url:
                    video = VideoContent(url=video_url, format="mp4")
            if video is None:
                status = TaskStatus.FAILED
                error = t("minimax_video_response_missing_output")
        elif status == TaskStatus.FAILED:
            error = self._extract_error(task) or t("minimax_video_generation_failed")

        return VideoGenerationResponse(
            task_id=task_id,
            status=status,
            video=video,
            error=error,
            model=self.model_id,
        )

    async def _get_h3_status(self, task_id: str) -> VideoGenerationResponse:
        response = await self.client.request(
            "GET",
            f"/v2/query/video_generation/{quote(task_id, safe='')}",
            task_id=task_id,
        )
        wrapped = response.get("task")
        task = wrapped if isinstance(wrapped, dict) else response
        status = self._map_status(task.get("status"))
        video = None
        error = None
        if status == TaskStatus.COMPLETED:
            content = task.get("content")
            url = content.get("url") if isinstance(content, dict) else None
            if isinstance(url, str) and url:
                video = VideoContent(url=url, format="mp4")
            else:
                status = TaskStatus.FAILED
                error = t("minimax_video_response_missing_output")
        elif status == TaskStatus.FAILED:
            failure = task.get("error")
            message = failure.get("message") if isinstance(failure, dict) else None
            error = str(message) if message else t("minimax_video_generation_failed")
        return VideoGenerationResponse(
            task_id=task_id,
            status=status,
            video=video,
            error=error,
            model=self.model_id,
        )

    def _build_payload(self, request: VideoGenerationRequest) -> dict[str, Any]:
        default_params = getattr(self.model_config, "default_params", None) or {}
        extra_params = request.extra_params or {}
        params = {**default_params, **extra_params}
        prompt = append_prompt_directives(
            request.prompt,
            f"Style: {request.style}" if request.style else None,
            f"Camera movement: {request.camera_motion}"
            if request.camera_motion
            else None,
        )
        if self.h3_api:
            return self._build_h3_payload(request, params, prompt)
        payload = {
            key: value
            for key, value in params.items()
            if key in _MINIMAX_VIDEO_EXTRA_KEYS and value is not None
        }
        payload.update(
            {
                "model": self.model_id,
                "prompt": prompt,
                "duration": request.duration,
            }
        )
        if request.start_image is not None:
            payload["first_frame_image"] = image_content_to_data_uri(
                request.start_image,
                provider=self.provider,
                model=self.model_id,
                field_name="start_image",
            )
        return payload

    def _build_h3_payload(
        self, request: VideoGenerationRequest, params: dict[str, Any], prompt: str
    ) -> dict[str, Any]:
        content: list[dict[str, Any]] = [{"type": "text", "text": prompt}]
        payload = {
            "model": self.model_id,
            "content": content,
            "duration": int(round(request.duration)),
            "ratio": request.aspect_ratio,
            "resolution": "768P",
            **{
                key: value
                for key, value in params.items()
                if key in _MINIMAX_H3_EXTRA_KEYS and value is not None
            },
        }
        if request.start_image is not None:
            url = image_content_to_data_uri(
                request.start_image,
                provider=self.provider,
                model=self.model_id,
                field_name="start_image",
            )
            content.append(
                {"type": "image_url", "image_url": {"url": url}, "role": "first_frame"}
            )
            payload["ratio"] = "adaptive"
        return payload

    @staticmethod
    def _map_status(raw_status: Any) -> TaskStatus:
        status = str(raw_status or "").lower()
        if status in {"success", "succeeded"}:
            return TaskStatus.COMPLETED
        if status in {"fail", "failed"}:
            return TaskStatus.FAILED
        if status in {"cancelled", "canceled"}:
            return TaskStatus.CANCELLED
        if status in {"processing", "running"}:
            return TaskStatus.PROCESSING
        return TaskStatus.PENDING

    @staticmethod
    def _extract_video_url(data: dict[str, Any]) -> str | None:
        file_data = data.get("file")
        if not isinstance(file_data, dict):
            return None
        url = file_data.get("download_url")
        return url if isinstance(url, str) and url else None

    @staticmethod
    def _extract_error(data: dict[str, Any]) -> str | None:
        base_resp = data.get("base_resp")
        if not isinstance(base_resp, dict):
            return None
        message = base_resp.get("status_msg")
        return message if isinstance(message, str) and message else None
