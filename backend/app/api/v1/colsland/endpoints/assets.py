"""Colsland project asset folder tree and asset endpoints."""

from __future__ import annotations

import secrets
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, Query, Request, UploadFile
from tortoise.expressions import Q
from tortoise.functions import Count

from app.api import deps
from app.api.v1.colsland.access import (
    check_project_access,
    require_trash_manager,
)
from app.api.v1.colsland.presenters import (
    serialize_asset,
    serialize_document_summary,
)
from app.api.v1.colsland.services import (
    collect_descendant_folder_ids,
    delete_assets_by_ids,
)
from app.api.v1.endpoints.upload import (
    ALLOWED_AUDIO_TYPES,
    ALLOWED_DOCUMENT_TYPES,
    ALLOWED_IMAGE_TYPES,
    ALLOWED_VIDEO_TYPES,
    _validate_allowed_content_type,
    _validate_upload_size,
    save_generated_upload,
)
from app.core.timezone import now_utc
from app.models.asset import (
    AssetScopeRef,
    AssetScopeType,
    AssetSource,
    AssetStatus,
)
from app.models.colsland import (
    Project,
    ProjectAsset,
    ProjectAssetFolder,
    ProjectDocument,
    ProjectDocumentMedia,
)
from app.models.user import User
from app.schemas.colsland import (
    ProjectAssetImportUrl,
    ProjectAssetMove,
    ProjectAssetOut,
    ProjectFolderCreate,
    ProjectFolderOut,
    ProjectFolderUpdate,
)
from app.schemas.response import (
    BusinessError,
    PageData,
    PageResponse,
    Response,
    ResponseCode,
    success,
)
from app.services.asset import asset_service
from app.services.asset_url_import import fetch_external_url
from app.services.audit_log import AuditLogService
from app.services.media_signing import sign_media_url

router = APIRouter()

MAX_PROJECT_ASSET_SIZE = 50 * 1024 * 1024
PROJECT_MEDIA_TYPES = (
    ALLOWED_IMAGE_TYPES
    | ALLOWED_DOCUMENT_TYPES
    | ALLOWED_AUDIO_TYPES
    | ALLOWED_VIDEO_TYPES
)
MAX_FOLDER_DEPTH = 8
DEFAULT_PAGE_SIZE = 30
MAX_PAGE_SIZE = 100


def _folder_or_404(folder: ProjectAssetFolder | None) -> ProjectAssetFolder:
    if folder is None:
        raise BusinessError(
            code=ResponseCode.PROJECT_FOLDER_NOT_FOUND,
            msg_key="project_folder_not_found",
            status_code=404,
        )
    return folder


async def _load_folder(project_id: UUID, folder_id: UUID) -> ProjectAssetFolder:
    return _folder_or_404(
        await ProjectAssetFolder.filter(id=folder_id, project_id=project_id).first()
    )


async def _folder_depth(folder: ProjectAssetFolder) -> int:
    depth = 1
    parent_id = folder.parent_id
    while parent_id is not None:
        parent = await ProjectAssetFolder.filter(
            id=parent_id, project_id=folder.project_id
        ).first()
        if parent is None:
            break
        depth += 1
        parent_id = parent.parent_id
    return depth


async def _subtree_height(folder_id: UUID) -> int:
    height = 1
    frontier = [folder_id]
    while True:
        children = list(
            await ProjectAssetFolder.filter(parent_id__in=frontier).values_list(
                "id", flat=True
            )
        )
        if not children:
            return height
        height += 1
        frontier = children


async def _ensure_folder_name_available(
    project_id: UUID,
    parent_id: UUID | None,
    name: str,
    *,
    exclude_id: UUID | None = None,
) -> None:
    query = ProjectAssetFolder.filter(
        project_id=project_id, name=name, deleted_at__isnull=True
    )
    if parent_id is None:
        query = query.filter(parent_id__isnull=True)
    else:
        query = query.filter(parent_id=parent_id)
    if exclude_id is not None:
        query = query.exclude(id=exclude_id)
    if await query.exists():
        raise BusinessError(
            code=ResponseCode.PROJECT_FOLDER_NAME_EXISTS,
            msg_key="project_folder_name_exists",
            status_code=409,
        )


def _clean_folder_name(value: str) -> str:
    name = value.strip()
    if not name or "/" in name or any(ord(char) < 32 for char in name):
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="validation_error",
            data={"field": "name"},
        )
    return name


