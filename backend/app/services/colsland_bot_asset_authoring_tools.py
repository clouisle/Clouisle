"""Stage 4 Custom Tool and Skill authoring tools for Colsland Bot."""

from __future__ import annotations

import json
import re
from typing import Any
from uuid import UUID

from pydantic import ValidationError
from tortoise.expressions import Q

from app.api.deps import user_has_global_permission
from app.api.team_access import check_team_access, check_team_permission
from app.api.v1.endpoints import tools as tools_api
from app.models.agent import Agent
from app.models.skill import Skill, SkillCategory, SkillSourceType
from app.models.tool import (
    CustomToolType,
    Tool,
    ToolCategory,
    ToolShare,
    ToolType,
    ToolVisibility,
)
from app.models.user import TeamMember
from app.schemas.response import BusinessError, ResponseCode
from app.schemas.skill import SkillCreate
from app.schemas.tool import CodeConfigSchema, HttpConfigSchema, ToolParameterSchema
from app.services.audit_log import AuditLogService
from app.services.colsland_bot_platform_tools import (
    BotPlatformApprovalPlan,
    BotPlatformToolContext,
    BotPlatformToolSpec,
    register_bot_platform_tool,
)
from app.services.skill_import import SkillImportService
from app.services.tool_secret_contract import enforce_tool_secret_contract

GROUP_AUTHORING = "Authoring"
_TOOL_NAME_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9_]*$")
_VALID_CUSTOM_TYPES = frozenset(t.value for t in CustomToolType)
_VALID_TOOL_VISIBILITIES = frozenset(v.value for v in ToolVisibility)
_VALID_TOOL_CATEGORIES = frozenset(c.value for c in ToolCategory)
_VALID_SKILL_CATEGORIES = frozenset(c.value for c in SkillCategory)
_DESC_MAX_CHARS = 240
_NAME_MAX_CHARS = 100
_DISPLAY_NAME_MAX_CHARS = 100
_SKILL_VERSION_MAX_CHARS = 50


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


def _validate_bounded_text(
    raw: Any,
    *,
    field: str,
    max_chars: int | None = None,
    allow_empty: bool = False,
) -> str:
    value = raw.strip() if isinstance(raw, str) else str(raw or "").strip()
    if not value and not allow_empty:
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="validation_error",
            data={"field": field, "detail": "must not be empty"},
        )
    if max_chars is not None and len(value) > max_chars:
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="validation_error",
            data={
                "field": field,
                "detail": f"must be at most {max_chars} characters",
            },
        )
    return value


def _validate_tool_config(
    schema_cls: Any, raw: Any, *, field_name: str
) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="validation_error",
            data={"field": field_name, "detail": "must be an object"},
        )
    try:
        return schema_cls.model_validate(raw).model_dump(mode="json")
    except ValidationError as exc:
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="validation_error",
            data={"field": field_name, "detail": str(exc)},
        ) from exc


def _validate_tool_parameters(raw: Any) -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="validation_error",
            data={"field": "parameters", "detail": "must be an array"},
        )
    validated: list[dict[str, Any]] = []
    for item in raw:
        try:
            validated.append(
                ToolParameterSchema.model_validate(item).model_dump(mode="json")
            )
        except ValidationError as exc:
            raise BusinessError(
                code=ResponseCode.VALIDATION_ERROR,
                msg_key="validation_error",
                data={"field": "parameters", "detail": str(exc)},
            ) from exc
    return validated


async def _load_editable_tool(
    tool_id: UUID,
    ctx: BotPlatformToolContext,
    *,
    require_custom: bool = False,
    team_permission: str | None = None,
    require_team_admin: bool = False,
) -> Tool:
    tool = await Tool.get_or_none(id=tool_id)
    if tool is None:
        raise BusinessError(
            code=ResponseCode.NOT_FOUND,
            msg_key="tool_not_found",
            status_code=404,
        )
    if require_team_admin:
        if team_permission:
            await check_team_permission(
                tool.team_id, ctx.user, team_permission, require_team_admin=True
            )
        else:
            await check_team_access(tool.team_id, ctx.user, require_admin=True)
        await tools_api.check_tool_access(tool, ctx.user, require_write=True)
    else:
        await tools_api.check_tool_access(tool, ctx.user, require_write=True)
        if team_permission:
            await check_team_permission(tool.team_id, ctx.user, team_permission)
    if require_custom and _enum_str(tool.type) != ToolType.CUSTOM.value:
        raise BusinessError(
            code=ResponseCode.BAD_REQUEST,
            msg_key="validation_error",
            data={
                "field": "type",
                "detail": "only custom http/code tools can be modified",
            },
        )
    return tool


async def _load_accessible_skill(
    skill_id: UUID,
    ctx: BotPlatformToolContext,
    *,
    require_write: bool = False,
) -> Skill:
    skill = await Skill.get_or_none(id=skill_id)
    if skill is None:
        raise BusinessError(
            code=ResponseCode.NOT_FOUND,
            msg_key="skill_not_found",
            status_code=404,
        )
    if skill.team_id is None:
        if require_write and not getattr(ctx.user, "is_superuser", False):
            raise BusinessError(
                code=ResponseCode.PERMISSION_DENIED,
                msg_key="skill_system_admin_required",
                status_code=403,
            )
        return skill
    await check_team_access(skill.team_id, ctx.user, require_admin=require_write)
    return skill


