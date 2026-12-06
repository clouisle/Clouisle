"""Colsland personal and project todo endpoints."""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from tortoise.expressions import Case, Q, When
from tortoise.functions import Count
from tortoise.transactions import in_transaction

from app.api import deps
from app.api.v1.colsland.todo_access import (
    TodoAccess,
    accessible_projects,
    apply_project_visibility,
    assignee_fits_project,
    can_assign_todo,
    can_change_project,
    can_delete_todo,
    can_edit_todo,
    can_read_todo,
    can_view_system,
    eligible_assignees,
    eligible_project_assignees,
    managed_teams,
    personal_assignee_candidates,
    project_is_visible,
    require_system_scope,
    require_team_scope,
    resolve_todo_access,
    todo_access_denied,
    todo_not_found,
    validation_error,
    validate_project_choice,
)
from app.core.timezone import now_utc
from app.models.colsland import Todo, TodoPriority, TodoStatus, TodoStatusEvent
from app.models.user import TeamMember, User
from app.schemas.colsland import (
    TODO_PRIORITY_VALUES,
    TODO_STATUS_VALUES,
    TodoCreate,
    TodoListOut,
    TodoMemberOut,
    TodoOut,
    TodoStatusHistoryOut,
    TodoSubtaskAttach,
    TodoSubtaskCandidateOut,
    TodoUpdate,
)
from app.schemas.response import Response, success

router = APIRouter()

BASIC_EDIT_FIELDS = frozenset(
    {"title", "description", "status", "priority", "due_date"}
)
SORT_FIELDS = frozenset(
    {"updated_at", "created_at", "title", "due_date", "priority", "status"}
)
DUE_FILTERS = frozenset({"overdue", "today", "week", "none"})
PRIORITY_ORDER = {
    TodoPriority.NONE.value: -1,
    TodoPriority.LOW.value: 0,
    TodoPriority.NORMAL.value: 1,
    TodoPriority.HIGH.value: 2,
    TodoPriority.URGENT.value: 3,
}
STATUS_ORDER = {
    TodoStatus.BACKLOG.value: 0,
    TodoStatus.TODO.value: 1,
    TodoStatus.IN_PROGRESS.value: 2,
    TodoStatus.BLOCKED.value: 3,
    TodoStatus.DONE.value: 4,
    TodoStatus.CANCELLED.value: 5,
}
CLOSED_STATUSES = (TodoStatus.DONE.value, TodoStatus.CANCELLED.value)


def _clean_title(value: str | None) -> str:
    title = (value or "").strip()
    if not title:
        raise validation_error(field="title")
    return title


def _parse_today(value: str | None) -> date:
    if value is None:
        return now_utc().date()
    try:
        return date.fromisoformat(value)
    except ValueError as error:
        raise validation_error(field="today") from error


def _rank_case(field: str, order: dict[str, int]) -> Case:
    return Case(
        *[When(**{field: value}, then=rank) for value, rank in order.items()],
        default=len(order),
    )


async def _resolve_scope(
    *,
    user: User,
    access: TodoAccess,
    scope: str,
    team_id: UUID | None,
    member: UUID | None,
) -> UUID | None:
    """Return the assignee filter for a scope; ``None`` means every readable row.

    ``mine`` needs neither a team nor project permission. ``team`` requires a
    team the caller administers, and ``system`` is reserved for system
    administrators; both accept an optional member filter.
    """
    value = (scope or "mine").strip()
    if value == "mine":
        if team_id is not None:
            raise validation_error(field="team_id")
        if member is not None:
            raise validation_error(field="member")
        return user.id

    if value == "team":
        if team_id is None:
            raise validation_error(field="team_id")
        require_team_scope(team_id, access)
        if member is None:
            return None
        membership = await TeamMember.filter(team_id=team_id, user_id=member).first()
        if membership is None:
            raise todo_access_denied()
        return member

    if value == "system":
        if team_id is not None:
            raise validation_error(field="team_id")
        require_system_scope(access)
        return member

    raise validation_error(field="scope")


