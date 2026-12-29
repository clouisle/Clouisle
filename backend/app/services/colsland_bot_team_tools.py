"""Stage 2 team management tools for Colsland Bot."""

from __future__ import annotations

import json
from typing import Any
from uuid import UUID

from tortoise.expressions import Q

from app.api.deps import user_has_global_permission
from app.api.team_access import check_team_permission
from app.api.v1.colsland.services import remove_user_from_team_projects
from app.models.user import Team, TeamMember, User
from app.schemas.response import BusinessError, ResponseCode
from app.schemas.team import TeamMemberRole
from app.services.audit_log import AuditLogService
from app.services.colsland_bot_platform_tools import (
    BotPlatformApprovalPlan,
    BotPlatformToolContext,
    BotPlatformToolSpec,
    register_bot_platform_tool,
)

GROUP_TEAM = "Team"
_ASSIGNABLE_ROLES = frozenset({TeamMemberRole.ADMIN, TeamMemberRole.MEMBER})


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


def _parse_optional_uuid(raw: Any, *, field_name: str) -> UUID | None:
    if raw is None or raw == "":
        return None
    return _parse_uuid(raw, field_name=field_name)


def _validate_role(raw: Any, *, allow_owner_error: str) -> str:
    role = str(raw or "").strip().lower()
    if role == TeamMemberRole.OWNER:
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key=allow_owner_error,
        )
    if role not in _ASSIGNABLE_ROLES:
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="validation_error",
            data={"field": "role", "allowed": sorted(_ASSIGNABLE_ROLES)},
        )
    return role


async def _resolve_target_user(
    *,
    user_id: UUID | None,
    identifier: str | None,
) -> User:
    if user_id is not None:
        user_query = User.filter(id=user_id)
    elif identifier and identifier.strip():
        ident = identifier.strip()
        user_query = User.filter(Q(username=ident) | Q(email__iexact=ident))
    else:
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="invalid_input",
            status_code=400,
        )
    target = await user_query.prefetch_related("roles__permissions").first()
    if target is None:
        raise BusinessError(
            code=ResponseCode.USER_NOT_FOUND,
            msg_key="user_not_found",
            status_code=404,
        )
    return target


async def _validate_add_member_request(
    args: dict[str, Any], ctx: BotPlatformToolContext
) -> tuple[Team, User, str]:
    team_id = _parse_uuid(args.get("team_id"), field_name="team_id")
    team = await check_team_permission(
        team_id,
        ctx.user,
        "team:manage",
        require_team_admin=True,
    )
    user_id = _parse_optional_uuid(args.get("user_id"), field_name="user_id")
    identifier = args.get("identifier")
    target = await _resolve_target_user(
        user_id=user_id,
        identifier=identifier if isinstance(identifier, str) else None,
    )
    role = _validate_role(
        args.get("role", TeamMemberRole.MEMBER),
        allow_owner_error="cannot_add_as_owner",
    )
    if await TeamMember.filter(team=team, user=target).exists():
        raise BusinessError(
            code=ResponseCode.ALREADY_TEAM_MEMBER,
            msg_key="already_team_member",
        )
    if (
        role == TeamMemberRole.ADMIN
        and not ctx.user.is_superuser
        and not user_has_global_permission(target, "team:manage")
    ):
        raise BusinessError(
            code=ResponseCode.PERMISSION_DENIED,
            msg_key="operation_not_permitted",
            status_code=403,
            permission="team:manage",
        )
    return team, target, role


