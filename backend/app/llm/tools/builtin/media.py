"""
Media generation builtin tools for agents.

These tools let the chat model call the existing image and video generation
pipeline through function calling, while keeping the returned payload stable
for frontend rendering.
"""

from __future__ import annotations

import asyncio
import base64
import logging
import time
from collections.abc import Sequence
from typing import Any
from uuid import UUID

from app.core.i18n import t
from app.llm import model_manager
from app.llm.adapters.media_utils import parse_image_data_url
from app.models.model import ModelType
from app.schemas.response import BusinessError, ResponseCode
from app.utils.tool_output import ToolExecutionResult
from app.services.error_messages import exception_to_user_message
from app.llm.types import (
    GeneratedImage,
    ImageContent,
    ImageGenerationRequest,
    ImageGenerationResponse,
    VideoGenerationRequest,
    VideoGenerationResponse,
    TaskStatus,
)
from app.services.media_asset_service import media_asset_service
from app.services.tool_context import current_run_id

from ..registry import tool_registry, ToolParameter

logger = logging.getLogger(__name__)

PENDING_VIDEO_STATUSES = {TaskStatus.PENDING.value, TaskStatus.PROCESSING.value}
OPENAI_COMPATIBLE_IMAGE_PROVIDERS = {"openai", "azure_openai", "custom"}
OPENAI_DALLE_IMAGE_QUALITY_VALUES: Sequence[str] = ("standard", "hd")
OPENAI_DALLE_IMAGE_QUALITY_MAP = {
    "high": "hd",
    "standard": "standard",
    "hd": "hd",
}
OPENAI_GPT_IMAGE_QUALITY_VALUES: Sequence[str] = (
    "low",
    "medium",
    "high",
    "auto",
    "standard",
    "hd",
)
OPENAI_GPT_IMAGE_QUALITY_MAP = {
    "low": "low",
    "medium": "medium",
    "high": "high",
    "auto": "auto",
    "standard": "standard",
    "hd": "hd",
}


def _normalize_status(status: TaskStatus | str) -> str:
    return status.value if hasattr(status, "value") else str(status)


async def _get_image_model_id(model_ref: str | None) -> str | None:
    if not model_ref:
        return None

    try:
        model_config = await model_manager._get_model_config(
            model_ref,
            ModelType.TEXT_TO_IMAGE,
        )
    except Exception:
        return model_ref.split("/", 1)[1] if "/" in model_ref else None

    return getattr(model_config, "model_id", None)


def _get_agent_module_config(agent: Any, field_name: str) -> dict[str, Any]:
    if not agent:
        return {}
    value = getattr(agent, field_name, None) or {}
    return value if isinstance(value, dict) else {}


def _validate_allowed_providers(
    model_ref: str | None,
    config: dict[str, Any],
) -> None:
    allowed_providers = config.get("allowed_providers") or []
    if not allowed_providers or not model_ref or "/" not in model_ref:
        return

    provider = model_ref.split("/", 1)[0]
    if provider not in allowed_providers:
        raise BusinessError(
            msg_key="media_provider_not_allowed_for_agent", provider=provider
        )


def _get_provider_from_model_ref(model_ref: str | None) -> str | None:
    if not model_ref or "/" not in model_ref:
        return None
    return model_ref.split("/", 1)[0]


async def _normalize_image_quality(
    quality: str | None,
    *,
    model_ref: str | None,
) -> str | None:
    if quality is None:
        return None

    normalized_quality = quality.strip().lower()
    if not normalized_quality:
        return None

    provider = _get_provider_from_model_ref(model_ref)
    if provider not in OPENAI_COMPATIBLE_IMAGE_PROVIDERS:
        return quality

    model_id = await _get_image_model_id(model_ref)
    if model_id and model_id.startswith("gpt-image"):
        mapped_quality = OPENAI_GPT_IMAGE_QUALITY_MAP.get(normalized_quality)
        supported_values = OPENAI_GPT_IMAGE_QUALITY_VALUES
    else:
        mapped_quality = OPENAI_DALLE_IMAGE_QUALITY_MAP.get(normalized_quality)
        supported_values = OPENAI_DALLE_IMAGE_QUALITY_VALUES

    if mapped_quality is None:
        raise BusinessError(
            msg_key="image_generation_invalid_quality",
            quality=quality,
            supported=", ".join(supported_values),
        )
    return mapped_quality


