"""Authorization boundaries for the Colsland todo resource.

The creator owns a task and the assignee is optional. A task with no project
is personal: only its creator and system admins read it, and it can only be
assigned back to its creator. A task bound to a project belongs to that
project's team and follows the canonical Colsland project policy; its creator,
an admin of that team, and system admins may assign it to a same-team member
who can read the project. Team admins may also edit the five basic fields of
another member's project todo, and system admins may read and edit any todo.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from uuid import UUID

from tortoise.expressions import Q

from app.api.team_access import TEAM_ADMIN_ROLES
from app.api.v1.colsland.access import check_project_access, project_access_filter
from app.models.colsland import Project, Todo
from app.models.user import Team, TeamMember, User
from app.schemas.response import BusinessError, ResponseCode


@dataclass(slots=True)
class TodoAccess:
    """Resolved todo capabilities for one caller."""

    user_id: UUID
    is_superuser: bool
    managed_team_ids: frozenset[UUID]

    @property
    def can_view_team(self) -> bool:
        return bool(self.managed_team_ids)


def todo_not_found() -> BusinessError:
    return BusinessError(
        code=ResponseCode.TODO_NOT_FOUND,
        msg_key="todo_not_found",
        status_code=404,
    )


def todo_access_denied() -> BusinessError:
    return BusinessError(
        code=ResponseCode.TODO_ACCESS_DENIED,
        msg_key="todo_access_denied",
        status_code=403,
    )


def validation_error(**data: object) -> BusinessError:
    return BusinessError(
        code=ResponseCode.VALIDATION_ERROR,
        msg_key="validation_error",
        data=data or None,
    )


async def resolve_todo_access(user: User) -> TodoAccess:
    """Resolve team-admin scope once per request.

    Superusers are handled by ``is_superuser``; their team admin memberships
    are still collected so the response can offer the managed-team scope.
    """
    memberships = await TeamMember.filter(user_id=user.id).values("team_id", "role")
    managed = frozenset(
        membership["team_id"]
        for membership in memberships
        if membership["role"] in TEAM_ADMIN_ROLES
    )
    return TodoAccess(
        user_id=user.id,
        is_superuser=bool(user.is_superuser),
        managed_team_ids=managed,
    )


async def managed_teams(user: User) -> list[Team]:
    """Teams the caller administers, ordered for a stable selector."""
    memberships = await TeamMember.filter(
        user_id=user.id, role__in=list(TEAM_ADMIN_ROLES)
    ).prefetch_related("team")
    teams = [membership.team for membership in memberships if membership.team]
    teams.sort(key=lambda team: (team.name.casefold(), str(team.id)))
    return teams


def require_team_scope(team_id: UUID, access: TodoAccess) -> None:
    """Only an admin of the selected team may list it; superusers may too."""
    if access.is_superuser:
        return
    if team_id not in access.managed_team_ids:
        raise todo_access_denied()


def require_system_scope(access: TodoAccess) -> None:
    """The whole-system scope is reserved for system administrators."""
    if not access.is_superuser:
        raise todo_access_denied()


def can_view_system(access: TodoAccess) -> bool:
    return access.is_superuser


def can_read_todo(todo: Todo, user: User, access: TodoAccess) -> bool:
    """Read a personal task as its creator; read project work more widely.

    A personal task has no team audience: only its creator and system admins
    may read it, even if a legacy row still names another assignee. A project
    task is readable by its creator, its assignee (subject to project
    visibility, checked separately) and admins of the project's team.

    A team binding without a project is stale (the migration clears it), but
    the guard must not depend on that cleanup: personal tasks never become
    visible to a team admin through a leftover ``team_id``.
    """
    if access.is_superuser:
        return True
    if todo.created_by_id == user.id:
        return True
    if todo.project_id is None:
        return False
    if todo.assignee_id == user.id:
        return True
    return todo.team_id is not None and todo.team_id in access.managed_team_ids


def can_edit_todo(todo: Todo, user: User, access: TodoAccess) -> bool:
    """Admins may edit five fields of another todo they may read."""
    return can_read_todo(todo, user, access)


def can_delete_todo(todo: Todo, user: User) -> bool:
    """Deleting a task is creator-only, regardless of the assignee."""
    return todo.created_by_id == user.id


def can_change_project(todo: Todo, user: User) -> bool:
    """Changing project ownership, and with it the team, stays creator-only."""
    return todo.created_by_id == user.id


def can_assign_todo(todo: Todo, user: User, access: TodoAccess) -> bool:
    """Whether the caller may set or clear this task's assignee.

    A subtask inherits its parent's assignee, so it is never assigned
    directly. A personal task can only be assigned back to its creator: it has
    no team audience, so naming another member would grant no read access. A
    project task may be assigned by its creator, a system admin, or an admin of
    the project's team.
    """
    if todo.parent_id is not None:
        return False
    if todo.project_id is None:
        return todo.created_by_id == user.id
    if user.is_superuser or todo.created_by_id == user.id:
        return True
    return todo.team_id is not None and todo.team_id in access.managed_team_ids


async def assignee_fits_project(
    *,
    project_id: UUID | None,
    created_by_id: UUID | None,
    candidate_id: UUID | None,
) -> bool:
    """Check one candidate against a task's (possibly prospective) project.

    Personal tasks only ever accept their creator. Project tasks require team
    membership plus the canonical project read policy, so a team member
    without project access is not offered and cannot be assigned by id.
    """
    if candidate_id is None:
        return True
    if project_id is None:
        return candidate_id == created_by_id
    candidate = (
        await User.filter(id=candidate_id)
        .prefetch_related("roles__permissions")
        .first()
    )
    if candidate is None:
        return False
    return await project_member_can_read(project_id, candidate)


async def project_member_can_read(project_id: UUID, candidate: User) -> bool:
    """Reuse the canonical project access check for one candidate assignee."""
    try:
        await check_project_access(project_id, candidate)
    except BusinessError:
        return False
    return True


async def _project_member_candidates(
    *, project_id: UUID, team_id: UUID | None
) -> list[dict[str, object]]:
    """Same-team members who can read the project, as assignable id/name pairs."""
    memberships = await TeamMember.filter(team_id=team_id).prefetch_related(
        "user__roles__permissions"
    )
    items: list[dict[str, object]] = []
    for membership in memberships:
        candidate = membership.user
        if candidate is None:
            continue
        if await project_member_can_read(project_id, candidate):
            items.append(
                {
                    "id": candidate.id,
                    "name": candidate.username,
                    "avatar_url": candidate.avatar_url,
                }
            )
    items.sort(key=lambda item: str(item["name"]).casefold())
    return items


async def eligible_project_assignees(
    project_id: UUID, user: User
) -> list[dict[str, object]]:
    """Candidates for a prospective project task after authorizing the caller.

    The project access check is the endpoint's authorization: a caller who
    cannot read the project never learns who could be assigned.
    """
    project = await validate_project_choice(user, project_id)
    return await _project_member_candidates(
        project_id=project.id, team_id=project.team_id
    )


def personal_assignee_candidates(user: User) -> list[dict[str, object]]:
    """A personal task has no team audience, so only its creator is eligible."""
    return [{"id": user.id, "name": user.username, "avatar_url": user.avatar_url}]


async def eligible_assignees(
    todo: Todo, user: User, access: TodoAccess
) -> list[dict[str, object]]:
    """People the caller may assign, as id/name pairs.

    Raises access denied when the caller may not assign this task at all. For
    a personal task the only candidate is its creator; for a project task it is
    every same-team member who can read the project, matching the write check.
    """
    if not can_assign_todo(todo, user, access):
        raise todo_access_denied()

    if todo.project_id is None:
        if todo.created_by_id is None:
            return []
        creator = await User.filter(id=todo.created_by_id).first()
        if creator is None:
            return []
        return [
            {
                "id": creator.id,
                "name": creator.username,
                "avatar_url": creator.avatar_url,
            }
        ]

    return await _project_member_candidates(
        project_id=todo.project_id, team_id=todo.team_id
    )


def project_is_visible(todo: Todo, allowed_project_ids: set[UUID] | None) -> bool:
    """A project task is visible only while its project is; personal always is."""
    if todo.project_id is None:
        return True
    if allowed_project_ids is None:
        return True
    return todo.project_id in allowed_project_ids


def apply_project_visibility(query: Any, allowed_project_ids: set[UUID] | None) -> Any:
    """Restrict a todo query to project-less rows plus readable projects."""
    if allowed_project_ids is None:
        return query
    condition = Q(project_id__isnull=True)
    if allowed_project_ids:
        condition |= Q(project_id__in=list(allowed_project_ids))
    return query.filter(condition)


async def accessible_projects(user: User) -> list[Project]:
    """Every project the caller can read, across all of their teams.

    Task creation and reassignment need the complete option list even when
    the task query itself is limited to one team or to the caller's own rows.
    """
    query = Project.filter(deleted_at__isnull=True)
    access_filter = await project_access_filter(user)
    if access_filter is not None:
        query = query.filter(access_filter)
    projects = await query.prefetch_related("team")
    projects.sort(
        key=lambda project: (
            (project.team.name if project.team else "").casefold(),
            project.name.casefold(),
            str(project.id),
        )
    )
    return projects


async def validate_project_choice(user: User, project_id: UUID) -> Project:
    """Resolve an optional project association without widening visibility.

    Soft-deleted projects are indistinguishable from absent projects, and the
    canonical project access check still applies even for team admins.
    """
    project = await Project.filter(id=project_id, deleted_at__isnull=True).first()
    if project is None:
        raise BusinessError(
            code=ResponseCode.PROJECT_NOT_FOUND,
            msg_key="project_not_found",
            status_code=404,
        )
    await check_project_access(project.id, user)
    return project
