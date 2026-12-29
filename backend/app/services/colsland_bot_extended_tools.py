"""Medium-priority extended CRUD tools for Colsland Bot.

Covers:
- Account: API key edit/toggle, conversations list/delete, memories list/delete
- Team: transfer ownership, leave team
- Authoring: tool sharing, MCP server CRUD
- KnowledgeBase: document metadata update, chunk list/create/update/delete
- AppAuthoring: workflow node add/delete and edges update
"""

from __future__ import annotations

import copy
import json
import logging
import re
from typing import Any
from uuid import UUID

from pydantic import ValidationError
from tortoise.expressions import F, Q
from tortoise.transactions import in_transaction

from app.api.deps import user_has_global_permission
from app.api.team_access import check_team_access, check_team_permission
from app.api.v1.colsland.services import remove_user_from_team_projects
from app.api.v1.endpoints import knowledge_bases as kb_api
from app.api.v1.endpoints import tools as tools_api
from app.api.v1.endpoints import workflows as workflows_api
from app.api.workflow_access import check_workflow_access
from app.core.i18n import resolve_language, t
from app.models.agent import Agent, Conversation
from app.models.api_key import APIKey
from app.models.knowledge_base import Document, DocumentChunk, DocumentStatus
from app.models.memory import MemoryEntity
from app.models.notification import AutoNotificationType
from app.models.tool import (
    Tool,
    ToolCategory,
    ToolShare,
    ToolSharePermission,
    ToolType,
    ToolVisibility,
)
from app.models.user import Team, TeamMember, User
from app.schemas.response import BusinessError, ResponseCode
from app.schemas.team import TeamMemberRole
from app.schemas.tool import McpConfigSchema
from app.services.audit_log import AuditLogService
from app.services.auto_notification import AutoNotificationService
from app.services.colsland_bot_app_authoring_tools import _validate_workflow_definition
from app.services.colsland_bot_platform_tools import (
    BotPlatformApprovalPlan,
    BotPlatformToolContext,
    BotPlatformToolSpec,
    register_bot_platform_tool,
)
from app.services.document_processor import sanitize_content
from app.services.lexical_store import index_chunk as index_lexical_chunk
from app.services.memory import MemoryService
from app.services.tool_connections import ToolConnectionService
from app.services.tool_secret_contract import enforce_tool_secret_contract
from app.services.vector_store import DimensionMismatchError, VectorStore
from app.services.workflow.pause_approvers import validate_pause_approvers

logger = logging.getLogger(__name__)

GROUP_ACCOUNT = "Account"
GROUP_TEAM = "Team"
GROUP_AUTHORING = "Authoring"
GROUP_KB = "KnowledgeBase"
GROUP_APP_AUTHORING = "AppAuthoring"

_TOOL_NAME_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9_]*$")
_VALID_SHARE_ACTIONS = frozenset({"share", "unshare"})
_VALID_TOOL_SHARE_PERMS = frozenset(p.value for p in ToolSharePermission)
_VALID_TOOL_VISIBILITIES = frozenset(v.value for v in ToolVisibility)
_VALID_TOOL_CATEGORIES = frozenset(c.value for c in ToolCategory)
_RESERVED_DOCUMENT_METADATA_KEYS = frozenset({"task_id"})
_RESERVED_DOCUMENT_METADATA_PREFIXES = (
    "feishu_",
    "rechunk_",
    "media_storage_",
)


def _filter_safe_document_metadata(updates: dict[str, Any]) -> dict[str, Any]:
    """Drop backend-managed internal document metadata fields."""
    safe: dict[str, Any] = {}
    for key, value in updates.items():
        name = str(key)
        if name in _RESERVED_DOCUMENT_METADATA_KEYS or name.startswith(
            _RESERVED_DOCUMENT_METADATA_PREFIXES
        ):
            continue
        safe[name] = value
    return safe


def _enum_str(value: Any) -> str:
    return str(getattr(value, "value", value))


def _iso_or_none(value: Any) -> str | None:
    if value is None:
        return None
    return value.isoformat() if hasattr(value, "isoformat") else str(value)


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


# ---------------------------------------------------------------------------
# Account: API Key update & toggle (own-only)
# ---------------------------------------------------------------------------


async def _load_owned_api_key(
    args: dict[str, Any], ctx: BotPlatformToolContext
) -> APIKey:
    key_id = _parse_uuid(args.get("api_key_id"), field_name="api_key_id")
    api_key = await APIKey.get_or_none(id=key_id)
    if api_key is None:
        raise BusinessError(
            code=ResponseCode.NOT_FOUND, msg_key="api_key_not_found", status_code=404
        )
    if api_key.user_id != ctx.user.id:
        raise BusinessError(
            code=ResponseCode.PERMISSION_DENIED,
            msg_key="permission_denied",
            status_code=403,
        )
    return api_key


def _update_api_key_schema(_user: Any) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "platform_update_api_key",
            "description": "Update metadata (name, scopes, rate_limit) of one of your own API keys.",
            "parameters": {
                "type": "object",
                "properties": {
                    "api_key_id": {"type": "string"},
                    "name": {"type": "string"},
                    "scopes": {"type": "array", "items": {"type": "string"}},
                    "rate_limit": {
                        "type": "integer",
                        "description": "Requests per minute (0 = unlimited).",
                    },
                },
                "required": ["api_key_id"],
                "additionalProperties": False,
            },
        },
    }


async def _exec_update_api_key(
    args: dict[str, Any], ctx: BotPlatformToolContext
) -> str:
    api_key = await _load_owned_api_key(args, ctx)
    audit_before = AuditLogService.snapshot(api_key, "api_key")
    changed: list[str] = []
    if "name" in args and args["name"] is not None:
        new_name = str(args["name"]).strip()
        if not new_name:
            raise BusinessError(
                code=ResponseCode.VALIDATION_ERROR,
                msg_key="validation_error",
                data={"field": "name"},
            )
        api_key.name = new_name
        changed.append("name")
    if "scopes" in args and isinstance(args["scopes"], list):
        api_key.scopes = [str(s) for s in args["scopes"]]
        changed.append("scopes")
    if (
        "rate_limit" in args
        and isinstance(args["rate_limit"], int)
        and not isinstance(args["rate_limit"], bool)
    ):
        api_key.rate_limit = max(0, args["rate_limit"])
        changed.append("rate_limit")
    if changed:
        await api_key.save()
        await AuditLogService.log(
            user=ctx.user,
            action="update_api_key",
            resource_type="api_key",
            resource_id=api_key.id,
            resource_name=api_key.name,
            operation="update",
            status="success",
            request=None,
            changes=AuditLogService.build_changes(
                audit_before, AuditLogService.snapshot(api_key, "api_key")
            ),
            metadata={"changed": changed, "source": "colsland_bot"},
        )
    return json.dumps(
        {
            "success": True,
            "api_key_id": str(api_key.id),
            "name": api_key.name,
            "key_prefix": api_key.key_prefix,
            "scopes": list(api_key.scopes or []),
            "rate_limit": api_key.rate_limit,
            "changed": changed,
        },
        ensure_ascii=False,
    )


def _toggle_api_key_schema(_user: Any) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "platform_toggle_api_key",
            "description": "Activate or deactivate one of your own API keys. Requires explicit user approval.",
            "parameters": {
                "type": "object",
                "properties": {
                    "api_key_id": {"type": "string"},
                    "is_active": {"type": "boolean"},
                },
                "required": ["api_key_id", "is_active"],
                "additionalProperties": False,
            },
        },
    }


async def _prepare_toggle_api_key_approval(
    args: dict[str, Any], ctx: BotPlatformToolContext
) -> BotPlatformApprovalPlan:
    api_key = await _load_owned_api_key(args, ctx)
    is_active = args.get("is_active")
    if not isinstance(is_active, bool):
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="validation_error",
            data={"field": "is_active", "detail": "must be a boolean"},
        )
    return BotPlatformApprovalPlan(
        preview={
            "api_key_id": str(api_key.id),
            "name": api_key.name,
            "key_prefix": api_key.key_prefix,
            "target_active": is_active,
        }
    )