def _get_image_source_value(image: Any, key: str) -> Any:
    if isinstance(image, dict):
        return image.get(key)
    return getattr(image, key, None)


def _chat_image_to_generation_image(image: Any, *, index: int) -> ImageContent:
    base64_value = _get_image_source_value(image, "base64")
    if isinstance(base64_value, str) and base64_value:
        parsed = parse_image_data_url(base64_value)
        if parsed:
            payload, image_format = parsed
            return ImageContent(base64=payload, format=image_format or "png")
        image_format = _get_image_source_value(image, "format") or "png"
        return ImageContent(base64=base64_value, format=image_format)

    url = _get_image_source_value(image, "url")
    if isinstance(url, str) and url:
        parsed = parse_image_data_url(url)
        if parsed:
            payload, image_format = parsed
            return ImageContent(base64=payload, format=image_format or "png")

        upload_prefix = "/api/v1/upload/files/"
        if url.startswith(upload_prefix):
            from app.api.v1.endpoints.upload import _resolve_upload_path

            relative_path = url.removeprefix(upload_prefix)
            path = _resolve_upload_path(*relative_path.split("/"))
            if path.is_file():
                return ImageContent(file_path=str(path))

    raise BusinessError(msg_key="image_reference_invalid_uploaded_image", index=index)


def _deduplicate_indexes(indexes: Sequence[Any]) -> list[int]:
    selected: list[int] = []
    seen: set[int] = set()
    for raw_index in indexes:
        if isinstance(raw_index, bool):
            continue
        try:
            index = int(raw_index)
        except (TypeError, ValueError):
            continue
        if index not in seen:
            selected.append(index)
            seen.add(index)
    return selected


def _resolve_generation_reference_images(
    *,
    images: list[dict[str, Any]] | None,
    reference_image_indexes: Sequence[Any] | None,
    current_images: Sequence[Any] | None,
) -> list[ImageContent] | None:
    if images and reference_image_indexes:
        raise BusinessError(msg_key="image_reference_images_conflict")
    if images:
        return [ImageContent.model_validate(image) for image in images]
    if reference_image_indexes is None:
        return None

    selected_indexes = _deduplicate_indexes(reference_image_indexes)
    if not selected_indexes:
        return None
    if not current_images:
        raise BusinessError(msg_key="image_reference_no_uploaded_images")

    resolved: list[ImageContent] = []
    available_count = len(current_images)
    for index in selected_indexes:
        if index < 1 or index > available_count:
            raise BusinessError(
                msg_key="image_reference_image_index_out_of_range",
                index=index,
                count=available_count,
            )
        resolved.append(
            _chat_image_to_generation_image(current_images[index - 1], index=index)
        )
    return resolved


async def _resolve_generation_reference_refs(
    *,
    refs: Sequence[str],
    conversation_id: Any,
    agent: Any,
    user: Any,
    workflow_run_id: Any = None,
) -> list[ImageContent] | None:
    from app.api.v1.endpoints.upload import UPLOAD_ROOT
    from app.models.asset import AssetScopeType
    from app.services.asset import asset_service
    from app.services.upload_storage import get_upload_storage_backend

    if not agent:
        raise BusinessError(msg_key="validation_error")

    if workflow_run_id is not None:
        from app.api.workflow_access import check_workflow_access
        from app.models.workflow import Workflow, WorkflowRun

        try:
            scope_id = UUID(str(workflow_run_id))
        except (TypeError, ValueError, AttributeError) as exc:
            raise BusinessError(msg_key="validation_error") from exc
        run = await WorkflowRun.get_or_none(id=scope_id)
        if run is None or run.workflow_id is None:
            raise BusinessError(
                code=ResponseCode.NOT_FOUND,
                msg_key="file_not_found",
                status_code=404,
            )
        workflow = await Workflow.get_or_none(id=run.workflow_id)
        if workflow is None or workflow.team_id != getattr(agent, "team_id", None):
            raise BusinessError(
                code=ResponseCode.PERMISSION_DENIED,
                msg_key="access_denied",
                status_code=403,
            )
        if user is not None:
            await check_workflow_access(run.workflow_id, user)
        scope_type = AssetScopeType.WORKFLOW_RUN
    elif conversation_id is not None and user is not None:
        try:
            scope_id = UUID(str(conversation_id))
        except (TypeError, ValueError, AttributeError) as exc:
            raise BusinessError(msg_key="validation_error") from exc
        scope_type = AssetScopeType.CONVERSATION
    else:
        raise BusinessError(msg_key="validation_error")

    selected_refs = list(dict.fromkeys(refs))
    if not selected_refs:
        return None

    storage = await get_upload_storage_backend(UPLOAD_ROOT)
    resolved: list[ImageContent] = []
    for ref in selected_refs:
        asset = await asset_service.resolve_ref(
            scope_type=scope_type,
            scope_id=scope_id,
            ref=ref,
            team_id=getattr(agent, "team_id", None),
            user_id=getattr(user, "id", None),
        )
        if not asset.content_type.lower().startswith("image/"):
            raise BusinessError(msg_key="unsupported_file_type")
        content = await asset_service.read(asset, storage=storage)
        image_format = asset.content_type.split("/", 1)[1].lower()
        if image_format == "jpeg":
            image_format = "jpg"
        resolved.append(
            ImageContent(base64=base64.b64encode(content).decode(), format=image_format)
        )
    return resolved


