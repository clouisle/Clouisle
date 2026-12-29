"""High-priority Admin CRUD tools (models, team models, users, roles) for Colsland Bot."""

from __future__ import annotations

import json
import secrets
from typing import Any
from uuid import UUID

from pydantic import EmailStr, TypeAdapter, ValidationError
from tortoise.transactions import in_transaction

from app.api.v1.admin.endpoints import models as admin_models_api
from app.api.v1.admin.endpoints.roles import _reject_wildcard_for_non_superuser
from app.core import security
from app.models.model import Model, TeamModel
from app.models.site_setting import SiteSetting
from app.models.user import Permission, Role, Team, TeamMember, User
from app.schemas.model import (
    ModelCreate,
    ModelProvider,
    ModelType,
    ModelUpdate,
    TeamModelCreate,
    TeamModelUpdate,
    validate_model_capabilities,
)
from app.schemas.response import BusinessError, ResponseCode
from app.services.audit_log import AuditLogService
from app.services.colsland_bot_platform_tools import (
    BotPlatformApprovalPlan,
    BotPlatformToolContext,
    BotPlatformToolSpec,
    register_bot_platform_tool,
)

GROUP_ADMIN = "Admin"
_EMAIL_ADAPTER = TypeAdapter(EmailStr)
_TEAM_MODEL_QUOTA_FIELDS = (
    "daily_token_limit",
    "monthly_token_limit",
    "daily_request_limit",
    "monthly_request_limit",
)


def _validate_email(raw: str) -> str:
    try:
        return str(_EMAIL_ADAPTER.validate_python(raw))
    except ValidationError as exc:
        errors = exc.errors()
        detail = (
            str(errors[0].get("msg") or "invalid email") if errors else "invalid email"
        )
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="validation_error",
            data={"field": "email", "detail": detail},
        ) from exc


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


def _mask_secret_dict(data: dict[str, Any]) -> dict[str, Any]:
    masked = dict(data)
    if "api_key" in masked:
        masked["api_key"] = "***" if masked["api_key"] else None
    if "password" in masked:
        masked["password"] = "***"
    return masked


def _serialize_model(model: Model) -> dict[str, Any]:
    return {
        "id": str(model.id),
        "model_id": str(model.id),
        "name": model.name,
        "provider": _enum_str(model.provider),
        "provider_display_name": model.provider_display_name,
        "model_identifier": model.model_id,
        "model_type": _enum_str(model.model_type),
        "base_url": model.base_url,
        "has_api_key": bool(model.api_key),
        "context_length": model.context_length,
        "max_output_tokens": model.max_output_tokens,
        "is_enabled": bool(model.is_enabled),
        "is_default": bool(model.is_default),
        "sort_order": model.sort_order,
        "created_at": _iso_or_none(model.created_at),
        "updated_at": _iso_or_none(model.updated_at),
    }


def _serialize_team_model(tm: TeamModel) -> dict[str, Any]:
    return {
        "id": str(tm.id),
        "team_id": str(tm.team_id),
        "model_id": str(tm.model_id),
        "daily_token_limit": tm.daily_token_limit,
        "monthly_token_limit": tm.monthly_token_limit,
        "daily_request_limit": tm.daily_request_limit,
        "monthly_request_limit": tm.monthly_request_limit,
        "is_enabled": bool(tm.is_enabled),
        "priority": tm.priority,
    }


def _serialize_role(role: Role) -> dict[str, Any]:
    return {
        "id": str(role.id),
        "role_id": str(role.id),
        "name": role.name,
        "description": role.description,
        "is_system_role": bool(role.is_system_role),
        "permissions": sorted(perm.code for perm in role.permissions),
    }


async def _is_superuser_only(user: User) -> bool:
    return bool(getattr(user, "is_superuser", False))


# ---------------------------------------------------------------------------
# 1. admin_create_model (requires approval, Scheme B: masked api_key allowed)
# ---------------------------------------------------------------------------


def _create_model_schema(_user: Any) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "admin_create_model",
            "description": (
                "Add a new global AI model (admin only). Supports optional api_key "
                "(always masked as '***' in approval previews, audit logs, and responses). "
                "Requires explicit user approval."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "name": {"type": "string", "description": "Display name."},
                    "provider": {
                        "type": "string",
                        "enum": sorted(p.value for p in ModelProvider),
                        "description": "Provider identifier (e.g. openai, anthropic, ollama, custom).",
                    },
                    "model_identifier": {
                        "type": "string",
                        "description": "Provider model identifier (e.g. gpt-4o). Preferred over legacy alias model_id.",
                    },
                    "model_id": {
                        "type": "string",
                        "description": "Deprecated alias for model_identifier (note: response model_id is the platform UUID).",
                    },
                    "model_type": {
                        "type": "string",
                        "enum": sorted(t.value for t in ModelType),
                        "description": "Model type (chat, embedding, rerank, ocr, etc.).",
                    },
                    "provider_display_name": {"type": "string"},
                    "base_url": {
                        "type": "string",
                        "description": "Optional custom API base URL.",
                    },
                    "api_key": {
                        "type": "string",
                        "description": "Optional API key (masked in previews/logs/outputs).",
                    },
                    "context_length": {"type": "integer"},
                    "max_output_tokens": {"type": "integer"},
                    "capabilities": {"type": "object"},
                    "default_params": {"type": "object"},
                    "config": {"type": "object"},
                    "is_enabled": {"type": "boolean"},
                    "is_default": {"type": "boolean"},
                    "sort_order": {"type": "integer"},
                },
                "required": ["name", "provider", "model_type"],
                "additionalProperties": False,
            },
        },
    }


async def _validate_create_model(args: dict[str, Any]) -> ModelCreate:
    normalized = dict(args)
    model_identifier = normalized.pop("model_identifier", None)
    if model_identifier is not None:
        normalized["model_id"] = model_identifier
    model_in = ModelCreate(**normalized)
    admin_models_api._validate_provider_model_type(
        model_in.provider, model_in.model_type
    )
    await admin_models_api._ensure_model_endpoint_allowed(
        model_in.provider, model_in.base_url, model_in.model_type, model_in.model_id
    )
    return model_in