def _apply_filters(
    query: Any,
    *,
    keyword: str | None,
    status: list[str] | None,
    priority: list[str] | None,
    project_ids: list[UUID] | None,
    allowed_project_ids: set[UUID] | None,
    due: str | None,
    today: date,
) -> Any:
    if keyword and keyword.strip():
        # Contract: title search only. Description is not a search surface.
        query = query.filter(title__icontains=keyword.strip())

    if status:
        invalid = sorted(set(status) - set(TODO_STATUS_VALUES))
        if invalid:
            raise validation_error(field="status", invalid=invalid)
        query = query.filter(status__in=list(status))

    if priority:
        invalid = sorted(set(priority) - set(TODO_PRIORITY_VALUES))
        if invalid:
            raise validation_error(field="priority", invalid=invalid)
        query = query.filter(priority__in=list(priority))

    if project_ids:
        # Intersecting with the canonical visible set keeps this filter from
        # becoming a project-visibility oracle: unauthorized ids simply match
        # nothing.
        if allowed_project_ids is None:
            allowed = list(project_ids)
        else:
            allowed = [
                project_id
                for project_id in project_ids
                if project_id in allowed_project_ids
            ]
        if not allowed:
            query = query.filter(id__isnull=True)
        else:
            query = query.filter(project_id__in=allowed)

    if due:
        if due not in DUE_FILTERS:
            raise validation_error(field="due", allowed=sorted(DUE_FILTERS))
        if due == "overdue":
            query = query.filter(due_date__lt=today).exclude(
                status__in=list(CLOSED_STATUSES)
            )
        elif due == "today":
            query = query.filter(due_date=today)
        elif due == "week":
            # Disjoint from ``today``: tomorrow through the following week.
            query = query.filter(
                due_date__gte=today + timedelta(days=1),
                due_date__lte=today + timedelta(days=7),
            )
        else:
            query = query.filter(due_date__isnull=True)

    return query


def _apply_sort(query: Any, sort: str, direction: str) -> Any:
    if sort not in SORT_FIELDS:
        raise validation_error(field="sort", allowed=sorted(SORT_FIELDS))
    if direction not in {"asc", "desc"}:
        raise validation_error(field="direction", allowed=["asc", "desc"])

    descending = direction == "desc"
    ordering: list[str] = []
    if sort == "priority":
        query = query.annotate(
            _todo_priority_rank=_rank_case("priority", PRIORITY_ORDER)
        )
        ordering.append("-_todo_priority_rank" if descending else "_todo_priority_rank")
    elif sort == "status":
        query = query.annotate(_todo_status_rank=_rank_case("status", STATUS_ORDER))
        ordering.append("-_todo_status_rank" if descending else "_todo_status_rank")
    elif sort == "due_date":
        # Keep undated tasks at the bottom for both directions.
        query = query.annotate(
            _todo_due_null=Case(
                When(due_date__isnull=True, then=1),
                default=0,
            )
        )
        ordering.extend(["_todo_due_null", "-due_date" if descending else "due_date"])
    else:
        ordering.append(f"-{sort}" if descending else sort)

    if sort != "updated_at":
        ordering.append("-updated_at")
    ordering.append("id")
    return query.order_by(*ordering)


async def _subtask_counts(
    todo_ids: list[UUID],
    user: User,
    access: TodoAccess,
    allowed_project_ids: set[UUID] | None,
) -> dict[UUID, tuple[int, int]]:
    """Count every subtask visible to the caller, independent of list filters."""
    counts: dict[UUID, tuple[int, int]] = {}
    if not todo_ids:
        return counts

    base = apply_project_visibility(
        Todo.filter(parent_id__in=todo_ids), allowed_project_ids
    )
    if not access.is_superuser:
        readable = Q(created_by_id=user.id) | Q(
            assignee_id=user.id, project_id__isnull=False
        )
        if access.managed_team_ids:
            readable |= Q(
                team_id__in=list(access.managed_team_ids),
                project_id__isnull=False,
            )
        base = base.filter(readable)

    total_rows = (
        await base.annotate(count=Count("id"))
        .group_by("parent_id")
        .values("parent_id", "count")
    )
    done_rows = (
        await base.filter(status=TodoStatus.DONE.value)
        .annotate(count=Count("id"))
        .group_by("parent_id")
        .values("parent_id", "count")
    )
    done = {row["parent_id"]: int(row["count"]) for row in done_rows}
    for row in total_rows:
        parent_id = row["parent_id"]
        counts[parent_id] = (int(row["count"]), done.get(parent_id, 0))
    return counts