async def _resolve_start_image_reference(
    *,
    start_image_ref: str | None,
    conversation_id: Any,
    agent: Any,
    user: Any,
    workflow_run_id: Any = None,
) -> ImageContent | None:
    if start_image_ref is None:
        return None
    reference_images = await _resolve_generation_reference_refs(
        refs=[start_image_ref],
        conversation_id=conversation_id,
        agent=agent,
        user=user,
        workflow_run_id=workflow_run_id,
    )
    return reference_images[0] if reference_images else None


async def normalize_image_generation_response(
    response: ImageGenerationResponse | None,
    *,
    team_id: UUID | None = None,
    created_by_id: UUID | None = None,
    conversation_id: UUID | None = None,
    workflow_run_id: UUID | None = None,
) -> ImageGenerationResponse | None:
    if response is None:
        return None

    normalized_images: list[GeneratedImage] = []
    for generated in response.images:
        normalized_image = await media_asset_service.normalize_image(
            generated.image,
            team_id=team_id,
            created_by_id=created_by_id,
            conversation_id=conversation_id,
            workflow_run_id=workflow_run_id,
        )
        if normalized_image is None:
            continue
        normalized_images.append(
            GeneratedImage(
                image=normalized_image,
                revised_prompt=generated.revised_prompt,
                seed=generated.seed,
            )
        )

    return ImageGenerationResponse(images=normalized_images, model=response.model)


async def normalize_video_generation_response(
    response: VideoGenerationResponse | None,
    *,
    team_id: UUID | None = None,
    created_by_id: UUID | None = None,
    conversation_id: UUID | None = None,
    workflow_run_id: UUID | None = None,
) -> VideoGenerationResponse | None:
    if response is None:
        return None

    return VideoGenerationResponse(
        task_id=response.task_id,
        status=response.status,
        video=await media_asset_service.normalize_video(
            response.video,
            team_id=team_id,
            created_by_id=created_by_id,
            conversation_id=conversation_id,
            workflow_run_id=workflow_run_id,
        ),
        progress=response.progress,
        error=response.error,
        model=response.model,
        estimated_time=response.estimated_time,
    )


def build_image_tool_result(
    prompt: str,
    response: ImageGenerationResponse | None = None,
    *,
    model_ref: str | None = None,
    error: str | None = None,
) -> dict[str, Any]:
    images = (
        [generated.model_dump(mode="json") for generated in response.images]
        if response and response.images
        else []
    )
    model = getattr(response, "model", None) if response else None
    return {
        "kind": "media.image",
        "success": error is None,
        "prompt": prompt,
        "model": model,
        "model_ref": model_ref or model,
        "images": images,
        "error": error,
    }


