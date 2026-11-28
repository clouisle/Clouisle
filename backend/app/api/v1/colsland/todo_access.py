"""Authorization boundaries for the Colsland todo resource.

Todo reads and writes are personal-first: a member sees and edits todos they
are assigned, with no team or project permission required. A task with no
project is personal and readable only by its assignee and system admins. A
task bound to a project belongs to that project's team and follows the
canonical Colsland project policy; team admins may read their team's project
todos and edit the five basic fields of another member's todo, and system
admins may do the same across personal and project todos.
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
    """Assignees read their own todo; admins read authorized project tasks.

    A team binding without a project is stale (the migration clears it), but
    the guard must not depend on that cleanup: personal tasks never become
    visible to a team admin through a leftover ``team_id``.
    """
    if todo.assignee_id == user.id:
        return True
    if access.is_superuser:
        return True
    return (
        todo.project_id is not None
        and todo.team_id is not None
        and todo.team_id in access.managed_team_ids
    )


def can_edit_todo(todo: Todo, user: User, access: TodoAccess) -> bool:
    """Admins may edit five fields of another todo they may read."""
    return can_read_todo(todo, user, access)


def can_delete_todo(todo: Todo, user: User) -> bool:
    """Deletion and ownership changes never extend to another member's todo."""
    return todo.assignee_id == user.id


def can_change_project(todo: Todo, user: User) -> bool:
    """Reassigning a task, and with it its team, stays owner-only."""
    return todo.assignee_id == user.id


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