def _serialize_todo(
    todo: Todo,
    *,
    user: User,
    access: TodoAccess,
    allowed_project_ids: set[UUID] | None,
    counts: tuple[int, int] = (0, 0),
) -> dict[str, Any]:
    project_id = (
        todo.project_id
        if todo.project_id is not None and project_is_visible(todo, allowed_project_ids)
        else None
    )
    project_name = None
    project_icon = None
    if project_id is not None:
        project = getattr(todo, "project", None)
        if project is not None and project.deleted_at is None:
            project_name = project.name
            project_icon = project.icon

    assignee = todo.assignee
    creator = todo.created_by
    return {
        "id": todo.id,
        "title": todo.title,
        "description": todo.description,
        "status": todo.status,
        "priority": todo.priority,
        "due_date": todo.due_date,
        "project_id": project_id,
        "project_name": project_name,
        "project_icon": project_icon,
        "assignee_id": todo.assignee_id,
        "assignee_name": assignee.username if assignee is not None else None,
        "assignee_avatar_url": assignee.avatar_url if assignee is not None else None,
        "created_by_id": todo.created_by_id,
        "created_by_name": creator.username if creator is not None else None,
        "created_by_avatar_url": creator.avatar_url if creator is not None else None,
        "parent_id": todo.parent_id,
        "updated_at": todo.updated_at,
        "created_at": todo.created_at,
        "can_edit": can_edit_todo(todo, user, access),
        "can_delete": can_delete_todo(todo, user),
        "can_assign": can_assign_todo(todo, user, access),
        "subtask_total": counts[0],
        "subtask_completed": counts[1],
    }


async def _load_authorized_todo(
    todo_id: UUID,
    user: User,
    access: TodoAccess,
    allowed_project_ids: set[UUID] | None,
) -> Todo:
    """Load one todo inside the caller's read boundary.

    This is the single read guard for the detail serializer and the status
    timeline: both paths must agree on not-found, ownership/admin rights and
    project visibility.
    """
    todo = (
        await Todo.filter(id=todo_id)
        .prefetch_related("project", "assignee", "created_by")
        .first()
    )
    if todo is None:
        raise todo_not_found()
    if not can_read_todo(todo, user, access) or not project_is_visible(
        todo, allowed_project_ids
    ):
        raise todo_access_denied()
    return todo


async def _todo_payload(
    todo_id: UUID,
    user: User,
    access: TodoAccess,
    allowed_project_ids: set[UUID] | None,
) -> dict[str, Any]:
    """Serialize one todo after enforcing its read boundary.

    This is the single read guard for every response path. Callers may have
    already checked ownership while holding a lock; repeating the check here
    keeps a future caller from serializing outside the caller's scope.
    """
    todo = await _load_authorized_todo(todo_id, user, access, allowed_project_ids)
    counts = await _subtask_counts([todo.id], user, access, allowed_project_ids)
    return _serialize_todo(
        todo,
        user=user,
        access=access,
        allowed_project_ids=allowed_project_ids,
        counts=counts.get(todo.id, (0, 0)),
    )


async def _record_status_event(
    todo: Todo,
    previous_status: str | None,
    status: str,
    actor: User,
    conn: Any,
) -> None:
    """Append one transition inside the caller's transaction.

    ``actor.username`` is copied, not resolved on read, so a later rename or
    account deletion cannot rewrite what the timeline says happened.
    """
    await TodoStatusEvent.create(
        using_db=conn,
        todo_id=todo.id,
        previous_status=previous_status,
        status=status,
        actor_id=actor.id,
        actor_name=actor.username,
    )