def _serialize_tool_detail(tool: Tool) -> dict[str, Any]:
    return {
        "id": str(tool.id),
        "tool_id": str(tool.id),
        "team_id": str(tool.team_id),
        "name": tool.name,
        "display_name": tool.display_name,
        "description": tool.description,
        "icon": tool.icon,
        "category": tool.category,
        "visibility": _enum_str(tool.visibility),
        "type": _enum_str(tool.type),
        "custom_type": _enum_str(tool.custom_type) if tool.custom_type else None,
        "http_config": tool.http_config or {},
        "code_config": tool.code_config or {},
        "mcp_config": tool.mcp_config or {},
        "parameters": list(tool.parameters or []),
        "connection_fields": list(tool.connection_fields or []),
        "credentials_configured": bool(tool.credentials),
        "identity_policy": getattr(tool, "identity_policy", "none") or "none",
        "approval_policy": tool.approval_policy or {},
        "definition_version": tool.definition_version,
        "is_enabled": bool(tool.is_enabled),
        "created_at": _iso_or_none(tool.created_at),
        "updated_at": _iso_or_none(tool.updated_at),
    }


def _serialize_skill_detail(skill: Skill) -> dict[str, Any]:
    return {
        "id": str(skill.id),
        "skill_id": str(skill.id),
        "team_id": str(skill.team_id) if skill.team_id else None,
        "name": skill.name,
        "display_name": skill.display_name,
        "description": skill.description,
        "icon": skill.icon,
        "category": _enum_str(skill.category),
        "version": skill.version,
        "source_type": _enum_str(skill.source_type),
        "instructions": skill.instructions,
        "input_schema": skill.input_schema or {},
        "is_enabled": bool(skill.is_enabled),
        "created_at": _iso_or_none(skill.created_at),
        "updated_at": _iso_or_none(skill.updated_at),
    }


# ---------------------------------------------------------------------------
# 1. platform_list_tools_and_skills
# ---------------------------------------------------------------------------


def _list_tools_and_skills_schema(_user: Any) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "platform_list_tools_and_skills",
            "description": (
                "List custom tools and skills visible to the user (optionally filtered by team_id or keyword)."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "team_id": {
                        "type": "string",
                        "description": "Optional team UUID filter.",
                    },
                    "search": {
                        "type": "string",
                        "description": "Optional keyword matching name, display_name, or description.",
                    },
                    "enabled_only": {
                        "type": "boolean",
                        "description": "If true, return only enabled items.",
                    },
                    "limit": {
                        "type": "integer",
                        "description": "Max items per section (1-50, default 20).",
                    },
                    "offset": {
                        "type": "integer",
                        "description": "Zero-based pagination offset applied to each section (continue with next_offset).",
                    },
                },
                "additionalProperties": False,
            },
        },
    }


async def _exec_list_tools_and_skills(
    args: dict[str, Any], ctx: BotPlatformToolContext
) -> str:
    limit = _clamp_int(args.get("limit"), default=20, minimum=1, maximum=50)
    offset = _clamp_int(args.get("offset"), default=0, minimum=0, maximum=100_000)
    search = _clean_optional_str(args.get("search"))
    enabled_only = bool(args.get("enabled_only", False))
    raw_team_id = _clean_optional_str(args.get("team_id"))
    team_id = _parse_uuid(raw_team_id, field_name="team_id") if raw_team_id else None

    if team_id is not None:
        await check_team_access(team_id, ctx.user)
        allowed_team_ids = [team_id]
    elif getattr(ctx.user, "is_superuser", False):
        allowed_team_ids = None
    else:
        allowed_team_ids = list(
            await TeamMember.filter(user_id=ctx.user.id).values_list(
                "team_id", flat=True
            )
        )

    can_read_tools = getattr(
        ctx.user, "is_superuser", False
    ) or user_has_global_permission(ctx.user, "tool:read")
    can_read_skills = getattr(
        ctx.user, "is_superuser", False
    ) or user_has_global_permission(ctx.user, "skill:read")

    tools_out: list[dict[str, Any]] = []
    tools_total = 0
    if can_read_tools and (allowed_team_ids is None or allowed_team_ids):
        tq = Tool.filter(type=ToolType.CUSTOM)
        if allowed_team_ids is not None:
            tq = tq.filter(team_id__in=allowed_team_ids)
        if not getattr(ctx.user, "is_superuser", False):
            tq = tq.filter(
                Q(visibility=ToolVisibility.TEAM) | Q(created_by_id=ctx.user.id)
            )
        if enabled_only:
            tq = tq.filter(is_enabled=True)
        if search:
            tq = tq.filter(
                Q(name__icontains=search)
                | Q(display_name__icontains=search)
                | Q(description__icontains=search)
            )
        tools_total = await tq.count()
        rows = await tq.order_by("-updated_at").offset(offset).limit(limit)
        tools_out = [
            {
                "id": str(row.id),
                "team_id": str(row.team_id),
                "name": row.name,
                "display_name": row.display_name,
                "description": _truncate_text(row.description),
                "custom_type": _enum_str(row.custom_type) if row.custom_type else None,
                "visibility": _enum_str(row.visibility),
                "is_enabled": bool(row.is_enabled),
            }
            for row in rows
        ]

    skills_out: list[dict[str, Any]] = []
    skills_total = 0
    if can_read_skills:
        sq = Skill.all()
        if allowed_team_ids is not None:
            if allowed_team_ids:
                sq = sq.filter(
                    Q(team_id__isnull=True) | Q(team_id__in=allowed_team_ids)
                )
            else:
                sq = sq.filter(team_id__isnull=True)
        if enabled_only:
            sq = sq.filter(is_enabled=True)
        if search:
            sq = sq.filter(
                Q(name__icontains=search)
                | Q(display_name__icontains=search)
                | Q(description__icontains=search)
            )
        skills_total = await sq.count()
        srows = await sq.order_by("-updated_at").offset(offset).limit(limit)
        skills_out = [
            {
                "id": str(row.id),
                "team_id": str(row.team_id) if row.team_id else None,
                "name": row.name,
                "display_name": row.display_name,
                "description": _truncate_text(row.description),
                "category": _enum_str(row.category),
                "is_enabled": bool(row.is_enabled),
            }
            for row in srows
        ]

    tools_consumed = offset + len(tools_out)
    tools_has_more = tools_consumed < tools_total
    skills_consumed = offset + len(skills_out)
    skills_has_more = skills_consumed < skills_total
    return json.dumps(
        {
            "offset": offset,
            "limit": limit,
            "filters_applied": {
                "team_id": str(team_id) if team_id else None,
                "search": search,
                "enabled_only": enabled_only,
            },
            "tools": {
                "total": tools_total,
                "has_more": tools_has_more,
                "next_offset": tools_consumed if tools_has_more else None,
                "items": tools_out,
            },
            "skills": {
                "total": skills_total,
                "has_more": skills_has_more,
                "next_offset": skills_consumed if skills_has_more else None,
                "items": skills_out,
            },
        },
        ensure_ascii=False,
    )