async def _prepare_create_model_approval(
    args: dict[str, Any], _ctx: BotPlatformToolContext
) -> BotPlatformApprovalPlan:
    model_in = await _validate_create_model(args)
    preview = {
        "action": "create_model",
        **_mask_secret_dict(model_in.model_dump(mode="json", exclude_none=True)),
    }
    return BotPlatformApprovalPlan(preview=preview)


async def _exec_create_model(args: dict[str, Any], ctx: BotPlatformToolContext) -> str:
    model_in = await _validate_create_model(args)
    if model_in.is_default:
        await Model.filter(
            model_type=model_in.model_type.value, is_default=True
        ).update(is_default=False)
    model_data = model_in.model_dump()
    model_data["provider"] = model_in.provider.value
    model_data["model_type"] = model_in.model_type.value
    model_data["provider_display_name"] = (
        model_in.provider_display_name.strip()
        if model_in.provider_display_name and model_in.provider_display_name.strip()
        else None
    )
    model = await Model.create(**model_data)
    await AuditLogService.log(
        user=ctx.user,
        action="create_model",
        resource_type="model",
        resource_id=model.id,
        resource_name=model.name,
        operation="create",
        status="success",
        request=None,
        changes=AuditLogService.build_changes(
            {}, _mask_secret_dict(_serialize_model(model))
        ),
        metadata={"has_api_key": bool(model.api_key), "source": "colsland_bot"},
    )
    data = _serialize_model(model)
    data["success"] = True
    return json.dumps(data, ensure_ascii=False)


# ---------------------------------------------------------------------------
# 2. admin_update_model (requires approval, Scheme B: masked api_key allowed)
# ---------------------------------------------------------------------------


def _update_model_schema(_user: Any) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "admin_update_model",
            "description": (
                "Update a global AI model's config, base_url, api_key (masked as '***' in "
                "previews/logs/outputs; pass empty string to clear), capabilities, or flags. "
                "Requires explicit user approval."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "model_id": {
                        "type": "string",
                        "description": "UUID of the model record.",
                    },
                    "name": {"type": "string"},
                    "provider_display_name": {"type": ["string", "null"]},
                    "base_url": {"type": ["string", "null"]},
                    "api_key": {"type": ["string", "null"]},
                    "context_length": {"type": ["integer", "null"]},
                    "max_output_tokens": {"type": ["integer", "null"]},
                    "capabilities": {"type": ["object", "null"]},
                    "default_params": {"type": ["object", "null"]},
                    "config": {"type": ["object", "null"]},
                    "is_enabled": {"type": "boolean"},
                    "is_default": {"type": "boolean"},
                    "sort_order": {"type": "integer"},
                },
                "required": ["model_id"],
                "additionalProperties": False,
            },
        },
    }


async def _validate_update_model(
    args: dict[str, Any],
) -> tuple[Model, dict[str, Any]]:
    model_id = _parse_uuid(args.get("model_id"), field_name="model_id")
    model = await Model.get_or_none(id=model_id)
    if model is None:
        raise BusinessError(
            code=ResponseCode.NOT_FOUND,
            msg_key="model_not_found",
            status_code=404,
        )
    payload = {k: v for k, v in args.items() if k != "model_id"}
    model_in = ModelUpdate(**payload)
    update_data = model_in.model_dump(exclude_unset=True)
    if update_data.get("capabilities") is not None:
        try:
            update_data["capabilities"] = validate_model_capabilities(
                update_data["capabilities"], model.model_type
            )
        except ValueError as exc:
            raise BusinessError(
                code=ResponseCode.VALIDATION_ERROR,
                msg_key="validation_error",
                data={"field": "capabilities", "detail": str(exc)},
            ) from exc
    if "api_key" in update_data and update_data["api_key"] == "":
        update_data["api_key"] = None
    if "provider_display_name" in update_data:
        dn = update_data["provider_display_name"]
        update_data["provider_display_name"] = dn.strip() if dn and dn.strip() else None
    candidate_base_url = update_data.get("base_url", model.base_url)
    await admin_models_api._ensure_model_endpoint_allowed(
        model.provider, candidate_base_url, model.model_type, model.model_id
    )
    return model, update_data


async def _prepare_update_model_approval(
    args: dict[str, Any], _ctx: BotPlatformToolContext
) -> BotPlatformApprovalPlan:
    model, update_data = await _validate_update_model(args)
    return BotPlatformApprovalPlan(
        preview={
            "action": "update_model",
            "model_id": str(model.id),
            "name": model.name,
            "updates": _mask_secret_dict(update_data),
        }
    )


async def _exec_update_model(args: dict[str, Any], ctx: BotPlatformToolContext) -> str:
    model, update_data = await _validate_update_model(args)
    audit_before = AuditLogService.snapshot(model, "model")
    changed_redacted_fields = {
        name
        for name in ("config", "default_params")
        if name in update_data and getattr(model, name) != update_data[name]
    }
    if update_data.get("is_default"):
        await (
            Model.filter(model_type=model.model_type, is_default=True)
            .exclude(id=model.id)
            .update(is_default=False)
        )
    if update_data:
        await model.update_from_dict(update_data)
        await model.save(update_fields=[*update_data, "updated_at"])
    audit_after = AuditLogService.snapshot(model, "model")
    changes = AuditLogService.build_changes(audit_before, audit_after)
    for name in sorted(changed_redacted_fields):
        if audit_before.get(name) == audit_after.get(name):
            if changes is None:
                changes = {"before": {}, "after": {}}
            changes["before"][name] = "[redacted]"
            changes["after"][name] = "[redacted value changed]"
    await AuditLogService.log(
        user=ctx.user,
        action="update_model",
        resource_type="model",
        resource_id=model.id,
        resource_name=model.name,
        operation="update",
        status="success",
        request=None,
        changes=changes,
        metadata={
            "changed": sorted(update_data.keys()),
            "source": "colsland_bot",
        },
    )
    data = _serialize_model(model)
    data["success"] = True
    data["changed"] = sorted(update_data.keys())
    return json.dumps(data, ensure_ascii=False)


