"""Authorization helpers for the Colsland project workspace."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal
from uuid import UUID

from tortoise.expressions import Q, Subquery

from app.api.team_access import TEAM_ADMIN_ROLES, check_team_permission
from app.models.colsland import Project, ProjectMember
from app.models.user import TeamMember, User
from app.schemas.response import BusinessError, ResponseCode

ProjectEffectiveRole = Literal["owner", "editor", "viewer"]

PROJECT_EDITOR_ROLES = frozenset({"owner", "editor"})
PROJECT_ROLES = frozenset({"owner", "editor", "viewer"})


@dataclass(slots=True)
class ProjectAccess:
    """Resolved project access for one user."""

    project: Project
    team_role: str | None
    project_role: str | None
    effective_role: ProjectEffectiveRole


def _not_found() -> BusinessError:
    return BusinessError(
        code=ResponseCode.PROJECT_NOT_FOUND,
        msg_key="project_not_found",
        status_code=404,
    )


def _access_denied() -> BusinessError:
    return BusinessError(
        code=ResponseCode.PROJECT_ACCESS_DENIED,
        msg_key="project_access_denied",
        status_code=403,
    )


async def get_project_or_404(project_id: UUID) -> Project:
    project = await Project.filter(id=project_id, deleted_at__isnull=True).first()
    if project is None:
        raise _not_found()
    return project


async def check_project_access(
    project_id: UUID,
    user: User,
    *,
    write: bool = False,
    manage: bool = False,
) -> ProjectAccess:
    """Require team membership plus project read/write/manage rights.

    ``write`` allows project owners/editors. ``manage`` allows project owners
    and team owners/admins only. Team viewers are rejected by the underlying
    team permission check before project roles are considered.
    """
    project = await get_project_or_404(project_id)
    required_permission = "project:update" if (write or manage) else "project:read"
    await check_team_permission(project.team_id, user, required_permission)

    if user.is_superuser:
        return ProjectAccess(project, None, None, "owner")

    membership = await TeamMember.filter(
        team_id=project.team_id, user_id=user.id
    ).first()
    team_role = membership.role if membership is not None else None
    if team_role in TEAM_ADMIN_ROLES:
        return ProjectAccess(project, team_role, None, "owner")

    member = await ProjectMember.filter(project_id=project.id, user_id=user.id).first()
    if member is None:
        raise _access_denied()

    project_role = member.role if member.role in PROJECT_ROLES else "viewer"
    effective_role: ProjectEffectiveRole = project_role  # type: ignore[assignment]
    if manage and effective_role != "owner":
        raise _access_denied()
    if write and effective_role not in PROJECT_EDITOR_ROLES:
        raise _access_denied()
    return ProjectAccess(project, team_role, project_role, effective_role)


def can_manage_trash(access: ProjectAccess, user: User) -> bool:
    """Trash visibility is limited to the creator, team admins and superusers."""
    if user.is_superuser:
        return True
    if access.project.created_by_id == user.id:
        return True
    return access.team_role in TEAM_ADMIN_ROLES


async def require_trash_manager(access: ProjectAccess, user: User) -> None:
    if not can_manage_trash(access, user):
        raise _access_denied()


async def project_access_filter(user: User) -> Q | None:
    """Return a filter for projects visible to ``user``; ``None`` means all."""
    if user.is_superuser:
        return None

    memberships = await TeamMember.filter(user_id=user.id).values("team_id", "role")
    admin_team_ids = [
        membership["team_id"]
        for membership in memberships
        if membership["role"] in TEAM_ADMIN_ROLES
    ]
    joined_project_ids = ProjectMember.filter(user_id=user.id).values("project_id")
    return Q(team_id__in=admin_team_ids) | Q(id__in=Subquery(joined_project_ids))
