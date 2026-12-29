"""Stage 3 Knowledge Base management and document authoring tools for Colsland Bot."""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Any
from uuid import UUID

from tortoise.expressions import Q

from app.api.v1.endpoints import knowledge_bases as kb_api
from app.core.network_security import (
    get_ssrf_allowed_targets,
    validate_external_http_url,
)
from app.models.feishu_knowledge import FeishuKnowledgeSource
from app.models.knowledge_base import (
    Document,
    DocumentStatus,
    DocumentType,
    KnowledgeBase,
    KnowledgeBaseShare,
    KnowledgeBaseSharePermission,
    KnowledgeBaseVisibility,
)
from app.models.user import Team
from app.schemas.knowledge_base import KnowledgeBaseSettings
from app.schemas.response import BusinessError, ResponseCode
from app.services.audit_log import AuditLogService
from app.services.colsland_bot_platform_tools import (
    BotPlatformApprovalPlan,
    BotPlatformToolContext,
    BotPlatformToolSpec,
    register_bot_platform_tool,
)
from app.services.document_processor import document_processor
from app.services.lexical_store import delete_document as delete_lexical_document
from app.services.vector_store import VectorStore

logger = logging.getLogger(__name__)

GROUP_KB = "KnowledgeBase"
_VALID_VISIBILITIES = frozenset(v.value for v in KnowledgeBaseVisibility)
_VALID_SHARE_PERMISSIONS = frozenset(p.value for p in KnowledgeBaseSharePermission)
_VALID_SHARE_ACTIONS = frozenset({"share", "unshare"})
_VALID_ADD_MODES = frozenset({"text", "markdown", "url"})
_MAX_INLINE_CONTENT_BYTES = 2 * 1024 * 1024
_RECHUNK_STAGING_STATUS = "rechunk_staging"


def _enum_str(value: Any) -> str:
    return str(getattr(value, "value", value))


def _iso_or_none(value: Any) -> str | None:
    if value is None:
        return None
    return value.isoformat() if hasattr(value, "isoformat") else str(value)


def _json_default(value: Any) -> str:
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return str(value)


def _parse_uuid(raw: Any, *, field_name: str) -> UUID:
    if not isinstance(raw, str) or not raw.strip():
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="validation_error",
            data={"field": field_name, "detail": "must be a valid UUID string"},
        )
    try:
        return UUID(raw.strip())
    except ValueError as exc:
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="validation_error",
            data={"field": field_name, "detail": "invalid UUID format"},
        ) from exc


def _parse_optional_uuid(raw: Any, *, field_name: str) -> UUID | None:
    if raw is None or raw == "":
        return None
    return _parse_uuid(raw, field_name=field_name)


def _clamp_int(raw: Any, *, default: int, minimum: int, maximum: int) -> int:
    if isinstance(raw, bool):
        return default
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return default
    return max(minimum, min(value, maximum))


def _clean_optional_str(raw: Any) -> str | None:
    if not isinstance(raw, str):
        return None
    stripped = raw.strip()
    return stripped or None


async def _serialize_kb_summary(kb: KnowledgeBase) -> dict[str, Any]:
    return {
        "id": str(kb.id),
        "kb_id": str(kb.id),
        "team_id": str(kb.team_id),
        "name": kb.name,
        "description": kb.description,
        "icon": kb.icon,
        "status": _enum_str(kb.status),
        "visibility": _enum_str(kb.visibility),
        "embedding_model_id": (
            str(kb.embedding_model_id) if kb.embedding_model_id else None
        ),
        "rerank_model_id": str(kb.rerank_model_id) if kb.rerank_model_id else None,
        "embedding_dimension": kb.embedding_dimension,
        "document_count": kb.document_count,
        "total_chunks": kb.total_chunks,
        "total_tokens": kb.total_tokens,
        "settings": kb.settings or {},
        "created_at": _iso_or_none(kb.created_at),
        "updated_at": _iso_or_none(kb.updated_at),
    }


def _serialize_doc_brief(doc: Document) -> dict[str, Any]:
    return {
        "id": str(doc.id),
        "knowledge_base_id": str(doc.knowledge_base_id),
        "name": doc.name,
        "doc_type": _enum_str(doc.doc_type),
        "status": _enum_str(doc.status),
        "file_size": doc.file_size,
        "source_url": doc.source_url,
        "chunk_count": doc.chunk_count,
        "token_count": doc.token_count,
        "error_message": kb_api.serialize_document_error(doc.error_message),
        "created_at": _iso_or_none(doc.created_at),
        "updated_at": _iso_or_none(doc.updated_at),
    }


# ---------------------------------------------------------------------------
# 1. platform_get_kb
# ---------------------------------------------------------------------------


def _get_kb_schema(_user: Any) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "platform_get_kb",
            "description": "Get details, chunking/retrieval settings, and document stats of a knowledge base.",
            "parameters": {
                "type": "object",
                "properties": {
                    "kb_id": {
                        "type": "string",
                        "description": "UUID of the knowledge base.",
                    },
                },
                "required": ["kb_id"],
                "additionalProperties": False,
            },
        },
    }


