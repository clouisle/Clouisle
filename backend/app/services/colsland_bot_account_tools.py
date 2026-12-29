"""Stage 1 personal account, team read-only, and approval inbox tools for Colsland Bot."""

from __future__ import annotations

import json
from typing import Any
from uuid import UUID

from tortoise.expressions import Q

from app.api.team_access import check_team_permission
from app.core.timezone import now_utc
from app.models.api_key import APIKey
from app.models.model import TeamModel
from app.models.tool_approval import ToolExecution
from app.models.user import Team, TeamMember
from app.schemas.response import BusinessError, ResponseCode
from app.services import tool_approvals
from app.services.audit_log import AuditLogService
from app.services.colsland_bot_platform_tools import (
    BotPlatformApprovalPlan,
    BotPlatformToolContext,
    BotPlatformToolSpec,
    register_bot_platform_tool,
)

GROUP_ACCOUNT = "Account"
_DESC_MAX_CHARS = 240
_VALID_API_KEY_STATUSES = frozenset({"active", "inactive", "expired"})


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


async def _load_owned_api_key(api_key_id: UUID, user_id: UUID) -> APIKey:
    api_key = await APIKey.get_or_none(id=api_key_id)
    if api_key is None:
        raise BusinessError(
            code=ResponseCode.NOT_FOUND,
            msg_key="api_key_not_found",
            status_code=404,
        )
    if api_key.user_id != user_id:
        raise BusinessError(
            code=ResponseCode.PERMISSION_DENIED,
            msg_key="permission_denied",
            status_code=403,
        )
    return api_key


# ---------------------------------------------------------------------------
# 1. platform_list_teams
# ---------------------------------------------------------------------------


def _list_teams_schema(_user: Any) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "platform_list_teams",
            "description": (
                "List teams visible to the current user along with their role in each team. "
                "Superusers may pass include_all=true to inspect all platform teams."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "keyword": {
                        "type": "string",
                        "description": "Optional search keyword matching team name or description.",
                    },
                    "include_all": {
                        "type": "boolean",
                        "description": "If true and caller is a superuser, list all platform teams.",
                    },
                    "limit": {
                        "type": "integer",
                        "description": "Maximum number of teams to return (1-100, default 50).",
                    },
                    "offset": {
                        "type": "integer",
                        "description": "Zero-based pagination offset (continue with next_offset from previous call).",
                    },
                },
                "additionalProperties": False,
            },
        },
    }


async def _exec_list_teams(args: dict[str, Any], ctx: BotPlatformToolContext) -> str:
    keyword = _clean_optional_str(args.get("keyword"))
    include_all = bool(args.get("include_all", False))
    limit = _clamp_int(args.get("limit"), default=50, minimum=1, maximum=100)
    offset = _clamp_int(args.get("offset"), default=0, minimum=0, maximum=100_000)

    include_all_applied = bool(getattr(ctx.user, "is_superuser", False) and include_all)
    items: list[dict[str, Any]] = []
    if include_all_applied:
        query = Team.all()
        if keyword:
            query = query.filter(
                Q(name__icontains=keyword) | Q(description__icontains=keyword)
            )
        total = await query.count()
        teams = await query.order_by("name").offset(offset).limit(limit)
        memberships = await TeamMember.filter(user_id=ctx.user.id)
        role_map = {m.team_id: _enum_str(m.role) for m in memberships}
        joined_map = {m.team_id: _iso_or_none(m.joined_at) for m in memberships}
        for team in teams:
            items.append(
                {
                    "id": str(team.id),
                    "name": team.name,
                    "description": _truncate_text(team.description),
                    "is_default": bool(team.is_default),
                    "my_role": role_map.get(team.id, "superuser"),
                    "joined_at": joined_map.get(team.id),
                }
            )
    else:
        query = TeamMember.filter(user_id=ctx.user.id)
        if keyword:
            query = query.filter(
                Q(team__name__icontains=keyword)
                | Q(team__description__icontains=keyword)
            )
        total = await query.count()
        memberships = (
            await query.prefetch_related("team")
            .order_by("joined_at")
            .offset(offset)
            .limit(limit)
        )
        for membership in memberships:
            team = membership.team
            items.append(
                {
                    "id": str(team.id),
                    "name": team.name,
                    "description": _truncate_text(team.description),
                    "is_default": bool(team.is_default),
                    "my_role": _enum_str(membership.role),
                    "joined_at": _iso_or_none(membership.joined_at),
                }
            )

    consumed = offset + len(items)
    has_more = consumed < total
    return json.dumps(
        {
            "total": total,
            "offset": offset,
            "limit": limit,
            "has_more": has_more,
            "next_offset": consumed if has_more else None,
            "include_all_applied": include_all_applied,
            "items": items,
        },
        ensure_ascii=False,
    )