async def _exec_toggle_api_key(
    args: dict[str, Any], ctx: BotPlatformToolContext
) -> str:
    api_key = await _load_owned_api_key(args, ctx)
    is_active = args.get("is_active")
    if not isinstance(is_active, bool):
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="validation_error",
            data={"field": "is_active", "detail": "must be a boolean"},
        )
    old_active = bool(api_key.is_active)
    api_key.is_active = is_active
    await api_key.save(update_fields=["is_active"])
    await AuditLogService.log(
        user=ctx.user,
        action="activate_api_key" if is_active else "deactivate_api_key",
        resource_type="api_key",
        resource_id=api_key.id,
        resource_name=api_key.name,
        operation="update",
        status="success",
        request=None,
        changes=AuditLogService.build_changes(
            {"is_active": old_active}, {"is_active": is_active}
        ),
        metadata={"source": "colsland_bot"},
    )
    return json.dumps(
        {
            "success": True,
            "api_key_id": str(api_key.id),
            "name": api_key.name,
            "is_active": is_active,
        },
        ensure_ascii=False,
    )


# ---------------------------------------------------------------------------
# Account: Conversations list/delete & Memories list/delete
# ---------------------------------------------------------------------------


def _list_conversations_schema(_user: Any) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "platform_list_conversations",
            "description": "List your own chat conversations (excludes the active personal Bot thread if omitted).",
            "parameters": {
                "type": "object",
                "properties": {
                    "search": {
                        "type": "string",
                        "description": "Match conversation title.",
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


async def _exec_list_conversations(
    args: dict[str, Any], ctx: BotPlatformToolContext
) -> str:
    limit = _clamp_int(args.get("limit"), default=20, minimum=1, maximum=50)
    offset = _clamp_int(args.get("offset"), default=0, minimum=0, maximum=100_000)
    query = Conversation.filter(user_id=ctx.user.id, is_internal_worker=False)
    search = _clean_optional_str(args.get("search"))
    if search:
        query = query.filter(title__icontains=search)
    total = await query.count()
    rows = await query.order_by("-updated_at").offset(offset).limit(limit)
    items = [
        {
            "id": str(row.id),
            "agent_id": str(row.agent_id) if row.agent_id else None,
            "title": row.title,
            "created_at": _iso_or_none(row.created_at),
            "updated_at": _iso_or_none(row.updated_at),
        }
        for row in rows
    ]
    consumed = offset + len(items)
    has_more = consumed < total
    return json.dumps(
        {
            "total": total,
            "offset": offset,
            "limit": limit,
            "has_more": has_more,
            "next_offset": consumed if has_more else None,
            "items": items,
        },
        ensure_ascii=False,
    )


def _delete_conversation_schema(_user: Any) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "platform_delete_conversation",
            "description": "Delete one of your own conversations (cannot delete the current active conversation). Requires explicit user approval.",
            "parameters": {
                "type": "object",
                "properties": {"conversation_id": {"type": "string"}},
                "required": ["conversation_id"],
                "additionalProperties": False,
            },
        },
    }


async def _load_deletable_conversation(
    args: dict[str, Any], ctx: BotPlatformToolContext
) -> Conversation:
    conv_id = _parse_uuid(args.get("conversation_id"), field_name="conversation_id")
    if ctx.conversation_id and str(ctx.conversation_id) == str(conv_id):
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="validation_error",
            data={"detail": "cannot delete the current active conversation"},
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
    return conv


async def _prepare_delete_conversation_approval(
    args: dict[str, Any], ctx: BotPlatformToolContext
) -> BotPlatformApprovalPlan:
    conv = await _load_deletable_conversation(args, ctx)
    return BotPlatformApprovalPlan(
        preview={"conversation_id": str(conv.id), "title": conv.title}
    )


async def _exec_delete_conversation(
    args: dict[str, Any], ctx: BotPlatformToolContext
) -> str:
    conv = await _load_deletable_conversation(args, ctx)
    payload = {"success": True, "conversation_id": str(conv.id), "title": conv.title}
    await AuditLogService.log(
        user=ctx.user,
        action="delete_conversation",
        resource_type="conversation",
        resource_id=conv.id,
        resource_name=conv.title or str(conv.id),
        operation="delete",
        status="success",
        request=None,
        metadata={"source": "colsland_bot"},
    )
    if conv.agent_id:
        await Agent.filter(id=conv.agent_id).update(
            conversation_count=F("conversation_count") - 1,
            message_count=F("message_count") - conv.message_count,
        )
    await conv.delete()
    return json.dumps(payload, ensure_ascii=False)


def _list_memories_schema(_user: Any) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "platform_list_memories",
            "description": "List your own long-term memory entities.",
            "parameters": {
                "type": "object",
                "properties": {
                    "search": {
                        "type": "string",
                        "description": "Match entity name or description.",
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


async def _exec_list_memories(args: dict[str, Any], ctx: BotPlatformToolContext) -> str:
    limit = _clamp_int(args.get("limit"), default=20, minimum=1, maximum=50)
    offset = _clamp_int(args.get("offset"), default=0, minimum=0, maximum=100_000)
    query = MemoryEntity.filter(user_id=ctx.user.id)
    search = _clean_optional_str(args.get("search"))
    if search:
        query = query.filter(
            Q(name__icontains=search) | Q(description__icontains=search)
        )
    total = await query.count()
    rows = await query.order_by("-updated_at").offset(offset).limit(limit)
    items = [
        {
            "id": str(row.id),
            "name": row.name,
            "entity_type": _enum_str(row.entity_type),
            "description": row.description,
            "properties": row.properties or {},
            "updated_at": _iso_or_none(row.updated_at),
        }
        for row in rows
    ]
    consumed = offset + len(items)
    has_more = consumed < total
    return json.dumps(
        {
            "total": total,
            "offset": offset,
            "limit": limit,
            "has_more": has_more,
            "next_offset": consumed if has_more else None,
            "items": items,
        },
        ensure_ascii=False,
    )


def _delete_memory_schema(_user: Any) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "platform_delete_memory",
            "description": "Delete one of your own long-term memory entities. Requires explicit user approval.",
            "parameters": {
                "type": "object",
                "properties": {"entity_id": {"type": "string"}},
                "required": ["entity_id"],
                "additionalProperties": False,
            },
        },
    }


async def _load_owned_memory(
    args: dict[str, Any], ctx: BotPlatformToolContext
) -> MemoryEntity:
    entity_id = _parse_uuid(args.get("entity_id"), field_name="entity_id")
    entity = await MemoryEntity.get_or_none(id=entity_id, user_id=ctx.user.id)
    if entity is None:
        raise BusinessError(
            code=ResponseCode.NOT_FOUND,
            msg_key="memory_entity_not_found",
            status_code=404,
        )
    return entity


async def _prepare_delete_memory_approval(
    args: dict[str, Any], ctx: BotPlatformToolContext
) -> BotPlatformApprovalPlan:
    entity = await _load_owned_memory(args, ctx)
    return BotPlatformApprovalPlan(
        preview={"entity_id": str(entity.id), "name": entity.name}
    )


async def _exec_delete_memory(args: dict[str, Any], ctx: BotPlatformToolContext) -> str:
    entity = await _load_owned_memory(args, ctx)
    audit_before = AuditLogService.snapshot(entity, "memory_entity")
    payload = {"success": True, "entity_id": str(entity.id), "name": entity.name}
    await AuditLogService.log(
        user=ctx.user,
        action="delete_memory_entity",
        resource_type="memory_entity",
        resource_id=entity.id,
        resource_name=entity.name,
        operation="delete",
        status="success",
        request=None,
        changes=AuditLogService.build_changes(audit_before, {}),
        metadata={"source": "colsland_bot"},
    )
    await MemoryService.delete_entity(
        user_id=ctx.user.id,
        entity_id=entity.id,
    )
    return json.dumps(payload, ensure_ascii=False)


# ---------------------------------------------------------------------------
# Team: Transfer ownership & Leave team
# ---------------------------------------------------------------------------


def _transfer_team_ownership_schema(_user: Any) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "platform_transfer_team_ownership",
            "description": "Transfer team ownership to another existing team member (requires owner/superuser). Requires explicit user approval.",
            "parameters": {
                "type": "object",
                "properties": {
                    "team_id": {"type": "string"},
                    "new_owner_id": {"type": "string"},
                },
                "required": ["team_id", "new_owner_id"],
                "additionalProperties": False,
            },
        },
    }