# ---------------------------------------------------------------------------
# 3. admin_delete_model (requires approval)
# ---------------------------------------------------------------------------


def _delete_model_schema(_user: Any) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "admin_delete_model",
            "description": "Permanently delete a global AI model (admin only). Requires explicit user approval.",
            "parameters": {
                "type": "object",
                "properties": {
                    "model_id": {
                        "type": "string",
                        "description": "UUID of the model record.",
                    },
                },
                "required": ["model_id"],
                "additionalProperties": False,
            },
        },
    }


async def _load_model_or_404(args: dict[str, Any]) -> Model:
    model_id = _parse_uuid(args.get("model_id"), field_name="model_id")
    model = await Model.get_or_none(id=model_id)
    if model is None:
        raise BusinessError(
            code=ResponseCode.NOT_FOUND,
            msg_key="model_not_found",
            status_code=404,
        )
    return model


async def _prepare_delete_model_approval(
    args: dict[str, Any], _ctx: BotPlatformToolContext
) -> BotPlatformApprovalPlan:
    model = await _load_model_or_404(args)
    return BotPlatformApprovalPlan(
        preview={
            "action": "delete_model",
            "model_id": str(model.id),
            "name": model.name,
            "provider": _enum_str(model.provider),
            "model_identifier": model.model_id,
        }
    )


async def _exec_delete_model(args: dict[str, Any], ctx: BotPlatformToolContext) -> str:
    model = await _load_model_or_404(args)
    audit_before = _serialize_model(model)
    payload = {"success": True, "model_id": str(model.id), "name": model.name}
    await AuditLogService.log(
        user=ctx.user,
        action="delete_model",
        resource_type="model",
        resource_id=model.id,
        resource_name=model.name,
        operation="delete",
        status="success",
        request=None,
        changes=AuditLogService.build_changes(audit_before, {}),
        metadata={"source": "colsland_bot"},
    )
    await model.delete()
    return json.dumps(payload, ensure_ascii=False)


# ---------------------------------------------------------------------------
# 4. admin_set_default_model (requires approval)
# ---------------------------------------------------------------------------


def _set_default_model_schema(_user: Any) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "admin_set_default_model",
            "description": "Set a global model as the default for its model_type (admin only). Requires explicit user approval.",
            "parameters": {
                "type": "object",
                "properties": {
                    "model_id": {"type": "string"},
                },
                "required": ["model_id"],
                "additionalProperties": False,
            },
        },
    }


async def _prepare_set_default_model_approval(
    args: dict[str, Any], _ctx: BotPlatformToolContext
) -> BotPlatformApprovalPlan:
    model = await _load_model_or_404(args)
    return BotPlatformApprovalPlan(
        preview={
            "action": "set_default_model",
            "model_id": str(model.id),
            "name": model.name,
            "model_type": _enum_str(model.model_type),
        }
    )


async def _exec_set_default_model(
    args: dict[str, Any], ctx: BotPlatformToolContext
) -> str:
    model = await _load_model_or_404(args)
    await (
        Model.filter(model_type=model.model_type, is_default=True)
        .exclude(id=model.id)
        .update(is_default=False)
    )
    model.is_default = True
    await model.save(update_fields=["is_default"])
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
            {"is_default": False}, {"is_default": True}
        ),
        metadata={"source": "colsland_bot"},
    )
    data = _serialize_model(model)
    data["success"] = True
    return json.dumps(data, ensure_ascii=False)


# ---------------------------------------------------------------------------
# 5. admin_test_model (read-only)
# ---------------------------------------------------------------------------


def _test_model_schema(_user: Any) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "admin_test_model",
            "description": "Test connectivity of a saved global AI model (admin only).",
            "parameters": {
                "type": "object",
                "properties": {
                    "model_id": {
                        "type": "string",
                        "description": "UUID of the model record.",
                    },
                },
                "required": ["model_id"],
                "additionalProperties": False,
            },
        },
    }


async def _exec_test_model(args: dict[str, Any], ctx: BotPlatformToolContext) -> str:
    model_id = _parse_uuid(args.get("model_id"), field_name="model_id")
    res = await admin_models_api.test_model_connection(model_id, current_user=ctx.user)
    payload = (
        res.data.model_dump()
        if hasattr(res.data, "model_dump")
        else dict(res.data or {})
    )
    return json.dumps(payload, ensure_ascii=False)


# ---------------------------------------------------------------------------
# 6-8. Team Model Authorizations (superuser-only, requires approval)
# ---------------------------------------------------------------------------


def _add_team_model_schema(_user: Any) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "admin_add_team_model",
            "description": "Authorize a global model for a team with optional token/request quotas (superuser only). Requires explicit user approval.",
            "parameters": {
                "type": "object",
                "properties": {
                    "team_id": {"type": "string"},
                    "model_id": {"type": "string"},
                    "daily_token_limit": {"type": ["integer", "null"]},
                    "monthly_token_limit": {"type": ["integer", "null"]},
                    "daily_request_limit": {"type": ["integer", "null"]},
                    "monthly_request_limit": {"type": ["integer", "null"]},
                    "is_enabled": {"type": "boolean"},
                    "priority": {"type": "integer"},
                },
                "required": ["team_id", "model_id"],
                "additionalProperties": False,
            },
        },
    }


async def _validate_add_team_model(
    args: dict[str, Any],
) -> tuple[Team, Model, TeamModelCreate]:
    team_id = _parse_uuid(args.get("team_id"), field_name="team_id")
    model_id = _parse_uuid(args.get("model_id"), field_name="model_id")
    team = await Team.get_or_none(id=team_id)
    if team is None:
        raise BusinessError(
            code=ResponseCode.TEAM_NOT_FOUND, msg_key="team_not_found", status_code=404
        )
    model = await Model.get_or_none(id=model_id)
    if model is None:
        raise BusinessError(
            code=ResponseCode.MODEL_NOT_FOUND,
            msg_key="model_not_found",
            status_code=404,
        )
    if await TeamModel.filter(team_id=team.id, model_id=model.id).exists():
        raise BusinessError(
            code=ResponseCode.TEAM_MODEL_EXISTS,
            msg_key="team_model_already_authorized",
        )
    payload: dict[str, Any] = {"model_id": model.id}
    for field in (*_TEAM_MODEL_QUOTA_FIELDS, "is_enabled", "priority"):
        if field in args:
            payload[field] = args[field]
    tm_in = TeamModelCreate(**payload)
    return team, model, tm_in


