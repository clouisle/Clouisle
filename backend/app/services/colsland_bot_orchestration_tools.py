"""P2 Workflow and Agent orchestration tools for Colsland Bot."""

from __future__ import annotations

import asyncio
import json
from typing import Any
from uuid import UUID

from app.api.v1.endpoints import agents as agents_api
from app.api.v1.endpoints import workflows as workflows_api
from app.core.i18n import t
from app.models.agent import Agent, AgentStatus, Message
from app.models.agent_run import AgentRun, AgentRunInputKind, AgentRunStatus
from app.models.bot_activity import (
    ACTIVE_BOT_ACTIVITY_STATUSES,
    BotActivity,
    BotActivityCallbackStatus,
    BotActivityKind,
    BotActivityStatus,
    BotActivityTargetType,
)
from app.models.user import User
from app.models.workflow import (
    PauseRequestStatus,
    RunStatus,
    Workflow,
    WorkflowPauseRequest,
    WorkflowRun,
    WorkflowStatus,
)
from app.schemas.agent import ChatRequest
from app.schemas.response import BusinessError, ResponseCode
from app.schemas.workflow import WorkflowRunRequest
from app.services.agent_run_store import (
    enqueue_input,
    stop_queued_run,
    stop_waiting_run,
    transition_run_if_status,
)
from app.services.agent_submission import submit_chat_run
from app.services.audit_log import AuditLogService
from app.services.colsland_bot import is_colsland_bot_agent
from app.services.colsland_bot_platform_tools import (
    BotPlatformToolContext,
    BotPlatformToolSpec,
    register_bot_platform_tool,
)
from app.services.tool_context import current_tool_identity
from app.services.workflow import WorkflowOrchestrator

GROUP_ORCHESTRATION = "Orchestration"
_TEXT_MAX_CHARS = 8000
_SINGLE_OUTPUT_MAX_CHARS = 4000
_LIST_OUTPUT_MAX_CHARS = 1000
_DESC_MAX_CHARS = 240
_FILE_INPUT_TYPES = frozenset({"file", "files", "image", "images"})
_LIST_FILE_INPUT_TYPES = frozenset({"files", "images"})
_MAX_WAIT_SECONDS = 30.0
_POLL_INTERVAL_SECONDS = 0.5
_TERMINAL_WORKFLOW_STATUSES = frozenset(
    {
        RunStatus.SUCCESS.value,
        RunStatus.FAILED.value,
        RunStatus.CANCELLED.value,
        RunStatus.TIMEOUT.value,
    }
)
_TERMINAL_AGENT_STATUSES = frozenset(
    {
        AgentRunStatus.COMPLETED.value,
        AgentRunStatus.FAILED.value,
        AgentRunStatus.STOPPED.value,
        AgentRunStatus.INTERRUPTED.value,
    }
)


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


def _extract_workflow_inputs_schema(definition: Any) -> list[dict[str, Any]]:
    """Extract user-facing input variable definitions from a workflow graph."""
    if not isinstance(definition, dict):
        return []
    nodes = definition.get("nodes")
    if not isinstance(nodes, list):
        return []
    inputs: list[dict[str, Any]] = []
    for node in nodes:
        if not isinstance(node, dict):
            continue
        data = node.get("data") if isinstance(node.get("data"), dict) else {}
        node_type = str(node.get("type") or data.get("type") or "").lower()
        if node_type not in {"start", "user_input", "trigger"}:
            continue
        raw_vars = (
            data.get("parameters") or data.get("variables") or data.get("inputs") or []
        )
        if not isinstance(raw_vars, list):
            continue
        for item in raw_vars:
            if not isinstance(item, dict):
                continue
            name = item.get("name") or item.get("variable") or item.get("key")
            if not name:
                continue
            inputs.append(
                {
                    "name": str(name),
                    "type": str(item.get("type") or "string"),
                    "required": bool(item.get("required", False)),
                    "description": _truncate_text(
                        str(item.get("description") or item.get("label") or "") or None,
                        160,
                    ),
                    "default": item.get("default"),
                }
            )
    return inputs


def _truncate_outputs(
    outputs: Any, *, max_chars: int = _SINGLE_OUTPUT_MAX_CHARS
) -> tuple[Any, bool, int]:
    if outputs is None:
        return None, False, 0
    try:
        serialized = json.dumps(outputs, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        serialized = str(outputs)
    original_len = len(serialized)
    if original_len <= max_chars:
        return outputs, False, original_len
    return serialized[: max_chars - 1].rstrip() + "…", True, original_len


def _compute_wall_time_ms(
    created_at: Any, started_at: Any, finished_at: Any
) -> int | None:
    if finished_at is None:
        return None
    anchor = started_at or created_at
    if anchor is None:
        return None
    try:
        return max(0, int((finished_at - anchor).total_seconds() * 1000))
    except Exception:
        return None


def _is_valid_file_item(item: Any) -> bool:
    if isinstance(item, dict):
        return bool(
            item.get("url")
            or item.get("asset_id")
            or item.get("asset_ref")
            or item.get("storage_key")
            or item.get("id")
        )
    if isinstance(item, str):
        stripped = item.strip()
        return stripped.startswith(("http://", "https://", "/api/"))
    return False


def _validate_workflow_inputs(definition: Any, raw_inputs: dict[str, Any]) -> None:
    """Validate required fields and file/image types before creating a WorkflowRun."""
    schema_inputs = _extract_workflow_inputs_schema(definition)
    if not schema_inputs:
        return
    missing: list[str] = []
    for spec in schema_inputs:
        name = spec["name"]
        value = raw_inputs.get(name)
        is_empty = value is None or value == "" or value == []
        if spec.get("required") and spec.get("default") is None and is_empty:
            missing.append(name)
            continue
        if is_empty:
            continue
        declared_type = str(spec.get("type") or "").lower()
        if declared_type in _FILE_INPUT_TYPES:
            items = value if isinstance(value, list) else [value]
            if declared_type in _LIST_FILE_INPUT_TYPES and not isinstance(value, list):
                raise BusinessError(
                    code=ResponseCode.VALIDATION_ERROR,
                    msg_key="validation_error",
                    data={
                        "field": name,
                        "expected_type": declared_type,
                        "detail": (
                            f"Input '{name}' expects a list of file/image objects or URLs, "
                            f"got {type(value).__name__}."
                        ),
                    },
                )
            if not all(_is_valid_file_item(item) for item in items):
                raise BusinessError(
                    code=ResponseCode.VALIDATION_ERROR,
                    msg_key="validation_error",
                    data={
                        "field": name,
                        "expected_type": declared_type,
                        "detail": (
                            f"Input '{name}' expects file/image objects (with url/asset_id/storage_key) "
                            "or http(s)/media URLs, not plain text."
                        ),
                    },
                )
    if missing:
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="validation_error",
            data={
                "missing_fields": missing,
                "detail": f"Missing required workflow input(s): {', '.join(missing)}",
            },
        )