async def _validate_transfer_ownership(
    args: dict[str, Any], ctx: BotPlatformToolContext
) -> tuple[Team, TeamMember, User, TeamMember | None, User | None]:
    team_id = _parse_uuid(args.get("team_id"), field_name="team_id")
    new_owner_id = _parse_uuid(args.get("new_owner_id"), field_name="new_owner_id")
    team = await check_team_permission(
        team_id, ctx.user, "team:manage", require_team_admin=True
    )
    previous_owner_membership = (
        await TeamMember.filter(team=team, role=TeamMemberRole.OWNER)
        .prefetch_related("user")
        .first()
    )
    old_owner = previous_owner_membership.user if previous_owner_membership else None
    if not ctx.user.is_superuser:
        my_mem = await TeamMember.filter(team=team, user=ctx.user).first()
        if my_mem is None or _enum_str(my_mem.role) != TeamMemberRole.OWNER:
            raise BusinessError(
                code=ResponseCode.TEAM_OWNER_REQUIRED,
                msg_key="team_owner_required",
                status_code=403,
            )
    new_owner = (
        await User.filter(id=new_owner_id)
        .prefetch_related("roles__permissions")
        .first()
    )
    if new_owner is None:
        raise BusinessError(
            code=ResponseCode.USER_NOT_FOUND, msg_key="user_not_found", status_code=404
        )
    target_mem = await TeamMember.filter(team=team, user=new_owner).first()
    if target_mem is None:
        raise BusinessError(
            code=ResponseCode.TEAM_MEMBER_NOT_FOUND,
            msg_key="team_member_not_found",
            status_code=404,
        )
    if not user_has_global_permission(new_owner, "team:manage"):
        raise BusinessError(
            code=ResponseCode.PERMISSION_DENIED,
            msg_key="operation_not_permitted",
            status_code=403,
            permission="team:manage",
        )
    if old_owner and new_owner.id == old_owner.id:
        raise BusinessError(
            code=ResponseCode.CANNOT_PROMOTE_TO_OWNER,
            msg_key="cannot_promote_to_owner",
            status_code=400,
        )
    return team, target_mem, new_owner, previous_owner_membership, old_owner


async def _prepare_transfer_ownership_approval(
    args: dict[str, Any], ctx: BotPlatformToolContext
) -> BotPlatformApprovalPlan:
    (
        team,
        _mem,
        new_owner,
        _prev_owner_mem,
        _old_owner,
    ) = await _validate_transfer_ownership(args, ctx)
    return BotPlatformApprovalPlan(
        team_id=team.id,
        preview={
            "team_id": str(team.id),
            "team_name": team.name,
            "new_owner_id": str(new_owner.id),
            "new_owner_username": new_owner.username,
        },
    )


async def _exec_transfer_ownership(
    args: dict[str, Any], ctx: BotPlatformToolContext
) -> str:
    (
        team,
        target_mem,
        new_owner,
        previous_owner_membership,
        old_owner,
    ) = await _validate_transfer_ownership(args, ctx)
    old_owner_id = old_owner.id if old_owner else None
    if previous_owner_membership:
        previous_owner_membership.role = TeamMemberRole.ADMIN
        await previous_owner_membership.save(update_fields=["role"])
    target_mem.role = TeamMemberRole.OWNER
    await target_mem.save(update_fields=["role"])
    team.owner = new_owner
    await team.save(update_fields=["owner_id"])
    await AuditLogService.log(
        user=ctx.user,
        action="transfer_team_ownership",
        resource_type="team",
        resource_id=team.id,
        resource_name=team.name,
        operation="update",
        status="success",
        request=None,
        changes=AuditLogService.build_changes(
            {"owner_id": str(old_owner_id) if old_owner_id else None},
            {"owner_id": str(new_owner.id)},
        ),
        metadata={"source": "colsland_bot"},
    )

    new_owner_locale = await resolve_language(getattr(new_owner, "locale", None))
    await AutoNotificationService.send_to_user(
        notification_type=AutoNotificationType.TEAM_OWNERSHIP_TRANSFERRED,
        user_id=new_owner.id,
        team_id=team.id,
        title=t("notify_team_ownership_received_title", lang=new_owner_locale),
        content=t(
            "notify_team_ownership_received_content",
            lang=new_owner_locale,
            team_name=team.name,
            old_owner=(
                old_owner.username if old_owner else t("unknown", lang=new_owner_locale)
            ),
        ),
    )
    if old_owner:
        old_owner_locale = await resolve_language(getattr(old_owner, "locale", None))
        await AutoNotificationService.send_to_user(
            notification_type=AutoNotificationType.TEAM_OWNERSHIP_TRANSFERRED,
            user_id=old_owner.id,
            team_id=team.id,
            title=t("notify_team_ownership_transferred_title", lang=old_owner_locale),
            content=t(
                "notify_team_ownership_transferred_content",
                lang=old_owner_locale,
                team_name=team.name,
                new_owner=new_owner.username,
            ),
        )
    return json.dumps(
        {
            "success": True,
            "team_id": str(team.id),
            "new_owner_id": str(new_owner.id),
            "new_owner_username": new_owner.username,
        },
        ensure_ascii=False,
    )


def _leave_team_schema(_user: Any) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "platform_leave_team",
            "description": "Leave a team you belong to (team owners must transfer ownership first). Requires explicit user approval.",
            "parameters": {
                "type": "object",
                "properties": {"team_id": {"type": "string"}},
                "required": ["team_id"],
                "additionalProperties": False,
            },
        },
    }


async def _load_leavable_membership(
    args: dict[str, Any], ctx: BotPlatformToolContext
) -> tuple[Team, TeamMember]:
    team_id = _parse_uuid(args.get("team_id"), field_name="team_id")
    team = await Team.get_or_none(id=team_id)
    if team is None:
        raise BusinessError(
            code=ResponseCode.TEAM_NOT_FOUND, msg_key="team_not_found", status_code=404
        )
    membership = await TeamMember.filter(team=team, user=ctx.user).first()
    if membership is None:
        raise BusinessError(
            code=ResponseCode.NOT_TEAM_MEMBER,
            msg_key="not_team_member",
            status_code=403,
        )
    if _enum_str(membership.role) == TeamMemberRole.OWNER:
        raise BusinessError(
            code=ResponseCode.CANNOT_REMOVE_OWNER,
            msg_key="cannot_remove_owner",
        )
    return team, membership


async def _prepare_leave_team_approval(
    args: dict[str, Any], ctx: BotPlatformToolContext
) -> BotPlatformApprovalPlan:
    team, membership = await _load_leavable_membership(args, ctx)
    return BotPlatformApprovalPlan(
        team_id=team.id,
        preview={
            "team_id": str(team.id),
            "team_name": team.name,
            "role": _enum_str(membership.role),
        },
    )


async def _exec_leave_team(args: dict[str, Any], ctx: BotPlatformToolContext) -> str:
    team, membership = await _load_leavable_membership(args, ctx)
    await membership.delete()
    await remove_user_from_team_projects(team.id, ctx.user.id)
    await AuditLogService.log(
        user=ctx.user,
        action="leave_team",
        resource_type="team",
        resource_id=team.id,
        resource_name=team.name,
        operation="update",
        status="success",
        request=None,
        metadata={"source": "colsland_bot"},
    )
    return json.dumps(
        {"success": True, "team_id": str(team.id), "team_name": team.name},
        ensure_ascii=False,
    )


# ---------------------------------------------------------------------------
# Authoring: Tool Share + MCP Server CRUD
# ---------------------------------------------------------------------------


def _share_tool_schema(_user: Any) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "platform_share_tool",
            "description": "Share or unshare a team-visible tool with another team. Requires explicit user approval.",
            "parameters": {
                "type": "object",
                "properties": {
                    "tool_id": {"type": "string"},
                    "target_team_id": {"type": "string"},
                    "action": {"type": "string", "enum": sorted(_VALID_SHARE_ACTIONS)},
                    "permission": {
                        "type": "string",
                        "enum": sorted(_VALID_TOOL_SHARE_PERMS),
                    },
                },
                "required": ["tool_id", "target_team_id"],
                "additionalProperties": False,
            },
        },
    }