async def _load_locked_todo(todo_id: UUID, conn: Any) -> Todo:
    todo = await Todo.filter(id=todo_id).using_db(conn).select_for_update().first()
    if todo is None:
        raise todo_not_found()
    return todo


async def _move_subtasks_to_project(
    todo_id: UUID, project_id: UUID | None, team_id: UUID | None, conn: Any
) -> None:
    """Cascade a top-level project change to every direct subtask."""
    await (
        Todo.filter(parent_id=todo_id)
        .using_db(conn)
        .update(
            project_id=project_id,
            team_id=team_id,
            updated_at=now_utc(),
        )
    )


async def _sync_subtask_assignee(
    todo_id: UUID, assignee_id: UUID | None, conn: Any
) -> None:
    """Subtasks inherit their parent's assignee and never diverge from it."""
    await (
        Todo.filter(parent_id=todo_id)
        .using_db(conn)
        .update(assignee_id=assignee_id, updated_at=now_utc())
    )


async def _delete_subtasks(todo_id: UUID, conn: Any) -> None:
    await Todo.filter(parent_id=todo_id).using_db(conn).delete()


async def _team_members(team_id: UUID) -> list[dict[str, Any]]:
    memberships = await TeamMember.filter(team_id=team_id).prefetch_related("user")
    items = [
        {"id": membership.user_id, "name": membership.user.username}
        for membership in memberships
    ]
    items.sort(key=lambda item: item["name"].casefold())
    return items


async def _system_members() -> list[dict[str, Any]]:
    """Distinct assignees with a task, so a system-wide member filter can name them."""
    assignee_ids = [
        assignee_id
        for assignee_id in (
            await Todo.all().distinct().values_list("assignee_id", flat=True)
        )
        if assignee_id is not None
    ]
    if not assignee_ids:
        return []
    users = await User.filter(id__in=assignee_ids).values("id", "username")
    items = [{"id": user["id"], "name": user["username"]} for user in users]
    items.sort(key=lambda item: item["name"].casefold())
    return items


def _serialize_projects(projects: list[Any]) -> list[dict[str, Any]]:
    return [
        {
            "id": project.id,
            "name": project.name,
            "icon": project.icon,
            "team_id": project.team_id,
            "team_name": project.team.name if project.team else "",
        }
        for project in projects
    ]


