"""
Knowledge Base API endpoints.
Provides CRUD operations for knowledge bases and documents.
"""

import logging
import mimetypes
from contextvars import ContextVar
from typing import Any, Optional
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, UploadFile, File, Body, Request
from starlette.responses import Response as StarletteResponse
from tortoise.expressions import F, Q
from tortoise.transactions import in_transaction

from app.api import deps
from app.core.i18n import has_translation, t
from app.models.user import User, Team, TeamMember
from app.models.model import TeamModel, Model
from app.models.feishu_knowledge import FeishuKnowledgeSource
from app.models import (
    SiteSetting,
    KB_DOCUMENT_DEFAULT_MAX_UPLOAD_SIZE_MB,
    KB_DOCUMENT_MIN_MAX_UPLOAD_SIZE_MB,
    KB_DOCUMENT_MAX_MAX_UPLOAD_SIZE_MB,
)
from app.models.knowledge_base import (
    KnowledgeBase,
    KnowledgeBaseShare,
    KnowledgeBaseSharePermission,
    Document,
    DocumentChunk,
    KnowledgeBaseStatus,
    KnowledgeBaseVisibility,
    DocumentStatus,
    DocumentType,
)
from app.models.api_key import APIKey
from app.schemas.knowledge_base import (
    KnowledgeBase as KnowledgeBaseSchema,
    KnowledgeBaseList,
    KnowledgeBaseCreate,
    KnowledgeBaseUpdate,
    KnowledgeBaseStats,
    KnowledgeBaseShareInput,
    KnowledgeBaseShareOut,
    KnowledgeBaseShareListOut,
    EmbeddingModelInfo,
    RerankModelInfo,
    Document as DocumentSchema,
    DocumentList,
    DocumentCreate,
    DocumentUpdate,
    DocumentChunk as ChunkSchema,
    DocumentChunkUpdate,
    ProcessRequest,
    ProcessWithChunksRequest,
    RechunkRequest,
    SearchRequest,
    SearchResponse,
    KnowledgeBaseRetrieveRequest,
    KnowledgeBaseRetrieveResponse,
    SearchBatchRequest,
    SearchBatchResponse,
    ChunkPreviewRequest,
    ChunkPreviewResponse,
    ChunkPreviewItem,
)
from app.schemas.response import (
    Response,
    PageData,
    ResponseCode,
    BusinessError,
    success,
)
from app.services.document_processor import document_processor, sanitize_content
from app.services.kb_image_understanding import (
    KBImageUnderstandingError,
    KBImageValidationError,
)
from app.services.lexical_store import (
    delete_document as delete_lexical_document,
    index_chunk as index_lexical_chunk,
)
from app.services.upload_storage import LocalUploadStorage, get_upload_storage_backend
from app.services.error_messages import is_safe_user_visible_error
from app.services.audit_log import AuditLogService
from app.services.vector_store import VectorStore, DimensionMismatchError

router = APIRouter()
logger = logging.getLogger(__name__)


def _retry_lexical_document(document_id: UUID) -> None:
    try:
        from app.tasks.knowledge_base import index_document_lexically_task

        index_document_lexically_task.apply_async(
            args=(str(document_id),),
            retry=True,
            retry_policy={"max_retries": 3, "interval_start": 1},
        )
    except Exception:
        logger.exception(
            "Failed to dispatch lexical repair for document %s", document_id
        )


async def _dispatch_document_task(
    doc: Document,
    task_func: Any,
    *args: str,
    status: str,
    metadata_updates: dict[str, Any] | None = None,
    task_kwargs: dict[str, Any] | None = None,
) -> str:
    task_id = str(uuid4())
    previous_status = doc.status
    previous_error = doc.error_message
    previous_metadata = dict(doc.metadata or {})
    async with in_transaction() as connection:
        locked_doc = (
            await Document.filter(id=doc.id)
            .using_db(connection)
            .select_for_update()
            .get()
        )
        metadata = dict(locked_doc.metadata or {})
        if metadata_updates:
            metadata.update(metadata_updates)
        task_meta: dict[str, Any] = {
            "task_id": task_id,
            "task_name": task_func.name,
            "task_args": list(args),
        }
        if task_kwargs:
            task_meta["task_kwargs"] = task_kwargs
        metadata.update(task_meta)
        locked_doc.metadata = metadata
        locked_doc.status = status
        locked_doc.error_message = None
        await locked_doc.save(
            using_db=connection,
            update_fields=["metadata", "status", "error_message"],
        )
    doc.metadata = metadata
    doc.status = status
    doc.error_message = None
    try:
        if task_kwargs:
            task_func.apply_async(args=args, kwargs=task_kwargs, task_id=task_id)
        else:
            task_func.apply_async(args=args, task_id=task_id)
    except Exception:
        async with in_transaction() as connection:
            owned_doc = (
                await Document.filter(id=doc.id)
                .using_db(connection)
                .select_for_update()
                .get()
            )
            if (owned_doc.metadata or {}).get("task_id") == task_id:
                owned_doc.metadata = previous_metadata
                owned_doc.status = previous_status
                owned_doc.error_message = previous_error
                await owned_doc.save(
                    using_db=connection,
                    update_fields=["metadata", "status", "error_message"],
                )
                doc.metadata = previous_metadata
                doc.status = previous_status
                doc.error_message = previous_error
        raise
    return task_id


_kb_access_mode: ContextVar[str] = ContextVar("kb_access_mode", default="platform")

BYTES_PER_MB = 1024 * 1024


async def get_kb_document_max_upload_size_mb() -> int:
    value = await SiteSetting.get_value(
        "kb_document_max_upload_size_mb", KB_DOCUMENT_DEFAULT_MAX_UPLOAD_SIZE_MB
    )
    if not isinstance(value, int):
        return KB_DOCUMENT_DEFAULT_MAX_UPLOAD_SIZE_MB
    if value < KB_DOCUMENT_MIN_MAX_UPLOAD_SIZE_MB:
        return KB_DOCUMENT_MIN_MAX_UPLOAD_SIZE_MB
    if value > KB_DOCUMENT_MAX_MAX_UPLOAD_SIZE_MB:
        return KB_DOCUMENT_MAX_MAX_UPLOAD_SIZE_MB
    return value


def serialize_knowledge_base_error(error_message: str | None) -> str | None:
    if not error_message:
        return None

    normalized = error_message.strip()
    if not normalized:
        return None
    if has_translation(normalized):
        return t(normalized)
    if is_safe_user_visible_error(normalized):
        return normalized
    return t("unknown_error")


def serialize_document_error(error_message: str | None) -> str | None:
    return serialize_knowledge_base_error(error_message)


def ensure_document_is_visible(doc: Document) -> None:
    if getattr(doc, "status", None) == "rechunk_staging":
        raise BusinessError(
            code=ResponseCode.DOCUMENT_NOT_FOUND,
            msg_key="document_not_found",
            status_code=404,
        )


def ensure_document_is_locally_managed(doc: Document) -> None:
    ensure_document_is_visible(doc)
    metadata = doc.metadata or {}
    if metadata.get("feishu_source_id") or metadata.get("feishu_read_only"):
        raise BusinessError(
            code=ResponseCode.FORBIDDEN,
            msg_key="feishu_document_source_managed",
            status_code=403,
        )


async def serialize_document(doc: Document) -> dict[str, Any]:
    data = DocumentSchema.model_validate(doc).model_dump()
    data["error_message"] = serialize_document_error(doc.error_message)
    return data


def serialize_chunk_error(error_message: str | None) -> str | None:
    return serialize_knowledge_base_error(error_message)


async def serialize_chunk(chunk: DocumentChunk) -> dict[str, Any]:
    data = ChunkSchema.model_validate(chunk).model_dump()
    data["error_message"] = serialize_chunk_error(chunk.error_message)
    return data


# ============ Helper Functions ============


def _has_permission(user: User, permission: str) -> bool:
    if user.is_superuser:
        return True
    return any(
        perm.code in (permission, "*")
        for role in getattr(user, "roles", [])
        for perm in getattr(role, "permissions", [])
    )


async def require_kb_permission(request: Request, current_user: User) -> User:
    mode = "admin" if request.url.path.startswith("/api/v1/admin/") else "platform"
    _kb_access_mode.set(mode)
    return current_user


def _require_kb_action(user: User, action: str) -> None:
    mode = _kb_access_mode.get()
    permission = f"admin:knowledge-base:{action}" if mode == "admin" else f"kb:{action}"
    if not _has_permission(user, permission):
        raise BusinessError(
            code=ResponseCode.PERMISSION_DENIED,
            msg_key="operation_not_permitted",
            status_code=403,
            permission=permission,
        )


async def require_kb_read(
    request: Request,
    current_user: User = Depends(deps.get_current_active_user),
) -> User:
    user = await require_kb_permission(request, current_user)
    if _kb_access_mode.get() == "admin":
        _require_kb_action(user, "read")
    return user


async def require_kb_test(
    request: Request,
    current_user: User = Depends(deps.get_current_active_user),
) -> User:
    user = await require_kb_permission(request, current_user)
    _require_kb_action(user, "test")
    return user


async def require_kb_create(
    request: Request,
    current_user: User = Depends(deps.get_current_active_user),
) -> User:
    user = await require_kb_permission(request, current_user)
    if _kb_access_mode.get() == "admin":
        _require_kb_action(user, "create")
    return user


async def require_kb_update(
    request: Request,
    current_user: User = Depends(deps.get_current_active_user),
) -> User:
    user = await require_kb_permission(request, current_user)
    if _kb_access_mode.get() == "admin":
        _require_kb_action(user, "update")
    return user


async def require_kb_delete(
    request: Request,
    current_user: User = Depends(deps.get_current_active_user),
) -> User:
    user = await require_kb_permission(request, current_user)
    if _kb_access_mode.get() == "admin":
        _require_kb_action(user, "delete")
    return user


async def check_team_access(
    team_id: UUID, user: User, require_admin: bool = False
) -> Team:
    """
    Check if user has access to the team.
    Returns the team if access is granted.
    """
    if _kb_access_mode.get() == "admin":
        team = await Team.filter(id=team_id).first()
        if not team:
            raise BusinessError(
                code=ResponseCode.TEAM_NOT_FOUND,
                msg_key="team_not_found",
                status_code=404,
            )
        return team

    from app.api.team_access import check_team_access as shared_check_team_access

    return await shared_check_team_access(team_id, user, require_admin=require_admin)


async def get_embedding_model_info(model_id: UUID | None) -> EmbeddingModelInfo | None:
    """获取嵌入模型简要信息"""
    if not model_id:
        return None
    model = await Model.filter(id=model_id).first()
    if not model:
        return None
    return EmbeddingModelInfo(
        id=model.id,
        name=model.name,
        provider=model.provider,
        provider_display_name=getattr(model, "provider_display_name", None),
        model_id=model.model_id,
    )


async def get_rerank_model_info(model_id: UUID | None) -> RerankModelInfo | None:
    """获取重排序模型简要信息"""
    if not model_id:
        return None
    model = await Model.filter(id=model_id).first()
    if not model:
        return None
    return RerankModelInfo(
        id=model.id,
        name=model.name,
        provider=model.provider,
        provider_display_name=getattr(model, "provider_display_name", None),
        model_id=model.model_id,
    )


def _build_model_info(model: Model | None) -> dict | None:
    """构建模型简要信息"""
    if not model:
        return None
    return {
        "id": model.id,
        "name": model.name,
        "provider": model.provider,
        "provider_display_name": getattr(model, "provider_display_name", None),
        "model_id": model.model_id,
    }


async def kb_with_model_info(
    kb: KnowledgeBase,
    current_team_id: UUID | None = None,
    current_user: User | None = None,
) -> dict:
    embedding_model = await get_embedding_model_info(
        getattr(kb, "embedding_model_id", None)
    )
    rerank_model = await get_rerank_model_info(getattr(kb, "rerank_model_id", None))
    kb_data = KnowledgeBaseSchema.model_validate(kb).model_dump()
    kb_data["embedding_model"] = embedding_model
    kb_data["rerank_model"] = rerank_model

    kb_id = getattr(kb, "id", None)
    kb_team_id = getattr(kb, "team_id", None) or (
        kb.team.id
        if hasattr(kb, "team") and kb.team and hasattr(kb.team, "id")
        else None
    )
    owner_name = (
        kb.team.name
        if hasattr(kb, "team") and kb.team and hasattr(kb.team, "name")
        else None
    )
    share = None
    count = 0
    user_team_ids: list[UUID] = []
    if not current_team_id and current_user and not current_user.is_superuser:
        try:
            user_team_ids = await TeamMember.filter(user=current_user).values_list(
                "team_id", flat=True
            )
        except Exception as e:
            logger.warning(f"Failed to load user team memberships for KB info: {e}")

    is_shared = False
    if current_team_id and kb_team_id and kb_team_id != current_team_id:
        is_shared = True
    elif not current_team_id and user_team_ids and kb_team_id:
        if kb_team_id not in user_team_ids:
            is_shared = True

    try:
        if is_shared:
            if current_team_id:
                share = await KnowledgeBaseShare.filter(
                    knowledge_base_id=kb_id, shared_with_team_id=current_team_id
                ).first()
            elif user_team_ids:
                share = await KnowledgeBaseShare.filter(
                    knowledge_base_id=kb_id, shared_with_team_id__in=user_team_ids
                ).first()
        else:
            count = await KnowledgeBaseShare.filter(knowledge_base_id=kb_id).count()
    except Exception as e:
        logger.warning(f"Failed to load knowledge base share metadata: {e}")
        count = 0

    kb_data["is_owned"] = not is_shared
    kb_data["owner_team_id"] = kb_team_id
    kb_data["owner_team_name"] = owner_name
    kb_data["shared_with_count"] = count if not is_shared else 0
    kb_data["share_permission"] = (
        KnowledgeBaseSharePermission(share.permission)
        if share and hasattr(share, "permission")
        else (KnowledgeBaseSharePermission.READ_ONLY if is_shared else None)
    )

    return kb_data