async def _exec_get_kb(args: dict[str, Any], ctx: BotPlatformToolContext) -> str:
    kb_id = _parse_uuid(args.get("kb_id"), field_name="kb_id")
    kb = await kb_api.check_kb_access(kb_id, ctx.user)
    try:
        await kb_api.check_team_access(kb.team_id, ctx.user)
        can_view_shares = True
    except BusinessError:
        can_view_shares = False
    docs_statuses = (
        await Document.filter(knowledge_base_id=kb.id)
        .exclude(status=_RECHUNK_STAGING_STATUS)
        .values_list("status", flat=True)
    )
    status_counts = {
        DocumentStatus.PENDING.value: 0,
        DocumentStatus.PROCESSING.value: 0,
        DocumentStatus.COMPLETED.value: 0,
        DocumentStatus.ERROR.value: 0,
    }
    for st in docs_statuses:
        status_counts[st] = status_counts.get(st, 0) + 1
    data = await _serialize_kb_summary(kb)
    data["document_status_counts"] = status_counts
    if can_view_shares:
        shares = await KnowledgeBaseShare.filter(
            knowledge_base_id=kb.id
        ).prefetch_related("shared_with_team")
        data["shares"] = [
            {
                "team_id": str(s.shared_with_team_id),
                "team_name": s.shared_with_team.name,
                "permission": _enum_str(s.permission),
            }
            for s in shares
        ]
    return json.dumps(data, ensure_ascii=False, default=_json_default)


# ---------------------------------------------------------------------------
# 2. platform_create_kb
# ---------------------------------------------------------------------------


def _create_kb_schema(_user: Any) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "platform_create_kb",
            "description": "Create a new knowledge base inside a team.",
            "parameters": {
                "type": "object",
                "properties": {
                    "team_id": {
                        "type": "string",
                        "description": "UUID of the owning team.",
                    },
                    "name": {
                        "type": "string",
                        "description": "Unique knowledge base name within the team.",
                    },
                    "description": {
                        "type": "string",
                        "description": "Optional description.",
                    },
                    "icon": {
                        "type": "string",
                        "description": "Optional icon name or emoji.",
                    },
                    "visibility": {
                        "type": "string",
                        "enum": sorted(_VALID_VISIBILITIES),
                        "description": "Visibility: private, team, or public (default private).",
                    },
                    "embedding_model_id": {
                        "type": "string",
                        "description": "Optional authorized embedding model UUID.",
                    },
                    "rerank_model_id": {
                        "type": "string",
                        "description": "Optional authorized rerank model UUID.",
                    },
                    "settings": {
                        "type": "object",
                        "description": "Optional KnowledgeBaseSettings overrides.",
                    },
                },
                "required": ["team_id", "name"],
                "additionalProperties": False,
            },
        },
    }


async def _exec_create_kb(args: dict[str, Any], ctx: BotPlatformToolContext) -> str:
    team_id = _parse_uuid(args.get("team_id"), field_name="team_id")
    name = _clean_optional_str(args.get("name"))
    if not name:
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="validation_error",
            data={"field": "name"},
        )
    visibility = str(args.get("visibility") or KnowledgeBaseVisibility.PRIVATE.value)
    if visibility not in _VALID_VISIBILITIES:
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="validation_error",
            data={"field": "visibility", "allowed": sorted(_VALID_VISIBILITIES)},
        )
    embedding_model_id = _parse_optional_uuid(
        args.get("embedding_model_id"), field_name="embedding_model_id"
    )
    rerank_model_id = _parse_optional_uuid(
        args.get("rerank_model_id"), field_name="rerank_model_id"
    )
    settings_dict = None
    if isinstance(args.get("settings"), dict):
        settings_dict = KnowledgeBaseSettings(**args["settings"]).model_dump()

    team = await kb_api.check_team_access(team_id, ctx.user)
    if await KnowledgeBase.filter(team_id=team.id, name=name).exists():
        raise BusinessError(
            code=ResponseCode.KB_NAME_EXISTS,
            msg_key="kb_name_exists",
        )
    await kb_api.ensure_team_authorized_model(team.id, embedding_model_id, "embedding")
    await kb_api.ensure_team_authorized_model(team.id, rerank_model_id, "rerank")

    kb = await KnowledgeBase.create(
        name=name,
        description=args.get("description"),
        icon=args.get("icon"),
        team=team,
        created_by=ctx.user,
        embedding_model_id=embedding_model_id,
        rerank_model_id=rerank_model_id,
        settings=settings_dict,
        visibility=visibility,
    )
    await AuditLogService.log(
        user=ctx.user,
        action="create_knowledge_base",
        resource_type="knowledge_base",
        resource_id=kb.id,
        resource_name=kb.name,
        operation="create",
        status="success",
        request=None,
        changes=AuditLogService.build_changes(
            {}, AuditLogService.snapshot(kb, "knowledge_base")
        ),
        metadata={"team_id": str(team.id), "source": "colsland_bot"},
    )
    data = await _serialize_kb_summary(kb)
    data["success"] = True
    if embedding_model_id is None:
        data["warnings"] = [
            "embedding_model_id is not set; document indexing will fail until an embedding model is configured."
        ]
    return json.dumps(data, ensure_ascii=False, default=_json_default)


# ---------------------------------------------------------------------------
# 3. platform_update_kb
# ---------------------------------------------------------------------------