@router.get("", response_model=Response[TodoListOut])
async def list_todos(
    scope: str = "mine",
    team_id: UUID | None = None,
    member: UUID | None = None,
    q: str | None = None,
    status: list[str] | None = Query(default=None),
    priority: list[str] | None = Query(default=None),
    project_id: list[UUID] | None = Query(default=None),
    due: str | None = None,
    today: str | None = None,
    sort: str = "updated_at",
    direction: str = "desc",
    current_user: User = Depends(deps.get_current_active_user),
) -> Any:
    """List the tasks the caller may see, filtered and sorted server-side.

    Every item, aggregate and count in this response comes from the same
    authorized scope. Group counts cannot be derived from another caller's
    page or from the client's loaded rows.
    """
    access = await resolve_todo_access(current_user)
    assignee_id = await _resolve_scope(
        user=current_user,
        access=access,
        scope=scope,
        team_id=team_id,
        member=member,
    )

    projects = await accessible_projects(current_user)
    allowed_project_ids = (
        None if access.is_superuser else {project.id for project in projects}
    )
    teams = await managed_teams(current_user)

    scope_value = (scope or "mine").strip()
    if scope_value == "team":
        # Team scope is project work only: a personal task has no team, and a
        # stale team binding must never surface one.
        authorized = Todo.filter(team_id=team_id, project_id__isnull=False)
    elif scope_value == "system":
        authorized = Todo.all()
    else:
        # "Mine" is created by me or assigned to me, but only where that
        # relationship grants a read: a personal task assigned to me by
        # someone else is never part of my view.
        authorized = Todo.filter(
            Q(project_id__isnull=True, created_by_id=current_user.id)
            | Q(project_id__isnull=False, created_by_id=current_user.id)
            | Q(project_id__isnull=False, assignee_id=current_user.id)
        )
    if scope_value != "mine" and assignee_id is not None:
        # The mine base already selects created-or-assigned rows; a further
        # assignee filter would drop unassigned tasks the caller created.
        authorized = authorized.filter(assignee_id=assignee_id)
    # A todo never widens project visibility: tasks linked to a project the
    # caller cannot currently read (including soft-deleted projects) are
    # outside the read boundary for listing, counts and writes alike.
    authorized = apply_project_visibility(authorized, allowed_project_ids)
    has_tasks = await authorized.exists()

    local_today = _parse_today(today)

    query = _apply_filters(
        authorized,
        keyword=q,
        status=status,
        priority=priority,
        project_ids=project_id,
        allowed_project_ids=allowed_project_ids,
        due=due,
        today=local_today,
    )
    query = _apply_sort(query, sort, direction)
    todos = await query.prefetch_related("project", "assignee", "created_by")

    counts = await _subtask_counts(
        [todo.id for todo in todos], current_user, access, allowed_project_ids
    )
    items = [
        _serialize_todo(
            todo,
            user=current_user,
            access=access,
            allowed_project_ids=allowed_project_ids,
            counts=counts.get(todo.id, (0, 0)),
        )
        for todo in todos
    ]

    if scope_value == "team":
        members = await _team_members(team_id)  # type: ignore[arg-type]
    elif scope_value == "system":
        members = await _system_members()
    else:
        members = []

    return success(
        data={
            "items": items,
            "members": members,
            "projects": _serialize_projects(projects),
            "managed_teams": [{"id": team.id, "name": team.name} for team in teams],
            "can_view_team": access.can_view_team,
            "can_view_system": can_view_system(access),
            "has_tasks": has_tasks,
        }
    )


@router.post("", response_model=Response[TodoOut])
async def create_todo(
    *,
    todo_in: TodoCreate,
    current_user: User = Depends(deps.get_current_active_user),
) -> Any:
    access = await resolve_todo_access(current_user)
    allowed_project_ids = (
        None
        if access.is_superuser
        else {project.id for project in await accessible_projects(current_user)}
    )
    title = _clean_title(todo_in.title)

    if todo_in.parent_id is not None:
        # Locking the parent row serializes subtask creation with a subtree
        # deletion or a parent project change.
        async with in_transaction() as conn:
            parent = await _load_locked_todo(todo_in.parent_id, conn)
            if not can_read_todo(
                parent, current_user, access
            ) or not project_is_visible(parent, allowed_project_ids):
                raise todo_access_denied()
            if parent.parent_id is not None:
                raise validation_error(field="parent_id")
            if todo_in.assignee_id is not None:
                # A subtask inherits its parent's assignee and is never
                # assigned directly, so naming one is rejected rather than
                # silently ignored.
                raise validation_error(field="assignee_id")
            if (
                todo_in.project_id is not None
                and todo_in.project_id != parent.project_id
            ):
                raise validation_error(field="project_id")
            todo = await Todo.create(
                using_db=conn,
                team_id=parent.team_id if parent.project_id is not None else None,
                assignee_id=parent.assignee_id,
                created_by_id=current_user.id,
                project_id=parent.project_id,
                parent_id=parent.id,
                title=title,
                description=todo_in.description,
                status=todo_in.status,
                priority=todo_in.priority,
                due_date=todo_in.due_date,
            )
            await _record_status_event(todo, None, todo.status, current_user, conn)
    else:
        team_id = None
        if todo_in.project_id is not None:
            project = await validate_project_choice(current_user, todo_in.project_id)
            team_id = project.team_id
        if todo_in.assignee_id is not None and not await assignee_fits_project(
            project_id=todo_in.project_id,
            created_by_id=current_user.id,
            candidate_id=todo_in.assignee_id,
        ):
            # Creation-time assignment uses the same eligibility rule as a
            # later reassignment: personal tasks accept only their creator;
            # project tasks accept same-team members who can read the project.
            raise validation_error(field="assignee_id")
        async with in_transaction() as conn:
            todo = await Todo.create(
                using_db=conn,
                team_id=team_id,
                assignee_id=todo_in.assignee_id,
                created_by_id=current_user.id,
                project_id=todo_in.project_id,
                title=title,
                description=todo_in.description,
                status=todo_in.status,
                priority=todo_in.priority,
                due_date=todo_in.due_date,
            )
            await _record_status_event(todo, None, todo.status, current_user, conn)

    return success(
        data=await _todo_payload(todo.id, current_user, access, allowed_project_ids),
        msg_key="todo_created",
    )