def _user_lang(user: User | None) -> str | None:
    return getattr(user, "locale", None) if user is not None else None


def _extract_pause_decision(pause: WorkflowPauseRequest) -> str | None:
    """Resolve the explicit approval outcome ('approved' | 'rejected') for a pause."""
    if pause.mode != "approval":
        return None
    if isinstance(pause.values, dict):
        raw = pause.values.get("decision")
        if raw in ("approved", "rejected"):
            return str(raw)
    votes = pause.approvals or []
    if any(isinstance(v, dict) and v.get("decision") == "rejected" for v in votes):
        return "rejected"
    if votes and all(
        isinstance(v, dict) and v.get("decision") == "approved" for v in votes
    ):
        return "approved"
    return None


def _localize_run_error(error_message: str | None, *, lang: str | None) -> str | None:
    if not error_message:
        return error_message
    if error_message.strip() == "Approval was rejected":
        return t("workflow_approval_rejected", lang=lang)
    return error_message


async def _serialize_workflow_run(
    run: WorkflowRun,
    *,
    max_output_chars: int = _SINGLE_OUTPUT_MAX_CHARS,
    lang: str | None = None,
) -> dict[str, Any]:
    status_str = _enum_str(run.status)
    outputs_val, outputs_truncated, outputs_len = _truncate_outputs(
        run.outputs, max_chars=max_output_chars
    )
    payload: dict[str, Any] = {
        "run_id": str(run.id),
        "workflow_id": str(run.workflow_id) if run.workflow_id else None,
        "status": status_str,
        "triggered_by_id": str(run.triggered_by_id) if run.triggered_by_id else None,
        "inputs": run.inputs or {},
        "outputs": outputs_val,
        "error_message": _localize_run_error(run.error_message, lang=lang),
        "error_node_id": run.error_node_id,
        "created_at": _iso_or_none(run.created_at),
        "started_at": _iso_or_none(run.started_at),
        "finished_at": _iso_or_none(run.finished_at),
        "total_duration_ms": run.total_duration_ms,
        "wall_time_ms": _compute_wall_time_ms(
            run.created_at, run.started_at, run.finished_at
        ),
        "run_url": f"/dashboard/observability/runs/workflow/{run.id}",
    }
    if outputs_truncated:
        payload["outputs_truncated"] = True
        payload["outputs_original_chars"] = outputs_len

    pauses = (
        await WorkflowPauseRequest.filter(run_id=run.id)
        .prefetch_related("submitted_by")
        .order_by("created_at")
    )
    pending_pause = next(
        (
            p
            for p in reversed(pauses)
            if _enum_str(p.status) == PauseRequestStatus.PENDING.value
        ),
        None,
    )
    resolved_pauses = [
        {
            "pause_request_id": str(p.id),
            "node_id": p.node_id,
            "node_name": p.node_name,
            "mode": p.mode,
            "status": _enum_str(p.status),
            "decision": _extract_pause_decision(p),
            "comment": p.comment,
            "submitted_by": (
                p.submitted_by.username
                if getattr(p, "submitted_by", None) is not None
                else None
            ),
            "submitted_by_id": str(p.submitted_by_id) if p.submitted_by_id else None,
            "submitted_at": _iso_or_none(p.submitted_at),
            "approvals": p.approvals or [],
        }
        for p in pauses
        if _enum_str(p.status) != PauseRequestStatus.PENDING.value
    ]
    if resolved_pauses:
        payload["pause_history"] = resolved_pauses

    if status_str == RunStatus.WAITING.value:
        hint = t("orchestration_waiting_workflow_hint", lang=lang)
        run_url = f"/dashboard/observability/runs/workflow/{run.id}"
        if pending_pause is not None:
            payload["waiting_detail"] = {
                "pause_request_id": str(pending_pause.id),
                "node_id": pending_pause.node_id,
                "node_name": pending_pause.node_name,
                "mode": pending_pause.mode,
                "description": _truncate_text(pending_pause.description, 500),
                "requires_human_action": True,
                "run_url": run_url,
                "action_hint": hint,
            }
        else:
            payload["waiting_detail"] = {
                "requires_human_action": True,
                "run_url": run_url,
                "action_hint": hint,
            }
    return payload


