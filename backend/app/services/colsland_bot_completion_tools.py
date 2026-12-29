"""Completion tools for Colsland Bot closing high/medium-priority API gaps.

Covers 16 tools:
- Admin (1): admin_list_permissions
- AppAuthoring (2): platform_unpublish_workflow, platform_duplicate_workflow
- Authoring (3): platform_list_tool_shares, platform_unshare_tool, platform_duplicate_tool
- KnowledgeBase (4): platform_list_kb_shares, platform_unshare_kb, platform_get_kb_document, platform_get_kb_stats
- Account (5): platform_get_conversation, platform_get_me, platform_update_me, platform_list_memory_relations, platform_delete_memory_relation
- Orchestration (1): platform_get_agent_stats
"""

from __future__ import annotations

import json
from typing import Any
from uuid import UUID

from tortoise.expressions import Q

from app.api.team_access import check_team_access, check_team_permission
from app.api.v1.endpoints import agent_stats as agent_stats_api
from app.api.v1.endpoints import knowledge_bases as kb_api
from app.api.v1.endpoints import tools as tools_api
from app.api.v1.endpoints import workflows as workflows_api
from app.api.workflow_access import check_workflow_access
from app.models.agent import Conversation, Message
from app.models.knowledge_base import Document, KnowledgeBase, KnowledgeBaseShare
from app.models.memory import MemoryRelation
from app.models.tool import Tool, ToolShare
from app.models.user import Permission, Team, User
from app.models.workflow import WorkflowStatus
from app.schemas.response import BusinessError, ResponseCode
from app.services.audit_log import AuditLogService
from app.services.colsland_bot_platform_tools import (
    BotPlatformApprovalPlan,
    BotPlatformToolContext,
    BotPlatformToolSpec,
    register_bot_platform_tool,
)

GROUP_ADMIN = "Admin"
GROUP_APP_AUTHORING = "AppAuthoring"
GROUP_AUTHORING = "Authoring"
GROUP_KB = "KnowledgeBase"
GROUP_ACCOUNT = "Account"
GROUP_ORCHESTRATION = "Orchestration"

_MAX_CONTENT_PREVIEW = 1000
_VALID_LOCALES = {"zh", "en"}
_VALID_STATS_PERIODS = {"24h", "7d", "30d", "all"}


def _parse_uuid(raw: Any, *, field_name: str) -> UUID:
    try:
        return UUID(str(raw).strip())
    except (ValueError, TypeError, AttributeError) as exc:
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="validation_error",
            data={"field": field_name, "detail": "must be a valid UUID"},
        ) from exc


def _clean_optional_str(raw: Any) -> str | None:
    if not isinstance(raw, str):
        return None
    cleaned = raw.strip()
    return cleaned or None


def _clamp_int(raw: Any, *, default: int, minimum: int, maximum: int) -> int:
    if isinstance(raw, bool) or raw is None:
        return default
    try:
        val = int(raw)
    except (ValueError, TypeError):
        return default
    return max(minimum, min(maximum, val))


def _iso_or_none(dt: Any) -> str | None:
    return dt.isoformat() if dt is not None else None


def _enum_str(val: Any) -> str:
    return val.value if hasattr(val, "value") else str(val)


def _resp_dict(data: Any) -> dict[str, Any]:
    if hasattr(data, "model_dump"):
        return data.model_dump()
    return dict(data) if isinstance(data, dict) else {}


def _paginate_meta(
    total: int, offset: int, limit: int, returned: int
) -> dict[str, Any]:
    consumed = offset + returned
    has_more = consumed < total
    return {
        "total": total,
        "offset": offset,
        "limit": limit,
        "has_more": has_more,
        "next_offset": consumed if has_more else None,
    }


def _round_floats(value: Any, ndigits: int = 4) -> Any:
    if isinstance(value, float):
        return round(value, ndigits)
    if isinstance(value, dict):
        return {k: _round_floats(v, ndigits) for k, v in value.items()}
    if isinstance(value, list):
        return [_round_floats(v, ndigits) for v in value]
    return value


def _truncate_text(
    value: str | None, max_len: int = _MAX_CONTENT_PREVIEW
) -> str | None:
    if value is None or len(value) <= max_len:
        return value
    return f"{value[:max_len]}..."


# ---------------------------------------------------------------------------
# 1. admin_list_permissions
# ---------------------------------------------------------------------------


def _list_permissions_schema(_user: Any) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "admin_list_permissions",
            "description": (
                "List registered platform permission codes and scopes (read-only, admin). "
                "Use before creating or updating roles so permission codes are exact."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "scope": {
                        "type": "string",
                        "description": "Optional permission scope filter (e.g. user, kb, team).",
                    },
                    "search": {
                        "type": "string",
                        "description": "Optional substring filter matching code or description.",
                    },
                    "limit": {
                        "type": "integer",
                        "description": "Max items (1-200, default 100).",
                    },
                    "offset": {
                        "type": "integer",
                        "description": "Zero-based pagination offset (continue with next_offset).",
                    },
                },
                "additionalProperties": False,
            },
        },
    }