def _update_kb_schema(_user: Any) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "platform_update_kb",
            "description": "Update a knowledge base's metadata, visibility, or chunking/retrieval settings.",
            "parameters": {
                "type": "object",
                "properties": {
                    "kb_id": {
                        "type": "string",
                        "description": "UUID of the knowledge base.",
                    },
                    "name": {"type": "string", "description": "New name."},
                    "description": {
                        "type": ["string", "null"],
                        "description": "New description.",
                    },
                    "icon": {"type": ["string", "null"], "description": "New icon."},
                    "visibility": {
                        "type": "string",
                        "enum": sorted(_VALID_VISIBILITIES),
                        "description": "New visibility: private, team, or public.",
                    },
                    "settings": {
                        "type": "object",
                        "description": "Full replacement KnowledgeBaseSettings object (omitted fields fall back to schema defaults).",
                    },
                },
                "required": ["kb_id"],
                "additionalProperties": False,
            },
        },
    }


async def _exec_update_kb(args: dict[str, Any], ctx: BotPlatformToolContext) -> str:
    kb_id = _parse_uuid(args.get("kb_id"), field_name="kb_id")
    kb = await kb_api.check_kb_access(kb_id, ctx.user, require_write=True)
    audit_before = AuditLogService.snapshot(kb, "knowledge_base")
    changed: list[str] = []

    if "name" in args and args["name"] is not None:
        new_name = _clean_optional_str(args["name"])
        if not new_name:
            raise BusinessError(
                code=ResponseCode.VALIDATION_ERROR,
                msg_key="validation_error",
                data={"field": "name"},
            )
        if (
            await KnowledgeBase.filter(team_id=kb.team_id, name=new_name)
            .exclude(id=kb.id)
            .exists()
        ):
            raise BusinessError(
                code=ResponseCode.KB_NAME_EXISTS,
                msg_key="kb_name_exists",
            )
        kb.name = new_name
        changed.append("name")

    if "description" in args:
        kb.description = args["description"]
        changed.append("description")
    if "icon" in args:
        kb.icon = args["icon"]
        changed.append("icon")
    if "visibility" in args and args["visibility"] is not None:
        vis = str(args["visibility"])
        if vis not in _VALID_VISIBILITIES:
            raise BusinessError(
                code=ResponseCode.VALIDATION_ERROR,
                msg_key="validation_error",
                data={"field": "visibility", "allowed": sorted(_VALID_VISIBILITIES)},
            )
        kb.visibility = KnowledgeBaseVisibility(vis)
        changed.append("visibility")
    if "settings" in args and args["settings"] is not None:
        if not isinstance(args["settings"], dict):
            raise BusinessError(
                code=ResponseCode.VALIDATION_ERROR,
                msg_key="validation_error",
                data={"field": "settings", "detail": "must be an object"},
            )
        kb.settings = KnowledgeBaseSettings(**args["settings"]).model_dump()
        changed.append("settings")

    if changed:
        await kb.save()
        await AuditLogService.log(
            user=ctx.user,
            action="update_knowledge_base",
            resource_type="knowledge_base",
            resource_id=kb.id,
            resource_name=kb.name,
            operation="update",
            status="success",
            request=None,
            changes=AuditLogService.build_changes(
                audit_before, AuditLogService.snapshot(kb, "knowledge_base")
            ),
            metadata={"changed": changed, "source": "colsland_bot"},
        )

    data = await _serialize_kb_summary(kb)
    data["success"] = True
    data["changed"] = changed
    return json.dumps(data, ensure_ascii=False, default=_json_default)


# ---------------------------------------------------------------------------
# 4. platform_delete_kb (requires approval)
# ---------------------------------------------------------------------------


def _delete_kb_schema(_user: Any) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "platform_delete_kb",
            "description": (
                "Permanently delete a knowledge base and all its documents/vectors. "
                "Requires explicit user approval."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "kb_id": {
                        "type": "string",
                        "description": "UUID of the knowledge base to delete.",
                    },
                },
                "required": ["kb_id"],
                "additionalProperties": False,
            },
        },
    }


async def _prepare_delete_kb_approval(
    args: dict[str, Any], ctx: BotPlatformToolContext
) -> BotPlatformApprovalPlan:
    kb_id = _parse_uuid(args.get("kb_id"), field_name="kb_id")
    kb = await kb_api.check_kb_access(
        kb_id, ctx.user, require_write=True, allow_owner_write=False
    )
    if await FeishuKnowledgeSource.filter(knowledge_base_id=kb.id).exists():
        raise BusinessError(
            code=ResponseCode.BAD_REQUEST,
            msg_key="feishu_kb_has_sync_sources",
        )
    return BotPlatformApprovalPlan(
        team_id=kb.team_id,
        preview={
            "kb_id": str(kb.id),
            "name": kb.name,
            "document_count": kb.document_count,
            "total_chunks": kb.total_chunks,
        },
    )