async def _prepare_add_team_model_approval(
    args: dict[str, Any], _ctx: BotPlatformToolContext
) -> BotPlatformApprovalPlan:
    team, model, tm_in = await _validate_add_team_model(args)
    return BotPlatformApprovalPlan(
        team_id=team.id,
        preview={
            "action": "add_team_model",
            "team_id": str(team.id),
            "team_name": team.name,
            "model_id": str(model.id),
            "model_name": model.name,
            "values": tm_in.model_dump(mode="json", exclude={"model_id"}),
        },
    )


async def _exec_add_team_model(
    args: dict[str, Any], ctx: BotPlatformToolContext
) -> str:
    team, model, tm_in = await _validate_add_team_model(args)
    tm = await TeamModel.create(
        team=team,
        model=model,
        daily_token_limit=tm_in.daily_token_limit,
        monthly_token_limit=tm_in.monthly_token_limit,
        daily_request_limit=tm_in.daily_request_limit,
        monthly_request_limit=tm_in.monthly_request_limit,
        is_enabled=tm_in.is_enabled,
        priority=tm_in.priority,
    )
    await AuditLogService.log(
        user=ctx.user,
        action="add_team_model",
        resource_type="team_model",
        resource_id=tm.id,
        resource_name=f"{team.name} - {model.name}",
        operation="create",
        status="success",
        request=None,
        changes=AuditLogService.build_changes(
            {}, AuditLogService.snapshot(tm, "team_model")
        ),
        metadata={
            "team_id": str(team.id),
            "model_id": str(model.id),
            "source": "colsland_bot",
        },
    )
    data = _serialize_team_model(tm)
    data["success"] = True
    return json.dumps(data, ensure_ascii=False)


def _update_team_model_schema(_user: Any) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "admin_update_team_model",
            "description": "Update team model authorization quotas, priority, or enabled flag (superuser only). Requires explicit user approval.",
            "parameters": {
                "type": "object",
                "properties": {
                    "team_id": {"type": "string"},
                    "model_id": {"type": "string"},
                    "daily_token_limit": {"type": ["integer", "null"]},
                    "monthly_token_limit": {"type": ["integer", "null"]},
                    "daily_request_limit": {"type": ["integer", "null"]},
                    "monthly_request_limit": {"type": ["integer", "null"]},
                    "is_enabled": {"type": "boolean"},
                    "priority": {"type": "integer"},
                },
                "required": ["team_id", "model_id"],
                "additionalProperties": False,
            },
        },
    }


async def _load_team_model_or_404(args: dict[str, Any]) -> TeamModel:
    team_id = _parse_uuid(args.get("team_id"), field_name="team_id")
    model_id = _parse_uuid(args.get("model_id"), field_name="model_id")
    tm = (
        await TeamModel.filter(team_id=team_id, model_id=model_id)
        .prefetch_related("model")
        .first()
    )
    if tm is None:
        raise BusinessError(
            code=ResponseCode.TEAM_MODEL_NOT_FOUND,
            msg_key="team_model_not_found",
            status_code=404,
        )
    return tm


def _validate_team_model_update(args: dict[str, Any]) -> dict[str, Any]:
    payload: dict[str, Any] = {}
    for field in (*_TEAM_MODEL_QUOTA_FIELDS, "is_enabled", "priority"):
        if field in args:
            payload[field] = args[field]
    tm_in = TeamModelUpdate(**payload)
    return tm_in.model_dump(exclude_unset=True)


async def _prepare_update_team_model_approval(
    args: dict[str, Any], _ctx: BotPlatformToolContext
) -> BotPlatformApprovalPlan:
    tm = await _load_team_model_or_404(args)
    updates = _validate_team_model_update(args)
    return BotPlatformApprovalPlan(
        team_id=tm.team_id,
        preview={
            "action": "update_team_model",
            "team_id": str(tm.team_id),
            "model_id": str(tm.model_id),
            "model_name": tm.model.name,
            "updates": updates,
        },
    )


async def _prepare_remove_team_model_approval(
    args: dict[str, Any], _ctx: BotPlatformToolContext
) -> BotPlatformApprovalPlan:
    tm = await _load_team_model_or_404(args)
    return BotPlatformApprovalPlan(
        team_id=tm.team_id,
        preview={
            "action": "remove_team_model",
            "team_id": str(tm.team_id),
            "model_id": str(tm.model_id),
            "model_name": tm.model.name,
        },
    )


async def _exec_update_team_model(
    args: dict[str, Any], ctx: BotPlatformToolContext
) -> str:
    tm = await _load_team_model_or_404(args)
    updates = _validate_team_model_update(args)
    audit_before = AuditLogService.snapshot(tm, "team_model")
    changed: list[str] = []
    for field, value in updates.items():
        setattr(tm, field, value)
        changed.append(field)
    if changed:
        await tm.save()
        await AuditLogService.log(
            user=ctx.user,
            action="update_team_model",
            resource_type="team_model",
            resource_id=tm.id,
            resource_name=f"{tm.team_id} - {tm.model.name}",
            operation="update",
            status="success",
            request=None,
            changes=AuditLogService.build_changes(
                audit_before, AuditLogService.snapshot(tm, "team_model")
            ),
            metadata={"changed": changed, "source": "colsland_bot"},
        )
    data = _serialize_team_model(tm)
    data["success"] = True
    data["changed"] = changed
    return json.dumps(data, ensure_ascii=False)


def _remove_team_model_schema(_user: Any) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "admin_remove_team_model",
            "description": "Revoke a model authorization from a team (superuser only). Requires explicit user approval.",
            "parameters": {
                "type": "object",
                "properties": {
                    "team_id": {"type": "string"},
                    "model_id": {"type": "string"},
                },
                "required": ["team_id", "model_id"],
                "additionalProperties": False,
            },
        },
    }


