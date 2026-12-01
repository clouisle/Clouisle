"""
Workflow API endpoints.
Provides CRUD operations for workflows and workflow runs.
"""

import logging
import secrets
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, File, Query, Header, Request, UploadFile
from fastapi.responses import StreamingResponse
from tortoise.expressions import Q
from tortoise.transactions import in_transaction

from app.api import deps
from app.api.team_access import check_team_access, check_team_permission
from app.api.workflow_access import (
    check_workflow_access,
    workflow_read_visibility_filter,
    workflow_team_role,
)
from app.api.workflow_run_access import (
    api_key_may_read_run,
    get_run_history_principal,
    run_history_filter,
    run_not_found_error,
    split_run_principal,
)
from app.core.config import settings
from app.core.i18n import t
from app.core.timezone import now, to_utc
from app.models.user import User
from app.models.workflow import (
    Workflow,
    WorkflowRun,
    WorkflowVersion,
    NodeExecution,
    WorkflowPauseRequest,
    PauseRequestStatus,
    WorkflowStatus,
    WorkflowVisibility,
    TriggerType,
    RunStatus,
)
from app.schemas.workflow import (
    WorkflowCreate,
    WorkflowUpdate,
    WorkflowOut,
    WorkflowListItem,
    WorkflowRunRequest,
    PauseRequestSubmitRequest,
    WorkflowRunOut,
    WorkflowRunListItem,
    NodeExecutionOut,
    WorkflowVersionOut,
    WorkflowVersionListItem,
    WorkflowVersionCreate,
    WorkflowVersionRestore,
)
from app.schemas.response import (
    Response,
    PageData,
    ResponseCode,
    BusinessError,
    success,
)
from app.services import stats_sql
from app.services.audit_log import AuditLogService
from app.services.error_messages import is_safe_user_visible_error
from app.services.workflow.errors import (
    get_public_workflow_error_key,
    translate_public_workflow_error,
)
from app.services.workflow import definition_rules
from app.services.workflow.pause_approvers import (
    remove_pause_pending_notification_for,
    remove_pause_pending_notifications,
    resolve_pause_approver_ids,
    validate_pause_approvers,
)

router = APIRouter()
logger = logging.getLogger(__name__)


# ============ Helper Functions ============


def normalize_webhook_inputs(inputs: dict[str, Any]) -> dict[str, Any]:
    """Accept both raw webhook inputs and {"inputs": {...}} payloads."""
    nested_inputs = inputs.get("inputs")
    if len(inputs) == 1 and isinstance(nested_inputs, dict):
        return nested_inputs
    return inputs


def get_pause_request_config(
    run: WorkflowRun, pause_request: WorkflowPauseRequest
) -> dict[str, Any] | None:
    """Return the pause-node config pinned when this run first started."""
    snapshot = getattr(run, "context_snapshot", {}) or {}
    definition = snapshot.get("workflow_definition")
    if not isinstance(definition, dict):
        return None
    nodes = definition.get("nodes")
    if not isinstance(nodes, list):
        return None
    node = next(
        (
            item
            for item in nodes
            if isinstance(item, dict) and item.get("id") == pause_request.node_id
        ),
        None,
    )
    if not isinstance(node, dict):
        return None
    data = node.get("data")
    if not isinstance(data, dict):
        return None
    config = data.get("pauseConfig") or data.get("config")
    return config if isinstance(config, dict) else None


async def reject_container_approval_nodes(team_id: UUID, definition: object) -> None:
    """Refuse a definition that would need to pause inside a container.

    An iteration/loop body runs one round at a time and cannot resume mid-round,
    so a pause node — or a tool node whose tool can require approval — cannot
    live there. Rejecting it at save time keeps the editor honest; the runtime
    guard still fails such a run closed if the tool policy changes later.
    """
    problems = await definition_rules.validate_container_nodes(team_id, definition)
    if not problems:
        return
    node_id, reason = problems[0]
    raise BusinessError(
        code=ResponseCode.VALIDATION_ERROR,
        msg_key=(
            "workflow_pause_inside_container"
            if reason == definition_rules.PAUSE_REASON
            else "workflow_approval_inside_container"
        ),
        status_code=400,
        node=node_id,
    )


def pause_submission_is_valid(
    config: dict[str, Any], mode: str, values: dict[str, Any]
) -> bool:
    """Validate submitted values against the pause node's pinned schema."""
    if mode == "approval":
        return values.get("decision") in {"approved", "rejected"}

    expected_type: dict[str, type[Any] | tuple[type[Any], ...]] = {
        "string": str,
        "text": str,
        "paragraph": str,
        "select": str,
        "file": str,
        "image": str,
        "number": (int, float),
        "boolean": bool,
        "checkbox": bool,
        "array": list,
        "files": list,
        "images": list,
        "object": dict,
    }
    variables = config.get("inputVariables") or []
    if not isinstance(variables, list):
        return False
    for variable in variables:
        if not isinstance(variable, dict):
            return False
        name = variable.get("name")
        if not isinstance(name, str) or not name:
            return False
        value = values.get(name)
        if variable.get("required") and (
            value is None
            or (isinstance(value, str) and not value.strip())
            or (isinstance(value, (list, dict)) and not value)
        ):
            return False
        if value is None:
            continue
        value_type = str(variable.get("type") or "string")
        # Cleared optional number inputs submit ""; treat them as not provided.
        if value_type == "number" and value == "":
            continue
        expected = expected_type.get(value_type)
        if expected is None or not isinstance(value, expected):
            return False
        # bool is an int subclass, but is not a valid number submission.
        if value_type == "number" and isinstance(value, bool):
            return False
    return True


# ============ Global Workflow Runs (must be before /{workflow_id} routes) ============


def sanitize_public_workflow_error(error_message: str | None) -> str | None:
    if not error_message:
        return None

    if get_public_workflow_error_key(error_message):
        return translate_public_workflow_error(error_message)

    if is_safe_user_visible_error(error_message):
        return error_message

    return t("workflow_execution_error")


def sanitize_workflow_run_payload(payload: dict[str, Any]) -> dict[str, Any]:
    sanitized = dict(payload)
    sanitized["error_message"] = sanitize_public_workflow_error(
        sanitized.get("error_message")
    )
    return sanitized


def sanitize_node_execution_payload(payload: dict[str, Any]) -> dict[str, Any]:
    sanitized = dict(payload)
    sanitized["error_message"] = sanitize_public_workflow_error(
        sanitized.get("error_message")
    )
    return sanitized


@router.get("/runs", response_model=Response[PageData[dict]])
async def list_all_workflow_runs(
    team_id: list[UUID] | None = Query(None),
    workflow_id: list[UUID] | None = Query(None),
    status: list[RunStatus] | None = Query(None),
    trigger_type: list[TriggerType] | None = Query(None),
    user_id: list[UUID] | None = Query(None),
    api_key_id: UUID | None = None,
    is_debug: bool | None = Query(None),
    search: str | None = Query(None),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    current_user: User = Depends(deps.PermissionChecker("workflow:read")),
) -> Any:
    """
    List all workflow runs across workflows (admin endpoint).

    Supports filtering by:
    - team_id: Filter by team
    - workflow_id: Filter by specific workflow
    - status: Filter by run status
    - trigger_type: Filter by trigger type
    - user_id: Filter by triggered user
    - is_debug: Filter debug runs
    - search: Search workflow names
    """
    # Get workflows user has access to, honouring per-workflow visibility so
    # private workflows of other team members stay hidden (YUN-153).
    workflow_query = Workflow.all()

    if team_id:
        for current_team_id in team_id:
            await check_team_access(current_team_id, current_user)
        workflow_query = workflow_query.filter(team_id__in=team_id)

    visibility_filter = await workflow_read_visibility_filter(current_user)
    if visibility_filter is not None:
        workflow_query = workflow_query.filter(visibility_filter)

    # Apply search filter on workflows (only for non-UUID queries)
    # Note: run-level search below matches run IDs or workflow names; a
    # workflow-level name pre-filter would break run-ID lookups (no
    # workflow name contains a UUID), so it is intentionally omitted.

    accessible_workflows = await workflow_query.all()
    workflow_ids = [w.id for w in accessible_workflows]

    if not workflow_ids:
        return success(
            data={"items": [], "total": 0, "page": page, "page_size": page_size}
        )

    # Build query for runs
    query = WorkflowRun.filter(workflow_id__in=workflow_ids)

    # Apply filters
    if search_text := (search or "").strip():
        query = query.filter(
            Q(id__icontains=search_text) | Q(workflow__name__icontains=search_text)
        )
    if workflow_id:
        query = query.filter(workflow_id__in=workflow_id)
    if status:
        query = query.filter(status__in=status)
    if trigger_type:
        query = query.filter(trigger_type__in=trigger_type)
    if user_id:
        query = query.filter(triggered_by_id__in=user_id)
    if api_key_id is not None:
        query = query.filter(api_key_id=api_key_id)
    if is_debug is not None:
        query = query.filter(is_debug=is_debug)

    # Get total and paginate
    total = await query.count()
    skip = (page - 1) * page_size
    runs = (
        await query.select_related("workflow", "triggered_by")
        .order_by("-created_at")
        .offset(skip)
        .limit(page_size)
    )

    # Build response with workflow info
    items = []
    for run in runs:
        item = sanitize_workflow_run_payload(
            WorkflowRunListItem.model_validate(run).model_dump()
        )
        related_workflow = run.workflow
        item["workflow_name"] = related_workflow.name if related_workflow else None
        item["workflow_icon"] = related_workflow.icon if related_workflow else None
        item["triggered_by_name"] = (
            run.triggered_by.username if run.triggered_by else None
        )
        items.append(item)

    return success(
        data={"items": items, "total": total, "page": page, "page_size": page_size},
        msg_key="workflow_runs_fetched",
    )


