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
from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from typing import TYPE_CHECKING, Any
from uuid import UUID

from app.core.i18n import resolve_language, t
from app.models.notification import (
    AutoNotificationType,
    Notification,
    NotificationLevel,
)
from app.models.tool_approval import (
    ApprovalGateKind,
    ApprovalRequestStatus,
    ExecutionRunKind,
    ToolApprovalRequest,
    ToolExecution,
)
from app.models.user import TeamMember, User
from app.services.auto_notification import AutoNotificationService
from app.services.im_system_bridge import bridged_client_msg_ids

if TYPE_CHECKING:
    from collections.abc import Iterable

logger = logging.getLogger(__name__)

#: Marks a notification as belonging to one approval request.
REQUEST_ID_KEY = "tool_approval_request_id"
#: Marks a notification as belonging to one execution (all of its gates).
EXECUTION_ID_KEY = "tool_execution_id"
#: Holds how the request ended, once it is no longer actionable.
RESOLUTION_KEY = "resolution"


class ResolutionStatus(str, Enum):
    """How an approval request ended."""

    APPROVED = "approved"
    REJECTED = "rejected"
    EXPIRED = "expired"
    CANCELLED = "cancelled"


@dataclass(frozen=True)
class Resolution:
    """Outcome of one delivered request, as stored on its messages.

    Storing structured data rather than rewritten prose keeps the message
    language-neutral: every reader renders the outcome in their own locale.
    """

    status: ResolutionStatus
    decided_by_id: UUID | None = None
    decided_by_name: str | None = None
    decided_at: datetime | None = None
    #: True while the gate still waits for other approvers.
    pending_others: bool = False

    def as_data(self) -> dict[str, Any]:
        return {
            "status": self.status.value,
            "decided_by_id": str(self.decided_by_id) if self.decided_by_id else None,
            "decided_by_name": self.decided_by_name,
            "decided_at": self.decided_at.isoformat() if self.decided_at else None,
            "pending_others": self.pending_others,
        }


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

    The run page reads ``[id]`` as the *workflow* or *agent* id and the run id
    from ``?run=``, so the link has to be built from the run row: an execution
    only stores ``run_id``.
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

        agent_run = await AgentRun.filter(id=execution.run_id).only("agent_id").first()
        agent_id = getattr(agent_run, "agent_id", None)
        if agent_id is None:
            return None
        return f"/run/{agent_id}?type=agent&run={execution.run_id}"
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
    execution: ToolExecution, request: ToolApprovalRequest
) -> None:
    """Push one pending gate to every approver as a notification.

    ``force`` bypasses the admin's ``enabled_types`` switch: this is a
    deadline-bearing request, not a digest, and silently dropping it leaves a
    run parked with nobody asked.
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
                    title=t("notify_tool_approval_pending_title", lang=lang),
                    content=t(
                        "notify_tool_approval_pending_content",
                        lang=lang,
                        tool_name=label,
                    ),
                    data=data,
                    link_url=link_url,
                    level=NotificationLevel.HIGH,
                    force=True,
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


async def _stamp_bridged_messages(
    rows: list[Notification], resolution: dict[str, Any]
) -> None:
    """Mirror the outcome onto the IM copies of these notifications.

    The bridge writes one IM message per recipient, carrying the notification id
    in its payload; the message center renders that card, so an outcome that only
    reached the Notification row would leave the card looking undecided.

    The keys are derived rather than searched: decided cards stay in history, so
    scanning every bridged message would get slower with each approval.
    """
    # Tool-approval notifications are user-scoped by construction (they are
    # created through ``send_to_user``), which is what makes the key exact.
    keys = [
        key
        for row in rows
        if row.user_id is not None
        for key in bridged_client_msg_ids(row.id, row.user_id)
    ]
    if not keys:
        return
    try:
        from app.models.im import ImMessage

        messages = await ImMessage.filter(client_msg_id__in=keys).all()
        for message in messages:
            payload = dict(message.payload or {})
            data = dict(payload.get("data") or {})
            data[RESOLUTION_KEY] = resolution
            payload["data"] = data
            message.payload = payload
            await message.save(update_fields=["payload"])
    except Exception:
        logger.debug("Could not stamp bridged IM messages", exc_info=True)


async def _stamp_resolution(rows: list[Notification], resolution: Resolution) -> None:
    """Record the outcome on these notifications and their IM copies.

    ``data`` is rewritten whole because it is a JSON column: mutating the loaded
    dict in place would not mark the field dirty for the update.
    """
    if not rows:
        return
    payload = resolution.as_data()
    for row in rows:
        data = dict(row.data or {})
        data[RESOLUTION_KEY] = payload
        row.data = data
        await row.save(update_fields=["data"])
    await _stamp_bridged_messages(rows, payload)


def _data_matches(row: Notification, key: str, value: object) -> bool:
    return str((row.data or {}).get(key)) == str(value)


async def mark_request_decided_for(
    request_id: object, user_id: object, resolution: Resolution
) -> None:
    """Record one approver's vote on their own message.

    Used when a gate needs every approver: the decider's card stops being
    actionable and shows their vote, while the others keep theirs until the
    gate resolves.
    """
    try:
        rows = await Notification.filter(
            type=AutoNotificationType.TOOL_APPROVAL_PENDING.value,
            user_id=user_id,
        ).all()
        matching = [
            row for row in rows if _data_matches(row, REQUEST_ID_KEY, request_id)
        ]
        await _stamp_resolution(matching, resolution)
    except Exception:
        logger.exception(
            "Failed to record the decision on the tool approval messages for "
            "request %s user %s",
            request_id,
            user_id,
        )


async def mark_execution_resolved(execution_id: object, resolution: Resolution) -> None:
    """Record the outcome on every message delivered for this execution."""
    try:
        rows = await Notification.filter(
            type=AutoNotificationType.TOOL_APPROVAL_PENDING.value
        ).all()
        matching = [
            row for row in rows if _data_matches(row, EXECUTION_ID_KEY, execution_id)
        ]
        await _stamp_resolution(matching, resolution)
    except Exception:
        logger.exception(
            "Failed to record the outcome on tool approval messages for execution %s",
            execution_id,
        )


__all__ = [
    "EXECUTION_ID_KEY",
    "REQUEST_ID_KEY",
    "RESOLUTION_KEY",
    "Resolution",
    "ResolutionStatus",
    "mark_execution_resolved",
    "mark_request_decided_for",
    "notify_pending_approval",
    "notify_pending_approvals",
    "resolve_approval_recipient_ids",
]
