"""Colsland document history, checkpoints and named version endpoints."""

from __future__ import annotations

import base64
import hashlib
from datetime import datetime, timezone
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response

from app.api import deps
from app.api.v1.colsland.access import check_project_access
from app.api.v1.colsland.presenters import user_brief
from app.collab.sessions import load_edit_sessions
from app.collab.store import (
    ATTRIBUTION_CLIENT_DECLARED,
    ATTRIBUTION_UNKNOWN,
    HistoryArchiveUnavailable,
    HistoryRow,
    build_state,
    build_state_at,
    create_checkpoint,
    end_operation_group,
    latest_available_update_id,
    latest_update_id_at,
    load_history_page,
    load_history_page_desc,
    resolve_history_attribution,
    update_exists,
)
from app.models.colsland import (
    ProjectDocument,
    ProjectDocumentCheckpoint,
    ProjectDocumentVersionMarker,
)
from app.models.user import User
from app.schemas.colsland import (
    ProjectDocumentRestoreRequest,
    ProjectDocumentVersionMarkerCreate,
    ProjectDocumentVersionMarkerUpdate,
)
from app.schemas.response import (
    BusinessError,
    ResponseCode,
    success,
)
from app.services.audit_log import AuditLogService

router = APIRouter()

MAX_HISTORY_PAGE = 200
MAX_HISTORY_STREAM_PAGE = 500
MAX_SESSION_PAGE = 200


async def _require_document(project_id: UUID, document_id: UUID) -> ProjectDocument:
    document = await ProjectDocument.filter(
        id=document_id,
        project_id=project_id,
        deleted_at__isnull=True,
        folder__deleted_at__isnull=True,
    ).first()
    if document is None:
        raise BusinessError(
            code=ResponseCode.PROJECT_DOCUMENT_NOT_FOUND,
            msg_key="project_document_not_found",
            status_code=404,
        )
    return document


def _marker_out(marker: ProjectDocumentVersionMarker) -> dict[str, Any]:
    return {
        "id": marker.id,
        "document_id": marker.document_id,
        "through_update_id": marker.through_update_id,
        "checkpoint_id": marker.checkpoint_id,
        "name": marker.name,
        "created_by": user_brief(getattr(marker, "created_by", None)),
        "restored_from_id": marker.restored_from_id,
        "created_at": marker.created_at,
    }


def _invalid_history(message: str) -> BusinessError:
    return BusinessError(
        code=ResponseCode.PROJECT_HISTORY_INVALID,
        msg=message,
        status_code=400,
    )


def _archive_unavailable(error: HistoryArchiveUnavailable) -> BusinessError:
    """Surface a cold-storage outage instead of a page missing events."""
    return BusinessError(
        code=ResponseCode.PROJECT_HISTORY_ARCHIVE_UNAVAILABLE,
        msg_key="project_history_archive_unavailable",
        status_code=503,
    )


def _parse_at(value: str) -> int | datetime:
    text = value.strip()
    if not text:
        raise _invalid_history("at must be an update id or an ISO timestamp")
    if text.isdigit():
        return int(text)
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError as exc:
        raise _invalid_history("at must be an update id or an ISO timestamp") from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


async def _history_entries(
    document_id: UUID,
    rows: list[HistoryRow],
    *,
    include_update: bool = False,
    force_unknown: bool = False,
) -> list[dict[str, Any]]:
    """Resolve attribution for a page and load the surviving usernames."""
    resolved = await resolve_history_attribution(
        document_id, rows, force_unknown=force_unknown
    )
    author_ids = {item.author_id for item in resolved if item.author_id is not None}
    users = (
        {user.id: user for user in await User.filter(id__in=list(author_ids))}
        if author_ids
        else {}
    )
    entries: list[dict[str, Any]] = []
    for item in resolved:
        row = item.row
        author = (
            user_brief(users.get(item.author_id))
            if item.author_id is not None
            else None
        )
        # A verified binding whose user no longer exists cannot be shown as
        # an author; report it as unknown instead of a null-named attribution.
        attribution = item.attribution if author is not None else "unknown"
        entry: dict[str, Any] = {
            "id": row.id,
            "operation_id": str(row.operation_id) if row.operation_id else None,
            "author": author,
            "author_verified": attribution == ATTRIBUTION_CLIENT_DECLARED,
            "attribution": attribution,
            "source": row.source or "legacy",
            "client_id": row.client_ids[0] if row.client_ids else None,
            "client_ids": row.client_ids,
            "update_sha256": row.update_hash,
            "operation_conflict": row.operation_conflict,
            "operation_group_id": (
                str(row.operation_group_id) if row.operation_group_id else None
            ),
            "byte_size": row.byte_size,
            "created_at": row.created_at,
        }
        if include_update:
            entry["update"] = base64.b64encode(row.update).decode("ascii")
        entries.append(entry)
    return entries