async def _serialize_agent_run(
    run: AgentRun, *, lang: str | None = None
) -> dict[str, Any]:
    status_str = _enum_str(run.status)
    raw_reply: str | None = None
    if run.canonical_message_id is not None:
        msg = await Message.get_or_none(id=run.canonical_message_id)
        if msg is not None and isinstance(msg.content, str):
            raw_reply = _truncate_text(msg.content, _TEXT_MAX_CHARS)

    # Cancelled/stopped runs must not present partial output as a completed reply.
    is_stopped = status_str == AgentRunStatus.STOPPED.value
    run_url = f"/app/apps/{run.agent_id}?conversation_id={run.conversation_id}"
    payload: dict[str, Any] = {
        "run_id": str(run.id),
        "agent_id": str(run.agent_id),
        "conversation_id": str(run.conversation_id),
        "status": status_str,
        "pending_tool_name": run.pending_tool_name,
        "reply": None if is_stopped else raw_reply,
        "error_code": run.error_code,
        "error_message": run.error_message,
        "started_at": _iso_or_none(run.started_at),
        "finished_at": _iso_or_none(run.finished_at),
        "run_url": run_url,
    }
    if is_stopped and raw_reply:
        payload["partial_reply"] = raw_reply
    if status_str == AgentRunStatus.WAITING.value:
        pending_input = (
            run.pending_tool_input if isinstance(run.pending_tool_input, dict) else {}
        )
        interaction_kind = pending_input.get("interaction_kind") or (
            "ask_user" if run.pending_tool_name == "ask_user" else "tool_approval"
        )
        mediated_activity = (
            await BotActivity.filter(
                underlying_run_id=run.id,
                status__in=ACTIVE_BOT_ACTIVITY_STATUSES,
            ).first()
            if interaction_kind == "ask_user"
            else None
        )
        mediated_by_bot = mediated_activity is not None
        escalated = (
            mediated_by_bot
            and str(getattr(mediated_activity, "mediation_state", "none") or "none")
            == "escalated"
        )
        waiting_detail: dict[str, Any] = {
            "pending_tool_name": run.pending_tool_name,
            "interaction_kind": str(interaction_kind),
            "requires_human_action": not mediated_by_bot or escalated,
            "mediated_by_bot": mediated_by_bot,
            "action_hint": t(
                "orchestration_waiting_agent_mediated_hint"
                if mediated_by_bot
                else "orchestration_waiting_agent_hint",
                lang=lang,
            ),
        }
        if not mediated_by_bot:
            waiting_detail["run_url"] = run_url
        if pending_input.get("execution_id"):
            waiting_detail["execution_id"] = str(pending_input["execution_id"])
        payload["waiting_detail"] = waiting_detail
    return payload


# ---------------------------------------------------------------------------
# Workflows (5 tools)
# ---------------------------------------------------------------------------


def _list_workflows_schema(_user: User) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "platform_list_workflows",
            "description": (
                "列出工作流 / List workflows accessible to the current user "
                "(工作流列表, 自动化流程, workflow)."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "team_id": {
                        "type": "string",
                        "description": "Optional team UUID filter.",
                    },
                    "status": {
                        "type": "string",
                        "enum": ["draft", "published"],
                        "description": "Optional status filter (prefer 'published' before running).",
                    },
                    "keyword": {
                        "type": "string",
                        "description": "Optional name/description search keyword.",
                    },
                    "limit": {
                        "type": "integer",
                        "minimum": 1,
                        "maximum": 50,
                        "default": 20,
                    },
                    "offset": {
                        "type": "integer",
                        "minimum": 0,
                        "default": 0,
                        "description": "Zero-based pagination offset (continue with next_offset).",
                    },
                },
            },
        },
    }


async def _exec_list_workflows(
    arguments: dict[str, Any], ctx: BotPlatformToolContext
) -> str:
    team_id = _parse_optional_uuid(arguments.get("team_id"), field_name="team_id")
    raw_status = arguments.get("status")
    status_val: WorkflowStatus | None = None
    if raw_status is not None and raw_status != "":
        try:
            status_val = WorkflowStatus(str(raw_status))
        except ValueError as exc:
            raise BusinessError(
                code=ResponseCode.VALIDATION_ERROR,
                msg_key="validation_error",
                data={
                    "field": "status",
                    "allowed_values": [s.value for s in WorkflowStatus],
                },
            ) from exc
    raw_keyword = arguments.get("keyword")
    keyword = (
        raw_keyword.strip()
        if isinstance(raw_keyword, str) and raw_keyword.strip()
        else None
    )
    limit = _clamp_int(arguments.get("limit"), default=20, minimum=1, maximum=50)
    offset = _clamp_int(arguments.get("offset"), default=0, minimum=0, maximum=100_000)

    response = await workflows_api.list_workflows(
        team_id=team_id,
        status=status_val,
        trigger_type=None,
        visibility=None,
        keyword=keyword,
        own_only=False,
        page=1,
        page_size=offset + limit,
        current_user=ctx.user,
    )
    data = response["data"]
    raw_items = (data.get("items") or [])[offset : offset + limit]
    wf_ids = [item["id"] for item in raw_items if item.get("id")]
    team_map: dict[str, str] = {}
    if wf_ids:
        rows = await Workflow.filter(id__in=wf_ids).values_list("id", "team_id")
        team_map = {str(wf_id): str(t_id) for wf_id, t_id in rows if t_id is not None}
    items = [
        {
            "id": str(item["id"]),
            "team_id": (
                str(item["team_id"])
                if item.get("team_id")
                else team_map.get(str(item["id"]))
            ),
            "name": item.get("name"),
            "description": _truncate_text(item.get("description")),
            "status": _enum_str(item.get("status")),
            "trigger_type": _enum_str(item.get("trigger_type")),
            "visibility": _enum_str(item.get("visibility")),
            "updated_at": _iso_or_none(item.get("updated_at")),
        }
        for item in raw_items
    ]
    total = data.get("total", len(items))
    consumed = offset + len(items)
    has_more = consumed < total
    return json.dumps(
        {
            "workflows": items,
            "total": total,
            "offset": offset,
            "limit": limit,
            "has_more": has_more,
            "next_offset": consumed if has_more else None,
        },
        ensure_ascii=False,
    )


