"""
Pika text-to-video adapter.
"""

from __future__ import annotations

import re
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

from ..media_utils import (
    append_prompt_directives,
    image_content_to_data_uri,
    require_remote_url,
)
from ..pika_client import PikaClient
from .base import BaseVideoAdapter


class PikaVideoAdapter(BaseVideoAdapter):
    """Pika video-generation adapter."""

    def __init__(self, model_config: Model):
        self.model_config = model_config
        self.client = PikaClient(model_config)
        self.model_id = model_config.model_id

    async def generate(
        self, request: VideoGenerationRequest
    ) -> VideoGenerationResponse:
        if self.client.media_jobs:
            path, payload = self._build_media_job(request)
        else:
            path, payload = "/generate", self._build_payload(request)
        generation = await self.client.create_generation(path, payload)
        generation_id = generation.get("id")
        if not generation_id:
            raise ProviderError(
                message=t("pika_generation_missing_id"),
                provider="pika",
                model=self.model_id,
            )
        return await self.get_status(str(generation_id))

    async def get_status(self, task_id: str) -> VideoGenerationResponse:
        generation = await self.client.get_generation(task_id)
        status = self._map_status(generation.get("status"))
        video_url = self._extract_video_url(generation)
        return VideoGenerationResponse(
            task_id=task_id,
            status=status,
            video=VideoContent(url=video_url, format="mp4") if video_url else None,
            error=None
            if status != TaskStatus.FAILED
            else self._extract_error(generation),
            model=self.model_id,
        )

    def _build_payload(self, request: VideoGenerationRequest) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "model": self.model_id,
            "prompt": append_prompt_directives(
                request.prompt,
                f"Style: {request.style}" if request.style else None,
                f"Camera movement: {request.camera_motion}"
                if request.camera_motion
                else None,
            ),
            "duration": request.duration,
            "aspectRatio": request.aspect_ratio,
        }

        if request.start_image is not None:
            field_name = self._start_image_field_name()
            payload[field_name] = image_content_to_data_uri(
                request.start_image,
                provider="pika",
                model=self.model_id,
                field_name=field_name,
            )

        if request.seed is not None:
            payload["seed"] = request.seed

        if request.extra_params:
            payload.update(request.extra_params)

        return payload

    def _start_image_field_name(self) -> str:
        value = self.client.config.get("start_image_field")
        if isinstance(value, str) and value.strip():
            return value.strip()
        return "image_url"

    def _build_media_job(
        self, request: VideoGenerationRequest
    ) -> tuple[str, dict[str, Any]]:
        route = self.model_id.strip().lower()
        if "/" not in route:
            route = f"pika/{route}"
        if re.fullmatch(r"[a-z0-9][a-z0-9.-]*/[a-z0-9][a-z0-9.-]*", route) is None:
            raise InvalidRequestError(
                message=t("pika_endpoint_not_found"),
                field="model",
                provider="pika",
                model=self.model_id,
            )
        image_to_video = request.start_image is not None
        operation = "image-to-video" if image_to_video else "text-to-video"
        payload = {
            "prompt": append_prompt_directives(
                request.prompt,
                f"Style: {request.style}" if request.style else None,
                f"Camera movement: {request.camera_motion}"
                if request.camera_motion
                else None,
            ),
            "duration_s": int(round(request.duration)),
        }
        if request.start_image is not None:
            payload["image"] = require_remote_url(
                request.start_image,
                provider="pika",
                model=self.model_id,
                field_name="start_image",
            )
        else:
            payload["aspect_ratio"] = request.aspect_ratio
        if request.seed is not None:
            payload["seed"] = request.seed
        payload.update(request.extra_params or {})
        return f"/v1/media/{route}/{operation}", payload

    def _map_status(self, raw_status: Any) -> TaskStatus:
        status = str(raw_status or "").lower()
        if status in {"finished", "completed"}:
            return TaskStatus.COMPLETED
        if status == "failed":
            return TaskStatus.FAILED
        if status in {"cancelled", "canceled"}:
            return TaskStatus.CANCELLED
        if status in {"pending", "queued"}:
            return TaskStatus.PENDING
        return TaskStatus.PROCESSING

    def _extract_video_url(self, generation: dict[str, Any]) -> str | None:
        output = generation.get("output")
        video = output.get("video") if isinstance(output, dict) else None
        if isinstance(video, dict) and isinstance(video.get("url"), str):
            return video["url"]
        videos = generation.get("videos")
        if isinstance(videos, list) and videos:
            first = videos[0]
            if isinstance(first, dict):
                url = first.get("resultUrl")
                if isinstance(url, str):
                    return url
        return None

    def _extract_error(self, generation: dict[str, Any]) -> str | None:
        error = generation.get("message") or generation.get("error")
        if isinstance(error, dict):
            return str(error.get("message") or error.get("code") or error)
        if error is not None:
            return str(error)
        return None