@router.get("/runs/stats", response_model=Response[dict])
async def get_workflow_run_stats(
    team_id: UUID | None = Query(None),
    period: str | None = Query(None, description="Time period: 7d, 30d"),
    own_only: bool = Query(False),
    current_user: User = Depends(deps.PermissionChecker("workflow:read")),
) -> Any:
    """
    Get workflow run statistics.

    Returns:
    - total_runs: Total number of runs
    - runs_by_status: Count by status
    - runs_by_workflow: Top 10 workflows by run count
    - avg_duration_ms: Average execution duration
    """
    # Get workflows user has access to, honouring per-workflow visibility so
    # private workflows of other team members stay hidden (YUN-153).
    workflow_query = Workflow.all()

    if team_id:
        await check_team_access(team_id, current_user)
        workflow_query = workflow_query.filter(team_id=team_id)

    if own_only:
        workflow_query = workflow_query.filter(created_by=current_user)

    visibility_filter = await workflow_read_visibility_filter(current_user)
    if visibility_filter is not None:
        workflow_query = workflow_query.filter(visibility_filter)

    accessible_workflows = await workflow_query.all()
    workflow_ids = [w.id for w in accessible_workflows]

    if not workflow_ids:
        return success(
            data={
                "total_runs": 0,
                "runs_by_status": {},
                "runs_by_workflow": [],
                "avg_duration_ms": 0,
            },
            msg_key="workflow_run_stats_fetched",
        )

    start_time_utc = None
    if period in ("7d", "30d"):
        days = 30 if period == "30d" else 7
        start_time_utc = to_utc(now() - timedelta(days=days))

    # Aggregate in the database, scoped strictly to the visibility-filtered
    # ids resolved above.
    stats = await stats_sql.workflow_global_run_stats(
        workflow_ids, start_time=start_time_utc
    )
    workflow_map = {w.id: w for w in accessible_workflows}
    runs_by_workflow = []
    for top_workflow_id, count in stats["top_workflows"]:
        workflow = workflow_map.get(top_workflow_id)
        if workflow:
            runs_by_workflow.append(
                {
                    "workflow_id": str(top_workflow_id),
                    "workflow_name": workflow.name,
                    "workflow_icon": workflow.icon,
                    "count": count,
                }
            )

    return success(
        data={
            "total_runs": stats["total_runs"],
            "runs_by_status": stats["runs_by_status"],
            "runs_by_workflow": runs_by_workflow,
            "avg_duration_ms": stats["avg_duration_ms"],
        },
        msg_key="workflow_run_stats_fetched",
    )


# ============ Workflow CRUD ============


@router.get("", response_model=Response[PageData[WorkflowListItem]])
async def list_workflows(
    team_id: UUID | None = None,
    status: WorkflowStatus | None = None,
    trigger_type: TriggerType | None = None,
    visibility: str | None = None,
    keyword: str | None = None,
    own_only: bool = False,
    page: int = 1,
    page_size: int = 20,
    current_user: User = Depends(deps.PermissionChecker("workflow:read")),
) -> Any:
    """
    List workflows.
    If team_id is provided, list workflows for that team.
    Otherwise, list all workflows the user has access to.
    """
    query = Workflow.all()

    if team_id:
        await check_team_access(team_id, current_user)
        query = query.filter(team_id=team_id)

    visibility_filter = await workflow_read_visibility_filter(current_user)
    if visibility_filter is not None:
        query = query.filter(visibility_filter)

    if own_only and not current_user.is_superuser:
        query = query.filter(created_by=current_user)

    if status:
        query = query.filter(status=status)

    if trigger_type:
        query = query.filter(trigger_type=trigger_type)

    if visibility:
        query = query.filter(visibility=visibility)

    if keyword:
        query = query.filter(
            Q(name__icontains=keyword) | Q(description__icontains=keyword)
        )

    total = await query.count()
    skip = (page - 1) * page_size
    workflows = (
        await query.prefetch_related("created_by")
        .offset(skip)
        .limit(page_size)
        .order_by("-updated_at")
    )

    workflow_list = []
    for workflow in workflows:
        item = WorkflowListItem.model_validate(workflow).model_dump()
        item["created_by_name"] = (
            workflow.created_by.username if workflow.created_by else None
        )
        workflow_list.append(item)

    return success(
        data={
            "items": workflow_list,
            "total": total,
            "page": page,
            "page_size": page_size,
        }
    )


@router.post("", response_model=Response[WorkflowOut])
async def create_workflow(
    *,
    workflow_in: WorkflowCreate,
    request: Request,
    current_user: User = Depends(deps.get_current_active_user),
) -> Any:
    """Create a new workflow."""
    team = await check_team_permission(
        workflow_in.team_id,
        current_user,
        "workflow:create",
    )

    # Check for duplicate name within the same team
    existing = await Workflow.filter(
        team_id=workflow_in.team_id,
        name=workflow_in.name,
    ).first()
    if existing:
        raise BusinessError(
            code=ResponseCode.DUPLICATE_NAME,
            msg_key="workflow_name_exists",
        )

    # Create workflow with default start node (user_input)
    default_definition = {
        "nodes": [
            {
                "id": "user_input-1",
                "type": "user_input",
                "position": {"x": 250, "y": 100},
                "data": {
                    "type": "user_input",
                    "label": t("node_label_start"),
                    "config": {},
                    "parameters": [
                        {
                            "id": "query",
                            "name": "query",
                            "type": "text",
                            "required": True,
                        }
                    ],
                },
            },
        ],
        "edges": [],
        "viewport": {"x": 0, "y": 0, "zoom": 1},
    }

    workflow = await Workflow.create(
        name=workflow_in.name,
        description=workflow_in.description,
        icon=workflow_in.icon,
        visibility=workflow_in.visibility,
        team=team,
        definition=default_definition,
        variables=[],
        created_by=current_user,
    )

    await AuditLogService.log(
        user=current_user,
        action="create_workflow",
        resource_type="workflow",
        resource_id=workflow.id,
        resource_name=workflow.name,
        operation="create",
        status="success",
        request=request,
        metadata={"team_id": str(workflow_in.team_id)},
        changes={"after": AuditLogService.snapshot(workflow, "workflow")},
    )

    # Reload with relations
    workflow = await Workflow.get(id=workflow.id).prefetch_related("team", "created_by")

    return success(
        data=WorkflowOut.model_validate(workflow).model_dump(),
        msg_key="workflow_created",
    )


@router.get("/{workflow_id}", response_model=Response[WorkflowOut])
async def get_workflow(
    workflow_id: UUID,
    current_user: User = Depends(deps.PermissionChecker("workflow:read")),
) -> Any:
    """Get workflow by ID."""
    workflow = await check_workflow_access(workflow_id, current_user)
    return success(data=WorkflowOut.model_validate(workflow).model_dump())


@router.get("/{workflow_id}/stats", response_model=Response[dict])
async def get_workflow_stats(
    workflow_id: UUID,
    current_user: User = Depends(deps.PermissionChecker("workflow:read")),
) -> Any:
    """
    Get statistics for a specific workflow.

    Returns:
    - total_runs: Total number of runs
    - success_count: Number of successful runs
    - failed_count: Number of failed runs
    - timeout_count: Number of timeout runs
    - avg_duration_ms: Average execution duration
    - last_run_at: Last run timestamp
    """
    await check_workflow_access(workflow_id, current_user, require_write=True)

    # Aggregate in the database: this endpoint has no time bound, so loading
    # every historical run scaled with the workflow's whole lifetime.
    stats = await stats_sql.workflow_run_overview(workflow_id)
    last_run_at = stats["last_run_at"]

    return success(
        data={
            "total_runs": stats["total_runs"],
            "success_count": stats["success_count"],
            "failed_count": stats["failed_count"],
            "timeout_count": stats["timeout_count"],
            "avg_duration_ms": round(stats["avg_duration_ms"], 2),
            "last_run_at": last_run_at.isoformat() if last_run_at else None,
        }
    )


@router.get("/{workflow_id}/stats/trends", response_model=Response[dict])
async def get_workflow_trends(
    workflow_id: UUID,
    period: str = Query("7d", description="Time period: 7d, 30d"),
    current_user: User = Depends(deps.PermissionChecker("workflow:read")),
) -> Any:
    """
    Get workflow execution trends over time.

    Returns daily statistics for:
    - runs: Number of runs per day
    - success: Number of successful runs per day
    - failed: Number of failed runs per day
    - avgDuration: Average execution duration per day
    """
    await check_workflow_access(workflow_id, current_user, require_write=True)

    now_local = now()

    # Determine time range
    if period == "30d":
        start_time = now_local - timedelta(days=30)
        num_points = 30
    else:  # Default to 7d
        start_time = now_local - timedelta(days=7)
        num_points = 7

    start_time_utc = to_utc(start_time)

    # Bucket in the database on local-day boundaries; the previous loop
    # rescanned every loaded run once per point.
    buckets = await stats_sql.workflow_trend_buckets(
        workflow_id, start_time_utc, settings.TIMEZONE
    )

    data_points = []
    for i in range(num_points):
        point_date = (now_local - timedelta(days=num_points - i - 1)).date()
        bucket = buckets.get(datetime.combine(point_date, datetime.min.time()), {})

        data_points.append(
            {
                "date": point_date.strftime("%m/%d"),
                "runs": bucket.get("runs", 0),
                "success": bucket.get("success", 0),
                "failed": bucket.get("failed", 0),
                "avgDuration": round(bucket.get("avg_duration", 0), 2),
            }
        )

    return success(
        data={
            "period": period,
            "data": data_points,
        }
    )


