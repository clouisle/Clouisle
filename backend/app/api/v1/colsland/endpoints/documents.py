"""Colsland project document endpoints with optimistic concurrency."""

from __future__ import annotations

import json
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request

from app.api import deps
from app.api.v1.colsland.access import (
    check_project_access,
    require_trash_manager,
)
from app.api.v1.colsland.presenters import (
    serialize_document,
    serialize_document_summary,
)
from app.core.timezone import now_utc
from app.models.colsland import ProjectAssetFolder, ProjectDocument
from app.models.user import User
from app.schemas.colsland import (
    ProjectDocumentCreate,
    ProjectDocumentMove,
    ProjectDocumentOut,
    ProjectDocumentSummaryOut,
    ProjectDocumentUpdate,
)
from app.schemas.response import (
    BusinessError,
    PageData,
    PageResponse,
    Response,
    ResponseCode,
    success,
)
from app.services.audit_log import AuditLogService

router = APIRouter()

MAX_DOCUMENT_CONTENT_BYTES = 8 * 1024 * 1024


def _document_or_404(document: ProjectDocument | None) -> ProjectDocument:
    if document is None:
        raise BusinessError(
            code=ResponseCode.PROJECT_DOCUMENT_NOT_FOUND,
            msg_key="project_document_not_found",
            status_code=404,
        )
    return document


def _validate_content_size(content: list[dict[str, Any]]) -> None:
    size = len(json.dumps(content, ensure_ascii=False).encode("utf-8"))
    if size > MAX_DOCUMENT_CONTENT_BYTES:
        raise BusinessError(
            code=ResponseCode.PROJECT_DOCUMENT_TOO_LARGE,
            msg_key="project_document_too_large",
            data={"max_bytes": MAX_DOCUMENT_CONTENT_BYTES, "size": size},
        )


async def _validate_folder(project_id: UUID, folder_id: UUID | None) -> None:
    if folder_id is None:
        return
    exists = await ProjectAssetFolder.filter(
        id=folder_id, project_id=project_id, deleted_at__isnull=True
    ).exists()
    if not exists:
        raise BusinessError(
            code=ResponseCode.PROJECT_FOLDER_NOT_FOUND,
            msg_key="project_folder_not_found",
            status_code=404,
        )


