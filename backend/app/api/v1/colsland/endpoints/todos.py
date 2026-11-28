"""Colsland personal todo endpoints."""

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
    TodoTeamAccess,
    can_delete_todo,
    can_edit_todo,
    can_read_todo,
    require_todo_team_access,
    todo_access_denied,
    todo_not_found,
    validate_project_choice,
    visible_project_ids,
    visible_projects,
)
from app.core.timezone import now_utc
from app.models.colsland import Todo, TodoPriority, TodoStatus, TodoStatusEvent
from app.models.user import TeamMember, User
from app.schemas.colsland import (
    TODO_PRIORITY_VALUES,
    TODO_STATUS_VALUES,
    TodoCreate,
    TodoListOut,
    TodoOut,
    TodoStatusHistoryOut,
    TodoUpdate,
)
from app.schemas.response import BusinessError, Response, ResponseCode, success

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


def _validation_error(**data: Any) -> BusinessError:
    return BusinessError(
        code=ResponseCode.VALIDATION_ERROR,
        msg_key="validation_error",
        data=data or None,
    )


def _clean_title(value: str | None) -> str:
    title = (value or "").strip()
    if not title:
        raise _validation_error(field="title")
    return title


def _parse_today(value: str | None) -> date:
    if value is None:
        return now_utc().date()
    try:
        return date.fromisoformat(value)
    except ValueError as error:
        raise _validation_error(field="today") from error


def _rank_case(field: str, order: dict[str, int]) -> Case:
    return Case(
        *[When(**{field: value}, then=rank) for value, rank in order.items()],
        default=len(order),
    )


async def _resolve_scope(
    team_id: UUID, user: User, access: TodoTeamAccess, scope: str
) -> UUID | None:
    """Return the assignee filter for a scope; ``None`` means the whole team.

    Only team admins may widen the scope. ``scope`` is either ``mine``,
    ``all`` or the UUID of another member of the same team.
    """
    value = (scope or "mine").strip()
    if value == "mine":
        return user.id
    if value == "all":
        if not access.is_admin:
            raise todo_access_denied()
        return None

    try:
        member_id = UUID(value)
    except ValueError as error:
        raise _validation_error(field="scope") from error

    if not access.is_admin:
        raise todo_access_denied()
    membership = await TeamMember.filter(team_id=team_id, user_id=member_id).first()
    if membership is None:
        raise todo_access_denied()
    return member_id


def _apply_filters(
    query: Any,
    *,
    keyword: str | None,
    status: list[str] | None,
    priority: list[str] | None,
    project_ids: list[UUID] | None,
    allowed_project_ids: set[UUID],
    due: str | None,
    today: date,
) -> Any:
    if keyword and keyword.strip():
        # Contract: title search only. Description is not a search surface.
        query = query.filter(title__icontains=keyword.strip())

    if status:
        invalid = sorted(set(status) - set(TODO_STATUS_VALUES))
        if invalid:
            raise _validation_error(field="status", invalid=invalid)
        query = query.filter(status__in=list(status))

    if priority:
        invalid = sorted(set(priority) - set(TODO_PRIORITY_VALUES))
        if invalid:
            raise _validation_error(field="priority", invalid=invalid)
        query = query.filter(priority__in=list(priority))

    if project_ids:
        # Intersecting with the canonical visible set keeps this filter from
        # becoming a project-visibility oracle: unauthorized ids simply match
        # nothing.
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
            raise _validation_error(field="due", allowed=sorted(DUE_FILTERS))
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
        raise _validation_error(field="sort", allowed=sorted(SORT_FIELDS))
    if direction not in {"asc", "desc"}:
        raise _validation_error(field="direction", allowed=["asc", "desc"])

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


def _project_visibility_q(allowed_project_ids: set[UUID]) -> Q:
    """Tasks with no project, or with a project inside the readable set."""
    condition = Q(project_id__isnull=True)
    if allowed_project_ids:
        condition |= Q(project_id__in=list(allowed_project_ids))
    return condition