@router.put("/{workflow_id}", response_model=Response[WorkflowOut])
async def update_workflow(
    *,
    workflow_id: UUID,
    workflow_in: WorkflowUpdate,
    request: Request,
    current_user: User = Depends(deps.get_current_active_user),
) -> Any:
    """Update a workflow."""
    workflow = await check_workflow_access(
        workflow_id, current_user, require_write=True
    )
    audit_before = AuditLogService.snapshot(workflow, "workflow")
    await check_team_permission(workflow.team_id, current_user, "workflow:update")

    # Check for duplicate name within the same team (exclude self)
    if workflow_in.name is not None and workflow_in.name != workflow.name:
        existing = (
            await Workflow.filter(
                team_id=workflow.team_id,
                name=workflow_in.name,
            )
            .exclude(id=workflow_id)
            .first()
        )
        if existing:
            raise BusinessError(
                code=ResponseCode.DUPLICATE_NAME,
                msg_key="workflow_name_exists",
            )

    # Update fields
    if workflow_in.name is not None:
        workflow.name = workflow_in.name
    if workflow_in.description is not None:
        workflow.description = workflow_in.description
    if workflow_in.icon is not None:
        workflow.icon = workflow_in.icon
    if workflow_in.definition is not None:
        await reject_container_approval_nodes(workflow.team_id, workflow_in.definition)
        invalid_approvers = await validate_pause_approvers(
            workflow.team_id, workflow_in.definition
        )
        if invalid_approvers:
            raise BusinessError(
                code=ResponseCode.VALIDATION_ERROR,
                msg_key="workflow_pause_invalid_approvers",
                status_code=400,
                users=", ".join(invalid_approvers[:5]),
            )
        from app.services.tool_connections import ToolConnectionService

        await ToolConnectionService.assert_definition_bindings_allowed(
            actor=current_user,
            team_id=workflow.team_id,
            definition=workflow_in.definition,
        )
        workflow.definition = workflow_in.definition
        workflow.version += 1  # Increment version on definition change
    if workflow_in.variables is not None:
        workflow.variables = workflow_in.variables
    if workflow_in.trigger_type is not None:
        workflow.trigger_type = workflow_in.trigger_type
    if workflow_in.trigger_config is not None:
        workflow.trigger_config = workflow_in.trigger_config
    if workflow_in.visibility is not None:
        workflow.visibility = WorkflowVisibility(workflow_in.visibility)
    if workflow_in.embed_config is not None:
        workflow.embed_config = workflow_in.embed_config
    if workflow_in.run_page_config is not None:
        workflow.run_page_config = workflow_in.run_page_config

    await workflow.save()

    await AuditLogService.log(
        user=current_user,
        action="update_workflow",
        resource_type="workflow",
        resource_id=workflow_id,
        resource_name=workflow.name,
        operation="update",
        status="success",
        request=request,
        metadata={"team_id": str(workflow.team_id)},
        changes=AuditLogService.build_changes(
            audit_before, AuditLogService.snapshot(workflow, "workflow")
        ),
    )

    # Reload with relations
    workflow = await Workflow.get(id=workflow_id).prefetch_related("team", "created_by")

    return success(
        data=WorkflowOut.model_validate(workflow).model_dump(),
        msg_key="workflow_updated",
    )


@router.get("/{workflow_id}/access-policy", response_model=Response[dict])
async def get_workflow_access_policy(
    workflow_id: UUID,
    current_user: User = Depends(deps.get_current_active_user),
) -> Any:
    """Read one workflow's access policy plus the caller's effective access.

    Managing a policy is an owner/team-admin action, so this deliberately does
    not require the ``edit`` operation to be allowed: otherwise a policy could
    lock every administrator out of its own configuration.
    """
    from app.schemas.workflow_access import normalize_workflow_access_policy
    from app.services.workflow_access import (
        AccessPrincipal,
        describe_effective_access,
    )

    workflow = await check_workflow_access(
        workflow_id, current_user, require_write=True, enforce_policy=False
    )
    policy = normalize_workflow_access_policy(workflow.access_policy)
    return success(
        data={
            "policy": policy.model_dump(mode="json"),
            "version": workflow.access_policy_version,
            "effective": describe_effective_access(
                workflow,
                AccessPrincipal.from_parts(
                    current_user,
                    team_role=await workflow_team_role(workflow, current_user),
                ),
            ),
        }
    )


@router.put("/{workflow_id}/access-policy", response_model=Response[dict])
async def update_workflow_access_policy(
    workflow_id: UUID,
    payload: dict,
    request: Request,
    current_user: User = Depends(deps.get_current_active_user),
) -> Any:
    """Replace one workflow's access policy.

    The body is the policy document itself; an empty ``{"operations": {}}``
    restores full inheritance of the legacy rules.
    """
    from app.schemas.workflow_access import normalize_workflow_access_policy
    from app.services.workflow_access import (
        AccessPrincipal,
        describe_effective_access,
    )

    workflow = await check_workflow_access(
        workflow_id, current_user, require_write=True, enforce_policy=False
    )
    await check_team_permission(workflow.team_id, current_user, "workflow:update")
    try:
        policy = normalize_workflow_access_policy(payload)
    except ValueError as exc:
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="workflow_access_policy_invalid",
            status_code=400,
            data={"detail": str(exc)},
        ) from exc

    audit_before = AuditLogService.snapshot(workflow, "workflow")
    workflow.access_policy = policy.model_dump(mode="json", exclude_defaults=True)
    workflow.access_policy_version = int(workflow.access_policy_version or 1) + 1
    await workflow.save()

    await AuditLogService.log(
        user=current_user,
        action="update_workflow_access_policy",
        resource_type="workflow",
        resource_id=workflow_id,
        resource_name=workflow.name,
        operation="update",
        status="success",
        request=request,
        metadata={"team_id": str(workflow.team_id)},
        changes=AuditLogService.build_changes(
            audit_before, AuditLogService.snapshot(workflow, "workflow")
        ),
    )

    return success(
        data={
            "policy": policy.model_dump(mode="json"),
            "version": workflow.access_policy_version,
            "effective": describe_effective_access(
                workflow,
                AccessPrincipal.from_parts(
                    current_user,
                    team_role=await workflow_team_role(workflow, current_user),
                ),
            ),
        },
        msg_key="workflow_access_policy_updated",
    )


@router.post("/{workflow_id}/access-policy/evaluate", response_model=Response[dict])
async def evaluate_workflow_access_policy(
    workflow_id: UUID,
    current_user: User = Depends(deps.get_current_active_user),
    user_id: UUID | None = Query(default=None),
    api_key_id: UUID | None = Query(default=None),
) -> Any:
    """Preview the policy for one principal without changing anything."""
    from app.models.api_key import APIKey
    from app.models.user import User as UserModel
    from app.services.workflow_access import (
        AccessPrincipal,
        describe_effective_access,
    )

    workflow = await check_workflow_access(
        workflow_id, current_user, require_write=True, enforce_policy=False
    )

    target_user = current_user
    if user_id is not None:
        found_user = await UserModel.get_or_none(id=user_id)
        if found_user is None:
            raise BusinessError(
                code=ResponseCode.NOT_FOUND,
                msg_key="user_not_found",
                status_code=404,
            )
        target_user = found_user
    target_key = (
        await APIKey.get_or_none(id=api_key_id) if api_key_id is not None else None
    )
    if api_key_id is not None and target_key is None:
        raise BusinessError(
            code=ResponseCode.NOT_FOUND,
            msg_key="api_key_not_found",
            status_code=404,
        )

    team_role = None
    if workflow.team_id:
        from app.models.user import TeamMember

        target_member = await TeamMember.filter(
            team_id=workflow.team_id, user_id=target_user.id
        ).first()
        team_role = str(target_member.role) if target_member is not None else None

    # The preview reports the policy answer; it never runs or mutates anything.
    decision_principal = AccessPrincipal.from_parts(
        target_user, team_role=team_role, api_key=target_key
    )
    effective = describe_effective_access(workflow, decision_principal)

    return success(
        data={
            "operations": effective,
            "principal": {
                "user_id": str(target_user.id),
                "team_role": team_role,
                "api_key_id": str(target_key.id) if target_key else None,
            },
        }
    )


@router.delete("/{workflow_id}", response_model=Response[dict])
async def delete_workflow(
    workflow_id: UUID,
    request: Request,
    current_user: User = Depends(deps.PermissionChecker("workflow:delete")),
) -> Any:
    """Delete a workflow and all its runs."""
    workflow = await check_workflow_access(
        workflow_id, current_user, require_write=True, operation="delete"
    )

    workflow_name = workflow.name
    audit_before = AuditLogService.snapshot(workflow, "workflow")

    # Delete workflow (cascades to runs and node executions)
    await workflow.delete()

    await AuditLogService.log(
        user=current_user,
        action="delete_workflow",
        resource_type="workflow",
        resource_id=workflow_id,
        resource_name=workflow_name,
        operation="delete",
        status="success",
        request=request,
        changes={"before": audit_before},
    )

    return success(data={"id": str(workflow_id)}, msg_key="workflow_deleted")