@router.get("/{project_id}/documents/{document_id}/history")
async def list_document_history(
    project_id: UUID,
    document_id: UUID,
    before_id: int | None = Query(default=None, ge=0),
    limit: int = Query(default=50, ge=1, le=MAX_HISTORY_PAGE),
    current_user: User = Depends(deps.PermissionChecker("project:read")),
) -> Any:
    """List update events, newest first, with resolved attribution.

    The page is merged across the hot log and archived segments, so retention
    never hides older operations. ``before_id`` is an exclusive cursor and
    ``total`` counts every retained event for the document.
    """
    await check_project_access(project_id, current_user)
    await _require_document(project_id, document_id)

    try:
        page = await load_history_page_desc(
            document_id, before_id=before_id, limit=limit
        )
    except HistoryArchiveUnavailable as error:
        raise _archive_unavailable(error) from error
    items = await _history_entries(document_id, page.items)
    return success(
        data={
            "items": items,
            "total": page.total,
            "page": 1,
            "page_size": limit,
        }
    )


@router.get("/{project_id}/documents/{document_id}/history/sessions")
async def list_document_history_sessions(
    project_id: UUID,
    document_id: UUID,
    before_id: int | None = Query(default=None, ge=0),
    through_update_id: int | None = Query(default=None, ge=0),
    limit: int = Query(default=30, ge=1, le=MAX_SESSION_PAGE),
    current_user: User = Depends(deps.PermissionChecker("project:read")),
) -> Any:
    """List user editing sessions, newest first, complete across archives.

    One item is one user's editing session, not one Yjs transaction. The key
    is the client-declared ``operation_group_id`` plus the verified author, so
    continuous typing collapses into a single record while an interleaved
    collaborator's rows are never folded into somebody else's session. Rows
    without a trustworthy group boundary (legacy history, unverified or
    ambiguous operations) degrade to author-scoped time buckets and stay
    separate; they are reported with ``legacy: true``.

    ``before_id`` is an exclusive cursor on ``end_update_id``. Pass the
    returned ``through_update_id`` back on the following pages so rows written
    while the client pages cannot shift sessions between pages.
    """
    await check_project_access(project_id, current_user)
    await _require_document(project_id, document_id)

    try:
        page = await load_edit_sessions(
            document_id,
            before_end_id=before_id,
            through_update_id=through_update_id,
            limit=limit,
        )
    except HistoryArchiveUnavailable as error:
        raise _archive_unavailable(error) from error

    author_ids = {
        session.author_id for session in page.items if session.author_id is not None
    }
    users = (
        {user.id: user for user in await User.filter(id__in=list(author_ids))}
        if author_ids
        else {}
    )
    items: list[dict[str, Any]] = []
    for session in page.items:
        author = (
            user_brief(users.get(session.author_id))
            if session.author_id is not None
            else None
        )
        # A deleted author must not be shown as a blank attribution; the
        # session itself stays, but its author is unknown again.
        attribution = session.attribution if author is not None else ATTRIBUTION_UNKNOWN
        items.append(
            {
                "id": session.id,
                "operation_group_id": (
                    str(session.operation_group_id)
                    if session.operation_group_id
                    else None
                ),
                "author": author,
                "attribution": attribution,
                "author_verified": (
                    attribution == ATTRIBUTION_CLIENT_DECLARED and author is not None
                ),
                "legacy": session.legacy,
                "start_update_id": session.start_update_id,
                "end_update_id": session.end_update_id,
                "through_update_id": session.end_update_id,
                "update_count": session.update_count,
                "byte_size": session.byte_size,
                "started_at": session.started_at,
                "ended_at": session.ended_at,
                "status": session.status,
                "status_known": session.status_known,
                "boundaries": list(session.boundaries),
                "part": session.part,
                "parts": session.parts,
            }
        )
    return success(
        data={
            "items": items,
            "has_more": page.has_more,
            "next_before_id": (
                page.items[-1].end_update_id if page.has_more and page.items else None
            ),
            "total_sessions": page.total,
            "through_update_id": page.through_update_id,
            "latest_update_id": page.latest_update_id,
        }
    )