def _get_workflow_schema(_user: User) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "platform_get_workflow",
            "description": (
                "查看工作流详情 / Inspect a workflow's input parameters, status, and metadata "
                "(工作流入参, 工作流配置, workflow details)."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "workflow_id": {"type": "string", "description": "Workflow UUID."},
                },
                "required": ["workflow_id"],
            },
        },
    }


async def _exec_get_workflow(
    arguments: dict[str, Any], ctx: BotPlatformToolContext
) -> str:
    workflow_id = _parse_uuid(arguments.get("workflow_id"), field_name="workflow_id")
    workflow = await workflows_api.check_workflow_access(workflow_id, ctx.user)
    return json.dumps(
        {
            "id": str(workflow.id),
            "team_id": str(workflow.team_id) if workflow.team_id else None,
            "name": workflow.name,
            "description": _truncate_text(workflow.description, 1000),
            "status": _enum_str(workflow.status),
            "trigger_type": _enum_str(workflow.trigger_type),
            "visibility": _enum_str(workflow.visibility),
            "inputs": _extract_workflow_inputs_schema(workflow.definition),
            "updated_at": _iso_or_none(workflow.updated_at),
        },
        ensure_ascii=False,
    )


def _run_workflow_schema(_user: User) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "platform_run_workflow",
            "description": (
                "运行工作流 / Execute a published workflow asynchronously "
                "(执行工作流, 触发流程, run workflow). "
                "Optionally wait up to 30s for quick workflows; otherwise returns run_id to poll via platform_get_workflow_run."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "workflow_id": {
                        "type": "string",
                        "description": "Published workflow UUID.",
                    },
                    "inputs": {
                        "type": "object",
                        "description": "Workflow input key/value pairs matching platform_get_workflow.",
                        "default": {},
                    },
                    "wait_seconds": {
                        "type": "integer",
                        "minimum": 0,
                        "maximum": 30,
                        "default": 0,
                        "description": "Optional seconds to wait for completion (0-30).",
                    },
                },
                "required": ["workflow_id"],
            },
        },
    }


async def _exec_run_workflow(
    arguments: dict[str, Any], ctx: BotPlatformToolContext
) -> str:
    workflow_id = _parse_uuid(arguments.get("workflow_id"), field_name="workflow_id")
    raw_inputs = arguments.get("inputs", {})
    if raw_inputs is None:
        raw_inputs = {}
    if not isinstance(raw_inputs, dict):
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="validation_error",
            data={"field": "inputs", "detail": "must be a JSON object"},
        )
    wait_seconds = _clamp_int(
        arguments.get("wait_seconds"),
        default=0,
        minimum=0,
        maximum=int(_MAX_WAIT_SECONDS),
    )

    workflow = await workflows_api.check_workflow_access(workflow_id, ctx.user)
    if workflow.status != WorkflowStatus.PUBLISHED:
        raise BusinessError(
            code=ResponseCode.FORBIDDEN,
            msg_key="workflow_not_published",
            status_code=403,
        )
    _validate_workflow_inputs(workflow.definition, raw_inputs)

    response = await workflows_api.run_workflow(
        workflow_id=workflow_id,
        run_request=WorkflowRunRequest(inputs=raw_inputs),
        request=None,  # type: ignore[arg-type]
        current_user=ctx.user,
    )
    run_id_str = response["data"]["run_id"]
    run_id = UUID(run_id_str)
    lang = _user_lang(ctx.user)

    if wait_seconds > 0:
        loop = asyncio.get_running_loop()
        deadline = loop.time() + wait_seconds
        while True:
            run = await WorkflowRun.get_or_none(id=run_id)
            if run is not None and _enum_str(run.status) in _TERMINAL_WORKFLOW_STATUSES:
                return json.dumps(
                    await _serialize_workflow_run(run, lang=lang), ensure_ascii=False
                )
            if loop.time() >= deadline:
                break
            await asyncio.sleep(_POLL_INTERVAL_SECONDS)

    run = await WorkflowRun.get_or_none(id=run_id)
    if run is not None:
        return json.dumps(
            await _serialize_workflow_run(run, lang=lang), ensure_ascii=False
        )
    return json.dumps(
        {"run_id": run_id_str, "workflow_id": str(workflow_id), "status": "pending"},
        ensure_ascii=False,
    )


def _get_workflow_run_schema(_user: User) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "platform_get_workflow_run",
            "description": (
                "查询工作流运行状态 / Get status and outputs of a workflow run by run_id, "
                "or list recent runs you started for a workflow_id (查看运行结果, 工作流状态)."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "run_id": {"type": "string", "description": "WorkflowRun UUID."},
                    "workflow_id": {
                        "type": "string",
                        "description": "Workflow UUID to list your recent runs when run_id is omitted.",
                    },
                    "limit": {
                        "type": "integer",
                        "minimum": 1,
                        "maximum": 20,
                        "default": 10,
                    },
                    "max_output_chars": {
                        "type": "integer",
                        "minimum": 200,
                        "maximum": 20000,
                        "description": "Optional output character cap (defaults to 4000 for single run, 1000 for list).",
                    },
                },
            },
        },
    }