@router.post("/{workflow_id}/publish", response_model=Response[WorkflowOut])
async def publish_workflow(
    workflow_id: UUID,
    request: Request,
    current_user: User = Depends(deps.PermissionChecker("workflow:publish")),
) -> Any:
    """Publish a workflow and save a version snapshot."""
    workflow = await check_workflow_access(
        workflow_id, current_user, require_write=True, operation="publish"
    )
    audit_before = AuditLogService.snapshot(workflow, "workflow")

    # Check if this version already has a snapshot
    existing_version = await WorkflowVersion.filter(
        workflow_id=workflow_id, version=workflow.version
    ).first()

    # Save version snapshot on publish (if not already saved)
    if not existing_version:
        await WorkflowVersion.create(
            workflow_id=workflow_id,
            version=workflow.version,
            definition=workflow.definition,
            variables=workflow.variables,
            trigger_type=workflow.trigger_type,
            trigger_config=workflow.trigger_config,
            description=t("workflow_published_version_desc"),
            created_by=current_user,
        )

    workflow.status = WorkflowStatus.PUBLISHED
    await workflow.save()

    await AuditLogService.log(
        user=current_user,
        action="publish_workflow",
        resource_type="workflow",
        resource_id=workflow_id,
        resource_name=workflow.name,
        operation="update",
        status="success",
        request=request,
        changes=AuditLogService.build_changes(
            audit_before, AuditLogService.snapshot(workflow, "workflow")
        ),
    )

    return success(
        data=WorkflowOut.model_validate(workflow).model_dump(),
        msg_key="workflow_published",
    )


@router.post("/{workflow_id}/unpublish", response_model=Response[WorkflowOut])
async def unpublish_workflow(
    workflow_id: UUID,
    request: Request,
    current_user: User = Depends(deps.PermissionChecker("workflow:publish")),
) -> Any:
    """Unpublish a workflow."""
    workflow = await check_workflow_access(
        workflow_id, current_user, require_write=True, operation="publish"
    )
    audit_before = AuditLogService.snapshot(workflow, "workflow")

    workflow.status = WorkflowStatus.DRAFT
    await workflow.save()

    await AuditLogService.log(
        user=current_user,
        action="unpublish_workflow",
        resource_type="workflow",
        resource_id=workflow_id,
        resource_name=workflow.name,
        operation="update",
        status="success",
        request=request,
        changes=AuditLogService.build_changes(
            audit_before, AuditLogService.snapshot(workflow, "workflow")
        ),
    )

    return success(
        data=WorkflowOut.model_validate(workflow).model_dump(),
        msg_key="workflow_unpublished",
    )


@router.post("/{workflow_id}/duplicate", response_model=Response[WorkflowOut])
async def duplicate_workflow(
    workflow_id: UUID,
    request: Request,
    current_user: User = Depends(deps.get_current_active_user),
) -> Any:
    """Duplicate a workflow."""
    workflow = await check_workflow_access(
        workflow_id, current_user, require_write=True
    )
    await check_team_permission(workflow.team_id, current_user, "workflow:create")

    from app.services.tool_connections import ToolConnectionService

    await ToolConnectionService.assert_definition_bindings_allowed(
        actor=current_user,
        team_id=workflow.team_id,
        definition=workflow.definition,
    )

    # Create a copy
    new_workflow = await Workflow.create(
        name=t("workflow_copy_suffix", name=workflow.name),
        description=workflow.description,
        icon=workflow.icon,
        team_id=workflow.team_id,
        definition=workflow.definition,
        variables=workflow.variables,
        status=WorkflowStatus.DRAFT,
        trigger_type=workflow.trigger_type,
        trigger_config=workflow.trigger_config,
        visibility=WorkflowVisibility.PRIVATE,  # Copy is always private
        created_by=current_user,
    )

    await AuditLogService.log(
        user=current_user,
        action="duplicate_workflow",
        resource_type="workflow",
        resource_id=new_workflow.id,
        resource_name=new_workflow.name,
        operation="create",
        status="success",
        request=request,
        metadata={
            "source_workflow_id": str(workflow_id),
            "source_workflow_name": workflow.name,
        },
        changes={"after": AuditLogService.snapshot(new_workflow, "workflow")},
    )

    # Reload with relations
    new_workflow = await Workflow.get(id=new_workflow.id).prefetch_related(
        "team", "created_by"
    )

    return success(
        data=WorkflowOut.model_validate(new_workflow).model_dump(),
        msg_key="workflow_duplicated",
    )


@router.post("/{workflow_id}/regenerate-webhook-token", response_model=Response[dict])
async def regenerate_webhook_token(
    workflow_id: UUID,
    request: Request,
    current_user: User = Depends(deps.get_current_active_user),
) -> Any:
    """Regenerate webhook token for a workflow."""
    workflow = await check_workflow_access(
        workflow_id, current_user, require_write=True
    )
    audit_before = AuditLogService.snapshot(workflow, "workflow")
    await check_team_permission(workflow.team_id, current_user, "workflow:update")

    workflow.webhook_token = secrets.token_urlsafe(32)
    await workflow.save()

    await AuditLogService.log(
        user=current_user,
        action="regenerate_webhook_token",
        resource_type="workflow",
        resource_id=workflow_id,
        resource_name=workflow.name,
        operation="update",
        status="success",
        request=request,
        changes=AuditLogService.build_changes(
            audit_before, AuditLogService.snapshot(workflow, "workflow")
        ),
    )

    return success(
        data={"webhook_token": workflow.webhook_token},
        msg_key="webhook_token_regenerated",
    )


# ============ Webhook API (Public) ============


async def _authorize_workflow_webhook(webhook_token: str, authorization: str | None):
    # Verify API key is provided
    if not authorization:
        raise BusinessError(
            code=ResponseCode.UNAUTHORIZED,
            msg_key="api_key_required",
            status_code=401,
        )

    # Extract API key from Authorization header
    api_key_str = None
    if authorization.startswith("Bearer "):
        api_key_str = authorization[7:]
    else:
        api_key_str = authorization

    # Verify it's an API key (starts with clou_)
    if not api_key_str or not api_key_str.startswith("clou_"):
        raise BusinessError(
            code=ResponseCode.UNAUTHORIZED,
            msg_key="invalid_api_key_format",
            status_code=401,
        )

    # Authenticate API key and get user
    try:
        user, api_key = await deps._authenticate_api_key(api_key_str)
    except BusinessError:
        raise
    except Exception as e:
        logger.exception(f"API key authentication error: {e}")
        raise BusinessError(
            code=ResponseCode.UNAUTHORIZED,
            msg_key="api_key_authentication_failed",
            status_code=401,
        )

    # Find workflow by webhook token using constant-time comparison
    workflow = (
        await Workflow.filter(webhook_token__isnull=False)
        .prefetch_related("team")
        .all()
    )

    matched_workflow = None
    for wf in workflow:
        if wf.webhook_token and secrets.compare_digest(wf.webhook_token, webhook_token):
            matched_workflow = wf
            break

    if not matched_workflow:
        raise BusinessError(
            code=ResponseCode.FORBIDDEN,
            msg_key="invalid_webhook_token",
            status_code=403,
        )

    # Verify workflow is published
    if matched_workflow.status != WorkflowStatus.PUBLISHED:
        raise BusinessError(
            code=ResponseCode.FORBIDDEN,
            msg_key="workflow_not_published",
            status_code=403,
        )

    # Verify webhook trigger is enabled
    if matched_workflow.trigger_type != TriggerType.WEBHOOK:
        raise BusinessError(
            code=ResponseCode.FORBIDDEN,
            msg_key="webhook_trigger_disabled",
            status_code=403,
        )

    # Verify API key has permission to access this workflow
    if api_key:
        # Get workflows this API key can access
        allowed_workflows = await api_key.workflows.all()
        allowed_workflow_ids = [wf.id for wf in allowed_workflows]

        # If API key has specific workflow restrictions, check permission
        if allowed_workflow_ids and matched_workflow.id not in allowed_workflow_ids:
            raise BusinessError(
                code=ResponseCode.FORBIDDEN,
                msg_key="api_key_no_workflow_access",
                status_code=403,
            )

    # A webhook caller has no team role and no gate audience, so a policy that
    # restricts ``run`` also closes this entry point. That is the point: an
    # administrator who limits a workflow to named roles is also saying it must
    # not be reachable by an unauthenticated trigger.
    from app.services.workflow_access import ensure_workflow_operation

    webhook_user = getattr(api_key, "user", None) if api_key else None
    await ensure_workflow_operation(
        matched_workflow, "run", user=webhook_user, api_key=api_key
    )
    return matched_workflow, user, api_key


@router.post("/webhook/{webhook_token}/upload/file", response_model=Response[dict])
async def upload_workflow_webhook_file(
    webhook_token: str,
    request: Request,
    file: UploadFile = File(...),
    authorization: str | None = Header(None),
) -> Any:
    """Upload one file for a workflow webhook using its execution API key."""
    from app.api.v1.endpoints.upload import _store_uploaded_file

    workflow, user, api_key = await _authorize_workflow_webhook(
        webhook_token, authorization
    )
    return await _store_uploaded_file(
        request,
        file,
        "workflow-attachments",
        user,
        api_key=api_key,
        workflow_id=workflow.id,
    )