async def _validate_share_tool(
    args: dict[str, Any], ctx: BotPlatformToolContext
) -> tuple[Tool, Team, str, str]:
    tool_id = _parse_uuid(args.get("tool_id"), field_name="tool_id")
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
        str(args.get("permission") or ToolSharePermission.READ_ONLY.value)
        .strip()
        .lower()
    )
    if permission not in _VALID_TOOL_SHARE_PERMS:
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="validation_error",
            data={"field": "permission", "allowed": sorted(_VALID_TOOL_SHARE_PERMS)},
        )
    tool = await Tool.get_or_none(id=tool_id)
    if tool is None:
        raise BusinessError(
            code=ResponseCode.NOT_FOUND, msg_key="tool_not_found", status_code=404
        )
    await check_team_access(tool.team_id, ctx.user, require_admin=True)
    if action == "share" and tools_api._tool_visibility(tool) == ToolVisibility.PRIVATE:
        raise BusinessError(
            code=ResponseCode.BAD_REQUEST,
            msg_key="private_tool_cannot_be_shared",
            status_code=400,
        )
    target_team = await Team.get_or_none(id=target_team_id)
    if target_team is None:
        raise BusinessError(
            code=ResponseCode.TEAM_NOT_FOUND, msg_key="team_not_found", status_code=404
        )
    if action == "share" and tool.team_id == target_team.id:
        raise BusinessError(
            code=ResponseCode.BAD_REQUEST,
            msg_key="validation_error",
            data={"detail": "cannot share a tool with its owning team"},
        )
    return tool, target_team, action, permission


async def _prepare_share_tool_approval(
    args: dict[str, Any], ctx: BotPlatformToolContext
) -> BotPlatformApprovalPlan:
    tool, target_team, action, permission = await _validate_share_tool(args, ctx)
    return BotPlatformApprovalPlan(
        team_id=tool.team_id,
        preview={
            "tool_id": str(tool.id),
            "tool_name": tool.name,
            "target_team_id": str(target_team.id),
            "action": action,
            "permission": permission if action == "share" else None,
        },
    )


async def _exec_share_tool(args: dict[str, Any], ctx: BotPlatformToolContext) -> str:
    tool, target_team, action, permission = await _validate_share_tool(args, ctx)
    if action == "share":
        existing = await ToolShare.filter(
            tool_id=tool.id, shared_with_team_id=target_team.id
        ).first()
        if existing is not None:
            raise BusinessError(
                code=ResponseCode.DUPLICATE_NAME,
                msg_key="validation_error",
                data={"detail": "tool is already shared with this team"},
            )
        share = await ToolShare.create(
            tool=tool,
            shared_with_team=target_team,
            permission=ToolSharePermission(permission),
            shared_by_id=ctx.user.id,
        )
        await AuditLogService.log(
            user=ctx.user,
            action="share_tool",
            resource_type="tool",
            resource_id=tool.id,
            resource_name=tool.name,
            operation="create",
            status="success",
            request=None,
            changes=AuditLogService.build_changes(
                {}, AuditLogService.snapshot(share, "tool_share")
            ),
            metadata={"source": "colsland_bot"},
        )
        return json.dumps(
            {
                "success": True,
                "action": "share",
                "tool_id": str(tool.id),
                "target_team_id": str(target_team.id),
                "permission": permission,
            },
            ensure_ascii=False,
        )

    share = await ToolShare.filter(
        tool_id=tool.id, shared_with_team_id=target_team.id
    ).first()
    if share is None:
        raise BusinessError(
            code=ResponseCode.NOT_FOUND,
            msg_key="validation_error",
            status_code=404,
            data={"detail": "tool share not found"},
        )
    audit_before = AuditLogService.snapshot(share, "tool_share")
    await share.delete()
    await AuditLogService.log(
        user=ctx.user,
        action="unshare_tool",
        resource_type="tool",
        resource_id=tool.id,
        resource_name=tool.name,
        operation="delete",
        status="success",
        request=None,
        changes=AuditLogService.build_changes(audit_before, {}),
        metadata={"source": "colsland_bot"},
    )
    return json.dumps(
        {
            "success": True,
            "action": "unshare",
            "tool_id": str(tool.id),
            "target_team_id": str(target_team.id),
        },
        ensure_ascii=False,
    )


def _create_mcp_server_schema(_user: Any) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "platform_create_mcp_server",
            "description": (
                "Create a disabled draft MCP Server tool configuration. "
                "Inline plaintext secrets in mcp_config are rejected."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "team_id": {"type": "string"},
                    "name": {"type": "string"},
                    "display_name": {"type": "string"},
                    "description": {"type": "string"},
                    "mcp_config": {"type": "object"},
                    "category": {
                        "type": "string",
                        "enum": sorted(_VALID_TOOL_CATEGORIES),
                    },
                    "visibility": {
                        "type": "string",
                        "enum": sorted(_VALID_TOOL_VISIBILITIES),
                    },
                },
                "required": [
                    "team_id",
                    "name",
                    "display_name",
                    "description",
                    "mcp_config",
                ],
                "additionalProperties": False,
            },
        },
    }


async def _exec_create_mcp_server(
    args: dict[str, Any], ctx: BotPlatformToolContext
) -> str:
    team_id = _parse_uuid(args.get("team_id"), field_name="team_id")
    team = await check_team_permission(team_id, ctx.user, "tool:create")
    name = str(args.get("name") or "").strip()
    if not _TOOL_NAME_RE.match(name):
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR, msg_key="tool_name_invalid_format"
        )
    if await Tool.filter(team_id=team.id, name=name).exists():
        raise BusinessError(
            code=ResponseCode.DUPLICATE_NAME, msg_key="tool_name_exists"
        )
    mcp_config = args.get("mcp_config")
    if not isinstance(mcp_config, dict) or not mcp_config:
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="validation_error",
            data={"field": "mcp_config", "detail": "non-empty object required"},
        )
    try:
        validated_mcp_config = McpConfigSchema.model_validate(mcp_config).model_dump(
            mode="json"
        )
    except ValidationError as exc:
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="validation_error",
            data={"field": "mcp_config", "detail": str(exc)},
        ) from exc
    enforce_tool_secret_contract(mcp_config=validated_mcp_config)
    vis = str(args.get("visibility") or ToolVisibility.PRIVATE.value).strip().lower()
    if vis not in _VALID_TOOL_VISIBILITIES:
        vis = ToolVisibility.PRIVATE.value
    cat = str(args.get("category") or ToolCategory.OTHER.value).strip().lower()
    if cat not in _VALID_TOOL_CATEGORIES:
        cat = ToolCategory.OTHER.value
    tool = await Tool.create(
        team=team,
        name=name,
        display_name=str(args.get("display_name") or name).strip(),
        description=str(args.get("description") or "").strip(),
        category=cat,
        visibility=ToolVisibility(vis),
        type=ToolType.MCP,
        mcp_config=validated_mcp_config,
        is_enabled=False,
        created_by=ctx.user,
    )
    await AuditLogService.log(
        user=ctx.user,
        action="create_tool",
        resource_type="tool",
        resource_id=tool.id,
        resource_name=tool.name,
        operation="create",
        status="success",
        request=None,
        changes=AuditLogService.build_changes(
            {}, AuditLogService.snapshot(tool, "tool")
        ),
        metadata={"type": "mcp", "source": "colsland_bot"},
    )
    return json.dumps(
        {
            "success": True,
            "id": str(tool.id),
            "tool_id": str(tool.id),
            "name": tool.name,
            "type": "mcp",
            "is_enabled": False,
            "next_action_hint": "Call platform_toggle_tool with is_enabled=true (requires approval) to enable.",
        },
        ensure_ascii=False,
    )


def _update_mcp_server_schema(_user: Any) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "platform_update_mcp_server",
            "description": "Update an MCP Server tool configuration (inline secrets rejected).",
            "parameters": {
                "type": "object",
                "properties": {
                    "tool_id": {"type": "string"},
                    "display_name": {"type": "string"},
                    "description": {"type": "string"},
                    "mcp_config": {"type": "object"},
                    "visibility": {
                        "type": "string",
                        "enum": sorted(_VALID_TOOL_VISIBILITIES),
                    },
                },
                "required": ["tool_id"],
                "additionalProperties": False,
            },
        },
    }


async def _load_mcp_tool_or_404(
    args: dict[str, Any],
    ctx: BotPlatformToolContext,
    *,
    team_permission: str = "tool:update",
    require_team_admin: bool = False,
) -> Tool:
    tool_id = _parse_uuid(args.get("tool_id"), field_name="tool_id")
    tool = await Tool.get_or_none(id=tool_id)
    if tool is None:
        raise BusinessError(
            code=ResponseCode.NOT_FOUND, msg_key="tool_not_found", status_code=404
        )
    if require_team_admin:
        await check_team_permission(
            tool.team_id, ctx.user, team_permission, require_team_admin=True
        )
        await tools_api.check_tool_access(tool, ctx.user, require_write=True)
    else:
        await tools_api.check_tool_access(tool, ctx.user, require_write=True)
        await check_team_permission(tool.team_id, ctx.user, team_permission)
    if _enum_str(tool.type) != ToolType.MCP.value:
        raise BusinessError(
            code=ResponseCode.BAD_REQUEST,
            msg_key="validation_error",
            data={"field": "type", "detail": "target tool is not an MCP server"},
        )
    return tool


