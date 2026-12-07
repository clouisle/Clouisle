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
    """Resolved project access for one user.

    ``can_write`` is the canonical write decision: it mirrors the ``write=True``
    guard, including the team-scoped ``project:update`` grant. It is only
    resolved when the caller asks for it (``resolve_write=True``) or already
    requires write access.
    """

    project: Project
    team_role: str | None
    project_role: str | None
    effective_role: ProjectEffectiveRole
    can_write: bool = False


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
    resolve_write: bool = False,
) -> ProjectAccess:
    """Require team membership plus project read/write/manage rights.

    ``write`` allows project owners/editors. ``manage`` allows project owners
    and team owners/admins only. Team viewers are rejected by the underlying
    team permission check before project roles are considered.

    ``resolve_write`` returns ``ProjectAccess.can_write`` for the caller without
    requiring write access, so read-only surfaces (e.g. collaboration tickets)
    can grant edit capability through the same canonical decision.
    """
    project = await get_project_or_404(project_id)
    required_permission = "project:update" if (write or manage) else "project:read"
    await check_team_permission(project.team_id, user, required_permission)

    if user.is_superuser:
        return ProjectAccess(project, None, None, "owner", can_write=True)

    membership = await TeamMember.filter(
        team_id=project.team_id, user_id=user.id
    ).first()
    team_role = membership.role if membership is not None else None
    if team_role in TEAM_ADMIN_ROLES:
        can_write = True
        if resolve_write and not write:
            try:
                await check_team_permission(project.team_id, user, "project:update")
            except BusinessError:
                can_write = False
        return ProjectAccess(project, team_role, None, "owner", can_write=can_write)

    member = await ProjectMember.filter(project_id=project.id, user_id=user.id).first()
    if member is None:
        raise _access_denied()

    project_role = member.role if member.role in PROJECT_ROLES else "viewer"
    effective_role: ProjectEffectiveRole = project_role  # type: ignore[assignment]
    can_write = effective_role in PROJECT_EDITOR_ROLES
    if can_write and resolve_write and not write:
        # A project role alone is not enough: the team-scoped write grant also
        # excludes team viewers and users without ``project:update``.
        try:
            await check_team_permission(project.team_id, user, "project:update")
        except BusinessError:
            can_write = False
    if manage and effective_role != "owner":
        raise _access_denied()
    if write and not can_write:
        raise _access_denied()
    return ProjectAccess(
        project,
        team_role,
        project_role,
        effective_role,
        can_write=can_write,
    )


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