@router.get("/assignees", response_model=Response[list[TodoMemberOut]])
async def list_assignee_candidates(
    *,
    project_id: UUID | None = None,
    current_user: User = Depends(deps.get_current_active_user),
) -> Any:
    """List people the caller may assign when creating a task.

    Without a project this is a personal task, whose only eligible assignee is
    its creator. With a project, the project read policy authorizes the caller
    and then supplies the same same-team candidates as the task detail route.
    This static path must stay declared before ``/{todo_id}`` so that
    ``assignees`` is never parsed as a todo id.
    """
    if project_id is None:
        return success(data=personal_assignee_candidates(current_user))
    return success(data=await eligible_project_assignees(project_id, current_user))


@router.get("/{todo_id}", response_model=Response[TodoOut])
async def get_todo(
    *,
    todo_id: UUID,
    current_user: User = Depends(deps.get_current_active_user),
) -> Any:
    access = await resolve_todo_access(current_user)
    allowed_project_ids = (
        None
        if access.is_superuser
        else {project.id for project in await accessible_projects(current_user)}
    )
    return success(
        data=await _todo_payload(todo_id, current_user, access, allowed_project_ids)
    )


@router.get(
    "/{todo_id}/assignees",
    response_model=Response[list[TodoMemberOut]],
)
async def get_todo_assignees(
    *,
    todo_id: UUID,
    current_user: User = Depends(deps.get_current_active_user),
) -> Any:
    """List people this caller may assign to the task.

    The endpoint is itself the assignment permission check: an unreadable task
    is rejected first, and a caller who cannot assign it receives access
    denied instead of an empty selection. Candidates come from the canonical
    project read policy, so assigning by id cannot bypass project membership.
    """
    access = await resolve_todo_access(current_user)
    allowed_project_ids = (
        None
        if access.is_superuser
        else {project.id for project in await accessible_projects(current_user)}
    )
    todo = await _load_authorized_todo(
        todo_id, current_user, access, allowed_project_ids
    )
    return success(data=await eligible_assignees(todo, current_user, access))


@router.get(
    "/{todo_id}/subtask-candidates",
    response_model=Response[list[TodoSubtaskCandidateOut]],
)
async def list_subtask_candidates(
    *,
    todo_id: UUID,
    q: str | None = None,
    current_user: User = Depends(deps.get_current_active_user),
) -> Any:
    """Search tasks the caller may attach below this task.

    A subtask is a regular task with a parent, so attaching an existing task
    must not rewrite its project, assignee or ownership. Candidates are the
    caller's own top-level tasks with the same project and assignee as the
    parent, and without children of their own.
    """
    access = await resolve_todo_access(current_user)
    allowed_project_ids = (
        None
        if access.is_superuser
        else {project.id for project in await accessible_projects(current_user)}
    )
    parent = await _load_authorized_todo(
        todo_id, current_user, access, allowed_project_ids
    )
    if parent.parent_id is not None:
        raise validation_error(field="parent_id")

    query = Todo.filter(
        created_by_id=current_user.id,
        parent_id__isnull=True,
        project_id=parent.project_id,
        team_id=parent.team_id,
    ).exclude(id=parent.id)
    query = (
        query.filter(assignee_id__isnull=True)
        if parent.assignee_id is None
        else query.filter(assignee_id=parent.assignee_id)
    )
    keyword = (q or "").strip()
    if keyword:
        query = query.filter(title__icontains=keyword)
    candidates = await query.order_by("-updated_at", "-id").limit(50)
    if not candidates:
        return success(data=[])

    parent_ids = await Todo.filter(
        parent_id__in=[candidate.id for candidate in candidates]
    ).values_list("parent_id", flat=True)
    blocked = set(parent_ids)
    return success(
        data=[
            {
                "id": candidate.id,
                "title": candidate.title,
                "status": candidate.status,
            }
            for candidate in candidates
            if candidate.id not in blocked
        ][:20]
    )


