"""Operational, asset, todo, and URL-KB tools for Colsland Bot.

Covers 9 genuinely useful medium/low-priority tools:
- Admin Observability (4): admin_get_observability_summary, admin_list_observability_runs, admin_list_alerts, admin_acknowledge_alert
- Colsland Assets & Todos (4): colsland_move_project_asset, colsland_delete_project_asset, colsland_list_todo_assignees, colsland_get_todo
- KnowledgeBase URL Ingestion (1): platform_add_kb_url_document

Note: WorkflowVersionManager (app/services/workflow/versioning.py) is currently
in-memory only, so workflow version tools are intentionally omitted until
versions are persisted in the database across API and Celery processes.
"""

from __future__ import annotations

import json
from datetime import date, datetime
from typing import Any
from uuid import UUID

from tortoise.expressions import Q

from app.api.v1.colsland.access import check_project_access
from app.api.v1.colsland.endpoints import assets as colsland_assets_api
from app.api.v1.colsland.endpoints import todos as colsland_todos_api
from app.api.v1.endpoints import knowledge_bases as kb_api
from app.models.colsland import ProjectAsset
from app.models.knowledge_base import DocumentType
from app.models.observability import ObservabilityAlertEvent
from app.schemas.colsland import ProjectAssetMove
from app.schemas.knowledge_base import DocumentCreate
from app.schemas.response import BusinessError, ResponseCode
from app.services import observability_v2 as obs_service
from app.services.audit_log import AuditLogService
from app.services.colsland_bot_platform_tools import (
    BotPlatformApprovalPlan,
    BotPlatformToolContext,
    BotPlatformToolSpec,
    register_bot_platform_tool,
)

GROUP_ADMIN = "Admin"
GROUP_COLSLAND = "Colsland"
GROUP_KB = "KnowledgeBase"

_VALID_OBS_PERIODS = {"15m", "1h", "24h", "7d"}
_VALID_OBS_SOURCES = {"all", "agent", "workflow"}
_VALID_ALERT_STATUSES = {"active", "resolved", "all"}


def _parse_uuid(raw: Any, *, field_name: str) -> UUID:
    try:
        return UUID(str(raw).strip())
    except (ValueError, TypeError, AttributeError) as exc:
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="validation_error",
            data={"field": field_name, "detail": "must be a valid UUID"},
        ) from exc


def _parse_optional_uuid(raw: Any, *, field_name: str) -> UUID | None:
    if raw is None or raw == "":
        return None
    return _parse_uuid(raw, field_name=field_name)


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


def _round_floats(value: Any, ndigits: int = 4) -> Any:
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, float):
        return round(value, ndigits)
    if isinstance(value, dict):
        return {k: _round_floats(v, ndigits) for k, v in value.items()}
    if isinstance(value, list):
        return [_round_floats(v, ndigits) for v in value]
    return value


def _resp_dict(data: Any) -> dict[str, Any]:
    if hasattr(data, "model_dump"):
        return data.model_dump()
    return dict(data) if isinstance(data, dict) else {}


# ---------------------------------------------------------------------------
# 1-4. Admin Observability
# ---------------------------------------------------------------------------


def _obs_summary_schema(_user: Any) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "admin_get_observability_summary",
            "description": "Get platform observability summary (run counts, error rates, latency) for a time window (admin).",
            "parameters": {
                "type": "object",
                "properties": {
                    "period": {
                        "type": "string",
                        "enum": sorted(_VALID_OBS_PERIODS),
                        "description": "Window: 15m, 1h (default), 24h, or 7d.",
                    },
                    "team_id": {
                        "type": "string",
                        "description": "Optional team UUID filter.",
                    },
                    "include_trend": {
                        "type": "boolean",
                        "description": "Include time-bucketed trend array (default false to keep output compact).",
                    },
                },
                "additionalProperties": False,
            },
        },
    }