def build_video_tool_result(
    prompt: str,
    response: VideoGenerationResponse | None = None,
    *,
    model_ref: str | None = None,
    poll_interval_ms: int = 3000,
    poll_timeout_s: int = 120,
    error: str | None = None,
) -> dict[str, Any]:
    status = _normalize_status(response.status) if response else TaskStatus.FAILED.value
    model = response.model if response else None
    return {
        "kind": "media.video",
        "success": error is None and status != TaskStatus.FAILED.value,
        "prompt": prompt,
        "model": model,
        "model_ref": model_ref or model,
        "task_id": response.task_id if response else None,
        "status": status,
        "progress": response.progress if response else None,
        "video": response.video.model_dump(mode="json")
        if response and response.video
        else None,
        "estimated_time": response.estimated_time if response else None,
        "requires_polling": status in PENDING_VIDEO_STATUSES,
        "poll_interval_ms": poll_interval_ms,
        "poll_timeout_s": poll_timeout_s,
        "error": error or (response.error if response else None),
    }


def build_image_llm_result(
    prompt: str,
    response: ImageGenerationResponse | None = None,
    *,
    error: str | None = None,
) -> str:
    if error:
        return t("image_generation_failed", error=error)

    count = len(response.images) if response and response.images else 0
    model = response.model if response else None
    prompt_excerpt = prompt.strip().replace("\n", " ")[:120]
    summary = t(
        "image_generation_succeeded",
        count=count,
        model=model or "-",
        prompt=prompt_excerpt,
    )
    refs = [
        generated.image.asset_ref
        for generated in (response.images if response and response.images else [])
        if generated.image.asset_ref
    ]
    if refs:
        summary += " Available generated image Asset refs: " + ", ".join(refs)
    return summary


def build_video_llm_result(
    prompt: str,
    response: VideoGenerationResponse | None = None,
    *,
    error: str | None = None,
) -> str:
    status = _normalize_status(response.status) if response else TaskStatus.FAILED.value
    if error or status == TaskStatus.FAILED.value:
        message = (
            error
            or (response.error if response else None)
            or t("unknown_error_generic")
        )
        return t("video_generation_failed", error=message)

    prompt_excerpt = prompt.strip().replace("\n", " ")[:120]
    if response is not None and status in PENDING_VIDEO_STATUSES:
        return t(
            "video_generation_started",
            task_id=response.task_id,
            status=status,
            prompt=prompt_excerpt,
        )

    summary = t(
        "video_generation_succeeded",
        model=(response.model if response and response.model else "-"),
        prompt=prompt_excerpt,
    )
    asset_ref = response.video.asset_ref if response and response.video else None
    if asset_ref:
        summary += f" Available generated video Asset ref: {asset_ref}"
    return summary


def build_media_tool_execution_result(
    display_result: dict[str, Any],
    llm_result: str,
) -> ToolExecutionResult:
    return ToolExecutionResult(display_result=display_result, llm_result=llm_result)