@router.post("/webhook/{webhook_token}", response_model=Response[dict])
async def trigger_workflow_webhook(
    webhook_token: str,
    inputs: dict[str, Any],
    authorization: str | None = Header(None),
) -> Any:
    """Trigger a workflow with an API key and return its run ID and stream URL."""
    from app.services.workflow.uploaded_files import resolve_workflow_uploads
    from app.tasks.workflow import run_workflow_task

    matched_workflow, user, api_key = await _authorize_workflow_webhook(
        webhook_token, authorization
    )
    normalized_inputs = normalize_webhook_inputs(inputs)
    assets = await resolve_workflow_uploads(
        matched_workflow.id,
        api_key.id if api_key is not None else None,
        (
            item
            for value in normalized_inputs.values()
            for item in (value if isinstance(value, list) else (value,))
            if isinstance(item, str)
        ),
    )

    try:
        # Provenance comes from the authenticated surface, never from the body:
        # an API-key call must bind grants to this key, not to the workflow.
        from app.services.workflow.execution_origin import (
            ORIGIN_SNAPSHOT_KEY,
            api_key_origin,
            origin_snapshot,
            workflow_origin,
        )

        origin = (
            api_key_origin(api_key.id)
            if api_key is not None
            else workflow_origin(matched_workflow.id)
        )

        # Create run record with authenticated user
        run = await WorkflowRun.create(
            workflow_id=matched_workflow.id,
            trigger_type=TriggerType.WEBHOOK,
            triggered_by_id=user.id,  # Record the API key owner as caller
            # The exact credential travels with the run: run history for API
            # keys is bound to it, never to the owner's app sessions.
            api_key_id=api_key.id if api_key is not None else None,
            is_debug=False,
            status=RunStatus.PENDING,
            inputs=normalized_inputs,
            context_snapshot={ORIGIN_SNAPSHOT_KEY: origin_snapshot(origin)},
        )
        if assets:
            from app.models.asset import AssetScopeType
            from app.services.asset import asset_service

            for asset in assets:
                await asset_service.get_or_create_ref(
                    scope_type=AssetScopeType.WORKFLOW_RUN, scope_id=run.id, asset=asset
                )
        from app.services.observability_v2 import record_workflow_submission

        await record_workflow_submission(run, matched_workflow)

        # Submit to Celery for background execution
        run_workflow_task.delay(
            run_id=str(run.id),
            workflow_id=str(matched_workflow.id),
            inputs=normalized_inputs,
            user_id=str(user.id),  # Pass user ID for execution context
            team_id=str(matched_workflow.team_id) if matched_workflow.team_id else None,
        )

        return success(
            data={
                "run_id": str(run.id),
                "status": "pending",
                "stream_url": f"/api/v1/workflows/runs/{run.id}/stream",
            },
            msg_key="workflow_triggered",
        )

    except Exception as e:
        logger.exception(f"Webhook execution error: {e}")
        raise BusinessError(
            code=ResponseCode.INTERNAL_ERROR,
            msg_key="workflow_execution_error",
        )


# ============ Workflow Execution ============


@router.post("/{workflow_id}/run", response_model=Response[dict])
async def run_workflow(
    workflow_id: UUID,
    run_request: WorkflowRunRequest,
    request: Request,
    current_user: User = Depends(deps.PermissionChecker("workflow:run")),
) -> Any:
    """
    Run a workflow with the given inputs.

    Returns the run ID. Use GET /runs/{run_id}/stream for streaming output.
    """
    from app.tasks.workflow import run_workflow_task

    workflow = await check_workflow_access(workflow_id, current_user, operation="run")

    # Check if workflow is published
    if workflow.status != WorkflowStatus.PUBLISHED:
        raise BusinessError(
            code=ResponseCode.FORBIDDEN,
            msg_key="workflow_not_published",
            status_code=403,
        )

    try:
        # Create run record first. Provenance is server-derived: this route is
        # the workflow surface regardless of the workflow's configured trigger.
        from app.services.workflow.execution_origin import (
            ORIGIN_SNAPSHOT_KEY,
            origin_snapshot,
            workflow_origin,
        )

        run = await WorkflowRun.create(
            workflow_id=workflow_id,
            trigger_type=workflow.trigger_type,
            triggered_by_id=current_user.id,
            is_debug=False,
            status=RunStatus.PENDING,
            inputs=run_request.inputs,
            context_snapshot={
                ORIGIN_SNAPSHOT_KEY: origin_snapshot(workflow_origin(workflow_id))
            },
        )
        from app.services.observability_v2 import record_workflow_submission

        await record_workflow_submission(run, workflow)

        # Submit to Celery for background execution
        run_workflow_task.delay(
            run_id=str(run.id),
            workflow_id=str(workflow_id),
            inputs=run_request.inputs,
            user_id=str(current_user.id),
            team_id=str(workflow.team_id) if workflow.team_id else None,
        )

        await AuditLogService.log(
            user=current_user,
            action="run_workflow",
            resource_type="workflow_run",
            resource_id=run.id,
            resource_name=workflow.name,
            operation="create",
            status="success",
            request=request,
            metadata={"workflow_id": str(workflow_id), "is_debug": False},
        )

        return success(
            data={
                "run_id": str(run.id),
                "stream_url": f"/api/v1/workflows/runs/{run.id}/stream",
            },
            msg_key="workflow_run_started",
        )

    except Exception as e:
        logger.exception(f"Workflow execution error: {e}")
        raise BusinessError(
            code=ResponseCode.INTERNAL_ERROR,
            msg_key="workflow_execution_error",
        )


@router.post("/{workflow_id}/debug", response_model=Response[dict])
async def debug_workflow(
    workflow_id: UUID,
    run_request: WorkflowRunRequest,
    request: Request,
    current_user: User = Depends(deps.PermissionChecker("workflow:run")),
) -> Any:
    """
    Run a workflow in debug mode (uses current draft, not published version).

    Returns the run ID. Use GET /runs/{run_id}/stream for streaming output.
    """
    from app.tasks.workflow import run_workflow_task

    # The draft editor still requires write access, and a debug run is a run, so
    # the policy's ``run`` operation applies here too. Without it a policy that
    # denies ``run`` but allows ``edit`` could execute the workflow anyway.
    workflow = await check_workflow_access(
        workflow_id, current_user, require_write=True, operation="run"
    )

    try:
        # Debug runs are still the workflow surface, not the configured trigger.
        from app.services.workflow.execution_origin import (
            ORIGIN_SNAPSHOT_KEY,
            origin_snapshot,
            workflow_origin,
        )

        run = await WorkflowRun.create(
            workflow_id=workflow_id,
            trigger_type=workflow.trigger_type,
            triggered_by_id=current_user.id,
            is_debug=True,
            status=RunStatus.PENDING,
            inputs=run_request.inputs,
            context_snapshot={
                ORIGIN_SNAPSHOT_KEY: origin_snapshot(workflow_origin(workflow_id))
            },
        )
        from app.services.observability_v2 import record_workflow_submission

        await record_workflow_submission(run, workflow)

        # Submit to Celery for background execution
        run_workflow_task.delay(
            run_id=str(run.id),
            workflow_id=str(workflow_id),
            inputs=run_request.inputs,
            user_id=str(current_user.id),
            team_id=str(workflow.team_id) if workflow.team_id else None,
            is_debug=True,
        )

        await AuditLogService.log(
            user=current_user,
            action="debug_workflow",
            resource_type="workflow_run",
            resource_id=run.id,
            resource_name=workflow.name,
            operation="create",
            status="success",
            request=request,
            metadata={"workflow_id": str(workflow_id), "is_debug": True},
        )

        return success(
            data={
                "run_id": str(run.id),
                "stream_url": f"/api/v1/workflows/runs/{run.id}/stream",
            },
            msg_key="workflow_debug_started",
        )

    except Exception as e:
        logger.exception(f"Workflow debug error: {e}")
        raise BusinessError(
            code=ResponseCode.INTERNAL_ERROR,
            msg_key="workflow_execution_error",
        )


@router.get("/runs/{run_id}/stream")
async def stream_workflow_run(
    run_id: UUID,
    from_sequence: int = 0,
    auth_result: Any = Depends(deps.get_current_user_or_api_key_optional),
) -> StreamingResponse:
    """
    Stream workflow execution events via SSE (Server-Sent Events).

    Query params:
    - from_sequence: Resume from this sequence number (for reconnection)

    Event types:
    - workflow_start: Workflow execution started
    - workflow_complete: Workflow completed successfully
    - workflow_error: Workflow failed
    - node_start: Node execution started
    - node_complete: Node completed
    - node_error: Node failed
    - node_skip: Node skipped (branch not taken)
    - token: LLM token stream
    - output: Final output

    A request made with an API key is bound to that exact credential: another
    key of the same owner, the owner's app session and unauthenticated callers
    cannot replay the run.
    """
    from app.services.workflow.stream import stream_to_sse

    # Verify access to the run
    run = await WorkflowRun.filter(id=run_id).prefetch_related("workflow").first()
    if not run:
        raise BusinessError(
            code=ResponseCode.NOT_FOUND,
            msg_key="workflow_run_not_found",
            status_code=404,
        )
    if run.workflow_id is None:
        raise BusinessError(
            code=ResponseCode.NOT_FOUND,
            msg_key="workflow_not_found",
            status_code=404,
        )

    current_user, api_key = split_run_principal(auth_result)
    if api_key is not None:
        if not api_key_may_read_run(run, api_key):
            raise run_not_found_error()
        await deps.check_api_key_workflow_access(api_key, run.workflow_id)
        # The policy's view gate may name this exact key, so evaluate it with the
        # credential; a key audience is unreachable through the user alone.
        await check_workflow_access(run.workflow_id, current_user, api_key=api_key)
    else:
        if (
            getattr(run, "api_key_origin_unknown", False)
            or getattr(run, "api_key_id", None) is not None
        ):
            raise run_not_found_error()
        if not current_user:
            raise BusinessError(
                code=ResponseCode.UNAUTHORIZED,
                msg_key="unauthorized",
                status_code=401,
            )
        if run.triggered_by_id != current_user.id:
            raise run_not_found_error()
        await check_workflow_access(run.workflow_id, current_user)

    async def event_generator():
        async for event in stream_to_sse(str(run_id), from_sequence):
            yield event

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.post("/runs/{run_id}/cancel", response_model=Response[dict])
async def cancel_workflow_run(
    run_id: UUID,
    request: Request,
    current_user: User = Depends(deps.PermissionChecker("workflow:run")),
) -> Any:
    """Cancel a running workflow."""
    from app.services.workflow import WorkflowOrchestrator

    run = await WorkflowRun.filter(id=run_id).prefetch_related("workflow").first()
    if not run:
        raise BusinessError(
            code=ResponseCode.NOT_FOUND,
            msg_key="workflow_run_not_found",
            status_code=404,
        )
    if run.workflow_id is None:
        raise BusinessError(
            code=ResponseCode.NOT_FOUND,
            msg_key="workflow_not_found",
            status_code=404,
        )

    await check_workflow_access(run.workflow_id, current_user, require_write=True)

    orchestrator = WorkflowOrchestrator()
    cancelled = await orchestrator.cancel(str(run_id))

    await AuditLogService.log(
        user=current_user,
        action="cancel_workflow_run",
        resource_type="workflow_run",
        resource_id=run_id,
        resource_name=str(run_id),
        operation="update",
        status="success",
        request=request,
        metadata={"workflow_id": str(run.workflow_id), "cancelled": cancelled},
    )

    if cancelled:
        return success(data={"cancelled": True}, msg_key="workflow_run_cancelled")
    else:
        return success(
            data={"cancelled": False}, msg_key="workflow_run_not_cancellable"
        )