async def ensure_team_authorized_model(
    team_id: UUID, model_id: UUID | None, model_type: str
) -> Model | None:
    """检查团队是否已授权指定类型的模型。"""
    if not model_id:
        return None

    model = await Model.filter(id=model_id).first()
    if not model:
        raise BusinessError(
            code=ResponseCode.MODEL_NOT_FOUND,
            msg_key="model_not_found",
            status_code=404,
        )

    if model.model_type != model_type:
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="model_type_mismatch",
            model_name=model.name,
            model_type=model_type,
        )

    team_model = await TeamModel.filter(
        team_id=team_id,
        model_id=model_id,
        is_enabled=True,
    ).first()
    if not team_model:
        raise BusinessError(
            code=ResponseCode.MODEL_NOT_AUTHORIZED,
            msg_key="model_not_authorized",
        )

    return model


async def kb_read_visibility_filter(user: User, team_id: UUID | None = None) -> Q:
    """Build the queryset filter matching check_kb_access read rules."""
    if user.is_superuser or _kb_access_mode.get() == "admin":
        if team_id:
            return Q(team_id=team_id)
        return Q()

    if team_id:
        memberships = [team_id]
    else:
        memberships = await TeamMember.filter(user=user).values_list(
            "team_id", flat=True
        )

    user_id = getattr(user, "id", None)
    team_or_public = Q(
        team_id__in=memberships,
        visibility__in=[
            KnowledgeBaseVisibility.TEAM.value,
            KnowledgeBaseVisibility.PUBLIC.value,
        ],
    )
    private_owner = (
        Q(
            team_id__in=memberships if team_id else memberships,
            created_by_id=user_id,
            visibility=KnowledgeBaseVisibility.PRIVATE.value,
        )
        if user_id
        else Q(pk__in=[])
    )
    legacy_no_creator_private = Q(
        team_id__in=memberships,
        created_by_id__isnull=True,
        visibility=KnowledgeBaseVisibility.PRIVATE.value,
    )
    return team_or_public | private_owner | legacy_no_creator_private


async def check_kb_access(
    kb_id: UUID,
    user: User,
    require_write: bool = False,
    allow_owner_write: bool = True,
) -> KnowledgeBase:
    """
    Check if user has access to the knowledge base.
    Returns the knowledge base if access is granted.
    """
    kb = (
        await KnowledgeBase.filter(id=kb_id)
        .prefetch_related("team", "created_by")
        .first()
    )
    if not kb:
        raise BusinessError(
            code=ResponseCode.KB_NOT_FOUND,
            msg_key="kb_not_found",
            status_code=404,
        )

    if user.is_superuser or _kb_access_mode.get() == "admin":
        return kb

    is_owner = kb.created_by and kb.created_by.id == user.id
    kb_team_id = getattr(kb, "team_id", None) or (
        kb.team.id if hasattr(kb, "team") and kb.team else None
    )
    # Handle PRIVATE visibility
    kb_visibility = getattr(kb, "visibility", KnowledgeBaseVisibility.TEAM.value)
    if kb_visibility == KnowledgeBaseVisibility.PRIVATE.value:
        if is_owner:
            if require_write and not allow_owner_write:
                await check_team_access(kb_team_id, user, require_admin=True)
            return kb
        if not kb.created_by:
            await check_team_access(kb_team_id, user)
            if require_write and (not allow_owner_write or not is_owner):
                await check_team_access(kb_team_id, user, require_admin=True)
            return kb
        raise BusinessError(
            code=ResponseCode.KB_ACCESS_DENIED,
            msg_key="kb_access_denied",
            status_code=403,
        )

    try:
        await check_team_access(kb_team_id, user)
    except BusinessError:
        if not require_write:
            user_team_ids = await TeamMember.filter(user=user).values_list(
                "team_id", flat=True
            )
            has_share = await KnowledgeBaseShare.filter(
                knowledge_base_id=kb.id,
                shared_with_team_id__in=user_team_ids,
            ).exists()
            if has_share:
                return kb
        raise

    if require_write and (not allow_owner_write or not is_owner):
        await check_team_access(kb_team_id, user, require_admin=True)
    return kb


# ============ Knowledge Base CRUD ============


@router.get("", response_model=Response[PageData[KnowledgeBaseList]])
async def list_knowledge_bases(
    team_id: UUID | None = None,
    search: str | None = None,
    status: list[str] | None = None,
    own_only: bool = False,
    include_shared: bool = True,
    page: int = 1,
    page_size: int = 20,
    current_user: User = Depends(require_kb_read),
) -> Any:
    """
    List knowledge bases.
    If team_id is provided, list KBs for that team (requires team membership).
    Otherwise, list all KBs the user has access to.
    """
    query = KnowledgeBase.all()

    if team_id:
        # Check team access
        await check_team_access(team_id, current_user)
        vis_filter = await kb_read_visibility_filter(current_user, team_id=team_id)
        if not include_shared or own_only:
            query = query.filter(vis_filter)
        else:
            shared_kb_ids = await KnowledgeBaseShare.filter(
                shared_with_team_id=team_id,
                knowledge_base__visibility__in=[
                    KnowledgeBaseVisibility.TEAM.value,
                    KnowledgeBaseVisibility.PUBLIC.value,
                ],
            ).values_list("knowledge_base_id", flat=True)
            query = query.filter(vis_filter | Q(id__in=shared_kb_ids))
    elif not current_user.is_superuser and _kb_access_mode.get() != "admin":
        memberships = await TeamMember.filter(user=current_user).values_list(
            "team_id", flat=True
        )
        vis_filter = await kb_read_visibility_filter(current_user)
        if not include_shared or own_only:
            query = query.filter(vis_filter)
        else:
            shared_kb_ids = await KnowledgeBaseShare.filter(
                shared_with_team_id__in=memberships,
                knowledge_base__visibility__in=[
                    KnowledgeBaseVisibility.TEAM.value,
                    KnowledgeBaseVisibility.PUBLIC.value,
                ],
            ).values_list("knowledge_base_id", flat=True)
            query = query.filter(vis_filter | Q(id__in=shared_kb_ids))
    if own_only and not current_user.is_superuser:
        query = query.filter(created_by=current_user)
    if search:
        query = query.filter(
            Q(name__icontains=search) | Q(description__icontains=search)
        )

    if status:
        query = query.filter(status__in=status)

    total = await query.count()
    skip = (page - 1) * page_size
    kbs = (
        await query.prefetch_related("team", "created_by").offset(skip).limit(page_size)
    )

    # 为每个知识库添加模型信息
    model_ids: list[UUID] = []
    for kb in kbs:
        if kb.embedding_model_id:
            model_ids.append(kb.embedding_model_id)
        if kb.rerank_model_id:
            model_ids.append(kb.rerank_model_id)
    models = await Model.filter(id__in=model_ids).all()
    model_map = {model.id: model for model in models}

    # Batch query shares for listed KBs
    kb_ids = [getattr(kb, "id", None) for kb in kbs if getattr(kb, "id", None)]
    share_counts: dict[UUID, int] = {}
    team_shares_map: dict[UUID, Any] = {}
    user_shares_map: dict[UUID, Any] = {}
    caller_memberships: list[UUID] = []
    if (
        not team_id
        and not current_user.is_superuser
        and _kb_access_mode.get() != "admin"
    ):
        try:
            caller_memberships = await TeamMember.filter(user=current_user).values_list(
                "team_id", flat=True
            )
        except Exception:
            caller_memberships = []

    try:
        all_shares = await KnowledgeBaseShare.filter(knowledge_base_id__in=kb_ids).all()
        for s in all_shares:
            s_kbid = getattr(s, "knowledge_base_id", None)
            share_counts[s_kbid] = share_counts.get(s_kbid, 0) + 1
            shared_team = getattr(s, "shared_with_team_id", None)
            if team_id and shared_team == team_id:
                team_shares_map[s_kbid] = s
            elif (
                not team_id and caller_memberships and shared_team in caller_memberships
            ):
                if s_kbid not in user_shares_map:
                    user_shares_map[s_kbid] = s
    except Exception:
        pass
    kb_list = []
    for kb in kbs:
        kb_data = KnowledgeBaseList.model_validate(kb).model_dump()
        kb_data["embedding_model"] = _build_model_info(
            model_map.get(getattr(kb, "embedding_model_id", None))
            if getattr(kb, "embedding_model_id", None)
            else None
        )
        kb_data["rerank_model"] = _build_model_info(
            model_map.get(getattr(kb, "rerank_model_id", None))
            if getattr(kb, "rerank_model_id", None)
            else None
        )

        kb_id = getattr(kb, "id", None)
        kb_team_id = getattr(kb, "team_id", None) or (
            kb.team.id
            if hasattr(kb, "team") and kb.team and hasattr(kb.team, "id")
            else None
        )
        owner_name = (
            kb.team.name
            if hasattr(kb, "team") and kb.team and hasattr(kb.team, "name")
            else None
        )
        is_shared_item = False
        share = None
        if team_id and kb_team_id and kb_team_id != team_id:
            is_shared_item = True
            share = team_shares_map.get(kb_id) if kb_id else None
        elif (
            not team_id
            and caller_memberships
            and kb_team_id
            and kb_team_id not in caller_memberships
        ):
            is_shared_item = True
            share = user_shares_map.get(kb_id) if kb_id else None

        if is_shared_item:
            kb_data["is_owned"] = False
            kb_data["owner_team_id"] = kb_team_id
            kb_data["owner_team_name"] = owner_name
            kb_data["share_permission"] = (
                KnowledgeBaseSharePermission(share.permission)
                if share and hasattr(share, "permission")
                else KnowledgeBaseSharePermission.READ_ONLY
            )
        else:
            kb_data["is_owned"] = True
            kb_data["owner_team_id"] = kb_team_id
            kb_data["owner_team_name"] = owner_name
            kb_data["share_permission"] = None
        kb_data["shared_with_count"] = (
            share_counts.get(kb_id, 0) if kb_id and kb_data["is_owned"] else 0
        )
        kb_list.append(kb_data)
    return success(
        data={
            "items": kb_list,
            "total": total,
            "page": page,
            "page_size": page_size,
        }
    )


@router.post("", response_model=Response[KnowledgeBaseSchema])
async def create_knowledge_base(
    *,
    kb_in: KnowledgeBaseCreate,
    request: Request,
    current_user: User = Depends(require_kb_create),
) -> Any:
    """
    Create a new knowledge base.
    Requires membership in the target team.
    """
    # Check team access
    team = await check_team_access(kb_in.team_id, current_user)

    # Check if name already exists in team
    existing = await KnowledgeBase.filter(
        team_id=kb_in.team_id, name=kb_in.name
    ).first()
    if existing:
        raise BusinessError(
            code=ResponseCode.KB_NAME_EXISTS,
            msg_key="kb_name_exists",
        )

    await ensure_team_authorized_model(
        kb_in.team_id, kb_in.embedding_model_id, "embedding"
    )
    await ensure_team_authorized_model(kb_in.team_id, kb_in.rerank_model_id, "rerank")

    # Create knowledge base
    kb = await KnowledgeBase.create(
        name=kb_in.name,
        description=kb_in.description,
        icon=kb_in.icon,
        team=team,
        created_by=current_user,
        embedding_model_id=kb_in.embedding_model_id,
        rerank_model_id=kb_in.rerank_model_id,
        settings=kb_in.settings.model_dump() if kb_in.settings else None,
        visibility=(
            getattr(kb_in, "visibility", None).value
            if hasattr(getattr(kb_in, "visibility", None), "value")
            else (
                getattr(kb_in, "visibility", None)
                or KnowledgeBaseVisibility.PRIVATE.value
            )
        ),
    )

    # Reload with relations
    kb = await KnowledgeBase.get(id=kb.id).prefetch_related("team", "created_by")

    # 记录审计日志
    await AuditLogService.log(
        user=current_user,
        action="create_knowledge_base",
        resource_type="knowledge_base",
        resource_id=kb.id,
        resource_name=kb.name,
        operation="create",
        status="success",
        request=request,
        changes={"after": AuditLogService.snapshot(kb, "knowledge_base")},
    )

    kb_data = await kb_with_model_info(kb)
    return success(data=kb_data, msg_key="kb_created")


@router.get("/{kb_id}", response_model=Response[KnowledgeBaseSchema])
async def get_knowledge_base(
    kb_id: UUID,
    team_id: UUID | None = None,
    current_user: User = Depends(require_kb_read),
) -> Any:
    """
    Get knowledge base by ID.
    """
    kb = await check_kb_access(kb_id, current_user)
    kb_data = await kb_with_model_info(
        kb, current_team_id=team_id, current_user=current_user
    )
    return success(data=kb_data)