async def _exec_delete_kb(args: dict[str, Any], ctx: BotPlatformToolContext) -> str:
    kb_id = _parse_uuid(args.get("kb_id"), field_name="kb_id")
    kb = await kb_api.check_kb_access(
        kb_id, ctx.user, require_write=True, allow_owner_write=False
    )
    if await FeishuKnowledgeSource.filter(knowledge_base_id=kb.id).exists():
        raise BusinessError(
            code=ResponseCode.BAD_REQUEST,
            msg_key="feishu_kb_has_sync_sources",
        )
    kb_name = kb.name
    kb_team_id = kb.team_id
    deleted_chunks = kb.total_chunks
    audit_before = AuditLogService.snapshot(kb, "knowledge_base")

    from app.models.wechat_knowledge import WeChatKnowledgeItem
    from app.services.wechat_cleanup import delete_collection_originals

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

    docs = await Document.filter(knowledge_base_id=kb.id).all()
    vector_store = VectorStore()
    try:
        await vector_store.delete_kb_vectors(kb.id)
    except Exception:
        logger.exception("Failed to delete Qdrant vectors for knowledge base %s", kb.id)
    for doc in docs:
        try:
            await delete_lexical_document(doc.id, kb_team_id)
        except Exception:
            logger.exception("Failed to delete lexical rows for document %s", doc.id)
        try:
            await document_processor.delete_media_assets(kb.id, doc.id)
            pointer = (doc.metadata or {}).get("media_storage_document_id")
            if pointer:
                try:
                    pointer_id = UUID(str(pointer))
                except (ValueError, TypeError):
                    pointer_id = None
                if pointer_id and pointer_id != doc.id:
                    await document_processor.delete_media_assets(kb.id, pointer_id)
            if doc.file_path:
                await document_processor.delete_file(doc.file_path)
        except Exception:
            logger.exception("Failed to delete stored files for document %s", doc.id)

    deleted_docs = len(docs)
    payload = {
        "success": True,
        "kb_id": str(kb_id),
        "name": kb_name,
        "deleted_documents": deleted_docs,
        "deleted_chunks": deleted_chunks,
    }
    await kb.delete()
    await AuditLogService.log(
        user=ctx.user,
        action="delete_knowledge_base",
        resource_type="knowledge_base",
        resource_id=kb_id,
        resource_name=kb_name,
        operation="delete",
        status="success",
        request=None,
        changes=AuditLogService.build_changes(audit_before, {}),
        metadata={"deleted_documents": deleted_docs, "source": "colsland_bot"},
    )
    return json.dumps(payload, ensure_ascii=False)


# ---------------------------------------------------------------------------
# 5. platform_share_kb (requires approval)
# ---------------------------------------------------------------------------


def _share_kb_schema(_user: Any) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "platform_share_kb",
            "description": (
                "Share or unshare a non-private knowledge base with another team. "
                "Requires owning team admin role and explicit user approval."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "kb_id": {
                        "type": "string",
                        "description": "UUID of the knowledge base.",
                    },
                    "target_team_id": {
                        "type": "string",
                        "description": "UUID of the target team.",
                    },
                    "action": {
                        "type": "string",
                        "enum": sorted(_VALID_SHARE_ACTIONS),
                        "description": "share or unshare (default share).",
                    },
                    "permission": {
                        "type": "string",
                        "enum": sorted(_VALID_SHARE_PERMISSIONS),
                        "description": "Permission level when sharing. Only valid value: read_only (default read_only).",
                    },
                },
                "required": ["kb_id", "target_team_id"],
                "additionalProperties": False,
            },
        },
    }


async def _validate_share_kb_args(
    args: dict[str, Any], ctx: BotPlatformToolContext
) -> tuple[KnowledgeBase, Team, str, str]:
    kb_id = _parse_uuid(args.get("kb_id"), field_name="kb_id")
    target_team_id = _parse_uuid(
        args.get("target_team_id"), field_name="target_team_id"
    )
    action = str(args.get("action") or "share").strip().lower()
    if action not in _VALID_SHARE_ACTIONS:
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="validation_error",
            data={"field": "action", "allowed": sorted(_VALID_SHARE_ACTIONS)},
        )
    permission = (
        str(args.get("permission") or KnowledgeBaseSharePermission.READ_ONLY.value)
        .strip()
        .lower()
    )
    if permission not in _VALID_SHARE_PERMISSIONS:
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="validation_error",
            data={"field": "permission", "allowed": sorted(_VALID_SHARE_PERMISSIONS)},
        )
    kb = await KnowledgeBase.get_or_none(id=kb_id)
    if kb is None:
        raise BusinessError(
            code=ResponseCode.KB_NOT_FOUND,
            msg_key="kb_not_found",
            status_code=404,
        )
    await kb_api.check_team_access(kb.team_id, ctx.user, require_admin=True)
    target_team = await Team.get_or_none(id=target_team_id)
    if target_team is None:
        raise BusinessError(
            code=ResponseCode.TEAM_NOT_FOUND,
            msg_key="team_not_found",
            status_code=404,
        )
    if action == "share":
        if _enum_str(kb.visibility) == KnowledgeBaseVisibility.PRIVATE.value:
            raise BusinessError(
                code=ResponseCode.BAD_REQUEST,
                msg_key="private_kb_cannot_be_shared",
                status_code=400,
            )
        if kb.team_id == target_team.id:
            raise BusinessError(
                code=ResponseCode.BAD_REQUEST,
                msg_key="kb_cannot_share_to_own_team",
                status_code=400,
            )
    return kb, target_team, action, permission