# ---------------------------------------------------------------------------
# 2. platform_get_tool
# ---------------------------------------------------------------------------


def _get_tool_schema(_user: Any) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "platform_get_tool",
            "description": "Inspect a tool definition, parameter schema, and config (secrets are never exposed).",
            "parameters": {
                "type": "object",
                "properties": {
                    "tool_id": {"type": "string", "description": "UUID of the tool."},
                },
                "required": ["tool_id"],
                "additionalProperties": False,
            },
        },
    }


async def _exec_get_tool(args: dict[str, Any], ctx: BotPlatformToolContext) -> str:
    tool_id = _parse_uuid(args.get("tool_id"), field_name="tool_id")
    tool = await Tool.get_or_none(id=tool_id)
    if tool is None:
        raise BusinessError(
            code=ResponseCode.NOT_FOUND,
            msg_key="tool_not_found",
            status_code=404,
        )
    await tools_api.check_tool_access(tool, ctx.user, require_write=False)
    return json.dumps(_serialize_tool_detail(tool), ensure_ascii=False)


# ---------------------------------------------------------------------------
# 3. platform_create_custom_tool (draft disabled by default)
# ---------------------------------------------------------------------------


def _create_custom_tool_schema(_user: Any) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "platform_create_custom_tool",
            "description": (
                "Create a custom HTTP or Code tool in draft mode (is_enabled=false by default). "
                "Inline plaintext secrets are strictly rejected; use connection placeholders like {{api_key}}."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "team_id": {"type": "string", "description": "Owning team UUID."},
                    "name": {
                        "type": "string",
                        "description": "Unique tool identifier (starts with letter, alphanumeric + underscore).",
                    },
                    "display_name": {
                        "type": "string",
                        "description": "Human-readable display name.",
                    },
                    "description": {
                        "type": "string",
                        "description": "What this tool does.",
                    },
                    "custom_type": {
                        "type": "string",
                        "enum": sorted(_VALID_CUSTOM_TYPES),
                    },
                    "category": {
                        "type": "string",
                        "enum": sorted(_VALID_TOOL_CATEGORIES),
                    },
                    "visibility": {
                        "type": "string",
                        "enum": sorted(_VALID_TOOL_VISIBILITIES),
                        "description": "Visibility within the team (default private: creator-only until changed to team).",
                    },
                    "http_config": {
                        "type": "object",
                        "description": "HTTP config (for custom_type=http).",
                    },
                    "code_config": {
                        "type": "object",
                        "description": "Code config (for custom_type=code).",
                    },
                    "parameters": {
                        "type": "array",
                        "items": {"type": "object"},
                        "description": "Tool parameter definitions.",
                    },
                },
                "required": [
                    "team_id",
                    "name",
                    "display_name",
                    "description",
                    "custom_type",
                ],
                "additionalProperties": False,
            },
        },
    }