@router.post("/{todo_id}/subtasks", response_model=Response[TodoOut])
async def attach_subtask(
    *,
    todo_id: UUID,
    payload: TodoSubtaskAttach,
    current_user: User = Depends(deps.get_current_active_user),
) -> Any:
    """Attach an existing owned task as a subtask of this task."""
    access = await resolve_todo_access(current_user)
    allowed_project_ids = (
        None
        if access.is_superuser
        else {project.id for project in await accessible_projects(current_user)}
    )
    parent = await _load_authorized_todo(
        todo_id, current_user, access, allowed_project_ids
    )
    if parent.parent_id is not None:
        raise validation_error(field="parent_id")

    async with in_transaction() as conn:
        locked_parent = await _load_locked_todo(parent.id, conn)
        child = await _load_locked_todo(payload.todo_id, conn)
        if not can_read_todo(child, current_user, access) or not project_is_visible(
            child, allowed_project_ids
        ):
            raise todo_access_denied()
        if child.created_by_id != current_user.id:
            # Reparenting is an ownership change; admins never gain it.
            raise todo_access_denied()
        if child.id == parent.id or child.parent_id is not None:
            raise validation_error(field="todo_id")
        if (
            child.project_id != locked_parent.project_id
            or child.assignee_id != locked_parent.assignee_id
        ):
            raise validation_error(field="todo_id")
        if await Todo.filter(parent_id=child.id).using_db(conn).exists():
            raise validation_error(field="todo_id")
        await (
            Todo.filter(id=child.id)
            .using_db(conn)
            .update(parent_id=locked_parent.id, updated_at=now_utc())
        )

    return success(
        data=await _todo_payload(child.id, current_user, access, allowed_project_ids)
    )


@router.get(
    "/{todo_id}/status-history",
    response_model=Response[list[TodoStatusHistoryOut]],
)
async def get_status_history(
    *,
    todo_id: UUID,
    current_user: User = Depends(deps.get_current_active_user),
) -> Any:
    """Return one task's recorded transitions, newest first.

    Authorization reuses the detail read guard, so an unreadable task is
    rejected before any event row is touched and the response cannot reveal
    that history exists. Only the timeline endpoint reads this table; list and
    card payloads stay unchanged.
    """
    access = await resolve_todo_access(current_user)
    allowed_project_ids = (
        None
        if access.is_superuser
        else {project.id for project in await accessible_projects(current_user)}
    )
    todo = await _load_authorized_todo(
        todo_id, current_user, access, allowed_project_ids
    )

    events = await TodoStatusEvent.filter(todo_id=todo.id).order_by(
        "-created_at", "-id"
    )
    return success(
        data=[
            {
                "id": event.id,
                "previous_status": event.previous_status,
                "status": event.status,
                "actor_name": event.actor_name,
                "created_at": event.created_at,
            }
            for event in events
        ]
    )