async def _exec_obs_summary(args: dict[str, Any], _ctx: BotPlatformToolContext) -> str:
    period = _clean_optional_str(args.get("period")) or "1h"
    if period not in _VALID_OBS_PERIODS:
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="validation_error",
            data={"field": "period", "allowed": sorted(_VALID_OBS_PERIODS)},
        )
    team_id = _clean_optional_str(args.get("team_id"))
    include_trend = bool(args.get("include_trend", False))
    data = dict(await obs_service.summary(period, team_id, None, None))
    if not include_trend:
        trend = data.pop("trend", None)
        if isinstance(trend, list):
            data["trend_bucket_count"] = len(trend)
    return json.dumps(_round_floats(data), ensure_ascii=False, default=str)


def _obs_runs_schema(_user: Any) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "admin_list_observability_runs",
            "description": "List recent Agent/Workflow runs from observability store with cursor pagination (admin).",
            "parameters": {
                "type": "object",
                "properties": {
                    "period": {
                        "type": "string",
                        "enum": sorted(_VALID_OBS_PERIODS),
                        "description": "Window: 15m, 1h (default), 24h, or 7d.",
                    },
                    "source": {
                        "type": "string",
                        "enum": sorted(_VALID_OBS_SOURCES),
                        "description": "Source: all (default), agent, or workflow.",
                    },
                    "status": {
                        "type": "string",
                        "description": "Optional run status filter (e.g. failed, completed).",
                    },
                    "team_id": {
                        "type": "string",
                        "description": "Optional team UUID filter.",
                    },
                    "cursor": {
                        "type": "string",
                        "description": "Opaque cursor from previous response.",
                    },
                    "limit": {
                        "type": "integer",
                        "description": "Max runs (1-50, default 20).",
                    },
                },
                "additionalProperties": False,
            },
        },
    }


async def _exec_obs_runs(args: dict[str, Any], _ctx: BotPlatformToolContext) -> str:
    period = _clean_optional_str(args.get("period")) or "1h"
    if period not in _VALID_OBS_PERIODS:
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="validation_error",
            data={"field": "period", "allowed": sorted(_VALID_OBS_PERIODS)},
        )
    source = _clean_optional_str(args.get("source")) or "all"
    if source not in _VALID_OBS_SOURCES:
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="validation_error",
            data={"field": "source", "allowed": sorted(_VALID_OBS_SOURCES)},
        )
    limit = _clamp_int(args.get("limit"), default=20, minimum=1, maximum=50)
    data = await obs_service.list_runs(
        period=period,
        start_time=None,
        end_time=None,
        team_id=_clean_optional_str(args.get("team_id")),
        source=source,
        status=_clean_optional_str(args.get("status")),
        error_category=None,
        run_id=None,
        cursor=_clean_optional_str(args.get("cursor")),
        limit=limit,
    )
    return json.dumps(_round_floats(data), ensure_ascii=False, default=str)


def _list_alerts_schema(_user: Any) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "admin_list_alerts",
            "description": "List platform observability alert events with cursor pagination (admin).",
            "parameters": {
                "type": "object",
                "properties": {
                    "status": {
                        "type": "string",
                        "enum": sorted(_VALID_ALERT_STATUSES),
                        "description": "active (default), resolved, or all.",
                    },
                    "cursor": {
                        "type": "string",
                        "description": "Opaque cursor from previous response.",
                    },
                    "limit": {
                        "type": "integer",
                        "description": "Max alerts (1-50, default 20).",
                    },
                },
                "additionalProperties": False,
            },
        },
    }


async def _exec_list_alerts(args: dict[str, Any], _ctx: BotPlatformToolContext) -> str:
    status = _clean_optional_str(args.get("status")) or "active"
    if status not in _VALID_ALERT_STATUSES:
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="validation_error",
            data={"field": "status", "allowed": sorted(_VALID_ALERT_STATUSES)},
        )
    limit = _clamp_int(args.get("limit"), default=20, minimum=1, maximum=50)
    data = dict(
        await obs_service.list_alerts(
            status, _clean_optional_str(args.get("cursor")), limit
        )
    )
    data["filters_applied"] = {"status": status}
    return json.dumps(_round_floats(data), ensure_ascii=False, default=str)