async def _validate_update_member_role_request(
    args: dict[str, Any], ctx: BotPlatformToolContext
) -> tuple[Team, User, TeamMember, str]:
    team_id = _parse_uuid(args.get("team_id"), field_name="team_id")
    target_user_id = _parse_uuid(args.get("user_id"), field_name="user_id")
    team = await check_team_permission(
        team_id,
        ctx.user,
        "team:manage",
        require_team_admin=True,
    )
    if not ctx.user.is_superuser:
        current_membership = await TeamMember.filter(team=team, user=ctx.user).first()
        if (
            current_membership is None
            or _enum_str(current_membership.role) != TeamMemberRole.OWNER
        ):
            raise BusinessError(
                code=ResponseCode.TEAM_OWNER_REQUIRED,
                msg_key="team_owner_required",
                status_code=403,
            )
    target = await _resolve_target_user(user_id=target_user_id, identifier=None)
    membership = await TeamMember.filter(team=team, user=target).first()
    if membership is None:
        raise BusinessError(
            code=ResponseCode.TEAM_MEMBER_NOT_FOUND,
            msg_key="team_member_not_found",
            status_code=404,
        )
    if _enum_str(membership.role) == TeamMemberRole.OWNER:
        raise BusinessError(
            code=ResponseCode.CANNOT_CHANGE_OWNER_ROLE,
            msg_key="cannot_change_owner_role",
        )
    new_role = _validate_role(
        args.get("role"),
        allow_owner_error="cannot_promote_to_owner",
    )
    if new_role == TeamMemberRole.ADMIN and not user_has_global_permission(
        target, "team:manage"
    ):
        raise BusinessError(
            code=ResponseCode.PERMISSION_DENIED,
            msg_key="operation_not_permitted",
            status_code=403,
            permission="team:manage",
        )
    return team, target, membership, new_role


async def _validate_remove_member_request(
    args: dict[str, Any], ctx: BotPlatformToolContext
) -> tuple[Team, User, TeamMember]:
    team_id = _parse_uuid(args.get("team_id"), field_name="team_id")
    target_user_id = _parse_uuid(args.get("user_id"), field_name="user_id")
    is_self = target_user_id == ctx.user.id
    team = await check_team_permission(
        team_id,
        ctx.user,
        "team:read" if is_self else "team:manage",
        require_team_admin=not is_self,
    )
    target = await _resolve_target_user(user_id=target_user_id, identifier=None)
    membership = await TeamMember.filter(team=team, user=target).first()
    if membership is None:
        raise BusinessError(
            code=ResponseCode.TEAM_MEMBER_NOT_FOUND,
            msg_key="team_member_not_found",
            status_code=404,
        )
    if _enum_str(membership.role) == TeamMemberRole.OWNER:
        raise BusinessError(
            code=ResponseCode.CANNOT_REMOVE_OWNER,
            msg_key="cannot_remove_owner",
        )
    return team, target, membership


# ---------------------------------------------------------------------------
# 1. platform_update_team
# ---------------------------------------------------------------------------


def _update_team_schema(_user: Any) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "platform_update_team",
            "description": "Update a team's basic info (name, description, avatar_url). Requires team owner or admin role.",
            "parameters": {
                "type": "object",
                "properties": {
                    "team_id": {"type": "string", "description": "UUID of the team."},
                    "name": {"type": "string", "description": "New unique team name."},
                    "description": {
                        "type": ["string", "null"],
                        "description": "New team description.",
                    },
                    "avatar_url": {
                        "type": ["string", "null"],
                        "description": "New avatar URL.",
                    },
                },
                "required": ["team_id"],
                "additionalProperties": False,
            },
        },
    }


async def _exec_update_team(args: dict[str, Any], ctx: BotPlatformToolContext) -> str:
    team_id = _parse_uuid(args.get("team_id"), field_name="team_id")
    team = await check_team_permission(
        team_id,
        ctx.user,
        "team:update",
        require_team_admin=True,
    )
    audit_before = AuditLogService.snapshot(team, "team")
    changed: list[str] = []

    if "name" in args and args["name"] is not None:
        new_name = str(args["name"]).strip()
        if not new_name:
            raise BusinessError(
                code=ResponseCode.VALIDATION_ERROR,
                msg_key="validation_error",
                data={"field": "name"},
            )
        if await Team.filter(name=new_name).exclude(id=team.id).exists():
            raise BusinessError(
                code=ResponseCode.TEAM_NAME_EXISTS,
                msg_key="team_name_exists",
            )
        team.name = new_name
        changed.append("name")

    if "description" in args:
        team.description = args["description"]
        changed.append("description")

    if "avatar_url" in args:
        team.avatar_url = args["avatar_url"]
        changed.append("avatar_url")

    if changed:
        await team.save()
        await AuditLogService.log(
            user=ctx.user,
            action="update_team",
            resource_type="team",
            resource_id=team.id,
            resource_name=team.name,
            operation="update",
            status="success",
            request=None,
            changes=AuditLogService.build_changes(
                audit_before, AuditLogService.snapshot(team, "team")
            ),
            metadata={"fields_updated": changed, "source": "colsland_bot"},
        )

    return json.dumps(
        {
            "success": True,
            "changed": changed,
            "team_id": str(team.id),
            "name": team.name,
            "description": team.description,
            "avatar_url": team.avatar_url,
            "updated_at": _iso_or_none(team.updated_at),
        },
        ensure_ascii=False,
    )