async def _exec_remove_team_model(
    args: dict[str, Any], ctx: BotPlatformToolContext
) -> str:
    tm = await _load_team_model_or_404(args)
    audit_before = AuditLogService.snapshot(tm, "team_model")
    payload = {
        "success": True,
        "team_id": str(tm.team_id),
        "model_id": str(tm.model_id),
        "model_name": tm.model.name,
    }
    await AuditLogService.log(
        user=ctx.user,
        action="remove_team_model",
        resource_type="team_model",
        resource_id=tm.id,
        resource_name=f"{tm.team_id} - {tm.model.name}",
        operation="delete",
        status="success",
        request=None,
        changes=AuditLogService.build_changes(audit_before, {}),
        metadata={"source": "colsland_bot"},
    )
    await tm.delete()
    return json.dumps(payload, ensure_ascii=False)


# ---------------------------------------------------------------------------
# 9-11. Users CRUD (requires approval; never accepts plaintext password)
# ---------------------------------------------------------------------------


def _create_user_schema(_user: Any) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "admin_create_user",
            "description": (
                "Create a new platform user (admin only). Generates a random initial password "
                "with force_password_change=true (never accepts plaintext passwords in chat). "
                "Requires explicit user approval."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "username": {"type": "string"},
                    "email": {"type": "string"},
                    "role_names": {"type": "array", "items": {"type": "string"}},
                    "is_active": {"type": "boolean"},
                },
                "required": ["username", "email"],
                "additionalProperties": False,
            },
        },
    }


async def _validate_create_user(args: dict[str, Any]) -> tuple[str, str, list[Role]]:
    username = str(args.get("username") or "").strip()
    email = str(args.get("email") or "").strip()
    if not username or not email:
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="validation_error",
            data={"detail": "username and email are required"},
        )
    email = _validate_email(email)
    if await User.filter(username=username).exists():
        raise BusinessError(
            code=ResponseCode.USERNAME_EXISTS, msg_key="user_with_username_exists"
        )
    if await User.filter(email=email).exists():
        raise BusinessError(
            code=ResponseCode.EMAIL_EXISTS, msg_key="user_with_email_exists"
        )
    role_names = (
        args.get("role_names") if isinstance(args.get("role_names"), list) else []
    )
    roles: list[Role] = []
    if role_names:
        roles = await Role.filter(
            name__in=[str(r) for r in role_names]
        ).prefetch_related("permissions")
    return username, email, roles


async def _prepare_create_user_approval(
    args: dict[str, Any], ctx: BotPlatformToolContext
) -> BotPlatformApprovalPlan:
    username, email, roles = await _validate_create_user(args)
    for role in roles:
        _reject_wildcard_for_non_superuser([p.code for p in role.permissions], ctx.user)
    return BotPlatformApprovalPlan(
        preview={
            "action": "create_user",
            "username": username,
            "email": email,
            "roles": [r.name for r in roles],
            "is_active": bool(args.get("is_active", True)),
        }
    )


async def _exec_create_user(args: dict[str, Any], ctx: BotPlatformToolContext) -> str:
    username, email, roles = await _validate_create_user(args)
    for role in roles:
        _reject_wildcard_for_non_superuser([p.code for p in role.permissions], ctx.user)
    default_lang = await SiteSetting.get_value("default_language", "en")
    random_pw = secrets.token_urlsafe(24)
    user = await User.create(
        username=username,
        email=email,
        hashed_password=security.get_password_hash(random_pw),
        is_active=bool(args.get("is_active", True)),
        approval_status="approved",
        force_password_change=True,
        locale=default_lang,
    )
    for role in roles:
        await user.roles.add(role)
    await AuditLogService.log(
        user=ctx.user,
        action="create_user",
        resource_type="user",
        resource_id=user.id,
        resource_name=user.username,
        operation="create",
        status="success",
        request=None,
        changes=AuditLogService.build_changes(
            {}, AuditLogService.snapshot(user, "user")
        ),
        metadata={"roles": [r.name for r in roles], "source": "colsland_bot"},
    )
    return json.dumps(
        {
            "success": True,
            "id": str(user.id),
            "user_id": str(user.id),
            "username": user.username,
            "email": user.email,
            "is_active": bool(user.is_active),
            "force_password_change": True,
            "roles": [r.name for r in roles],
            "next_action_hint": "Use password reset in the Admin UI or email flow so the user can set their own password.",
        },
        ensure_ascii=False,
    )


def _update_user_schema(_user: Any) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "admin_update_user",
            "description": "Update user profile (username/email) or replace role assignments (admin only). Requires explicit user approval.",
            "parameters": {
                "type": "object",
                "properties": {
                    "user_id": {"type": "string"},
                    "username": {"type": "string"},
                    "email": {"type": "string"},
                    "role_names": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["user_id"],
                "additionalProperties": False,
            },
        },
    }


async def _prepare_update_user_approval(
    args: dict[str, Any], ctx: BotPlatformToolContext
) -> BotPlatformApprovalPlan:
    target, updates, roles = await _validate_update_user(args, ctx)
    preview: dict[str, Any] = {
        "action": "update_user",
        "user_id": str(target.id),
        "username": target.username,
        "updates": updates,
    }
    if roles is not None:
        preview["roles"] = [r.name for r in roles]
    return BotPlatformApprovalPlan(preview=preview)