async def _exec_update_mcp_server(
    args: dict[str, Any], ctx: BotPlatformToolContext
) -> str:
    tool = await _load_mcp_tool_or_404(args, ctx, team_permission="tool:update")
    audit_before = AuditLogService.snapshot(tool, "tool")
    changed: list[str] = []
    if "display_name" in args and args["display_name"] is not None:
        tool.display_name = str(args["display_name"]).strip()
        changed.append("display_name")
    if "description" in args and args["description"] is not None:
        tool.description = str(args["description"]).strip()
        changed.append("description")
    if "mcp_config" in args and args["mcp_config"] is not None:
        if not isinstance(args["mcp_config"], dict):
            raise BusinessError(
                code=ResponseCode.VALIDATION_ERROR,
                msg_key="validation_error",
                data={"field": "mcp_config", "detail": "must be an object"},
            )
        try:
            validated_mcp_config = McpConfigSchema.model_validate(
                args["mcp_config"]
            ).model_dump(mode="json")
        except ValidationError as exc:
            raise BusinessError(
                code=ResponseCode.VALIDATION_ERROR,
                msg_key="validation_error",
                data={"field": "mcp_config", "detail": str(exc)},
            ) from exc
        enforce_tool_secret_contract(mcp_config=validated_mcp_config)
        tool.mcp_config = validated_mcp_config
        changed.append("mcp_config")
    if "visibility" in args and args["visibility"] is not None:
        vis = str(args["visibility"]).strip().lower()
        if vis not in _VALID_TOOL_VISIBILITIES:
            raise BusinessError(
                code=ResponseCode.VALIDATION_ERROR,
                msg_key="validation_error",
                data={
                    "field": "visibility",
                    "allowed": sorted(_VALID_TOOL_VISIBILITIES),
                },
            )
        new_vis = ToolVisibility(vis)
        if (
            new_vis == ToolVisibility.PRIVATE
            and tools_api._tool_visibility(tool) != ToolVisibility.PRIVATE
        ):
            await ToolShare.filter(tool_id=tool.id).delete()
        tool.visibility = new_vis
        changed.append("visibility")
    if changed:
        tool.definition_version = (tool.definition_version or 1) + 1
        await tool.save()
        await AuditLogService.log(
            user=ctx.user,
            action="update_tool",
            resource_type="tool",
            resource_id=tool.id,
            resource_name=tool.name,
            operation="update",
            status="success",
            request=None,
            changes=AuditLogService.build_changes(
                audit_before, AuditLogService.snapshot(tool, "tool")
            ),
            metadata={"changed": changed, "type": "mcp", "source": "colsland_bot"},
        )
    return json.dumps(
        {
            "success": True,
            "id": str(tool.id),
            "tool_id": str(tool.id),
            "name": tool.name,
            "definition_version": tool.definition_version,
            "changed": changed,
        },
        ensure_ascii=False,
    )


def _delete_mcp_server_schema(_user: Any) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "platform_delete_mcp_server",
            "description": "Permanently delete an MCP Server tool configuration. Requires explicit user approval.",
            "parameters": {
                "type": "object",
                "properties": {"tool_id": {"type": "string"}},
                "required": ["tool_id"],
                "additionalProperties": False,
            },
        },
    }


async def _prepare_delete_mcp_approval(
    args: dict[str, Any], ctx: BotPlatformToolContext
) -> BotPlatformApprovalPlan:
    tool = await _load_mcp_tool_or_404(
        args, ctx, team_permission="tool:delete", require_team_admin=True
    )
    return BotPlatformApprovalPlan(
        team_id=tool.team_id, preview={"tool_id": str(tool.id), "name": tool.name}
    )


async def _exec_delete_mcp_server(
    args: dict[str, Any], ctx: BotPlatformToolContext
) -> str:
    tool = await _load_mcp_tool_or_404(
        args, ctx, team_permission="tool:delete", require_team_admin=True
    )
    audit_before = AuditLogService.snapshot(tool, "tool")
    payload = {"success": True, "tool_id": str(tool.id), "name": tool.name}
    await AuditLogService.log(
        user=ctx.user,
        action="delete_tool",
        resource_type="tool",
        resource_id=tool.id,
        resource_name=tool.name,
        operation="delete",
        status="success",
        request=None,
        changes=AuditLogService.build_changes(audit_before, {}),
        metadata={"type": "mcp", "source": "colsland_bot"},
    )
    await tool.delete()
    return json.dumps(payload, ensure_ascii=False)


# ---------------------------------------------------------------------------
# KnowledgeBase: Document metadata update + Chunks CRUD
# ---------------------------------------------------------------------------


def _update_kb_document_schema(_user: Any) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "platform_update_kb_document",
            "description": "Rename or update metadata of a knowledge base document.",
            "parameters": {
                "type": "object",
                "properties": {
                    "kb_id": {"type": "string"},
                    "doc_id": {"type": "string"},
                    "name": {"type": "string"},
                    "metadata": {"type": "object"},
                },
                "required": ["kb_id", "doc_id"],
                "additionalProperties": False,
            },
        },
    }


async def _exec_update_kb_document(
    args: dict[str, Any], ctx: BotPlatformToolContext
) -> str:
    kb_id = _parse_uuid(args.get("kb_id"), field_name="kb_id")
    doc_id = _parse_uuid(args.get("doc_id"), field_name="doc_id")
    await kb_api.check_kb_access(kb_id, ctx.user, require_write=True)
    doc = await Document.filter(id=doc_id, knowledge_base_id=kb_id).first()
    if doc is None:
        raise BusinessError(
            code=ResponseCode.DOCUMENT_NOT_FOUND,
            msg_key="document_not_found",
            status_code=404,
        )
    kb_api.ensure_document_is_locally_managed(doc)
    audit_before = AuditLogService.snapshot(doc, "document")
    changed: list[str] = []
    if "name" in args and args["name"] is not None:
        new_name = str(args["name"]).strip()
        if new_name:
            doc.name = new_name
            changed.append("name")
    if "metadata" in args and isinstance(args["metadata"], dict):
        safe_updates = _filter_safe_document_metadata(args["metadata"])
        if safe_updates:
            merged = dict(doc.metadata or {})
            merged.update(safe_updates)
            doc.metadata = merged
            changed.append("metadata")
    if changed:
        await doc.save()
        await AuditLogService.log(
            user=ctx.user,
            action="update_document",
            resource_type="document",
            resource_id=doc.id,
            resource_name=doc.name,
            operation="update",
            status="success",
            request=None,
            changes=AuditLogService.build_changes(
                audit_before, AuditLogService.snapshot(doc, "document")
            ),
            metadata={"changed": changed, "source": "colsland_bot"},
        )
    return json.dumps(
        {
            "success": True,
            "kb_id": str(kb_id),
            "doc_id": str(doc.id),
            "name": doc.name,
            "changed": changed,
        },
        ensure_ascii=False,
    )


def _list_kb_chunks_schema(_user: Any) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "platform_list_kb_chunks",
            "description": "List chunks belonging to a knowledge base document.",
            "parameters": {
                "type": "object",
                "properties": {
                    "kb_id": {"type": "string"},
                    "doc_id": {"type": "string"},
                    "limit": {
                        "type": "integer",
                        "description": "Max chunks (1-50, default 20).",
                    },
                    "offset": {
                        "type": "integer",
                        "description": "Zero-based pagination offset (continue with next_offset).",
                    },
                },
                "required": ["kb_id", "doc_id"],
                "additionalProperties": False,
            },
        },
    }


