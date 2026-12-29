"""Stage 2 admin operations tools for Colsland Bot (strictly isolated by admin:*/audit:read)."""

from __future__ import annotations

import json
from typing import Any
from uuid import UUID

from tortoise.expressions import Q

from app.api.v1.admin.endpoints import site_settings as site_settings_api
from app.models.agent import Agent, Conversation
from app.models.audit_log import AuditLog
from app.models.knowledge_base import KnowledgeBase
from app.models.model import Model
from app.models.site_setting import SiteSetting
from app.models.user import Role, Team, TeamMember, User
from app.models.workflow import Workflow, WorkflowRun
from app.schemas.response import BusinessError, ResponseCode
from app.schemas.team import TeamMemberRole
from app.services.audit_log import AuditLogService
from app.services.colsland_bot_platform_tools import (
    BotPlatformApprovalPlan,
    BotPlatformToolContext,
    BotPlatformToolSpec,
    _resolve_user_approval_team_id,
    register_bot_platform_tool,
)

GROUP_ADMIN = "Admin"
_DESC_MAX_CHARS = 240
_VALID_USER_STATUSES = frozenset({"active", "inactive"})


def _enum_str(value: Any) -> str:
    return str(getattr(value, "value", value))


def _iso_or_none(value: Any) -> str | None:
    if value is None:
        return None
    return value.isoformat() if hasattr(value, "isoformat") else str(value)


def _truncate_text(value: str | None, max_chars: int = _DESC_MAX_CHARS) -> str | None:
    if not value:
        return None
    if len(value) <= max_chars:
        return value
    return value[: max_chars - 1].rstrip() + "…"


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
# 1. admin_get_dashboard_summary
# ---------------------------------------------------------------------------


def _dashboard_summary_schema(_user: Any) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "admin_get_dashboard_summary",
            "description": "Get system-wide admin dashboard counts (users, teams, agents, workflows, knowledge bases, conversations, runs).",
            "parameters": {
                "type": "object",
                "properties": {},
                "additionalProperties": False,
            },
        },
    }


async def _exec_dashboard_summary(
    _args: dict[str, Any], _ctx: BotPlatformToolContext
) -> str:
    return json.dumps(
        {
            "users_total": await User.all().count(),
            "users_active": await User.filter(is_active=True).count(),
            "teams_total": await Team.all().count(),
            "agents_total": await Agent.filter(is_colsland_bot=False).count(),
            "workflows_total": await Workflow.all().count(),
            "workflow_runs_total": await WorkflowRun.all().count(),
            "knowledge_bases_total": await KnowledgeBase.all().count(),
            "conversations_total": await Conversation.all().count(),
            "models_total": await Model.all().count(),
            "models_enabled": await Model.filter(is_enabled=True).count(),
        },
        ensure_ascii=False,
    )


# ---------------------------------------------------------------------------
# 2. admin_query_audit_logs
# ---------------------------------------------------------------------------


def _query_audit_logs_schema(_user: Any) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "admin_query_audit_logs",
            "description": "Query platform audit logs with optional filters by action, resource_type, resource_id, status, or username.",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "description": "Filter by audit action name.",
                    },
                    "resource_type": {
                        "type": "string",
                        "description": "Filter by resource type.",
                    },
                    "resource_id": {
                        "type": "string",
                        "description": "Filter by resource ID.",
                    },
                    "username": {
                        "type": "string",
                        "description": "Filter by actor username substring.",
                    },
                    "status": {
                        "type": "string",
                        "description": "Filter by status (e.g. success, failed).",
                    },
                    "limit": {
                        "type": "integer",
                        "description": "Max logs to return (1-50, default 20).",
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


async def _exec_query_audit_logs(
    args: dict[str, Any], _ctx: BotPlatformToolContext
) -> str:
    limit = _clamp_int(args.get("limit"), default=20, minimum=1, maximum=50)
    offset = _clamp_int(args.get("offset"), default=0, minimum=0, maximum=100_000)
    query = AuditLog.all()
    action = _clean_optional_str(args.get("action"))
    resource_type = _clean_optional_str(args.get("resource_type"))
    resource_id_raw = _clean_optional_str(args.get("resource_id"))
    resource_id = (
        _parse_uuid(resource_id_raw, field_name="resource_id")
        if resource_id_raw
        else None
    )
    username = _clean_optional_str(args.get("username"))
    status = _clean_optional_str(args.get("status"))

    if action:
        query = query.filter(action=action)
    if resource_type:
        query = query.filter(resource_type=resource_type)
    if resource_id is not None:
        query = query.filter(resource_id=resource_id)
    if username:
        query = query.filter(username__icontains=username)
    if status:
        query = query.filter(status=status)

    total = await query.count()
    logs = await query.order_by("-created_at").offset(offset).limit(limit)
    items = [
        {
            "id": str(row.id),
            "action": row.action,
            "operation": row.operation,
            "status": row.status,
            "username": row.username,
            "user_id": str(row.user_id) if row.user_id else None,
            "resource_type": row.resource_type,
            "resource_id": str(row.resource_id) if row.resource_id else None,
            "resource_name": row.resource_name,
            "created_at": _iso_or_none(row.created_at),
        }
        for row in logs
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
            "filters_applied": {
                "action": action,
                "resource_type": resource_type,
                "resource_id": str(resource_id) if resource_id is not None else None,
                "username": username,
                "status": status,
            },
            "items": items,
        },
        ensure_ascii=False,
    )