async def _exec_list_permissions(
    args: dict[str, Any], _ctx: BotPlatformToolContext
) -> str:
    limit = _clamp_int(args.get("limit"), default=100, minimum=1, maximum=200)
    offset = _clamp_int(args.get("offset"), default=0, minimum=0, maximum=100_000)
    scope = _clean_optional_str(args.get("scope"))
    search = _clean_optional_str(args.get("search"))

    query = Permission.all()
    if scope:
        query = query.filter(scope=scope)
    if search:
        query = query.filter(
            Q(code__icontains=search) | Q(description__icontains=search)
        )
    total = await query.count()
    rows = await query.order_by("scope", "code").offset(offset).limit(limit)
    items = [
        {
            "id": str(row.id),
            "scope": row.scope,
            "code": row.code,
            "description": row.description,
            "is_system": bool(row.is_system),
        }
        for row in rows
    ]
    return json.dumps(
        {
            **_paginate_meta(total, offset, limit, len(items)),
            "filters_applied": {"scope": scope, "search": search},
            "items": items,
        },
        ensure_ascii=False,
    )


# ---------------------------------------------------------------------------
# 2. platform_unpublish_workflow (requires approval)
# ---------------------------------------------------------------------------


def _unpublish_workflow_schema(_user: Any) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "platform_unpublish_workflow",
            "description": "Unpublish a published workflow back to draft status. Requires explicit user approval.",
            "parameters": {
                "type": "object",
                "properties": {
                    "workflow_id": {
                        "type": "string",
                        "description": "UUID of the workflow.",
                    },
                },
                "required": ["workflow_id"],
                "additionalProperties": False,
            },
        },
    }


async def _prepare_unpublish_workflow_approval(
    args: dict[str, Any], ctx: BotPlatformToolContext
) -> BotPlatformApprovalPlan:
    workflow_id = _parse_uuid(args.get("workflow_id"), field_name="workflow_id")
    wf = await check_workflow_access(workflow_id, ctx.user, require_write=True)
    await check_team_permission(wf.team_id, ctx.user, "workflow:publish")
    return BotPlatformApprovalPlan(
        team_id=wf.team_id,
        preview={
            "workflow_id": str(wf.id),
            "name": wf.name,
            "current_status": _enum_str(wf.status),
            "target_status": WorkflowStatus.DRAFT.value,
        },
    )


async def _exec_unpublish_workflow(
    args: dict[str, Any], ctx: BotPlatformToolContext
) -> str:
    workflow_id = _parse_uuid(args.get("workflow_id"), field_name="workflow_id")
    wf = await check_workflow_access(workflow_id, ctx.user, require_write=True)
    await check_team_permission(wf.team_id, ctx.user, "workflow:publish")
    resp = await workflows_api.unpublish_workflow(
        workflow_id=workflow_id,
        request=None,  # type: ignore[arg-type]
        current_user=ctx.user,
    )
    data = _resp_dict(resp["data"])
    return json.dumps(
        {
            "id": str(data.get("id", wf.id)),
            "name": data.get("name", wf.name),
            "status": _enum_str(data.get("status", WorkflowStatus.DRAFT)),
        },
        ensure_ascii=False,
    )


# ---------------------------------------------------------------------------
# 3. platform_duplicate_workflow
# ---------------------------------------------------------------------------


def _duplicate_workflow_schema(_user: Any) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "platform_duplicate_workflow",
            "description": "Duplicate an existing workflow into a new draft copy in the same team.",
            "parameters": {
                "type": "object",
                "properties": {
                    "workflow_id": {
                        "type": "string",
                        "description": "UUID of the workflow to copy.",
                    },
                },
                "required": ["workflow_id"],
                "additionalProperties": False,
            },
        },
    }


async def _exec_duplicate_workflow(
    args: dict[str, Any], ctx: BotPlatformToolContext
) -> str:
    workflow_id = _parse_uuid(args.get("workflow_id"), field_name="workflow_id")
    resp = await workflows_api.duplicate_workflow(
        workflow_id=workflow_id,
        request=None,  # type: ignore[arg-type]
        current_user=ctx.user,
    )
    data = _resp_dict(resp["data"])
    return json.dumps(
        {
            "source_workflow_id": str(workflow_id),
            "id": str(data.get("id")),
            "name": data.get("name"),
            "status": _enum_str(data.get("status")),
        },
        ensure_ascii=False,
    )


# ---------------------------------------------------------------------------
# 4-6. Tool shares & duplicate
# ---------------------------------------------------------------------------