async def _serialize_folder(folder: ProjectAssetFolder, asset_count: int) -> dict:
    return {
        "id": folder.id,
        "project_id": folder.project_id,
        "parent_id": folder.parent_id,
        "name": folder.name,
        "asset_count": asset_count,
        "created_at": folder.created_at,
        "updated_at": folder.updated_at,
    }


@router.get("/{project_id}/file-tree", response_model=Response[dict])
async def get_file_tree(
    project_id: UUID,
    current_user: User = Depends(deps.PermissionChecker("project:read")),
) -> Any:
    """Return folders, documents and assets as one navigable tree."""
    await check_project_access(project_id, current_user)
    folders = await ProjectAssetFolder.filter(project_id=project_id).order_by("name")
    assets = (
        await ProjectAsset.filter(project_id=project_id)
        .prefetch_related("asset", "added_by")
        .order_by("-created_at")
    )
    documents = (
        await ProjectDocument.filter(project_id=project_id, deleted_at__isnull=True)
        .prefetch_related("created_by", "updated_by")
        .order_by("-updated_at")
    )

    active_document_ids = {document.id for document in documents}
    doc_assets_by_doc: dict[UUID, list[ProjectAsset]] = {}
    assets_by_folder: dict[UUID | None, list[ProjectAsset]] = {}
    for link in assets:
        source_doc_id = link.source_document_id
        if source_doc_id is not None and source_doc_id in active_document_ids:
            doc_assets_by_doc.setdefault(source_doc_id, []).append(link)
            continue
        assets_by_folder.setdefault(link.folder_id, []).append(link)

    def _serialize_tree_document(document: ProjectDocument) -> dict[str, Any]:
        summary = serialize_document_summary(document)
        doc_assets = doc_assets_by_doc.get(document.id, [])
        summary["asset_count"] = len(doc_assets)
        summary["assets"] = [serialize_asset(link) for link in doc_assets]
        return summary

    documents_by_folder: dict[UUID | None, list[ProjectDocument]] = {}
    for document in documents:
        documents_by_folder.setdefault(document.folder_id, []).append(document)

    nodes: dict[UUID, dict[str, Any]] = {}
    for folder in folders:
        folder_assets = assets_by_folder.get(folder.id, [])
        folder_documents = documents_by_folder.get(folder.id, [])
        nodes[folder.id] = {
            "id": folder.id,
            "name": folder.name,
            "parent_id": folder.parent_id,
            "asset_count": len(folder_assets),
            "document_count": len(folder_documents),
            "assets": [serialize_asset(link) for link in folder_assets],
            "documents": [
                _serialize_tree_document(document) for document in folder_documents
            ],
            "children": [],
        }

    roots: list[dict[str, Any]] = []
    for folder in folders:
        node = nodes[folder.id]
        parent = nodes.get(folder.parent_id) if folder.parent_id else None
        if parent is None:
            roots.append(node)
        else:
            parent["children"].append(node)

    return success(
        data={
            "folders": roots,
            "root": {
                "assets": [
                    serialize_asset(link) for link in assets_by_folder.get(None, [])
                ],
                "documents": [
                    _serialize_tree_document(document)
                    for document in documents_by_folder.get(None, [])
                ],
            },
            "total_assets": len(assets),
            "total_documents": len(documents),
        }
    )


