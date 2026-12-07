"""Durable completion of document-agent video generations.

A provider may take longer than the inline poll window. The provider task id
and the resolved video model UUID are therefore persisted before the tool
starts polling; a periodic Celery task can later poll the *same* provider model
and promote the finished video into the project without an open browser.

State machine:

* ``pending`` — provider work is outstanding, or the provider finished while
  the AgentRun was still active (promotion waits for a completed run).
* ``failed``  — terminal provider failure, deadline expiry, or a promotion
  authorization failure. The user-facing ``error`` is always localized and
  never contains provider internals.
* row deleted — promoted successfully, cancelled with the run, or invalid.

Completion is idempotent across crashes: the provider result is written to one
deterministic storage key derived from the pending row id, and promotion reuses
the persisted origin Asset. The pending row is deleted only after the project
artifact exists. Concurrent workers claim a row with a lease token; every
mutation and deletion is fenced by that token.
"""

from __future__ import annotations

import base64
import logging
from datetime import UTC, datetime, timedelta
from typing import Any, Sequence
from uuid import UUID, uuid4

from tortoise.exceptions import IntegrityError
from tortoise.expressions import F, Q

from app.api.v1.endpoints.upload import UPLOAD_ROOT
from app.core.i18n import t
from app.core.timezone import now_utc
from app.llm import model_manager
from app.llm.errors import ModelDisabledError, ModelNotFoundError, TaskNotFoundError
from app.llm.types import TaskStatus, VideoContent
from app.models.agent_run import AgentRun, AgentRunStatus
from app.models.asset import Asset, AssetScopeType, AssetSource, AssetStatus
from app.models.colsland import (
    ProjectDocumentAgentArtifact,
    ProjectDocumentAgentPendingVideo,
    ProjectDocumentAgentTask,
)
from app.models.model import Model
from app.services.asset import asset_service
from app.services.asset_url_import import fetch_external_url
from app.services.document_agent_outputs import (
    DocumentOutputPromotionError,
    promote_document_run_asset,
)
from app.services.upload_storage import get_upload_storage_backend

logger = logging.getLogger(__name__)

PENDING_VIDEO_STATUS = "pending"
FAILED_VIDEO_STATUS = "failed"
PENDING_PROVIDER_STATUSES = {
    TaskStatus.PENDING.value,
    TaskStatus.PROCESSING.value,
}
TERMINAL_PROVIDER_FAILURES = {
    TaskStatus.FAILED.value,
    TaskStatus.CANCELLED.value,
}
TERMINAL_RUN_STATUSES = {
    AgentRunStatus.STOPPED,
    AgentRunStatus.FAILED,
    AgentRunStatus.INTERRUPTED,
}

PENDING_VIDEO_LEASE_SECONDS = 600
PENDING_VIDEO_DEADLINE_SECONDS = 6 * 60 * 60
PENDING_VIDEO_POLL_INTERVAL_SECONDS = 60
PENDING_VIDEO_ERROR_BACKOFF_SECONDS = 120
PENDING_VIDEO_BATCH_SIZE = 20
PENDING_VIDEO_STORAGE_CATEGORY = "generated-videos"
PENDING_VIDEO_MAX_BYTES = 256 * 1024 * 1024
PENDING_VIDEO_DOWNLOAD_TIMEOUT_SECONDS = 120.0
UPLOAD_FILE_PREFIX = "/api/v1/upload/files/"


def _status_value(status: TaskStatus | str) -> str:
    return status.value if hasattr(status, "value") else str(status)


def _as_utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value


def _deadline_passed(deadline: datetime, now: datetime) -> bool:
    return _as_utc(now) >= _as_utc(deadline)


def _safe_failure_message() -> str:
    return t("video_generation_failed_safe")


def _safe_unavailable_message() -> str:
    return t("video_generation_output_unavailable")


def _safe_expired_message() -> str:
    return t("video_generation_pending_expired")


async def document_task_for_run(
    run_id: UUID | None = None,
) -> ProjectDocumentAgentTask | None:
    """Return the durable document task for a trusted run id, if any."""
    if run_id is None:
        return None
    return (
        await ProjectDocumentAgentTask.filter(run_id=run_id)
        .order_by("created_at", "id")
        .first()
    )