# ---------------------------------------------------------------------------
# 3. admin_list_users
# ---------------------------------------------------------------------------


def _list_users_schema(_user: Any) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "admin_list_users",
            "description": "List platform users with optional search and active/inactive filter (admin only).",
            "parameters": {
                "type": "object",
                "properties": {
                    "search": {
                        "type": "string",
                        "description": "Match username or email substring.",
                    },
                    "is_active": {
                        "type": "boolean",
                        "description": "Filter by active state.",
                    },
                    "limit": {
                        "type": "integer",
                        "description": "Max users to return (1-100, default 50).",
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


async def _exec_list_users(args: dict[str, Any], _ctx: BotPlatformToolContext) -> str:
    limit = _clamp_int(args.get("limit"), default=50, minimum=1, maximum=100)
    offset = _clamp_int(args.get("offset"), default=0, minimum=0, maximum=100_000)
    query = User.all()
    search = _clean_optional_str(args.get("search"))
    if search:
        query = query.filter(Q(username__icontains=search) | Q(email__icontains=search))
    if "is_active" in args and isinstance(args["is_active"], bool):
        query = query.filter(is_active=args["is_active"])

    total = await query.count()
    users = (
        await query.prefetch_related("roles")
        .order_by("-created_at")
        .offset(offset)
        .limit(limit)
    )
    items = [
        {
            "id": str(user.id),
            "username": user.username,
            "email": user.email,
            "is_active": bool(user.is_active),
            "is_superuser": bool(user.is_superuser),
            "approval_status": user.approval_status,
            "roles": [role.name for role in user.roles],
            "created_at": _iso_or_none(user.created_at),
        }
        for user in users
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


# ---------------------------------------------------------------------------
# 4. admin_list_roles
# ---------------------------------------------------------------------------


def _list_roles_schema(_user: Any) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "admin_list_roles",
            "description": "List platform roles and their permission codes (admin only).",
            "parameters": {
                "type": "object",
                "properties": {
                    "search": {
                        "type": "string",
                        "description": "Match role name or description.",
                    },
                    "include_permissions": {
                        "type": "boolean",
                        "description": "Include full permission code list per role (default true; set false for compact summary).",
                    },
                    "limit": {
                        "type": "integer",
                        "description": "Max roles to return (1-100, default 50).",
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


async def _exec_list_roles(args: dict[str, Any], _ctx: BotPlatformToolContext) -> str:
    limit = _clamp_int(args.get("limit"), default=50, minimum=1, maximum=100)
    offset = _clamp_int(args.get("offset"), default=0, minimum=0, maximum=100_000)
    query = Role.all()
    search = _clean_optional_str(args.get("search"))
    if search:
        query = query.filter(
            Q(name__icontains=search) | Q(description__icontains=search)
        )
    include_permissions = bool(args.get("include_permissions", True))
    total = await query.count()
    roles = (
        await query.prefetch_related("permissions")
        .order_by("name")
        .offset(offset)
        .limit(limit)
    )
    items = []
    for role in roles:
        perms = sorted(perm.code for perm in role.permissions)
        item: dict[str, Any] = {
            "id": str(role.id),
            "name": role.name,
            "description": _truncate_text(role.description),
            "permission_count": len(perms),
        }
        if include_permissions:
            item["permissions"] = perms
        items.append(item)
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


# ---------------------------------------------------------------------------
# 5. admin_list_models
# ---------------------------------------------------------------------------


def _list_models_schema(_user: Any) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "admin_list_models",
            "description": "List global AI models and their enabled status (never exposes API keys).",
            "parameters": {
                "type": "object",
                "properties": {
                    "model_type": {
                        "type": "string",
                        "description": "Optional model type filter.",
                    },
                    "enabled_only": {
                        "type": "boolean",
                        "description": "Return only enabled models.",
                    },
                    "limit": {
                        "type": "integer",
                        "description": "Max models to return (1-100, default 50).",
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


async def _exec_list_models(args: dict[str, Any], _ctx: BotPlatformToolContext) -> str:
    limit = _clamp_int(args.get("limit"), default=50, minimum=1, maximum=100)
    offset = _clamp_int(args.get("offset"), default=0, minimum=0, maximum=100_000)
    query = Model.all()
    model_type = _clean_optional_str(args.get("model_type"))
    enabled_only = bool(args.get("enabled_only", False))
    if model_type:
        query = query.filter(model_type=model_type)
    if enabled_only:
        query = query.filter(is_enabled=True)

    total = await query.count()
    models = (
        await query.order_by("sort_order", "-created_at").offset(offset).limit(limit)
    )
    items = [
        {
            "id": str(model.id),
            "name": model.name,
            "provider": _enum_str(model.provider),
            "model_identifier": model.model_id,
            "model_type": _enum_str(model.model_type),
            "is_enabled": bool(model.is_enabled),
            "is_default": bool(model.is_default),
            "has_api_key": bool(model.api_key),
        }
        for model in models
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
            "filters_applied": {
                "model_type": model_type,
                "enabled_only": enabled_only,
            },
            "items": items,
        },
        ensure_ascii=False,
    )


# ---------------------------------------------------------------------------
# 6. admin_get_site_settings
# ---------------------------------------------------------------------------


def _get_site_settings_schema(_user: Any) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "admin_get_site_settings",
            "description": "Read non-integration site settings (sensitive secret keys are always masked as '***').",
            "parameters": {
                "type": "object",
                "properties": {
                    "category": {
                        "type": "string",
                        "description": "Optional setting category filter.",
                    },
                    "keys": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Optional explicit list of setting keys to fetch.",
                    },
                },
                "additionalProperties": False,
            },
        },
    }


async def _exec_get_site_settings(
    args: dict[str, Any], _ctx: BotPlatformToolContext
) -> str:
    query = SiteSetting.all()
    category = _clean_optional_str(args.get("category"))
    if category:
        query = query.filter(category=category)
    raw_keys = args.get("keys")
    if isinstance(raw_keys, list) and raw_keys:
        clean_keys = [str(k).strip() for k in raw_keys if str(k).strip()]
        if clean_keys:
            query = query.filter(key__in=clean_keys)

    rows = await query.order_by("category", "key")
    settings: dict[str, Any] = {}
    masked_keys: list[str] = []
    for row in rows:
        if site_settings_api._is_integration_setting(row.key):
            continue
        if row.key in site_settings_api.SENSITIVE_SETTING_KEYS:
            if row.value:
                settings[row.key] = "***"
                masked_keys.append(row.key)
            else:
                settings[row.key] = None
        else:
            settings[row.key] = SiteSetting._convert_setting_value(
                row.key, row.value, row.value_type
            )
    return json.dumps(
        {
            "matched": len(settings),
            "masked_keys": masked_keys,
            "settings": settings,
        },
        ensure_ascii=False,
    )


# ---------------------------------------------------------------------------
# 7. admin_update_user_status (requires approval)
# ---------------------------------------------------------------------------


async def _validate_user_status_args(
    args: dict[str, Any],
) -> tuple[User, str]:
    user_id = _parse_uuid(args.get("user_id"), field_name="user_id")
    status = str(args.get("status") or "").strip().lower()
    if status not in _VALID_USER_STATUSES:
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="validation_error",
            data={"field": "status", "allowed": sorted(_VALID_USER_STATUSES)},
        )
    target = await User.get_or_none(id=user_id)
    if target is None:
        raise BusinessError(
            code=ResponseCode.USER_NOT_FOUND,
            msg_key="user_with_id_not_exists",
            status_code=404,
        )
    if status == "inactive" and target.is_superuser:
        raise BusinessError(
            code=ResponseCode.CANNOT_DEACTIVATE_SUPERUSER,
            msg_key="cannot_deactivate_superuser",
        )
    if status == "active" and target.is_active:
        raise BusinessError(
            code=ResponseCode.USER_ALREADY_ACTIVE,
            msg_key="user_already_active",
        )
    if status == "inactive" and not target.is_active:
        raise BusinessError(
            code=ResponseCode.USER_ALREADY_INACTIVE,
            msg_key="user_already_inactive",
        )
    return target, status


def _update_user_status_schema(_user: Any) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "admin_update_user_status",
            "description": "Activate or deactivate a platform user (cannot deactivate superusers). Requires explicit user approval.",
            "parameters": {
                "type": "object",
                "properties": {
                    "user_id": {
                        "type": "string",
                        "description": "UUID of the target user.",
                    },
                    "status": {
                        "type": "string",
                        "enum": sorted(_VALID_USER_STATUSES),
                        "description": "Target status: active or inactive.",
                    },
                },
                "required": ["user_id", "status"],
                "additionalProperties": False,
            },
        },
    }


async def _prepare_update_user_status_approval(
    args: dict[str, Any], _ctx: BotPlatformToolContext
) -> BotPlatformApprovalPlan:
    target, status = await _validate_user_status_args(args)
    return BotPlatformApprovalPlan(
        preview={
            "action": "update_user_status",
            "user_id": str(target.id),
            "username": target.username,
            "current_active": bool(target.is_active),
            "target_status": status,
        }
    )


async def _exec_update_user_status(
    args: dict[str, Any], ctx: BotPlatformToolContext
) -> str:
    target, status = await _validate_user_status_args(args)
    audit_before = AuditLogService.snapshot(target, "user")
    if status == "active":
        target.is_active = True
        target.approval_status = "approved"
        await target.save(update_fields=["is_active", "approval_status"])
        action = "activate_user"
    else:
        target.is_active = False
        await target.save(update_fields=["is_active"])
        action = "deactivate_user"

    await AuditLogService.log(
        user=ctx.user,
        action=action,
        resource_type="user",
        resource_id=target.id,
        resource_name=target.username,
        operation="update",
        status="success",
        request=None,
        changes=AuditLogService.build_changes(
            audit_before, AuditLogService.snapshot(target, "user")
        ),
        metadata={"source": "colsland_bot"},
    )
    return json.dumps(
        {
            "success": True,
            "user_id": str(target.id),
            "username": target.username,
            "is_active": bool(target.is_active),
            "approval_status": target.approval_status,
        },
        ensure_ascii=False,
    )


# ---------------------------------------------------------------------------
# 8. admin_create_team (requires approval)
# ---------------------------------------------------------------------------


def _create_team_schema(_user: Any) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "admin_create_team",
            "description": "Create a new platform team owned by the caller (admin only). Requires explicit user approval.",
            "parameters": {
                "type": "object",
                "properties": {
                    "name": {"type": "string", "description": "Unique team name."},
                    "description": {
                        "type": "string",
                        "description": "Optional team description.",
                    },
                },
                "required": ["name"],
                "additionalProperties": False,
            },
        },
    }


async def _prepare_create_team_approval(
    args: dict[str, Any], _ctx: BotPlatformToolContext
) -> BotPlatformApprovalPlan:
    name = str(args.get("name") or "").strip()
    if not name:
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="validation_error",
            data={"field": "name"},
        )
    if await Team.filter(name=name).exists():
        raise BusinessError(
            code=ResponseCode.TEAM_NAME_EXISTS,
            msg_key="team_name_exists",
        )
    return BotPlatformApprovalPlan(
        preview={
            "action": "create_team",
            "name": name,
            "description": args.get("description"),
        }
    )