# ---------------------------------------------------------------------------
# 2. platform_add_team_member (requires approval)
# ---------------------------------------------------------------------------


def _add_team_member_schema(_user: Any) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "platform_add_team_member",
            "description": (
                "Add a user to a team by user_id or identifier (username/email). "
                "Role must be member or admin. Requires explicit user approval."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "team_id": {"type": "string", "description": "UUID of the team."},
                    "user_id": {
                        "type": "string",
                        "description": "UUID of the user to add.",
                    },
                    "identifier": {
                        "type": "string",
                        "description": "Username or email of the user to add.",
                    },
                    "role": {
                        "type": "string",
                        "enum": sorted(_ASSIGNABLE_ROLES),
                        "description": "Team role to assign (default member).",
                    },
                },
                "required": ["team_id"],
                "additionalProperties": False,
            },
        },
    }


async def _prepare_add_team_member_approval(
    args: dict[str, Any], ctx: BotPlatformToolContext
) -> BotPlatformApprovalPlan:
    team, target, role = await _validate_add_member_request(args, ctx)
    return BotPlatformApprovalPlan(
        team_id=team.id,
        preview={
            "action": "add_team_member",
            "team_id": str(team.id),
            "team_name": team.name,
            "user_id": str(target.id),
            "username": target.username,
            "role": role,
        },
    )


async def _exec_add_team_member(
    args: dict[str, Any], ctx: BotPlatformToolContext
) -> str:
    team, target, role = await _validate_add_member_request(args, ctx)
    membership = await TeamMember.create(team=team, user=target, role=role)
    await AuditLogService.log(
        user=ctx.user,
        action="add_team_member",
        resource_type="team",
        resource_id=team.id,
        resource_name=team.name,
        operation="update",
        status="success",
        request=None,
        changes=AuditLogService.build_changes(
            {}, AuditLogService.snapshot(membership, "team_member")
        ),
        metadata={
            "added_user_id": str(target.id),
            "added_username": target.username,
            "role": role,
            "source": "colsland_bot",
        },
    )
    return json.dumps(
        {
            "success": True,
            "team_id": str(team.id),
            "team_name": team.name,
            "user_id": str(target.id),
            "username": target.username,
            "role": _enum_str(membership.role),
            "joined_at": _iso_or_none(membership.joined_at),
        },
        ensure_ascii=False,
    )


# ---------------------------------------------------------------------------
# 3. platform_update_team_member_role (requires approval)
# ---------------------------------------------------------------------------


def _update_team_member_role_schema(_user: Any) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "platform_update_team_member_role",
            "description": (
                "Change an existing team member's role (member <-> admin). "
                "Requires team owner (or superuser) and explicit user approval."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "team_id": {"type": "string", "description": "UUID of the team."},
                    "user_id": {"type": "string", "description": "UUID of the member."},
                    "role": {
                        "type": "string",
                        "enum": sorted(_ASSIGNABLE_ROLES),
                        "description": "New team role (member or admin).",
                    },
                },
                "required": ["team_id", "user_id", "role"],
                "additionalProperties": False,
            },
        },
    }


async def _prepare_update_team_member_role_approval(
    args: dict[str, Any], ctx: BotPlatformToolContext
) -> BotPlatformApprovalPlan:
    team, target, membership, new_role = await _validate_update_member_role_request(
        args, ctx
    )
    return BotPlatformApprovalPlan(
        team_id=team.id,
        preview={
            "action": "update_team_member_role",
            "team_id": str(team.id),
            "team_name": team.name,
            "user_id": str(target.id),
            "username": target.username,
            "old_role": _enum_str(membership.role),
            "new_role": new_role,
        },
    )