@router.put("/{kb_id}", response_model=Response[KnowledgeBaseSchema])
async def update_knowledge_base(
    *,
    kb_id: UUID,
    kb_in: KnowledgeBaseUpdate,
    request: Request,
    current_user: User = Depends(require_kb_update),
) -> Any:
    """
    Update knowledge base.
    Requires admin permission in the team.
    """
    kb = await check_kb_access(kb_id, current_user, require_write=True)
    audit_before = AuditLogService.snapshot(kb, "knowledge_base")

    # Update fields
    if kb_in.name is not None:
        # Check name uniqueness
        existing = (
            await KnowledgeBase.filter(team_id=kb.team.id, name=kb_in.name)
            .exclude(id=kb_id)
            .first()
        )
        if existing:
            raise BusinessError(
                code=ResponseCode.KB_NAME_EXISTS,
                msg_key="kb_name_exists",
            )
        kb.name = kb_in.name

    if kb_in.description is not None:
        kb.description = kb_in.description
    if kb_in.icon is not None:
        kb.icon = kb_in.icon
    fields_set = kb_in.model_fields_set

    # embedding_model_id 创建后不允许修改，已有文档的向量与模型绑定
    if (
        "embedding_model_id" in fields_set
        and kb_in.embedding_model_id != kb.embedding_model_id
    ):
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="embedding_model_locked_after_kb_creation",
        )
    if "rerank_model_id" in fields_set:
        if kb_in.rerank_model_id is not None:
            await ensure_team_authorized_model(
                kb.team.id, kb_in.rerank_model_id, "rerank"
            )
        kb.rerank_model_id = kb_in.rerank_model_id
    if kb_in.settings is not None:
        kb.settings = kb_in.settings.model_dump()
    if kb_in.status is not None and kb_in.status in [
        KnowledgeBaseStatus.ACTIVE.value,
        KnowledgeBaseStatus.ARCHIVED.value,
    ]:
        kb.status = kb_in.status
    if getattr(kb_in, "visibility", None) is not None:
        kb.visibility = (
            kb_in.visibility.value
            if hasattr(kb_in.visibility, "value")
            else kb_in.visibility
        )
    await kb.save()

    # Reload with relations
    kb = await KnowledgeBase.get(id=kb_id).prefetch_related("team", "created_by")

    # 记录审计日志
    await AuditLogService.log(
        user=current_user,
        action="update_knowledge_base",
        resource_type="knowledge_base",
        resource_id=kb.id,
        resource_name=kb.name,
        operation="update",
        status="success",
        request=request,
        changes=AuditLogService.build_changes(
            audit_before, AuditLogService.snapshot(kb, "knowledge_base")
        ),
    )

    kb_data = await kb_with_model_info(kb)
    return success(data=kb_data, msg_key="kb_updated")


@router.delete("/{kb_id}", response_model=Response[dict])
async def delete_knowledge_base(
    kb_id: UUID,
    request: Request,
    current_user: User = Depends(require_kb_delete),
) -> Any:
    """
    Delete knowledge base and all its documents.
    Requires admin permission in the team.
    """
    kb = await check_kb_access(
        kb_id, current_user, require_write=True, allow_owner_write=False
    )
    if await FeishuKnowledgeSource.filter(knowledge_base_id=kb.id).exists():
        raise BusinessError(
            code=ResponseCode.BAD_REQUEST,
            msg_key="feishu_kb_has_sync_sources",
        )
    kb_name = kb.name
    audit_before = AuditLogService.snapshot(kb, "knowledge_base")

    from app.services.wechat_cleanup import delete_collection_originals
    from app.models.wechat_knowledge import WeChatKnowledgeItem

    collected_ids = (
        await WeChatKnowledgeItem.filter(receipt__knowledge_base_id=kb.id)
        .exclude(document_id=None)
        .values_list("document_id", flat=True)
    )
    if collected_ids:
        for collected in await Document.filter(
            id__in=collected_ids, knowledge_base_id=kb.id
        ):
            await delete_collection_originals(collected)
            if collected.file_path:
                await document_processor.delete_file(collected.file_path)

    # Purge external indexes and stored files before the relational cascade.
    documents = await Document.filter(knowledge_base_id=kb.id).all()
    vector_store = VectorStore()
    try:
        await vector_store.delete_kb_vectors(kb.id)
    except Exception:
        logger.exception("Failed to delete Qdrant vectors for knowledge base %s", kb.id)
    for document in documents:
        try:
            await delete_lexical_document(document.id, kb.team_id)
        except Exception:
            logger.exception(
                "Failed to delete lexical rows for document %s", document.id
            )
        try:
            await document_processor.delete_media_assets(kb.id, document.id)
            pointer = (document.metadata or {}).get("media_storage_document_id")
            if pointer:
                try:
                    pointer_id = UUID(str(pointer))
                except (ValueError, TypeError):
                    pointer_id = None
                if pointer_id and pointer_id != document.id:
                    await document_processor.delete_media_assets(kb.id, pointer_id)
            if document.file_path:
                await document_processor.delete_file(document.file_path)
        except Exception:
            logger.exception(
                "Failed to delete stored files for document %s", document.id
            )

    # Delete all documents and chunks (cascades)
    await kb.delete()

    # 记录审计日志
    await AuditLogService.log(
        user=current_user,
        action="delete_knowledge_base",
        resource_type="knowledge_base",
        resource_id=kb_id,
        resource_name=kb_name,
        operation="delete",
        status="success",
        request=request,
        changes={"before": audit_before},
    )

    return success(data={"id": str(kb_id)}, msg_key="kb_deleted")


@router.get("/{kb_id}/stats", response_model=Response[KnowledgeBaseStats])
async def get_knowledge_base_stats(
    kb_id: UUID,
    current_user: User = Depends(require_kb_read),
) -> Any:
    """
    Get knowledge base statistics.
    Returns actual counts from database, not cached values.
    """
    kb = await check_kb_access(kb_id, current_user)

    # Get document counts by status
    docs = (
        await Document.filter(knowledge_base_id=kb_id)
        .exclude(status="rechunk_staging")
        .all()
    )
    by_status: dict[str, int] = {}
    by_type: dict[str, int] = {}
    for doc in docs:
        by_status[doc.status] = by_status.get(doc.status, 0) + 1
        by_type[doc.doc_type] = by_type.get(doc.doc_type, 0) + 1

    # Use actual document count instead of cached value
    actual_doc_count = len(docs)

    # Calculate actual chunks and tokens from completed documents
    total_chunks = sum(doc.chunk_count for doc in docs)
    total_tokens = sum(doc.token_count for doc in docs)

    # Sync cached values if they differ
    if (
        kb.document_count != actual_doc_count
        or kb.total_chunks != total_chunks
        or kb.total_tokens != total_tokens
    ):
        kb.document_count = actual_doc_count
        kb.total_chunks = total_chunks
        kb.total_tokens = total_tokens
        await kb.save()

    # Get embedding statistics
    vector_store = VectorStore()
    embedding_stats = await vector_store.get_embedding_stats(kb_id)

    return success(
        data={
            "id": kb.id,
            "name": kb.name,
            "document_count": actual_doc_count,
            "total_chunks": total_chunks,
            "total_tokens": total_tokens,
            "documents_by_status": by_status,
            "documents_by_type": by_type,
            "embedding_dimension": kb.embedding_dimension,
            "embedding_stats": embedding_stats,
        }
    )


# ============ Document CRUD ============


@router.get("/{kb_id}/documents", response_model=Response[PageData[DocumentList]])
async def list_documents(
    kb_id: UUID,
    search: str | None = None,
    status: list[str] | None = None,
    doc_type: list[str] | None = None,
    page: int = 1,
    page_size: int = 20,
    current_user: User = Depends(require_kb_read),
) -> Any:
    """
    List documents in a knowledge base.
    """
    await check_kb_access(kb_id, current_user)

    query = Document.filter(knowledge_base_id=kb_id).exclude(status="rechunk_staging")
    if search:
        query = query.filter(name__icontains=search)
    if status:
        query = query.filter(status__in=status)
    if doc_type:
        query = query.filter(doc_type__in=doc_type)

    total = await query.count()
    skip = (page - 1) * page_size
    docs = await query.prefetch_related("uploaded_by").offset(skip).limit(page_size)
    serialized_docs = [await serialize_document(doc) for doc in docs]

    return success(
        data={
            "items": serialized_docs,
            "total": total,
            "page": page,
            "page_size": page_size,
        }
    )


@router.post("/{kb_id}/documents/upload", response_model=Response[DocumentSchema])
async def upload_document(
    kb_id: UUID,
    request: Request,
    file: UploadFile = File(...),
    current_user: User = Depends(require_kb_update),
) -> Any:
    """
    Upload a document to the knowledge base.
    Supported formats: PDF, DOC, DOCX, TXT, MD, Markdown, HTML, HTM, CSV, XLS, XLSX, JSON, PPTX.

    The document will be created with 'pending' status.
    Use the /process endpoint to start processing after configuring chunk settings.
    """
    kb = await check_kb_access(kb_id, current_user, require_write=True)

    # Validate file type
    if not file.filename:
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="file_name_required",
        )

    # Determine document type
    doc_type = document_processor.get_document_type(file.filename, file.content_type)
    if not doc_type:
        raise BusinessError(
            code=ResponseCode.INVALID_DOCUMENT_TYPE,
            msg_key="invalid_document_type",
        )

    # Read at most one byte beyond the configured limit.
    max_upload_size_mb = await get_kb_document_max_upload_size_mb()
    max_upload_size_bytes = max_upload_size_mb * BYTES_PER_MB
    content = await file.read(max_upload_size_bytes + 1)
    file_size = len(content)
    if file_size > max_upload_size_bytes:
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="file_too_large",
        )

    # Save file to storage
    file_path = document_processor.get_storage_path(kb_id, file.filename)
    await document_processor.save_file(content, file_path)

    # Create document record (status: pending, not auto-processing)
    doc = await Document.create(
        knowledge_base=kb,
        name=file.filename,
        doc_type=doc_type,
        file_path=file_path,
        file_size=file_size,
        status=DocumentStatus.PENDING.value,
        uploaded_by=current_user,
    )

    # Update KB document count
    kb.document_count += 1
    await kb.save()

    # Reload with relations
    doc = await Document.get(id=doc.id).prefetch_related("uploaded_by")

    # 记录审计日志
    await AuditLogService.log(
        user=current_user,
        action="upload_document",
        resource_type="document",
        resource_id=doc.id,
        resource_name=doc.name,
        operation="create",
        status="success",
        request=request,
        metadata={"kb_id": str(kb_id), "kb_name": kb.name, "doc_type": doc_type},
        changes={"after": AuditLogService.snapshot(doc, "document")},
    )

    return success(data=await serialize_document(doc), msg_key="document_uploaded")


@router.post("/{kb_id}/documents/url", response_model=Response[DocumentSchema])
async def add_url_document(
    kb_id: UUID,
    doc_in: DocumentCreate,
    request: Request,
    current_user: User = Depends(require_kb_update),
) -> Any:
    """
    Add a URL-based document to the knowledge base.
    The content will be fetched and processed asynchronously.
    """
    kb = await check_kb_access(kb_id, current_user, require_write=True)

    if not doc_in.source_url:
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="source_url_required",
        )

    # Validate destination URL against SSRF (private IPs, loopback, metadata services)
    import asyncio
    from app.core.network_security import (
        get_ssrf_allowed_targets,
        validate_external_http_url,
    )

    allowlist = await get_ssrf_allowed_targets()
    validated_url = await asyncio.to_thread(
        validate_external_http_url, doc_in.source_url, allowlist=allowlist
    )
    # Create document record
    doc = await Document.create(
        knowledge_base=kb,
        name=doc_in.name,
        doc_type=DocumentType.URL.value,
        source_url=str(validated_url),
        status=DocumentStatus.PENDING.value,
        uploaded_by=current_user,
    )

    # Update KB document count
    kb.document_count += 1
    await kb.save()

    # NOTE: Do NOT auto-trigger processing task for URL documents.
    # The user will be redirected to the preview editor to configure
    # chunking settings before manually triggering processing.

    # Reload with relations
    doc = await Document.get(id=doc.id).prefetch_related("uploaded_by")

    # 记录审计日志
    await AuditLogService.log(
        user=current_user,
        action="add_url_document",
        resource_type="document",
        resource_id=doc.id,
        resource_name=doc.name,
        operation="create",
        status="success",
        request=request,
        metadata={
            "kb_id": str(kb_id),
            "kb_name": kb.name,
            "source_url": str(validated_url),
        },
        changes={"after": AuditLogService.snapshot(doc, "document")},
    )

    return success(data=await serialize_document(doc), msg_key="document_created")


@router.get("/{kb_id}/documents/{doc_id}", response_model=Response[DocumentSchema])
async def get_document(
    kb_id: UUID,
    doc_id: UUID,
    current_user: User = Depends(require_kb_read),
) -> Any:
    """
    Get document details.
    """
    await check_kb_access(kb_id, current_user)

    doc = (
        await Document.filter(id=doc_id, knowledge_base_id=kb_id)
        .prefetch_related("uploaded_by")
        .first()
    )
    if not doc:
        raise BusinessError(
            code=ResponseCode.DOCUMENT_NOT_FOUND,
            msg_key="document_not_found",
            status_code=404,
        )
    ensure_document_is_visible(doc)

    return success(data=await serialize_document(doc))