async def _exec_create_team(args: dict[str, Any], ctx: BotPlatformToolContext) -> str:
    name = str(args.get("name") or "").strip()
    if not name:
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="validation_error",
            data={"field": "name"},
        )
    if await Team.filter(name=name).exists():
        raise BusinessError(
            code=ResponseCode.TEAM_NAME_EXISTS,
            msg_key="team_name_exists",
        )
    team = await Team.create(
        name=name,
        description=args.get("description"),
        owner=ctx.user,
    )
    await TeamMember.create(
        team=team,
        user=ctx.user,
        role=TeamMemberRole.OWNER,
    )
    await AuditLogService.log(
        user=ctx.user,
        action="create_team",
        resource_type="team",
        resource_id=team.id,
        resource_name=team.name,
        operation="create",
        status="success",
        request=None,
        changes=AuditLogService.build_changes(
            {}, AuditLogService.snapshot(team, "team")
        ),
        metadata={"source": "colsland_bot"},
    )
    return json.dumps(
        {
            "success": True,
            "id": str(team.id),
            "team_id": str(team.id),
            "name": team.name,
            "description": team.description,
            "owner_id": str(ctx.user.id),
            "created_at": _iso_or_none(team.created_at),
        },
        ensure_ascii=False,
    )


# ---------------------------------------------------------------------------
# 9. admin_delete_team (requires approval)
# ---------------------------------------------------------------------------