@router.post("/{project_id}/documents/{document_id}/history/sessions/{group_id}/end")
async def end_document_history_session(
    project_id: UUID,
    document_id: UUID,
    group_id: UUID,
    current_user: User = Depends(deps.PermissionChecker("project:update")),
) -> Any:
    """Record an explicit normal-leave end for one editing session.

    Called by the client when the user actually leaves the document, using an
    authenticated ``fetch(..., {keepalive: true})`` so the request survives
    page unload. A crash, a dropped socket or a failed unload request never
    reaches this endpoint, and history deliberately keeps such sessions
    ``unknown`` instead of guessing they ended. Closing is idempotent; rows
    persisted after the recorded ``ended_update_id`` (reconnect retransmit,
    delayed offline flush) make the session count as resumed.

    ``navigator.sendBeacon`` cannot attach the bearer header, so it must not be
    used for this endpoint. The endpoint is authenticated and ownership-checked
    like any other write; an unknown or foreign group is a 404.
    """
    await check_project_access(project_id, current_user, write=True)
    await _require_document(project_id, document_id)
    group = await end_operation_group(document_id, group_id, current_user.id)
    if group is None:
        raise BusinessError(
            code=ResponseCode.PROJECT_HISTORY_SESSION_NOT_FOUND,
            msg_key="project_history_session_not_found",
            status_code=404,
        )
    return success(
        data={
            "group_id": str(group.group_id),
            "ended_at": group.ended_at,
            "ended_update_id": group.ended_update_id,
        },
        msg_key="success",
    )


@router.get("/{project_id}/documents/{document_id}/history/updates")
async def stream_document_history_updates(
    project_id: UUID,
    document_id: UUID,
    after_id: int = Query(default=0, ge=0),
    through_id: int | None = Query(default=None, ge=0),
    limit: int = Query(default=100, ge=1, le=MAX_HISTORY_STREAM_PAGE),
    current_user: User = Depends(deps.PermissionChecker("project:read")),
) -> Any:
    """Return the ascending replayable update stream with provenance.

    Each item carries the raw Yjs update (base64, standard alphabet) and its
    attribution. ``author_verified`` is only true for an explicit local
    transaction whose Yjs client ids are exclusively bound to the author; sync
    step replies, plain updates, legacy rows, unreadable archive segments and
    byte-identical operations received from different users are never
    attributed. ``operation_group_id`` folds consecutive local transactions of
    one client editing session; it is null for everything that is not an
    attributed subtype-4 update and survives archival unchanged.
    """
    await check_project_access(project_id, current_user)
    await _require_document(project_id, document_id)

    page = await load_history_page(
        document_id,
        after_id=after_id,
        through_id=through_id,
        limit=limit,
    )
    items = await _history_entries(
        document_id,
        page.items,
        include_update=True,
        force_unknown=not page.archive_complete,
    )
    latest_actual = await latest_available_update_id(document_id) or 0
    latest = latest_actual if through_id is None else min(through_id, latest_actual)
    return success(
        data={
            "items": items,
            "has_more": page.has_more,
            "next_after_id": page.next_after_id,
            "through_update_id": latest or 0,
            "missing_ranges": page.missing_ranges,
        }
    )


@router.get("/{project_id}/documents/{document_id}/history/state")
async def get_document_state_at(
    project_id: UUID,
    document_id: UUID,
    at: str | None = Query(default=None),
    current_user: User = Depends(deps.PermissionChecker("project:read")),
) -> Response:
    """Return the reconstructed Yjs state at an update id or timestamp."""
    await check_project_access(project_id, current_user)
    await _require_document(project_id, document_id)

    if at is None:
        state, update_id = await build_state(document_id)
    else:
        parsed = _parse_at(at)
        if isinstance(parsed, datetime):
            state, update_id = await build_state_at(document_id, parsed)
        else:
            state, update_id = await build_state(document_id, through_id=parsed)

    return Response(
        content=state,
        media_type="application/octet-stream",
        headers={
            "ETag": f'"{hashlib.sha256(state).hexdigest()}"',
            "X-History-Update-Id": str(update_id or 0),
            "Cache-Control": "private, max-age=60",
        },
    )