@router.get("/{project_id}/trash", response_model=Response[dict])
async def list_trash(
    project_id: UUID,
    current_user: User = Depends(deps.PermissionChecker("project:read")),
) -> Any:
    """List trashed folders, documents and assets that are not covered by a trashed parent."""
    access = await check_project_access(project_id, current_user)
    await require_trash_manager(access, current_user)
    folders = await ProjectAssetFolder.filter(
        project_id=project_id,
        deleted_at__isnull=False,
        parent__deleted_at__isnull=True,
    ).order_by("-deleted_at")
    assets = (
        await ProjectAsset.filter(
            project_id=project_id,
            deleted_at__isnull=False,
            folder__deleted_at__isnull=True,
        )
        .prefetch_related("asset", "added_by")
        .order_by("-deleted_at")
    )
    documents = (
        await ProjectDocument.filter(
            project_id=project_id,
            deleted_at__isnull=False,
            folder__deleted_at__isnull=True,
        )
        .prefetch_related("created_by", "updated_by")
        .order_by("-deleted_at")
    )

    all_folders = await ProjectAssetFolder.filter(project_id=project_id)
    folder_map = {folder.id: folder for folder in all_folders}

    def folder_path(folder: ProjectAssetFolder) -> str:
        names = [folder.name]
        parent_id = folder.parent_id
        seen: set[UUID] = set()
        while parent_id is not None and parent_id not in seen:
            seen.add(parent_id)
            parent = folder_map.get(parent_id)
            if parent is None:
                break
            names.append(parent.name)
            parent_id = parent.parent_id
        return " / ".join(reversed(names))

    folder_items = []
    for folder in folders:
        descendant_ids = await collect_descendant_folder_ids(project_id, folder.id)
        folder_items.append(
            {
                "id": folder.id,
                "name": folder.name,
                "path": folder_path(folder),
                "parent_id": folder.parent_id,
                "folder_count": len(descendant_ids),
                "asset_count": await ProjectAsset.filter(
                    project_id=project_id,
                    folder_id__in=descendant_ids,
                    deleted_at__isnull=True,
                ).count(),
                "document_count": await ProjectDocument.filter(
                    project_id=project_id,
                    folder_id__in=descendant_ids,
                    deleted_at__isnull=True,
                ).count(),
                "deleted_at": folder.deleted_at,
            }
        )

    return success(
        data={
            "folders": folder_items,
            "assets": [serialize_asset(link) for link in assets],
            "documents": [
                serialize_document_summary(document) for document in documents
            ],
        }
    )


@router.get("/{project_id}/folders", response_model=Response[list[ProjectFolderOut]])
async def list_folders(
    project_id: UUID,
    parent_id: UUID | None = None,
    current_user: User = Depends(deps.PermissionChecker("project:read")),
) -> Any:
    await check_project_access(project_id, current_user)
    query = ProjectAssetFolder.filter(project_id=project_id)
    if parent_id is None:
        query = query.filter(parent_id__isnull=True)
    else:
        query = query.filter(parent_id=parent_id)
    folders = await query.filter(deleted_at__isnull=True).order_by("name")
    if not folders:
        return success(data=[])
    count_rows = (
        await ProjectAsset.filter(
            project_id=project_id, folder_id__in=[folder.id for folder in folders]
        )
        .annotate(count=Count("id"))
        .group_by("folder_id")
        .values("folder_id", "count")
    )
    counts = {row["folder_id"]: int(row["count"]) for row in count_rows}
    return success(
        data=[
            await _serialize_folder(folder, counts.get(folder.id, 0))
            for folder in folders
        ]
    )


@router.post("/{project_id}/folders", response_model=Response[ProjectFolderOut])
async def create_folder(
    *,
    request: Request,
    project_id: UUID,
    folder_in: ProjectFolderCreate,
    current_user: User = Depends(deps.PermissionChecker("project:update")),
) -> Any:
    access = await check_project_access(project_id, current_user, write=True)
    project = access.project
    name = _clean_folder_name(folder_in.name)
    depth = 1
    if folder_in.parent_id is not None:
        parent = await _load_folder(project_id, folder_in.parent_id)
        depth = await _folder_depth(parent) + 1
    if depth > MAX_FOLDER_DEPTH:
        raise BusinessError(
            code=ResponseCode.PROJECT_FOLDER_DEPTH_EXCEEDED,
            msg_key="project_folder_depth_exceeded",
        )
    await _ensure_folder_name_available(project_id, folder_in.parent_id, name)
    folder = await ProjectAssetFolder.create(
        project_id=project_id,
        parent_id=folder_in.parent_id,
        name=name,
        created_by_id=current_user.id,
    )
    await AuditLogService.log(
        user=current_user,
        action="create_project_folder",
        resource_type="project_folder",
        resource_id=folder.id,
        resource_name=folder.name,
        operation="create",
        status="success",
        request=request,
        metadata={
            "project_id": str(project.id),
            "parent_id": str(folder.parent_id) if folder.parent_id else None,
        },
    )
    return success(
        data=await _serialize_folder(folder, 0), msg_key="project_folder_created"
    )