def _list_tool_shares_schema(_user: Any) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "platform_list_tool_shares",
            "description": "List teams a custom tool is currently shared with (owner team members only).",
            "parameters": {
                "type": "object",
                "properties": {
                    "tool_id": {
                        "type": "string",
                        "description": "UUID of the custom tool.",
                    },
                    "limit": {
                        "type": "integer",
                        "description": "Max items (1-100, default 50).",
                    },
                    "offset": {
                        "type": "integer",
                        "description": "Zero-based pagination offset (continue with next_offset).",
                    },
                },
                "required": ["tool_id"],
                "additionalProperties": False,
            },
        },
    }


async def _exec_list_tool_shares(
    args: dict[str, Any], ctx: BotPlatformToolContext
) -> str:
    tool_id = _parse_uuid(args.get("tool_id"), field_name="tool_id")
    limit = _clamp_int(args.get("limit"), default=50, minimum=1, maximum=100)
    offset = _clamp_int(args.get("offset"), default=0, minimum=0, maximum=100_000)
    tool = await Tool.filter(id=tool_id).first()
    if tool is None:
        raise BusinessError(
            code=ResponseCode.NOT_FOUND,
            msg_key="tool_not_found",
            status_code=404,
        )
    await check_team_access(tool.team_id, ctx.user)
    query = ToolShare.filter(tool_id=tool.id).prefetch_related("shared_with_team")
    total = await query.count()
    rows = await query.order_by("-shared_at").offset(offset).limit(limit)
    items = [
        {
            "id": str(row.id),
            "team_id": str(row.shared_with_team_id),
            "team_name": row.shared_with_team.name if row.shared_with_team else None,
            "permission": _enum_str(row.permission),
            "shared_at": _iso_or_none(row.shared_at),
        }
        for row in rows
    ]
    return json.dumps(
        {
            "tool_id": str(tool.id),
            "tool_name": tool.name,
            **_paginate_meta(total, offset, limit, len(items)),
            "items": items,
        },
        ensure_ascii=False,
    )


def _unshare_tool_schema(_user: Any) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "platform_unshare_tool",
            "description": "Revoke a custom tool's share with another team. Requires explicit user approval.",
            "parameters": {
                "type": "object",
                "properties": {
                    "tool_id": {"type": "string", "description": "UUID of the tool."},
                    "team_id": {
                        "type": "string",
                        "description": "UUID of the target team to unshare from.",
                    },
                },
                "required": ["tool_id", "team_id"],
                "additionalProperties": False,
            },
        },
    }


async def _prepare_unshare_tool_approval(
    args: dict[str, Any], ctx: BotPlatformToolContext
) -> BotPlatformApprovalPlan:
    tool_id = _parse_uuid(args.get("tool_id"), field_name="tool_id")
    target_team_id = _parse_uuid(args.get("team_id"), field_name="team_id")
    tool = await Tool.filter(id=tool_id).first()
    if tool is None:
        raise BusinessError(
            code=ResponseCode.NOT_FOUND,
            msg_key="tool_not_found",
            status_code=404,
        )
    await check_team_access(tool.team_id, ctx.user, require_admin=True)
    target_team = await Team.get_or_none(id=target_team_id)
    return BotPlatformApprovalPlan(
        team_id=tool.team_id,
        preview={
            "tool_id": str(tool.id),
            "tool_name": tool.name,
            "target_team_id": str(target_team_id),
            "target_team_name": target_team.name if target_team else None,
        },
    )


async def _exec_unshare_tool(args: dict[str, Any], ctx: BotPlatformToolContext) -> str:
    tool_id = _parse_uuid(args.get("tool_id"), field_name="tool_id")
    target_team_id = _parse_uuid(args.get("team_id"), field_name="team_id")
    await tools_api.unshare_tool(
        tool_id=tool_id,
        team_id=target_team_id,
        request=None,  # type: ignore[arg-type]
        current_user=ctx.user,
    )
    return json.dumps(
        {
            "success": True,
            "tool_id": str(tool_id),
            "target_team_id": str(target_team_id),
        },
        ensure_ascii=False,
    )


def _duplicate_tool_schema(_user: Any) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "platform_duplicate_tool",
            "description": "Duplicate a custom tool within its team (requires tool:create and team admin).",
            "parameters": {
                "type": "object",
                "properties": {
                    "tool_id": {
                        "type": "string",
                        "description": "UUID of the tool to duplicate.",
                    },
                },
                "required": ["tool_id"],
                "additionalProperties": False,
            },
        },
    }


async def _exec_duplicate_tool(
    args: dict[str, Any], ctx: BotPlatformToolContext
) -> str:
    tool_id = _parse_uuid(args.get("tool_id"), field_name="tool_id")
    resp = await tools_api.duplicate_tool(
        tool_id=tool_id,
        request=None,  # type: ignore[arg-type]
        current_user=ctx.user,
    )
    data = _resp_dict(resp["data"])
    return json.dumps(
        {
            "source_tool_id": str(tool_id),
            "id": str(data.get("id")),
            "name": data.get("name"),
            "display_name": data.get("display_name"),
            "is_enabled": bool(data.get("is_enabled", True)),
        },
        ensure_ascii=False,
    )