async def _prepare_share_kb_approval(
    args: dict[str, Any], ctx: BotPlatformToolContext
) -> BotPlatformApprovalPlan:
    kb, target_team, action, permission = await _validate_share_kb_args(args, ctx)
    return BotPlatformApprovalPlan(
        team_id=kb.team_id,
        preview={
            "kb_id": str(kb.id),
            "kb_name": kb.name,
            "target_team_id": str(target_team.id),
            "target_team_name": target_team.name,
            "action": action,
            "permission": permission if action == "share" else None,
        },
    )


async def _exec_share_kb(args: dict[str, Any], ctx: BotPlatformToolContext) -> str:
    kb, target_team, action, permission = await _validate_share_kb_args(args, ctx)
    if action == "share":
        existing = await KnowledgeBaseShare.filter(
            knowledge_base_id=kb.id, shared_with_team_id=target_team.id
        ).first()
        if existing is not None:
            raise BusinessError(
                code=ResponseCode.DUPLICATE_NAME,
                msg_key="kb_already_shared",
                status_code=400,
            )
        share = await KnowledgeBaseShare.create(
            knowledge_base_id=kb.id,
            shared_with_team_id=target_team.id,
            permission=permission,
            shared_by_id=ctx.user.id,
        )
        await AuditLogService.log(
            user=ctx.user,
            action="share_knowledge_base",
            resource_type="knowledge_base",
            resource_id=kb.id,
            resource_name=kb.name,
            operation="create",
            status="success",
            request=None,
            changes=AuditLogService.build_changes(
                {}, AuditLogService.snapshot(share, "knowledge_base_share")
            ),
            metadata={
                "shared_with_team_id": str(target_team.id),
                "source": "colsland_bot",
            },
        )
        return json.dumps(
            {
                "success": True,
                "action": "share",
                "kb_id": str(kb.id),
                "target_team_id": str(target_team.id),
                "target_team_name": target_team.name,
                "permission": permission,
            },
            ensure_ascii=False,
        )

    share = await KnowledgeBaseShare.filter(
        knowledge_base_id=kb.id, shared_with_team_id=target_team.id
    ).first()
    if share is None:
        raise BusinessError(
            code=ResponseCode.NOT_FOUND,
            msg_key="kb_share_not_found",
            status_code=404,
        )
    audit_before = AuditLogService.snapshot(share, "knowledge_base_share")
    await share.delete()
    await AuditLogService.log(
        user=ctx.user,
        action="unshare_knowledge_base",
        resource_type="knowledge_base",
        resource_id=kb.id,
        resource_name=kb.name,
        operation="delete",
        status="success",
        request=None,
        changes=AuditLogService.build_changes(audit_before, {}),
        metadata={"shared_with_team_id": str(target_team.id), "source": "colsland_bot"},
    )
    return json.dumps(
        {
            "success": True,
            "action": "unshare",
            "kb_id": str(kb.id),
            "target_team_id": str(target_team.id),
            "target_team_name": target_team.name,
        },
        ensure_ascii=False,
    )


# ---------------------------------------------------------------------------
# 6. platform_list_kb_documents
# ---------------------------------------------------------------------------


def _list_kb_documents_schema(_user: Any) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "platform_list_kb_documents",
            "description": "List documents and indexing status inside a knowledge base.",
            "parameters": {
                "type": "object",
                "properties": {
                    "kb_id": {
                        "type": "string",
                        "description": "UUID of the knowledge base.",
                    },
                    "status": {
                        "type": "string",
                        "description": "Optional status filter (pending, processing, completed, error).",
                    },
                    "search": {
                        "type": "string",
                        "description": "Optional filename/name substring filter.",
                    },
                    "limit": {
                        "type": "integer",
                        "description": "Max documents to return (1-100, default 20).",
                    },
                    "offset": {
                        "type": "integer",
                        "description": "Zero-based pagination offset (continue with next_offset).",
                    },
                },
                "required": ["kb_id"],
                "additionalProperties": False,
            },
        },
    }


async def _exec_list_kb_documents(
    args: dict[str, Any], ctx: BotPlatformToolContext
) -> str:
    kb_id = _parse_uuid(args.get("kb_id"), field_name="kb_id")
    await kb_api.check_kb_access(kb_id, ctx.user)
    limit = _clamp_int(args.get("limit"), default=20, minimum=1, maximum=100)
    offset = _clamp_int(args.get("offset"), default=0, minimum=0, maximum=100_000)
    status = _clean_optional_str(args.get("status"))
    search = _clean_optional_str(args.get("search"))

    query = Document.filter(knowledge_base_id=kb_id).exclude(
        status=_RECHUNK_STAGING_STATUS
    )
    if status:
        query = query.filter(status=status)
    if search:
        query = query.filter(
            Q(name__icontains=search) | Q(source_url__icontains=search)
        )

    total = await query.count()
    docs = await query.order_by("-created_at").offset(offset).limit(limit)
    items = [_serialize_doc_brief(doc) for doc in docs]
    consumed = offset + len(items)
    has_more = consumed < total
    return json.dumps(
        {
            "kb_id": str(kb_id),
            "total": total,
            "offset": offset,
            "limit": limit,
            "has_more": has_more,
            "next_offset": consumed if has_more else None,
            "filters_applied": {"status": status, "search": search},
            "items": items,
        },
        ensure_ascii=False,
    )


