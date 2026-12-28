"""
DashScope (Wan/Qwen) text-to-video adapter.
"""

from __future__ import annotations

from typing import Any

from app.core.i18n import t
from app.llm.errors import InvalidRequestError, ProviderError
from app.llm.types import (
    TaskStatus,
    VideoContent,
    VideoGenerationRequest,
    VideoGenerationResponse,
)
from app.models.model import Model

from ..media_utils import append_prompt_directives, image_content_to_data_uri
from ..dashscope_video_client import DashScopeVideoClient
from .base import BaseVideoAdapter


_DASHSCOPE_IMAGE_TO_VIDEO_MODEL_MARKERS = ("i2v", "image-to-video")
_VIDEO_SYNTHESIS_PATH = "/services/aigc/video-generation/video-synthesis"
_LEGACY_T2V_SIZES = {
    "16:9": "1280*720",
    "9:16": "720*1280",
    "1:1": "960*960",
    "4:3": "1088*832",
    "3:4": "832*1088",
}


class DashScopeVideoAdapter(BaseVideoAdapter):
    """DashScope (Wan) video-generation adapter."""

    def __init__(self, model_config: Model):
        self.model_config = model_config
        self.client = DashScopeVideoClient(model_config)
        self.model_id = model_config.model_id

    async def generate(
        self, request: VideoGenerationRequest
    ) -> VideoGenerationResponse:
        payload = self._build_payload(request)
        result = await self.client.create_task(payload, path=_VIDEO_SYNTHESIS_PATH)
        output = result.get("output", {})
        task_id = output.get("task_id")
        if not task_id:
            raise ProviderError(
                message=t("dashscope_task_missing_id"),
                provider="qwen",
                model=self.model_id,
            )
        return await self.get_status(str(task_id))

    async def get_status(self, task_id: str) -> VideoGenerationResponse:
        task = await self.client.get_task(task_id)
        output = task.get("output", {})
        status = self._map_status(output.get("task_status"))
        video_url = self._extract_video_url(task)
        return VideoGenerationResponse(
            task_id=task_id,
            status=status,
            video=VideoContent(url=video_url, format="mp4") if video_url else None,
            error=self._extract_error(task)
            if status in {TaskStatus.FAILED, TaskStatus.CANCELLED}
            else None,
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
        payload: dict[str, Any] = {
            "model": self.model_id,
            "input": {"prompt": prompt},
            "parameters": {},
        }

        modern = self.model_id.lower().startswith("wan2.7")
        if request.start_image is not None:
            self._ensure_image_to_video_model()
            url = image_content_to_data_uri(
                request.start_image,
                provider="qwen",
                model=self.model_id,
                field_name="start_image",
            )
            if modern:
                payload["input"]["media"] = [{"type": "first_frame", "url": url}]
            else:
                payload["input"]["img_url"] = url
        else:
            if modern:
                payload["parameters"]["ratio"] = request.aspect_ratio
            elif request.aspect_ratio in _LEGACY_T2V_SIZES:
                payload["parameters"]["size"] = _LEGACY_T2V_SIZES[request.aspect_ratio]
        payload["parameters"]["duration"] = int(round(request.duration))

        if request.seed is not None:
            payload["parameters"]["seed"] = request.seed

        if request.extra_params:
            payload["parameters"].update(request.extra_params)

        return payload

    def _ensure_image_to_video_model(self) -> None:
        normalized = self.model_id.lower()
        if any(
            marker in normalized for marker in _DASHSCOPE_IMAGE_TO_VIDEO_MODEL_MARKERS
        ):
            return
        raise InvalidRequestError(
            message=t("video_reference_images_not_supported_for_model"),
            field="start_image",
            provider="qwen",
            model=self.model_id,
        )

    def _map_status(self, raw_status: Any) -> TaskStatus:
        status = str(raw_status or "").upper()
        if status == "SUCCEEDED":
            return TaskStatus.COMPLETED
        if status == "FAILED":
            return TaskStatus.FAILED
        if status in {"CANCELED", "CANCELLED"}:
            return TaskStatus.CANCELLED
        if status == "RUNNING":
            return TaskStatus.PROCESSING
        return TaskStatus.PENDING

    def _extract_video_url(self, task: dict[str, Any]) -> str | None:
        output = task.get("output")
        if isinstance(output, dict):
            url = output.get("video_url")
            if isinstance(url, str):
                return url
        return None

    def _extract_error(self, task: dict[str, Any]) -> str | None:
        output = task.get("output")
        if isinstance(output, dict):
            msg = output.get("message")
            if msg is not None:
                return str(msg)
        msg = task.get("message")
        if msg is not None:
            return str(msg)
        return None