async def generate_image(
    prompt: str,
    width: int | None = None,
    height: int | None = None,
    num_images: int = 1,
    style: str | None = None,
    quality: str | None = None,
    negative_prompt: str | None = None,
    seed: int | None = None,
    images: list[dict[str, Any]] | None = None,
    reference_image_refs: list[str] | None = None,
    reference_image_indexes: list[int] | None = None,
    extra_params: dict[str, Any] | None = None,
    agent: Any | None = None,
    user: Any | None = None,
    current_images: list[Any] | None = None,
    conversation_id: Any = None,
    workflow_run_id: Any = None,
) -> dict[str, Any]:
    """Generate images through the unified model manager."""
    resolved_model_ref: str | None = None
    try:
        if agent and not (
            getattr(agent, "enable_image_generation", False)
            or getattr(agent, "is_colsland_bot", False)
        ):
            raise BusinessError(msg_key="image_generation_not_enabled_for_agent")

        config = _get_agent_module_config(agent, "image_generation_config")
        resolved_model_ref = config.get("default_model_ref") or None
        _validate_allowed_providers(resolved_model_ref, config)

        max_images = int(config.get("max_images", 4))
        final_num_images = min(num_images, max_images)

        if reference_image_refs:
            if images or reference_image_indexes:
                raise BusinessError(msg_key="image_reference_images_conflict")
            reference_images = await _resolve_generation_reference_refs(
                refs=reference_image_refs,
                conversation_id=conversation_id,
                agent=agent,
                user=user,
                workflow_run_id=workflow_run_id,
            )
        else:
            reference_images = _resolve_generation_reference_images(
                images=images,
                reference_image_indexes=reference_image_indexes,
                current_images=current_images,
            )
        if reference_images and not config.get("allow_reference_images", True):
            raise BusinessError(msg_key="image_reference_images_disabled")

        normalized_quality = await _normalize_image_quality(
            quality,
            model_ref=resolved_model_ref,
        )
        default_width = config.get("default_width")
        default_height = config.get("default_height")
        legacy_size = config.get("size")
        if (default_width is None or default_height is None) and isinstance(
            legacy_size, str
        ):
            size_parts = legacy_size.split("x", 1)
            if len(size_parts) == 2:
                parsed_width, parsed_height = size_parts
                if default_width is None and parsed_width.isdigit():
                    default_width = int(parsed_width)
                if default_height is None and parsed_height.isdigit():
                    default_height = int(parsed_height)

        request = ImageGenerationRequest(
            prompt=prompt,
            negative_prompt=negative_prompt,
            width=width or int(default_width or 1024),
            height=height or int(default_height or 1024),
            num_images=final_num_images,
            style=style,
            quality=normalized_quality,
            seed=seed,
            images=reference_images,
            extra_params=extra_params,
        )
        image_response = await model_manager.generate_image(
            request,
            model_id=resolved_model_ref,
        )
        normalized_conversation_id = (
            UUID(str(conversation_id)) if conversation_id is not None else None
        )
        response = await normalize_image_generation_response(
            image_response,
            team_id=getattr(agent, "team_id", None),
            created_by_id=getattr(user, "id", None),
            conversation_id=normalized_conversation_id,
            workflow_run_id=UUID(str(workflow_run_id)) if workflow_run_id else None,
        )
        display_result = build_image_tool_result(
            prompt,
            response,
            model_ref=resolved_model_ref,
        )
        return build_media_tool_execution_result(
            display_result,
            build_image_llm_result(prompt, response),
        )
    except Exception as exc:
        logger.exception("Image generation tool failed: %s", exc)
        error_message = exception_to_user_message(
            exc,
            fallback_key="unknown_error_generic",
        )
        display_result = build_image_tool_result(
            prompt,
            model_ref=resolved_model_ref,
            error=error_message,
        )
        return build_media_tool_execution_result(
            display_result,
            build_image_llm_result(
                prompt,
                error=error_message,
            ),
        )