@router.post(
    "/{workflow_id}/runs/{run_id}/pause-requests/{pause_request_id}/submit",
    response_model=Response[dict],
)
async def submit_workflow_pause_request(
    workflow_id: UUID,
    run_id: UUID,
    pause_request_id: UUID,
    submission: PauseRequestSubmitRequest,
    request: Request,
    current_user: User = Depends(deps.PermissionChecker("workflow:run")),
) -> Any:
    """
    Submit external variables to a paused workflow and dispatch its resume.

    Approval mode uses this same path with values.decision set to approved or
    rejected, which keeps approval audit data and generic human input unified.
    """
    from app.tasks.workflow import resume_workflow_task

    try:
        workflow = await check_workflow_access(workflow_id, current_user)
    except BusinessError as error:
        # Configured approvers can be team members without private-workflow
        # owner access. Defer that rejection until pause authority is known.
        workflow = await Workflow.filter(id=workflow_id).first()
        if not workflow:
            raise error
        workflow_access_error: BusinessError | None = error
    else:
        workflow_access_error = None
    run = await WorkflowRun.filter(id=run_id, workflow_id=workflow_id).first()
    if not run:
        raise BusinessError(
            code=ResponseCode.NOT_FOUND,
            msg_key="workflow_run_not_found",
            status_code=404,
        )
    if run.status != RunStatus.WAITING:
        raise BusinessError(
            code=ResponseCode.BAD_REQUEST,
            msg_key="workflow_run_not_waiting",
            status_code=409,
        )

    pause_request = await WorkflowPauseRequest.filter(
        id=pause_request_id,
        run_id=run_id,
        workflow_id=workflow_id,
    ).first()
    if not pause_request:
        raise BusinessError(
            code=ResponseCode.NOT_FOUND,
            msg_key="workflow_pause_request_not_found",
            status_code=404,
        )
    if pause_request.status == PauseRequestStatus.SUBMITTED:
        # The resume task may have been lost (worker restart, broker hiccup)
        # after the atomic PENDING->SUBMITTED transition. Let the approver
        # re-dispatch it without re-submitting values; the task itself only
        # resumes runs still in WAITING, so repeated dispatches are harmless.
        if run.status != RunStatus.WAITING:
            raise BusinessError(
                code=ResponseCode.BAD_REQUEST,
                msg_key="workflow_pause_request_not_pending",
                status_code=409,
            )
        config = get_pause_request_config(run, pause_request) or {}
        approver_ids = await resolve_pause_approver_ids(workflow, config)
        if not current_user.is_superuser and current_user.id not in approver_ids:
            if workflow_access_error is not None:
                raise workflow_access_error
            raise BusinessError(
                code=ResponseCode.FORBIDDEN,
                msg_key="workflow_pause_not_approver",
                status_code=403,
            )
        resume_workflow_task.delay(str(run.id))
        await remove_pause_pending_notifications(pause_request.id)
        return success(
            data={
                "pause_request_id": str(pause_request.id),
                "status": PauseRequestStatus.SUBMITTED.value,
            },
            msg_key="workflow_pause_submitted",
        )

    if pause_request.status != PauseRequestStatus.PENDING:
        raise BusinessError(
            code=ResponseCode.BAD_REQUEST,
            msg_key="workflow_pause_request_not_pending",
            status_code=409,
        )

    config = get_pause_request_config(run, pause_request) or {}
    if not config or not pause_submission_is_valid(
        config, pause_request.mode, submission.values
    ):
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="workflow_pause_invalid_values",
            status_code=400,
        )

    # Configured approvers (or the owner/admin fallback) are the only
    # submitters; superusers keep the administrative override.
    approver_ids = await resolve_pause_approver_ids(workflow, config)
    if not current_user.is_superuser and current_user.id not in approver_ids:
        if workflow_access_error is not None:
            raise workflow_access_error
        raise BusinessError(
            code=ResponseCode.FORBIDDEN,
            msg_key="workflow_pause_not_approver",
            status_code=403,
        )

    # Require-all approvals (approval mode): every approver submits their own
    # decision, recorded per approver; the request resolves (resumes the run)
    # once all of them approved or any one rejected.
    require_all = pause_request.mode == "approval" and bool(
        config.get("requireAllApprovals")
    )
    if require_all:
        async with in_transaction() as connection:
            locked_run = (
                await WorkflowRun.filter(
                    id=run.id,
                    status=RunStatus.WAITING,
                )
                .using_db(connection)
                .select_for_update()
                .first()
            )
            locked_request = (
                await WorkflowPauseRequest.filter(
                    id=pause_request.id,
                    status=PauseRequestStatus.PENDING,
                )
                .using_db(connection)
                .select_for_update()
                .first()
            )
            if not locked_run or not locked_request:
                raise BusinessError(
                    code=ResponseCode.BAD_REQUEST,
                    msg_key="workflow_pause_request_not_pending",
                    status_code=409,
                )

            approvals = list(locked_request.approvals or [])
            if any(
                str(item.get("approver_id")) == str(current_user.id)
                for item in approvals
            ):
                raise BusinessError(
                    code=ResponseCode.BAD_REQUEST,
                    msg_key="workflow_pause_already_submitted",
                    status_code=409,
                )
            decision = submission.values.get("decision")
            approvals.append(
                {
                    "approver_id": str(current_user.id),
                    "decision": decision,
                    "comment": submission.comment,
                    "submitted_at": now().isoformat(),
                }
            )
            rejected = decision == "rejected"
            all_approved = not rejected and all(
                str(uid) in {str(item.get("approver_id")) for item in approvals}
                for uid in approver_ids
            )
            resolved = rejected or all_approved
            update_values: dict[str, Any] = {"approvals": approvals}
            if resolved:
                update_values.update(
                    status=PauseRequestStatus.SUBMITTED,
                    values=submission.values,
                    comment=submission.comment,
                    submitted_by_id=current_user.id,
                    submitted_at=now(),
                )
            await (
                WorkflowPauseRequest.filter(id=locked_request.id)
                .using_db(connection)
                .update(**update_values)
            )

        await remove_pause_pending_notification_for(pause_request.id, current_user.id)
        await AuditLogService.log(
            user=current_user,
            action="submit_workflow_pause_request",
            resource_type="workflow_pause_request",
            resource_id=pause_request.id,
            resource_name=pause_request.node_name,
            operation="update",
            status="success",
            request=request,
            metadata={
                "workflow_id": str(workflow.id),
                "run_id": str(run.id),
                "node_id": pause_request.node_id,
                "mode": pause_request.mode,
                "decision": decision,
                "require_all": True,
            },
        )
        if not resolved:
            return success(
                data={
                    "pause_request_id": str(pause_request.id),
                    "status": PauseRequestStatus.PENDING.value,
                },
                msg_key="workflow_pause_submitted_partial",
            )

        resume_workflow_task.delay(str(run.id))
        await remove_pause_pending_notifications(pause_request.id)
        return success(
            data={
                "pause_request_id": str(pause_request.id),
                "status": PauseRequestStatus.SUBMITTED.value,
            },
            msg_key="workflow_pause_submitted",
        )

    # Conditional update makes duplicate submissions a conflict: only the
    # first caller transitions PENDING -> SUBMITTED and dispatches resume.
    updated = await WorkflowPauseRequest.filter(
        id=pause_request.id,
        status=PauseRequestStatus.PENDING,
    ).update(
        status=PauseRequestStatus.SUBMITTED,
        values=submission.values,
        comment=submission.comment,
        submitted_by_id=current_user.id,
        submitted_at=now(),
    )
    if updated != 1:
        raise BusinessError(
            code=ResponseCode.BAD_REQUEST,
            msg_key="workflow_pause_request_not_pending",
            status_code=409,
        )

    resume_workflow_task.delay(str(run.id))
    # The approval is handled: drop the one-shot pending notifications so the
    # notification center stops showing an actionable approve/reject state.
    await remove_pause_pending_notifications(pause_request.id)
    await AuditLogService.log(
        user=current_user,
        action="submit_workflow_pause_request",
        resource_type="workflow_pause_request",
        resource_id=pause_request.id,
        resource_name=pause_request.node_name,
        operation="update",
        status="success",
        request=request,
        metadata={
            "workflow_id": str(workflow.id),
            "run_id": str(run.id),
            "node_id": pause_request.node_id,
            "mode": pause_request.mode,
        },
    )
    return success(
        data={
            "pause_request_id": str(pause_request.id),
            "status": PauseRequestStatus.SUBMITTED.value,
        },
        msg_key="workflow_pause_submitted",
    )