async def _load_deletable_team(team_id: UUID) -> Team:
    team = await Team.get_or_none(id=team_id)
    if team is None:
        raise BusinessError(
            code=ResponseCode.TEAM_NOT_FOUND,
            msg_key="team_not_found",
            status_code=404,
        )
    if team.is_default:
        raise BusinessError(
            code=ResponseCode.CANNOT_DELETE_DEFAULT_TEAM,
            msg_key="cannot_delete_default_team",
        )
    return team


def _delete_team_schema(_user: Any) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "admin_delete_team",
            "description": "Permanently delete a non-default team (admin only). Requires explicit user approval.",
            "parameters": {
                "type": "object",
                "properties": {
                    "team_id": {
                        "type": "string",
                        "description": "UUID of the team to delete.",
                    },
                },
                "required": ["team_id"],
                "additionalProperties": False,
            },
        },
    }


async def _prepare_delete_team_approval(
    args: dict[str, Any], ctx: BotPlatformToolContext
) -> BotPlatformApprovalPlan:
    team_id = _parse_uuid(args.get("team_id"), field_name="team_id")
    team = await _load_deletable_team(team_id)
    # Anchor the approval execution to a surviving team the actor belongs to
    # (superusers may use any surviving team). Never anchor to the team being
    # deleted: CASCADE would remove the in-flight execution row. If no valid
    # surviving anchor exists, fail before creating a ToolExecution.
    anchor_team_id = await _resolve_user_approval_team_id(
        ctx.user, exclude_team_id=team.id
    )
    if anchor_team_id is None:
        raise BusinessError(
            code=ResponseCode.TOOL_APPROVAL_INPUT_INVALID,
            msg_key="tool_approval_unavailable",
            status_code=400,
        )
    return BotPlatformApprovalPlan(
        team_id=anchor_team_id,
        preview={
            "action": "delete_team",
            "team_id": str(team.id),
            "team_name": team.name,
        },
    )