def _ack_alert_schema(_user: Any) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "admin_acknowledge_alert",
            "description": "Acknowledge an active observability alert. Requires explicit user approval.",
            "parameters": {
                "type": "object",
                "properties": {
                    "alert_id": {
                        "type": "string",
                        "description": "UUID of the active alert event.",
                    },
                },
                "required": ["alert_id"],
                "additionalProperties": False,
            },
        },
    }


async def _prepare_ack_alert_approval(
    args: dict[str, Any], _ctx: BotPlatformToolContext
) -> BotPlatformApprovalPlan:
    alert_id = _parse_uuid(args.get("alert_id"), field_name="alert_id")
    row = await ObservabilityAlertEvent.filter(id=alert_id, status="active").first()
    if row is None:
        raise BusinessError(
            code=ResponseCode.NOT_FOUND,
            msg_key="active_alert_not_found",
            status_code=404,
        )
    return BotPlatformApprovalPlan(
        preview={
            "alert_id": str(row.id),
            "rule_id": row.rule_id,
            "status": row.status,
            "severity": row.severity,
            "title": row.title,
            "detail": row.detail,
        }
    )


async def _exec_ack_alert(args: dict[str, Any], ctx: BotPlatformToolContext) -> str:
    alert_id = _parse_uuid(args.get("alert_id"), field_name="alert_id")
    event = await obs_service.acknowledge_alert(alert_id, str(ctx.user.id))
    if event is None:
        raise BusinessError(
            code=ResponseCode.NOT_FOUND,
            msg_key="active_alert_not_found",
            status_code=404,
        )
    await AuditLogService.log(
        user=ctx.user,
        action="acknowledge_alert",
        resource_type="observability_alert",
        resource_id=alert_id,
        resource_name=str(alert_id),
        operation="update",
        status="success",
        request=None,
        metadata={"source": "colsland_bot"},
    )
    return json.dumps(event, ensure_ascii=False, default=str)


# ---------------------------------------------------------------------------
# 5-8. Colsland Project Assets & Todo Details
# ---------------------------------------------------------------------------


def _move_project_asset_schema(_user: Any) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "colsland_move_project_asset",
            "description": "Move a Colsland project asset to another folder (or root when folder_id is null).",
            "parameters": {
                "type": "object",
                "properties": {
                    "project_id": {"type": "string", "description": "Project UUID."},
                    "asset_id": {
                        "type": "string",
                        "description": "Project asset link UUID.",
                    },
                    "folder_id": {
                        "type": ["string", "null"],
                        "description": "Target folder UUID, or null for root.",
                    },
                },
                "required": ["project_id", "asset_id", "folder_id"],
                "additionalProperties": False,
            },
        },
    }


async def _exec_move_project_asset(
    args: dict[str, Any], ctx: BotPlatformToolContext
) -> str:
    project_id = _parse_uuid(args.get("project_id"), field_name="project_id")
    asset_id = _parse_uuid(args.get("asset_id"), field_name="asset_id")
    folder_id = _parse_optional_uuid(args.get("folder_id"), field_name="folder_id")
    resp = await colsland_assets_api.move_asset(
        request=None,  # type: ignore[arg-type]
        project_id=project_id,
        asset_id=asset_id,
        asset_in=ProjectAssetMove(folder_id=folder_id),
        current_user=ctx.user,
    )
    return json.dumps(_resp_dict(resp["data"]), ensure_ascii=False, default=str)


def _delete_project_asset_schema(_user: Any) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "colsland_delete_project_asset",
            "description": "Soft-delete (move to trash) a Colsland project asset. Requires explicit user approval.",
            "parameters": {
                "type": "object",
                "properties": {
                    "project_id": {"type": "string", "description": "Project UUID."},
                    "asset_id": {
                        "type": "string",
                        "description": "Project asset link UUID or underlying asset UUID.",
                    },
                },
                "required": ["project_id", "asset_id"],
                "additionalProperties": False,
            },
        },
    }