async def _exec_create_custom_tool(
    args: dict[str, Any], ctx: BotPlatformToolContext
) -> str:
    team_id = _parse_uuid(args.get("team_id"), field_name="team_id")
    team = await check_team_permission(team_id, ctx.user, "tool:create")
    name = str(args.get("name") or "").strip()
    if len(name) > _NAME_MAX_CHARS:
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="validation_error",
            data={
                "field": "name",
                "detail": f"must be at most {_NAME_MAX_CHARS} characters",
            },
        )
    if not _TOOL_NAME_RE.match(name):
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="tool_name_invalid_format",
        )
    display_name = _validate_bounded_text(
        args.get("display_name"),
        field="display_name",
        max_chars=_DISPLAY_NAME_MAX_CHARS,
    )
    description = _validate_bounded_text(
        args.get("description"), field="description"
    )
    custom_type = str(args.get("custom_type") or "").strip().lower()
    if custom_type not in _VALID_CUSTOM_TYPES:
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="validation_error",
            data={"field": "custom_type", "allowed": sorted(_VALID_CUSTOM_TYPES)},
        )
    visibility = (
        str(args.get("visibility") or ToolVisibility.PRIVATE.value).strip().lower()
    )
    if visibility not in _VALID_TOOL_VISIBILITIES:
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="validation_error",
            data={"field": "visibility", "allowed": sorted(_VALID_TOOL_VISIBILITIES)},
        )
    category = str(args.get("category") or ToolCategory.OTHER.value).strip().lower()
    if category not in _VALID_TOOL_CATEGORIES:
        category = ToolCategory.OTHER.value
    if await Tool.filter(team_id=team.id, name=name).exists():
        raise BusinessError(
            code=ResponseCode.DUPLICATE_NAME,
            msg_key="tool_name_exists",
        )

    http_config = (
        _validate_tool_config(
            HttpConfigSchema, args["http_config"], field_name="http_config"
        )
        if args.get("http_config") is not None
        else {}
    )
    code_config = (
        _validate_tool_config(
            CodeConfigSchema, args["code_config"], field_name="code_config"
        )
        if args.get("code_config") is not None
        else {}
    )
    parameters = (
        _validate_tool_parameters(args["parameters"])
        if args.get("parameters") is not None
        else []
    )

    enforce_tool_secret_contract(http_config=http_config)

    tool = await Tool.create(
        team=team,
        name=name,
        display_name=display_name,
        description=description,
        category=category,
        visibility=ToolVisibility(visibility),
        type=ToolType.CUSTOM,
        custom_type=CustomToolType(custom_type),
        http_config=http_config,
        code_config=code_config,
        parameters=parameters,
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
        metadata={"team_id": str(team.id), "source": "colsland_bot"},
    )
    data = _serialize_tool_detail(tool)
    data["success"] = True
    data["next_action_hint"] = (
        "Created in disabled draft state; call platform_toggle_tool with is_enabled=true (requires approval) to enable."
    )
    return json.dumps(data, ensure_ascii=False)


# ---------------------------------------------------------------------------
# 4. platform_update_custom_tool
# ---------------------------------------------------------------------------


def _update_custom_tool_schema(_user: Any) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "platform_update_custom_tool",
            "description": (
                "Update a custom HTTP/Code tool's metadata, config, or parameter schema. "
                "Inline plaintext secrets are rejected; bumps definition_version on change."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "tool_id": {
                        "type": "string",
                        "description": "UUID of the custom tool.",
                    },
                    "display_name": {"type": "string"},
                    "description": {"type": "string"},
                    "category": {
                        "type": "string",
                        "enum": sorted(_VALID_TOOL_CATEGORIES),
                    },
                    "visibility": {
                        "type": "string",
                        "enum": sorted(_VALID_TOOL_VISIBILITIES),
                        "description": "Visibility within the team (default private: creator-only until changed to team).",
                    },
                    "http_config": {"type": "object"},
                    "code_config": {"type": "object"},
                    "parameters": {"type": "array", "items": {"type": "object"}},
                },
                "required": ["tool_id"],
                "additionalProperties": False,
            },
        },
    }


async def _exec_update_custom_tool(
    args: dict[str, Any], ctx: BotPlatformToolContext
) -> str:
    tool_id = _parse_uuid(args.get("tool_id"), field_name="tool_id")
    tool = await _load_editable_tool(
        tool_id, ctx, require_custom=True, team_permission="tool:update"
    )
    audit_before = AuditLogService.snapshot(tool, "tool")
    changed: list[str] = []

    new_display_name: str | None = None
    if "display_name" in args and args["display_name"] is not None:
        new_display_name = _validate_bounded_text(
            args["display_name"],
            field="display_name",
            max_chars=_DISPLAY_NAME_MAX_CHARS,
        )
    new_description: str | None = None
    if "description" in args and args["description"] is not None:
        new_description = _validate_bounded_text(
            args["description"], field="description", allow_empty=True
        )
    new_category: str | None = None
    if "category" in args and args["category"] is not None:
        cat = str(args["category"]).strip().lower()
        if cat not in _VALID_TOOL_CATEGORIES:
            raise BusinessError(
                code=ResponseCode.VALIDATION_ERROR,
                msg_key="validation_error",
                data={"field": "category", "allowed": sorted(_VALID_TOOL_CATEGORIES)},
            )
        new_category = cat
    new_visibility: ToolVisibility | None = None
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
        new_visibility = ToolVisibility(vis)
    validated_http: dict[str, Any] | None = None
    if "http_config" in args and args["http_config"] is not None:
        validated_http = _validate_tool_config(
            HttpConfigSchema, args["http_config"], field_name="http_config"
        )
        enforce_tool_secret_contract(http_config=validated_http)
    validated_code: dict[str, Any] | None = None
    if "code_config" in args and args["code_config"] is not None:
        validated_code = _validate_tool_config(
            CodeConfigSchema, args["code_config"], field_name="code_config"
        )
    validated_params: list[dict[str, Any]] | None = None
    if "parameters" in args and args["parameters"] is not None:
        validated_params = _validate_tool_parameters(args["parameters"])

    if new_display_name is not None:
        tool.display_name = new_display_name
        changed.append("display_name")
    if new_description is not None:
        tool.description = new_description
        changed.append("description")
    if new_category is not None:
        tool.category = new_category
        changed.append("category")
    if new_visibility is not None:
        if (
            new_visibility == ToolVisibility.PRIVATE
            and tools_api._tool_visibility(tool) != ToolVisibility.PRIVATE
        ):
            await ToolShare.filter(tool_id=tool.id).delete()
        tool.visibility = new_visibility
        changed.append("visibility")
    if validated_http is not None:
        tool.http_config = validated_http
        changed.append("http_config")
    if validated_code is not None:
        tool.code_config = validated_code
        changed.append("code_config")
    if validated_params is not None:
        tool.parameters = validated_params
        changed.append("parameters")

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
            metadata={"changed": changed, "source": "colsland_bot"},
        )

    data = _serialize_tool_detail(tool)
    data["success"] = True
    data["changed"] = changed
    return json.dumps(data, ensure_ascii=False)