@router.get(
    "/{workflow_id}/runs/{run_id}/pause-request",
    response_model=Response[dict],
)
async def get_pending_workflow_pause_request(
    workflow_id: UUID,
    run_id: UUID,
    current_user: User = Depends(deps.PermissionChecker("workflow:run")),
) -> Any:
    """Return the pending external-input request for a waiting run, if any."""
    try:
        workflow = await check_workflow_access(workflow_id, current_user)
    except BusinessError as error:
        workflow = await Workflow.filter(id=workflow_id).first()
        if not workflow:
            raise error
        workflow_access_error: BusinessError | None = error
    else:
        workflow_access_error = None
    run = await WorkflowRun.filter(id=run_id, workflow_id=workflow_id).first()
    if not run:
        raise BusinessError(
            code=ResponseCode.NOT_FOUND,
            msg_key="workflow_run_not_found",
            status_code=404,
        )

    await run.fetch_related("workflow", "triggered_by")
    workflow_name = run.workflow.name if run.workflow else None
    triggered_by_name = run.triggered_by.username if run.triggered_by else None

    pause_request = (
        await WorkflowPauseRequest.filter(
            run_id=run_id,
            workflow_id=workflow_id,
            status=PauseRequestStatus.PENDING,
        )
        .order_by("-created_at")
        .first()
    )
    if not pause_request:
        return success(data={"pause_request": None})

    config = get_pause_request_config(run, pause_request) or {}
    approver_ids = await resolve_pause_approver_ids(workflow, config)

    # Approvals are bound to a personnel list: users outside it neither see
    # the request nor its contents (the submit endpoint already rejects them).
    # Returning null (the same shape as "no request") avoids leaking that a
    # pending approval exists.
    if not current_user.is_superuser and current_user.id not in approver_ids:
        if workflow_access_error is not None:
            raise workflow_access_error
        return success(data={"pause_request": None})

    approver_users = {
        str(user.id): user for user in await User.filter(id__in=approver_ids)
    }
    approver_names = [
        approver_users[str(uid)].username
        for uid in approver_ids
        if str(uid) in approver_users
    ]
    require_all = pause_request.mode == "approval" and bool(
        config.get("requireAllApprovals")
    )
    approval_records = getattr(pause_request, "approvals", None) or []
    already_submitted = any(
        str(item.get("approver_id")) == str(current_user.id)
        for item in approval_records
    )
    approvals = [
        {
            "approver_id": item.get("approver_id"),
            "username": (
                approver_users.get(str(item.get("approver_id"))).username
                if str(item.get("approver_id")) in approver_users
                else None
            ),
            "decision": item.get("decision"),
            "comment": item.get("comment"),
            "submitted_at": item.get("submitted_at"),
        }
        for item in approval_records
    ]
    raw_variables = config.get("inputVariables", [])
    input_variables = [
        {
            "name": variable.get("name", ""),
            "label": variable.get("label") or variable.get("name", ""),
            "type": variable.get("type", "text"),
            "required": bool(variable.get("required", False)),
            "default": (
                variable.get("defaultValue")
                if variable.get("defaultValue") not in (None, "")
                else None
            ),
            "description": variable.get("description"),
            "options": variable.get("options"),
            "fileConfig": variable.get("fileConfig"),
        }
        for variable in raw_variables
        if isinstance(variable, dict) and isinstance(variable.get("name"), str)
    ]
    return success(
        data={
            "pause_request": {
                "id": str(pause_request.id),
                "node_id": pause_request.node_id,
                "node_name": pause_request.node_name,
                "mode": pause_request.mode,
                "title": config.get("title")
                if isinstance(config.get("title"), str)
                else "",
                "workflow_name": workflow_name,
                "triggered_by_name": triggered_by_name,
                "triggered_at": run.started_at
                if run.started_at is not None
                else run.created_at,
                # An empty resolved description stays empty (never fall back to
                # the raw {{var}} template); only legacy NULL rows fall back to
                # the snapshotted config text.
                "description": (
                    pause_request.description
                    if pause_request.description is not None
                    else (
                        config.get("description")
                        if isinstance(config.get("description"), str)
                        else ""
                    )
                ),
                "input_variables": input_variables,
                "approver_ids": [str(uid) for uid in approver_ids],
                "approver_names": approver_names,
                "require_all": require_all,
                "approvals": approvals,
                "already_submitted": already_submitted,
                "can_submit": (
                    current_user.is_superuser or current_user.id in approver_ids
                )
                and not already_submitted,
            }
        }
    )


# ============ Workflow Runs ============


@router.get(
    "/{workflow_id}/runs/mine",
    response_model=Response[PageData[WorkflowRunListItem]],
)
async def list_my_workflow_runs(
    workflow_id: UUID,
    status: RunStatus | None = None,
    search: str | None = Query(None),
    created_after: datetime | None = Query(None),
    created_before: datetime | None = Query(None),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    auth_result: Any = Depends(get_run_history_principal),
) -> Any:
    """List the caller's own runs of a published workflow.

    A JWT session sees the runs it started from the app; an API key sees exactly
    the runs that key created. Orchestration logs are the endpoint that shows
    every source (see ``app.api.workflow_run_access``).
    """
    current_user, api_key = split_run_principal(auth_result)
    await check_workflow_access(workflow_id, current_user, api_key=api_key)
    await deps.check_api_key_workflow_access(api_key, workflow_id)

    scope = run_history_filter(current_user, api_key)
    if scope is None:
        return success(
            data={"items": [], "total": 0, "page": page, "page_size": page_size}
        )

    query = WorkflowRun.filter(workflow_id=workflow_id, is_debug=False, **scope)
    if status:
        query = query.filter(status=status)
    if search_text := (search or "").strip():
        try:
            query = query.filter(id=UUID(search_text))
        except ValueError:
            query = query.filter(id__isnull=True)
    if created_after:
        query = query.filter(created_at__gte=created_after)
    if created_before:
        query = query.filter(created_at__lte=created_before)

    total = await query.count()
    skip = (page - 1) * page_size
    runs = await query.order_by("-created_at").offset(skip).limit(page_size)

    return success(
        data={
            "items": [
                sanitize_workflow_run_payload(
                    WorkflowRunListItem.model_validate(run).model_dump()
                )
                for run in runs
            ],
            "total": total,
            "page": page,
            "page_size": page_size,
        }
    )


@router.get(
    "/{workflow_id}/runs/mine/{run_id}",
    response_model=Response[WorkflowRunOut],
)
async def get_my_workflow_run(
    workflow_id: UUID,
    run_id: UUID,
    auth_result: Any = Depends(get_run_history_principal),
) -> Any:
    """Get one run from the caller's own history."""
    current_user, api_key = split_run_principal(auth_result)
    await check_workflow_access(workflow_id, current_user, api_key=api_key)
    await deps.check_api_key_workflow_access(api_key, workflow_id)

    scope = run_history_filter(current_user, api_key)
    if scope is None:
        raise run_not_found_error()
    run = await WorkflowRun.filter(
        id=run_id,
        workflow_id=workflow_id,
        is_debug=False,
        **scope,
    ).first()
    if not run:
        raise run_not_found_error()

    return success(
        data=sanitize_workflow_run_payload(
            WorkflowRunOut.model_validate(run).model_dump()
        )
    )


@router.get(
    "/{workflow_id}/runs/mine/{run_id}/nodes",
    response_model=Response[list[NodeExecutionOut]],
)
async def list_my_run_node_executions(
    workflow_id: UUID,
    run_id: UUID,
    auth_result: Any = Depends(get_run_history_principal),
) -> Any:
    """Get node executions for one run in the caller's own history."""
    current_user, api_key = split_run_principal(auth_result)
    await check_workflow_access(workflow_id, current_user, api_key=api_key)
    await deps.check_api_key_workflow_access(api_key, workflow_id)

    scope = run_history_filter(current_user, api_key)
    if scope is None:
        raise run_not_found_error()
    run_exists = await WorkflowRun.filter(
        id=run_id,
        workflow_id=workflow_id,
        is_debug=False,
        **scope,
    ).exists()
    if not run_exists:
        raise run_not_found_error()

    executions = await NodeExecution.filter(run_id=run_id).order_by("execution_order")
    return success(
        data=[
            sanitize_node_execution_payload(
                NodeExecutionOut.model_validate(execution).model_dump()
            )
            for execution in executions
        ]
    )


@router.get(
    "/{workflow_id}/runs", response_model=Response[PageData[WorkflowRunListItem]]
)
async def list_workflow_runs(
    workflow_id: UUID,
    status: RunStatus | None = None,
    is_debug: bool | None = None,
    own_only: bool = False,
    api_key_id: UUID | None = None,
    search: str | None = Query(None),
    created_after: datetime | None = Query(None),
    created_before: datetime | None = Query(None),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    current_user: User = Depends(deps.PermissionChecker("workflow:read")),
) -> Any:
    """List runs for a workflow (the orchestration log).

    This is the workflow-scoped debugging view: it keeps every source, including
    API-key and embed traffic, for callers that pass the workflow log
    permission. ``own_only`` limits callers to runs they triggered, without
    dropping API-key runs. The credential-filtered history is ``/runs/mine``.
    """
    await check_workflow_access(workflow_id, current_user)

    query = WorkflowRun.filter(workflow_id=workflow_id)
    if own_only:
        query = query.filter(triggered_by_id=current_user.id)
    if api_key_id is not None:
        query = query.filter(api_key_id=api_key_id)

    if status:
        query = query.filter(status=status)

    if is_debug is not None:
        query = query.filter(is_debug=is_debug)

    if search_text := (search or "").strip():
        try:
            query = query.filter(id=UUID(search_text))
        except ValueError:
            query = query.filter(id__isnull=True)

    if created_after:
        query = query.filter(created_at__gte=created_after)

    if created_before:
        query = query.filter(created_at__lte=created_before)

    total = await query.count()
    skip = (page - 1) * page_size
    runs = await query.order_by("-created_at").offset(skip).limit(page_size)

    run_list = [WorkflowRunListItem.model_validate(r) for r in runs]

    return success(
        data={
            "items": [sanitize_workflow_run_payload(r.model_dump()) for r in run_list],
            "total": total,
            "page": page,
            "page_size": page_size,
        }
    )