async def _exec_get_workflow_run(
    arguments: dict[str, Any], ctx: BotPlatformToolContext
) -> str:
    run_id = _parse_optional_uuid(arguments.get("run_id"), field_name="run_id")
    workflow_id = _parse_optional_uuid(
        arguments.get("workflow_id"), field_name="workflow_id"
    )
    lang = _user_lang(ctx.user)
    if run_id is None and workflow_id is None:
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="validation_error",
            data={"field": "run_id", "detail": "provide 'run_id' or 'workflow_id'"},
        )
    if run_id is not None:
        max_output_chars = _clamp_int(
            arguments.get("max_output_chars"),
            default=_SINGLE_OUTPUT_MAX_CHARS,
            minimum=200,
            maximum=20000,
        )
        run = await WorkflowRun.get_or_none(id=run_id)
        if run is None:
            raise BusinessError(
                code=ResponseCode.NOT_FOUND,
                msg_key="workflow_run_not_found",
                status_code=404,
            )
        if run.triggered_by_id != ctx.user.id and not ctx.user.is_superuser:
            raise BusinessError(
                code=ResponseCode.PERMISSION_DENIED,
                msg_key="operation_not_permitted",
                status_code=403,
                data={"detail": "Only workflow runs started by you can be viewed."},
            )
        if run.workflow_id is not None:
            await workflows_api.check_workflow_access(run.workflow_id, ctx.user)
        return json.dumps(
            await _serialize_workflow_run(
                run, max_output_chars=max_output_chars, lang=lang
            ),
            ensure_ascii=False,
        )

    assert workflow_id is not None
    max_output_chars = _clamp_int(
        arguments.get("max_output_chars"),
        default=_LIST_OUTPUT_MAX_CHARS,
        minimum=200,
        maximum=20000,
    )
    await workflows_api.check_workflow_access(workflow_id, ctx.user)
    limit = _clamp_int(arguments.get("limit"), default=10, minimum=1, maximum=20)
    runs = (
        await WorkflowRun.filter(
            workflow_id=workflow_id,
            triggered_by_id=ctx.user.id,
            is_debug=False,
        )
        .order_by("-created_at")
        .limit(limit)
    )
    return json.dumps(
        {
            "workflow_id": str(workflow_id),
            "runs": [
                await _serialize_workflow_run(
                    r, max_output_chars=max_output_chars, lang=lang
                )
                for r in runs
            ],
        },
        ensure_ascii=False,
    )


def _cancel_workflow_run_schema(_user: User) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "platform_cancel_workflow_run",
            "description": (
                "取消工作流运行 / Cancel a running workflow that YOU started "
                "(停止工作流, 取消流程运行, cancel workflow). "
                "Only self-initiated runs may be cancelled."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "run_id": {
                        "type": "string",
                        "description": "WorkflowRun UUID to cancel.",
                    },
                },
                "required": ["run_id"],
            },
        },
    }


async def _exec_cancel_workflow_run(
    arguments: dict[str, Any], ctx: BotPlatformToolContext
) -> str:
    run_id = _parse_uuid(arguments.get("run_id"), field_name="run_id")
    run = await WorkflowRun.get_or_none(id=run_id)
    if run is None:
        raise BusinessError(
            code=ResponseCode.NOT_FOUND,
            msg_key="workflow_run_not_found",
            status_code=404,
        )
    if run.triggered_by_id != ctx.user.id:
        raise BusinessError(
            code=ResponseCode.FORBIDDEN,
            msg_key="operation_not_permitted",
            status_code=403,
            data={"detail": "Only workflow runs started by you can be cancelled."},
        )
    if run.workflow_id is not None:
        await workflows_api.check_workflow_access(run.workflow_id, ctx.user)

    cancelled = await WorkflowOrchestrator().cancel(str(run_id))
    refreshed = await WorkflowRun.get_or_none(id=run_id)
    status_str = (
        _enum_str(refreshed.status) if refreshed is not None else _enum_str(run.status)
    )
    await AuditLogService.log(
        user=ctx.user,
        action="cancel_workflow_run",
        resource_type="workflow_run",
        resource_id=run_id,
        resource_name=str(run_id),
        operation="update",
        status="success",
        request=None,
        metadata={
            "workflow_id": str(run.workflow_id) if run.workflow_id else None,
            "cancelled": cancelled,
            "status": status_str,
            "source": "colsland_bot",
        },
    )
    result: dict[str, Any] = {
        "run_id": str(run_id),
        "cancelled": bool(cancelled),
        "status": status_str,
    }
    if not cancelled:
        result["reason"] = f"run_already_{status_str}"
    return json.dumps(result, ensure_ascii=False)


# ---------------------------------------------------------------------------
# Agents (4 tools)
# ---------------------------------------------------------------------------


def _list_agents_schema(_user: User) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "platform_list_agents",
            "description": (
                "列出智能体 / List callable Agents accessible to the current user "
                "(智能体列表, 团队Agent, agent list). Excludes personal Colsland Bots."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "team_id": {
                        "type": "string",
                        "description": "Optional team UUID filter.",
                    },
                    "status": {
                        "type": "string",
                        "enum": ["draft", "published"],
                        "description": "Optional status filter (prefer 'published' before calling).",
                    },
                    "keyword": {
                        "type": "string",
                        "description": "Optional name/description filter.",
                    },
                    "limit": {
                        "type": "integer",
                        "minimum": 1,
                        "maximum": 50,
                        "default": 20,
                    },
                    "offset": {
                        "type": "integer",
                        "minimum": 0,
                        "default": 0,
                        "description": "Zero-based pagination offset (continue with next_offset).",
                    },
                },
            },
        },
    }