async def persist_pending_video(
    *,
    task: ProjectDocumentAgentTask,
    run_id: UUID,
    provider_task_id: str,
    model_id: UUID,
    response_model: str | None,
    conversation_id: UUID | None,
    file_extension: str | None = None,
) -> ProjectDocumentAgentPendingVideo:
    """Persist a provider task before any inline polling starts.

    Identity comes from the durable task, never from model-supplied tool
    arguments. A mismatch fails closed so a video can never be attached to a
    different run or document.
    """
    if task.run_id is None or str(task.run_id) != str(run_id):
        raise DocumentOutputPromotionError("document task run mismatch")
    if task.state == "cancelled":
        raise DocumentOutputPromotionError("document task is cancelled")
    if task.conversation_id is None:
        raise DocumentOutputPromotionError("document conversation is unavailable")
    trusted_conversation = task.conversation_id
    if conversation_id is not None and str(conversation_id) != str(
        trusted_conversation
    ):
        raise DocumentOutputPromotionError("document conversation mismatch")

    model_config = await Model.get_or_none(id=model_id)
    if model_config is None:
        raise DocumentOutputPromotionError("video model is unavailable")

    extension = (file_extension or ".mp4").strip().lower()
    if (
        not extension.startswith(".")
        or len(extension) > 16
        or not extension[1:].isalnum()
    ):
        extension = ".mp4"

    defaults: dict[str, Any] = {
        "run_id": task.run_id,
        "document_id": task.document_id,
        "project_id": task.project_id,
        "team_id": task.team_id,
        "conversation_id": trusted_conversation,
        "model_provider": model_config.provider,
        "response_model": (
            response_model[:255] if isinstance(response_model, str) else None
        ),
        "file_extension": extension,
        "status": PENDING_VIDEO_STATUS,
        "deadline_at": now_utc() + timedelta(seconds=PENDING_VIDEO_DEADLINE_SECONDS),
        "next_poll_at": now_utc(),
    }
    try:
        row, _ = await ProjectDocumentAgentPendingVideo.get_or_create(
            task_id=task.id,
            model_id=model_id,
            provider_task_id=provider_task_id,
            defaults=defaults,
        )
    except IntegrityError:
        row = await ProjectDocumentAgentPendingVideo.get_or_none(
            task_id=task.id,
            model_id=model_id,
            provider_task_id=provider_task_id,
        )
        if row is None:
            raise
    return row


async def task_pending_videos(
    tasks: Sequence[ProjectDocumentAgentTask],
) -> dict[UUID, list[dict[str, Any]]]:
    """Block-safe pending/failed video items grouped by task id."""
    task_ids = [task.id for task in tasks]
    if not task_ids:
        return {}
    rows = await ProjectDocumentAgentPendingVideo.filter(
        task_id__in=task_ids,
        status__in=[PENDING_VIDEO_STATUS, FAILED_VIDEO_STATUS],
    ).order_by("created_at", "id")
    output: dict[UUID, list[dict[str, Any]]] = {}
    for row in rows:
        output.setdefault(row.task_id, []).append(
            {
                "id": str(row.id),
                "status": row.status,
                "error": row.error if row.status == FAILED_VIDEO_STATUS else None,
            }
        )
    return output


async def claim_pending_video(
    pending_id: UUID,
    *,
    now: datetime | None = None,
    lease_seconds: int = PENDING_VIDEO_LEASE_SECONDS,
) -> UUID | None:
    """CAS-claim one row. Returns ``None`` when another worker holds it."""
    current = now or now_utc()
    token = uuid4()
    updated = (
        await ProjectDocumentAgentPendingVideo.filter(
            id=pending_id, status=PENDING_VIDEO_STATUS
        )
        .filter(Q(lease_until__isnull=True) | Q(lease_until__lt=current))
        .update(
            lease_token=token,
            lease_until=current + timedelta(seconds=lease_seconds),
            attempts=F("attempts") + 1,
        )
    )
    return token if updated else None


async def _release(
    row: ProjectDocumentAgentPendingVideo,
    token: UUID,
    *,
    next_poll_at: datetime | None = None,
) -> None:
    await ProjectDocumentAgentPendingVideo.filter(id=row.id, lease_token=token).update(
        lease_token=None,
        lease_until=None,
        next_poll_at=next_poll_at
        or now_utc() + timedelta(seconds=PENDING_VIDEO_POLL_INTERVAL_SECONDS),
    )