async def _exec_update_team_member_role(
    args: dict[str, Any], ctx: BotPlatformToolContext
) -> str:
    team, target, membership, new_role = await _validate_update_member_role_request(
        args, ctx
    )
    audit_before = AuditLogService.snapshot(membership, "team_member")
    old_role = _enum_str(membership.role)
    membership.role = new_role
    await membership.save()
    await AuditLogService.log(
        user=ctx.user,
        action="update_team_member_role",
        resource_type="team",
        resource_id=team.id,
        resource_name=team.name,
        operation="update",
        status="success",
        request=None,
        changes=AuditLogService.build_changes(
            audit_before, AuditLogService.snapshot(membership, "team_member")
        ),
        metadata={
            "target_user_id": str(target.id),
            "target_username": target.username,
            "old_role": old_role,
            "new_role": new_role,
            "source": "colsland_bot",
        },
    )
    return json.dumps(
        {
            "success": True,
            "team_id": str(team.id),
            "team_name": team.name,
            "user_id": str(target.id),
            "username": target.username,
            "old_role": old_role,
            "role": new_role,
        },
        ensure_ascii=False,
    )


# ---------------------------------------------------------------------------
# 4. platform_remove_team_member (requires approval)
# ---------------------------------------------------------------------------


def _remove_team_member_schema(_user: Any) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "platform_remove_team_member",
            "description": (
                "Remove a member from a team (and detach them from the team's Colsland projects). "
                "Requires explicit user approval."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "team_id": {"type": "string", "description": "UUID of the team."},
                    "user_id": {
                        "type": "string",
                        "description": "UUID of the member to remove.",
                    },
                },
                "required": ["team_id", "user_id"],
                "additionalProperties": False,
            },
        },
    }


async def _prepare_remove_team_member_approval(
    args: dict[str, Any], ctx: BotPlatformToolContext
) -> BotPlatformApprovalPlan:
    team, target, membership = await _validate_remove_member_request(args, ctx)
    return BotPlatformApprovalPlan(
        team_id=team.id,
        preview={
            "action": "remove_team_member",
            "team_id": str(team.id),
            "team_name": team.name,
            "user_id": str(target.id),
            "username": target.username,
            "role": _enum_str(membership.role),
        },
    )


async def _exec_remove_team_member(
    args: dict[str, Any], ctx: BotPlatformToolContext
) -> str:
    team, target, membership = await _validate_remove_member_request(args, ctx)
    audit_before = AuditLogService.snapshot(membership, "team_member")
    role = _enum_str(membership.role)
    await membership.delete()
    await remove_user_from_team_projects(team.id, target.id)
    await AuditLogService.log(
        user=ctx.user,
        action="remove_team_member",
        resource_type="team",
        resource_id=team.id,
        resource_name=team.name,
        operation="update",
        status="success",
        request=None,
        changes=AuditLogService.build_changes(audit_before, {}),
        metadata={
            "removed_user_id": str(target.id),
            "removed_username": target.username,
            "role": role,
            "source": "colsland_bot",
        },
    )
    return json.dumps(
        {
            "success": True,
            "team_id": str(team.id),
            "team_name": team.name,
            "removed_user_id": str(target.id),
            "removed_username": target.username,
        },
        ensure_ascii=False,
    )


# ---------------------------------------------------------------------------
# Register Stage 2 Team tools (4 total)
# ---------------------------------------------------------------------------

for _spec in (
    BotPlatformToolSpec(
        name="platform_update_team",
        group=GROUP_TEAM,
        display_name_key="tool_platform_update_team",
        build_schema=_update_team_schema,
        execute=_exec_update_team,
        required_permission="team:update",
    ),
    BotPlatformToolSpec(
        name="platform_add_team_member",
        group=GROUP_TEAM,
        display_name_key="tool_platform_add_team_member",
        build_schema=_add_team_member_schema,
        execute=_exec_add_team_member,
        required_permission="team:manage",
        requires_approval=True,
        prepare_approval=_prepare_add_team_member_approval,
    ),
    BotPlatformToolSpec(
        name="platform_update_team_member_role",
        group=GROUP_TEAM,
        display_name_key="tool_platform_update_team_member_role",
        build_schema=_update_team_member_role_schema,
        execute=_exec_update_team_member_role,
        required_permission="team:manage",
        requires_approval=True,
        prepare_approval=_prepare_update_team_member_role_approval,
    ),
    BotPlatformToolSpec(
        name="platform_remove_team_member",
        group=GROUP_TEAM,
        display_name_key="tool_platform_remove_team_member",
        build_schema=_remove_team_member_schema,
        execute=_exec_remove_team_member,
        required_permission="team:read",
        requires_approval=True,
        prepare_approval=_prepare_remove_team_member_approval,
    ),
):
    register_bot_platform_tool(_spec)