# ---------------------------------------------------------------------------
# 7-10. Knowledge Base shares, unshare, document detail, stats
# ---------------------------------------------------------------------------


def _list_kb_shares_schema(_user: Any) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "platform_list_kb_shares",
            "description": "List teams a knowledge base is currently shared with.",
            "parameters": {
                "type": "object",
                "properties": {
                    "kb_id": {
                        "type": "string",
                        "description": "UUID of the knowledge base (use list_knowledge_bases to find IDs).",
                    },
                    "limit": {
                        "type": "integer",
                        "description": "Max items (1-100, default 50).",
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


async def _exec_list_kb_shares(
    args: dict[str, Any], ctx: BotPlatformToolContext
) -> str:
    kb_id = _parse_uuid(args.get("kb_id"), field_name="kb_id")
    limit = _clamp_int(args.get("limit"), default=50, minimum=1, maximum=100)
    offset = _clamp_int(args.get("offset"), default=0, minimum=0, maximum=100_000)
    kb = await KnowledgeBase.filter(id=kb_id).first()
    if kb is None:
        raise BusinessError(
            code=ResponseCode.KB_NOT_FOUND,
            msg_key="kb_not_found",
            status_code=404,
        )
    await check_team_access(kb.team_id, ctx.user)
    query = KnowledgeBaseShare.filter(knowledge_base_id=kb.id).prefetch_related(
        "shared_with_team"
    )
    total = await query.count()
    rows = await query.order_by("-shared_at").offset(offset).limit(limit)
    items = [
        {
            "id": str(row.id),
            "team_id": str(row.shared_with_team_id),
            "team_name": row.shared_with_team.name if row.shared_with_team else None,
            "permission": _enum_str(row.permission),
            "shared_at": _iso_or_none(row.shared_at),
        }
        for row in rows
    ]
    return json.dumps(
        {
            "kb_id": str(kb.id),
            "kb_name": kb.name,
            **_paginate_meta(total, offset, limit, len(items)),
            "items": items,
        },
        ensure_ascii=False,
    )


def _unshare_kb_schema(_user: Any) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "platform_unshare_kb",
            "description": "Revoke a knowledge base's share with another team. Requires explicit user approval.",
            "parameters": {
                "type": "object",
                "properties": {
                    "kb_id": {
                        "type": "string",
                        "description": "UUID of the knowledge base.",
                    },
                    "team_id": {
                        "type": "string",
                        "description": "UUID of the target team to unshare from.",
                    },
                },
                "required": ["kb_id", "team_id"],
                "additionalProperties": False,
            },
        },
    }


async def _prepare_unshare_kb_approval(
    args: dict[str, Any], ctx: BotPlatformToolContext
) -> BotPlatformApprovalPlan:
    kb_id = _parse_uuid(args.get("kb_id"), field_name="kb_id")
    target_team_id = _parse_uuid(args.get("team_id"), field_name="team_id")
    kb = await KnowledgeBase.filter(id=kb_id).first()
    if kb is None:
        raise BusinessError(
            code=ResponseCode.KB_NOT_FOUND,
            msg_key="kb_not_found",
            status_code=404,
        )
    await check_team_access(kb.team_id, ctx.user, require_admin=True)
    target_team = await Team.get_or_none(id=target_team_id)
    return BotPlatformApprovalPlan(
        team_id=kb.team_id,
        preview={
            "kb_id": str(kb.id),
            "kb_name": kb.name,
            "target_team_id": str(target_team_id),
            "target_team_name": target_team.name if target_team else None,
        },
    )


async def _exec_unshare_kb(args: dict[str, Any], ctx: BotPlatformToolContext) -> str:
    kb_id = _parse_uuid(args.get("kb_id"), field_name="kb_id")
    target_team_id = _parse_uuid(args.get("team_id"), field_name="team_id")
    await kb_api.unshare_knowledge_base(
        kb_id=kb_id,
        team_id=target_team_id,
        request=None,  # type: ignore[arg-type]
        current_user=ctx.user,
    )
    return json.dumps(
        {
            "success": True,
            "kb_id": str(kb_id),
            "target_team_id": str(target_team_id),
        },
        ensure_ascii=False,
    )


def _get_kb_document_schema(_user: Any) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "platform_get_kb_document",
            "description": "Get detailed metadata and indexing status for a single knowledge base document.",
            "parameters": {
                "type": "object",
                "properties": {
                    "kb_id": {
                        "type": "string",
                        "description": "UUID of the knowledge base (use list_knowledge_bases to find IDs).",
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


async def _exec_get_kb_document(
    args: dict[str, Any], ctx: BotPlatformToolContext
) -> str:
    kb_id = _parse_uuid(args.get("kb_id"), field_name="kb_id")
    doc_id = _parse_uuid(args.get("doc_id"), field_name="doc_id")
    await kb_api.check_kb_access(kb_id, ctx.user)
    doc = await Document.filter(id=doc_id, knowledge_base_id=kb_id).first()
    if doc is None:
        raise BusinessError(
            code=ResponseCode.DOCUMENT_NOT_FOUND,
            msg_key="document_not_found",
            status_code=404,
        )
    kb_api.ensure_document_is_visible(doc)
    return json.dumps(
        {
            "id": str(doc.id),
            "kb_id": str(doc.knowledge_base_id),
            "name": doc.name,
            "doc_type": doc.doc_type,
            "file_size": doc.file_size,
            "source_url": doc.source_url,
            "status": doc.status,
            "error_message": doc.error_message,
            "chunk_count": doc.chunk_count,
            "token_count": doc.token_count,
            "metadata": doc.metadata or {},
            "created_at": _iso_or_none(doc.created_at),
            "updated_at": _iso_or_none(doc.updated_at),
            "processed_at": _iso_or_none(doc.processed_at),
        },
        ensure_ascii=False,
    )


def _get_kb_stats_schema(_user: Any) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "platform_get_kb_stats",
            "description": "Get live document, chunk, token, and embedding statistics for a knowledge base.",
            "parameters": {
                "type": "object",
                "properties": {
                    "kb_id": {
                        "type": "string",
                        "description": "UUID of the knowledge base (use list_knowledge_bases to find IDs).",
                    },
                },
                "required": ["kb_id"],
                "additionalProperties": False,
            },
        },
    }


async def _exec_get_kb_stats(args: dict[str, Any], ctx: BotPlatformToolContext) -> str:
    kb_id = _parse_uuid(args.get("kb_id"), field_name="kb_id")
    resp = await kb_api.get_knowledge_base_stats(kb_id=kb_id, current_user=ctx.user)
    data = _resp_dict(resp["data"])
    return json.dumps(
        {
            "id": str(data.get("id", kb_id)),
            "name": data.get("name"),
            "document_count": data.get("document_count", 0),
            "total_chunks": data.get("total_chunks", 0),
            "total_tokens": data.get("total_tokens", 0),
            "documents_by_status": data.get("documents_by_status") or {},
            "documents_by_type": data.get("documents_by_type") or {},
            "embedding_dimension": data.get("embedding_dimension"),
            "embedding_stats": data.get("embedding_stats") or {},
        },
        ensure_ascii=False,
    )


# ---------------------------------------------------------------------------
# 11-15. Conversation read, profile get/update, memory relations list/delete
# ---------------------------------------------------------------------------


def _get_conversation_schema(_user: Any) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "platform_get_conversation",
            "description": "Read active messages from one of your own conversations with pagination.",
            "parameters": {
                "type": "object",
                "properties": {
                    "conversation_id": {
                        "type": "string",
                        "description": "UUID of your conversation.",
                    },
                    "limit": {
                        "type": "integer",
                        "description": "Max messages to return (1-50, default 20).",
                    },
                    "offset": {
                        "type": "integer",
                        "description": "Zero-based pagination offset (continue with next_offset).",
                    },
                    "max_content_chars": {
                        "type": "integer",
                        "description": "Max chars per message content (100-4000, default 1000).",
                    },
                },
                "required": ["conversation_id"],
                "additionalProperties": False,
            },
        },
    }