@router.patch(
    "/{project_id}/folders/{folder_id}",
    response_model=Response[ProjectFolderOut],
)
async def update_folder(
    *,
    request: Request,
    project_id: UUID,
    folder_id: UUID,
    folder_in: ProjectFolderUpdate,
    current_user: User = Depends(deps.PermissionChecker("project:update")),
) -> Any:
    access = await check_project_access(project_id, current_user, write=True)
    project = access.project
    folder = await _load_folder(project_id, folder_id)

    update_fields: dict[str, Any] = {}
    if "name" in folder_in.model_fields_set:
        name = _clean_folder_name(folder_in.name or "")
        await _ensure_folder_name_available(
            project_id, folder.parent_id, name, exclude_id=folder.id
        )
        update_fields["name"] = name

    if "parent_id" in folder_in.model_fields_set:
        target_parent_id = folder_in.parent_id
        target_depth = 1
        if target_parent_id is not None:
            if target_parent_id == folder.id:
                raise BusinessError(
                    code=ResponseCode.PROJECT_FOLDER_MOVE_INVALID,
                    msg_key="project_folder_move_invalid",
                )
            parent = await _load_folder(project_id, target_parent_id)
            # Reject moving into one of our own descendants.
            cursor: ProjectAssetFolder | None = parent
            while cursor is not None:
                if cursor.id == folder.id:
                    raise BusinessError(
                        code=ResponseCode.PROJECT_FOLDER_MOVE_INVALID,
                        msg_key="project_folder_move_invalid",
                    )
                cursor = (
                    await ProjectAssetFolder.filter(id=cursor.parent_id).first()
                    if cursor.parent_id
                    else None
                )
            target_depth = await _folder_depth(parent) + 1
        height = await _subtree_height(folder.id)
        if target_depth + height - 1 > MAX_FOLDER_DEPTH:
            raise BusinessError(
                code=ResponseCode.PROJECT_FOLDER_DEPTH_EXCEEDED,
                msg_key="project_folder_depth_exceeded",
            )
        name = update_fields.get("name", folder.name)
        await _ensure_folder_name_available(
            project_id, target_parent_id, name, exclude_id=folder.id
        )
        update_fields["parent_id"] = target_parent_id

    if update_fields:
        update_fields["updated_at"] = now_utc()
        await ProjectAssetFolder.filter(id=folder.id).update(**update_fields)
        await AuditLogService.log(
            user=current_user,
            action="update_project_folder",
            resource_type="project_folder",
            resource_id=folder.id,
            resource_name=update_fields.get("name", folder.name),
            operation="update",
            status="success",
            request=request,
            metadata={
                "project_id": str(project.id),
                "changed": list(update_fields),
            },
        )
        folder = await _load_folder(project_id, folder.id)

    asset_count = await ProjectAsset.filter(folder_id=folder.id).count()
    return success(
        data=await _serialize_folder(folder, asset_count),
        msg_key="project_folder_updated",
    )


@router.delete("/{project_id}/folders/{folder_id}", response_model=Response[dict])
async def delete_folder(
    *,
    request: Request,
    project_id: UUID,
    folder_id: UUID,
    recursive: bool = False,
    current_user: User = Depends(deps.PermissionChecker("project:update")),
) -> Any:
    access = await check_project_access(project_id, current_user, write=True)
    project = access.project
    folder = await _load_folder(project_id, folder_id)

    if not recursive:
        has_children = await ProjectAssetFolder.filter(
            project_id=project_id, parent_id=folder.id, deleted_at__isnull=True
        ).exists()
        has_assets = await ProjectAsset.filter(
            project_id=project_id, folder_id=folder.id, deleted_at__isnull=True
        ).exists()
        has_documents = await ProjectDocument.filter(
            project_id=project_id, folder_id=folder.id, deleted_at__isnull=True
        ).exists()
        if has_children or has_assets or has_documents:
            raise BusinessError(
                code=ResponseCode.PROJECT_FOLDER_NOT_EMPTY,
                msg_key="project_folder_not_empty",
            )

    await ProjectAssetFolder.filter(id=folder.id).update(
        deleted_at=now_utc(), deleted_by_id=current_user.id
    )
    await AuditLogService.log(
        user=current_user,
        action="trash_project_folder",
        resource_type="project_folder",
        resource_id=folder.id,
        resource_name=folder.name,
        operation="delete",
        status="success",
        request=request,
        metadata={
            "project_id": str(project.id),
            "recursive": recursive,
        },
    )
    return success(
        data={"folder_id": str(folder.id)},
        msg_key="project_folder_deleted",
    )