async def _prepare_delete_project_asset_approval(
    args: dict[str, Any], ctx: BotPlatformToolContext
) -> BotPlatformApprovalPlan:
    project_id = _parse_uuid(args.get("project_id"), field_name="project_id")
    asset_id = _parse_uuid(args.get("asset_id"), field_name="asset_id")
    access = await check_project_access(project_id, ctx.user, write=True)
    link = (
        await ProjectAsset.filter(project_id=project_id, deleted_at__isnull=True)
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
    return BotPlatformApprovalPlan(
        team_id=access.project.team_id,
        preview={
            "project_id": str(project_id),
            "asset_id": str(link.asset_id),
            "filename": link.asset.display_filename if link.asset else None,
        },
    )


async def _exec_delete_project_asset(
    args: dict[str, Any], ctx: BotPlatformToolContext
) -> str:
    project_id = _parse_uuid(args.get("project_id"), field_name="project_id")
    asset_id = _parse_uuid(args.get("asset_id"), field_name="asset_id")
    resp = await colsland_assets_api.delete_asset(
        request=None,  # type: ignore[arg-type]
        project_id=project_id,
        asset_id=asset_id,
        current_user=ctx.user,
    )
    return json.dumps(
        {"success": True, **_resp_dict(resp["data"])},
        ensure_ascii=False,
        default=str,
    )


def _list_todo_assignees_schema(_user: Any) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "colsland_list_todo_assignees",
            "description": "List eligible assignee users for a personal todo (no project_id) or a project todo (with project_id).",
            "parameters": {
                "type": "object",
                "properties": {
                    "project_id": {
                        "type": "string",
                        "description": "Optional project UUID.",
                    },
                },
                "additionalProperties": False,
            },
        },
    }


async def _exec_list_todo_assignees(
    args: dict[str, Any], ctx: BotPlatformToolContext
) -> str:
    project_id = _parse_optional_uuid(args.get("project_id"), field_name="project_id")
    resp = await colsland_todos_api.list_assignee_candidates(
        project_id=project_id, current_user=ctx.user
    )
    items = [_resp_dict(item) for item in (resp["data"] or [])]
    return json.dumps(
        {"total": len(items), "items": items},
        ensure_ascii=False,
        default=str,
    )


def _get_todo_schema(_user: Any) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "colsland_get_todo",
            "description": "Get full details of a single Colsland todo item by ID.",
            "parameters": {
                "type": "object",
                "properties": {
                    "todo_id": {"type": "string", "description": "UUID of the todo."},
                },
                "required": ["todo_id"],
                "additionalProperties": False,
            },
        },
    }


async def _exec_get_todo(args: dict[str, Any], ctx: BotPlatformToolContext) -> str:
    todo_id = _parse_uuid(args.get("todo_id"), field_name="todo_id")
    resp = await colsland_todos_api.get_todo(todo_id=todo_id, current_user=ctx.user)
    return json.dumps(
        _round_floats(_resp_dict(resp["data"])), ensure_ascii=False, default=str
    )


# ---------------------------------------------------------------------------
# 12. KnowledgeBase URL document ingestion
# ---------------------------------------------------------------------------


def _add_kb_url_doc_schema(_user: Any) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "platform_add_kb_url_document",
            "description": "Add a URL-based document record to a knowledge base (SSRF-validated; use list_knowledge_bases to find kb_id).",
            "parameters": {
                "type": "object",
                "properties": {
                    "kb_id": {
                        "type": "string",
                        "description": "UUID of the knowledge base.",
                    },
                    "name": {
                        "type": "string",
                        "description": "Display name for the document.",
                    },
                    "source_url": {
                        "type": "string",
                        "description": "Public HTTP/HTTPS URL to add.",
                    },
                },
                "required": ["kb_id", "name", "source_url"],
                "additionalProperties": False,
            },
        },
    }


