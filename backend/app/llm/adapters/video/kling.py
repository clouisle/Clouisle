"""
Kling text-to-video adapter.
"""

from __future__ import annotations

from typing import Any

from app.core.i18n import t
from app.llm.errors import ProviderError
from app.llm.types import (
    TaskStatus,
    VideoContent,
    VideoGenerationRequest,
    VideoGenerationResponse,
)
from app.models.model import Model

from ..kling_client import KlingClient
from ..media_utils import append_prompt_directives, image_content_to_raw_base64
from .base import BaseVideoAdapter

_KLING_MEDIA_MODELS = {
    "kling-3.0",
    "kling-3.0-turbo",
    "kling-4.0",
    "kling-4.0-flash",
    "kling-4.5-preview",
}


class KlingVideoAdapter(BaseVideoAdapter):
    """Kling AI video-generation adapter."""

    def __init__(self, model_config: Model):
        self.model_config = model_config
        self.client = KlingClient(model_config)
        self.model_id = model_config.model_id
        self.media_api = self.model_id.lower() in _KLING_MEDIA_MODELS

    async def generate(
        self, request: VideoGenerationRequest
    ) -> VideoGenerationResponse:
        task_type = "image2video" if request.start_image is not None else "text2video"
        if self.media_api:
            operation = (
                "image-to-video" if request.start_image is not None else "text-to-video"
            )
            path = f"/{operation}/{self.model_id.lower()}"
        else:
            path = f"/v1/videos/{task_type}"
        response = await self.client.create_task(path, self._build_payload(request))
        task = self._unwrap_task(response)
        task_id = task.get("id") if self.media_api else task.get("task_id")
        if not task_id:
            raise ProviderError(
                message=t("kling_task_missing_id"),
                provider="kling",
                model=self.model_id,
            )
        return await self.get_status(
            self._encode_task_id(str(task_id), "media" if self.media_api else task_type)
        )

    async def get_status(self, task_id: str) -> VideoGenerationResponse:
        task_type, raw_task_id = self._decode_task_id(task_id)
        if task_type == "media" or self.media_api:
            task = await self.client.get_media_task(raw_task_id)
        else:
            task = self._unwrap_task(
                await self.client.get_task(raw_task_id, task_type=task_type)
            )
        status = self._map_status(task.get("status") or task.get("task_status"))
        video_url = self._extract_video_url(task)
        return VideoGenerationResponse(
            task_id=task_id,
            status=status,
            video=VideoContent(url=video_url, format="mp4") if video_url else None,
            error=None if status != TaskStatus.FAILED else self._extract_error(task),
            model=self.model_id,
        )

    def _build_payload(self, request: VideoGenerationRequest) -> dict[str, Any]:
        prompt = append_prompt_directives(
            request.prompt,
            f"Style: {request.style}" if request.style else None,
            f"Camera movement: {request.camera_motion}"
            if request.camera_motion
            else None,
        )
        if self.media_api:
            return self._build_media_payload(request, prompt)
        payload: dict[str, Any] = {
            "model_name": self.model_id,
            "prompt": prompt,
            "duration": str(int(round(request.duration))),
            "aspect_ratio": request.aspect_ratio,
        }

        if request.start_image is not None:
            payload["image"] = image_content_to_raw_base64(
                request.start_image,
                provider="kling",
                model=self.model_id,
                field_name="image",
            )

        if request.seed is not None:
            payload["seed"] = request.seed

        if request.extra_params:
            payload.update(request.extra_params)

        return payload

    def _build_media_payload(
        self, request: VideoGenerationRequest, prompt: str
    ) -> dict[str, Any]:
        params = {
            **(getattr(self.model_config, "default_params", None) or {}),
            **(request.extra_params or {}),
        }
        settings: dict[str, Any] = {"duration": int(round(request.duration))}
        if request.start_image is None:
            settings["aspect_ratio"] = request.aspect_ratio
        for key in ("duration", "aspect_ratio", "resolution", "sound", "mode"):
            if key in params:
                settings[key] = params[key]
        settings.update(params.get("settings") or {})
        payload: dict[str, Any] = {"settings": settings}
        if request.start_image is not None:
            url = image_content_to_raw_base64(
                request.start_image,
                provider="kling",
                model=self.model_id,
                field_name="image",
            )
            payload["contents"] = [
                {"type": "prompt", "text": prompt},
                {"type": "first_frame", "url": url},
            ]
        else:
            payload["prompt"] = prompt
        if "options" in params:
            payload["options"] = params["options"]
        return payload

    @staticmethod
    def _unwrap_task(response: dict[str, Any]) -> dict[str, Any]:
        data = response.get("data")
        return data if isinstance(data, dict) else response

    def _encode_task_id(self, task_id: str, task_type: str) -> str:
        if task_type == "text2video":
            return task_id
        return f"{task_type}:{task_id}"

    def _decode_task_id(self, task_id: str) -> tuple[str, str]:
        if ":" not in task_id:
            return "text2video", task_id
        task_type, raw_task_id = task_id.split(":", 1)
        if task_type in {"text2video", "image2video", "media"} and raw_task_id:
            return task_type, raw_task_id
        return "text2video", task_id

    def _map_status(self, raw_status: Any) -> TaskStatus:
        status = str(raw_status or "").lower()
        if status in {"succeed", "succeeded"}:
            return TaskStatus.COMPLETED
        if status == "failed":
            return TaskStatus.FAILED
        if status in {"cancelled", "canceled"}:
            return TaskStatus.CANCELLED
        if status == "submitted":
            return TaskStatus.PENDING
        return TaskStatus.PROCESSING

    def _extract_video_url(self, task: dict[str, Any]) -> str | None:
        outputs = task.get("outputs")
        if isinstance(outputs, list):
            for output in outputs:
                if (
                    isinstance(output, dict)
                    and output.get("type") == "video"
                    and isinstance(output.get("url"), str)
                ):
                    return output["url"]
        task_result = task.get("task_result")
        if not isinstance(task_result, dict):
            return None
        videos = task_result.get("videos")
        if isinstance(videos, list) and videos:
            first = videos[0]
            if isinstance(first, dict):
                url = first.get("url")
                if isinstance(url, str):
                    return url
        return None

    def _extract_error(self, task: dict[str, Any]) -> str | None:
        error = task.get("message") or task.get("task_status_msg")
        if error is not None:
            return str(error)
        return None