@router.post(
    "/{project_id}/folders/{folder_id}/restore",
    response_model=Response[ProjectFolderOut],
)
async def restore_folder(
    *,
    request: Request,
    project_id: UUID,
    folder_id: UUID,
    current_user: User = Depends(deps.PermissionChecker("project:update")),
) -> Any:
    access = await check_project_access(project_id, current_user, write=True)
    await require_trash_manager(access, current_user)
    folder = await ProjectAssetFolder.filter(
        id=folder_id, project_id=project_id, deleted_at__isnull=False
    ).first()
    folder = _folder_or_404(folder)
    await ProjectAssetFolder.filter(id=folder.id).update(
        deleted_at=None, deleted_by_id=None
    )
    folder = await _load_folder(project_id, folder.id)
    await AuditLogService.log(
        user=current_user,
        action="restore_project_folder",
        resource_type="project_folder",
        resource_id=folder.id,
        resource_name=folder.name,
        operation="update",
        status="success",
        request=request,
        metadata={"project_id": str(access.project.id)},
    )
    asset_count = await ProjectAsset.filter(
        project_id=project_id,
        folder_id=folder.id,
        deleted_at__isnull=True,
    ).count()
    return success(
        data=await _serialize_folder(folder, asset_count),
        msg_key="project_folder_restored",
    )