@router.put("/{kb_id}/documents/{doc_id}", response_model=Response[DocumentSchema])
async def update_document(
    *,
    kb_id: UUID,
    doc_id: UUID,
    doc_in: DocumentUpdate,
    request: Request,
    current_user: User = Depends(require_kb_update),
) -> Any:
    """
    Update document name.
    """
    await check_kb_access(kb_id, current_user, require_write=True)

    doc = await Document.filter(id=doc_id, knowledge_base_id=kb_id).first()
    if not doc:
        raise BusinessError(
            code=ResponseCode.DOCUMENT_NOT_FOUND,
            msg_key="document_not_found",
            status_code=404,
        )
    ensure_document_is_locally_managed(doc)

    audit_before = AuditLogService.snapshot(doc, "document")

    if doc_in.name is not None:
        doc.name = doc_in.name
        await doc.save()

    await AuditLogService.log(
        user=current_user,
        action="update_document",
        resource_type="document",
        resource_id=doc_id,
        resource_name=doc.name,
        operation="update",
        status="success",
        request=request,
        changes=AuditLogService.build_changes(
            audit_before, AuditLogService.snapshot(doc, "document")
        ),
        metadata={"knowledge_base_id": str(kb_id)},
    )

    doc = await Document.get(id=doc_id).prefetch_related("uploaded_by")
    return success(data=await serialize_document(doc), msg_key="document_updated")


@router.delete("/{kb_id}/documents/{doc_id}", response_model=Response[dict])
async def delete_document(
    kb_id: UUID,
    doc_id: UUID,
    request: Request,
    current_user: User = Depends(require_kb_delete),
) -> Any:
    """
    Delete a document and all its chunks.
    Also cancels any pending/running Celery tasks.
    """
    kb = await check_kb_access(kb_id, current_user, require_write=True)

    doc = await Document.filter(id=doc_id, knowledge_base_id=kb_id).first()
    if not doc:
        raise BusinessError(
            code=ResponseCode.DOCUMENT_NOT_FOUND,
            msg_key="document_not_found",
            status_code=404,
        )
    ensure_document_is_locally_managed(doc)

    doc_name = doc.name
    audit_before = AuditLogService.snapshot(doc, "document")

    # Cancel Celery task if document is pending or processing
    if doc.status in [DocumentStatus.PENDING.value, DocumentStatus.PROCESSING.value]:
        task_id = (doc.metadata or {}).get("task_id")
        if task_id:
            try:
                from app.core.celery import celery_app

                celery_app.control.revoke(task_id, terminate=True)
                logger.info(f"Revoked Celery task {task_id} for document {doc_id}")
            except Exception as e:
                logger.warning(f"Failed to revoke Celery task {task_id}: {e}")

    # Delete vectors
    vector_store = VectorStore()
    await vector_store.delete_document_vectors(doc_id)

    # Delete extracted media assets if exists
    await document_processor.delete_media_assets(kb.id, doc.id)
    media_pointer = (doc.metadata or {}).get("media_storage_document_id")
    if media_pointer:
        try:
            pointer_id = UUID(str(media_pointer))
        except (ValueError, TypeError):
            pointer_id = None
        if pointer_id and pointer_id != doc.id:
            await document_processor.delete_media_assets(kb.id, pointer_id)

    # Delete file if exists
    if doc.file_path:
        await document_processor.delete_file(doc.file_path)

    if (doc.metadata or {}).get("source") == "wechat":
        from app.services.wechat_cleanup import delete_collection_originals

        await delete_collection_originals(doc)

    # Update KB statistics
    kb.document_count = max(0, kb.document_count - 1)
    kb.total_chunks = max(0, kb.total_chunks - doc.chunk_count)
    kb.total_tokens = max(0, kb.total_tokens - doc.token_count)
    await kb.save()

    # Delete document (chunks cascade)
    await doc.delete()

    await AuditLogService.log(
        user=current_user,
        action="delete_document",
        resource_type="document",
        resource_id=doc_id,
        resource_name=doc_name,
        operation="delete",
        status="success",
        request=request,
        metadata={"knowledge_base_id": str(kb_id)},
        changes={"before": audit_before},
    )

    return success(data={"id": str(doc_id)}, msg_key="document_deleted")


@router.get("/{kb_id}/documents/{doc_id}/download")
async def download_document(
    kb_id: UUID,
    doc_id: UUID,
    current_user: User = Depends(require_kb_read),
) -> StarletteResponse:
    """
    Download the original document file.
    """
    await check_kb_access(kb_id, current_user, require_write=False)

    doc = await Document.filter(id=doc_id, knowledge_base_id=kb_id).first()
    if not doc:
        raise BusinessError(
            code=ResponseCode.DOCUMENT_NOT_FOUND,
            msg_key="document_not_found",
            status_code=404,
        )
    ensure_document_is_visible(doc)

    if not doc.file_path:
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="file_not_found",
            status_code=404,
        )

    try:
        storage_key = document_processor._storage_key(doc.file_path)
    except ValueError:
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="file_not_found",
            status_code=404,
        ) from None
    storage = await get_upload_storage_backend(document_processor._storage_root())
    if not await storage.exists(storage_key):
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="file_not_found",
            status_code=404,
        )

    # Determine media type based on document type
    media_types = {
        "pdf": "application/pdf",
        "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        "doc": "application/msword",
        "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
        "txt": "text/plain",
        "markdown": "text/markdown",
        "html": "text/html",
        "csv": "text/csv",
        "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        "xls": "application/vnd.ms-excel",
        "json": "application/json",
    }
    media_type = (
        mimetypes.guess_type(doc.name)[0] or "application/octet-stream"
        if doc.doc_type == DocumentType.IMAGE.value
        else media_types.get(doc.doc_type, "application/octet-stream")
    )

    return await storage.response(
        storage_key,
        content_type=media_type,
        filename=doc.name,
    )


@router.get("/{kb_id}/documents/{doc_id}/media/{filename}")
async def get_document_media(
    kb_id: UUID,
    doc_id: UUID,
    filename: str,
    current_user: User = Depends(require_kb_read),
) -> StarletteResponse:
    """
    Get extracted media from a processed document.
    """
    await check_kb_access(kb_id, current_user, require_write=False)

    doc = await Document.filter(id=doc_id, knowledge_base_id=kb_id).first()
    if not doc:
        raise BusinessError(
            code=ResponseCode.DOCUMENT_NOT_FOUND,
            msg_key="document_not_found",
            status_code=404,
        )
    ensure_document_is_visible(doc)

    try:
        safe_filename = document_processor._sanitize_filename(filename)
    except ValueError:
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="file_not_found",
            status_code=404,
        ) from None

    media_document_id = doc_id
    metadata = doc.metadata or {}
    if metadata.get("feishu_source_id") and metadata.get("feishu_media_document_id"):
        pointer = metadata["feishu_media_document_id"]
    else:
        pointer = metadata.get("media_storage_document_id")
    if pointer:
        try:
            media_document_id = UUID(pointer)
        except (ValueError, TypeError, AttributeError):
            raise BusinessError(
                code=ResponseCode.VALIDATION_ERROR,
                msg_key="file_not_found",
                status_code=404,
            ) from None
    storage_key = f"documents/{kb_id}/media/{media_document_id}/{safe_filename}"
    root = document_processor._storage_root()
    storage = await get_upload_storage_backend(root)
    media_type = mimetypes.guess_type(filename)[0] or "application/octet-stream"
    if await storage.exists(storage_key):
        response = await storage.response(storage_key, content_type=media_type)
        headers = getattr(response, "headers", None)
        if headers is not None:
            headers["Content-Security-Policy"] = "sandbox; default-src 'none'"
            headers["X-Content-Type-Options"] = "nosniff"
        return response

    # Media assets created before this cutover were always local, including
    # object-storage deployments. Keep them readable until migration/cleanup.
    if not isinstance(storage, LocalUploadStorage):
        legacy_storage = LocalUploadStorage(root)
        if await legacy_storage.exists(storage_key):
            response = await legacy_storage.response(
                storage_key, content_type=media_type
            )
            headers = getattr(response, "headers", None)
            if headers is not None:
                headers["Content-Security-Policy"] = "sandbox; default-src 'none'"
                headers["X-Content-Type-Options"] = "nosniff"
            return response

    raise BusinessError(
        code=ResponseCode.VALIDATION_ERROR,
        msg_key="file_not_found",
        status_code=404,
    )


@router.post(
    "/{kb_id}/documents/{doc_id}/process", response_model=Response[DocumentSchema]
)
async def process_document(
    kb_id: UUID,
    doc_id: UUID,
    request: Request,
    process_in: Optional[ProcessRequest] = Body(default=None),
    current_user: User = Depends(require_kb_update),
) -> Any:
    """
    Start processing a pending document.
    Allows configuring chunk settings before processing.
    """
    await check_kb_access(kb_id, current_user, require_write=True)

    doc = await Document.filter(id=doc_id, knowledge_base_id=kb_id).first()
    if not doc:
        raise BusinessError(
            code=ResponseCode.DOCUMENT_NOT_FOUND,
            msg_key="document_not_found",
            status_code=404,
        )
    ensure_document_is_locally_managed(doc)

    if doc.status != DocumentStatus.PENDING.value:
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="document_not_pending",
        )

    metadata_updates: dict[str, Any] = {}
    if process_in is not None:
        if process_in.chunk_size is not None:
            metadata_updates["chunk_size"] = process_in.chunk_size
        if process_in.chunk_overlap is not None:
            metadata_updates["chunk_overlap"] = process_in.chunk_overlap
        if process_in.separator is not None:
            metadata_updates["separator"] = process_in.separator
        if process_in.clean_text is not None:
            metadata_updates["clean_text"] = process_in.clean_text

    try:
        from app.tasks.knowledge_base import process_document_task

        await _dispatch_document_task(
            doc,
            process_document_task,
            str(doc.id),
            status=DocumentStatus.PROCESSING.value,
            metadata_updates=metadata_updates,
        )
    except Exception as exc:
        logger.exception("Celery document task publication failed")
        raise BusinessError(
            code=ResponseCode.UNKNOWN_ERROR,
            msg_key="task_dispatch_failed",
        ) from exc

    await AuditLogService.log(
        user=current_user,
        action="process_document",
        resource_type="document",
        resource_id=doc_id,
        resource_name=doc.name,
        operation="update",
        status="success",
        request=request,
        metadata={"knowledge_base_id": str(kb_id)},
    )

    # Reload with relations
    doc = await Document.get(id=doc.id).prefetch_related("uploaded_by")
    return success(
        data=await serialize_document(doc), msg_key="document_processing_started"
    )