async def _exec_get_conversation(
    args: dict[str, Any], ctx: BotPlatformToolContext
) -> str:
    conv_id = _parse_uuid(args.get("conversation_id"), field_name="conversation_id")
    limit = _clamp_int(args.get("limit"), default=20, minimum=1, maximum=50)
    offset = _clamp_int(args.get("offset"), default=0, minimum=0, maximum=100_000)
    max_content_chars = _clamp_int(
        args.get("max_content_chars"),
        default=_MAX_CONTENT_PREVIEW,
        minimum=100,
        maximum=4000,
    )
    conv = await Conversation.get_or_none(id=conv_id)
    if conv is None:
        raise BusinessError(
            code=ResponseCode.NOT_FOUND,
            msg_key="conversation_not_found",
            status_code=404,
        )
    if conv.user_id != ctx.user.id and not getattr(ctx.user, "is_superuser", False):
        raise BusinessError(
            code=ResponseCode.PERMISSION_DENIED,
            msg_key="permission_denied",
            status_code=403,
        )
    query = Message.filter(conversation_id=conv.id, is_active=True)
    total = await query.count()
    rows = await query.order_by("created_at").offset(offset).limit(limit)
    messages = []
    for row in rows:
        item: dict[str, Any] = {
            "id": str(row.id),
            "role": _enum_str(row.role),
            "content": _truncate_text(row.content, max_content_chars),
            "created_at": _iso_or_none(row.created_at),
        }
        if row.content is not None and len(row.content) > max_content_chars:
            item["truncated"] = True
        messages.append(item)
    return json.dumps(
        {
            "conversation_id": str(conv.id),
            "agent_id": str(conv.agent_id) if conv.agent_id else None,
            "title": conv.title,
            **_paginate_meta(total, offset, limit, len(messages)),
            "messages": messages,
        },
        ensure_ascii=False,
    )