def _project_is_visible(todo: Todo, allowed_project_ids: set[UUID]) -> bool:
    return todo.project_id is None or todo.project_id in allowed_project_ids


async def _subtask_counts(
    todo_ids: list[UUID],
    user: User,
    access: TodoTeamAccess,
    allowed_project_ids: set[UUID],
) -> dict[UUID, tuple[int, int]]:
    """Count every subtask visible to the caller, independent of list filters."""
    counts: dict[UUID, tuple[int, int]] = {}
    if not todo_ids:
        return counts

    base = Todo.filter(parent_id__in=todo_ids).filter(
        _project_visibility_q(allowed_project_ids)
    )
    if not access.is_admin:
        base = base.filter(assignee_id=user.id)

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
    access: TodoTeamAccess,
    visible_project_ids: set[UUID],
    counts: tuple[int, int] = (0, 0),
) -> dict[str, Any]:
    project_id = todo.project_id if todo.project_id in visible_project_ids else None
    project_name = None
    project_icon = None
    if project_id is not None:
        project = getattr(todo, "project", None)
        if project is not None and project.deleted_at is None:
            project_name = project.name
            project_icon = project.icon

    assignee = todo.assignee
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
        "assignee_name": assignee.username,
        "parent_id": todo.parent_id,
        "updated_at": todo.updated_at,
        "created_at": todo.created_at,
        "can_edit": can_edit_todo(todo, user, access),
        "can_delete": can_delete_todo(todo, user),
        "subtask_total": counts[0],
        "subtask_completed": counts[1],
    }


async def _load_authorized_todo(
    todo_id: UUID, user: User, access: TodoTeamAccess, team_id: UUID
) -> tuple[Todo, set[UUID]]:
    """Load one todo inside the caller's read boundary.

    This is the single read guard for the detail serializer and the status
    timeline: both paths must agree on not-found, ownership/admin rights and
    project visibility.
    """
    todo = (
        await Todo.filter(id=todo_id, team_id=team_id)
        .prefetch_related("project", "assignee")
        .first()
    )
    if todo is None:
        raise todo_not_found()
    project_ids = await visible_project_ids(team_id, user)
    if not can_read_todo(todo, user, access) or not _project_is_visible(
        todo, project_ids
    ):
        raise todo_access_denied()
    return todo, project_ids