@router.post(
    "/{kb_id}/documents/{doc_id}/process-with-chunks",
    response_model=Response[DocumentSchema],
)
async def process_document_with_chunks(
    *,
    kb_id: UUID,
    doc_id: UUID,
    request: Request,
    process_request: ProcessWithChunksRequest,
    current_user: User = Depends(require_kb_update),
) -> Any:
    """
    Process a document with pre-defined chunks from the frontend.

    This endpoint accepts chunks that have been edited/created in the frontend preview,
    saves them directly to the database, and triggers vector embedding generation.

    This bypasses the server-side chunking process, allowing users to have full
    control over how their documents are segmented.
    """
    kb = await check_kb_access(kb_id, current_user, require_write=True)

    doc = await Document.filter(id=doc_id, knowledge_base_id=kb_id).first()
    if not doc:
        raise BusinessError(
            code=ResponseCode.DOCUMENT_NOT_FOUND,
            msg_key="document_not_found",
            status_code=404,
        )
    ensure_document_is_locally_managed(doc)

    # Allow reprocessing for pending, completed, and error status documents
    # Only block if currently processing
    if doc.status == DocumentStatus.PROCESSING.value:
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="document_is_processing",
        )
    from app.services.kb_image_ingestion import image_settings
    from app.services.kb_preview_cache import get_kb_preview_cache, preview_version
    import json

    image_config = await image_settings()
    preview_metadata = {}
    if image_config["kb_image_understanding_enabled"] and (
        doc.file_path or doc.source_url
    ):
        if process_request.preview_clean_text is None:
            raise BusinessError(
                code=ResponseCode.VALIDATION_ERROR, msg_key="chunk_preview_failed"
            )
        source = (
            await document_processor.read_file(doc.file_path)
            if doc.file_path
            else str(doc.source_url).encode()
        )
        entry = await get_kb_preview_cache().get_existing(
            user_id=str(current_user.id),
            knowledge_base_id=str(kb_id),
            document_id=str(doc_id),
            source=source,
            clean_text=process_request.preview_clean_text,
            model=str(image_config["kb_image_understanding_model_id"]),
            policy=json.dumps(image_config, sort_keys=True),
        )
        if entry is None:
            raise BusinessError(
                code=ResponseCode.VALIDATION_ERROR, msg_key="chunk_preview_failed"
            )
        expected_version = preview_version(entry)
        if (
            not process_request.preview_version
            or process_request.preview_version != expected_version
        ):
            raise BusinessError(
                code=ResponseCode.VALIDATION_ERROR,
                msg_key="chunk_preview_stale",
            )
        preview_metadata = entry.metadata

    if doc.status == DocumentStatus.COMPLETED.value:
        from app.tasks.knowledge_base import rechunk_document_task

        chunks = [
            {
                "content": chunk.content.strip(),
                "chunk_index": chunk.chunk_index,
                "token_count": len(chunk.content.strip()) // 4,
            }
            for chunk in process_request.chunks
            if chunk.content.strip()
        ]
        if not chunks:
            raise BusinessError(
                code=ResponseCode.VALIDATION_ERROR,
                msg_key="document_no_chunks_generated",
            )
        try:
            await _dispatch_document_task(
                doc,
                rechunk_document_task,
                str(doc.id),
                status=doc.status,
                metadata_updates={
                    "rechunk_preview_chunks": chunks,
                    "rechunk_preview_metadata": preview_metadata,
                },
            )
        except Exception as exc:
            logger.exception("Celery rechunk task publication failed")
            raise BusinessError(
                code=ResponseCode.UNKNOWN_ERROR, msg_key="task_dispatch_failed"
            ) from exc
        doc = await Document.get(id=doc.id).prefetch_related("uploaded_by")
        return success(
            data=await serialize_document(doc), msg_key="document_processing_started"
        )

    if preview_metadata:
        doc.metadata = {**(doc.metadata or {}), **preview_metadata}

    # Cancel existing task if any (for reprocessing completed/error documents)
    old_task_id = (doc.metadata or {}).get("task_id")
    if old_task_id:
        try:
            from app.core.celery import celery_app

            celery_app.control.revoke(old_task_id, terminate=True)
        except Exception:
            pass

    audit_before = AuditLogService.snapshot(doc, "document")

    # Update document status to processing
    doc.status = DocumentStatus.PROCESSING.value
    doc.error_message = None  # Clear previous error
    await doc.save()

    try:
        # Delete any existing chunks (in case of reprocessing)
        await DocumentChunk.filter(document_id=doc.id).delete()

        # Create chunks from frontend data
        total_tokens = 0
        total_chars = 0
        chunks_created = []

        for chunk_input in process_request.chunks:
            content = chunk_input.content.strip()
            if not content:
                continue

            char_count = len(content)
            token_count = char_count // 4  # Approximate token count

            chunk = await DocumentChunk.create(
                document=doc,
                content=content,
                chunk_index=chunk_input.chunk_index,
                token_count=token_count,
                metadata={"source": "frontend_preview"},
            )
            chunks_created.append(chunk)
            total_tokens += token_count
            total_chars += char_count

        # Update document statistics (keep status as PROCESSING, Celery task will set COMPLETED)
        doc.chunk_count = len(chunks_created)
        doc.token_count = total_tokens
        # Don't set status to COMPLETED here, let Celery task do it after embedding
        await doc.save()

        # Note: KB statistics will be updated by Celery task after successful embedding

        req_batch_id = getattr(process_request, "batch_id", None)
        req_batch_total = getattr(process_request, "batch_total", None)
        batch_id_str = str(req_batch_id) if req_batch_id else None
        # Initialize batch tracking in Redis if batch_id and batch_total provided
        if batch_id_str and req_batch_total:
            try:
                from app.core.redis import get_redis

                r = await get_redis()
                batch_key = f"kb_batch:{batch_id_str}:remain"
                # Only set if not already set (NX)
                await r.set(batch_key, req_batch_total, ex=7200, nx=True)
                # Store total and kb info
                await r.set(
                    f"kb_batch:{batch_id_str}:total",
                    req_batch_total,
                    ex=7200,
                    nx=True,
                )
            except Exception as e:
                logger.warning(f"Failed to initialize batch tracking in Redis: {e}")

        # Trigger async vector embedding task
        try:
            from app.tasks.knowledge_base import embed_document_chunks_task

            logger.info(f"Dispatching embed_document_chunks_task for document {doc.id}")
            task_kwargs = {"batch_id": batch_id_str} if batch_id_str else {}
            task_id = await _dispatch_document_task(
                doc,
                embed_document_chunks_task,
                str(doc.id),
                status=DocumentStatus.PROCESSING.value,
                task_kwargs=task_kwargs if task_kwargs else None,
            )
            logger.info(f"Task dispatched successfully, task_id: {task_id}")
        except Exception as e:
            logger.error(f"Vector embedding task not dispatched: {e}", exc_info=True)
            # Decrement batch remain counter if dispatch failed so batch completes
            if batch_id_str:
                try:
                    from app.core.redis import get_redis

                    r = await get_redis()
                    batch_key = f"kb_batch:{batch_id_str}:remain"
                    failed_key = f"kb_batch:{batch_id_str}:failed"
                    await r.sadd(failed_key, str(doc.id))
                    rem = await r.decr(batch_key)
                    if rem <= 0:
                        from app.tasks.knowledge_base import (
                            _send_batch_completion_notification,
                        )

                        await _send_batch_completion_notification(
                            batch_id=batch_id_str,
                            document=doc,
                            kb_name=kb.name,
                            team_id=getattr(kb, "team_id", None),
                            user_locale=getattr(current_user, "locale", "en"),
                        )
                except Exception as redis_err:
                    logger.warning(
                        f"Failed to decrement batch counter on dispatch failure: {redis_err}"
                    )
            # If task dispatch fails, mark as error and raise exception
            doc.status = DocumentStatus.ERROR.value
            doc.error_message = "task_dispatch_failed"
            await doc.save()
            raise BusinessError(
                code=ResponseCode.UNKNOWN_ERROR,
                msg_key="task_dispatch_failed",
            )

        await AuditLogService.log(
            user=current_user,
            action="process_document_with_chunks",
            resource_type="document",
            resource_id=doc_id,
            resource_name=doc.name,
            operation="update",
            status="success",
            request=request,
            changes=AuditLogService.build_changes(
                audit_before, AuditLogService.snapshot(doc, "document")
            ),
            metadata={
                "knowledge_base_id": str(kb_id),
                "chunks_count": len(chunks_created),
            },
        )

        # Reload with relations
        doc = await Document.get(id=doc.id).prefetch_related("uploaded_by")
        return success(
            data=await serialize_document(doc), msg_key="document_processing_started"
        )

    except Exception as e:
        # On error, reset document status
        doc.status = DocumentStatus.ERROR.value
        doc.error_message = "document_process_failed"
        await doc.save()
        logger.exception(f"Error processing document with chunks: {e}")
        raise BusinessError(
            code=ResponseCode.UNKNOWN_ERROR,
            msg_key="document_process_failed",
        )


@router.post(
    "/{kb_id}/documents/{doc_id}/preview-chunks",
    response_model=Response[ChunkPreviewResponse],
)
async def preview_document_chunks(
    *,
    kb_id: UUID,
    doc_id: UUID,
    preview_in: ChunkPreviewRequest,
    current_user: User = Depends(require_kb_read),
) -> Any:
    """
    Preview how a document will be chunked with given settings.
    This extracts the text and generates chunks without saving them.

    Returns a preview of the chunking results with statistics.
    """
    await check_kb_access(kb_id, current_user)

    doc = (
        await Document.filter(id=doc_id, knowledge_base_id=kb_id)
        .prefetch_related("knowledge_base")
        .first()
    )
    if not doc:
        raise BusinessError(
            code=ResponseCode.DOCUMENT_NOT_FOUND,
            msg_key="document_not_found",
            status_code=404,
        )
    ensure_document_is_visible(doc)

    # Document must have a file path or source URL
    if not doc.file_path and not doc.source_url:
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="document_no_source",
        )

    try:
        from app.services.kb_image_ingestion import image_settings, prepare_document
        from app.services.kb_preview_cache import (
            KBPreviewCacheEntry,
            get_kb_preview_cache,
            preview_version,
        )
        import json

        settings = await image_settings()
        preview_version_value: str | None = None
        if settings["kb_image_understanding_enabled"]:
            await check_kb_access(kb_id, current_user, require_write=True)
            source = (
                await document_processor.read_file(doc.file_path)
                if doc.file_path
                else str(doc.source_url).encode()
            )

            async def compute() -> KBPreviewCacheEntry:
                processed, metadata = await prepare_document(
                    doc, clean_text=preview_in.clean_text, settings=settings
                )
                return KBPreviewCacheEntry(enriched_text=processed, metadata=metadata)

            entry = await get_kb_preview_cache().get_or_create(
                user_id=str(current_user.id),
                knowledge_base_id=str(kb_id),
                document_id=str(doc_id),
                source=source,
                clean_text=preview_in.clean_text,
                model=str(settings["kb_image_understanding_model_id"]),
                policy=json.dumps(settings, sort_keys=True),
                compute=compute,
                refresh=bool(doc.source_url),
            )
            text, extraction_metadata = entry.enriched_text, entry.metadata
            preview_version_value = preview_version(entry)
        elif doc.file_path:
            text, extraction_metadata = await document_processor.extract_text(
                doc.file_path,
                doc.doc_type,
                clean_text=preview_in.clean_text,
                kb_id=kb_id,
                document_id=doc_id,
            )
        else:
            text, extraction_metadata = await document_processor.fetch_url_content(
                doc.source_url,
                clean_text=preview_in.clean_text,
            )

        is_markdown = doc.doc_type == DocumentType.MD.value or (
            extraction_metadata.get("format") == "markdown"
        )

        # Create chunks with preview settings
        from app.services.document_processor import chunk_text

        separators = [preview_in.separator] if preview_in.separator else None
        chunks = chunk_text(
            text,
            chunk_size=preview_in.chunk_size,
            chunk_overlap=preview_in.chunk_overlap,
            separators=separators,
            is_markdown=is_markdown,
        )

        # Build preview response
        preview_items = [
            ChunkPreviewItem(
                chunk_index=chunk["chunk_index"],
                content=chunk["content"],
                token_count=chunk["token_count"],
                char_count=chunk["char_count"],
                overlap_length=chunk.get("overlap_length", 0),
            )
            for chunk in chunks
        ]

        total_tokens = sum(c["token_count"] for c in chunks)
        total_chars = sum(c["char_count"] for c in chunks)

        return success(
            data=ChunkPreviewResponse(
                total_chunks=len(chunks),
                total_tokens=total_tokens,
                total_chars=total_chars,
                chunks=preview_items,
                preview_version=preview_version_value,
            ),
            msg_key="chunk_preview_generated",
        )

    except BusinessError:
        raise
    except (KBImageUnderstandingError, KBImageValidationError) as exc:
        vision_error = getattr(exc, "code", "image_understanding_failed")
        msg_key = (
            "image_no_text_extracted"
            if vision_error == "image_no_text_extracted"
            else "image_understanding_failed"
        )
        logger.warning(
            "Image understanding failed for document %s: %s", doc_id, vision_error
        )
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key=msg_key,
            status_code=400,
            data={"vision_error": vision_error},
        ) from exc
    except Exception as e:
        logger.exception(f"Error previewing chunks for document {doc_id}: {e}")
        raise BusinessError(
            code=ResponseCode.UNKNOWN_ERROR,
            msg_key="chunk_preview_failed",
        )


@router.post(
    "/{kb_id}/documents/{doc_id}/reprocess", response_model=Response[DocumentSchema]
)
async def reprocess_document(
    kb_id: UUID,
    doc_id: UUID,
    request: Request,
    current_user: User = Depends(require_kb_update),
) -> Any:
    """
    Reprocess a document (re-chunk and re-embed).
    """
    kb = await check_kb_access(kb_id, current_user, require_write=True)

    doc = await Document.filter(id=doc_id, knowledge_base_id=kb_id).first()
    if not doc:
        raise BusinessError(
            code=ResponseCode.DOCUMENT_NOT_FOUND,
            msg_key="document_not_found",
            status_code=404,
        )
    ensure_document_is_locally_managed(doc)

    # Cancel existing task if any
    old_task_id = (doc.metadata or {}).get("task_id")
    if old_task_id and doc.status in [
        DocumentStatus.PENDING.value,
        DocumentStatus.PROCESSING.value,
    ]:
        try:
            from app.core.celery import celery_app

            celery_app.control.revoke(old_task_id, terminate=True)
        except Exception as e:
            logger.warning(f"Failed to revoke old task {old_task_id}: {e}")

    # Keep the published version until a staged replacement is fully indexed.
    if doc.status == DocumentStatus.COMPLETED.value:
        from app.tasks.knowledge_base import rechunk_document_task

        doc_meta = doc.metadata or {}
        kb_settings = kb.settings or {}
        audit_before = AuditLogService.snapshot(doc, "document")
        try:
            await _dispatch_document_task(
                doc,
                rechunk_document_task,
                str(doc.id),
                status=doc.status,
                metadata_updates={
                    "rechunk_settings": {
                        "chunk_size": doc_meta.get("chunk_size")
                        or kb_settings.get("chunk_size", 1000),
                        "chunk_overlap": doc_meta.get("chunk_overlap")
                        or kb_settings.get("chunk_overlap", 100),
                        "separator": doc_meta.get("separator")
                        or kb_settings.get("separator"),
                        "clean_text": doc_meta.get("clean_text", True),
                    },
                    "rechunk_preview_chunks": None,
                    "rechunk_preview_metadata": None,
                },
            )
        except Exception as exc:
            logger.exception("Celery reprocess task publication failed")
            raise BusinessError(
                code=ResponseCode.UNKNOWN_ERROR, msg_key="task_dispatch_failed"
            ) from exc

        await AuditLogService.log(
            user=current_user,
            action="reprocess_document",
            resource_type="document",
            resource_id=doc_id,
            resource_name=doc.name,
            operation="update",
            status="success",
            request=request,
            changes=AuditLogService.build_changes(
                audit_before, AuditLogService.snapshot(doc, "document")
            ),
            metadata={"knowledge_base_id": str(kb_id)},
        )
        doc = await Document.get(id=doc_id).prefetch_related("uploaded_by")
        return success(
            data=await serialize_document(doc), msg_key="document_reprocess_started"
        )

    # Remove old lexical data before asynchronous reprocessing replaces chunks.
    await delete_lexical_document(doc.id, kb.team_id)

    # Reset status
    audit_before = AuditLogService.snapshot(doc, "document")
    doc.status = DocumentStatus.PENDING.value
    doc.error_message = None  # type: ignore[assignment]
    await doc.save()

    # Trigger reprocessing task
    try:
        from app.tasks.knowledge_base import reprocess_document_task

        await _dispatch_document_task(
            doc,
            reprocess_document_task,
            str(doc.id),
            status=DocumentStatus.PENDING.value,
        )
    except Exception:
        import logging

        logging.warning("Celery task not dispatched - worker may not be running")

    await AuditLogService.log(
        user=current_user,
        action="reprocess_document",
        resource_type="document",
        resource_id=doc_id,
        resource_name=doc.name,
        operation="update",
        status="success",
        request=request,
        changes=AuditLogService.build_changes(
            audit_before, AuditLogService.snapshot(doc, "document")
        ),
        metadata={"knowledge_base_id": str(kb_id)},
    )

    doc = await Document.get(id=doc_id).prefetch_related("uploaded_by")
    return success(
        data=await serialize_document(doc), msg_key="document_reprocess_started"
    )