def _get_me_schema(_user: Any) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "platform_get_me",
            "description": "Read your own account profile (never exposes password or 2FA secrets).",
            "parameters": {
                "type": "object",
                "properties": {},
                "additionalProperties": False,
            },
        },
    }


async def _exec_get_me(_args: dict[str, Any], ctx: BotPlatformToolContext) -> str:
    user = await User.get(id=ctx.user.id).prefetch_related("roles")
    return json.dumps(
        {
            "id": str(user.id),
            "username": user.username,
            "email": user.email,
            "email_verified": bool(user.email_verified),
            "avatar_url": user.avatar_url,
            "locale": user.locale,
            "is_superuser": bool(user.is_superuser),
            "totp_enabled": bool(user.totp_enabled),
            "auth_source": user.auth_source,
            "roles": [r.name for r in user.roles],
            "created_at": _iso_or_none(user.created_at),
            "last_login": _iso_or_none(user.last_login),
        },
        ensure_ascii=False,
    )


def _update_me_schema(_user: Any) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "platform_update_me",
            "description": "Update safe profile fields on your own account (username, avatar_url, or locale; email/password/2FA excluded).",
            "parameters": {
                "type": "object",
                "properties": {
                    "username": {
                        "type": "string",
                        "description": "New unique username.",
                    },
                    "avatar_url": {"type": "string", "description": "New avatar URL."},
                    "locale": {
                        "type": "string",
                        "enum": ["zh", "en"],
                        "description": "Preferred UI locale.",
                    },
                },
                "additionalProperties": False,
            },
        },
    }


async def _exec_update_me(args: dict[str, Any], ctx: BotPlatformToolContext) -> str:
    user = await User.get(id=ctx.user.id)
    audit_before = AuditLogService.snapshot(user, "user")
    changes: dict[str, Any] = {}

    if "username" in args and args["username"] is not None:
        new_username = _clean_optional_str(args["username"])
        if not new_username:
            raise BusinessError(
                code=ResponseCode.VALIDATION_ERROR,
                msg_key="validation_error",
                data={"field": "username", "detail": "cannot be empty"},
            )
        if new_username != user.username:
            if await User.filter(username=new_username).exists():
                raise BusinessError(
                    code=ResponseCode.USERNAME_EXISTS,
                    msg_key="user_with_username_exists",
                )
            user.username = new_username
            changes["username"] = new_username

    if "avatar_url" in args:
        new_avatar = _clean_optional_str(args["avatar_url"])
        user.avatar_url = new_avatar
        changes["avatar_url"] = new_avatar

    if "locale" in args and args["locale"] is not None:
        new_locale = _clean_optional_str(args["locale"])
        if new_locale not in _VALID_LOCALES:
            raise BusinessError(
                code=ResponseCode.VALIDATION_ERROR,
                msg_key="validation_error",
                data={"field": "locale", "allowed": sorted(_VALID_LOCALES)},
            )
        user.locale = new_locale
        changes["locale"] = new_locale

    if not changes:
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="validation_error",
            data={"detail": "provide at least one of username, avatar_url, or locale"},
        )

    await user.save()
    audit_after = AuditLogService.snapshot(user, "user")
    await AuditLogService.log(
        user=user,
        action="update_user",
        resource_type="user",
        resource_id=user.id,
        resource_name=user.username,
        operation="update",
        status="success",
        request=None,
        metadata={
            "fields_updated": list(changes.keys()),
            "source": "colsland_bot",
        },
        changes=AuditLogService.build_changes(audit_before, audit_after),
    )
    return json.dumps(
        {
            "id": str(user.id),
            "username": user.username,
            "avatar_url": user.avatar_url,
            "locale": user.locale,
            "updated_fields": list(changes.keys()),
        },
        ensure_ascii=False,
    )


def _list_memory_relations_schema(_user: Any) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "platform_list_memory_relations",
            "description": "List relations (edges) in your own long-term memory graph.",
            "parameters": {
                "type": "object",
                "properties": {
                    "relation_type": {
                        "type": "string",
                        "description": "Optional relation type filter.",
                    },
                    "limit": {
                        "type": "integer",
                        "description": "Max items (1-50, default 20).",
                    },
                    "offset": {
                        "type": "integer",
                        "description": "Zero-based pagination offset (continue with next_offset).",
                    },
                },
                "additionalProperties": False,
            },
        },
    }