@router.get("/{project_id}/documents/{document_id}/history/checkpoints")
async def list_document_checkpoints(
    project_id: UUID,
    document_id: UUID,
    before_id: int | None = Query(default=None, ge=0),
    limit: int = Query(default=30, ge=1, le=MAX_HISTORY_PAGE),
    current_user: User = Depends(deps.PermissionChecker("project:read")),
) -> Any:
    """List replay checkpoints as candidate history entries."""
    await check_project_access(project_id, current_user)
    await _require_document(project_id, document_id)
    query = ProjectDocumentCheckpoint.filter(document_id=document_id)
    if before_id is not None:
        query = query.filter(through_update_id__lt=before_id)
    rows = await query.order_by("-through_update_id").limit(limit)
    return success(
        data=[
            {
                "id": row.id,
                "through_update_id": row.through_update_id,
                "created_at": row.created_at,
                "reason": row.reason,
                "size_bytes": row.size_bytes,
                "state_hash": row.state_hash,
                # A checkpoint's editor aggregate can be invalidated by a
                # duplicate operation that is only proven ambiguous later, so
                # it is never surfaced as verified.
                "editor_ids": [],
                "editors_verified": False,
            }
            for row in rows
        ]
    )


@router.get("/{project_id}/documents/{document_id}/history/target")
async def resolve_history_target(
    project_id: UUID,
    document_id: UUID,
    at: str | None = Query(default=None),
    current_user: User = Depends(deps.PermissionChecker("project:read")),
) -> Any:
    """Resolve a timestamp (or update id) to the newest update it includes."""
    await check_project_access(project_id, current_user)
    await _require_document(project_id, document_id)
    latest = await latest_available_update_id(document_id) or 0
    if at is None:
        return success(data={"through_update_id": latest})
    parsed = _parse_at(at)
    if isinstance(parsed, int):
        # Never hand out a future cutoff: a client may ask for the id it
        # captured before an edit that never reached this document.
        return success(data={"through_update_id": min(parsed, latest)})
    try:
        through_id = await latest_update_id_at(document_id, parsed, strict=True)
    except HistoryArchiveUnavailable as error:
        raise _archive_unavailable(error) from error
    return success(
        data={"through_update_id": min(through_id, latest) if through_id else 0}
    )


@router.get("/{project_id}/documents/{document_id}/history/markers")
async def list_version_markers(
    project_id: UUID,
    document_id: UUID,
    current_user: User = Depends(deps.PermissionChecker("project:read")),
) -> Any:
    await check_project_access(project_id, current_user)
    await _require_document(project_id, document_id)
    markers = (
        await ProjectDocumentVersionMarker.filter(document_id=document_id)
        .order_by("-through_update_id")
        .prefetch_related("created_by")
    )
    return success(data=[_marker_out(marker) for marker in markers])


@router.post("/{project_id}/documents/{document_id}/history/markers")
async def create_version_marker(
    request: Request,
    project_id: UUID,
    document_id: UUID,
    body: ProjectDocumentVersionMarkerCreate,
    current_user: User = Depends(deps.PermissionChecker("project:update")),
) -> Any:
    """Name a point in the operation log and pin a checkpoint there."""
    access = await check_project_access(project_id, current_user, write=True)
    await _require_document(project_id, document_id)

    latest = await latest_available_update_id(document_id)
    through_id = body.through_update_id
    if through_id is None:
        through_id = latest or 0
    if through_id > 0:
        if not await update_exists(document_id, through_id):
            raise _invalid_history("through_update_id does not belong to this document")
        try:
            checkpoint = await create_checkpoint(
                document_id,
                force=True,
                through_id=through_id,
                reason="marker",
                strict=True,
            )
        except HistoryArchiveUnavailable as error:
            raise _archive_unavailable(error) from error
    else:
        checkpoint = None

    marker = await ProjectDocumentVersionMarker.create(
        document_id=document_id,
        through_update_id=through_id,
        checkpoint_id=checkpoint.id if checkpoint is not None else None,
        name=body.name.strip(),
        created_by_id=current_user.id,
    )
    marker = (
        await ProjectDocumentVersionMarker.filter(id=marker.id)
        .prefetch_related("created_by")
        .first()
    )
    await AuditLogService.log(
        user=current_user,
        action="create_project_document_version",
        resource_type="project_document",
        resource_id=document_id,
        resource_name=body.name.strip(),
        operation="create",
        status="success",
        request=request,
        metadata={
            "project_id": str(access.project.id),
            "through_update_id": through_id,
        },
    )
    return success(data=_marker_out(marker), msg_key="success")