async def _todo_payload(
    todo_id: UUID, user: User, access: TodoTeamAccess, team_id: UUID
) -> dict[str, Any]:
    """Serialize one todo after enforcing its read boundary.

    This is the single read guard for every response path. Callers may have
    already checked ownership while holding a lock; repeating the check here
    keeps a future caller from serializing outside the caller's scope.
    """
    todo, project_ids = await _load_authorized_todo(todo_id, user, access, team_id)
    counts = await _subtask_counts([todo.id], user, access, project_ids)
    return _serialize_todo(
        todo,
        user=user,
        access=access,
        visible_project_ids=project_ids,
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


async def _load_locked_todo(todo_id: UUID, team_id: UUID, conn: Any) -> Todo:
    todo = (
        await Todo.filter(id=todo_id, team_id=team_id)
        .using_db(conn)
        .select_for_update()
        .first()
    )
    if todo is None:
        raise todo_not_found()
    return todo


async def _move_subtasks_to_project(
    todo_id: UUID, project_id: UUID | None, conn: Any
) -> None:
    """Cascade a top-level project change to every direct subtask."""
    await (
        Todo.filter(parent_id=todo_id)
        .using_db(conn)
        .update(project_id=project_id, updated_at=now_utc())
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


@router.get("", response_model=Response[TodoListOut])
async def list_todos(
    team_id: UUID,
    scope: str = "mine",
    q: str | None = None,
    status: list[str] | None = Query(default=None),
    priority: list[str] | None = Query(default=None),
    project_id: list[UUID] | None = Query(default=None),
    due: str | None = None,
    today: str | None = None,
    sort: str = "updated_at",
    direction: str = "desc",
    current_user: User = Depends(deps.PermissionChecker("project:read")),
) -> Any:
    """List the tasks the caller may see, filtered and sorted server-side.

    Every item, aggregate and count in this response comes from the same
    authorized scope. Group counts cannot be derived from another caller's
    page or from the client's loaded rows.
    """
    access = await require_todo_team_access(team_id, current_user)
    assignee_id = await _resolve_scope(team_id, current_user, access, scope)

    projects = await visible_projects(team_id, current_user)
    allowed_project_ids = {project.id for project in projects}

    # A todo never widens project visibility: tasks linked to a project the
    # caller cannot currently read (including soft-deleted projects) are
    # outside the read boundary for listing, counts and writes alike.
    authorized = Todo.filter(team_id=team_id).filter(
        _project_visibility_q(allowed_project_ids)
    )
    if assignee_id is not None:
        authorized = authorized.filter(assignee_id=assignee_id)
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
    todos = await query.prefetch_related("project", "assignee")

    counts = await _subtask_counts(
        [todo.id for todo in todos], current_user, access, allowed_project_ids
    )
    items = [
        _serialize_todo(
            todo,
            user=current_user,
            access=access,
            visible_project_ids=allowed_project_ids,
            counts=counts.get(todo.id, (0, 0)),
        )
        for todo in todos
    ]

    return success(
        data={
            "items": items,
            # Only a team admin can open the member scope; skip the roster
            # query entirely for members.
            "members": await _team_members(team_id) if access.is_admin else [],
            "projects": [
                {"id": project.id, "name": project.name, "icon": project.icon}
                for project in projects
            ],
            "can_view_team": access.is_admin,
            "has_tasks": has_tasks,
        }
    )


@router.post("", response_model=Response[TodoOut])
async def create_todo(
    *,
    team_id: UUID,
    todo_in: TodoCreate,
    current_user: User = Depends(deps.PermissionChecker("project:update")),
) -> Any:
    access = await require_todo_team_access(team_id, current_user, write=True)
    title = _clean_title(todo_in.title)

    if todo_in.parent_id is not None:
        # Locking the parent row serializes subtask creation with a subtree
        # deletion or a parent project change.
        async with in_transaction() as conn:
            parent = await _load_locked_todo(todo_in.parent_id, team_id, conn)
            parent_project_ids = await visible_project_ids(team_id, current_user)
            if parent.assignee_id != current_user.id or not _project_is_visible(
                parent, parent_project_ids
            ):
                raise todo_access_denied()
            if parent.parent_id is not None:
                raise _validation_error(field="parent_id")
            if (
                todo_in.project_id is not None
                and todo_in.project_id != parent.project_id
            ):
                raise _validation_error(field="project_id")
            todo = await Todo.create(
                using_db=conn,
                team_id=team_id,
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
        async with in_transaction() as conn:
            if todo_in.project_id is not None:
                await validate_project_choice(team_id, current_user, todo_in.project_id)
            todo = await Todo.create(
                using_db=conn,
                team_id=team_id,
                assignee_id=current_user.id,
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
        data=await _todo_payload(todo.id, current_user, access, team_id),
        msg_key="todo_created",
    )


@router.get("/{todo_id}", response_model=Response[TodoOut])
async def get_todo(
    *,
    team_id: UUID,
    todo_id: UUID,
    current_user: User = Depends(deps.PermissionChecker("project:read")),
) -> Any:
    access = await require_todo_team_access(team_id, current_user)
    return success(data=await _todo_payload(todo_id, current_user, access, team_id))


@router.get(
    "/{todo_id}/status-history",
    response_model=Response[list[TodoStatusHistoryOut]],
)
async def get_status_history(
    *,
    team_id: UUID,
    todo_id: UUID,
    current_user: User = Depends(deps.PermissionChecker("project:read")),
) -> Any:
    """Return one task's recorded transitions, newest first.

    Authorization reuses the detail read guard, so an unreadable task is
    rejected before any event row is touched and the response cannot reveal
    that history exists. Only the timeline endpoint reads this table; list and
    card payloads stay unchanged.
    """
    access = await require_todo_team_access(team_id, current_user)
    todo, _ = await _load_authorized_todo(todo_id, current_user, access, team_id)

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
    team_id: UUID,
    todo_id: UUID,
    todo_in: TodoUpdate,
    current_user: User = Depends(deps.PermissionChecker("project:update")),
) -> Any:
    access = await require_todo_team_access(team_id, current_user, write=True)
    provided = todo_in.model_fields_set
    unknown = provided - BASIC_EDIT_FIELDS - {"project_id"}
    if unknown:
        raise _validation_error(field="fields", invalid=sorted(unknown))

    async with in_transaction() as conn:
        todo = await _load_locked_todo(todo_id, team_id, conn)
        current_project_ids = await visible_project_ids(team_id, current_user)
        if not can_read_todo(todo, current_user, access) or not _project_is_visible(
            todo, current_project_ids
        ):
            raise todo_access_denied()

        owner = todo.assignee_id == current_user.id
        project_supplied = "project_id" in provided
        if project_supplied:
            if not owner:
                # Admin edit rights never include another member's ownership.
                raise todo_access_denied()
            if todo.parent_id is not None:
                # A subtask inherits its parent's project.
                raise _validation_error(field="project_id")
            if todo_in.project_id is not None:
                await validate_project_choice(team_id, current_user, todo_in.project_id)

        fields: dict[str, Any] = {}
        if "title" in provided:
            fields["title"] = _clean_title(todo_in.title)
        if "description" in provided:
            fields["description"] = todo_in.description
        if "status" in provided:
            if todo_in.status is None:
                raise _validation_error(field="status")
            fields["status"] = todo_in.status
        if "priority" in provided:
            if todo_in.priority is None:
                raise _validation_error(field="priority")
            fields["priority"] = todo_in.priority
        if "due_date" in provided:
            fields["due_date"] = todo_in.due_date
        project_changed = project_supplied and todo_in.project_id != todo.project_id
        if project_changed:
            fields["project_id"] = todo_in.project_id

        if fields:
            fields["updated_at"] = now_utc()
            await Todo.filter(id=todo.id).using_db(conn).update(**fields)
            if "status" in provided and fields["status"] != todo.status:
                await _record_status_event(
                    todo, todo.status, fields["status"], current_user, conn
                )
            if project_changed:
                await _move_subtasks_to_project(todo.id, todo_in.project_id, conn)

    return success(
        data=await _todo_payload(todo_id, current_user, access, team_id),
        msg_key="todo_updated",
    )


@router.delete("/{todo_id}", response_model=Response[dict])
async def delete_todo(
    *,
    team_id: UUID,
    todo_id: UUID,
    current_user: User = Depends(deps.PermissionChecker("project:update")),
) -> Any:
    access = await require_todo_team_access(team_id, current_user, write=True)

    async with in_transaction() as conn:
        todo = await _load_locked_todo(todo_id, team_id, conn)
        project_ids = await visible_project_ids(team_id, current_user)
        if not can_read_todo(todo, current_user, access) or not _project_is_visible(
            todo, project_ids
        ):
            raise todo_access_denied()
        if not can_delete_todo(todo, current_user):
            raise todo_access_denied()
        if todo.parent_id is None:
            await _delete_subtasks(todo.id, conn)
        await Todo.filter(id=todo.id).using_db(conn).delete()

    return success(data={"id": str(todo_id)}, msg_key="todo_deleted")