# ---------------------------------------------------------------------------
# 5. platform_toggle_tool (requires approval)
# ---------------------------------------------------------------------------


def _toggle_tool_schema(_user: Any) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "platform_toggle_tool",
            "description": "Enable or disable a tool. Requires explicit user approval.",
            "parameters": {
                "type": "object",
                "properties": {
                    "tool_id": {"type": "string"},
                    "is_enabled": {"type": "boolean"},
                },
                "required": ["tool_id", "is_enabled"],
                "additionalProperties": False,
            },
        },
    }


async def _prepare_toggle_tool_approval(
    args: dict[str, Any], ctx: BotPlatformToolContext
) -> BotPlatformApprovalPlan:
    tool_id = _parse_uuid(args.get("tool_id"), field_name="tool_id")
    is_enabled = args.get("is_enabled")
    if not isinstance(is_enabled, bool):
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="validation_error",
            data={"field": "is_enabled", "detail": "must be a boolean"},
        )
    tool = await _load_editable_tool(tool_id, ctx, team_permission="tool:update")
    return BotPlatformApprovalPlan(
        team_id=tool.team_id,
        preview={
            "tool_id": str(tool.id),
            "name": tool.name,
            "current_enabled": bool(tool.is_enabled),
            "target_enabled": is_enabled,
        },
    )


async def _exec_toggle_tool(args: dict[str, Any], ctx: BotPlatformToolContext) -> str:
    tool_id = _parse_uuid(args.get("tool_id"), field_name="tool_id")
    is_enabled = args.get("is_enabled")
    if not isinstance(is_enabled, bool):
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="validation_error",
            data={"field": "is_enabled", "detail": "must be a boolean"},
        )
    tool = await _load_editable_tool(tool_id, ctx, team_permission="tool:update")
    old_enabled = bool(tool.is_enabled)
    tool.is_enabled = is_enabled
    await tool.save(update_fields=["is_enabled"])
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
            {"is_enabled": old_enabled}, {"is_enabled": is_enabled}
        ),
        metadata={"source": "colsland_bot"},
    )
    return json.dumps(
        {
            "success": True,
            "tool_id": str(tool.id),
            "name": tool.name,
            "is_enabled": is_enabled,
        },
        ensure_ascii=False,
    )


# ---------------------------------------------------------------------------
# 6. platform_delete_tool (requires approval)
# ---------------------------------------------------------------------------


def _delete_tool_schema(_user: Any) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "platform_delete_tool",
            "description": "Permanently delete a custom tool. Requires explicit user approval.",
            "parameters": {
                "type": "object",
                "properties": {
                    "tool_id": {"type": "string"},
                },
                "required": ["tool_id"],
                "additionalProperties": False,
            },
        },
    }


async def _prepare_delete_tool_approval(
    args: dict[str, Any], ctx: BotPlatformToolContext
) -> BotPlatformApprovalPlan:
    tool_id = _parse_uuid(args.get("tool_id"), field_name="tool_id")
    tool = await _load_editable_tool(
        tool_id,
        ctx,
        require_custom=True,
        team_permission="tool:delete",
        require_team_admin=True,
    )
    return BotPlatformApprovalPlan(
        team_id=tool.team_id,
        preview={"tool_id": str(tool.id), "name": tool.name},
    )


async def _exec_delete_tool(args: dict[str, Any], ctx: BotPlatformToolContext) -> str:
    tool_id = _parse_uuid(args.get("tool_id"), field_name="tool_id")
    tool = await _load_editable_tool(
        tool_id,
        ctx,
        require_custom=True,
        team_permission="tool:delete",
        require_team_admin=True,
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
        metadata={"source": "colsland_bot"},
    )
    await tool.delete()
    return json.dumps(payload, ensure_ascii=False)


# ---------------------------------------------------------------------------
# 7. platform_get_skill
# ---------------------------------------------------------------------------


