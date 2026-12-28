"""Operational, versioning, asset, todo, and URL-KB tools for Colsland Bot.

Covers 12 genuinely useful medium/low-priority tools:
- Admin Observability (4): admin_get_observability_summary, admin_list_observability_runs, admin_list_alerts, admin_acknowledge_alert
- Workflow Versions (3): platform_list_workflow_versions, platform_diff_workflow_versions, platform_rollback_workflow_version
- Colsland Assets & Todos (4): colsland_move_project_asset, colsland_delete_project_asset, colsland_list_todo_assignees, colsland_get_todo
- KnowledgeBase URL Ingestion (1): platform_add_kb_url_document
"""

from __future__ import annotations

import json
from typing import Any
from uuid import UUID

from tortoise.expressions import Q

from app.api.v1 import workflow_versions as wf_versions_api
from app.api.v1.colsland.access import check_project_access
from app.api.v1.colsland.endpoints import assets as colsland_assets_api
from app.api.v1.colsland.endpoints import todos as colsland_todos_api
from app.api.v1.endpoints import knowledge_bases as kb_api
from app.api.workflow_access import check_workflow_access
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
from app.services.workflow.versioning import VersionStatus, get_version_manager

GROUP_ADMIN = "Admin"
GROUP_APP_AUTHORING = "AppAuthoring"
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
                    "period": {"type": "string", "enum": sorted(_VALID_OBS_PERIODS), "description": "Window: 15m, 1h (default), 24h, or 7d."},
                    "team_id": {"type": "string", "description": "Optional team UUID filter."},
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
    data = await obs_service.summary(period, team_id, None, None)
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
                    "period": {"type": "string", "enum": sorted(_VALID_OBS_PERIODS), "description": "Window: 15m, 1h (default), 24h, or 7d."},
                    "source": {"type": "string", "enum": sorted(_VALID_OBS_SOURCES), "description": "Source: all (default), agent, or workflow."},
                    "status": {"type": "string", "description": "Optional run status filter (e.g. failed, completed)."},
                    "team_id": {"type": "string", "description": "Optional team UUID filter."},
                    "cursor": {"type": "string", "description": "Opaque cursor from previous response."},
                    "limit": {"type": "integer", "description": "Max runs (1-50, default 20)."},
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
                    "status": {"type": "string", "enum": sorted(_VALID_ALERT_STATUSES), "description": "active (default), resolved, or all."},
                    "cursor": {"type": "string", "description": "Opaque cursor from previous response."},
                    "limit": {"type": "integer", "description": "Max alerts (1-50, default 20)."},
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
    data = await obs_service.list_alerts(status, _clean_optional_str(args.get("cursor")), limit)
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
                    "alert_id": {"type": "string", "description": "UUID of the active alert event."},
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
# 5-7. Workflow Versions
# ---------------------------------------------------------------------------


def _list_wf_versions_schema(_user: Any) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "platform_list_workflow_versions",
            "description": "List saved version history for a workflow with offset pagination.",
            "parameters": {
                "type": "object",
                "properties": {
                    "workflow_id": {"type": "string", "description": "UUID of the workflow."},
                    "status": {"type": "string", "description": "Optional version status filter."},
                    "limit": {"type": "integer", "description": "Max versions (1-50, default 20)."},
                    "offset": {"type": "integer", "description": "Zero-based pagination offset (continue with next_offset)."},
                },
                "required": ["workflow_id"],
                "additionalProperties": False,
            },
        },
    }


async def _exec_list_wf_versions(
    args: dict[str, Any], ctx: BotPlatformToolContext
) -> str:
    workflow_id = _parse_uuid(args.get("workflow_id"), field_name="workflow_id")
    await check_workflow_access(workflow_id, ctx.user)
    limit = _clamp_int(args.get("limit"), default=20, minimum=1, maximum=50)
    offset = _clamp_int(args.get("offset"), default=0, minimum=0, maximum=100_000)
    raw_status = _clean_optional_str(args.get("status"))
    status_val: VersionStatus | None = None
    if raw_status is not None:
        try:
            status_val = VersionStatus(raw_status)
        except ValueError as exc:
            raise BusinessError(
                code=ResponseCode.VALIDATION_ERROR,
                msg_key="validation_error",
                data={"field": "status", "allowed": [s.value for s in VersionStatus]},
            ) from exc
    manager = get_version_manager()
    rows = await manager.get_history(
        workflow_id=workflow_id,
        limit=limit + 1,
        offset=offset,
        status=status_val,
    )
    has_more = len(rows) > limit
    page_rows = rows[:limit]
    items = [v.to_dict() for v in page_rows]
    return json.dumps(
        {
            "workflow_id": str(workflow_id),
            "offset": offset,
            "limit": limit,
            "has_more": has_more,
            "next_offset": offset + len(items) if has_more else None,
            "versions": items,
        },
        ensure_ascii=False,
        default=str,
    )