async def _exec_list_kb_chunks(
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
    limit = _clamp_int(args.get("limit"), default=20, minimum=1, maximum=50)
    offset = _clamp_int(args.get("offset"), default=0, minimum=0, maximum=100_000)
    query = DocumentChunk.filter(document_id=doc.id)
    total = await query.count()
    chunks = await query.order_by("chunk_index").offset(offset).limit(limit)
    items = [
        {
            "id": str(c.id),
            "chunk_index": c.chunk_index,
            "content": c.content,
            "token_count": c.token_count,
            "status": _enum_str(c.status),
        }
        for c in chunks
    ]
    consumed = offset + len(items)
    has_more = consumed < total
    return json.dumps(
        {
            "kb_id": str(kb_id),
            "doc_id": str(doc.id),
            "total": total,
            "offset": offset,
            "limit": limit,
            "has_more": has_more,
            "next_offset": consumed if has_more else None,
            "items": items,
        },
        ensure_ascii=False,
    )


def _create_kb_chunk_schema(_user: Any) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "platform_create_kb_chunk",
            "description": "Manually append a new text chunk to a knowledge base document.",
            "parameters": {
                "type": "object",
                "properties": {
                    "kb_id": {"type": "string"},
                    "doc_id": {"type": "string"},
                    "content": {"type": "string"},
                },
                "required": ["kb_id", "doc_id", "content"],
                "additionalProperties": False,
            },
        },
    }


async def _exec_create_kb_chunk(
    args: dict[str, Any], ctx: BotPlatformToolContext
) -> str:
    kb_id = _parse_uuid(args.get("kb_id"), field_name="kb_id")
    doc_id = _parse_uuid(args.get("doc_id"), field_name="doc_id")
    raw_content = str(args.get("content") or "").strip()
    if not raw_content:
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="validation_error",
            data={"field": "content"},
        )
    content = sanitize_content(raw_content)
    if not content.strip():
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="validation_error",
            data={"field": "content"},
        )
    kb = await kb_api.check_kb_access(kb_id, ctx.user, require_write=True)
    doc = await Document.filter(id=doc_id, knowledge_base_id=kb_id).first()
    if doc is None:
        raise BusinessError(
            code=ResponseCode.DOCUMENT_NOT_FOUND,
            msg_key="document_not_found",
            status_code=404,
        )
    kb_api.ensure_document_is_locally_managed(doc)

    token_count = len(content) // 4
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
            new_index = await (
                DocumentChunk.filter(document_id=doc_id).using_db(connection).count()
            )
            chunk = await DocumentChunk.create(
                document_id=doc_id,
                content=content,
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
                kb.__class__.filter(id=kb_id)
                .using_db(connection)
                .update(
                    total_chunks=F("total_chunks") + 1,
                    total_tokens=F("total_tokens") + token_count,
                )
            )
    except Exception as exc:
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
        ) from exc

    assert chunk is not None
    if doc.status == DocumentStatus.COMPLETED.value:
        try:
            await index_lexical_chunk(chunk.id)
        except Exception:
            logger.exception("Failed to index new chunk %s lexically", chunk.id)
            kb_api._retry_lexical_document(doc.id)

    await AuditLogService.log(
        user=ctx.user,
        action="create_document_chunk",
        resource_type="document_chunk",
        resource_id=chunk.id,
        resource_name=f"{doc.name}#{new_index}",
        operation="create",
        status="success",
        request=None,
        changes=AuditLogService.build_changes(
            {}, AuditLogService.snapshot(chunk, "document_chunk")
        ),
        metadata={"kb_id": str(kb_id), "doc_id": str(doc_id), "source": "colsland_bot"},
    )
    return json.dumps(
        {
            "success": True,
            "chunk_id": str(chunk.id),
            "chunk_index": chunk.chunk_index,
            "doc_id": str(doc.id),
        },
        ensure_ascii=False,
    )


def _update_kb_chunk_schema(_user: Any) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "platform_update_kb_chunk",
            "description": "Edit the text content of an existing knowledge base chunk.",
            "parameters": {
                "type": "object",
                "properties": {
                    "kb_id": {"type": "string"},
                    "doc_id": {"type": "string"},
                    "chunk_id": {"type": "string"},
                    "content": {"type": "string"},
                },
                "required": ["kb_id", "doc_id", "chunk_id", "content"],
                "additionalProperties": False,
            },
        },
    }


async def _exec_update_kb_chunk(
    args: dict[str, Any], ctx: BotPlatformToolContext
) -> str:
    kb_id = _parse_uuid(args.get("kb_id"), field_name="kb_id")
    doc_id = _parse_uuid(args.get("doc_id"), field_name="doc_id")
    chunk_id = _parse_uuid(args.get("chunk_id"), field_name="chunk_id")
    raw_content = str(args.get("content") or "").strip()
    if not raw_content:
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="validation_error",
            data={"field": "content"},
        )
    content = sanitize_content(raw_content)
    if not content.strip():
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="validation_error",
            data={"field": "content"},
        )
    kb = await kb_api.check_kb_access(kb_id, ctx.user, require_write=True)
    doc = await Document.filter(id=doc_id, knowledge_base_id=kb_id).first()
    if doc is None:
        raise BusinessError(
            code=ResponseCode.DOCUMENT_NOT_FOUND,
            msg_key="document_not_found",
            status_code=404,
        )
    kb_api.ensure_document_is_locally_managed(doc)
    chunk = await DocumentChunk.filter(id=chunk_id, document_id=doc_id).first()
    if chunk is None:
        raise BusinessError(
            code=ResponseCode.NOT_FOUND,
            msg_key="chunk_not_found",
            status_code=404,
        )

    new_token_count = len(content) // 4
    embedding_model_id = str(kb.embedding_model_id) if kb.embedding_model_id else None
    team_id = str(kb.team_id) if kb.team_id else None
    vector_store = VectorStore(
        embedding_model_id=embedding_model_id,
        team_id=team_id,
    )

    vector_updated = False
    old_content = chunk.content
    audit_before: dict[str, Any] = {}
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
            locked_chunk.content = content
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
                kb.__class__.filter(id=kb_id)
                .using_db(connection)
                .update(total_tokens=F("total_tokens") + token_diff)
            )
            chunk = locked_chunk
    except DimensionMismatchError as exc:
        logger.warning("Dimension mismatch for chunk %s: %s", chunk_id, exc)
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="kb_embedding_dimension_mismatch",
        ) from exc
    except Exception as exc:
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
            exc,
            exc_info=True,
        )
        raise BusinessError(
            code=ResponseCode.UNKNOWN_ERROR,
            msg_key="vector_update_failed",
        ) from exc

    try:
        await index_lexical_chunk(chunk.id)
    except Exception:
        logger.exception("Failed to index updated chunk %s lexically", chunk.id)
        kb_api._retry_lexical_document(doc.id)

    await AuditLogService.log(
        user=ctx.user,
        action="update_document_chunk",
        resource_type="document_chunk",
        resource_id=chunk.id,
        resource_name=f"chunk#{chunk.chunk_index}",
        operation="update",
        status="success",
        request=None,
        changes=AuditLogService.build_changes(
            audit_before, AuditLogService.snapshot(chunk, "document_chunk")
        ),
        metadata={"kb_id": str(kb_id), "doc_id": str(doc_id), "source": "colsland_bot"},
    )
    return json.dumps(
        {
            "success": True,
            "chunk_id": str(chunk.id),
            "token_count": chunk.token_count,
        },
        ensure_ascii=False,
    )


def _delete_kb_chunk_schema(_user: Any) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "platform_delete_kb_chunk",
            "description": "Permanently delete a chunk from a knowledge base document. Requires explicit user approval.",
            "parameters": {
                "type": "object",
                "properties": {
                    "kb_id": {"type": "string"},
                    "doc_id": {"type": "string"},
                    "chunk_id": {"type": "string"},
                },
                "required": ["kb_id", "doc_id", "chunk_id"],
                "additionalProperties": False,
            },
        },
    }


async def _prepare_delete_chunk_approval(
    args: dict[str, Any], ctx: BotPlatformToolContext
) -> BotPlatformApprovalPlan:
    kb_id = _parse_uuid(args.get("kb_id"), field_name="kb_id")
    doc_id = _parse_uuid(args.get("doc_id"), field_name="doc_id")
    chunk_id = _parse_uuid(args.get("chunk_id"), field_name="chunk_id")
    kb = await kb_api.check_kb_access(kb_id, ctx.user, require_write=True)
    doc = await Document.filter(id=doc_id, knowledge_base_id=kb_id).first()
    if doc is None:
        raise BusinessError(
            code=ResponseCode.DOCUMENT_NOT_FOUND,
            msg_key="document_not_found",
            status_code=404,
        )
    kb_api.ensure_document_is_locally_managed(doc)
    chunk = await DocumentChunk.filter(id=chunk_id, document_id=doc_id).first()
    if chunk is None:
        raise BusinessError(
            code=ResponseCode.NOT_FOUND, msg_key="chunk_not_found", status_code=404
        )
    return BotPlatformApprovalPlan(
        team_id=kb.team_id,
        preview={"kb_id": str(kb_id), "doc_id": str(doc_id), "chunk_id": str(chunk_id)},
    )