def _get_skill_schema(_user: Any) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "platform_get_skill",
            "description": "Inspect a skill's instructions, schema, and enabled state.",
            "parameters": {
                "type": "object",
                "properties": {
                    "skill_id": {"type": "string", "description": "UUID of the skill."},
                },
                "required": ["skill_id"],
                "additionalProperties": False,
            },
        },
    }


async def _exec_get_skill(args: dict[str, Any], ctx: BotPlatformToolContext) -> str:
    skill_id = _parse_uuid(args.get("skill_id"), field_name="skill_id")
    skill = await _load_accessible_skill(skill_id, ctx, require_write=False)
    return json.dumps(_serialize_skill_detail(skill), ensure_ascii=False)


# ---------------------------------------------------------------------------
# 8. platform_create_skill (draft disabled by default)
# ---------------------------------------------------------------------------


def _create_skill_schema(_user: Any) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "platform_create_skill",
            "description": (
                "Create a manual team skill in draft mode (is_enabled=false by default)."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "team_id": {"type": "string", "description": "Owning team UUID."},
                    "name": {
                        "type": "string",
                        "description": "Unique skill name in team.",
                    },
                    "display_name": {"type": "string"},
                    "description": {"type": "string"},
                    "instructions": {
                        "type": "string",
                        "description": "Markdown instructions for the skill.",
                    },
                    "category": {
                        "type": "string",
                        "enum": sorted(_VALID_SKILL_CATEGORIES),
                    },
                    "version": {"type": "string"},
                    "input_schema": {"type": "object"},
                },
                "required": ["team_id", "name", "display_name", "instructions"],
                "additionalProperties": False,
            },
        },
    }


async def _exec_create_skill(args: dict[str, Any], ctx: BotPlatformToolContext) -> str:
    team_id = _parse_uuid(args.get("team_id"), field_name="team_id")
    team = await check_team_access(team_id, ctx.user, require_admin=True)
    name = str(args.get("name") or "").strip()
    display_name = str(args.get("display_name") or "").strip()
    instructions = str(args.get("instructions") or "").strip()
    if not name or not display_name or not instructions:
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="validation_error",
            data={"detail": "name, display_name, and instructions are required"},
        )
    category = str(args.get("category") or SkillCategory.OTHER.value).strip().lower()
    if category not in _VALID_SKILL_CATEGORIES:
        category = SkillCategory.OTHER.value
    try:
        validated = SkillCreate(
            team_id=team.id,
            name=name,
            display_name=display_name,
            description=str(args.get("description") or ""),
            category=SkillCategory(category),
            version=str(args.get("version") or "1.0.0"),
            input_schema=(
                args.get("input_schema")
                if isinstance(args.get("input_schema"), dict)
                else {}
            ),
            is_enabled=False,
        )
    except ValidationError as exc:
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="validation_error",
            data={"detail": str(exc)},
        ) from exc
    if await Skill.filter(team_id=team.id, name=validated.name).exists():
        raise BusinessError(
            code=ResponseCode.DUPLICATE_NAME,
            msg_key="skill_name_exists",
        )

    skill = await Skill.create(
        team=team,
        name=validated.name,
        display_name=validated.display_name,
        description=validated.description,
        category=validated.category,
        version=validated.version,
        source_type=SkillSourceType.MANUAL_TEXT,
        instructions=instructions,
        skill_md=instructions,
        input_schema=validated.input_schema,
        is_enabled=False,
        created_by=ctx.user,
    )
    await AuditLogService.log(
        user=ctx.user,
        action="create_skill",
        resource_type="skill",
        resource_id=skill.id,
        resource_name=skill.name,
        operation="create",
        status="success",
        request=None,
        changes=AuditLogService.build_changes(
            {}, AuditLogService.snapshot(skill, "skill")
        ),
        metadata={"team_id": str(team.id), "source": "colsland_bot"},
    )
    data = _serialize_skill_detail(skill)
    data["success"] = True
    data["next_action_hint"] = (
        "Created in disabled draft state; call platform_toggle_skill with is_enabled=true (requires approval) to enable."
    )
    return json.dumps(data, ensure_ascii=False)


# ---------------------------------------------------------------------------
# 9. platform_update_skill
# ---------------------------------------------------------------------------


def _update_skill_schema(_user: Any) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "platform_update_skill",
            "description": "Update a skill's metadata, version, or markdown instructions.",
            "parameters": {
                "type": "object",
                "properties": {
                    "skill_id": {"type": "string"},
                    "display_name": {"type": "string"},
                    "description": {"type": "string"},
                    "category": {
                        "type": "string",
                        "enum": sorted(_VALID_SKILL_CATEGORIES),
                    },
                    "version": {"type": "string"},
                    "instructions": {"type": "string"},
                    "input_schema": {"type": "object"},
                },
                "required": ["skill_id"],
                "additionalProperties": False,
            },
        },
    }