@router.patch("/{todo_id}", response_model=Response[TodoOut])
async def update_todo(
    *,
    todo_id: UUID,
    todo_in: TodoUpdate,
    current_user: User = Depends(deps.get_current_active_user),
) -> Any:
    access = await resolve_todo_access(current_user)
    allowed_project_ids = (
        None
        if access.is_superuser
        else {project.id for project in await accessible_projects(current_user)}
    )
    provided = todo_in.model_fields_set
    unknown = provided - BASIC_EDIT_FIELDS - {"project_id", "assignee_id"}
    if unknown:
        raise validation_error(field="fields", invalid=sorted(unknown))

    async with in_transaction() as conn:
        todo = await _load_locked_todo(todo_id, conn)
        if not can_read_todo(todo, current_user, access) or not project_is_visible(
            todo, allowed_project_ids
        ):
            raise todo_access_denied()

        owner = can_change_project(todo, current_user)
        project_supplied = "project_id" in provided
        assignee_supplied = "assignee_id" in provided
        if assignee_supplied:
            if todo.parent_id is not None:
                # Subtasks inherit the parent's assignee and are never
                # assigned directly.
                raise validation_error(field="assignee_id")
            if not can_assign_todo(todo, current_user, access):
                raise todo_access_denied()

        team_id = todo.team_id
        if project_supplied:
            if not owner:
                # Admin edit rights never include another member's ownership.
                raise todo_access_denied()
            if todo.parent_id is not None:
                # A subtask inherits its parent's project.
                raise validation_error(field="project_id")
            if todo_in.project_id is None:
                team_id = None
            else:
                project = await validate_project_choice(
                    current_user, todo_in.project_id
                )
                team_id = project.team_id

        project_changed = project_supplied and todo_in.project_id != todo.project_id
        assignee_changed = assignee_supplied and (
            todo_in.assignee_id != todo.assignee_id
        )
        final_assignee = todo_in.assignee_id if assignee_supplied else todo.assignee_id
        if (assignee_supplied or project_changed) and final_assignee is not None:
            # An assignment must keep read access under the resulting project.
            # Project moves therefore require clearing an ineligible assignee
            # first instead of silently orphaning the task.
            if not await assignee_fits_project(
                project_id=(
                    todo_in.project_id if project_supplied else todo.project_id
                ),
                created_by_id=todo.created_by_id,
                candidate_id=final_assignee,
            ):
                field = "assignee_id" if assignee_supplied else "project_id"
                raise validation_error(field=field)

        fields: dict[str, Any] = {}
        if "title" in provided:
            fields["title"] = _clean_title(todo_in.title)
        if "description" in provided:
            fields["description"] = todo_in.description
        if "status" in provided:
            if todo_in.status is None:
                raise validation_error(field="status")
            fields["status"] = todo_in.status
        if "priority" in provided:
            if todo_in.priority is None:
                raise validation_error(field="priority")
            fields["priority"] = todo_in.priority
        if "due_date" in provided:
            fields["due_date"] = todo_in.due_date
        if assignee_changed:
            fields["assignee_id"] = todo_in.assignee_id
        if project_changed:
            fields["project_id"] = todo_in.project_id
            fields["team_id"] = team_id

        if fields:
            fields["updated_at"] = now_utc()
            await Todo.filter(id=todo.id).using_db(conn).update(**fields)
            if "status" in provided and fields["status"] != todo.status:
                await _record_status_event(
                    todo, todo.status, fields["status"], current_user, conn
                )
            if project_changed:
                await _move_subtasks_to_project(
                    todo.id, todo_in.project_id, team_id, conn
                )
            if assignee_changed:
                await _sync_subtask_assignee(todo.id, todo_in.assignee_id, conn)

    return success(
        data=await _todo_payload(todo_id, current_user, access, allowed_project_ids),
        msg_key="todo_updated",
    )


@router.delete("/{todo_id}", response_model=Response[dict])
async def delete_todo(
    *,
    todo_id: UUID,
    current_user: User = Depends(deps.get_current_active_user),
) -> Any:
    access = await resolve_todo_access(current_user)
    allowed_project_ids = (
        None
        if access.is_superuser
        else {project.id for project in await accessible_projects(current_user)}
    )

    async with in_transaction() as conn:
        todo = await _load_locked_todo(todo_id, conn)
        if not can_read_todo(todo, current_user, access) or not project_is_visible(
            todo, allowed_project_ids
        ):
            raise todo_access_denied()
        if not can_delete_todo(todo, current_user):
            raise todo_access_denied()
        if todo.parent_id is None:
            await _delete_subtasks(todo.id, conn)
        await Todo.filter(id=todo.id).using_db(conn).delete()

    return success(data={"id": str(todo_id)}, msg_key="todo_deleted")