async def _validate_update_user(
    args: dict[str, Any], ctx: BotPlatformToolContext
) -> tuple[User, dict[str, str], list[Role] | None]:
    user_id = _parse_uuid(args.get("user_id"), field_name="user_id")
    target = await User.get_or_none(id=user_id)
    if target is None:
        raise BusinessError(
            code=ResponseCode.USER_NOT_FOUND,
            msg_key="user_with_id_not_exists",
            status_code=404,
        )
    updates: dict[str, str] = {}
    if "username" in args and args["username"] is not None:
        new_username = str(args["username"]).strip()
        if not new_username:
            raise BusinessError(
                code=ResponseCode.VALIDATION_ERROR,
                msg_key="validation_error",
                data={"field": "username"},
            )
        if await User.filter(username=new_username).exclude(id=target.id).exists():
            raise BusinessError(
                code=ResponseCode.USERNAME_EXISTS, msg_key="user_with_username_exists"
            )
        updates["username"] = new_username
    if "email" in args and args["email"] is not None:
        new_email = str(args["email"]).strip()
        if not new_email:
            raise BusinessError(
                code=ResponseCode.VALIDATION_ERROR,
                msg_key="validation_error",
                data={"field": "email"},
            )
        new_email = _validate_email(new_email)
        if await User.filter(email=new_email).exclude(id=target.id).exists():
            raise BusinessError(
                code=ResponseCode.EMAIL_EXISTS, msg_key="user_with_email_exists"
            )
        updates["email"] = new_email
    roles: list[Role] | None = None
    if "role_names" in args and isinstance(args["role_names"], list):
        roles = await Role.filter(
            name__in=[str(r) for r in args["role_names"]]
        ).prefetch_related("permissions")
        for role in roles:
            _reject_wildcard_for_non_superuser(
                [p.code for p in role.permissions], ctx.user
            )
        has_team_manage_permission = any(
            permission.code in {"team:manage", "*"}
            for role in roles
            for permission in role.permissions
        )
        is_team_administrator = await TeamMember.filter(
            user=target,
            role__in=["owner", "admin"],
        ).exists()
        if is_team_administrator and not has_team_manage_permission:
            raise BusinessError(
                code=ResponseCode.PERMISSION_DENIED,
                msg_key="operation_not_permitted",
                status_code=403,
                permission="team:manage",
            )
    return target, updates, roles


async def _exec_update_user(args: dict[str, Any], ctx: BotPlatformToolContext) -> str:
    target, updates, roles = await _validate_update_user(args, ctx)
    audit_before = AuditLogService.snapshot(target, "user")
    roles_before: list[str] | None = None
    if roles is not None:
        roles_before = sorted(r.name for r in await target.roles.all())
    changed = list(updates.keys())
    role_names_out: list[str] | None = None
    async with in_transaction() as connection:
        for field, val in updates.items():
            setattr(target, field, val)
        if changed:
            await target.save(using_db=connection)
        if roles is not None:
            await target.roles.clear(using_db=connection)
            if roles:
                await target.roles.add(*roles, using_db=connection)
            role_names_out = [r.name for r in roles]
            changed.append("roles")

    await target.fetch_related("roles")
    changes = AuditLogService.build_changes(
        audit_before, AuditLogService.snapshot(target, "user")
    )
    if roles_before is not None:
        roles_after = sorted({r.name for r in target.roles})
        if roles_before != roles_after:
            changes = changes or {"before": {}, "after": {}}
            changes["before"]["roles"] = roles_before
            changes["after"]["roles"] = roles_after
    await AuditLogService.log(
        user=ctx.user,
        action="update_user",
        resource_type="user",
        resource_id=target.id,
        resource_name=target.username,
        operation="update",
        status="success",
        request=None,
        changes=changes,
        metadata={"changed": changed, "source": "colsland_bot"},
    )
    return json.dumps(
        {
            "success": True,
            "user_id": str(target.id),
            "username": target.username,
            "email": target.email,
            "roles": role_names_out
            if role_names_out is not None
            else [r.name for r in target.roles],
            "changed": changed,
        },
        ensure_ascii=False,
    )


def _delete_user_schema(_user: Any) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "admin_delete_user",
            "description": "Permanently delete a non-superuser account (cannot delete yourself). Requires explicit user approval.",
            "parameters": {
                "type": "object",
                "properties": {"user_id": {"type": "string"}},
                "required": ["user_id"],
                "additionalProperties": False,
            },
        },
    }


async def _load_deletable_user(
    args: dict[str, Any], ctx: BotPlatformToolContext
) -> User:
    user_id = _parse_uuid(args.get("user_id"), field_name="user_id")
    if user_id == ctx.user.id:
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="validation_error",
            data={"detail": "cannot delete your own account"},
        )
    target = await User.get_or_none(id=user_id)
    if target is None:
        raise BusinessError(
            code=ResponseCode.USER_NOT_FOUND,
            msg_key="user_with_id_not_exists",
            status_code=404,
        )
    if target.is_superuser:
        raise BusinessError(
            code=ResponseCode.CANNOT_DELETE_SUPERUSER,
            msg_key="cannot_delete_superuser",
        )
    return target


async def _prepare_delete_user_approval(
    args: dict[str, Any], ctx: BotPlatformToolContext
) -> BotPlatformApprovalPlan:
    target = await _load_deletable_user(args, ctx)
    return BotPlatformApprovalPlan(
        preview={
            "action": "delete_user",
            "user_id": str(target.id),
            "username": target.username,
            "email": target.email,
        }
    )


async def _exec_delete_user(args: dict[str, Any], ctx: BotPlatformToolContext) -> str:
    target = await _load_deletable_user(args, ctx)
    audit_before = AuditLogService.snapshot(target, "user")
    payload = {"success": True, "user_id": str(target.id), "username": target.username}
    await AuditLogService.log(
        user=ctx.user,
        action="delete_user",
        resource_type="user",
        resource_id=target.id,
        resource_name=target.username,
        operation="delete",
        status="success",
        request=None,
        changes=AuditLogService.build_changes(audit_before, {}),
        metadata={"source": "colsland_bot"},
    )
    from app.services.colsland_bot import delete_user_colsland_bot

    await delete_user_colsland_bot(target.id)
    await target.delete()
    return json.dumps(payload, ensure_ascii=False)


# ---------------------------------------------------------------------------
# 12-14. Roles CRUD (requires approval; blocks system roles & wildcard *)
# ---------------------------------------------------------------------------


def _create_role_schema(_user: Any) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "admin_create_role",
            "description": "Create a custom platform role with permission codes (admin only). Requires explicit user approval.",
            "parameters": {
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "description": {"type": "string"},
                    "permissions": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["name"],
                "additionalProperties": False,
            },
        },
    }