async def generate_video(
    prompt: str,
    duration: float | None = None,
    aspect_ratio: str | None = None,
    motion_intensity: float | None = None,
    camera_motion: str | None = None,
    style: str | None = None,
    seed: int | None = None,
    start_image_ref: str | None = None,
    start_image_content: ImageContent | None = None,
    extra_params: dict[str, Any] | None = None,
    agent: Any | None = None,
    user: Any | None = None,
    conversation_id: Any = None,
    workflow_run_id: Any = None,
) -> dict[str, Any]:
    """Generate videos through the unified model manager."""
    resolved_model_ref: str | None = None
    poll_interval_ms = 3000
    poll_timeout_s = 120

    try:
        if agent and not (
            getattr(agent, "enable_video_generation", False)
            or getattr(agent, "is_colsland_bot", False)
        ):
            raise BusinessError(msg_key="video_generation_not_enabled_for_agent")

        config = _get_agent_module_config(agent, "video_generation_config")
        resolved_model_ref = config.get("default_model_ref") or None
        _validate_allowed_providers(resolved_model_ref, config)

        final_duration = duration or float(config.get("default_duration", 5.0))
        max_duration = float(config.get("max_duration", 10.0))
        if final_duration > max_duration:
            raise BusinessError(
                msg_key="video_generation_duration_exceeds_agent_limit",
                max_duration=f"{max_duration:.1f}",
            )

        poll_interval_ms = int(config.get("poll_interval_ms", 3000))
        poll_timeout_s = int(config.get("poll_timeout_s", 120))

        # A document run must persist pending provider work before polling so a
        # worker death cannot lose the task. Pin the resolved model UUID now:
        # response.model is provider metadata, and resolving the default later
        # could select a different model.
        document_task = None
        pinned_model_id: str | None = None
        run_id = current_run_id()
        if run_id is not None:
            from app.services.document_pending_videos import document_task_for_run

            document_task = await document_task_for_run(run_id)
        if document_task is not None:
            pinned_model_id = await model_manager.resolve_video_model_id(
                resolved_model_ref
            )
        effective_model_id = pinned_model_id or resolved_model_ref

        if start_image_content is not None:
            if (
                not isinstance(start_image_content, ImageContent)
                or start_image_ref is not None
            ):
                raise BusinessError(msg_key="validation_error")
            start_image = start_image_content
        else:
            start_image = await _resolve_start_image_reference(
                start_image_ref=start_image_ref,
                conversation_id=conversation_id,
                agent=agent,
                user=user,
                workflow_run_id=workflow_run_id,
            )

        request = VideoGenerationRequest(
            prompt=prompt,
            duration=final_duration,
            aspect_ratio=aspect_ratio or config.get("default_aspect_ratio", "16:9"),
            motion_intensity=motion_intensity,
            camera_motion=camera_motion,
            style=style,
            seed=seed,
            start_image=start_image,
            extra_params=extra_params,
        )
        response: VideoGenerationResponse | None = await model_manager.generate_video(
            request,
            model_id=effective_model_id,
        )

        pending_row = None
        if (
            response is not None
            and _normalize_status(response.status) in PENDING_VIDEO_STATUSES
            and document_task is not None
            and pinned_model_id is not None
        ):
            from app.services.document_pending_videos import persist_pending_video

            extension = ".mp4"
            if response.video is not None and response.video.format:
                candidate = f".{response.video.format.strip().lower().lstrip('.')}"
                if len(candidate) <= 16 and candidate[1:].isalnum():
                    extension = candidate
            pending_row = await persist_pending_video(
                task=document_task,
                run_id=run_id,
                provider_task_id=response.task_id,
                model_id=UUID(pinned_model_id),
                response_model=response.model,
                conversation_id=(
                    UUID(str(conversation_id)) if conversation_id else None
                ),
                file_extension=extension,
            )

        if (
            response is not None
            and _normalize_status(response.status) in PENDING_VIDEO_STATUSES
            and pending_row is None
        ):
            # Ordinary chat keeps the short inline poll. A document run has a
            # durable row, so its periodic worker owns polling and promotion;
            # blocking the agent for the whole inline window would only
            # duplicate provider traffic.
            deadline = time.monotonic() + poll_timeout_s
            while time.monotonic() < deadline:
                await asyncio.sleep(poll_interval_ms / 1000)
                response = await model_manager.get_video_status(
                    response.task_id,
                    model_id=effective_model_id,
                )
                if _normalize_status(response.status) not in PENDING_VIDEO_STATUSES:
                    break

        response = await normalize_video_generation_response(
            response,
            team_id=getattr(agent, "team_id", None),
            created_by_id=getattr(user, "id", None),
            conversation_id=UUID(str(conversation_id)) if conversation_id else None,
            workflow_run_id=UUID(str(workflow_run_id)) if workflow_run_id else None,
        )

        # Provider error text can contain account or endpoint details. Mask it
        # only for the durable document path; ordinary chat behavior is
        # unchanged.
        safe_error = None
        if document_task is not None:
            final_status = (
                _normalize_status(response.status)
                if response is not None
                else TaskStatus.FAILED.value
            )
            if final_status in {
                TaskStatus.FAILED.value,
                TaskStatus.CANCELLED.value,
            }:
                safe_error = t("video_generation_failed_safe")
        display_result = build_video_tool_result(
            prompt,
            response,
            model_ref=resolved_model_ref,
            poll_interval_ms=poll_interval_ms,
            poll_timeout_s=poll_timeout_s,
            error=safe_error,
        )
        return build_media_tool_execution_result(
            display_result,
            build_video_llm_result(prompt, response, error=safe_error),
        )
    except Exception as exc:
        logger.exception("Video generation tool failed: %s", exc)
        error_message = exception_to_user_message(
            exc,
            fallback_key="unknown_error_generic",
        )
        display_result = build_video_tool_result(
            prompt,
            model_ref=resolved_model_ref,
            poll_interval_ms=poll_interval_ms,
            poll_timeout_s=poll_timeout_s,
            error=error_message,
        )
        return build_media_tool_execution_result(
            display_result,
            build_video_llm_result(
                prompt,
                error=error_message,
            ),
        )