async def _exec_list_agents(
    arguments: dict[str, Any], ctx: BotPlatformToolContext
) -> str:
    team_id = _parse_optional_uuid(arguments.get("team_id"), field_name="team_id")
    raw_status = arguments.get("status")
    status = (
        str(raw_status).strip()
        if isinstance(raw_status, str) and raw_status.strip()
        else None
    )
    raw_keyword = arguments.get("keyword")
    keyword = (
        raw_keyword.strip()
        if isinstance(raw_keyword, str) and raw_keyword.strip()
        else None
    )
    limit = _clamp_int(arguments.get("limit"), default=20, minimum=1, maximum=50)
    offset = _clamp_int(arguments.get("offset"), default=0, minimum=0, maximum=100_000)

    response = await agents_api.list_agents(
        team_id=team_id,
        status=status,
        visibility=None,
        keyword=keyword,
        own_only=False,
        page=1,
        page_size=offset + limit,
        current_user=ctx.user,
    )
    data = response["data"]
    raw_items = (data.get("items") or [])[offset : offset + limit]
    agent_ids = [item["id"] for item in raw_items if item.get("id")]
    team_map: dict[str, str] = {}
    if agent_ids:
        rows = await Agent.filter(id__in=agent_ids).values_list("id", "team_id")
        team_map = {str(a_id): str(t_id) for a_id, t_id in rows if t_id is not None}
    items = [
        {
            "id": str(item["id"]),
            "team_id": (
                str(item["team_id"])
                if item.get("team_id")
                else team_map.get(str(item["id"]))
            ),
            "name": item.get("name"),
            "description": _truncate_text(item.get("description")),
            "status": _enum_str(item.get("status")),
            "visibility": _enum_str(item.get("visibility")),
        }
        for item in raw_items
    ]
    total = data.get("total", len(items))
    consumed = offset + len(items)
    has_more = consumed < total
    return json.dumps(
        {
            "agents": items,
            "total": total,
            "offset": offset,
            "limit": limit,
            "has_more": has_more,
            "next_offset": consumed if has_more else None,
        },
        ensure_ascii=False,
    )


def _call_agent_schema(_user: User) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "platform_call_agent",
            "description": (
                "调用其他智能体 / Delegate a task message to a published Agent asynchronously "
                "(委派Agent, 调用智能体, call agent). "
                "Cannot call personal Colsland Bots (no recursion). "
                "Optionally wait up to 30s for quick replies; otherwise returns run_id to poll via platform_get_agent_run."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "agent_id": {
                        "type": "string",
                        "description": "Target published Agent UUID.",
                    },
                    "message": {
                        "type": "string",
                        "description": "Task instruction or question for the agent.",
                    },
                    "conversation_id": {
                        "type": "string",
                        "description": "Optional existing conversation UUID to continue with that agent.",
                    },
                    "wait_seconds": {
                        "type": "integer",
                        "minimum": 0,
                        "maximum": 30,
                        "default": 0,
                        "description": "Optional seconds to wait for completion (0-30).",
                    },
                },
                "required": ["agent_id", "message"],
            },
        },
    }