# ---------------------------------------------------------------------------
# 2. platform_get_team
# ---------------------------------------------------------------------------


def _get_team_schema(_user: Any) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "platform_get_team",
            "description": "Get details and optional member roster of a team the user can read.",
            "parameters": {
                "type": "object",
                "properties": {
                    "team_id": {
                        "type": "string",
                        "description": "UUID of the team to inspect.",
                    },
                    "include_members": {
                        "type": "boolean",
                        "description": "Include team members in the response (default true).",
                    },
                    "member_limit": {
                        "type": "integer",
                        "description": "Maximum number of members to include (1-100, default 50).",
                    },
                },
                "required": ["team_id"],
                "additionalProperties": False,
            },
        },
    }


async def _exec_get_team(args: dict[str, Any], ctx: BotPlatformToolContext) -> str:
    team_id = _parse_uuid(args.get("team_id"), field_name="team_id")
    include_members = bool(args.get("include_members", True))
    member_limit = _clamp_int(
        args.get("member_limit"), default=50, minimum=1, maximum=100
    )

    team = await check_team_permission(team_id, ctx.user, "team:read")
    team = await Team.filter(id=team.id).prefetch_related("owner").first()
    if team is None:
        raise BusinessError(
            code=ResponseCode.TEAM_NOT_FOUND,
            msg_key="team_not_found",
            status_code=404,
        )

    my_membership = await TeamMember.filter(
        team_id=team.id, user_id=ctx.user.id
    ).first()
    my_role = (
        _enum_str(my_membership.role)
        if my_membership is not None
        else ("superuser" if getattr(ctx.user, "is_superuser", False) else None)
    )
    member_count = await TeamMember.filter(team_id=team.id).count()
    members: list[dict[str, Any]] = []
    if include_members:
        rows = (
            await TeamMember.filter(team_id=team.id)
            .prefetch_related("user")
            .order_by("joined_at")
            .limit(member_limit)
        )
        for row in rows:
            members.append(
                {
                    "user_id": str(row.user.id),
                    "username": row.user.username,
                    "email": row.user.email,
                    "role": _enum_str(row.role),
                    "joined_at": _iso_or_none(row.joined_at),
                }
            )

    owner_info = None
    if team.owner is not None:
        owner_info = {
            "id": str(team.owner.id),
            "username": team.owner.username,
            "email": team.owner.email,
        }

    return json.dumps(
        {
            "id": str(team.id),
            "name": team.name,
            "description": team.description,
            "is_default": bool(team.is_default),
            "owner": owner_info,
            "created_at": _iso_or_none(team.created_at),
            "updated_at": _iso_or_none(team.updated_at),
            "my_role": my_role,
            "member_count": member_count,
            "members": members,
            "members_truncated": include_members and member_count > len(members),
        },
        ensure_ascii=False,
    )


# ---------------------------------------------------------------------------
# 3. platform_list_team_models
# ---------------------------------------------------------------------------


def _list_team_models_schema(_user: Any) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "platform_list_team_models",
            "description": (
                "List model authorizations and quota usage for a team the user belongs to."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "team_id": {
                        "type": "string",
                        "description": "UUID of the team.",
                    },
                    "model_type": {
                        "type": "string",
                        "description": "Optional model type filter (e.g. chat, embedding, rerank).",
                    },
                    "enabled_only": {
                        "type": "boolean",
                        "description": "If true, return only enabled model authorizations.",
                    },
                    "limit": {
                        "type": "integer",
                        "description": "Maximum number of model authorizations to return (1-100, default 50).",
                    },
                    "offset": {
                        "type": "integer",
                        "description": "Zero-based pagination offset (continue with next_offset).",
                    },
                },
                "required": ["team_id"],
                "additionalProperties": False,
            },
        },
    }