async def _exec_delete_team(args: dict[str, Any], ctx: BotPlatformToolContext) -> str:
    team_id = _parse_uuid(args.get("team_id"), field_name="team_id")
    team = await _load_deletable_team(team_id)
    audit_before = AuditLogService.snapshot(team, "team")
    payload = {
        "success": True,
        "team_id": str(team.id),
        "team_name": team.name,
    }
    await AuditLogService.log(
        user=ctx.user,
        action="delete_team",
        resource_type="team",
        resource_id=team.id,
        resource_name=team.name,
        operation="delete",
        status="success",
        request=None,
        changes=AuditLogService.build_changes(audit_before, {}),
        metadata={"source": "colsland_bot"},
    )
    await team.delete()
    return json.dumps(payload, ensure_ascii=False)


# ---------------------------------------------------------------------------
# 10. admin_toggle_model (requires approval)
# ---------------------------------------------------------------------------


def _toggle_model_schema(_user: Any) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "admin_toggle_model",
            "description": "Enable or disable a global AI model (admin only). Requires explicit user approval.",
            "parameters": {
                "type": "object",
                "properties": {
                    "model_id": {
                        "type": "string",
                        "description": "UUID of the model record.",
                    },
                    "is_enabled": {
                        "type": "boolean",
                        "description": "Target enabled state.",
                    },
                },
                "required": ["model_id", "is_enabled"],
                "additionalProperties": False,
            },
        },
    }