async def _prepare_create_role_approval(
    args: dict[str, Any], ctx: BotPlatformToolContext
) -> BotPlatformApprovalPlan:
    name = str(args.get("name") or "").strip()
    if not name:
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="validation_error",
            data={"field": "name"},
        )
    if await Role.filter(name=name).exists():
        raise BusinessError(
            code=ResponseCode.ROLE_NAME_EXISTS, msg_key="role_with_name_exists"
        )
    perms = [str(p) for p in (args.get("permissions") or [])]
    _reject_wildcard_for_non_superuser(perms, ctx.user)
    return BotPlatformApprovalPlan(
        preview={
            "action": "create_role",
            "name": name,
            "description": args.get("description"),
            "permissions": perms,
        }
    )


async def _exec_create_role(args: dict[str, Any], ctx: BotPlatformToolContext) -> str:
    name = str(args.get("name") or "").strip()
    if not name:
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="validation_error",
            data={"field": "name"},
        )
    if await Role.filter(name=name).exists():
        raise BusinessError(
            code=ResponseCode.ROLE_NAME_EXISTS, msg_key="role_with_name_exists"
        )
    perms = [str(p) for p in (args.get("permissions") or [])]
    _reject_wildcard_for_non_superuser(perms, ctx.user)
    role = await Role.create(
        name=name,
        description=args.get("description"),
        is_system_role=False,
    )
    if perms:
        found = await Permission.filter(code__in=perms)
        for perm in found:
            await role.permissions.add(perm)
    await role.fetch_related("permissions")
    await AuditLogService.log(
        user=ctx.user,
        action="create_role",
        resource_type="role",
        resource_id=role.id,
        resource_name=role.name,
        operation="create",
        status="success",
        request=None,
        metadata={"permissions": perms, "source": "colsland_bot"},
    )
    data = _serialize_role(role)
    data["success"] = True
    return json.dumps(data, ensure_ascii=False)


def _update_role_schema(_user: Any) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "admin_update_role",
            "description": "Update a custom role's name, description, or replace its permissions (blocks system roles). Requires explicit user approval.",
            "parameters": {
                "type": "object",
                "properties": {
                    "role_id": {"type": "string"},
                    "name": {"type": "string"},
                    "description": {"type": ["string", "null"]},
                    "permissions": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["role_id"],
                "additionalProperties": False,
            },
        },
    }


async def _load_editable_role(args: dict[str, Any]) -> Role:
    role_id = _parse_uuid(args.get("role_id"), field_name="role_id")
    role = await Role.get_or_none(id=role_id)
    if role is None:
        raise BusinessError(
            code=ResponseCode.ROLE_NOT_FOUND, msg_key="role_not_found", status_code=404
        )
    if role.is_system_role:
        raise BusinessError(
            code=ResponseCode.CANNOT_MODIFY_SYSTEM_ROLE,
            msg_key="cannot_modify_system_role",
        )
    return role


async def _prepare_update_role_approval(
    args: dict[str, Any], ctx: BotPlatformToolContext
) -> BotPlatformApprovalPlan:
    role = await _load_editable_role(args)
    if isinstance(args.get("permissions"), list):
        _reject_wildcard_for_non_superuser(
            [str(p) for p in args["permissions"]], ctx.user
        )
    return BotPlatformApprovalPlan(
        preview={
            "action": "update_role",
            "role_id": str(role.id),
            "name": role.name,
            "updates": {k: v for k, v in args.items() if k != "role_id"},
        }
    )


async def _exec_update_role(args: dict[str, Any], ctx: BotPlatformToolContext) -> str:
    role = await _load_editable_role(args)
    changed: list[str] = []
    if "name" in args and args["name"] is not None:
        new_name = str(args["name"]).strip()
        if new_name and new_name != role.name:
            if await Role.filter(name=new_name).exists():
                raise BusinessError(
                    code=ResponseCode.ROLE_NAME_EXISTS, msg_key="role_with_name_exists"
                )
            role.name = new_name
            changed.append("name")
    if "description" in args:
        role.description = args["description"]
        changed.append("description")

    resolved_perms: list[Permission] | None = None
    if "permissions" in args and isinstance(args["permissions"], list):
        perms = [str(p) for p in args["permissions"]]
        _reject_wildcard_for_non_superuser(perms, ctx.user)
        resolved_perms = []
        for perm_code in perms:
            perm = await Permission.filter(code=perm_code).first()
            if perm is None:
                raise BusinessError(
                    code=ResponseCode.PERMISSION_NOT_FOUND,
                    msg_key="permission_code_not_found",
                    perm_code=perm_code,
                )
            resolved_perms.append(perm)
        changed.append("permissions")

    async with in_transaction() as connection:
        if any(field in changed for field in ("name", "description")):
            await role.save(using_db=connection)
        if resolved_perms is not None:
            await role.permissions.clear(using_db=connection)
            if resolved_perms:
                await role.permissions.add(*resolved_perms, using_db=connection)

    await role.fetch_related("permissions")
    await AuditLogService.log(
        user=ctx.user,
        action="update_role",
        resource_type="role",
        resource_id=role.id,
        resource_name=role.name,
        operation="update",
        status="success",
        request=None,
        metadata={"changed": changed, "source": "colsland_bot"},
    )
    data = _serialize_role(role)
    data["success"] = True
    data["changed"] = changed
    return json.dumps(data, ensure_ascii=False)


def _delete_role_schema(_user: Any) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "admin_delete_role",
            "description": "Permanently delete an unused custom role (blocks system roles and roles in use). Requires explicit user approval.",
            "parameters": {
                "type": "object",
                "properties": {"role_id": {"type": "string"}},
                "required": ["role_id"],
                "additionalProperties": False,
            },
        },
    }


async def _load_deletable_role(args: dict[str, Any]) -> Role:
    role_id = _parse_uuid(args.get("role_id"), field_name="role_id")
    role = await Role.get_or_none(id=role_id)
    if role is None:
        raise BusinessError(
            code=ResponseCode.ROLE_NOT_FOUND, msg_key="role_not_found", status_code=404
        )
    if role.is_system_role:
        raise BusinessError(
            code=ResponseCode.CANNOT_DELETE_SYSTEM_ROLE,
            msg_key="cannot_delete_system_role",
        )
    in_use = await User.filter(roles=role).count()
    if in_use > 0:
        raise BusinessError(
            code=ResponseCode.ROLE_IN_USE,
            msg_key="role_in_use",
            count=in_use,
        )
    return role