async def _delete_claimed(row: ProjectDocumentAgentPendingVideo, token: UUID) -> bool:
    return bool(
        await ProjectDocumentAgentPendingVideo.filter(
            id=row.id, lease_token=token
        ).delete()
    )


async def _fail_claimed(
    row: ProjectDocumentAgentPendingVideo,
    token: UUID,
    *,
    message: str,
) -> bool:
    return bool(
        await ProjectDocumentAgentPendingVideo.filter(
            id=row.id,
            lease_token=token,
            status=PENDING_VIDEO_STATUS,
        ).update(
            status=FAILED_VIDEO_STATUS,
            error=message,
            lease_token=None,
            lease_until=None,
        )
    )


def _deterministic_storage_key(row: ProjectDocumentAgentPendingVideo) -> str:
    extension = row.file_extension or ".mp4"
    return f"{PENDING_VIDEO_STORAGE_CATEGORY}/document-agent/{row.id}{extension}"


def _content_type_for(row: ProjectDocumentAgentPendingVideo) -> str:
    extension = (row.file_extension or ".mp4").lower()
    if extension == ".mov":
        return "video/quicktime"
    if extension == ".webm":
        return "video/webm"
    return "video/mp4"


async def _download_remote_video(url: str) -> tuple[bytes, str]:
    """Fetch a provider result through the canonical SSRF-safe downloader."""
    document = await fetch_external_url(
        url,
        max_bytes=PENDING_VIDEO_MAX_BYTES,
        timeout=PENDING_VIDEO_DOWNLOAD_TIMEOUT_SECONDS,
    )
    return document.content, document.content_type