async def _exec_call_agent(
    arguments: dict[str, Any], ctx: BotPlatformToolContext
) -> str:
    agent_id = _parse_uuid(arguments.get("agent_id"), field_name="agent_id")
    raw_message = arguments.get("message")
    message = raw_message.strip() if isinstance(raw_message, str) else ""
    if not message:
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="validation_error",
            data={"field": "message", "detail": "must be a non-empty string"},
        )
    conv_id = _parse_optional_uuid(
        arguments.get("conversation_id"), field_name="conversation_id"
    )
    wait_seconds = _clamp_int(
        arguments.get("wait_seconds"),
        default=0,
        minimum=0,
        maximum=int(_MAX_WAIT_SECONDS),
    )

    target = await agents_api.check_agent_access(agent_id, ctx.user)
    if is_colsland_bot_agent(target) or target.id == ctx.agent.id:
        raise BusinessError(
            code=ResponseCode.FORBIDDEN,
            msg_key="operation_not_permitted",
            status_code=403,
            data={"detail": "Cannot recursively invoke a personal Colsland Bot."},
        )
    if target.status != AgentStatus.PUBLISHED:
        raise BusinessError(
            code=ResponseCode.AGENT_NOT_PUBLISHED,
            msg_key="agent_not_published",
            status_code=400,
        )

    runtime = current_tool_identity()
    parent_activity = (
        await BotActivity.get_or_none(underlying_run_id=runtime.run_id)
        if runtime is not None and runtime.run_id is not None
        else None
    )
    submission = await submit_chat_run(
        target.id,
        ChatRequest(message=message),
        ctx.user,
        conversation_id=conv_id,
        defer_dispatch=parent_activity is not None,
    )
    if parent_activity is not None:
        from uuid import uuid4

        from tortoise.transactions import in_transaction

        from app.core.timezone import now_utc
        from app.services.bot_activity import ACTIVE_BOT_ACTIVITY_STATUSES

        run = submission.run
        now = now_utc()
        child_activity: BotActivity | None = None
        parent_cancelled = False
        try:
            stamped_payload = {
                **submission.payload,
                "bot_dispatch_generation": run.worker_generation,
            }
            submission.payload = dict(stamped_payload)
            run.worker_payload = stamped_payload
            await run.save(update_fields=["worker_payload"])
            async with in_transaction() as conn:
                locked_parent = (
                    await BotActivity.filter(id=parent_activity.id)
                    .using_db(conn)
                    .select_for_update()
                    .first()
                )
                if (
                    locked_parent is None
                    or locked_parent.status == BotActivityStatus.CANCELLED
                ):
                    parent_cancelled = True
                else:
                    child_activity = await BotActivity.create(
                        id=uuid4(),
                        user_id=ctx.user.id,
                        bot_conversation_id=parent_activity.bot_conversation_id,
                        source_message_id=parent_activity.source_message_id,
                        parent_activity_id=parent_activity.id,
                        target_type=BotActivityTargetType.AGENT,
                        target_id=target.id,
                        worker_conversation_id=submission.conversation_id,
                        underlying_run_type="agent_run",
                        underlying_run_id=submission.run_id,
                        status=BotActivityStatus.QUEUED,
                        kind=BotActivityKind.AGENT,
                        title=_truncate_text(target.name, 200) or "Sub-agent task",
                        instruction_summary=_truncate_text(message, 500),
                        callback_status=BotActivityCallbackStatus.SUPPRESSED,
                        heartbeat_at=now,
                        using_db=conn,
                    )
            if parent_cancelled:
                stopped = await transition_run_if_status(
                    run,
                    AgentRunStatus.QUEUED,
                    AgentRunStatus.STOPPED,
                )
                return json.dumps(
                    await _serialize_agent_run(
                        stopped or run, lang=_user_lang(ctx.user)
                    ),
                    ensure_ascii=False,
                )
            await submission.dispatch()
        except Exception as exc:
            failed_at = now_utc()
            from app.services.agent_run_errors import (
                build_error_detail,
                friendly_enqueue_error,
            )

            transitioned = await transition_run_if_status(
                run,
                AgentRunStatus.QUEUED,
                AgentRunStatus.FAILED,
                error_code="enqueue_failed",
                error_message=friendly_enqueue_error(locale=_user_lang(ctx.user)),
                error_detail=build_error_detail(exc),
            )
            if child_activity is not None and transitioned is not None:
                await BotActivity.filter(
                    id=child_activity.id,
                    status__in=ACTIVE_BOT_ACTIVITY_STATUSES,
                ).update(
                    status=BotActivityStatus.FAILED,
                    error_message=_truncate_text(str(exc), 500),
                    finished_at=failed_at,
                    updated_at=failed_at,
                )
            raise
    await AuditLogService.log(
        user=ctx.user,
        action="call_agent",
        resource_type="agent_run",
        resource_id=submission.run_id,
        resource_name=target.name,
        operation="create",
        status="success",
        request=None,
        metadata={
            "target_agent_id": str(target.id),
            "conversation_id": str(submission.conversation_id),
            "source": "colsland_bot",
        },
    )

    lang = _user_lang(ctx.user)
    if wait_seconds > 0:
        loop = asyncio.get_running_loop()
        deadline = loop.time() + wait_seconds
        while True:
            run = await AgentRun.get_or_none(id=submission.run_id)
            if run is not None and _enum_str(run.status) in _TERMINAL_AGENT_STATUSES:
                return json.dumps(
                    await _serialize_agent_run(run, lang=lang), ensure_ascii=False
                )
            if loop.time() >= deadline:
                break
            await asyncio.sleep(_POLL_INTERVAL_SECONDS)

    run = await AgentRun.get_or_none(id=submission.run_id)
    if run is not None:
        return json.dumps(
            await _serialize_agent_run(run, lang=lang), ensure_ascii=False
        )
    return json.dumps(
        {
            "run_id": str(submission.run_id),
            "agent_id": str(target.id),
            "conversation_id": str(submission.conversation_id),
            "status": "queued",
        },
        ensure_ascii=False,
    )


def _get_agent_run_schema(_user: User) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "platform_get_agent_run",
            "description": (
                "查询智能体运行结果 / Get status, reply, or error of a delegated AgentRun you started "
                "(查看Agent结果, 智能体状态, get agent run)."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "run_id": {"type": "string", "description": "AgentRun UUID."},
                },
                "required": ["run_id"],
            },
        },
    }


async def _exec_get_agent_run(
    arguments: dict[str, Any], ctx: BotPlatformToolContext
) -> str:
    run_id = _parse_uuid(arguments.get("run_id"), field_name="run_id")
    run = await AgentRun.get_or_none(id=run_id)
    if run is None:
        raise BusinessError(
            code=ResponseCode.NOT_FOUND,
            msg_key="agent_run_not_found",
            status_code=404,
        )
    if run.user_id != ctx.user.id:
        raise BusinessError(
            code=ResponseCode.PERMISSION_DENIED,
            msg_key="operation_not_permitted",
            status_code=403,
            data={"detail": "Only agent runs started by you can be viewed."},
        )
    target = await Agent.get_or_none(id=run.agent_id)
    if target is None or is_colsland_bot_agent(target):
        raise BusinessError(
            code=ResponseCode.FORBIDDEN,
            msg_key="agent_access_denied",
            status_code=403,
        )
    return json.dumps(
        await _serialize_agent_run(run, lang=_user_lang(ctx.user)), ensure_ascii=False
    )


def _cancel_agent_run_schema(_user: User) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "platform_cancel_agent_run",
            "description": (
                "取消智能体运行 / Stop a delegated AgentRun that YOU started "
                "(停止Agent, 取消智能体运行, cancel agent run). "
                "Only self-initiated non-Bot runs may be cancelled."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "run_id": {
                        "type": "string",
                        "description": "AgentRun UUID to stop.",
                    },
                },
                "required": ["run_id"],
            },
        },
    }