async def _exec_list_team_models(
    args: dict[str, Any], ctx: BotPlatformToolContext
) -> str:
    team_id = _parse_uuid(args.get("team_id"), field_name="team_id")
    model_type = _clean_optional_str(args.get("model_type"))
    enabled_only = bool(args.get("enabled_only", False))
    limit = _clamp_int(args.get("limit"), default=50, minimum=1, maximum=100)
    offset = _clamp_int(args.get("offset"), default=0, minimum=0, maximum=100_000)

    team = await Team.get_or_none(id=team_id)
    if team is None:
        raise BusinessError(
            code=ResponseCode.TEAM_NOT_FOUND,
            msg_key="team_not_found",
            status_code=404,
        )
    if not getattr(ctx.user, "is_superuser", False):
        is_member = await TeamMember.filter(
            team_id=team.id, user_id=ctx.user.id
        ).exists()
        if not is_member:
            raise BusinessError(
                code=ResponseCode.NOT_TEAM_MEMBER,
                msg_key="not_team_member",
                status_code=403,
            )

    query = TeamModel.filter(team_id=team.id)
    if model_type:
        query = query.filter(model__model_type=model_type)
    if enabled_only:
        query = query.filter(is_enabled=True)

    total = await query.count()
    authorizations = (
        await query.prefetch_related("model")
        .order_by("-priority", "created_at")
        .offset(offset)
        .limit(limit)
    )
    items = [
        {
            "id": str(auth.id),
            "model_id": str(auth.model_id),
            "name": auth.model.name,
            "provider": _enum_str(auth.model.provider),
            "model_identifier": auth.model.model_id,
            "model_type": _enum_str(auth.model.model_type),
            "is_enabled": bool(auth.is_enabled),
            "priority": auth.priority,
            "daily_token_limit": auth.daily_token_limit,
            "monthly_token_limit": auth.monthly_token_limit,
            "daily_request_limit": auth.daily_request_limit,
            "monthly_request_limit": auth.monthly_request_limit,
            "daily_tokens_used": auth.daily_tokens_used,
            "monthly_tokens_used": auth.monthly_tokens_used,
            "daily_requests_used": auth.daily_requests_used,
            "monthly_requests_used": auth.monthly_requests_used,
        }
        for auth in authorizations
    ]

    consumed = offset + len(items)
    has_more = consumed < total
    return json.dumps(
        {
            "team_id": str(team.id),
            "team_name": team.name,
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
# 4. platform_list_api_keys
# ---------------------------------------------------------------------------


def _list_api_keys_schema(_user: Any) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "platform_list_api_keys",
            "description": (
                "List the current user's own API keys (masked metadata only; never exposes plaintext secrets). "
                "rate_limit=0 means unlimited requests per minute."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "status": {
                        "type": "string",
                        "enum": sorted(_VALID_API_KEY_STATUSES),
                        "description": "Optional status filter: active, inactive, or expired.",
                    },
                    "search": {
                        "type": "string",
                        "description": "Optional substring filter matching key name or prefix.",
                    },
                    "limit": {
                        "type": "integer",
                        "description": "Maximum number of keys to return (1-50, default 20).",
                    },
                    "offset": {
                        "type": "integer",
                        "description": "Zero-based pagination offset (continue with next_offset from previous call).",
                    },
                },
                "additionalProperties": False,
            },
        },
    }