# ---------------------------------------------------------------------------
# 7. platform_add_kb_document
# ---------------------------------------------------------------------------


def _add_kb_document_schema(_user: Any) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "platform_add_kb_document",
            "description": (
                "Add a document to a knowledge base from inline text, markdown, or a public URL "
                "(SSRF-validated). Optionally dispatches async chunking/indexing."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "kb_id": {
                        "type": "string",
                        "description": "UUID of the knowledge base.",
                    },
                    "mode": {
                        "type": "string",
                        "enum": sorted(_VALID_ADD_MODES),
                        "description": "Input source: text, markdown, or url.",
                    },
                    "name": {"type": "string", "description": "Document display name."},
                    "content": {
                        "type": "string",
                        "description": "Inline text/markdown content (for mode text/markdown).",
                    },
                    "source_url": {
                        "type": "string",
                        "description": "Public HTTP/HTTPS URL (for mode url).",
                    },
                    "auto_process": {
                        "type": "boolean",
                        "description": "If true, immediately dispatch async chunking & embedding (default false).",
                    },
                },
                "required": ["kb_id", "mode", "name"],
                "additionalProperties": False,
            },
        },
    }


async def _exec_add_kb_document(
    args: dict[str, Any], ctx: BotPlatformToolContext
) -> str:
    kb_id = _parse_uuid(args.get("kb_id"), field_name="kb_id")
    mode = str(args.get("mode") or "").strip().lower()
    if mode not in _VALID_ADD_MODES:
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="validation_error",
            data={"field": "mode", "allowed": sorted(_VALID_ADD_MODES)},
        )
    name = _clean_optional_str(args.get("name"))
    if not name:
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="validation_error",
            data={"field": "name"},
        )
    kb = await kb_api.check_kb_access(kb_id, ctx.user, require_write=True)
    auto_process = bool(args.get("auto_process", False))

    if mode == "url":
        raw_url = _clean_optional_str(args.get("source_url"))
        if not raw_url:
            raise BusinessError(
                code=ResponseCode.VALIDATION_ERROR,
                msg_key="source_url_required",
            )
        allowlist = await get_ssrf_allowed_targets()
        validated_url = await asyncio.to_thread(
            validate_external_http_url, raw_url, allowlist=allowlist
        )
        doc = await Document.create(
            knowledge_base=kb,
            name=name,
            doc_type=DocumentType.URL.value,
            source_url=str(validated_url),
            status=DocumentStatus.PENDING.value,
            uploaded_by=ctx.user,
        )
        action = "add_url_document"
    else:
        content = args.get("content")
        if not isinstance(content, str) or not content.strip():
            raise BusinessError(
                code=ResponseCode.VALIDATION_ERROR,
                msg_key="validation_error",
                data={"field": "content", "detail": "non-empty string required"},
            )
        content_bytes = content.encode("utf-8")
        if len(content_bytes) > _MAX_INLINE_CONTENT_BYTES:
            raise BusinessError(
                code=ResponseCode.VALIDATION_ERROR,
                msg_key="file_too_large",
            )
        ext = ".md" if mode == "markdown" else ".txt"
        filename = name if name.lower().endswith(ext) else f"{name}{ext}"
        file_path = document_processor.get_storage_path(kb.id, filename)
        await document_processor.save_file(content_bytes, file_path)
        doc_type = (
            DocumentType.MD.value if mode == "markdown" else DocumentType.TXT.value
        )
        doc = await Document.create(
            knowledge_base=kb,
            name=filename,
            doc_type=doc_type,
            file_path=file_path,
            file_size=len(content_bytes),
            status=DocumentStatus.PENDING.value,
            uploaded_by=ctx.user,
        )
        action = "upload_document"

    kb.document_count += 1
    await kb.save(update_fields=["document_count"])

    task_dispatched = False
    if auto_process:
        from app.tasks.knowledge_base import process_document_task

        await kb_api._dispatch_document_task(
            doc,
            process_document_task,
            str(doc.id),
            status=DocumentStatus.PROCESSING.value,
        )
        task_dispatched = True

    await AuditLogService.log(
        user=ctx.user,
        action=action,
        resource_type="document",
        resource_id=doc.id,
        resource_name=doc.name,
        operation="create",
        status="success",
        request=None,
        changes=AuditLogService.build_changes(
            {}, AuditLogService.snapshot(doc, "document")
        ),
        metadata={"kb_id": str(kb.id), "mode": mode, "source": "colsland_bot"},
    )
    data = _serialize_doc_brief(doc)
    data["success"] = True
    data["task_dispatched"] = task_dispatched
    if doc.name != name:
        data["original_name"] = name
    if not task_dispatched:
        data["next_action_hint"] = (
            "Call platform_reindex_kb_document with kb_id and doc_id to chunk and index this document."
        )
    return json.dumps(data, ensure_ascii=False)


# ---------------------------------------------------------------------------
# 8. platform_reindex_kb_document
# ---------------------------------------------------------------------------