async def _exec_update_skill(args: dict[str, Any], ctx: BotPlatformToolContext) -> str:
    skill_id = _parse_uuid(args.get("skill_id"), field_name="skill_id")
    skill = await _load_accessible_skill(skill_id, ctx, require_write=True)
    audit_before = AuditLogService.snapshot(skill, "skill")
    changed: list[str] = []

    new_display_name: str | None = None
    if "display_name" in args and args["display_name"] is not None:
        new_display_name = _validate_bounded_text(
            args["display_name"],
            field="display_name",
            max_chars=_DISPLAY_NAME_MAX_CHARS,
        )
    new_version: str | None = None
    if "version" in args and args["version"] is not None:
        new_version = _validate_bounded_text(
            args["version"],
            field="version",
            max_chars=_SKILL_VERSION_MAX_CHARS,
        )

    if new_display_name is not None:
        skill.display_name = new_display_name
        changed.append("display_name")
    if "description" in args and args["description"] is not None:
        skill.description = str(args["description"])
        changed.append("description")
    if "category" in args and args["category"] is not None:
        cat = str(args["category"]).strip().lower()
        if cat in _VALID_SKILL_CATEGORIES:
            skill.category = SkillCategory(cat)
            changed.append("category")
    if new_version is not None:
        skill.version = new_version
        changed.append("version")
    if "instructions" in args and args["instructions"] is not None:
        skill.instructions = str(args["instructions"])
        skill.skill_md = skill.instructions
        changed.append("instructions")
    if "input_schema" in args and isinstance(args["input_schema"], dict):
        skill.input_schema = args["input_schema"]
        changed.append("input_schema")

    if changed:
        await skill.save()
        await AuditLogService.log(
            user=ctx.user,
            action="update_skill",
            resource_type="skill",
            resource_id=skill.id,
            resource_name=skill.name,
            operation="update",
            status="success",
            request=None,
            changes=AuditLogService.build_changes(
                audit_before, AuditLogService.snapshot(skill, "skill")
            ),
            metadata={"changed": changed, "source": "colsland_bot"},
        )

    data = _serialize_skill_detail(skill)
    data["success"] = True
    data["changed"] = changed
    return json.dumps(data, ensure_ascii=False)


# ---------------------------------------------------------------------------
# 10. platform_toggle_skill (requires approval)
# ---------------------------------------------------------------------------


def _toggle_skill_schema(_user: Any) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "platform_toggle_skill",
            "description": "Enable or disable a skill. Requires explicit user approval.",
            "parameters": {
                "type": "object",
                "properties": {
                    "skill_id": {"type": "string"},
                    "is_enabled": {"type": "boolean"},
                },
                "required": ["skill_id", "is_enabled"],
                "additionalProperties": False,
            },
        },
    }


async def _prepare_toggle_skill_approval(
    args: dict[str, Any], ctx: BotPlatformToolContext
) -> BotPlatformApprovalPlan:
    skill_id = _parse_uuid(args.get("skill_id"), field_name="skill_id")
    is_enabled = args.get("is_enabled")
    if not isinstance(is_enabled, bool):
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="validation_error",
            data={"field": "is_enabled", "detail": "must be a boolean"},
        )
    skill = await _load_accessible_skill(skill_id, ctx, require_write=True)
    return BotPlatformApprovalPlan(
        team_id=skill.team_id,
        preview={
            "skill_id": str(skill.id),
            "name": skill.name,
            "current_enabled": bool(skill.is_enabled),
            "target_enabled": is_enabled,
        },
    )


async def _exec_toggle_skill(args: dict[str, Any], ctx: BotPlatformToolContext) -> str:
    skill_id = _parse_uuid(args.get("skill_id"), field_name="skill_id")
    is_enabled = args.get("is_enabled")
    if not isinstance(is_enabled, bool):
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="validation_error",
            data={"field": "is_enabled", "detail": "must be a boolean"},
        )
    skill = await _load_accessible_skill(skill_id, ctx, require_write=True)
    old_enabled = bool(skill.is_enabled)
    skill.is_enabled = is_enabled
    await skill.save(update_fields=["is_enabled"])
    await AuditLogService.log(
        user=ctx.user,
        action="update_skill",
        resource_type="skill",
        resource_id=skill.id,
        resource_name=skill.name,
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
            "skill_id": str(skill.id),
            "name": skill.name,
            "is_enabled": is_enabled,
        },
        ensure_ascii=False,
    )


# ---------------------------------------------------------------------------
# 11. platform_delete_skill (requires approval)
# ---------------------------------------------------------------------------


def _delete_skill_schema(_user: Any) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "platform_delete_skill",
            "description": "Permanently delete a skill. Requires explicit user approval.",
            "parameters": {
                "type": "object",
                "properties": {
                    "skill_id": {"type": "string"},
                },
                "required": ["skill_id"],
                "additionalProperties": False,
            },
        },
    }


async def _prepare_delete_skill_approval(
    args: dict[str, Any], ctx: BotPlatformToolContext
) -> BotPlatformApprovalPlan:
    skill_id = _parse_uuid(args.get("skill_id"), field_name="skill_id")
    skill = await _load_accessible_skill(skill_id, ctx, require_write=True)
    return BotPlatformApprovalPlan(
        team_id=skill.team_id,
        preview={"skill_id": str(skill.id), "name": skill.name},
    )


async def _skill_referenced_by_agent(skill_id: UUID) -> bool:
    target = {"type": "skill", "skill_id": str(skill_id)}
    try:
        return await Agent.filter(tools_config__contains=[target]).exists()
    except NotImplementedError:
        rows = await Agent.all().values_list("tools_config", flat=True)
        for row in rows:
            if not isinstance(row, list):
                continue
            for item in row:
                if (
                    isinstance(item, dict)
                    and item.get("type") == target["type"]
                    and str(item.get("skill_id")) == target["skill_id"]
                ):
                    return True
        return False