async def _exec_list_memory_relations(
    args: dict[str, Any], ctx: BotPlatformToolContext
) -> str:
    limit = _clamp_int(args.get("limit"), default=20, minimum=1, maximum=50)
    offset = _clamp_int(args.get("offset"), default=0, minimum=0, maximum=100_000)
    relation_type = _clean_optional_str(args.get("relation_type"))
    query = MemoryRelation.filter(user_id=ctx.user.id).prefetch_related(
        "source_entity", "target_entity"
    )
    if relation_type:
        query = query.filter(relation_type=relation_type)
    total = await query.count()
    rows = await query.order_by("-updated_at").offset(offset).limit(limit)
    items = [
        {
            "id": str(row.id),
            "source_entity_id": str(row.source_entity_id),
            "source_name": row.source_entity.name if row.source_entity else None,
            "target_entity_id": str(row.target_entity_id),
            "target_name": row.target_entity.name if row.target_entity else None,
            "relation_type": _enum_str(row.relation_type),
            "description": row.description,
            "created_at": _iso_or_none(row.created_at),
            "updated_at": _iso_or_none(row.updated_at),
        }
        for row in rows
    ]
    return json.dumps(
        {
            **_paginate_meta(total, offset, limit, len(items)),
            "relations": items,
        },
        ensure_ascii=False,
    )


def _delete_memory_relation_schema(_user: Any) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "platform_delete_memory_relation",
            "description": "Delete a relation from your own long-term memory graph. Requires explicit user approval.",
            "parameters": {
                "type": "object",
                "properties": {
                    "relation_id": {
                        "type": "string",
                        "description": "UUID of the memory relation.",
                    },
                },
                "required": ["relation_id"],
                "additionalProperties": False,
            },
        },
    }


async def _load_owned_memory_relation(
    args: dict[str, Any], ctx: BotPlatformToolContext
) -> MemoryRelation:
    relation_id = _parse_uuid(args.get("relation_id"), field_name="relation_id")
    rel = (
        await MemoryRelation.filter(id=relation_id)
        .prefetch_related("source_entity", "target_entity")
        .first()
    )
    if rel is None:
        raise BusinessError(
            code=ResponseCode.NOT_FOUND,
            msg_key="memory_relation_not_found",
            status_code=404,
        )
    if rel.user_id != ctx.user.id:
        raise BusinessError(
            code=ResponseCode.PERMISSION_DENIED,
            msg_key="permission_denied",
            status_code=403,
        )
    return rel


async def _prepare_delete_memory_relation_approval(
    args: dict[str, Any], ctx: BotPlatformToolContext
) -> BotPlatformApprovalPlan:
    rel = await _load_owned_memory_relation(args, ctx)
    return BotPlatformApprovalPlan(
        preview={
            "relation_id": str(rel.id),
            "source_name": rel.source_entity.name if rel.source_entity else None,
            "relation_type": _enum_str(rel.relation_type),
            "target_name": rel.target_entity.name if rel.target_entity else None,
        }
    )


async def _exec_delete_memory_relation(
    args: dict[str, Any], ctx: BotPlatformToolContext
) -> str:
    rel = await _load_owned_memory_relation(args, ctx)
    payload = {
        "success": True,
        "relation_id": str(rel.id),
        "relation_type": _enum_str(rel.relation_type),
    }
    await AuditLogService.log(
        user=ctx.user,
        action="delete_memory_relation",
        resource_type="memory_relation",
        resource_id=rel.id,
        resource_name=str(rel.id),
        operation="delete",
        status="success",
        request=None,
        metadata={"source": "colsland_bot"},
    )
    await rel.delete()
    return json.dumps(payload, ensure_ascii=False)


# ---------------------------------------------------------------------------
# 16. platform_get_agent_stats
# ---------------------------------------------------------------------------


def _get_agent_stats_schema(_user: Any) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "platform_get_agent_stats",
            "description": "Get usage, token, latency, and health statistics for an Agent you can manage.",
            "parameters": {
                "type": "object",
                "properties": {
                    "agent_id": {"type": "string", "description": "UUID of the agent."},
                    "period": {
                        "type": "string",
                        "enum": sorted(_VALID_STATS_PERIODS),
                        "description": "Time window: 24h, 7d (default), 30d, or all.",
                    },
                },
                "required": ["agent_id"],
                "additionalProperties": False,
            },
        },
    }


async def _exec_get_agent_stats(
    args: dict[str, Any], ctx: BotPlatformToolContext
) -> str:
    agent_id = _parse_uuid(args.get("agent_id"), field_name="agent_id")
    period = _clean_optional_str(args.get("period")) or "7d"
    if period not in _VALID_STATS_PERIODS:
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="validation_error",
            data={"field": "period", "allowed": sorted(_VALID_STATS_PERIODS)},
        )
    resp = await agent_stats_api.get_agent_stats(
        agent_id=agent_id,
        period=period,
        current_user=ctx.user,
    )
    data = _round_floats(_resp_dict(resp["data"]))
    return json.dumps(
        {"agent_id": str(agent_id), "period": period, **data},
        ensure_ascii=False,
    )


# ---------------------------------------------------------------------------
# Registration (16 tools)
# ---------------------------------------------------------------------------