async def _load_model_and_flag(args: dict[str, Any]) -> tuple[Model, bool]:
    model_id = _parse_uuid(args.get("model_id"), field_name="model_id")
    is_enabled = args.get("is_enabled")
    if not isinstance(is_enabled, bool):
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="validation_error",
            data={"field": "is_enabled", "detail": "must be a boolean"},
        )
    model = await Model.get_or_none(id=model_id)
    if model is None:
        raise BusinessError(
            code=ResponseCode.MODEL_NOT_FOUND,
            msg_key="model_not_found",
            status_code=404,
        )
    return model, is_enabled


async def _prepare_toggle_model_approval(
    args: dict[str, Any], _ctx: BotPlatformToolContext
) -> BotPlatformApprovalPlan:
    model, is_enabled = await _load_model_and_flag(args)
    return BotPlatformApprovalPlan(
        preview={
            "action": "toggle_model",
            "model_id": str(model.id),
            "name": model.name,
            "current_enabled": bool(model.is_enabled),
            "target_enabled": is_enabled,
        }
    )


async def _exec_toggle_model(args: dict[str, Any], ctx: BotPlatformToolContext) -> str:
    model, is_enabled = await _load_model_and_flag(args)
    old_enabled = bool(model.is_enabled)
    model.is_enabled = is_enabled
    await model.save(update_fields=["is_enabled"])
    await AuditLogService.log(
        user=ctx.user,
        action="update_model",
        resource_type="model",
        resource_id=model.id,
        resource_name=model.name,
        operation="update",
        status="success",
        request=None,
        changes=AuditLogService.build_changes(
            {"is_enabled": old_enabled}, {"is_enabled": is_enabled}
        ),
        metadata={"source": "colsland_bot"},
    )
    return json.dumps(
        {
            "success": True,
            "model_id": str(model.id),
            "name": model.name,
            "is_enabled": is_enabled,
        },
        ensure_ascii=False,
    )


# ---------------------------------------------------------------------------
# 11. admin_update_site_settings (requires approval)
# ---------------------------------------------------------------------------


def _update_site_settings_schema(_user: Any) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "admin_update_site_settings",
            "description": (
                "Update one or more non-integration site settings. "
                "Sensitive secret keys are masked in previews and audit logs. Requires explicit user approval."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "settings": {
                        "type": "object",
                        "description": "Mapping of setting key to new value.",
                    },
                },
                "required": ["settings"],
                "additionalProperties": False,
            },
        },
    }


async def _validate_site_settings_patch(
    args: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, SiteSetting]]:
    patch = args.get("settings")
    if not isinstance(patch, dict) or not patch:
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="validation_error",
            data={"field": "settings", "detail": "must be a non-empty object"},
        )
    rows: dict[str, SiteSetting] = {}
    for key, value in patch.items():
        site_settings_api._reject_integration_setting(key)
        setting = await SiteSetting.get_or_none(key=key)
        if setting is None:
            raise BusinessError(
                code=ResponseCode.NOT_FOUND,
                msg_key="setting_not_found",
                data={"setting_key": key},
                status_code=404,
            )
        await site_settings_api._validate_setting_value(key, value, patch)
        rows[key] = setting
    await site_settings_api._validate_storage_settings_update(patch)
    return patch, rows


async def _prepare_update_site_settings_approval(
    args: dict[str, Any], _ctx: BotPlatformToolContext
) -> BotPlatformApprovalPlan:
    patch, rows = await _validate_site_settings_patch(args)
    masked_patch = {
        key: ("***" if key in site_settings_api.SENSITIVE_SETTING_KEYS else value)
        for key, value in patch.items()
    }
    return BotPlatformApprovalPlan(
        preview={
            "action": "update_site_settings",
            "keys": sorted(rows.keys()),
            "updates": masked_patch,
        }
    )


async def _exec_update_site_settings(
    args: dict[str, Any], ctx: BotPlatformToolContext
) -> str:
    patch, rows = await _validate_site_settings_patch(args)
    before: dict[str, Any] = {}
    after: dict[str, Any] = {}
    for key, new_value in patch.items():
        setting = rows[key]
        old_value = SiteSetting._convert_setting_value(
            setting.key, setting.value, setting.value_type
        )
        await SiteSetting.set_value(
            key=key,
            value=new_value,
            value_type=setting.value_type,
            category=setting.category,
            description=setting.description,
            is_public=setting.is_public,
        )
        if key in site_settings_api.SENSITIVE_SETTING_KEYS:
            before[key] = "***"
            after[key] = "***"
        else:
            before[key] = old_value
            after[key] = new_value

    await AuditLogService.log(
        user=ctx.user,
        action="update_site_settings",
        resource_type="site_setting",
        resource_id=None,
        resource_name="site_settings",
        operation="update",
        status="success",
        request=None,
        changes=AuditLogService.build_changes(before, after),
        metadata={"updated_keys": sorted(patch.keys()), "source": "colsland_bot"},
    )
    return json.dumps(
        {
            "success": True,
            "updated_keys": sorted(patch.keys()),
            "values": after,
        },
        ensure_ascii=False,
    )