async def _exec_delete_kb_chunk(
    args: dict[str, Any], ctx: BotPlatformToolContext
) -> str:
    kb_id = _parse_uuid(args.get("kb_id"), field_name="kb_id")
    doc_id = _parse_uuid(args.get("doc_id"), field_name="doc_id")
    chunk_id = _parse_uuid(args.get("chunk_id"), field_name="chunk_id")
    kb = await kb_api.check_kb_access(kb_id, ctx.user, require_write=True)
    doc = await Document.filter(id=doc_id, knowledge_base_id=kb_id).first()
    if doc is None:
        raise BusinessError(
            code=ResponseCode.DOCUMENT_NOT_FOUND,
            msg_key="document_not_found",
            status_code=404,
        )
    kb_api.ensure_document_is_locally_managed(doc)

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
                code=ResponseCode.NOT_FOUND,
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
            kb.__class__.filter(id=kb_id)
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
        kb_api._retry_lexical_document(doc.id)

    await AuditLogService.log(
        user=ctx.user,
        action="delete_document_chunk",
        resource_type="document_chunk",
        resource_id=chunk_id,
        resource_name=f"chunk#{chunk_index}",
        operation="delete",
        status="success",
        request=None,
        changes=AuditLogService.build_changes(audit_before, {}),
        metadata={"kb_id": str(kb_id), "doc_id": str(doc_id), "source": "colsland_bot"},
    )
    return json.dumps(
        {
            "success": True,
            "kb_id": str(kb_id),
            "doc_id": str(doc_id),
            "chunk_id": str(chunk_id),
        },
        ensure_ascii=False,
    )


# ---------------------------------------------------------------------------
# AppAuthoring: Workflow add/delete node & update edges
# ---------------------------------------------------------------------------


def _add_workflow_node_schema(_user: Any) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "platform_add_workflow_node",
            "description": "Add a node to a workflow definition and return static validation status.",
            "parameters": {
                "type": "object",
                "properties": {
                    "workflow_id": {"type": "string"},
                    "node": {
                        "type": "object",
                        "description": "ReactFlow node object with id, type, position, data.",
                    },
                },
                "required": ["workflow_id", "node"],
                "additionalProperties": False,
            },
        },
    }


async def _exec_add_workflow_node(
    args: dict[str, Any], ctx: BotPlatformToolContext
) -> str:
    workflow_id = _parse_uuid(args.get("workflow_id"), field_name="workflow_id")
    node = args.get("node")
    if not isinstance(node, dict) or not node.get("id") or not node.get("type"):
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="validation_error",
            data={"field": "node", "detail": "node object must include id and type"},
        )
    workflow = await check_workflow_access(workflow_id, ctx.user, require_write=True)
    await check_team_permission(workflow.team_id, ctx.user, "workflow:update")
    definition = copy.deepcopy(
        workflow.definition
        if isinstance(workflow.definition, dict)
        else {"nodes": [], "edges": []}
    )
    nodes = definition.setdefault("nodes", [])
    if any(isinstance(n, dict) and str(n.get("id")) == str(node["id"]) for n in nodes):
        raise BusinessError(
            code=ResponseCode.DUPLICATE_NAME,
            msg_key="validation_error",
            data={"field": "node.id", "detail": "node id already exists"},
        )
    nodes.append(node)
    await workflows_api.reject_container_approval_nodes(workflow.team_id, definition)
    invalid_approvers = await validate_pause_approvers(workflow.team_id, definition)
    if invalid_approvers:
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="workflow_pause_invalid_approvers",
            status_code=400,
            users=", ".join(invalid_approvers[:5]),
        )
    await ToolConnectionService.assert_definition_bindings_allowed(
        actor=ctx.user,
        team_id=workflow.team_id,
        definition=definition,
    )
    errors = await _validate_workflow_definition(workflow, definition)
    workflow.definition = definition
    workflow.version = (workflow.version or 0) + 1
    await workflow.save(update_fields=["definition", "version"])
    await AuditLogService.log(
        user=ctx.user,
        action="update_workflow",
        resource_type="workflow",
        resource_id=workflow.id,
        resource_name=workflow.name,
        operation="update",
        status="success",
        request=None,
        metadata={"added_node_id": str(node["id"]), "source": "colsland_bot"},
    )
    return json.dumps(
        {
            "success": True,
            "workflow_id": str(workflow.id),
            "node_id": str(node["id"]),
            "node_count": len(nodes),
            "valid": len(errors) == 0,
            "validation_errors": errors,
        },
        ensure_ascii=False,
    )


def _delete_workflow_node_schema(_user: Any) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "platform_delete_workflow_node",
            "description": "Delete a node and its connected edges from a workflow definition.",
            "parameters": {
                "type": "object",
                "properties": {
                    "workflow_id": {"type": "string"},
                    "node_id": {"type": "string"},
                },
                "required": ["workflow_id", "node_id"],
                "additionalProperties": False,
            },
        },
    }


async def _exec_delete_workflow_node(
    args: dict[str, Any], ctx: BotPlatformToolContext
) -> str:
    workflow_id = _parse_uuid(args.get("workflow_id"), field_name="workflow_id")
    node_id = str(args.get("node_id") or "").strip()
    workflow = await check_workflow_access(workflow_id, ctx.user, require_write=True)
    await check_team_permission(workflow.team_id, ctx.user, "workflow:update")
    definition = copy.deepcopy(
        workflow.definition
        if isinstance(workflow.definition, dict)
        else {"nodes": [], "edges": []}
    )
    nodes = definition.get("nodes") or []
    kept_nodes = [
        n for n in nodes if not (isinstance(n, dict) and str(n.get("id")) == node_id)
    ]
    if len(kept_nodes) == len(nodes):
        raise BusinessError(
            code=ResponseCode.NOT_FOUND,
            msg_key="validation_error",
            status_code=404,
            data={"field": "node_id", "detail": f"Node {node_id} not found"},
        )
    edges = definition.get("edges") or []
    kept_edges = [
        e
        for e in edges
        if not (
            isinstance(e, dict)
            and (str(e.get("source")) == node_id or str(e.get("target")) == node_id)
        )
    ]
    definition["nodes"] = kept_nodes
    definition["edges"] = kept_edges
    await workflows_api.reject_container_approval_nodes(workflow.team_id, definition)
    invalid_approvers = await validate_pause_approvers(workflow.team_id, definition)
    if invalid_approvers:
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="workflow_pause_invalid_approvers",
            status_code=400,
            users=", ".join(invalid_approvers[:5]),
        )
    await ToolConnectionService.assert_definition_bindings_allowed(
        actor=ctx.user,
        team_id=workflow.team_id,
        definition=definition,
    )
    errors = await _validate_workflow_definition(workflow, definition)
    workflow.definition = definition
    workflow.version = (workflow.version or 0) + 1
    await workflow.save(update_fields=["definition", "version"])
    await AuditLogService.log(
        user=ctx.user,
        action="update_workflow",
        resource_type="workflow",
        resource_id=workflow.id,
        resource_name=workflow.name,
        operation="update",
        status="success",
        request=None,
        metadata={"deleted_node_id": node_id, "source": "colsland_bot"},
    )
    return json.dumps(
        {
            "success": True,
            "workflow_id": str(workflow.id),
            "deleted_node_id": node_id,
            "removed_edges": len(edges) - len(kept_edges),
            "valid": len(errors) == 0,
            "validation_errors": errors,
        },
        ensure_ascii=False,
    )


def _update_workflow_edges_schema(_user: Any) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "platform_update_workflow_edges",
            "description": "Replace the edges list of a workflow definition and return static validation status.",
            "parameters": {
                "type": "object",
                "properties": {
                    "workflow_id": {"type": "string"},
                    "edges": {"type": "array", "items": {"type": "object"}},
                },
                "required": ["workflow_id", "edges"],
                "additionalProperties": False,
            },
        },
    }