for _spec in (
    BotPlatformToolSpec(
        name="admin_list_permissions",
        group=GROUP_ADMIN,
        display_name_key="tool_admin_list_permissions",
        build_schema=_list_permissions_schema,
        execute=_exec_list_permissions,
        required_permission="admin:role:read",
        clearable_after_idle=True,
    ),
    BotPlatformToolSpec(
        name="platform_unpublish_workflow",
        group=GROUP_APP_AUTHORING,
        display_name_key="tool_platform_unpublish_workflow",
        build_schema=_unpublish_workflow_schema,
        execute=_exec_unpublish_workflow,
        required_permission="workflow:publish",
        requires_approval=True,
        prepare_approval=_prepare_unpublish_workflow_approval,
    ),
    BotPlatformToolSpec(
        name="platform_duplicate_workflow",
        group=GROUP_APP_AUTHORING,
        display_name_key="tool_platform_duplicate_workflow",
        build_schema=_duplicate_workflow_schema,
        execute=_exec_duplicate_workflow,
        required_permission="workflow:create",
    ),
    BotPlatformToolSpec(
        name="platform_list_tool_shares",
        group=GROUP_AUTHORING,
        display_name_key="tool_platform_list_tool_shares",
        build_schema=_list_tool_shares_schema,
        execute=_exec_list_tool_shares,
        required_permission="tool:read",
        clearable_after_idle=True,
    ),
    BotPlatformToolSpec(
        name="platform_unshare_tool",
        group=GROUP_AUTHORING,
        display_name_key="tool_platform_unshare_tool",
        build_schema=_unshare_tool_schema,
        execute=_exec_unshare_tool,
        required_permission="tool:update",
        requires_approval=True,
        prepare_approval=_prepare_unshare_tool_approval,
    ),
    BotPlatformToolSpec(
        name="platform_duplicate_tool",
        group=GROUP_AUTHORING,
        display_name_key="tool_platform_duplicate_tool",
        build_schema=_duplicate_tool_schema,
        execute=_exec_duplicate_tool,
        required_permission="tool:create",
    ),
    BotPlatformToolSpec(
        name="platform_list_kb_shares",
        group=GROUP_KB,
        display_name_key="tool_platform_list_kb_shares",
        build_schema=_list_kb_shares_schema,
        execute=_exec_list_kb_shares,
        required_permission="kb:read",
        clearable_after_idle=True,
    ),
    BotPlatformToolSpec(
        name="platform_unshare_kb",
        group=GROUP_KB,
        display_name_key="tool_platform_unshare_kb",
        build_schema=_unshare_kb_schema,
        execute=_exec_unshare_kb,
        required_permission="kb:delete",
        requires_approval=True,
        prepare_approval=_prepare_unshare_kb_approval,
    ),
    BotPlatformToolSpec(
        name="platform_get_kb_document",
        group=GROUP_KB,
        display_name_key="tool_platform_get_kb_document",
        build_schema=_get_kb_document_schema,
        execute=_exec_get_kb_document,
        required_permission="kb:read",
        clearable_after_idle=True,
    ),
    BotPlatformToolSpec(
        name="platform_get_kb_stats",
        group=GROUP_KB,
        display_name_key="tool_platform_get_kb_stats",
        build_schema=_get_kb_stats_schema,
        execute=_exec_get_kb_stats,
        required_permission="kb:read",
        clearable_after_idle=True,
    ),
    BotPlatformToolSpec(
        name="platform_get_conversation",
        group=GROUP_ACCOUNT,
        display_name_key="tool_platform_get_conversation",
        build_schema=_get_conversation_schema,
        execute=_exec_get_conversation,
        required_permission="conversation:read",
        clearable_after_idle=True,
    ),
    BotPlatformToolSpec(
        name="platform_get_me",
        group=GROUP_ACCOUNT,
        display_name_key="tool_platform_get_me",
        build_schema=_get_me_schema,
        execute=_exec_get_me,
        clearable_after_idle=True,
    ),
    BotPlatformToolSpec(
        name="platform_update_me",
        group=GROUP_ACCOUNT,
        display_name_key="tool_platform_update_me",
        build_schema=_update_me_schema,
        execute=_exec_update_me,
    ),
    BotPlatformToolSpec(
        name="platform_list_memory_relations",
        group=GROUP_ACCOUNT,
        display_name_key="tool_platform_list_memory_relations",
        build_schema=_list_memory_relations_schema,
        execute=_exec_list_memory_relations,
        clearable_after_idle=True,
    ),
    BotPlatformToolSpec(
        name="platform_delete_memory_relation",
        group=GROUP_ACCOUNT,
        display_name_key="tool_platform_delete_memory_relation",
        build_schema=_delete_memory_relation_schema,
        execute=_exec_delete_memory_relation,
        requires_approval=True,
        prepare_approval=_prepare_delete_memory_relation_approval,
    ),
    BotPlatformToolSpec(
        name="platform_get_agent_stats",
        group=GROUP_ORCHESTRATION,
        display_name_key="tool_platform_get_agent_stats",
        build_schema=_get_agent_stats_schema,
        execute=_exec_get_agent_stats,
        required_permission="agent:read",
        clearable_after_idle=True,
    ),
):
    register_bot_platform_tool(_spec)