async def _prepare_delete_role_approval(
    args: dict[str, Any], _ctx: BotPlatformToolContext
) -> BotPlatformApprovalPlan:
    role = await _load_deletable_role(args)
    return BotPlatformApprovalPlan(
        preview={
            "action": "delete_role",
            "role_id": str(role.id),
            "name": role.name,
        }
    )


async def _exec_delete_role(args: dict[str, Any], ctx: BotPlatformToolContext) -> str:
    role = await _load_deletable_role(args)
    payload = {"success": True, "role_id": str(role.id), "name": role.name}
    await AuditLogService.log(
        user=ctx.user,
        action="delete_role",
        resource_type="role",
        resource_id=role.id,
        resource_name=role.name,
        operation="delete",
        status="success",
        request=None,
        metadata={"source": "colsland_bot"},
    )
    await role.delete()
    return json.dumps(payload, ensure_ascii=False)


# ---------------------------------------------------------------------------
# Register High-Priority Admin CRUD tools (14 total)
# ---------------------------------------------------------------------------

for _spec in (
    BotPlatformToolSpec(
        name="admin_create_model",
        group=GROUP_ADMIN,
        display_name_key="tool_admin_create_model",
        build_schema=_create_model_schema,
        execute=_exec_create_model,
        required_permission="admin:model:create",
        requires_approval=True,
        prepare_approval=_prepare_create_model_approval,
    ),
    BotPlatformToolSpec(
        name="admin_update_model",
        group=GROUP_ADMIN,
        display_name_key="tool_admin_update_model",
        build_schema=_update_model_schema,
        execute=_exec_update_model,
        required_permission="admin:model:update",
        requires_approval=True,
        prepare_approval=_prepare_update_model_approval,
    ),
    BotPlatformToolSpec(
        name="admin_delete_model",
        group=GROUP_ADMIN,
        display_name_key="tool_admin_delete_model",
        build_schema=_delete_model_schema,
        execute=_exec_delete_model,
        required_permission="admin:model:delete",
        requires_approval=True,
        prepare_approval=_prepare_delete_model_approval,
    ),
    BotPlatformToolSpec(
        name="admin_set_default_model",
        group=GROUP_ADMIN,
        display_name_key="tool_admin_set_default_model",
        build_schema=_set_default_model_schema,
        execute=_exec_set_default_model,
        required_permission="admin:model:update",
        requires_approval=True,
        prepare_approval=_prepare_set_default_model_approval,
    ),
    BotPlatformToolSpec(
        name="admin_test_model",
        group=GROUP_ADMIN,
        display_name_key="tool_admin_test_model",
        build_schema=_test_model_schema,
        execute=_exec_test_model,
        required_permission="admin:model:update",
        clearable_after_idle=True,
    ),
    BotPlatformToolSpec(
        name="admin_add_team_model",
        group=GROUP_ADMIN,
        display_name_key="tool_admin_add_team_model",
        build_schema=_add_team_model_schema,
        execute=_exec_add_team_model,
        is_available=_is_superuser_only,
        requires_approval=True,
        prepare_approval=_prepare_add_team_model_approval,
    ),
    BotPlatformToolSpec(
        name="admin_update_team_model",
        group=GROUP_ADMIN,
        display_name_key="tool_admin_update_team_model",
        build_schema=_update_team_model_schema,
        execute=_exec_update_team_model,
        is_available=_is_superuser_only,
        requires_approval=True,
        prepare_approval=_prepare_update_team_model_approval,
    ),
    BotPlatformToolSpec(
        name="admin_remove_team_model",
        group=GROUP_ADMIN,
        display_name_key="tool_admin_remove_team_model",
        build_schema=_remove_team_model_schema,
        execute=_exec_remove_team_model,
        is_available=_is_superuser_only,
        requires_approval=True,
        prepare_approval=_prepare_remove_team_model_approval,
    ),
    BotPlatformToolSpec(
        name="admin_create_user",
        group=GROUP_ADMIN,
        display_name_key="tool_admin_create_user",
        build_schema=_create_user_schema,
        execute=_exec_create_user,
        required_permission="admin:user:create",
        requires_approval=True,
        prepare_approval=_prepare_create_user_approval,
    ),
    BotPlatformToolSpec(
        name="admin_update_user",
        group=GROUP_ADMIN,
        display_name_key="tool_admin_update_user",
        build_schema=_update_user_schema,
        execute=_exec_update_user,
        required_permission="admin:user:update",
        requires_approval=True,
        prepare_approval=_prepare_update_user_approval,
    ),
    BotPlatformToolSpec(
        name="admin_delete_user",
        group=GROUP_ADMIN,
        display_name_key="tool_admin_delete_user",
        build_schema=_delete_user_schema,
        execute=_exec_delete_user,
        required_permission="admin:user:delete",
        requires_approval=True,
        prepare_approval=_prepare_delete_user_approval,
    ),
    BotPlatformToolSpec(
        name="admin_create_role",
        group=GROUP_ADMIN,
        display_name_key="tool_admin_create_role",
        build_schema=_create_role_schema,
        execute=_exec_create_role,
        required_permission="admin:role:create",
        requires_approval=True,
        prepare_approval=_prepare_create_role_approval,
    ),
    BotPlatformToolSpec(
        name="admin_update_role",
        group=GROUP_ADMIN,
        display_name_key="tool_admin_update_role",
        build_schema=_update_role_schema,
        execute=_exec_update_role,
        required_permission="admin:role:update",
        requires_approval=True,
        prepare_approval=_prepare_update_role_approval,
    ),
    BotPlatformToolSpec(
        name="admin_delete_role",
        group=GROUP_ADMIN,
        display_name_key="tool_admin_delete_role",
        build_schema=_delete_role_schema,
        execute=_exec_delete_role,
        required_permission="admin:role:delete",
        requires_approval=True,
        prepare_approval=_prepare_delete_role_approval,
    ),
):
    register_bot_platform_tool(_spec)