async def _exec_list_api_keys(args: dict[str, Any], ctx: BotPlatformToolContext) -> str:
    raw_status = _clean_optional_str(args.get("status"))
    if raw_status is not None and raw_status not in _VALID_API_KEY_STATUSES:
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="validation_error",
            data={
                "field": "status",
                "allowed": sorted(_VALID_API_KEY_STATUSES),
            },
        )
    search = _clean_optional_str(args.get("search"))
    limit = _clamp_int(args.get("limit"), default=20, minimum=1, maximum=50)
    offset = _clamp_int(args.get("offset"), default=0, minimum=0, maximum=100_000)
    now = now_utc()

    query = APIKey.filter(user_id=ctx.user.id)
    if raw_status == "active":
        query = query.filter(is_active=True).filter(
            Q(expires_at__isnull=True) | Q(expires_at__gt=now)
        )
    elif raw_status == "inactive":
        query = query.filter(is_active=False)
    elif raw_status == "expired":
        query = query.filter(expires_at__lt=now)

    if search:
        query = query.filter(
            Q(name__icontains=search) | Q(key_prefix__icontains=search)
        )

    total = await query.count()
    keys = (
        await query.order_by("-created_at")
        .offset(offset)
        .limit(limit)
        .prefetch_related("agents", "workflows", "knowledge_bases")
    )

    items = []
    for key in keys:
        agents = await key.agents.all()
        workflows = await key.workflows.all()
        knowledge_bases = await key.knowledge_bases.all()
        is_expired = bool(key.expires_at is not None and key.expires_at <= now)
        items.append(
            {
                "id": str(key.id),
                "name": key.name,
                "key_prefix": key.key_prefix,
                "scopes": list(key.scopes or []),
                "rate_limit": key.rate_limit,
                "is_active": bool(key.is_active),
                "is_expired": is_expired,
                "knowledge_base_restricted": bool(key.knowledge_base_restricted),
                "expires_at": _iso_or_none(key.expires_at),
                "last_used_at": _iso_or_none(key.last_used_at),
                "created_at": _iso_or_none(key.created_at),
                "agent_count": len(agents),
                "workflow_count": len(workflows),
                "knowledge_base_count": len(knowledge_bases),
            }
        )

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
# 5. platform_revoke_api_key (requires approval)
# ---------------------------------------------------------------------------


def _revoke_api_key_schema(_user: Any) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "platform_revoke_api_key",
            "description": (
                "Permanently revoke (delete) one of the current user's own API keys. "
                "Requires explicit user approval."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "api_key_id": {
                        "type": "string",
                        "description": "UUID of the caller's API key to revoke.",
                    },
                },
                "required": ["api_key_id"],
                "additionalProperties": False,
            },
        },
    }


async def _prepare_revoke_api_key_approval(
    args: dict[str, Any], ctx: BotPlatformToolContext
) -> BotPlatformApprovalPlan:
    api_key_id = _parse_uuid(args.get("api_key_id"), field_name="api_key_id")
    api_key = await _load_owned_api_key(api_key_id, ctx.user.id)
    return BotPlatformApprovalPlan(
        preview={
            "api_key_id": str(api_key.id),
            "name": api_key.name,
            "key_prefix": api_key.key_prefix,
            "is_active": bool(api_key.is_active),
        }
    )


async def _exec_revoke_api_key(
    args: dict[str, Any], ctx: BotPlatformToolContext
) -> str:
    api_key_id = _parse_uuid(args.get("api_key_id"), field_name="api_key_id")
    api_key = await _load_owned_api_key(api_key_id, ctx.user.id)
    audit_before = AuditLogService.snapshot(api_key, "api_key")
    payload = {
        "success": True,
        "api_key_id": str(api_key.id),
        "name": api_key.name,
        "key_prefix": api_key.key_prefix,
    }
    await AuditLogService.log(
        user=ctx.user,
        action="delete_api_key",
        resource_type="api_key",
        resource_id=api_key.id,
        resource_name=api_key.name,
        operation="delete",
        status="success",
        request=None,
        changes=AuditLogService.build_changes(audit_before, {}),
        metadata={"key_prefix": api_key.key_prefix, "source": "colsland_bot"},
    )
    await api_key.delete()
    return json.dumps(payload, ensure_ascii=False)


# ---------------------------------------------------------------------------
# 6. platform_list_pending_approvals (read-only)
# ---------------------------------------------------------------------------


def _list_pending_approvals_schema(_user: Any) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "platform_list_pending_approvals",
            "description": (
                "List pending tool approval requests visible to the current user (read-only; "
                "approvals must be decided by a human in the UI)."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "limit": {
                        "type": "integer",
                        "description": "Maximum number of pending requests to return (1-50, default 20).",
                    },
                    "offset": {
                        "type": "integer",
                        "description": "Zero-based pagination offset (continue with next_offset from previous call).",
                    },
                },
                "additionalProperties": False,
            },
        },
    }