@router.post(
    "/{kb_id}/documents/{doc_id}/retry-failed-chunks",
    response_model=Response[DocumentSchema],
)
async def retry_failed_chunks(
    kb_id: UUID,
    doc_id: UUID,
    request: Request,
    current_user: User = Depends(require_kb_update),
) -> Any:
    """
    Retry embedding for failed chunks only.
    Only works when document has status 'error' and has chunks with status 'failed'.
    """
    await check_kb_access(kb_id, current_user, require_write=True)

    doc = await Document.filter(id=doc_id, knowledge_base_id=kb_id).first()
    if not doc:
        raise BusinessError(
            code=ResponseCode.DOCUMENT_NOT_FOUND,
            msg_key="document_not_found",
            status_code=404,
        )
    ensure_document_is_locally_managed(doc)

    if doc.status != DocumentStatus.ERROR.value:
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="document_not_in_error_state",
        )

    # Check if there are actually failed chunks
    from app.models.knowledge_base import DocumentChunk as DocumentChunkModel

    failed_count = await DocumentChunkModel.filter(
        document_id=doc_id, status="failed"
    ).count()

    if failed_count == 0:
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="no_failed_chunks",
        )

    # Update status to processing
    doc.status = DocumentStatus.PROCESSING.value
    doc.error_message = None  # type: ignore[assignment]
    await doc.save()

    # Trigger retry task
    try:
        from app.tasks.knowledge_base import retry_failed_chunks_task

        await _dispatch_document_task(
            doc,
            retry_failed_chunks_task,
            str(doc.id),
            status=DocumentStatus.PROCESSING.value,
        )
    except Exception:
        import logging

        logging.warning("Celery task not dispatched - worker may not be running")

    await AuditLogService.log(
        user=current_user,
        action="retry_failed_chunks",
        resource_type="document",
        resource_id=doc_id,
        resource_name=doc.name,
        operation="update",
        status="success",
        request=request,
        metadata={"knowledge_base_id": str(kb_id), "failed_chunks_count": failed_count},
    )

    doc = await Document.get(id=doc_id).prefetch_related("uploaded_by")
    return success(
        data=await serialize_document(doc), msg_key="retry_failed_chunks_started"
    )


@router.post(
    "/{kb_id}/documents/{doc_id}/chunks/{chunk_id}/retry-embedding",
    response_model=Response[DocumentSchema],
)
async def retry_failed_chunk(
    kb_id: UUID,
    doc_id: UUID,
    chunk_id: UUID,
    request: Request,
    current_user: User = Depends(require_kb_update),
) -> Any:
    """
    Retry embedding for one failed chunk.
    """
    await check_kb_access(kb_id, current_user, require_write=True)

    doc = await Document.filter(id=doc_id, knowledge_base_id=kb_id).first()
    if not doc:
        raise BusinessError(
            code=ResponseCode.DOCUMENT_NOT_FOUND,
            msg_key="document_not_found",
            status_code=404,
        )
    ensure_document_is_locally_managed(doc)

    if doc.status == DocumentStatus.PROCESSING.value:
        raise BusinessError(
            code=ResponseCode.DOCUMENT_PROCESSING,
            msg_key="document_processing",
        )

    chunk = await DocumentChunk.filter(id=chunk_id, document_id=doc_id).first()
    if not chunk:
        raise BusinessError(
            code=ResponseCode.CHUNK_NOT_FOUND,
            msg_key="chunk_not_found",
            status_code=404,
        )

    if chunk.status != "failed":
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="chunk_not_failed",
        )

    doc.status = DocumentStatus.PROCESSING.value
    doc.error_message = None  # type: ignore[assignment]
    await doc.save(update_fields=["status", "error_message"])

    try:
        from app.tasks.knowledge_base import retry_failed_chunk_task

        await _dispatch_document_task(
            doc,
            retry_failed_chunk_task,
            str(doc.id),
            str(chunk.id),
            status=DocumentStatus.PROCESSING.value,
        )
    except Exception:
        logger.warning("Celery task not dispatched - worker may not be running")
        doc.status = DocumentStatus.ERROR.value
        doc.error_message = "task_dispatch_failed"
        await doc.save(update_fields=["status", "error_message"])

    await AuditLogService.log(
        user=current_user,
        action="retry_failed_chunk",
        resource_type="document_chunk",
        resource_id=chunk_id,
        resource_name=f"chunk_{chunk.chunk_index}",
        operation="update",
        status="success",
        request=request,
        metadata={"knowledge_base_id": str(kb_id), "document_id": str(doc_id)},
    )

    doc = await Document.get(id=doc_id).prefetch_related("uploaded_by")
    return success(
        data=await serialize_document(doc), msg_key="retry_failed_chunk_started"
    )


# ============ Document Chunks ============


@router.get(
    "/{kb_id}/documents/{doc_id}/chunks",
    response_model=Response[PageData[ChunkSchema]],
)
async def list_document_chunks(
    kb_id: UUID,
    doc_id: UUID,
    page: int = 1,
    page_size: int = 50,
    current_user: User = Depends(require_kb_read),
) -> Any:
    """
    List chunks of a document.
    """
    await check_kb_access(kb_id, current_user)

    doc = await Document.filter(id=doc_id, knowledge_base_id=kb_id).first()
    if not doc:
        raise BusinessError(
            code=ResponseCode.DOCUMENT_NOT_FOUND,
            msg_key="document_not_found",
            status_code=404,
        )
    ensure_document_is_visible(doc)

    query = DocumentChunk.filter(document_id=doc_id).order_by("chunk_index")
    total = await query.count()
    skip = (page - 1) * page_size
    chunks = await query.offset(skip).limit(page_size)
    serialized_chunks = [await serialize_chunk(chunk) for chunk in chunks]

    return success(
        data={
            "items": serialized_chunks,
            "total": total,
            "page": page,
            "page_size": page_size,
        }
    )


@router.put(
    "/{kb_id}/documents/{doc_id}/chunks/{chunk_id}",
    response_model=Response[ChunkSchema],
)
async def update_document_chunk(
    *,
    kb_id: UUID,
    doc_id: UUID,
    chunk_id: UUID,
    chunk_in: DocumentChunkUpdate,
    request: Request,
    current_user: User = Depends(require_kb_update),
) -> Any:
    """
    Update a document chunk's content.
    This will also update the vector embedding.
    """
    kb = await check_kb_access(kb_id, current_user, require_write=True)

    doc = await Document.filter(id=doc_id, knowledge_base_id=kb_id).first()
    if not doc:
        raise BusinessError(
            code=ResponseCode.DOCUMENT_NOT_FOUND,
            msg_key="document_not_found",
            status_code=404,
        )
    ensure_document_is_locally_managed(doc)

    chunk = await DocumentChunk.filter(id=chunk_id, document_id=doc_id).first()
    if not chunk:
        raise BusinessError(
            code=ResponseCode.CHUNK_NOT_FOUND,
            msg_key="chunk_not_found",
            status_code=404,
        )

    # Sanitize content to prevent XSS in rendered Markdown
    chunk_in.content = sanitize_content(chunk_in.content)

    new_token_count = len(chunk_in.content) // 4
    token_diff = new_token_count - chunk.token_count
    embedding_model_id = str(kb.embedding_model_id) if kb.embedding_model_id else None
    team_id = str(kb.team_id) if kb.team_id else None
    vector_store = VectorStore(
        embedding_model_id=embedding_model_id,
        team_id=team_id,
    )

    vector_updated = False
    old_content = chunk.content
    try:
        async with in_transaction() as connection:
            await (
                Document.filter(id=doc_id, knowledge_base_id=kb_id)
                .using_db(connection)
                .select_for_update()
                .get()
            )
            locked_chunk = (
                await DocumentChunk.filter(id=chunk_id, document_id=doc_id)
                .using_db(connection)
                .select_for_update()
                .get()
            )
            old_content = locked_chunk.content
            audit_before = AuditLogService.snapshot(locked_chunk, "document_chunk")
            token_diff = new_token_count - locked_chunk.token_count
            locked_chunk.content = chunk_in.content
            locked_chunk.token_count = new_token_count
            if not await vector_store.update_chunk_vector(
                locked_chunk, kb_id=kb.id, using_db=connection
            ):
                raise RuntimeError("Vector update failed")
            vector_updated = True
            await (
                Document.filter(id=doc_id)
                .using_db(connection)
                .update(token_count=F("token_count") + token_diff)
            )
            await (
                KnowledgeBase.filter(id=kb_id)
                .using_db(connection)
                .update(total_tokens=F("total_tokens") + token_diff)
            )
            chunk = locked_chunk
    except DimensionMismatchError as e:
        logger.warning("Dimension mismatch for chunk %s: %s", chunk_id, e)
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="kb_embedding_dimension_mismatch",
        )
    except Exception as e:
        if vector_updated:
            try:
                await vector_store.restore_chunk_vector(
                    chunk_id=chunk_id,
                    document_id=doc_id,
                    content=old_content,
                    kb_id=kb_id,
                )
            except Exception:
                logger.exception(
                    "Failed to restore vector projection for chunk %s after rollback",
                    chunk_id,
                )
        logger.error(
            "Failed to update vector embedding for chunk %s: %s",
            chunk_id,
            e,
            exc_info=True,
        )
        raise BusinessError(
            code=ResponseCode.UNKNOWN_ERROR,
            msg_key="vector_update_failed",
        ) from e

    try:
        await index_lexical_chunk(chunk.id)
    except Exception:
        logger.exception("Failed to index updated chunk %s lexically", chunk.id)
        _retry_lexical_document(doc.id)

    await AuditLogService.log(
        user=current_user,
        action="update_document_chunk",
        resource_type="document_chunk",
        resource_id=chunk_id,
        resource_name=f"chunk_{chunk.chunk_index}",
        operation="update",
        status="success",
        request=request,
        metadata={"knowledge_base_id": str(kb_id), "document_id": str(doc_id)},
        changes=AuditLogService.build_changes(
            audit_before, AuditLogService.snapshot(chunk, "document_chunk")
        ),
    )

    return success(data=await serialize_chunk(chunk), msg_key="chunk_updated")


@router.delete(
    "/{kb_id}/documents/{doc_id}/chunks/{chunk_id}",
    response_model=Response[dict],
)
async def delete_document_chunk(
    kb_id: UUID,
    doc_id: UUID,
    chunk_id: UUID,
    request: Request,
    current_user: User = Depends(require_kb_delete),
) -> Any:
    """
    Delete a document chunk.
    """
    kb = await check_kb_access(kb_id, current_user, require_write=True)

    doc = await Document.filter(id=doc_id, knowledge_base_id=kb_id).first()
    if not doc:
        raise BusinessError(
            code=ResponseCode.DOCUMENT_NOT_FOUND,
            msg_key="document_not_found",
            status_code=404,
        )
    ensure_document_is_locally_managed(doc)

    chunk = await DocumentChunk.filter(id=chunk_id, document_id=doc_id).first()
    if not chunk:
        raise BusinessError(
            code=ResponseCode.CHUNK_NOT_FOUND,
            msg_key="chunk_not_found",
            status_code=404,
        )

    async with in_transaction() as connection:
        locked_doc = (
            await Document.filter(id=doc_id, knowledge_base_id=kb_id)
            .using_db(connection)
            .select_for_update()
            .first()
        )
        locked_chunk = (
            await DocumentChunk.filter(id=chunk_id, document_id=doc_id)
            .using_db(connection)
            .select_for_update()
            .first()
        )
        if not locked_doc or not locked_chunk:
            raise BusinessError(
                code=ResponseCode.CHUNK_NOT_FOUND,
                msg_key="chunk_not_found",
                status_code=404,
            )
        chunk_index = locked_chunk.chunk_index
        chunk_token_count = locked_chunk.token_count
        audit_before = AuditLogService.snapshot(locked_chunk, "document_chunk")
        await locked_chunk.delete(using_db=connection)
        await (
            DocumentChunk.filter(document_id=doc_id, chunk_index__gt=chunk_index)
            .using_db(connection)
            .update(chunk_index=F("chunk_index") - 1)
        )
        await (
            Document.filter(id=doc_id)
            .using_db(connection)
            .update(
                chunk_count=F("chunk_count") - 1,
                token_count=F("token_count") - chunk_token_count,
            )
        )
        await (
            KnowledgeBase.filter(id=kb_id)
            .using_db(connection)
            .update(
                total_chunks=F("total_chunks") - 1,
                total_tokens=F("total_tokens") - chunk_token_count,
            )
        )

    try:
        embedding_model_id = (
            str(kb.embedding_model_id) if kb.embedding_model_id else None
        )
        vector_store = VectorStore(embedding_model_id=embedding_model_id)
        await vector_store.delete_chunk_vector(chunk_id, kb_id=kb_id)
    except Exception:
        logger.exception("Failed to delete vector projection for chunk %s", chunk_id)

    if doc.status == DocumentStatus.COMPLETED.value:
        _retry_lexical_document(doc.id)

    await AuditLogService.log(
        user=current_user,
        action="delete_document_chunk",
        resource_type="document_chunk",
        resource_id=chunk_id,
        resource_name=f"chunk_{chunk_index}",
        operation="delete",
        status="success",
        request=request,
        metadata={"knowledge_base_id": str(kb_id), "document_id": str(doc_id)},
        changes={"before": audit_before},
    )

    return success(data={"id": str(chunk_id)}, msg_key="chunk_deleted")