async def _exec_update_workflow_edges(
    args: dict[str, Any], ctx: BotPlatformToolContext
) -> str:
    workflow_id = _parse_uuid(args.get("workflow_id"), field_name="workflow_id")
    edges = args.get("edges")
    if not isinstance(edges, list):
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="validation_error",
            data={"field": "edges", "detail": "must be an array"},
        )
    workflow = await check_workflow_access(workflow_id, ctx.user, require_write=True)
    await check_team_permission(workflow.team_id, ctx.user, "workflow:update")
    definition = copy.deepcopy(
        workflow.definition
        if isinstance(workflow.definition, dict)
        else {"nodes": [], "edges": []}
    )
    definition["edges"] = edges
    await workflows_api.reject_container_approval_nodes(workflow.team_id, definition)
    invalid_approvers = await validate_pause_approvers(workflow.team_id, definition)
    if invalid_approvers:
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="workflow_pause_invalid_approvers",
            status_code=400,
            users=", ".join(invalid_approvers[:5]),
        )
    await ToolConnectionService.assert_definition_bindings_allowed(
        actor=ctx.user,
        team_id=workflow.team_id,
        definition=definition,
    )
    errors = await _validate_workflow_definition(workflow, definition)
    workflow.definition = definition
    workflow.version = (workflow.version or 0) + 1
    await workflow.save(update_fields=["definition", "version"])
    await AuditLogService.log(
        user=ctx.user,
        action="update_workflow",
        resource_type="workflow",
        resource_id=workflow.id,
        resource_name=workflow.name,
        operation="update",
        status="success",
        request=None,
        metadata={"edge_count": len(edges), "source": "colsland_bot"},
    )
    return json.dumps(
        {
            "success": True,
            "workflow_id": str(workflow.id),
            "edge_count": len(edges),
            "valid": len(errors) == 0,
            "validation_errors": errors,
        },
        ensure_ascii=False,
    )


# ---------------------------------------------------------------------------
# Register Medium-Priority Extended Tools (20 total)
# ---------------------------------------------------------------------------

for _spec in (
    BotPlatformToolSpec(
        name="platform_update_api_key",
        group=GROUP_ACCOUNT,
        display_name_key="tool_platform_update_api_key",
        build_schema=_update_api_key_schema,
        execute=_exec_update_api_key,
        required_permission="apikey:update",
    ),
    BotPlatformToolSpec(
        name="platform_toggle_api_key",
        group=GROUP_ACCOUNT,
        display_name_key="tool_platform_toggle_api_key",
        build_schema=_toggle_api_key_schema,
        execute=_exec_toggle_api_key,
        required_permission="apikey:update",
        requires_approval=True,
        prepare_approval=_prepare_toggle_api_key_approval,
    ),
    BotPlatformToolSpec(
        name="platform_list_conversations",
        group=GROUP_ACCOUNT,
        display_name_key="tool_platform_list_conversations",
        build_schema=_list_conversations_schema,
        execute=_exec_list_conversations,
        required_permission="conversation:read",
        clearable_after_idle=True,
    ),
    BotPlatformToolSpec(
        name="platform_delete_conversation",
        group=GROUP_ACCOUNT,
        display_name_key="tool_platform_delete_conversation",
        build_schema=_delete_conversation_schema,
        execute=_exec_delete_conversation,
        required_permission="conversation:delete",
        requires_approval=True,
        prepare_approval=_prepare_delete_conversation_approval,
    ),
    BotPlatformToolSpec(
        name="platform_list_memories",
        group=GROUP_ACCOUNT,
        display_name_key="tool_platform_list_memories",
        build_schema=_list_memories_schema,
        execute=_exec_list_memories,
        clearable_after_idle=True,
    ),
    BotPlatformToolSpec(
        name="platform_delete_memory",
        group=GROUP_ACCOUNT,
        display_name_key="tool_platform_delete_memory",
        build_schema=_delete_memory_schema,
        execute=_exec_delete_memory,
        requires_approval=True,
        prepare_approval=_prepare_delete_memory_approval,
    ),
    BotPlatformToolSpec(
        name="platform_transfer_team_ownership",
        group=GROUP_TEAM,
        display_name_key="tool_platform_transfer_team_ownership",
        build_schema=_transfer_team_ownership_schema,
        execute=_exec_transfer_ownership,
        required_permission="team:manage",
        requires_approval=True,
        prepare_approval=_prepare_transfer_ownership_approval,
    ),
    BotPlatformToolSpec(
        name="platform_leave_team",
        group=GROUP_TEAM,
        display_name_key="tool_platform_leave_team",
        build_schema=_leave_team_schema,
        execute=_exec_leave_team,
        required_permission="team:read",
        requires_approval=True,
        prepare_approval=_prepare_leave_team_approval,
    ),
    BotPlatformToolSpec(
        name="platform_share_tool",
        group=GROUP_AUTHORING,
        display_name_key="tool_platform_share_tool",
        build_schema=_share_tool_schema,
        execute=_exec_share_tool,
        requires_approval=True,
        prepare_approval=_prepare_share_tool_approval,
    ),
    BotPlatformToolSpec(
        name="platform_create_mcp_server",
        group=GROUP_AUTHORING,
        display_name_key="tool_platform_create_mcp_server",
        build_schema=_create_mcp_server_schema,
        execute=_exec_create_mcp_server,
        required_permission="tool:create",
    ),
    BotPlatformToolSpec(
        name="platform_update_mcp_server",
        group=GROUP_AUTHORING,
        display_name_key="tool_platform_update_mcp_server",
        build_schema=_update_mcp_server_schema,
        execute=_exec_update_mcp_server,
        required_permission="tool:update",
    ),
    BotPlatformToolSpec(
        name="platform_delete_mcp_server",
        group=GROUP_AUTHORING,
        display_name_key="tool_platform_delete_mcp_server",
        build_schema=_delete_mcp_server_schema,
        execute=_exec_delete_mcp_server,
        required_permission="tool:delete",
        requires_approval=True,
        prepare_approval=_prepare_delete_mcp_approval,
    ),
    BotPlatformToolSpec(
        name="platform_update_kb_document",
        group=GROUP_KB,
        display_name_key="tool_platform_update_kb_document",
        build_schema=_update_kb_document_schema,
        execute=_exec_update_kb_document,
        required_permission="kb:update",
    ),
    BotPlatformToolSpec(
        name="platform_list_kb_chunks",
        group=GROUP_KB,
        display_name_key="tool_platform_list_kb_chunks",
        build_schema=_list_kb_chunks_schema,
        execute=_exec_list_kb_chunks,
        required_permission="kb:read",
        clearable_after_idle=True,
    ),
    BotPlatformToolSpec(
        name="platform_create_kb_chunk",
        group=GROUP_KB,
        display_name_key="tool_platform_create_kb_chunk",
        build_schema=_create_kb_chunk_schema,
        execute=_exec_create_kb_chunk,
        required_permission="kb:update",
    ),
    BotPlatformToolSpec(
        name="platform_update_kb_chunk",
        group=GROUP_KB,
        display_name_key="tool_platform_update_kb_chunk",
        build_schema=_update_kb_chunk_schema,
        execute=_exec_update_kb_chunk,
        required_permission="kb:update",
    ),
    BotPlatformToolSpec(
        name="platform_delete_kb_chunk",
        group=GROUP_KB,
        display_name_key="tool_platform_delete_kb_chunk",
        build_schema=_delete_kb_chunk_schema,
        execute=_exec_delete_kb_chunk,
        required_permission="kb:delete",
        requires_approval=True,
        prepare_approval=_prepare_delete_chunk_approval,
    ),
    BotPlatformToolSpec(
        name="platform_add_workflow_node",
        group=GROUP_APP_AUTHORING,
        display_name_key="tool_platform_add_workflow_node",
        build_schema=_add_workflow_node_schema,
        execute=_exec_add_workflow_node,
        required_permission="workflow:update",
    ),
    BotPlatformToolSpec(
        name="platform_delete_workflow_node",
        group=GROUP_APP_AUTHORING,
        display_name_key="tool_platform_delete_workflow_node",
        build_schema=_delete_workflow_node_schema,
        execute=_exec_delete_workflow_node,
        required_permission="workflow:update",
    ),
    BotPlatformToolSpec(
        name="platform_update_workflow_edges",
        group=GROUP_APP_AUTHORING,
        display_name_key="tool_platform_update_workflow_edges",
        build_schema=_update_workflow_edges_schema,
        execute=_exec_update_workflow_edges,
        required_permission="workflow:update",
    ),
):
    register_bot_platform_tool(_spec)