async def _exec_list_pending_approvals(
    args: dict[str, Any], ctx: BotPlatformToolContext
) -> str:
    limit = _clamp_int(args.get("limit"), default=20, minimum=1, maximum=50)
    offset = _clamp_int(args.get("offset"), default=0, minimum=0, maximum=100_000)
    all_requests, total = await tool_approvals.list_pending_approvals_for_user(
        ctx.user, page=1, page_size=offset + limit
    )
    requests = all_requests[offset : offset + limit]
    execution_ids = list({req.execution_id for req in requests})
    exec_map: dict[UUID, ToolExecution] = {}
    if execution_ids:
        executions = await ToolExecution.filter(id__in=execution_ids)
        exec_map = {execution.id: execution for execution in executions}

    items = []
    for req in requests:
        execution = exec_map.get(req.execution_id)
        items.append(
            {
                "request_id": str(req.id),
                "execution_id": str(req.execution_id),
                "operation": execution.operation if execution else None,
                "run_kind": _enum_str(execution.run_kind) if execution else None,
                "run_id": str(execution.run_id)
                if execution and execution.run_id
                else None,
                "execution_status": _enum_str(execution.status) if execution else None,
                "gate_kind": _enum_str(req.gate_kind),
                "stage_index": req.stage_index,
                "status": _enum_str(req.status),
                "masked_display": req.masked_display or {},
                "expires_at": _iso_or_none(req.expires_at),
                "created_at": _iso_or_none(req.created_at),
            }
        )

    consumed = offset + len(items)
    has_more = consumed < total
    return json.dumps(
        {
            "total": total,
            "offset": offset,
            "limit": limit,
            "has_more": has_more,
            "next_offset": consumed if has_more else None,
            "read_only": True,
            "action_hint": "Approvals are read-only here; decide pending requests in the UI.",
            "items": items,
        },
        ensure_ascii=False,
    )


# ---------------------------------------------------------------------------
# Register Stage 1 Account tools (6 total)
# ---------------------------------------------------------------------------

for _spec in (
    BotPlatformToolSpec(
        name="platform_list_teams",
        group=GROUP_ACCOUNT,
        display_name_key="tool_platform_list_teams",
        build_schema=_list_teams_schema,
        execute=_exec_list_teams,
        clearable_after_idle=True,
    ),
    BotPlatformToolSpec(
        name="platform_get_team",
        group=GROUP_ACCOUNT,
        display_name_key="tool_platform_get_team",
        build_schema=_get_team_schema,
        execute=_exec_get_team,
        required_permission="team:read",
        clearable_after_idle=True,
    ),
    BotPlatformToolSpec(
        name="platform_list_team_models",
        group=GROUP_ACCOUNT,
        display_name_key="tool_platform_list_team_models",
        build_schema=_list_team_models_schema,
        execute=_exec_list_team_models,
        clearable_after_idle=True,
    ),
    BotPlatformToolSpec(
        name="platform_list_api_keys",
        group=GROUP_ACCOUNT,
        display_name_key="tool_platform_list_api_keys",
        build_schema=_list_api_keys_schema,
        execute=_exec_list_api_keys,
        required_permission="apikey:read",
        clearable_after_idle=True,
    ),
    BotPlatformToolSpec(
        name="platform_revoke_api_key",
        group=GROUP_ACCOUNT,
        display_name_key="tool_platform_revoke_api_key",
        build_schema=_revoke_api_key_schema,
        execute=_exec_revoke_api_key,
        required_permission="apikey:delete",
        requires_approval=True,
        prepare_approval=_prepare_revoke_api_key_approval,
    ),
    BotPlatformToolSpec(
        name="platform_list_pending_approvals",
        group=GROUP_ACCOUNT,
        display_name_key="tool_platform_list_pending_approvals",
        build_schema=_list_pending_approvals_schema,
        execute=_exec_list_pending_approvals,
        clearable_after_idle=True,
    ),
):
    register_bot_platform_tool(_spec)