@router.post(
    "/{kb_id}/documents/{doc_id}/chunks",
    response_model=Response[ChunkSchema],
)
async def create_document_chunk(
    *,
    kb_id: UUID,
    doc_id: UUID,
    chunk_in: DocumentChunkUpdate,
    request: Request,
    after_index: int | None = None,
    current_user: User = Depends(require_kb_update),
) -> Any:
    """
    Create a new chunk in a document.
    If after_index is provided, insert after that index, otherwise append at the end.
    """
    kb = await check_kb_access(kb_id, current_user, require_write=True)

    doc = await Document.filter(id=doc_id, knowledge_base_id=kb_id).first()
    if not doc:
        raise BusinessError(
            code=ResponseCode.DOCUMENT_NOT_FOUND,
            msg_key="document_not_found",
            status_code=404,
        )
    ensure_document_is_locally_managed(doc)

    token_count = len(chunk_in.content) // 4
    embedding_model_id = str(kb.embedding_model_id) if kb.embedding_model_id else None
    team_id = str(kb.team_id) if kb.team_id else None
    vector_store = VectorStore(
        embedding_model_id=embedding_model_id,
        team_id=team_id,
    )

    vector_created = False
    chunk: DocumentChunk | None = None
    try:
        async with in_transaction() as connection:
            await (
                Document.filter(id=doc_id)
                .using_db(connection)
                .select_for_update()
                .get()
            )
            existing_count = await (
                DocumentChunk.filter(document_id=doc_id).using_db(connection).count()
            )
            new_index = after_index + 1 if after_index is not None else existing_count
            await (
                DocumentChunk.filter(document_id=doc_id, chunk_index__gte=new_index)
                .using_db(connection)
                .update(chunk_index=F("chunk_index") + 1)
            )
            chunk = await DocumentChunk.create(
                document_id=doc_id,
                content=chunk_in.content,
                chunk_index=new_index,
                token_count=token_count,
                using_db=connection,
            )
            await vector_store.add_chunk_vector(kb_id, chunk, using_db=connection)
            vector_created = True
            chunk.status = "embedded"
            chunk.error_message = None
            await chunk.save(
                using_db=connection,
                update_fields=["status", "error_message"],
            )
            await (
                Document.filter(id=doc_id)
                .using_db(connection)
                .update(
                    chunk_count=F("chunk_count") + 1,
                    token_count=F("token_count") + token_count,
                )
            )
            await (
                KnowledgeBase.filter(id=kb_id)
                .using_db(connection)
                .update(
                    total_chunks=F("total_chunks") + 1,
                    total_tokens=F("total_tokens") + token_count,
                )
            )
    except Exception as e:
        if vector_created and chunk is not None:
            try:
                await vector_store.delete_chunk_vector(chunk.id, kb_id=kb_id)
            except Exception:
                logger.exception(
                    "Failed to delete vector projection for rolled-back chunk %s",
                    chunk.id,
                )
        logger.exception("Failed to embed new chunk")
        raise BusinessError(
            code=ResponseCode.UNKNOWN_ERROR,
            msg_key="vector_update_failed",
        ) from e

    assert chunk is not None

    if doc.status == DocumentStatus.COMPLETED.value:
        try:
            await index_lexical_chunk(chunk.id)
        except Exception:
            logger.exception("Failed to index new chunk %s lexically", chunk.id)
            _retry_lexical_document(doc.id)

    await AuditLogService.log(
        user=current_user,
        action="create_document_chunk",
        resource_type="document_chunk",
        resource_id=chunk.id,
        resource_name=f"chunk_{new_index}",
        operation="create",
        status="success",
        request=request,
        metadata={"knowledge_base_id": str(kb_id), "document_id": str(doc_id)},
        changes={"after": AuditLogService.snapshot(chunk, "document_chunk")},
    )

    return success(data=await serialize_chunk(chunk), msg_key="chunk_created")


@router.post(
    "/{kb_id}/documents/{doc_id}/rechunk",
    response_model=Response[DocumentSchema],
)
async def rechunk_document(
    *,
    kb_id: UUID,
    doc_id: UUID,
    rechunk_in: RechunkRequest,
    request: Request,
    current_user: User = Depends(require_kb_update),
) -> Any:
    """
    Re-chunk a document with new chunking settings.
    The published version stays searchable until the replacement is indexed.
    """
    await check_kb_access(kb_id, current_user, require_write=True)

    doc = await Document.filter(id=doc_id, knowledge_base_id=kb_id).first()
    if not doc:
        raise BusinessError(
            code=ResponseCode.DOCUMENT_NOT_FOUND,
            msg_key="document_not_found",
            status_code=404,
        )
    ensure_document_is_locally_managed(doc)

    if doc.status == DocumentStatus.PROCESSING.value:
        raise BusinessError(
            code=ResponseCode.DOCUMENT_PROCESSING,
            msg_key="document_processing",
        )

    # Cancel existing task if any
    old_task_id = (doc.metadata or {}).get("task_id")
    if old_task_id and doc.status == DocumentStatus.PENDING.value:
        try:
            from app.core.celery import celery_app

            celery_app.control.revoke(old_task_id, terminate=True)
        except Exception:
            pass

    audit_before = AuditLogService.snapshot(doc, "document")

    try:
        from app.tasks.knowledge_base import rechunk_document_task

        await _dispatch_document_task(
            doc,
            rechunk_document_task,
            str(doc.id),
            status=doc.status,
            metadata_updates={
                "rechunk_settings": {
                    "chunk_size": rechunk_in.chunk_size,
                    "chunk_overlap": rechunk_in.chunk_overlap,
                    "separator": rechunk_in.separator,
                    "clean_text": True,
                },
                "rechunk_preview_chunks": None,
                "rechunk_preview_metadata": None,
            },
        )
    except Exception as exc:
        logger.exception("Celery rechunk task publication failed")
        raise BusinessError(
            code=ResponseCode.UNKNOWN_ERROR, msg_key="task_dispatch_failed"
        ) from exc

    await AuditLogService.log(
        user=current_user,
        action="rechunk_document",
        resource_type="document",
        resource_id=doc_id,
        resource_name=doc.name,
        operation="update",
        status="success",
        request=request,
        metadata={
            "knowledge_base_id": str(kb_id),
            "chunk_size": rechunk_in.chunk_size,
            "chunk_overlap": rechunk_in.chunk_overlap,
        },
        changes=AuditLogService.build_changes(
            audit_before, AuditLogService.snapshot(doc, "document")
        ),
    )

    doc = await Document.get(id=doc_id).prefetch_related("uploaded_by")
    return success(
        data=await serialize_document(doc), msg_key="document_rechunk_started"
    )


# ============ Search ============


_RETRIEVAL_ERROR_CATEGORIES = {
    "AuthenticationError": "provider_authentication",
    "RateLimitError": "quota_or_rate_limit",
    "InsufficientQuotaError": "quota_or_rate_limit",
    "QuotaExceededError": "quota_or_rate_limit",
    "ModelNotFoundError": "model_configuration",
    "ModelDisabledError": "model_configuration",
    "InvalidRequestError": "model_configuration",
    "UnsupportedOperationError": "model_configuration",
    "LexicalStoreError": "lexical_unavailable",
    "BulkIndexError": "lexical_unavailable",
    "ProviderError": "provider_unavailable",
    "VectorSearchUnavailableError": "provider_unavailable",
    "TimeoutError": "provider_unavailable",
}


def _retrieval_exception_tokens(diagnostics: tuple[Any, ...]) -> tuple[str, ...]:
    tokens = []
    for diagnostic in diagnostics:
        if not diagnostic.detail:
            continue
        for value in diagnostic.detail.split("; "):
            _, separator, classified = value.partition("=")
            tokens.append(classified if separator else value)
    return tuple(tokens)


def _retrieval_error_category(tokens: tuple[str, ...]) -> str:
    categories = {_RETRIEVAL_ERROR_CATEGORIES.get(token) for token in tokens}
    if len(categories) != 1 or None in categories:
        return "unknown"
    return categories.pop() or "unknown"


def _retrieval_response_code(category: str, tokens: tuple[str, ...]) -> ResponseCode:
    if category == "provider_authentication":
        return ResponseCode.MODEL_NOT_AUTHORIZED
    if category == "quota_or_rate_limit":
        if set(tokens) == {"RateLimitError"}:
            return ResponseCode.RATE_LIMITED
        return ResponseCode.MODEL_QUOTA_EXCEEDED
    if category == "model_configuration" and set(tokens) == {"ModelNotFoundError"}:
        return ResponseCode.MODEL_NOT_FOUND
    if category == "configuration_mismatch":
        return ResponseCode.VALIDATION_ERROR
    return ResponseCode.UNKNOWN_ERROR


def _retrieval_request(kb: KnowledgeBase, query: str, configuration: Any):
    from app.services.retrieval import (
        RetrievalRequest,
        RetrievalTarget,
        validated_search_mode,
    )

    rerank_fields = {
        "rerank_enabled",
        "rerank_candidate_k",
        "rerank_score_threshold",
    }
    rerank_overrides = {
        field_name: getattr(configuration, field_name)
        for field_name in rerank_fields
        if field_name in configuration.model_fields_set
    }
    return RetrievalRequest(
        query=query,
        targets=(
            RetrievalTarget(
                kb_id=kb.id,
                kb_name=kb.name,
                team_id=kb.team_id,
                status=kb.status,
                embedding_model_id=kb.embedding_model_id,
                rerank_model_id=kb.rerank_model_id,
                embedding_dimension=kb.embedding_dimension,
                settings=None,
                document_ids=(
                    frozenset(configuration.filter_doc_ids)
                    if configuration.filter_doc_ids
                    else None
                ),
            ),
        ),
        search_mode=validated_search_mode(configuration.search_mode),
        top_k=configuration.top_k,
        score_threshold=configuration.score_threshold,
        dense_weight=configuration.dense_weight,
        lexical_weight=configuration.lexical_weight,
        rrf_k=configuration.rrf_k,
        rerank_overrides=rerank_overrides or None,
    )


def _retrieval_batch_error(error: BaseException) -> dict[str, Any]:
    from app.services.retrieval import RetrievalError

    diagnostics = error.diagnostics if isinstance(error, RetrievalError) else ()
    tokens = _retrieval_exception_tokens(diagnostics)
    if isinstance(error, DimensionMismatchError):
        tokens = (DimensionMismatchError.__name__,)
    category = (
        "configuration_mismatch"
        if DimensionMismatchError.__name__ in tokens
        else _retrieval_error_category(tokens)
    )
    return {
        "code": int(_retrieval_response_code(category, tokens)),
        "retrieval_error_category": category,
        "stage": diagnostics[0].stage if diagnostics else None,
    }


@router.post("/{kb_id}/search/batch", response_model=Response[SearchBatchResponse])
async def search_knowledge_base_batch(
    kb_id: UUID,
    search_in: SearchBatchRequest,
    current_user: User = Depends(require_kb_test),
) -> Any:
    """Search independent configurations with request-scoped embedding reuse."""
    from app.services.retrieval import RetrievalResponse, retrieve_many

    kb = await check_kb_access(kb_id, current_user)
    requests = tuple(
        _retrieval_request(kb, search_in.query, configuration)
        for configuration in search_in.configurations
    )
    results = await retrieve_many(requests)
    outcomes = []
    for configuration, result in zip(search_in.configurations, results, strict=True):
        if isinstance(result, RetrievalResponse):
            outcomes.append(
                {
                    "id": configuration.id,
                    "status": "fulfilled",
                    "response": {
                        "query": search_in.query,
                        "results": result.results,
                        "total": len(result.results),
                        "diagnostics": result.diagnostics,
                        "timings": result.timings,
                    },
                }
            )
        else:
            outcomes.append(
                {
                    "id": configuration.id,
                    "status": "rejected",
                    "error": _retrieval_batch_error(result),
                }
            )
    return success(
        data={"query": search_in.query, "outcomes": outcomes},
        msg_key="search_completed",
    )