async def _exec_cancel_agent_run(
    arguments: dict[str, Any], ctx: BotPlatformToolContext
) -> str:
    run_id = _parse_uuid(arguments.get("run_id"), field_name="run_id")
    runtime = current_tool_identity()
    if runtime is not None and runtime.run_id == run_id:
        raise BusinessError(
            code=ResponseCode.FORBIDDEN,
            msg_key="operation_not_permitted",
            status_code=403,
            data={"detail": "Cannot cancel the currently active Bot run."},
        )
    run = await AgentRun.get_or_none(id=run_id)
    if run is None:
        raise BusinessError(
            code=ResponseCode.NOT_FOUND,
            msg_key="agent_run_not_found",
            status_code=404,
        )
    if run.user_id != ctx.user.id:
        raise BusinessError(
            code=ResponseCode.FORBIDDEN,
            msg_key="operation_not_permitted",
            status_code=403,
            data={"detail": "Only agent runs started by you can be cancelled."},
        )
    target = await Agent.get_or_none(id=run.agent_id)
    if target is None or is_colsland_bot_agent(target):
        raise BusinessError(
            code=ResponseCode.FORBIDDEN,
            msg_key="operation_not_permitted",
            status_code=403,
            data={"detail": "Cannot cancel a personal Colsland Bot run."},
        )

    cancelled = False
    if run.status == AgentRunStatus.WAITING:
        stopped = await stop_waiting_run(run.id)
        cancelled = stopped is not None
    elif run.status == AgentRunStatus.QUEUED:
        stopped = await stop_queued_run(run.id)
        cancelled = stopped is not None
        if cancelled and getattr(stopped, "celery_task_id", None):
            try:
                from app.core.celery import celery_app

                celery_app.control.revoke(stopped.celery_task_id, terminate=True)
            except Exception:
                pass
    elif run.status == AgentRunStatus.RUNNING:
        updated = await transition_run_if_status(
            run, AgentRunStatus.RUNNING, AgentRunStatus.STOPPING
        )
        cancelled = updated is not None
        if cancelled:
            await enqueue_input(run_id=run.id, kind=AgentRunInputKind.STOP)
    elif run.status == AgentRunStatus.STOPPING:
        await enqueue_input(run_id=run.id, kind=AgentRunInputKind.STOP)
        cancelled = True

    refreshed = await AgentRun.get_or_none(id=run.id)
    status_str = (
        _enum_str(refreshed.status) if refreshed is not None else _enum_str(run.status)
    )
    await AuditLogService.log(
        user=ctx.user,
        action="cancel_agent_run",
        resource_type="agent_run",
        resource_id=run_id,
        resource_name=target.name,
        operation="update",
        status="success",
        request=None,
        metadata={
            "target_agent_id": str(target.id),
            "cancelled": cancelled,
            "status": status_str,
            "source": "colsland_bot",
        },
    )
    result: dict[str, Any] = {
        "run_id": str(run_id),
        "cancelled": cancelled,
        "status": status_str,
    }
    if not cancelled:
        result["reason"] = f"run_already_{status_str}"
    return json.dumps(result, ensure_ascii=False)


# ---------------------------------------------------------------------------
# Register all P2 orchestration tools (9 total)
# ---------------------------------------------------------------------------

for _spec in (
    BotPlatformToolSpec(
        name="platform_list_workflows",
        group=GROUP_ORCHESTRATION,
        display_name_key="tool_platform_list_workflows",
        build_schema=_list_workflows_schema,
        execute=_exec_list_workflows,
        required_permission="workflow:read",
        clearable_after_idle=True,
    ),
    BotPlatformToolSpec(
        name="platform_get_workflow",
        group=GROUP_ORCHESTRATION,
        display_name_key="tool_platform_get_workflow",
        build_schema=_get_workflow_schema,
        execute=_exec_get_workflow,
        required_permission="workflow:read",
        clearable_after_idle=True,
    ),
    BotPlatformToolSpec(
        name="platform_run_workflow",
        group=GROUP_ORCHESTRATION,
        display_name_key="tool_platform_run_workflow",
        build_schema=_run_workflow_schema,
        execute=_exec_run_workflow,
        required_permission="workflow:run",
    ),
    BotPlatformToolSpec(
        name="platform_get_workflow_run",
        group=GROUP_ORCHESTRATION,
        display_name_key="tool_platform_get_workflow_run",
        build_schema=_get_workflow_run_schema,
        execute=_exec_get_workflow_run,
        required_permission="workflow:read",
        clearable_after_idle=True,
    ),
    BotPlatformToolSpec(
        name="platform_cancel_workflow_run",
        group=GROUP_ORCHESTRATION,
        display_name_key="tool_platform_cancel_workflow_run",
        build_schema=_cancel_workflow_run_schema,
        execute=_exec_cancel_workflow_run,
        required_permission="workflow:run",
    ),
    BotPlatformToolSpec(
        name="platform_list_agents",
        group=GROUP_ORCHESTRATION,
        display_name_key="tool_platform_list_agents",
        build_schema=_list_agents_schema,
        execute=_exec_list_agents,
        required_permission="agent:read",
        clearable_after_idle=True,
    ),
    BotPlatformToolSpec(
        name="platform_call_agent",
        group=GROUP_ORCHESTRATION,
        display_name_key="tool_platform_call_agent",
        build_schema=_call_agent_schema,
        execute=_exec_call_agent,
        required_permission="agent:chat",
    ),
    BotPlatformToolSpec(
        name="platform_get_agent_run",
        group=GROUP_ORCHESTRATION,
        display_name_key="tool_platform_get_agent_run",
        build_schema=_get_agent_run_schema,
        execute=_exec_get_agent_run,
        required_permission="agent:read",
        clearable_after_idle=True,
    ),
    BotPlatformToolSpec(
        name="platform_cancel_agent_run",
        group=GROUP_ORCHESTRATION,
        display_name_key="tool_platform_cancel_agent_run",
        build_schema=_cancel_agent_run_schema,
        execute=_exec_cancel_agent_run,
        required_permission="agent:chat",
    ),
):
    register_bot_platform_tool(_spec)
