"""Deliver tool-approval requests through the message surface.

A run that parks at a tool approval has no open conversation, so the request is
pushed to each approver as a notification instead of waiting in a dedicated
inbox page. The notification center row and the bridged IM card both decide the
gate in place through the execution-level endpoint.

Recipients come from the same predicate the approval list uses
(``_request_audience_matches``), so "who was notified" can never diverge from
"who may decide" — the failure this replaced was an inbox page whose visibility
and the notifier's audience were computed independently.

Best effort throughout: an approval that nobody is told about is bad, but a
delivery failure must never fail or roll back the tool execution that is
asking.

A delivered request is never deleted once it is decided: the message records
what was asked and how it ended, and only its actionable part goes away. That
keeps the message center as the audit trail of approvals a user was asked for,
which deletion used to erase.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any
from uuid import NAMESPACE_URL, UUID, uuid5

from tortoise.expressions import Q

from app.core.i18n import resolve_language, t
from app.core.timezone import now_utc
from app.models.notification import (
    AutoNotificationType,
    NotificationLevel,
)
from app.models.tool_approval import (
    ApprovalGateKind,
    ApprovalRequestStatus,
    ExecutionRunKind,
    ToolApprovalDecision,
    ToolApprovalRequest,
    ToolExecution,
    ToolExecutionStatus,
)
from app.models.user import TeamMember, User
from app.services.auto_notification import AutoNotificationService

if TYPE_CHECKING:
    from collections.abc import Iterable

logger = logging.getLogger(__name__)

#: Marks a notification as belonging to one approval request.
REQUEST_ID_KEY = "tool_approval_request_id"
#: Marks a notification as belonging to one execution (all of its gates).
EXECUTION_ID_KEY = "tool_execution_id"
#: Holds how the request ended, once it is no longer actionable.
RESOLUTION_KEY = "resolution"
PREVIEW_KEY = "approval_preview"


def _active(user: Any) -> bool:
    return bool(getattr(user, "is_active", True))


async def _team_admins(team_id: UUID | None) -> list[UUID]:
    if team_id is None:
        return []
    rows = await TeamMember.filter(
        team_id=team_id, role__in=["owner", "admin"]
    ).values_list("user_id", flat=True)
    return [row[0] if isinstance(row, tuple) else row for row in rows]


async def resolve_approval_recipient_ids(
    execution: ToolExecution, request: ToolApprovalRequest
) -> list[UUID]:
    """Users who may decide this gate, in notification order.

    Deliberately mirrors ``tool_approvals._request_audience_matches``, which is
    the single predicate used both to list a request and to authorize its
    decision. That predicate answers ``False`` for every non-``caller`` gate
    (a pinned ``user`` or ``team_role`` audience is not decidable in this
    deployment), so no notification is delivered for them: telling someone
    about a request they cannot act on is worse than telling nobody.

    For a ``caller`` gate: the actor, plus the team owners/admins of a workflow
    run, since a scheduled or webhook run may have no reachable initiator.
    """
    if request.gate_kind != ApprovalGateKind.CALLER:
        return []
    candidates: list[UUID] = (
        [execution.actor_user_id] if execution.actor_user_id else []
    )
    if execution.run_kind == ExecutionRunKind.WORKFLOW:
        for admin_id in await _team_admins(execution.team_id):
            if admin_id not in candidates:
                candidates.append(admin_id)

    ordered = list(candidates)
    if not ordered:
        return []
    active_ids = set(
        await User.filter(id__in=ordered, is_active=True).values_list("id", flat=True)
    )
    # An inactive recipient is dropped rather than notified: they cannot sign in
    # to decide, and telling them only hides the fact that nobody is acting.
    return [user_id for user_id in ordered if user_id in active_ids]


async def _run_link(execution: ToolExecution) -> str | None:
    """Deep link that opens the paused run, when there is one.

    Workflows open by run ID; the Agent surface opens by conversation ID.
    """
    if execution.run_id is None:
        return None
    try:
        if execution.run_kind == ExecutionRunKind.WORKFLOW:
            from app.models.workflow import WorkflowRun

            row = (
                await WorkflowRun.filter(id=execution.run_id)
                .only("workflow_id")
                .first()
            )
            workflow_id = getattr(row, "workflow_id", None)
            if workflow_id is None:
                return None
            return f"/run/{workflow_id}?type=workflow&run={execution.run_id}"

        from app.models.agent_run import AgentRun

        agent_run = (
            await AgentRun.filter(id=execution.run_id)
            .only("agent_id", "conversation_id")
            .first()
        )
        if agent_run is None or not agent_run.conversation_id:
            return None
        return (
            f"/run/{agent_run.agent_id}?type=agent"
            f"&conversation={agent_run.conversation_id}"
        )
    except Exception:
        logger.debug(
            "Could not build a run link for execution %s",
            getattr(execution, "id", None),
            exc_info=True,
        )
        return None


def _tool_label(execution: ToolExecution, request: ToolApprovalRequest) -> str:
    display = request.masked_display or {}
    return str(
        display.get("tool_name") or display.get("tool_id") or execution.tool_id or ""
    )


async def notify_pending_approval(
    execution: ToolExecution, request: ToolApprovalRequest, *, in_app_only: bool = False
) -> None:
    """Push one pending gate to every approver as a notification.

    The in-app card is required to unblock the run. Optional external delivery
    still follows the site's notification settings.
    """
    try:
        recipient_ids = await resolve_approval_recipient_ids(execution, request)
        if not recipient_ids:
            return
        users = await User.filter(id__in=recipient_ids)
        by_id = {user.id: user for user in users}
        label = _tool_label(execution, request)
        link_url = await _run_link(execution)
        data = {
            EXECUTION_ID_KEY: str(execution.id),
            REQUEST_ID_KEY: str(request.id),
            "tool_name": label,
            "operation": request.masked_display.get("operation")
            if request.masked_display
            else None,
            "entrypoint": _entrypoint_value(execution),
            "run_kind": str(getattr(execution.run_kind, "value", execution.run_kind)),
            "expires_at": request.expires_at.isoformat()
            if request.expires_at
            else None,
        }
        for user_id in recipient_ids:
            user = by_id.get(user_id)
            if user is None or not _active(user):
                continue
            # One recipient's failure must not silence the rest: a delivery can
            # fail after the row was created (audit, external channels), and the
            # remaining approvers still have to be asked about a parked run.
            try:
                lang = await resolve_language(getattr(user, "locale", None))
                await AutoNotificationService.send_to_user(
                    notification_type=AutoNotificationType.TOOL_APPROVAL_PENDING,
                    user_id=user_id,
                    team_id=execution.team_id,
                    title=t("notify_tool_approval_pending_title", lang=lang),
                    content=t(
                        "notify_tool_approval_pending_content",
                        lang=lang,
                        tool_name=label,
                    ),
                    data=data,
                    link_url=link_url,
                    level=NotificationLevel.HIGH,
                    required_in_app=True,
                    in_app_only=in_app_only,
                    notification_id=uuid5(
                        NAMESPACE_URL, f"clouisle:tool-approval:{request.id}:{user_id}"
                    ),
                )
            except Exception:
                logger.exception(
                    "Failed to notify approver %s for tool execution %s request %s",
                    user_id,
                    getattr(execution, "id", None),
                    getattr(request, "id", None),
                )
    except Exception:
        logger.exception(
            "Failed to notify approvers for tool execution %s request %s",
            getattr(execution, "id", None),
            getattr(request, "id", None),
        )


def _entrypoint_value(execution: ToolExecution) -> str | None:
    entrypoint = getattr(execution, "entrypoint", None)
    return str(getattr(entrypoint, "value", entrypoint)) if entrypoint else None


async def notify_pending_approvals(
    execution: ToolExecution, requests: "Iterable[ToolApprovalRequest]"
) -> None:
    """Notify every pending gate of a freshly created execution."""
    for request in requests:
        if request.status != ApprovalRequestStatus.PENDING:
            continue
        await notify_pending_approval(execution, request)


async def backfill_pending_workflow_approval_messages() -> None:
    """Restore the browser decision surface for workflows parked before upgrade."""
    cutoff = now_utc()
    pending = ToolApprovalRequest.filter(
        Q(expires_at__isnull=True) | Q(expires_at__gt=cutoff),
        Q(execution__expires_at__isnull=True) | Q(execution__expires_at__gt=cutoff),
        created_at__lte=cutoff,
        gate_kind=ApprovalGateKind.CALLER,
        status=ApprovalRequestStatus.PENDING,
        execution__status=ToolExecutionStatus.AWAITING_APPROVAL,
        execution__run_kind=ExecutionRunKind.WORKFLOW,
    )
    cursor = None
    while True:
        page = pending if cursor is None else pending.filter(id__gt=cursor)
        requests = await page.order_by("id").limit(100).select_related("execution")
        if not requests:
            return
        for request in requests:
            now = now_utc()
            if any(
                deadline is not None and deadline <= now
                for deadline in (request.expires_at, request.execution.expires_at)
            ):
                continue
            await notify_pending_approval(request.execution, request, in_app_only=True)
        cursor = requests[-1].id


def _approval_ids(data: dict[str, Any]) -> tuple[UUID, UUID] | None:
    try:
        return UUID(str(data.get(REQUEST_ID_KEY))), UUID(
            str(data.get(EXECUTION_ID_KEY))
        )
    except ValueError:
        return None


async def approval_data_for_page(
    rows: list[dict[str, Any]], viewer: User
) -> list[dict[str, Any]]:
    """Project approval state onto an already authorized page, without editing history."""
    from app.services.tool_approvals import _request_audience_matches

    coordinates = [_approval_ids(data) for data in rows]
    request_ids = {ids[0] for ids in coordinates if ids is not None}
    requests = {}
    decisions = {}
    roles = {}
    if request_ids:
        requests = {
            request.id: request
            for request in await ToolApprovalRequest.filter(
                id__in=request_ids
            ).select_related("execution")
        }
        roles = dict(
            await TeamMember.filter(
                user_id=viewer.id,
                team_id__in={
                    request.execution.team_id for request in requests.values()
                },
            ).values_list("team_id", "role")
        )
        decisions = {
            vote.request_id: vote
            for vote in await ToolApprovalDecision.filter(
                request_id__in={
                    request.id
                    for request in requests.values()
                    if request.status
                    in {ApprovalRequestStatus.APPROVED, ApprovalRequestStatus.REJECTED}
                }
            ).select_related("decided_by")
        }

    result = []
    for data, ids in zip(rows, coordinates, strict=True):
        # Old payloads may still have a stored result. Never use it in preference
        # to the approval record (or expose it when access no longer holds).
        projected = {
            key: value
            for key, value in data.items()
            if key not in {RESOLUTION_KEY, PREVIEW_KEY}
        }
        request = requests.get(ids[0]) if ids else None
        if request is None or ids is None or request.execution_id != ids[1]:
            projected.pop(EXECUTION_ID_KEY, None)
        else:
            execution = request.execution
            role = roles.get(execution.team_id)
            # Membership is passed, not required: a caller gate stays actionable
            # for the execution's actor even after they leave the team, so
            # rejecting a missing membership here would hide the details of a
            # decision they can still make.
            if not _request_audience_matches(
                request,
                execution,
                viewer,
                team_role=role,
                is_team_member=role is not None,
            ):
                projected.pop(EXECUTION_ID_KEY, None)
            elif request.status == ApprovalRequestStatus.PENDING:
                display = request.masked_display or {}
                connection = display.get("connection") or {}
                projected[PREVIEW_KEY] = {
                    "operation": display.get("operation") or execution.operation,
                    "parameters": display.get("parameters") or {},
                    "account_label": connection.get("account_label"),
                }
            else:
                vote = decisions.get(request.id)
                projected[RESOLUTION_KEY] = {
                    "status": request.status.value,
                    "decided_by_id": str(vote.decided_by_id)
                    if vote and vote.decided_by_id
                    else None,
                    "decided_by_name": vote.decided_by.username
                    if vote and vote.decided_by
                    else None,
                    "decided_at": request.resolved_at.isoformat()
                    if vote and request.resolved_at
                    else None,
                    "pending_others": execution.status
                    == ToolExecutionStatus.AWAITING_APPROVAL,
                }
        result.append(projected)
    return result