@router.post("/{kb_id}/search", response_model=Response[SearchResponse])
async def search_knowledge_base(
    kb_id: UUID,
    search_in: SearchRequest,
    current_user: User = Depends(require_kb_test),
) -> Any:
    """
    Search the knowledge base.

    Supports three search modes:
    - vector: Semantic/vector similarity search
    - fulltext: Keyword/full-text search
    - hybrid: Combined vector + fulltext with RRF fusion

    Returns relevant document chunks with similarity scores.
    """
    kb = await check_kb_access(kb_id, current_user)

    # Perform search
    try:
        from app.services.retrieval import (
            RetrievalError,
            retrieve,
        )

        response = await retrieve(_retrieval_request(kb, search_in.query, search_in))
        results = response.results
        diagnostics = getattr(response, "diagnostics", ())
        timings = getattr(response, "timings", ())
    except (DimensionMismatchError, RetrievalError) as e:
        diagnostics = e.diagnostics if isinstance(e, RetrievalError) else ()
        exception_tokens = _retrieval_exception_tokens(diagnostics)
        dimension_mismatch = (
            isinstance(e, DimensionMismatchError)
            or DimensionMismatchError.__name__ in exception_tokens
        )
        if dimension_mismatch:
            logger.warning("Dimension mismatch during KB search")
            raise BusinessError(
                code=ResponseCode.VALIDATION_ERROR,
                msg_key="kb_embedding_dimension_mismatch",
                data={"retrieval_error_category": "configuration_mismatch"},
            )
        diagnostic_values = [
            {
                "kb_id": str(diagnostic.kb_id),
                "code": diagnostic.code,
                "detail": diagnostic.detail,
                "stage": diagnostic.stage,
            }
            for diagnostic in diagnostics
        ]
        logger.exception(
            "Knowledge retrieval failed: kb_id=%s diagnostics=%s",
            kb_id,
            diagnostic_values,
        )
        category = _retrieval_error_category(exception_tokens)
        stage = diagnostics[0].stage if diagnostics else None
        raise BusinessError(
            code=_retrieval_response_code(category, exception_tokens),
            msg_key="vector_search_failed",
            data={
                "retrieval_error_category": category,
                "stage": stage,
            },
        )
    except Exception as e:
        logger.exception(
            "Knowledge retrieval failed: kb_id=%s error=%s",
            kb_id,
            type(e).__name__,
        )
        raise BusinessError(
            code=ResponseCode.UNKNOWN_ERROR,
            msg_key="vector_search_failed",
        )

    return success(
        data={
            "query": search_in.query,
            "results": results,
            "total": len(results),
            "diagnostics": diagnostics,
            "timings": timings,
        },
        msg_key="search_completed",
    )


# ============ Knowledge Base API Retrieval ============

_EXTERNAL_RETRIEVAL_MAX_TOP_K = 20
_EXTERNAL_RETRIEVAL_DEFAULT_TOP_K = 5


async def authorize_knowledge_base_retrieval(
    kb_id: UUID,
    user: User,
    *,
    api_key: APIKey | None = None,
    require_active: bool = False,
) -> KnowledgeBase:
    """Authorize one knowledge base for retrieve-only API access.

    The same check runs when a key is issued and on every external retrieval,
    so revoked shares, removed team membership, unbound keys and disabled
    knowledge bases take effect on the next request.
    """
    await deps.check_api_key_knowledge_base_access(api_key, kb_id)

    try:
        kb = await check_kb_access(kb_id, user)
    except BusinessError as exc:
        # Do not reveal whether an unbound or inaccessible knowledge base
        # exists to an external caller.
        if api_key is not None and exc.status_code in (403, 404):
            raise BusinessError(
                code=ResponseCode.KB_NOT_FOUND,
                msg_key="kb_not_found",
                status_code=404,
            ) from exc
        raise

    # A private knowledge base owner keeps the shortcut in check_kb_access;
    # require current team membership for the read-only API path.
    if (
        not user.is_superuser
        and getattr(kb, "visibility", None) == KnowledgeBaseVisibility.PRIVATE.value
        and getattr(kb, "created_by_id", None) == user.id
    ):
        await check_team_access(kb.team_id, user)

    if not _has_permission(user, "kb:test"):
        raise BusinessError(
            code=ResponseCode.PERMISSION_DENIED,
            msg_key="operation_not_permitted",
            status_code=403,
            permission="kb:test",
        )

    if require_active and kb.status != KnowledgeBaseStatus.ACTIVE.value:
        raise BusinessError(
            code=ResponseCode.KB_NOT_ACTIVE,
            msg_key="kb_not_active",
            status_code=409,
        )
    return kb


def _external_retrieval_top_k(configured: object, requested: int | None) -> int:
    if requested is not None:
        return requested
    if isinstance(configured, int) and configured > 0:
        return min(configured, _EXTERNAL_RETRIEVAL_MAX_TOP_K)
    return _EXTERNAL_RETRIEVAL_DEFAULT_TOP_K


@router.post(
    "/{kb_id}/retrieve", response_model=Response[KnowledgeBaseRetrieveResponse]
)
async def retrieve_knowledge_base_api(
    kb_id: UUID,
    payload: KnowledgeBaseRetrieveRequest,
    auth: tuple[User, APIKey | None] = Depends(deps.get_current_user_or_api_key),
) -> Any:
    """Retrieve document chunks with an API key or user session.

    Read-only, single knowledge base and synchronous. Retrieval configuration
    comes from the knowledge base; callers may only choose the query and a
    bounded result count. An API key without knowledge-base bindings may
    retrieve any knowledge base its owner can access.
    """
    from app.services.api_key_rate_limit import enforce_knowledge_base_rate_limit

    user, api_key = auth
    if not user.is_active:
        raise BusinessError(
            code=ResponseCode.INACTIVE_USER,
            msg_key=(
                "pending_approval_user"
                if getattr(user, "approval_status", "approved") == "pending"
                else "inactive_user"
            ),
            status_code=401,
        )
    if api_key is not None:
        await enforce_knowledge_base_rate_limit(api_key)
    kb = await authorize_knowledge_base_retrieval(
        kb_id, user, api_key=api_key, require_active=True
    )

    settings = kb.settings or {}
    top_k = _external_retrieval_top_k(settings.get("top_k"), payload.top_k)

    from app.services.retrieval import (
        RetrievalError,
        RetrievalRequest,
        RetrievalTarget,
        retrieve,
    )

    request = RetrievalRequest(
        query=payload.query,
        targets=(
            RetrievalTarget(
                kb_id=kb.id,
                kb_name=kb.name,
                team_id=kb.team_id,
                status=kb.status,
                embedding_model_id=kb.embedding_model_id,
                rerank_model_id=kb.rerank_model_id,
                embedding_dimension=kb.embedding_dimension,
                settings=settings,
                top_k=top_k,
            ),
        ),
        top_k=top_k,
    )

    try:
        response = await retrieve(request)
    except (DimensionMismatchError, RetrievalError) as exc:
        logger.warning(
            "Knowledge base API retrieval failed: kb_id=%s error=%s",
            kb_id,
            type(exc).__name__,
        )
        raise BusinessError(
            code=ResponseCode.SERVICE_UNAVAILABLE,
            msg_key="knowledge_base_retrieval_unavailable",
            status_code=503,
        ) from exc
    except Exception as exc:
        logger.exception("Knowledge base API retrieval failed: kb_id=%s", kb_id)
        raise BusinessError(
            code=ResponseCode.SERVICE_UNAVAILABLE,
            msg_key="knowledge_base_retrieval_unavailable",
            status_code=503,
        ) from exc

    results = [
        {
            "chunk_id": result.get("chunk_id"),
            "document_id": result.get("document_id"),
            "document_name": result.get("document_name"),
            "content": result.get("content") or "",
            "score": float(result.get("score") or 0.0),
        }
        for result in response.results
    ]
    return success(
        data={"results": results, "total": len(results)},
        msg_key="search_completed",
    )


# ============ Knowledge Base Sharing APIs ============


@router.post("/{kb_id}/share", response_model=Response[KnowledgeBaseShareOut])
async def share_knowledge_base(
    kb_id: UUID,
    share_data: KnowledgeBaseShareInput,
    request: Request,
    current_user: User = Depends(require_kb_update),
) -> Any:
    """
    共享知识库给其他团队

    只有知识库所有者团队的管理员可以共享知识库
    """
    kb = (
        await KnowledgeBase.filter(id=kb_id)
        .prefetch_related("team", "created_by")
        .first()
    )
    if not kb:
        raise BusinessError(
            code=ResponseCode.KB_NOT_FOUND,
            msg_key="kb_not_found",
            status_code=404,
        )

    kb_team_id = getattr(kb, "team_id", None) or (
        kb.team.id if hasattr(kb, "team") and kb.team else None
    )
    await check_team_access(kb_team_id, current_user, require_admin=True)

    target_team = await Team.filter(id=share_data.team_id).first()
    if not target_team:
        raise BusinessError(
            code=ResponseCode.TEAM_NOT_FOUND,
            msg_key="team_not_found",
            status_code=404,
        )

    kb_visibility = getattr(kb, "visibility", KnowledgeBaseVisibility.TEAM.value)
    if kb_visibility == KnowledgeBaseVisibility.PRIVATE.value:
        raise BusinessError(
            code=ResponseCode.BAD_REQUEST,
            msg_key="private_kb_cannot_be_shared",
            status_code=400,
        )

    if kb_team_id == share_data.team_id:
        raise BusinessError(
            code=ResponseCode.BAD_REQUEST,
            msg_key="kb_cannot_share_to_own_team",
            status_code=400,
        )

    existing_share = await KnowledgeBaseShare.filter(
        knowledge_base_id=kb_id, shared_with_team_id=share_data.team_id
    ).first()

    if existing_share:
        raise BusinessError(
            code=ResponseCode.DUPLICATE_NAME,
            msg_key="kb_already_shared",
            status_code=400,
        )

    share = await KnowledgeBaseShare.create(
        knowledge_base_id=kb_id,
        shared_with_team_id=share_data.team_id,
        permission=share_data.permission,
        shared_by_id=current_user.id,
    )

    await share.fetch_related("knowledge_base", "shared_with_team", "shared_by")

    await AuditLogService.log(
        user=current_user,
        action="share_knowledge_base",
        resource_type="knowledge_base",
        resource_id=kb_id,
        resource_name=kb.name,
        operation="create",
        status="success",
        request=request,
        metadata={
            "team_id": str(kb_team_id),
            "shared_with_team_id": str(share_data.team_id),
            "permission": (
                share_data.permission.value
                if hasattr(share_data.permission, "value")
                else str(share_data.permission)
            ),
        },
        changes={"after": AuditLogService.snapshot(share, "knowledge_base_share")},
    )

    return success(
        data=KnowledgeBaseShareOut(
            id=share.id,
            knowledge_base_id=share.knowledge_base_id,
            knowledge_base_name=share.knowledge_base.name,
            shared_with_team_id=share.shared_with_team_id,
            shared_with_team_name=share.shared_with_team.name,
            permission=KnowledgeBaseSharePermission(share.permission),
            shared_by_id=share.shared_by_id,
            shared_by_name=share.shared_by.username if share.shared_by else "",
            shared_at=share.shared_at,
        ).model_dump(),
        msg_key="kb_shared_successfully",
    )


@router.get("/{kb_id}/shares", response_model=Response[KnowledgeBaseShareListOut])
async def list_knowledge_base_shares(
    kb_id: UUID,
    current_user: User = Depends(require_kb_read),
) -> Any:
    """
    获取知识库的共享列表

    只有知识库所有者团队的成员可以查看
    """
    kb = await KnowledgeBase.filter(id=kb_id).prefetch_related("team").first()
    if not kb:
        raise BusinessError(
            code=ResponseCode.KB_NOT_FOUND,
            msg_key="kb_not_found",
            status_code=404,
        )

    kb_team_id = getattr(kb, "team_id", None) or (
        kb.team.id if hasattr(kb, "team") and kb.team else None
    )
    await check_team_access(kb_team_id, current_user)

    shares = (
        await KnowledgeBaseShare.filter(knowledge_base_id=kb_id)
        .prefetch_related("knowledge_base", "shared_with_team", "shared_by")
        .order_by("-shared_at")
    )

    share_list = [
        KnowledgeBaseShareOut(
            id=share.id,
            knowledge_base_id=share.knowledge_base_id,
            knowledge_base_name=share.knowledge_base.name,
            shared_with_team_id=share.shared_with_team_id,
            shared_with_team_name=share.shared_with_team.name,
            permission=KnowledgeBaseSharePermission(share.permission),
            shared_by_id=share.shared_by_id,
            shared_by_name=share.shared_by.username if share.shared_by else "",
            shared_at=share.shared_at,
        )
        for share in shares
    ]

    return success(
        data=KnowledgeBaseShareListOut(
            shares=share_list,
            total=len(share_list),
        ).model_dump()
    )


@router.delete("/{kb_id}/share/{team_id}", response_model=Response[None])
async def unshare_knowledge_base(
    kb_id: UUID,
    team_id: UUID,
    request: Request,
    current_user: User = Depends(require_kb_delete),
) -> Any:
    """
    取消知识库共享

    只有知识库所有者团队的管理员可以取消共享
    """
    kb = await KnowledgeBase.filter(id=kb_id).first()
    if not kb:
        raise BusinessError(
            code=ResponseCode.KB_NOT_FOUND,
            msg_key="kb_not_found",
            status_code=404,
        )

    kb_team_id = getattr(kb, "team_id", None) or (
        kb.team.id if hasattr(kb, "team") and kb.team else None
    )
    await check_team_access(kb_team_id, current_user, require_admin=True)

    share = await KnowledgeBaseShare.filter(
        knowledge_base_id=kb_id, shared_with_team_id=team_id
    ).first()

    if not share:
        raise BusinessError(
            code=ResponseCode.NOT_FOUND,
            msg_key="kb_share_not_found",
            status_code=404,
        )

    audit_before = AuditLogService.snapshot(share, "knowledge_base_share")
    await share.delete()

    await AuditLogService.log(
        user=current_user,
        action="unshare_knowledge_base",
        resource_type="knowledge_base",
        resource_id=kb_id,
        resource_name=kb.name,
        operation="delete",
        status="success",
        request=request,
        changes={"before": audit_before},
        metadata={
            "team_id": str(kb_team_id),
            "unshared_from_team_id": str(team_id),
        },
    )

    return success(
        data=None,
        msg_key="kb_unshared_successfully",
    )