@router.get("/{project_id}/assets", response_model=PageResponse[ProjectAssetOut])
async def list_assets(
    project_id: UUID,
    folder_id: UUID | None = None,
    keyword: str | None = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(DEFAULT_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE),
    current_user: User = Depends(deps.PermissionChecker("project:read")),
) -> Any:
    await check_project_access(project_id, current_user)
    query = ProjectAsset.filter(
        project_id=project_id,
        deleted_at__isnull=True,
        source_document_id__isnull=True,
    )
    if folder_id is None:
        query = query.filter(folder_id__isnull=True)
    else:
        await _load_folder(project_id, folder_id)
        query = query.filter(folder_id=folder_id)
    if keyword:
        query = query.filter(
            Q(asset__original_filename__icontains=keyword)
            | Q(asset__display_filename__icontains=keyword)
        )

    total = await query.count()
    links = (
        await query.prefetch_related("asset", "added_by")
        .order_by("-created_at")
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    return success(
        data=PageData(
            items=[serialize_asset(link) for link in links],
            total=total,
            page=page,
            page_size=page_size,
        )
    )


async def _next_asset_ref(project_id: UUID) -> str:
    for _ in range(10):
        ref = secrets.token_hex(2)
        exists = await AssetScopeRef.filter(
            scope_type=AssetScopeType.PROJECT,
            scope_id=project_id,
            ref=ref,
        ).exists()
        if not exists:
            return ref
    raise BusinessError(code=ResponseCode.INTERNAL_ERROR, msg_key="internal_error")


async def _create_project_asset(
    *,
    project: Project,
    folder_id: UUID | None,
    user: User,
    content: bytes,
    content_type: str,
    filename: str,
    source_document_id: UUID | None = None,
    provenance: dict[str, Any] | None = None,
) -> ProjectAsset:
    _validate_upload_size(content, max_size=MAX_PROJECT_ASSET_SIZE)
    upload_info = await save_generated_upload(
        content=content,
        category="projects",
        content_type=content_type,
        filename=filename,
    )
    asset = await asset_service.register_bytes(
        storage_key=upload_info["storage_key"],
        original_filename=filename or upload_info["filename"],
        content_type=content_type,
        content=content,
        source=AssetSource.UPLOAD,
        team_id=project.team_id,
        created_by_id=user.id,
        provenance={
            "project_id": str(project.id),
            "folder_id": str(folder_id) if folder_id else None,
            "source_document_id": (
                str(source_document_id) if source_document_id else None
            ),
            **(provenance or {}),
        },
    )
    await AssetScopeRef.create(
        scope_type=AssetScopeType.PROJECT,
        scope_id=project.id,
        asset_id=asset.id,
        ref=await _next_asset_ref(project.id),
    )
    link = await ProjectAsset.create(
        project_id=project.id,
        folder_id=folder_id,
        asset_id=asset.id,
        added_by_id=user.id,
        source="document" if source_document_id else "project",
        source_document_id=source_document_id,
    )
    return await (
        ProjectAsset.filter(id=link.id).prefetch_related("asset", "added_by").first()
    )


@router.post("/{project_id}/assets", response_model=Response[ProjectAssetOut])
async def upload_asset(
    *,
    request: Request,
    project_id: UUID,
    file: UploadFile = File(...),
    folder_id: UUID | None = Form(None),
    document_id: UUID | None = Form(None),
    current_user: User = Depends(deps.PermissionChecker("project:update")),
) -> Any:
    access = await check_project_access(project_id, current_user, write=True)
    project = access.project
    if folder_id is not None:
        await _load_folder(project_id, folder_id)
    if document_id is not None:
        document = await ProjectDocument.filter(
            id=document_id,
            project_id=project_id,
            deleted_at__isnull=True,
        ).first()
        if document is None:
            raise BusinessError(
                code=ResponseCode.NOT_FOUND,
                msg_key="document_not_found",
                status_code=404,
            )

    content = await file.read()
    content_type = _validate_allowed_content_type(
        content_type=file.content_type,
        filename=file.filename,
        allowed_types=PROJECT_MEDIA_TYPES,
    )
    link = await _create_project_asset(
        project=project,
        folder_id=folder_id,
        user=current_user,
        content=content,
        content_type=content_type,
        filename=file.filename or "upload",
        source_document_id=document_id,
    )
    asset = link.asset
    await AuditLogService.log(
        user=current_user,
        action="upload_project_asset",
        resource_type="project_asset",
        resource_id=asset.id,
        resource_name=asset.display_filename,
        operation="create",
        status="success",
        request=request,
        metadata={
            "project_id": str(project.id),
            "folder_id": str(folder_id) if folder_id else None,
            "source_document_id": str(document_id) if document_id else None,
            "content_type": content_type,
            "size": asset.size,
        },
    )
    return success(data=serialize_asset(link), msg_key="file_uploaded")


@router.get("/{project_id}/assets/{asset_id}/media-url", response_model=Response[dict])
async def project_asset_media_url(
    project_id: UUID,
    asset_id: UUID,
    current_user: User = Depends(deps.PermissionChecker("project:read")),
) -> Any:
    """Mint a short-lived signed URL for a project asset."""
    await check_project_access(project_id, current_user)
    # Accept either the asset id or the project-asset link id; older blocks
    # stored the link id in `props.assetId`.
    link = (
        await ProjectAsset.filter(project_id=project_id, deleted_at__isnull=True)
        .filter(Q(id=asset_id) | Q(asset_id=asset_id))
        .prefetch_related("asset")
        .first()
    )
    if link is None or link.asset.status != AssetStatus.AVAILABLE:
        raise BusinessError(
            code=ResponseCode.PROJECT_ASSET_NOT_FOUND,
            msg_key="project_asset_not_found",
            status_code=404,
        )
    url, expires_at = sign_media_url(link.asset.storage_key)
    return success(data={"url": url, "expires_at": expires_at})


@router.get("/{project_id}/assets/{asset_id}/usage", response_model=Response[dict])
async def project_asset_usage(
    project_id: UUID,
    asset_id: UUID,
    current_user: User = Depends(deps.PermissionChecker("project:read")),
) -> Any:
    """List documents whose snapshot references this asset."""
    await check_project_access(project_id, current_user)
    link = (
        await ProjectAsset.filter(project_id=project_id)
        .filter(Q(id=asset_id) | Q(asset_id=asset_id))
        .first()
    )
    resolved_asset_ids = {link.asset_id} if link is not None else {asset_id}
    document_ids = await ProjectDocumentMedia.filter(
        project_id=project_id, asset_id__in=resolved_asset_ids
    ).values_list("document_id", flat=True)
    rows = await ProjectDocument.filter(
        id__in=document_ids,
        project_id=project_id,
        deleted_at__isnull=True,
    ).values_list("id", "title")
    return success(
        data={
            "document_count": len(rows),
            "documents": [{"id": str(row[0]), "title": row[1]} for row in rows],
        }
    )


@router.post(
    "/{project_id}/assets/import-url", response_model=Response[ProjectAssetOut]
)
async def import_project_asset_from_url(
    *,
    request: Request,
    project_id: UUID,
    payload: ProjectAssetImportUrl,
    current_user: User = Depends(deps.PermissionChecker("project:update")),
) -> Any:
    """Download an external media URL into a protected project asset."""
    access = await check_project_access(project_id, current_user, write=True)
    project = access.project
    document = await fetch_external_url(payload.url, max_bytes=MAX_PROJECT_ASSET_SIZE)
    content_type = _validate_allowed_content_type(
        content_type=document.content_type,
        filename=document.filename,
        allowed_types=PROJECT_MEDIA_TYPES,
    )
    link = await _create_project_asset(
        project=project,
        folder_id=None,
        user=current_user,
        content=document.content,
        content_type=content_type,
        filename=document.filename,
        provenance={"imported_from": document.final_url},
    )
    asset = link.asset
    await AuditLogService.log(
        user=current_user,
        action="import_project_asset",
        resource_type="project_asset",
        resource_id=asset.id,
        resource_name=asset.display_filename,
        operation="create",
        status="success",
        request=request,
        metadata={
            "project_id": str(project.id),
            "content_type": content_type,
            "size": asset.size,
            "imported_from": document.final_url,
        },
    )
    return success(data=serialize_asset(link), msg_key="file_uploaded")


@router.patch(
    "/{project_id}/assets/{asset_id}",
    response_model=Response[ProjectAssetOut],
)
async def move_asset(
    *,
    request: Request,
    project_id: UUID,
    asset_id: UUID,
    asset_in: ProjectAssetMove,
    current_user: User = Depends(deps.PermissionChecker("project:update")),
) -> Any:
    access = await check_project_access(project_id, current_user, write=True)
    project = access.project
    link = await ProjectAsset.filter(project_id=project_id, id=asset_id).first()
    if link is None:
        raise BusinessError(
            code=ResponseCode.PROJECT_ASSET_NOT_FOUND,
            msg_key="project_asset_not_found",
            status_code=404,
        )
    if asset_in.folder_id is not None:
        await _load_folder(project_id, asset_in.folder_id)
    update_fields: dict[str, Any] = {"folder_id": asset_in.folder_id}
    previous_source_document_id = link.source_document_id
    if previous_source_document_id is not None:
        # An explicit folder move promotes a document-scoped attachment to a
        # project asset so the refreshed tree reflects the chosen folder.
        update_fields["source"] = "project"
        update_fields["source_document_id"] = None
    await ProjectAsset.filter(id=link.id).update(**update_fields)
    link = (
        await ProjectAsset.filter(id=link.id)
        .prefetch_related("asset", "added_by")
        .first()
    )
    metadata: dict[str, Any] = {
        "project_id": str(project.id),
        "folder_id": str(asset_in.folder_id) if asset_in.folder_id else None,
    }
    if previous_source_document_id is not None:
        metadata["previous_source_document_id"] = str(previous_source_document_id)
    await AuditLogService.log(
        user=current_user,
        action="move_project_asset",
        resource_type="project_asset",
        resource_id=link.asset_id,
        resource_name=link.asset.display_filename,
        operation="update",
        status="success",
        request=request,
        metadata=metadata,
    )
    return success(data=serialize_asset(link))


@router.delete("/{project_id}/assets/{asset_id}", response_model=Response[dict])
async def delete_asset(
    *,
    request: Request,
    project_id: UUID,
    asset_id: UUID,
    current_user: User = Depends(deps.PermissionChecker("project:update")),
) -> Any:
    access = await check_project_access(project_id, current_user, write=True)
    project = access.project
    # Accept either the project-asset link id or the underlying asset id;
    # editor media blocks store `asset.asset_id` in `props.assetId` (matching
    # media-url and usage endpoints).
    link = (
        await ProjectAsset.filter(
            project_id=project_id,
            deleted_at__isnull=True,
        )
        .filter(Q(id=asset_id) | Q(asset_id=asset_id))
        .prefetch_related("asset")
        .first()
    )
    if link is None:
        raise BusinessError(
            code=ResponseCode.PROJECT_ASSET_NOT_FOUND,
            msg_key="project_asset_not_found",
            status_code=404,
        )
    if access.effective_role != "owner" and link.added_by_id != current_user.id:
        raise BusinessError(
            code=ResponseCode.PROJECT_ACCESS_DENIED,
            msg_key="project_access_denied",
            status_code=403,
        )

    await ProjectAsset.filter(id=link.id).update(
        deleted_at=now_utc(), deleted_by_id=current_user.id
    )
    await AuditLogService.log(
        user=current_user,
        action="trash_project_asset",
        resource_type="project_asset",
        resource_id=link.asset_id,
        resource_name=link.asset.display_filename,
        operation="delete",
        status="success",
        request=request,
        metadata={"project_id": str(project.id)},
    )
    return success(
        data={"asset_id": str(link.asset_id)}, msg_key="project_asset_deleted"
    )


@router.post(
    "/{project_id}/assets/{asset_id}/restore",
    response_model=Response[ProjectAssetOut],
)
async def restore_asset(
    *,
    request: Request,
    project_id: UUID,
    asset_id: UUID,
    current_user: User = Depends(deps.PermissionChecker("project:update")),
) -> Any:
    access = await check_project_access(project_id, current_user, write=True)
    await require_trash_manager(access, current_user)
    link = await ProjectAsset.filter(
        project_id=project_id,
        id=asset_id,
        deleted_at__isnull=False,
    ).first()
    if link is None:
        raise BusinessError(
            code=ResponseCode.PROJECT_ASSET_NOT_FOUND,
            msg_key="project_asset_not_found",
            status_code=404,
        )
    await ProjectAsset.filter(id=link.id).update(deleted_at=None, deleted_by_id=None)
    link = (
        await ProjectAsset.filter(id=link.id)
        .prefetch_related("asset", "added_by")
        .first()
    )
    await AuditLogService.log(
        user=current_user,
        action="restore_project_asset",
        resource_type="project_asset",
        resource_id=link.asset_id,
        resource_name=link.asset.display_filename,
        operation="update",
        status="success",
        request=request,
        metadata={"project_id": str(access.project.id)},
    )
    return success(data=serialize_asset(link), msg_key="project_asset_restored")


@router.delete("/{project_id}/trash/folders/{folder_id}", response_model=Response[dict])
async def purge_trashed_folder(
    *,
    request: Request,
    project_id: UUID,
    folder_id: UUID,
    current_user: User = Depends(deps.PermissionChecker("project:update")),
) -> Any:
    access = await check_project_access(project_id, current_user, write=True)
    await require_trash_manager(access, current_user)
    folder = await ProjectAssetFolder.filter(
        id=folder_id, project_id=project_id, deleted_at__isnull=False
    ).first()
    folder = _folder_or_404(folder)

    folder_ids = await collect_descendant_folder_ids(project_id, folder.id)
    asset_ids = list(
        await ProjectAsset.filter(
            project_id=project_id, folder_id__in=folder_ids
        ).values_list("asset_id", flat=True)
    )
    document_count = await ProjectDocument.filter(
        project_id=project_id, folder_id__in=folder_ids
    ).count()

    await delete_assets_by_ids(asset_ids)
    await ProjectDocument.filter(
        project_id=project_id, folder_id__in=folder_ids
    ).delete()
    await ProjectAssetFolder.filter(project_id=project_id, id__in=folder_ids).delete()

    await AuditLogService.log(
        user=current_user,
        action="purge_project_folder",
        resource_type="project_folder",
        resource_id=folder.id,
        resource_name=folder.name,
        operation="delete",
        status="success",
        request=request,
        metadata={
            "project_id": str(access.project.id),
            "folder_count": len(folder_ids),
            "asset_count": len(asset_ids),
            "document_count": document_count,
        },
    )
    return success(
        data={
            "folders_deleted": len(folder_ids),
            "assets_deleted": len(asset_ids),
            "documents_deleted": document_count,
        },
        msg_key="project_folder_purged",
    )


@router.delete("/{project_id}/trash/assets/{asset_id}", response_model=Response[dict])
async def purge_trashed_asset(
    *,
    request: Request,
    project_id: UUID,
    asset_id: UUID,
    current_user: User = Depends(deps.PermissionChecker("project:update")),
) -> Any:
    access = await check_project_access(project_id, current_user, write=True)
    await require_trash_manager(access, current_user)
    link = (
        await ProjectAsset.filter(
            project_id=project_id,
            id=asset_id,
            deleted_at__isnull=False,
        )
        .prefetch_related("asset")
        .first()
    )
    if link is None:
        raise BusinessError(
            code=ResponseCode.PROJECT_ASSET_NOT_FOUND,
            msg_key="project_asset_not_found",
            status_code=404,
        )
    filename = link.asset.display_filename
    await delete_assets_by_ids([link.asset_id])
    await AuditLogService.log(
        user=current_user,
        action="purge_project_asset",
        resource_type="project_asset",
        resource_id=link.asset_id,
        resource_name=filename,
        operation="delete",
        status="success",
        request=request,
        metadata={"project_id": str(access.project.id)},
    )
    return success(
        data={"asset_id": str(link.asset_id)},
        msg_key="project_asset_purged",
    )