def _diff_wf_versions_schema(_user: Any) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "platform_diff_workflow_versions",
            "description": "Compute structural diff between two saved versions of a workflow.",
            "parameters": {
                "type": "object",
                "properties": {
                    "workflow_id": {"type": "string", "description": "UUID of the workflow."},
                    "from_version": {"type": "string", "description": "Source version ID."},
                    "to_version": {"type": "string", "description": "Target version ID."},
                },
                "required": ["workflow_id", "from_version", "to_version"],
                "additionalProperties": False,
            },
        },
    }


async def _exec_diff_wf_versions(
    args: dict[str, Any], ctx: BotPlatformToolContext
) -> str:
    workflow_id = _parse_uuid(args.get("workflow_id"), field_name="workflow_id")
    from_version = _clean_optional_str(args.get("from_version"))
    to_version = _clean_optional_str(args.get("to_version"))
    if not from_version or not to_version:
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="validation_error",
            data={"detail": "from_version and to_version are required"},
        )
    resp = await wf_versions_api.get_version_diff(
        workflow_id=str(workflow_id),
        current_user=ctx.user,
        from_version=from_version,
        to_version=to_version,
    )
    return json.dumps(_resp_dict(resp), ensure_ascii=False, default=str)


def _rollback_wf_version_schema(_user: Any) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "platform_rollback_workflow_version",
            "description": "Rollback a workflow to a previous saved version (creates a backup by default). Requires explicit user approval.",
            "parameters": {
                "type": "object",
                "properties": {
                    "workflow_id": {"type": "string", "description": "UUID of the workflow."},
                    "version_id": {"type": "string", "description": "Target saved version ID."},
                    "create_backup": {"type": "boolean", "description": "Save current definition as backup before rollback (default true)."},
                },
                "required": ["workflow_id", "version_id"],
                "additionalProperties": False,
            },
        },
    }


async def _prepare_rollback_wf_approval(
    args: dict[str, Any], ctx: BotPlatformToolContext
) -> BotPlatformApprovalPlan:
    workflow_id = _parse_uuid(args.get("workflow_id"), field_name="workflow_id")
    version_id = _clean_optional_str(args.get("version_id"))
    if not version_id:
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="validation_error",
            data={"field": "version_id", "detail": "required"},
        )
    wf = await check_workflow_access(workflow_id, ctx.user, require_write=True)
    return BotPlatformApprovalPlan(
        team_id=wf.team_id,
        preview={
            "workflow_id": str(wf.id),
            "name": wf.name,
            "target_version_id": version_id,
            "create_backup": bool(args.get("create_backup", True)),
        },
    )


async def _exec_rollback_wf_version(
    args: dict[str, Any], ctx: BotPlatformToolContext
) -> str:
    workflow_id = _parse_uuid(args.get("workflow_id"), field_name="workflow_id")
    version_id = _clean_optional_str(args.get("version_id"))
    if not version_id:
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="validation_error",
            data={"field": "version_id", "detail": "required"},
        )
    create_backup = bool(args.get("create_backup", True))
    resp = await wf_versions_api.rollback_version(
        workflow_id=str(workflow_id),
        request=wf_versions_api.RollbackRequest(
            version_id=version_id, create_backup=create_backup
        ),
        current_user=ctx.user,
    )
    return json.dumps(_resp_dict(resp), ensure_ascii=False, default=str)


# ---------------------------------------------------------------------------
# 8-11. Colsland Project Assets & Todo Details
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
                    "asset_id": {"type": "string", "description": "Project asset link UUID."},
                    "folder_id": {"type": ["string", "null"], "description": "Target folder UUID, or null for root."},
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
                    "asset_id": {"type": "string", "description": "Project asset link UUID or underlying asset UUID."},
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
                    "project_id": {"type": "string", "description": "Optional project UUID."},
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
    return json.dumps(_resp_dict(resp["data"]), ensure_ascii=False, default=str)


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
                    "kb_id": {"type": "string", "description": "UUID of the knowledge base."},
                    "name": {"type": "string", "description": "Display name for the document."},
                    "source_url": {"type": "string", "description": "Public HTTP/HTTPS URL to add."},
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
# Registration (12 tools)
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
        name="platform_list_workflow_versions",
        group=GROUP_APP_AUTHORING,
        display_name_key="tool_platform_list_workflow_versions",
        build_schema=_list_wf_versions_schema,
        execute=_exec_list_wf_versions,
        required_permission="workflow:read",
        clearable_after_idle=True,
    ),
    BotPlatformToolSpec(
        name="platform_diff_workflow_versions",
        group=GROUP_APP_AUTHORING,
        display_name_key="tool_platform_diff_workflow_versions",
        build_schema=_diff_wf_versions_schema,
        execute=_exec_diff_wf_versions,
        required_permission="workflow:read",
        clearable_after_idle=True,
    ),
    BotPlatformToolSpec(
        name="platform_rollback_workflow_version",
        group=GROUP_APP_AUTHORING,
        display_name_key="tool_platform_rollback_workflow_version",
        build_schema=_rollback_wf_version_schema,
        execute=_exec_rollback_wf_version,
        required_permission="workflow:update",
        requires_approval=True,
        prepare_approval=_prepare_rollback_wf_approval,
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