@router.get("/runs/{run_id}", response_model=Response[WorkflowRunOut])
async def get_workflow_run(
    run_id: UUID,
    current_user: User = Depends(deps.PermissionChecker("workflow:read")),
) -> Any:
    """Get workflow run details."""
    run = await WorkflowRun.filter(id=run_id).prefetch_related("workflow").first()

    if not run:
        raise BusinessError(
            code=ResponseCode.NOT_FOUND,
            msg_key="workflow_run_not_found",
            status_code=404,
        )
    if run.workflow_id is None:
        raise BusinessError(
            code=ResponseCode.NOT_FOUND,
            msg_key="workflow_not_found",
            status_code=404,
        )

    # Check access through workflow
    await check_workflow_access(run.workflow_id, current_user)

    return success(
        data=sanitize_workflow_run_payload(
            WorkflowRunOut.model_validate(run).model_dump()
        )
    )


@router.get("/runs/{run_id}/nodes", response_model=Response[list[NodeExecutionOut]])
async def list_run_node_executions(
    run_id: UUID,
    current_user: User = Depends(deps.PermissionChecker("workflow:read")),
) -> Any:
    """Get all node executions for a run."""
    run = await WorkflowRun.filter(id=run_id).prefetch_related("workflow").first()

    if not run:
        raise BusinessError(
            code=ResponseCode.NOT_FOUND,
            msg_key="workflow_run_not_found",
            status_code=404,
        )
    if run.workflow_id is None:
        raise BusinessError(
            code=ResponseCode.NOT_FOUND,
            msg_key="workflow_not_found",
            status_code=404,
        )

    # Check access through workflow
    await check_workflow_access(run.workflow_id, current_user)

    executions = await NodeExecution.filter(run_id=run_id).order_by("execution_order")

    return success(
        data=[
            sanitize_node_execution_payload(
                NodeExecutionOut.model_validate(e).model_dump()
            )
            for e in executions
        ]
    )


@router.delete("/runs/{run_id}", response_model=Response[dict])
async def delete_workflow_run(
    run_id: UUID,
    request: Request,
    current_user: User = Depends(deps.PermissionChecker("workflow:delete")),
) -> Any:
    """Delete a workflow run."""
    run = await WorkflowRun.filter(id=run_id).prefetch_related("workflow").first()

    if not run:
        raise BusinessError(
            code=ResponseCode.NOT_FOUND,
            msg_key="workflow_run_not_found",
            status_code=404,
        )
    if run.workflow_id is None:
        raise BusinessError(
            code=ResponseCode.NOT_FOUND,
            msg_key="workflow_not_found",
            status_code=404,
        )

    # Check write access through workflow
    await check_workflow_access(run.workflow_id, current_user, require_write=True)

    workflow_id = run.workflow_id
    audit_before = AuditLogService.snapshot(run, "workflow_run")
    await run.delete()

    await AuditLogService.log(
        user=current_user,
        action="delete_workflow_run",
        resource_type="workflow_run",
        resource_id=run_id,
        resource_name=str(run_id),
        operation="delete",
        status="success",
        request=request,
        changes={"before": audit_before},
        metadata={"workflow_id": str(workflow_id)},
    )

    return success(data={"id": str(run_id)}, msg_key="workflow_run_deleted")


# ============ Workflow Versions ============


@router.get(
    "/{workflow_id}/versions",
    response_model=Response[PageData[WorkflowVersionListItem]],
)
async def list_workflow_versions(
    workflow_id: UUID,
    page: int = 1,
    page_size: int = 20,
    current_user: User = Depends(deps.PermissionChecker("workflow:read")),
) -> Any:
    """List version history for a workflow."""
    await check_workflow_access(workflow_id, current_user)

    query = WorkflowVersion.filter(workflow_id=workflow_id)

    total = await query.count()
    skip = (page - 1) * page_size
    versions = await query.offset(skip).limit(page_size).order_by("-version")

    version_list = [WorkflowVersionListItem.model_validate(v) for v in versions]

    return success(
        data={
            "items": [v.model_dump() for v in version_list],
            "total": total,
            "page": page,
            "page_size": page_size,
        }
    )


@router.get(
    "/{workflow_id}/versions/{version}", response_model=Response[WorkflowVersionOut]
)
async def get_workflow_version(
    workflow_id: UUID,
    version: int,
    current_user: User = Depends(deps.PermissionChecker("workflow:read")),
) -> Any:
    """Get a specific version of a workflow."""
    await check_workflow_access(workflow_id, current_user)

    workflow_version = await WorkflowVersion.filter(
        workflow_id=workflow_id, version=version
    ).first()

    if not workflow_version:
        raise BusinessError(
            code=ResponseCode.NOT_FOUND,
            msg_key="workflow_version_not_found",
            status_code=404,
        )

    return success(
        data=WorkflowVersionOut.model_validate(workflow_version).model_dump()
    )


@router.post("/{workflow_id}/versions", response_model=Response[WorkflowVersionOut])
async def create_workflow_version(
    workflow_id: UUID,
    version_in: WorkflowVersionCreate,
    request: Request,
    current_user: User = Depends(deps.get_current_active_user),
) -> Any:
    """Manually create a version snapshot of the current workflow state."""
    workflow = await check_workflow_access(
        workflow_id, current_user, require_write=True
    )
    await check_team_permission(workflow.team_id, current_user, "workflow:update")

    # Create version snapshot
    workflow_version = await WorkflowVersion.create(
        workflow_id=workflow_id,
        version=workflow.version,
        definition=workflow.definition,
        variables=workflow.variables,
        trigger_type=workflow.trigger_type,
        trigger_config=workflow.trigger_config,
        description=version_in.description,
        created_by=current_user,
    )

    await AuditLogService.log(
        user=current_user,
        action="create_workflow_version",
        resource_type="workflow_version",
        resource_id=workflow_version.id,
        resource_name=workflow.name,
        operation="create",
        status="success",
        request=request,
        metadata={"workflow_id": str(workflow_id), "version": workflow.version},
        changes={
            "after": AuditLogService.snapshot(workflow_version, "workflow_version")
        },
    )

    return success(
        data=WorkflowVersionOut.model_validate(workflow_version).model_dump(),
        msg_key="workflow_version_created",
    )


@router.post(
    "/{workflow_id}/versions/{version}/restore", response_model=Response[WorkflowOut]
)
async def restore_workflow_version(
    workflow_id: UUID,
    version: int,
    restore_in: WorkflowVersionRestore,
    request: Request,
    current_user: User = Depends(deps.get_current_active_user),
) -> Any:
    """Restore a workflow to a specific version."""
    workflow = await check_workflow_access(
        workflow_id, current_user, require_write=True
    )
    audit_before = AuditLogService.snapshot(workflow, "workflow")
    await check_team_permission(workflow.team_id, current_user, "workflow:update")

    # Get the version to restore
    workflow_version = await WorkflowVersion.filter(
        workflow_id=workflow_id, version=version
    ).first()

    if not workflow_version:
        raise BusinessError(
            code=ResponseCode.NOT_FOUND,
            msg_key="workflow_version_not_found",
            status_code=404,
        )

    # Save current state as a new version before restoring
    await WorkflowVersion.create(
        workflow_id=workflow_id,
        version=workflow.version,
        definition=workflow.definition,
        variables=workflow.variables,
        trigger_type=workflow.trigger_type,
        trigger_config=workflow.trigger_config,
        description=t("workflow_auto_saved_before_restore", version=version),
        created_by=current_user,
    )

    # Restore the workflow to the specified version
    from app.services.tool_connections import ToolConnectionService

    await reject_container_approval_nodes(workflow.team_id, workflow_version.definition)
    await ToolConnectionService.assert_definition_bindings_allowed(
        actor=current_user,
        team_id=workflow.team_id,
        definition=workflow_version.definition,
    )
    workflow.definition = workflow_version.definition
    workflow.variables = workflow_version.variables
    workflow.trigger_type = workflow_version.trigger_type
    workflow.trigger_config = workflow_version.trigger_config or {}
    workflow.version += 1  # Increment version

    await workflow.save()

    # Create a version record for the restored state
    await WorkflowVersion.create(
        workflow_id=workflow_id,
        version=workflow.version,
        definition=workflow.definition,
        variables=workflow.variables,
        trigger_type=workflow.trigger_type,
        trigger_config=workflow.trigger_config,
        description=restore_in.description
        or t("workflow_restored_from_version", version=version),
        created_by=current_user,
    )

    # Reload with relations
    workflow = await Workflow.get(id=workflow_id).prefetch_related("team", "created_by")

    await AuditLogService.log(
        user=current_user,
        action="restore_workflow_version",
        resource_type="workflow",
        resource_id=workflow_id,
        resource_name=workflow.name,
        operation="update",
        status="success",
        request=request,
        metadata={"workflow_id": str(workflow_id), "restored_from_version": version},
        changes=AuditLogService.build_changes(
            audit_before, AuditLogService.snapshot(workflow, "workflow")
        ),
    )

    return success(
        data=WorkflowOut.model_validate(workflow).model_dump(),
        msg_key="workflow_version_restored",
    )