def register_media_tools() -> None:
    """Register builtin media generation tools."""

    tool_registry.register(
        name="generate_image",
        description=(
            "Generate one or more images from a prompt. Use this when the user asks "
            "you to create illustrations, product shots, mockups, concept art, "
            "or edit/reference-based image outputs. Available image Assets are "
            "listed with stable four-character refs; use reference_image_refs for "
            "the specific images the user wants to reference."
        ),
        parameters=[
            ToolParameter(
                name="prompt",
                type="string",
                description="Image generation prompt",
                required=True,
            ),
            ToolParameter(
                name="width",
                type="integer",
                description="Output image width in pixels",
            ),
            ToolParameter(
                name="height",
                type="integer",
                description="Output image height in pixels",
            ),
            ToolParameter(
                name="num_images",
                type="integer",
                description="Number of images to generate",
            ),
            ToolParameter(
                name="style",
                type="string",
                description="Optional visual style hint",
            ),
            ToolParameter(
                name="quality",
                type="string",
                description="Optional quality tier",
            ),
            ToolParameter(
                name="negative_prompt",
                type="string",
                description="Optional negative prompt",
            ),
            ToolParameter(
                name="seed",
                type="integer",
                description="Optional random seed",
            ),
            ToolParameter(
                name="images",
                type="array",
                description=(
                    "Optional explicit reference image objects. Prefer "
                    "reference_image_refs for images listed in available_assets."
                ),
                items={"type": "object"},
            ),
            ToolParameter(
                name="reference_image_refs",
                type="array",
                description=(
                    "Exact four-character refs of image Assets from available_assets. "
                    "Choose only the specific images needed."
                ),
                items={"type": "string"},
            ),
            ToolParameter(
                name="reference_image_indexes",
                type="array",
                description=(
                    "Deprecated: 1-based indexes of legacy conversation images. Use "
                    "reference_image_refs when available."
                ),
                items={"type": "integer"},
            ),
            ToolParameter(
                name="extra_params",
                type="object",
                description="Optional provider-specific parameters",
            ),
        ],
    )(generate_image)

    tool_registry.register(
        name="generate_video",
        description=(
            "Generate a short video clip from a prompt. Use this when the user asks "
            "for cinematic motion, animated scenes, or motion-based concept clips. "
            "When the user asks to use an available image Asset as the video's first "
            "frame, set start_image_ref to its exact four-character Asset ref. Current "
            "video providers may reject image references explicitly if unsupported."
        ),
        parameters=[
            ToolParameter(
                name="prompt",
                type="string",
                description="Video generation prompt",
                required=True,
            ),
            ToolParameter(
                name="duration",
                type="number",
                description="Target video duration in seconds",
            ),
            ToolParameter(
                name="aspect_ratio",
                type="string",
                description="Output aspect ratio, e.g. 16:9 or 9:16",
            ),
            ToolParameter(
                name="motion_intensity",
                type="number",
                description="Motion intensity from 0 to 1 when supported",
            ),
            ToolParameter(
                name="camera_motion",
                type="string",
                description="Optional camera motion description",
            ),
            ToolParameter(
                name="style",
                type="string",
                description="Optional visual style hint",
            ),
            ToolParameter(
                name="seed",
                type="integer",
                description="Optional random seed",
            ),
            ToolParameter(
                name="start_image_ref",
                type="string",
                description=(
                    "Exact four-character ref of an available conversation image to use as the "
                    "video's starting frame when the selected video model supports it."
                ),
            ),
            ToolParameter(
                name="extra_params",
                type="object",
                description="Optional provider-specific parameters",
            ),
        ],
    )(generate_video)


__all__ = [
    "PENDING_VIDEO_STATUSES",
    "build_image_llm_result",
    "build_image_tool_result",
    "build_media_tool_execution_result",
    "build_video_llm_result",
    "build_video_tool_result",
    "generate_image",
    "generate_video",
    "normalize_image_generation_response",
    "normalize_video_generation_response",
    "register_media_tools",
]