@router.get(
    "/{project_id}/documents",
    response_model=PageResponse[ProjectDocumentSummaryOut],
)
async def list_documents(
    project_id: UUID,
    trash: bool = False,
    folder_id: UUID | None = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=100),
    current_user: User = Depends(deps.PermissionChecker("project:read")),
) -> Any:
    access = await check_project_access(project_id, current_user)
    if trash:
        await require_trash_manager(access, current_user)
    query = ProjectDocument.filter(project_id=project_id)
    query = query.filter(deleted_at__isnull=not trash)
    query = query.filter(folder__deleted_at__isnull=True)
    if folder_id is not None:
        query = query.filter(folder_id=folder_id)
    total = await query.count()
    documents = (
        await query.prefetch_related("created_by", "updated_by")
        .order_by("-updated_at")
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    return success(
        data=PageData(
            items=[serialize_document_summary(document) for document in documents],
            total=total,
            page=page,
            page_size=page_size,
        )
    )


@router.post("/{project_id}/documents", response_model=Response[ProjectDocumentOut])
async def create_document(
    *,
    request: Request,
    project_id: UUID,
    document_in: ProjectDocumentCreate,
    current_user: User = Depends(deps.PermissionChecker("project:update")),
) -> Any:
    access = await check_project_access(project_id, current_user, write=True)
    await _validate_folder(project_id, document_in.folder_id)
    document = await ProjectDocument.create(
        project_id=project_id,
        folder_id=document_in.folder_id,
        title=(document_in.title or "").strip(),
        content=[],
        created_by_id=current_user.id,
        updated_by_id=current_user.id,
    )
    document = (
        await ProjectDocument.filter(id=document.id)
        .prefetch_related("created_by", "updated_by")
        .first()
    )
    await AuditLogService.log(
        user=current_user,
        action="create_project_document",
        resource_type="project_document",
        resource_id=document.id,
        resource_name=document.title,
        operation="create",
        status="success",
        request=request,
        metadata={"project_id": str(access.project.id)},
    )
    return success(
        data=serialize_document(document), msg_key="project_document_created"
    )


@router.get(
    "/{project_id}/documents/{document_id}",
    response_model=Response[ProjectDocumentOut],
)
async def get_document(
    project_id: UUID,
    document_id: UUID,
    current_user: User = Depends(deps.PermissionChecker("project:read")),
) -> Any:
    await check_project_access(project_id, current_user)
    document = (
        await ProjectDocument.filter(
            id=document_id,
            project_id=project_id,
            deleted_at__isnull=True,
            folder__deleted_at__isnull=True,
        )
        .prefetch_related("created_by", "updated_by")
        .first()
    )
    return success(data=serialize_document(_document_or_404(document)))


@router.put(
    "/{project_id}/documents/{document_id}",
    response_model=Response[ProjectDocumentOut],
)
async def update_document(
    *,
    request: Request,
    project_id: UUID,
    document_id: UUID,
    document_in: ProjectDocumentUpdate,
    current_user: User = Depends(deps.PermissionChecker("project:update")),
) -> Any:
    access = await check_project_access(project_id, current_user, write=True)
    _validate_content_size(document_in.content)

    updated = await ProjectDocument.filter(
        id=document_id,
        project_id=project_id,
        revision=document_in.revision,
        deleted_at__isnull=True,
        folder__deleted_at__isnull=True,
    ).update(
        title=document_in.title.strip()[:255],
        content=document_in.content,
        revision=document_in.revision + 1,
        updated_by_id=current_user.id,
        updated_at=now_utc(),
    )
    if updated == 0:
        current = (
            await ProjectDocument.filter(id=document_id, project_id=project_id)
            .prefetch_related("updated_by")
            .first()
        )
        if current is None:
            raise BusinessError(
                code=ResponseCode.PROJECT_DOCUMENT_NOT_FOUND,
                msg_key="project_document_not_found",
                status_code=404,
            )
        raise BusinessError(
            code=ResponseCode.PROJECT_DOCUMENT_CONFLICT,
            msg_key="project_document_conflict",
            status_code=409,
            data={
                "current_revision": current.revision,
                "updated_at": current.updated_at.isoformat(),
                "updated_by": current.updated_by.username
                if current.updated_by
                else None,
            },
        )

    document = (
        await ProjectDocument.filter(id=document_id)
        .prefetch_related("created_by", "updated_by")
        .first()
    )
    await AuditLogService.log(
        user=current_user,
        action="update_project_document",
        resource_type="project_document",
        resource_id=document.id,
        resource_name=document.title,
        operation="update",
        status="success",
        request=request,
        metadata={
            "project_id": str(access.project.id),
            "revision": document.revision,
        },
    )
    return success(
        data=serialize_document(document), msg_key="project_document_updated"
    )


@router.patch(
    "/{project_id}/documents/{document_id}/move",
    response_model=Response[ProjectDocumentOut],
)
async def move_document(
    *,
    request: Request,
    project_id: UUID,
    document_id: UUID,
    document_in: ProjectDocumentMove,
    current_user: User = Depends(deps.PermissionChecker("project:update")),
) -> Any:
    access = await check_project_access(project_id, current_user, write=True)
    await _validate_folder(project_id, document_in.folder_id)
    updated = await ProjectDocument.filter(
        id=document_id,
        project_id=project_id,
        deleted_at__isnull=True,
        folder__deleted_at__isnull=True,
    ).update(folder_id=document_in.folder_id)
    if updated == 0:
        raise BusinessError(
            code=ResponseCode.PROJECT_DOCUMENT_NOT_FOUND,
            msg_key="project_document_not_found",
            status_code=404,
        )
    document = (
        await ProjectDocument.filter(id=document_id)
        .prefetch_related("created_by", "updated_by")
        .first()
    )
    await AuditLogService.log(
        user=current_user,
        action="move_project_document",
        resource_type="project_document",
        resource_id=document.id,
        resource_name=document.title,
        operation="update",
        status="success",
        request=request,
        metadata={
            "project_id": str(access.project.id),
            "folder_id": str(document_in.folder_id) if document_in.folder_id else None,
        },
    )
    return success(data=serialize_document(document))


@router.delete("/{project_id}/documents/{document_id}", response_model=Response[dict])
async def delete_document(
    *,
    request: Request,
    project_id: UUID,
    document_id: UUID,
    current_user: User = Depends(deps.PermissionChecker("project:update")),
) -> Any:
    access = await check_project_access(project_id, current_user, write=True)
    document = await ProjectDocument.filter(
        id=document_id,
        project_id=project_id,
        deleted_at__isnull=True,
        folder__deleted_at__isnull=True,
    ).first()
    _document_or_404(document)
    await ProjectDocument.filter(id=document.id).update(
        deleted_at=now_utc(), deleted_by_id=current_user.id
    )
    await AuditLogService.log(
        user=current_user,
        action="delete_project_document",
        resource_type="project_document",
        resource_id=document.id,
        resource_name=document.title,
        operation="delete",
        status="success",
        request=request,
        metadata={"project_id": str(access.project.id)},
    )
    return success(
        data={"document_id": str(document.id)},
        msg_key="project_document_deleted",
    )


@router.post(
    "/{project_id}/documents/{document_id}/restore",
    response_model=Response[ProjectDocumentOut],
)
async def restore_document(
    *,
    request: Request,
    project_id: UUID,
    document_id: UUID,
    current_user: User = Depends(deps.PermissionChecker("project:update")),
) -> Any:
    access = await check_project_access(project_id, current_user, write=True)
    await require_trash_manager(access, current_user)
    document = await ProjectDocument.filter(
        id=document_id,
        project_id=project_id,
        deleted_at__isnull=False,
        folder__deleted_at__isnull=True,
    ).first()
    _document_or_404(document)
    await ProjectDocument.filter(id=document.id).update(
        deleted_at=None, deleted_by_id=None
    )
    document = (
        await ProjectDocument.filter(id=document.id)
        .prefetch_related("created_by", "updated_by")
        .first()
    )
    await AuditLogService.log(
        user=current_user,
        action="restore_project_document",
        resource_type="project_document",
        resource_id=document.id,
        resource_name=document.title,
        operation="update",
        status="success",
        request=request,
        metadata={"project_id": str(access.project.id)},
    )
    return success(
        data=serialize_document(document), msg_key="project_document_restored"
    )


@router.delete(
    "/{project_id}/trash/documents/{document_id}", response_model=Response[dict]
)
async def purge_trashed_document(
    *,
    request: Request,
    project_id: UUID,
    document_id: UUID,
    current_user: User = Depends(deps.PermissionChecker("project:update")),
) -> Any:
    access = await check_project_access(project_id, current_user, write=True)
    await require_trash_manager(access, current_user)
    document = await ProjectDocument.filter(
        id=document_id,
        project_id=project_id,
        deleted_at__isnull=False,
        folder__deleted_at__isnull=True,
    ).first()
    _document_or_404(document)
    await ProjectDocument.filter(id=document.id).delete()
    await AuditLogService.log(
        user=current_user,
        action="purge_project_document",
        resource_type="project_document",
        resource_id=document.id,
        resource_name=document.title,
        operation="delete",
        status="success",
        request=request,
        metadata={"project_id": str(access.project.id)},
    )
    return success(
        data={"document_id": str(document.id)},
        msg_key="project_document_purged",
    )
