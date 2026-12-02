"""Shared workflow access helpers."""

from uuid import UUID

from tortoise.expressions import Q

from app.api.team_access import check_team_access
from app.models.user import TeamMember, User
from app.models.workflow import Workflow, WorkflowVisibility
from app.schemas.response import BusinessError, ResponseCode


async def workflow_read_visibility_filter(user: User) -> Q | None:
    """Build the queryset filter matching ``check_workflow_access`` read rules.

    Returns ``None`` for superusers, who bypass every visibility check. The Q
    mirrors the per-workflow guard exactly so list/stats endpoints cannot leak
    workflows a direct ``GET /workflows/{id}`` would reject:

    - team/public workflows owned by a team the user belongs to,
    - private workflows the user created (ownership survives team removal),
    - creator-less legacy private workflows inside the user's teams.
    """
    if user.is_superuser:
        return None

    membership_ids = await TeamMember.filter(user=user).values_list(
        "team_id", flat=True
    )
    return (
        Q(
            team_id__in=membership_ids,
            visibility__in=[WorkflowVisibility.TEAM, WorkflowVisibility.PUBLIC],
        )
        | Q(created_by_id=user.id, visibility=WorkflowVisibility.PRIVATE)
        | Q(
            team_id__in=membership_ids,
            created_by_id__isnull=True,
            visibility=WorkflowVisibility.PRIVATE,
        )
    )


async def check_workflow_access(
    workflow_id: UUID,
    user: User,
    require_write: bool = False,
) -> Workflow:
    """Check whether a user can access a workflow under its team's rules."""
    workflow = (
        await Workflow.filter(id=workflow_id)
        .prefetch_related("team", "created_by")
        .first()
    )
    if not workflow:
        raise BusinessError(
            code=ResponseCode.NOT_FOUND,
            msg_key="workflow_not_found",
            status_code=404,
        )

    if user.is_superuser:
        return workflow

    is_owner = workflow.created_by and workflow.created_by.id == user.id
    if workflow.visibility == WorkflowVisibility.PRIVATE:
        if is_owner:
            return workflow
        # PRIVATE means "only the creator can access", so a non-owner is
        # rejected for writes too. A team admin is not a creator: allowing the
        # write here would let an admin modify a workflow that the list and
        # stats scope (workflow_read_visibility_filter) deliberately hides from
        # them, i.e. an IDOR reachable only by guessing the id. This mirrors
        # check_agent_access, which refuses a non-owner's write outright.
        if not workflow.created_by:
            # Creator-less legacy row: no owner exists to protect, so fall back
            # to team scope and require admin for writes.
            await check_team_access(workflow.team.id, user, require_admin=require_write)
            return workflow
        raise BusinessError(
            code=ResponseCode.FORBIDDEN,
            msg_key="workflow_access_denied",
            status_code=403,
        )

    await check_team_access(workflow.team.id, user)
    if require_write and not is_owner:
        await check_team_access(workflow.team.id, user, require_admin=True)

    return workflow
