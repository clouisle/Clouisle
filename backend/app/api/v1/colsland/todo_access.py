"""Authorization boundaries for the Colsland todo resource.

Todo reads and writes are personal-first: a member sees and edits todos they
are assigned. Team admins may additionally read every todo in the team and
edit the five basic fields of another member's todo. Todo rights never widen
project visibility; project associations are always checked against the
canonical Colsland project policy.
"""

from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID

from app.api.team_access import TEAM_ADMIN_ROLES, check_team_permission
from app.api.v1.colsland.access import check_project_access, project_access_filter
from app.models.colsland import Project, Todo
from app.models.user import TeamMember, User
from app.schemas.response import BusinessError, ResponseCode


@dataclass(slots=True)
class TodoTeamAccess:
    """Resolved todo permissions inside one team."""

    membership: TeamMember
    team_role: str
    is_admin: bool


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


def not_team_member() -> BusinessError:
    return BusinessError(
        code=ResponseCode.NOT_TEAM_MEMBER,
        msg_key="not_team_member",
        status_code=403,
    )


async def require_todo_team_access(
    team_id: UUID, user: User, *, write: bool = False
) -> TodoTeamAccess:
    """Require an explicit team membership and the matching team permission.

    The membership lookup is deliberately performed even for superusers.
    ``check_team_permission`` short-circuits for superusers, but a Colsland
    todo namespace must never be reachable by an account that is not a member
    of the team whose URL it used.
    """
    membership = await TeamMember.filter(team_id=team_id, user_id=user.id).first()
    if membership is None:
        raise not_team_member()

    await check_team_permission(
        team_id, user, "project:update" if write else "project:read"
    )
    return TodoTeamAccess(
        membership=membership,
        team_role=membership.role,
        is_admin=membership.role in TEAM_ADMIN_ROLES,
    )


def can_read_todo(todo: Todo, user: User, access: TodoTeamAccess) -> bool:
    """A todo is readable by its assignee and by team admins."""
    return access.is_admin or todo.assignee_id == user.id


def can_edit_todo(todo: Todo, user: User, access: TodoTeamAccess) -> bool:
    """Admins may edit five fields of any team todo; members only their own."""
    return access.is_admin or todo.assignee_id == user.id


def can_delete_todo(todo: Todo, user: User) -> bool:
    """Deletion and ownership changes never extend to another member's todo."""
    return todo.assignee_id == user.id


async def visible_projects(team_id: UUID, user: User) -> list[Project]:
    """Return team projects the caller may read under the canonical policy."""
    query = Project.filter(team_id=team_id, deleted_at__isnull=True)
    access_filter = await project_access_filter(user)
    if access_filter is not None:
        query = query.filter(access_filter)
    return await query.order_by("name", "id")


async def visible_project_ids(team_id: UUID, user: User) -> set[UUID]:
    return {project.id for project in await visible_projects(team_id, user)}


async def validate_project_choice(
    team_id: UUID, user: User, project_id: UUID
) -> Project:
    """Resolve an optional project association without widening visibility.

    Soft-deleted projects are indistinguishable from absent projects, and the
    canonical project access check still applies even for team admins.
    """
    project = await Project.filter(
        id=project_id, team_id=team_id, deleted_at__isnull=True
    ).first()
    if project is None:
        raise BusinessError(
            code=ResponseCode.PROJECT_NOT_FOUND,
            msg_key="project_not_found",
            status_code=404,
        )
    await check_project_access(project.id, user)
    return project