async def _exec_delete_skill(args: dict[str, Any], ctx: BotPlatformToolContext) -> str:
    skill_id = _parse_uuid(args.get("skill_id"), field_name="skill_id")
    skill = await _load_accessible_skill(skill_id, ctx, require_write=True)
    referenced = await _skill_referenced_by_agent(skill.id)
    if referenced:
        raise BusinessError(
            code=ResponseCode.BAD_REQUEST,
            msg_key="skill_referenced_by_agent",
        )
    skill_id_for_log = skill.id
    skill_name = skill.name
    team_id = str(skill.team_id) if skill.team_id else None
    audit_before = AuditLogService.snapshot(skill, "skill")
    payload = {"success": True, "skill_id": str(skill_id_for_log), "name": skill_name}
    await SkillImportService.delete_private_storage(skill.package_storage_path)
    await skill.delete()
    await AuditLogService.log(
        user=ctx.user,
        action="delete_skill",
        resource_type="skill",
        resource_id=skill_id_for_log,
        resource_name=skill_name,
        operation="delete",
        status="success",
        request=None,
        changes=AuditLogService.build_changes(audit_before, {}),
        metadata={"team_id": team_id, "source": "colsland_bot"},
    )
    return json.dumps(payload, ensure_ascii=False)


# ---------------------------------------------------------------------------
# Register Stage 4 Authoring tools (11 total)
# ---------------------------------------------------------------------------

for _spec in (
    BotPlatformToolSpec(
        name="platform_list_tools_and_skills",
        group=GROUP_AUTHORING,
        display_name_key="tool_platform_list_tools_and_skills",
        build_schema=_list_tools_and_skills_schema,
        execute=_exec_list_tools_and_skills,
        clearable_after_idle=True,
    ),
    BotPlatformToolSpec(
        name="platform_get_tool",
        group=GROUP_AUTHORING,
        display_name_key="tool_platform_get_tool",
        build_schema=_get_tool_schema,
        execute=_exec_get_tool,
        required_permission="tool:read",
        clearable_after_idle=True,
    ),
    BotPlatformToolSpec(
        name="platform_create_custom_tool",
        group=GROUP_AUTHORING,
        display_name_key="tool_platform_create_custom_tool",
        build_schema=_create_custom_tool_schema,
        execute=_exec_create_custom_tool,
        required_permission="tool:create",
    ),
    BotPlatformToolSpec(
        name="platform_update_custom_tool",
        group=GROUP_AUTHORING,
        display_name_key="tool_platform_update_custom_tool",
        build_schema=_update_custom_tool_schema,
        execute=_exec_update_custom_tool,
        required_permission="tool:update",
    ),
    BotPlatformToolSpec(
        name="platform_toggle_tool",
        group=GROUP_AUTHORING,
        display_name_key="tool_platform_toggle_tool",
        build_schema=_toggle_tool_schema,
        execute=_exec_toggle_tool,
        required_permission="tool:update",
        requires_approval=True,
        prepare_approval=_prepare_toggle_tool_approval,
    ),
    BotPlatformToolSpec(
        name="platform_delete_tool",
        group=GROUP_AUTHORING,
        display_name_key="tool_platform_delete_tool",
        build_schema=_delete_tool_schema,
        execute=_exec_delete_tool,
        required_permission="tool:delete",
        requires_approval=True,
        prepare_approval=_prepare_delete_tool_approval,
    ),
    BotPlatformToolSpec(
        name="platform_get_skill",
        group=GROUP_AUTHORING,
        display_name_key="tool_platform_get_skill",
        build_schema=_get_skill_schema,
        execute=_exec_get_skill,
        required_permission="skill:read",
        clearable_after_idle=True,
    ),
    BotPlatformToolSpec(
        name="platform_create_skill",
        group=GROUP_AUTHORING,
        display_name_key="tool_platform_create_skill",
        build_schema=_create_skill_schema,
        execute=_exec_create_skill,
        required_permission="skill:create",
    ),
    BotPlatformToolSpec(
        name="platform_update_skill",
        group=GROUP_AUTHORING,
        display_name_key="tool_platform_update_skill",
        build_schema=_update_skill_schema,
        execute=_exec_update_skill,
        required_permission="skill:update",
    ),
    BotPlatformToolSpec(
        name="platform_toggle_skill",
        group=GROUP_AUTHORING,
        display_name_key="tool_platform_toggle_skill",
        build_schema=_toggle_skill_schema,
        execute=_exec_toggle_skill,
        required_permission="skill:update",
        requires_approval=True,
        prepare_approval=_prepare_toggle_skill_approval,
    ),
    BotPlatformToolSpec(
        name="platform_delete_skill",
        group=GROUP_AUTHORING,
        display_name_key="tool_platform_delete_skill",
        build_schema=_delete_skill_schema,
        execute=_exec_delete_skill,
        required_permission="skill:delete",
        requires_approval=True,
        prepare_approval=_prepare_delete_skill_approval,
    ),
):
    register_bot_platform_tool(_spec)