def _reindex_kb_document_schema(_user: Any) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "platform_reindex_kb_document",
            "description": "Dispatch async re-chunking and re-embedding for a knowledge base document.",
            "parameters": {
                "type": "object",
                "properties": {
                    "kb_id": {
                        "type": "string",
                        "description": "UUID of the knowledge base.",
                    },
                    "doc_id": {
                        "type": "string",
                        "description": "UUID of the document.",
                    },
                },
                "required": ["kb_id", "doc_id"],
                "additionalProperties": False,
            },
        },
    }


async def _exec_reindex_kb_document(
    args: dict[str, Any], ctx: BotPlatformToolContext
) -> str:
    kb_id = _parse_uuid(args.get("kb_id"), field_name="kb_id")
    doc_id = _parse_uuid(args.get("doc_id"), field_name="doc_id")
    kb = await kb_api.check_kb_access(kb_id, ctx.user, require_write=True)
    doc = await Document.filter(id=doc_id, knowledge_base_id=kb_id).first()
    if doc is None:
        raise BusinessError(
            code=ResponseCode.DOCUMENT_NOT_FOUND,
            msg_key="document_not_found",
            status_code=404,
        )
    kb_api.ensure_document_is_locally_managed(doc)
    if doc.status == DocumentStatus.PROCESSING.value:
        raise BusinessError(
            code=ResponseCode.DOCUMENT_PROCESSING,
            msg_key="document_processing",
        )
    old_task_id = (doc.metadata or {}).get("task_id")
    if old_task_id and doc.status in [
        DocumentStatus.PENDING.value,
        DocumentStatus.PROCESSING.value,
    ]:
        try:
            from app.core.celery import celery_app

            celery_app.control.revoke(old_task_id, terminate=True)
            logger.info("Revoked Celery task %s for document %s", old_task_id, doc.id)
        except Exception as exc:
            logger.warning(
                "Failed to revoke Celery task %s for document %s: %s",
                old_task_id,
                doc.id,
                exc,
            )
    if kb.embedding_model_id is None:
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="validation_error",
            data={
                "field": "embedding_model_id",
                "detail": (
                    "Knowledge base has no embedding_model_id configured; "
                    "configure an embedding model before indexing documents."
                ),
            },
        )
    audit_before = AuditLogService.snapshot(doc, "document")

    if doc.status == DocumentStatus.COMPLETED.value:
        from app.tasks.knowledge_base import rechunk_document_task

        doc_meta = doc.metadata or {}
        kb_settings = kb.settings or {}
        await kb_api._dispatch_document_task(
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
    else:
        from app.tasks.knowledge_base import process_document_task

        await kb_api._dispatch_document_task(
            doc,
            process_document_task,
            str(doc.id),
            status=DocumentStatus.PROCESSING.value,
        )

    await AuditLogService.log(
        user=ctx.user,
        action="reprocess_document",
        resource_type="document",
        resource_id=doc.id,
        resource_name=doc.name,
        operation="update",
        status="success",
        request=None,
        changes=AuditLogService.build_changes(
            audit_before, AuditLogService.snapshot(doc, "document")
        ),
        metadata={"kb_id": str(kb_id), "source": "colsland_bot"},
    )
    data = _serialize_doc_brief(doc)
    data["success"] = True
    data["task_dispatched"] = True
    return json.dumps(data, ensure_ascii=False)


# ---------------------------------------------------------------------------
# 9. platform_delete_kb_document (requires approval)
# ---------------------------------------------------------------------------


def _delete_kb_document_schema(_user: Any) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "platform_delete_kb_document",
            "description": (
                "Permanently delete a document and its chunks/vectors from a knowledge base. "
                "Requires explicit user approval."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "kb_id": {
                        "type": "string",
                        "description": "UUID of the knowledge base.",
                    },
                    "doc_id": {
                        "type": "string",
                        "description": "UUID of the document to delete.",
                    },
                },
                "required": ["kb_id", "doc_id"],
                "additionalProperties": False,
            },
        },
    }


async def _load_deletable_kb_doc(
    args: dict[str, Any], ctx: BotPlatformToolContext
) -> tuple[KnowledgeBase, Document]:
    kb_id = _parse_uuid(args.get("kb_id"), field_name="kb_id")
    doc_id = _parse_uuid(args.get("doc_id"), field_name="doc_id")
    kb = await kb_api.check_kb_access(kb_id, ctx.user, require_write=True)
    doc = await Document.filter(id=doc_id, knowledge_base_id=kb_id).first()
    if doc is None:
        raise BusinessError(
            code=ResponseCode.DOCUMENT_NOT_FOUND,
            msg_key="document_not_found",
            status_code=404,
        )
    kb_api.ensure_document_is_locally_managed(doc)
    return kb, doc


async def _prepare_delete_kb_document_approval(
    args: dict[str, Any], ctx: BotPlatformToolContext
) -> BotPlatformApprovalPlan:
    kb, doc = await _load_deletable_kb_doc(args, ctx)
    return BotPlatformApprovalPlan(
        team_id=kb.team_id,
        preview={
            "kb_id": str(kb.id),
            "kb_name": kb.name,
            "doc_id": str(doc.id),
            "doc_name": doc.name,
            "doc_type": _enum_str(doc.doc_type),
        },
    )