# ---------------------------------------------------------------------------
# Register Stage 2 Admin tools (11 total)
# ---------------------------------------------------------------------------

for _spec in (
    BotPlatformToolSpec(
        name="admin_get_dashboard_summary",
        group=GROUP_ADMIN,
        display_name_key="tool_admin_get_dashboard_summary",
        build_schema=_dashboard_summary_schema,
        execute=_exec_dashboard_summary,
        required_permission="admin:dashboard:access",
        clearable_after_idle=True,
    ),
    BotPlatformToolSpec(
        name="admin_query_audit_logs",
        group=GROUP_ADMIN,
        display_name_key="tool_admin_query_audit_logs",
        build_schema=_query_audit_logs_schema,
        execute=_exec_query_audit_logs,
        required_permission="audit:read",
        clearable_after_idle=True,
    ),
    BotPlatformToolSpec(
        name="admin_list_users",
        group=GROUP_ADMIN,
        display_name_key="tool_admin_list_users",
        build_schema=_list_users_schema,
        execute=_exec_list_users,
        required_permission="admin:user:read",
        clearable_after_idle=True,
    ),
    BotPlatformToolSpec(
        name="admin_list_roles",
        group=GROUP_ADMIN,
        display_name_key="tool_admin_list_roles",
        build_schema=_list_roles_schema,
        execute=_exec_list_roles,
        required_permission="admin:role:read",
        clearable_after_idle=True,
    ),
    BotPlatformToolSpec(
        name="admin_list_models",
        group=GROUP_ADMIN,
        display_name_key="tool_admin_list_models",
        build_schema=_list_models_schema,
        execute=_exec_list_models,
        required_permission="admin:model:read",
        clearable_after_idle=True,
    ),
    BotPlatformToolSpec(
        name="admin_get_site_settings",
        group=GROUP_ADMIN,
        display_name_key="tool_admin_get_site_settings",
        build_schema=_get_site_settings_schema,
        execute=_exec_get_site_settings,
        required_permission="admin:settings:read",
        clearable_after_idle=True,
    ),
    BotPlatformToolSpec(
        name="admin_update_user_status",
        group=GROUP_ADMIN,
        display_name_key="tool_admin_update_user_status",
        build_schema=_update_user_status_schema,
        execute=_exec_update_user_status,
        required_permission="admin:user:update",
        requires_approval=True,
        prepare_approval=_prepare_update_user_status_approval,
    ),
    BotPlatformToolSpec(
        name="admin_create_team",
        group=GROUP_ADMIN,
        display_name_key="tool_admin_create_team",
        build_schema=_create_team_schema,
        execute=_exec_create_team,
        required_permission="admin:team:create",
        requires_approval=True,
        prepare_approval=_prepare_create_team_approval,
    ),
    BotPlatformToolSpec(
        name="admin_delete_team",
        group=GROUP_ADMIN,
        display_name_key="tool_admin_delete_team",
        build_schema=_delete_team_schema,
        execute=_exec_delete_team,
        required_permission="admin:team:delete",
        requires_approval=True,
        prepare_approval=_prepare_delete_team_approval,
    ),
    BotPlatformToolSpec(
        name="admin_toggle_model",
        group=GROUP_ADMIN,
        display_name_key="tool_admin_toggle_model",
        build_schema=_toggle_model_schema,
        execute=_exec_toggle_model,
        required_permission="admin:model:update",
        requires_approval=True,
        prepare_approval=_prepare_toggle_model_approval,
    ),
    BotPlatformToolSpec(
        name="admin_update_site_settings",
        group=GROUP_ADMIN,
        display_name_key="tool_admin_update_site_settings",
        build_schema=_update_site_settings_schema,
        execute=_exec_update_site_settings,
        required_permission="admin:settings:update",
        requires_approval=True,
        prepare_approval=_prepare_update_site_settings_approval,
    ),
):
    register_bot_platform_tool(_spec)