@router.patch("/{project_id}/documents/{document_id}/history/markers/{marker_id}")
async def rename_version_marker(
    request: Request,
    project_id: UUID,
    document_id: UUID,
    marker_id: UUID,
    body: ProjectDocumentVersionMarkerUpdate,
    current_user: User = Depends(deps.PermissionChecker("project:update")),
) -> Any:
    access = await check_project_access(project_id, current_user, write=True)
    await _require_document(project_id, document_id)
    marker = await ProjectDocumentVersionMarker.filter(
        id=marker_id, document_id=document_id
    ).first()
    if marker is None:
        raise BusinessError(
            code=ResponseCode.PROJECT_VERSION_NOT_FOUND,
            msg_key="project_version_not_found",
            status_code=404,
        )
    marker.name = body.name.strip()
    await marker.save(update_fields=["name"])
    await AuditLogService.log(
        user=current_user,
        action="rename_project_document_version",
        resource_type="project_document",
        resource_id=document_id,
        resource_name=marker.name,
        operation="update",
        status="success",
        request=request,
        metadata={"project_id": str(access.project.id), "marker_id": str(marker_id)},
    )
    marker = (
        await ProjectDocumentVersionMarker.filter(id=marker.id)
        .prefetch_related("created_by")
        .first()
    )
    return success(data=_marker_out(marker), msg_key="success")


@router.delete("/{project_id}/documents/{document_id}/history/markers/{marker_id}")
async def delete_version_marker(
    request: Request,
    project_id: UUID,
    document_id: UUID,
    marker_id: UUID,
    current_user: User = Depends(deps.PermissionChecker("project:update")),
) -> Any:
    """Remove the bookmark only; the operation log and checkpoints stay."""
    access = await check_project_access(project_id, current_user, manage=True)
    await _require_document(project_id, document_id)
    marker = await ProjectDocumentVersionMarker.filter(
        id=marker_id, document_id=document_id
    ).first()
    if marker is None:
        raise BusinessError(
            code=ResponseCode.PROJECT_VERSION_NOT_FOUND,
            msg_key="project_version_not_found",
            status_code=404,
        )
    name = marker.name
    await marker.delete()
    await AuditLogService.log(
        user=current_user,
        action="delete_project_document_version",
        resource_type="project_document",
        resource_id=document_id,
        resource_name=name,
        operation="delete",
        status="success",
        request=request,
        metadata={"project_id": str(access.project.id), "marker_id": str(marker_id)},
    )
    return success(data={"id": marker_id}, msg_key="success")


@router.post("/{project_id}/documents/{document_id}/history/restore")
async def record_document_restore(
    request: Request,
    project_id: UUID,
    document_id: UUID,
    body: ProjectDocumentRestoreRequest,
    current_user: User = Depends(deps.PermissionChecker("project:update")),
) -> Any:
    """Audit a client-applied restore and return the target state metadata.

    Restores are applied as ordinary Yjs edits by the browser so the operation
    log stays append-only and every collaborator converges on the same update.
    """
    access = await check_project_access(project_id, current_user, write=True)
    await _require_document(project_id, document_id)
    if body.marker_id is not None:
        marker = await ProjectDocumentVersionMarker.filter(
            id=body.marker_id, document_id=document_id
        ).first()
        if marker is None:
            raise BusinessError(
                code=ResponseCode.PROJECT_VERSION_NOT_FOUND,
                msg_key="project_version_not_found",
                status_code=404,
            )
        if marker.through_update_id != body.through_update_id:
            raise _invalid_history("marker does not point at through_update_id")
    await AuditLogService.log(
        user=current_user,
        action="restore_project_document_version",
        resource_type="project_document",
        resource_id=document_id,
        resource_name=str(body.through_update_id),
        operation="update",
        status="success",
        request=request,
        metadata={
            "project_id": str(access.project.id),
            "through_update_id": body.through_update_id,
            "marker_id": str(body.marker_id) if body.marker_id else None,
        },
    )
    return success(
        data={
            "through_update_id": body.through_update_id,
            "marker_id": body.marker_id,
        },
        msg_key="success",
    )