async def _materialize_video(
    row: ProjectDocumentAgentPendingVideo,
    video: VideoContent,
) -> tuple[bytes, str]:
    """Return the completed video bytes without trusting any local path."""
    if video.base64:
        payload = video.base64
        detected = None
        if payload.startswith("data:") and "," in payload:
            header, payload = payload.split(",", 1)
            detected = header[5:].split(";", 1)[0] or None
        if len(payload) > (PENDING_VIDEO_MAX_BYTES * 4 // 3) + 4:
            raise DocumentOutputPromotionError("video payload is too large")
        try:
            content = base64.b64decode(payload, validate=False)
        except Exception as exc:
            raise DocumentOutputPromotionError("invalid video payload") from exc
        if len(content) > PENDING_VIDEO_MAX_BYTES:
            raise DocumentOutputPromotionError("video payload is too large")
        return content, detected or _content_type_for(row)

    if video.file_path:
        # A provider status response is untrusted input. Reading an arbitrary
        # server path would be a local-file exfiltration primitive.
        raise DocumentOutputPromotionError("untrusted local video path")

    if video.url:
        if video.url.startswith(UPLOAD_FILE_PREFIX):
            # Internal uploads are only reachable through an authorized Asset
            # lookup, never by treating a provider string as a storage key.
            key = video.url[len(UPLOAD_FILE_PREFIX) :]
            if key != _deterministic_storage_key(row):
                raise DocumentOutputPromotionError("untrusted internal video URL")
            storage = await get_upload_storage_backend(UPLOAD_ROOT)
            return await storage.read(key), _content_type_for(row)
        return await _download_remote_video(video.url)

    raise DocumentOutputPromotionError("completed video has no content")


def _validate_origin_asset(asset: Asset, row: ProjectDocumentAgentPendingVideo) -> None:
    provenance = asset.provenance if isinstance(asset.provenance, dict) else {}
    if (
        asset.status != AssetStatus.AVAILABLE
        or asset.source != AssetSource.GENERATED_MEDIA
        or str(asset.team_id) != str(row.team_id)
        or str(provenance.get("run_id") or "") != str(row.run_id)
        or str(provenance.get("document_pending_video_id") or "") != str(row.id)
    ):
        raise DocumentOutputPromotionError(
            "pending video output is no longer available"
        )


async def _origin_asset_for(
    row: ProjectDocumentAgentPendingVideo,
    video: VideoContent | None,
    *,
    created_by_id: UUID | None,
) -> Asset:
    """Create or reuse the deterministic origin Asset for one pending row."""
    storage_key = _deterministic_storage_key(row)
    existing = await Asset.get_or_none(storage_key=storage_key)
    if existing is not None:
        _validate_origin_asset(existing, row)
        return existing

    storage = await get_upload_storage_backend(UPLOAD_ROOT)
    if await storage.exists(storage_key):
        # A previous attempt saved bytes but crashed before registering them.
        # Reuse them even if this status response no longer carries a URL.
        try:
            content = await storage.read_limited(storage_key, PENDING_VIDEO_MAX_BYTES)
        except ValueError as exc:
            raise DocumentOutputPromotionError("video payload is too large") from exc
        content_type = _content_type_for(row)
    elif video is not None:
        content, content_type = await _materialize_video(row, video)
        await storage.save(storage_key, content, content_type=content_type)
    else:
        raise DocumentOutputPromotionError("completed video has no content")

    filename = f"{row.id}{row.file_extension or '.mp4'}"
    provenance = {
        "conversation_id": str(row.conversation_id),
        "run_id": str(row.run_id),
        "document_pending_video_id": str(row.id),
        "provider_task_id": row.provider_task_id,
        "provider": row.model_provider,
        "model_id": str(row.model_id),
    }
    try:
        return await asset_service.register_bytes(
            storage_key=storage_key,
            original_filename=filename,
            content_type=content_type,
            content=content,
            source=AssetSource.GENERATED_MEDIA,
            team_id=row.team_id,
            created_by_id=created_by_id,
            provenance=provenance,
        )
    except IntegrityError:
        existing = await Asset.get_or_none(storage_key=storage_key)
        if existing is None:
            raise
        _validate_origin_asset(existing, row)
        return existing


async def _promote_completed_video(
    row: ProjectDocumentAgentPendingVideo,
    token: UUID,
    video: VideoContent | None,
    *,
    now: datetime,
) -> str:
    """Return one of ``promoted``/``failed``/``cancelled``/``skipped``."""
    task = await ProjectDocumentAgentTask.get_or_none(id=row.task_id)
    if task is None or task.state == "cancelled":
        await _delete_claimed(row, token)
        return "cancelled"

    # Re-check right before promotion: only a completed run has a result block
    # that can show the artifact. An active run is left pending for a later
    # pass; a failed/cancelled run is cancelled without creating a copy.
    run = await AgentRun.get_or_none(id=row.run_id)
    if run is None or run.status in TERMINAL_RUN_STATUSES:
        await _delete_claimed(row, token)
        return "cancelled"
    if run.status != AgentRunStatus.COMPLETED:
        await _release(
            row,
            token,
            next_poll_at=now + timedelta(seconds=PENDING_VIDEO_POLL_INTERVAL_SECONDS),
        )
        return "pending"

    if row.origin_asset_id is not None:
        artifact = await ProjectDocumentAgentArtifact.get_or_none(
            task_id=row.task_id, origin_asset_id=row.origin_asset_id
        )
        if artifact is not None:
            await _delete_claimed(row, token)
            return "promoted"

    if video is not None:
        # Downloading/writing is an external side effect; re-check ownership
        # first so a worker whose lease expired cannot start another copy.
        if not await ProjectDocumentAgentPendingVideo.filter(
            id=row.id, lease_token=token, status=PENDING_VIDEO_STATUS
        ).exists():
            return "skipped"
    try:
        asset = await _origin_asset_for(row, video, created_by_id=task.initiator_id)
    except DocumentOutputPromotionError:
        logger.warning(
            "Pending video content is unavailable: pending_id=%s", row.id, exc_info=True
        )
        await _fail_claimed(row, token, message=_safe_unavailable_message())
        return "failed"

    await asset_service.get_or_create_ref(
        scope_type=AssetScopeType.CONVERSATION,
        scope_id=row.conversation_id,
        asset=asset,
    )

    # Persist the origin identity before promotion so a crash after the
    # artifact commit is recognized by the next worker. The token fence means
    # a worker that lost its lease does not finalize anything.
    persisted = await ProjectDocumentAgentPendingVideo.filter(
        id=row.id, lease_token=token
    ).update(origin_asset_id=asset.id)
    if not persisted:
        return "skipped"

    artifact = await promote_document_run_asset(
        asset,
        run_id=row.run_id,
        expected_task_id=row.task_id,
        expected_project_id=row.project_id,
        expected_document_id=row.document_id,
        origin_conversation_id=row.conversation_id,
    )
    if artifact is None:
        # Cancelled task, or a project artifact/link that was deliberately
        # trashed. Never report a successful completion without project output.
        task_now = await ProjectDocumentAgentTask.get_or_none(id=row.task_id)
        if task_now is None or task_now.state == "cancelled":
            await _delete_claimed(row, token)
            return "cancelled"
        await _fail_claimed(row, token, message=_safe_unavailable_message())
        return "failed"

    await _delete_claimed(row, token)
    return "promoted"


async def _completion_access(task: ProjectDocumentAgentTask) -> str:
    """Check that the finished video can still become a project artifact.

    Runs before any provider poll or download so revoked/deleted projects are
    not contacted, and the failure is surfaceable in the result block.
    """
    from app.api.v1.colsland.access import check_project_access
    from app.models.colsland import Project, ProjectDocument
    from app.models.user import User
    from app.schemas.response import BusinessError

    project = await Project.get_or_none(id=task.project_id, deleted_at__isnull=True)
    if project is None or str(project.team_id) != str(task.team_id):
        return "cancelled"
    document_exists = await ProjectDocument.filter(
        id=task.document_id,
        project_id=project.id,
        deleted_at__isnull=True,
        folder__deleted_at__isnull=True,
    ).exists()
    if not document_exists:
        return "cancelled"
    if task.initiator_id is None:
        return "failed"
    initiator = await User.get_or_none(id=task.initiator_id)
    if initiator is None or not initiator.is_active:
        return "failed"
    try:
        # Promotion mutates the project tree, so a viewer demotion or revoked
        # membership after the run must fail closed.
        await check_project_access(project.id, initiator, write=True)
    except BusinessError:
        return "failed"
    return "ok"


async def _process_pending_video(
    row: ProjectDocumentAgentPendingVideo,
    token: UUID,
    *,
    now: datetime,
    counters: dict[str, int],
) -> None:
    task = await ProjectDocumentAgentTask.get_or_none(id=row.task_id)
    if task is None:
        if await _delete_claimed(row, token):
            counters["cancelled"] += 1
        return
    if (
        str(task.project_id) != str(row.project_id)
        or str(task.document_id) != str(row.document_id)
        or str(task.team_id) != str(row.team_id)
        or str(task.run_id or "") != str(row.run_id)
        or str(task.conversation_id or "") != str(row.conversation_id)
    ):
        logger.warning("Pending video identity mismatch: pending_id=%s", row.id)
        if await _fail_claimed(row, token, message=_safe_unavailable_message()):
            counters["failed"] += 1
        return
    if task.state == "cancelled":
        if await _delete_claimed(row, token):
            counters["cancelled"] += 1
        return

    access = await _completion_access(task)
    if access == "cancelled":
        if await _delete_claimed(row, token):
            counters["cancelled"] += 1
        return
    if access == "failed":
        if await _fail_claimed(row, token, message=_safe_unavailable_message()):
            counters["failed"] += 1
        return

    run = await AgentRun.get_or_none(id=row.run_id)
    if run is None or run.status in TERMINAL_RUN_STATUSES:
        # A non-completed task never renders a completed result block. Cancel
        # the durable item instead of leaving an inaccessible pending row.
        if await _delete_claimed(row, token):
            counters["cancelled"] += 1
        return

    if _deadline_passed(row.deadline_at, now):
        if await _fail_claimed(row, token, message=_safe_expired_message()):
            counters["failed"] += 1
        return

    try:
        response = await model_manager.get_video_status(
            row.provider_task_id,
            model_id=str(row.model_id),
        )
    except (TaskNotFoundError, ModelNotFoundError, ModelDisabledError):
        logger.warning(
            "Pending video provider task is unavailable: pending_id=%s", row.id
        )
        if await _fail_claimed(row, token, message=_safe_failure_message()):
            counters["failed"] += 1
        return
    except Exception:
        logger.exception("Failed to poll pending video provider task %s", row.id)
        await _release(
            row,
            token,
            next_poll_at=now + timedelta(seconds=PENDING_VIDEO_ERROR_BACKOFF_SECONDS),
        )
        counters["errors"] += 1
        return

    status = _status_value(response.status)
    if status in TERMINAL_PROVIDER_FAILURES:
        # Never persist or expose response.error: it may contain provider
        # account, endpoint, or payload details.
        if await _fail_claimed(row, token, message=_safe_failure_message()):
            counters["failed"] += 1
        return
    if status in PENDING_PROVIDER_STATUSES:
        await _release(
            row,
            token,
            next_poll_at=now + timedelta(seconds=PENDING_VIDEO_POLL_INTERVAL_SECONDS),
        )
        counters["pending"] += 1
        return

    # Completed provider work is promoted only once the AgentRun is terminal.
    # This is the point where a crash can no longer cancel the task result.
    if run.status != AgentRunStatus.COMPLETED:
        await _release(
            row,
            token,
            next_poll_at=now + timedelta(seconds=PENDING_VIDEO_POLL_INTERVAL_SECONDS),
        )
        counters["pending"] += 1
        return

    try:
        outcome = await _promote_completed_video(row, token, response.video, now=now)
    except DocumentOutputPromotionError:
        logger.warning(
            "Pending video could not be promoted: pending_id=%s", row.id, exc_info=True
        )
        if await _fail_claimed(row, token, message=_safe_unavailable_message()):
            counters["failed"] += 1
        return
    counters[outcome] = counters.get(outcome, 0) + 1


async def _cleanup_hidden_failures(batch_size: int) -> int:
    """Remove failed items whose task can never render a completed result."""
    rows = (
        await ProjectDocumentAgentPendingVideo.filter(status=FAILED_VIDEO_STATUS)
        .order_by("updated_at", "id")
        .limit(batch_size)
    )
    removed = 0
    for row in rows:
        run = await AgentRun.get_or_none(id=row.run_id)
        task = await ProjectDocumentAgentTask.get_or_none(id=row.task_id)
        if (
            task is None
            or task.state == "cancelled"
            or run is None
            or run.status in TERMINAL_RUN_STATUSES
        ):
            removed += await ProjectDocumentAgentPendingVideo.filter(
                id=row.id, status=FAILED_VIDEO_STATUS
            ).delete()
    return removed


async def recover_pending_videos(
    *,
    batch_size: int = PENDING_VIDEO_BATCH_SIZE,
    now: datetime | None = None,
    lease_seconds: int = PENDING_VIDEO_LEASE_SECONDS,
) -> dict[str, int]:
    """Poll and promote one bounded batch of durable pending videos."""
    current = now or now_utc()
    counters: dict[str, int] = {
        "scanned": 0,
        "promoted": 0,
        "failed": 0,
        "cancelled": 0,
        "pending": 0,
        "errors": 0,
        "skipped": 0,
        "cleaned": 0,
    }
    candidates = (
        await ProjectDocumentAgentPendingVideo.filter(
            status=PENDING_VIDEO_STATUS,
        )
        .filter(Q(lease_until__isnull=True) | Q(lease_until__lt=current))
        .filter(Q(next_poll_at__isnull=True) | Q(next_poll_at__lte=current))
        .order_by("next_poll_at", "created_at", "id")
        .limit(batch_size)
    )
    counters["scanned"] = len(candidates)
    for row in candidates:
        token = await claim_pending_video(
            row.id, now=current, lease_seconds=lease_seconds
        )
        if token is None:
            counters["skipped"] += 1
            continue
        try:
            await _process_pending_video(row, token, now=current, counters=counters)
        except Exception:
            logger.exception("Pending video recovery failed for %s", row.id)
            counters["errors"] += 1
            if _deadline_passed(row.deadline_at, current):
                await _fail_claimed(row, token, message=_safe_expired_message())
            else:
                await _release(
                    row,
                    token,
                    next_poll_at=current
                    + timedelta(seconds=PENDING_VIDEO_ERROR_BACKOFF_SECONDS),
                )

    counters["cleaned"] = await _cleanup_hidden_failures(batch_size)
    return counters


__all__ = [
    "FAILED_VIDEO_STATUS",
    "PENDING_PROVIDER_STATUSES",
    "PENDING_VIDEO_DEADLINE_SECONDS",
    "PENDING_VIDEO_LEASE_SECONDS",
    "PENDING_VIDEO_STATUS",
    "claim_pending_video",
    "document_task_for_run",
    "persist_pending_video",
    "recover_pending_videos",
    "task_pending_videos",
]