async def _exec_delete_kb_document(
    args: dict[str, Any], ctx: BotPlatformToolContext
) -> str:
    kb, doc = await _load_deletable_kb_doc(args, ctx)
    doc_id = doc.id
    doc_name = doc.name
    doc_chunks = doc.chunk_count
    doc_tokens = doc.token_count
    audit_before = AuditLogService.snapshot(doc, "document")

    if doc.status in [DocumentStatus.PENDING.value, DocumentStatus.PROCESSING.value]:
        task_id = (doc.metadata or {}).get("task_id")
        if task_id:
            try:
                from app.core.celery import celery_app

                celery_app.control.revoke(task_id, terminate=True)
                logger.info("Revoked Celery task %s for document %s", task_id, doc_id)
            except Exception as exc:
                logger.warning("Failed to revoke Celery task %s: %s", task_id, exc)

    vector_store = VectorStore()
    await vector_store.delete_document_vectors(doc_id)

    await document_processor.delete_media_assets(kb.id, doc_id)
    media_pointer = (doc.metadata or {}).get("media_storage_document_id")
    if media_pointer:
        try:
            pointer_id = UUID(str(media_pointer))
        except (ValueError, TypeError):
            pointer_id = None
        if pointer_id and pointer_id != doc_id:
            await document_processor.delete_media_assets(kb.id, pointer_id)

    if doc.file_path:
        await document_processor.delete_file(doc.file_path)

    if (doc.metadata or {}).get("source") == "wechat":
        from app.services.wechat_cleanup import delete_collection_originals

        await delete_collection_originals(doc)

    await doc.delete()

    kb.document_count = max(0, kb.document_count - 1)
    kb.total_chunks = max(0, kb.total_chunks - doc_chunks)
    kb.total_tokens = max(0, kb.total_tokens - doc_tokens)
    await kb.save(update_fields=["document_count", "total_chunks", "total_tokens"])

    payload = {
        "success": True,
        "kb_id": str(kb.id),
        "doc_id": str(doc_id),
        "name": doc_name,
    }
    await AuditLogService.log(
        user=ctx.user,
        action="delete_document",
        resource_type="document",
        resource_id=doc_id,
        resource_name=doc_name,
        operation="delete",
        status="success",
        request=None,
        changes=AuditLogService.build_changes(audit_before, {}),
        metadata={"kb_id": str(kb.id), "source": "colsland_bot"},
    )
    return json.dumps(payload, ensure_ascii=False)


# ---------------------------------------------------------------------------
# Register Stage 3 KnowledgeBase tools (9 total)
# ---------------------------------------------------------------------------

for _spec in (
    BotPlatformToolSpec(
        name="platform_get_kb",
        group=GROUP_KB,
        display_name_key="tool_platform_get_kb",
        build_schema=_get_kb_schema,
        execute=_exec_get_kb,
        required_permission="kb:read",
        clearable_after_idle=True,
    ),
    BotPlatformToolSpec(
        name="platform_create_kb",
        group=GROUP_KB,
        display_name_key="tool_platform_create_kb",
        build_schema=_create_kb_schema,
        execute=_exec_create_kb,
        required_permission="kb:create",
    ),
    BotPlatformToolSpec(
        name="platform_update_kb",
        group=GROUP_KB,
        display_name_key="tool_platform_update_kb",
        build_schema=_update_kb_schema,
        execute=_exec_update_kb,
        required_permission="kb:update",
    ),
    BotPlatformToolSpec(
        name="platform_delete_kb",
        group=GROUP_KB,
        display_name_key="tool_platform_delete_kb",
        build_schema=_delete_kb_schema,
        execute=_exec_delete_kb,
        required_permission="kb:delete",
        requires_approval=True,
        prepare_approval=_prepare_delete_kb_approval,
    ),
    BotPlatformToolSpec(
        name="platform_share_kb",
        group=GROUP_KB,
        display_name_key="tool_platform_share_kb",
        build_schema=_share_kb_schema,
        execute=_exec_share_kb,
        required_permission="kb:update",
        requires_approval=True,
        prepare_approval=_prepare_share_kb_approval,
    ),
    BotPlatformToolSpec(
        name="platform_list_kb_documents",
        group=GROUP_KB,
        display_name_key="tool_platform_list_kb_documents",
        build_schema=_list_kb_documents_schema,
        execute=_exec_list_kb_documents,
        required_permission="kb:read",
        clearable_after_idle=True,
    ),
    BotPlatformToolSpec(
        name="platform_add_kb_document",
        group=GROUP_KB,
        display_name_key="tool_platform_add_kb_document",
        build_schema=_add_kb_document_schema,
        execute=_exec_add_kb_document,
        required_permission="kb:update",
    ),
    BotPlatformToolSpec(
        name="platform_reindex_kb_document",
        group=GROUP_KB,
        display_name_key="tool_platform_reindex_kb_document",
        build_schema=_reindex_kb_document_schema,
        execute=_exec_reindex_kb_document,
        required_permission="kb:update",
    ),
    BotPlatformToolSpec(
        name="platform_delete_kb_document",
        group=GROUP_KB,
        display_name_key="tool_platform_delete_kb_document",
        build_schema=_delete_kb_document_schema,
        execute=_exec_delete_kb_document,
        required_permission="kb:delete",
        requires_approval=True,
        prepare_approval=_prepare_delete_kb_document_approval,
    ),
):
    register_bot_platform_tool(_spec)