async def _exec_add_kb_url_doc(
    args: dict[str, Any], ctx: BotPlatformToolContext
) -> str:
    kb_id = _parse_uuid(args.get("kb_id"), field_name="kb_id")
    name = _clean_optional_str(args.get("name"))
    source_url = _clean_optional_str(args.get("source_url"))
    if not name or not source_url:
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="validation_error",
            data={"detail": "name and source_url are required"},
        )
    resp = await kb_api.add_url_document(
        kb_id=kb_id,
        doc_in=DocumentCreate(
            name=name, source_url=source_url, doc_type=DocumentType.URL.value
        ),
        request=None,  # type: ignore[arg-type]
        current_user=ctx.user,
    )
    return json.dumps(_resp_dict(resp["data"]), ensure_ascii=False, default=str)


# ---------------------------------------------------------------------------
# Registration (9 tools)
# ---------------------------------------------------------------------------

for _spec in (
    BotPlatformToolSpec(
        name="admin_get_observability_summary",
        group=GROUP_ADMIN,
        display_name_key="tool_admin_get_observability_summary",
        build_schema=_obs_summary_schema,
        execute=_exec_obs_summary,
        required_permission="admin:dashboard:access",
        clearable_after_idle=True,
    ),
    BotPlatformToolSpec(
        name="admin_list_observability_runs",
        group=GROUP_ADMIN,
        display_name_key="tool_admin_list_observability_runs",
        build_schema=_obs_runs_schema,
        execute=_exec_obs_runs,
        required_permission="admin:dashboard:access",
        clearable_after_idle=True,
    ),
    BotPlatformToolSpec(
        name="admin_list_alerts",
        group=GROUP_ADMIN,
        display_name_key="tool_admin_list_alerts",
        build_schema=_list_alerts_schema,
        execute=_exec_list_alerts,
        required_permission="admin:dashboard:access",
        clearable_after_idle=True,
    ),
    BotPlatformToolSpec(
        name="admin_acknowledge_alert",
        group=GROUP_ADMIN,
        display_name_key="tool_admin_acknowledge_alert",
        build_schema=_ack_alert_schema,
        execute=_exec_ack_alert,
        required_permission="admin:observability:manage",
        requires_approval=True,
        prepare_approval=_prepare_ack_alert_approval,
    ),
    BotPlatformToolSpec(
        name="colsland_move_project_asset",
        group=GROUP_COLSLAND,
        display_name_key="tool_colsland_move_project_asset",
        build_schema=_move_project_asset_schema,
        execute=_exec_move_project_asset,
        required_permission="project:update",
    ),
    BotPlatformToolSpec(
        name="colsland_delete_project_asset",
        group=GROUP_COLSLAND,
        display_name_key="tool_colsland_delete_project_asset",
        build_schema=_delete_project_asset_schema,
        execute=_exec_delete_project_asset,
        required_permission="project:update",
        requires_approval=True,
        prepare_approval=_prepare_delete_project_asset_approval,
    ),
    BotPlatformToolSpec(
        name="colsland_list_todo_assignees",
        group=GROUP_COLSLAND,
        display_name_key="tool_colsland_list_todo_assignees",
        build_schema=_list_todo_assignees_schema,
        execute=_exec_list_todo_assignees,
        clearable_after_idle=True,
    ),
    BotPlatformToolSpec(
        name="colsland_get_todo",
        group=GROUP_COLSLAND,
        display_name_key="tool_colsland_get_todo",
        build_schema=_get_todo_schema,
        execute=_exec_get_todo,
        clearable_after_idle=True,
    ),
    BotPlatformToolSpec(
        name="platform_add_kb_url_document",
        group=GROUP_KB,
        display_name_key="tool_platform_add_kb_url_document",
        build_schema=_add_kb_url_doc_schema,
        execute=_exec_add_kb_url_doc,
        required_permission="kb:update",
    ),
):
    register_bot_platform_tool(_spec)
