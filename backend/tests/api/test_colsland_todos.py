"""Behavior tests for the Colsland todo resource."""

from __future__ import annotations

from contextlib import contextmanager
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import pytest
from pydantic import ValidationError
from tortoise import Tortoise

from app.api.v1.colsland import access as project_access
from app.api.v1.colsland import todo_access
from app.api.v1.colsland.endpoints import todos
from app.models.colsland import (
    Project,
    ProjectMember,
    Todo,
    TodoPriority,
    TodoStatus,
    TodoStatusEvent,
)
from app.models.user import Team, TeamMember, User
from app.schemas.colsland import TodoCreate, TodoUpdate
from app.schemas.response import BusinessError, ResponseCode


async def _init_db() -> None:
    await Tortoise.init(db_url="sqlite://:memory:", modules={"models": ["app.models"]})
    await Tortoise.generate_schemas()


def _actor(user: User, *, superuser: bool = False) -> SimpleNamespace:
    return SimpleNamespace(id=user.id, username=user.username, is_superuser=superuser)


async def _make_user(username: str) -> User:
    return await User.create(
        username=username,
        email=f"{username}@example.com",
        hashed_password="x",
    )


async def _make_task(
    team: Team,
    user: User,
    *,
    title: str = "Task",
    status: str = TodoStatus.TODO.value,
    priority: str = TodoPriority.NORMAL.value,
    due_date: date | None = None,
    project_id=None,
    parent_id=None,
    description: str | None = None,
) -> Todo:
    return await Todo.create(
        team_id=team.id,
        assignee_id=user.id,
        created_by_id=user.id,
        project_id=project_id,
        parent_id=parent_id,
        title=title,
        description=description,
        status=status,
        priority=priority,
        due_date=due_date,
    )


async def _call_list(team_id, user, **overrides):
    params = {
        "team_id": team_id,
        "scope": "mine",
        "q": None,
        "status": None,
        "priority": None,
        "project_id": None,
        "due": None,
        "today": None,
        "sort": "updated_at",
        "direction": "desc",
        "current_user": user,
    }
    params.update(overrides)
    return await todos.list_todos(**params)


@contextmanager
def _patched_permissions():
    todo_check = AsyncMock()
    project_check = AsyncMock()
    with (
        patch.object(todo_access, "check_team_permission", todo_check),
        patch.object(project_access, "check_team_permission", project_check),
    ):
        yield todo_check


@pytest.mark.anyio
async def test_scopes_are_personal_and_admin_only():
    await _init_db()
    try:
        alice = await _make_user("alice")
        bob = await _make_user("bob")
        carol = await _make_user("carol")
        team = await Team.create(name="Team A")
        await TeamMember.create(team_id=team.id, user_id=alice.id, role="member")
        await TeamMember.create(team_id=team.id, user_id=bob.id, role="member")
        await TeamMember.create(team_id=team.id, user_id=carol.id, role="admin")
        project = await Project.create(team_id=team.id, name="Alpha", icon="/logo.png")
        await ProjectMember.create(
            project_id=project.id, user_id=alice.id, role="editor"
        )

        alice_task = await _make_task(
            team, alice, title="Alice task", project_id=project.id
        )
        alice_done = await _make_task(
            team, alice, title="Alice done", status=TodoStatus.DONE.value
        )
        await _make_task(team, bob, title="Bob task")

        with _patched_permissions():
            mine = await _call_list(team.id, _actor(alice))
            data = mine["data"]
            assert {item["id"] for item in data["items"]} == {
                alice_task.id,
                alice_done.id,
            }
            assert data["can_view_team"] is False
            assert {item["id"]: item["project_icon"] for item in data["items"]} == {
                alice_task.id: "/logo.png",
                alice_done.id: None,
            }
            # Non-admins never receive the team roster.
            assert data["members"] == []
            assert data["projects"] == [
                {"id": project.id, "name": "Alpha", "icon": "/logo.png"}
            ]
            assert data["has_tasks"] is True

            with pytest.raises(BusinessError) as denied:
                await _call_list(team.id, _actor(alice), scope="all")
            assert denied.value.status_code == 403

            with pytest.raises(BusinessError):
                await _call_list(team.id, _actor(alice), scope=str(bob.id))

            everything = await _call_list(team.id, _actor(carol), scope="all")
            assert everything["data"]["can_view_team"] is True
            assert [member["name"] for member in everything["data"]["members"]] == [
                "alice",
                "bob",
                "carol",
            ]
            assert len(everything["data"]["items"]) == 3

            bob_only = await _call_list(team.id, _actor(carol), scope=str(bob.id))
            assert [item["title"] for item in bob_only["data"]["items"]] == ["Bob task"]

            with pytest.raises(BusinessError):
                await _call_list(team.id, _actor(carol), scope=str(uuid4()))
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_filters_sorting_and_title_search():
    await _init_db()
    try:
        alice = await _make_user("alice")
        team = await Team.create(name="Team filters")
        await TeamMember.create(team_id=team.id, user_id=alice.id, role="member")
        project = await Project.create(team_id=team.id, name="Filtered")
        await ProjectMember.create(
            project_id=project.id, user_id=alice.id, role="editor"
        )
        today = date(2026, 11, 27)

        urgent = await _make_task(
            team,
            alice,
            title="Ship release",
            priority=TodoPriority.URGENT.value,
            due_date=today - timedelta(days=1),
            project_id=project.id,
        )
        today_task = await _make_task(team, alice, title="Due today", due_date=today)
        tomorrow = await _make_task(
            team, alice, title="Tomorrow", due_date=today + timedelta(days=1)
        )
        week_edge = await _make_task(
            team, alice, title="Next week", due_date=today + timedelta(days=7)
        )
        await _make_task(
            team, alice, title="Beyond week", due_date=today + timedelta(days=8)
        )
        closed_overdue = await _make_task(
            team,
            alice,
            title="Closed overdue",
            status=TodoStatus.DONE.value,
            due_date=today - timedelta(days=2),
        )
        no_due = await _make_task(team, alice, title="No due")
        unprioritized = await _make_task(
            team,
            alice,
            title="Unrelated title",
            priority=TodoPriority.NONE.value,
            description="db migration notes",
            due_date=today + timedelta(days=30),
        )

        with _patched_permissions():

            def ids(result):
                return {item["id"] for item in result["data"]["items"]}

            assert ids(
                await _call_list(
                    team.id, _actor(alice), due="overdue", today=today.isoformat()
                )
            ) == {urgent.id}
            assert ids(
                await _call_list(
                    team.id, _actor(alice), due="today", today=today.isoformat()
                )
            ) == {today_task.id}
            assert ids(
                await _call_list(
                    team.id, _actor(alice), due="week", today=today.isoformat()
                )
            ) == {tomorrow.id, week_edge.id}
            assert ids(
                await _call_list(
                    team.id, _actor(alice), due="none", today=today.isoformat()
                )
            ) == {no_due.id}

            assert ids(await _call_list(team.id, _actor(alice), status=["done"])) == {
                closed_overdue.id
            }
            assert ids(
                await _call_list(
                    team.id,
                    _actor(alice),
                    priority=[TodoPriority.URGENT.value],
                )
            ) == {urgent.id}
            assert ids(
                await _call_list(team.id, _actor(alice), project_id=[project.id])
            ) == {urgent.id}
            # An unreadable project id narrows to nothing instead of leaking.
            assert (
                ids(await _call_list(team.id, _actor(alice), project_id=[uuid4()]))
                == set()
            )

            assert ids(await _call_list(team.id, _actor(alice), q="release")) == {
                urgent.id
            }
            assert (
                ids(await _call_list(team.id, _actor(alice), q="db migration")) == set()
            )

            assert ids(await _call_list(team.id, _actor(alice), priority=["none"])) == {
                unprioritized.id
            }
            by_priority = await _call_list(
                team.id,
                _actor(alice),
                sort="priority",
                direction="asc",
            )
            assert by_priority["data"]["items"][0]["id"] == unprioritized.id
            assert by_priority["data"]["items"][-1]["id"] == urgent.id
            by_priority_desc = await _call_list(
                team.id,
                _actor(alice),
                sort="priority",
                direction="desc",
            )
            assert by_priority_desc["data"]["items"][0]["id"] == urgent.id

            dated = await _call_list(
                team.id, _actor(alice), sort="due_date", direction="asc"
            )
            assert dated["data"]["items"][-1]["id"] == no_due.id

            by_status = await _call_list(
                team.id, _actor(alice), sort="status", direction="asc"
            )
            assert by_status["data"]["items"][-1]["id"] == closed_overdue.id

            for kwargs in (
                {"sort": "nope"},
                {"direction": "sideways"},
                {"status": ["nope"]},
                {"priority": ["nope"]},
                {"due": "someday"},
                {"today": "not-a-date"},
                {"scope": "not-a-uuid"},
            ):
                with pytest.raises(BusinessError) as error:
                    await _call_list(team.id, _actor(alice), **kwargs)
                assert error.value.code == ResponseCode.VALIDATION_ERROR
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_read_and_write_boundaries_for_members_and_admins():
    await _init_db()
    try:
        alice = await _make_user("alice")
        bob = await _make_user("bob")
        carol = await _make_user("carol")
        team = await Team.create(name="Team boundaries")
        other_team = await Team.create(name="Other team")
        for user, role in ((alice, "member"), (bob, "member"), (carol, "admin")):
            await TeamMember.create(team_id=team.id, user_id=user.id, role=role)
        await TeamMember.create(team_id=other_team.id, user_id=bob.id, role="member")

        visible = await Project.create(team_id=team.id, name="Visible")
        hidden = await Project.create(team_id=team.id, name="Hidden")
        deleted = await Project.create(
            team_id=team.id, name="Deleted", deleted_at=datetime.now(UTC)
        )
        await ProjectMember.create(
            project_id=visible.id, user_id=alice.id, role="editor"
        )
        await ProjectMember.create(
            project_id=deleted.id, user_id=alice.id, role="editor"
        )

        bob_task = await _make_task(
            team, bob, title="Bob private", project_id=visible.id
        )
        alice_task = await _make_task(team, alice, title="Alice private")
        foreign_team_task = await _make_task(other_team, bob, title="Elsewhere")

        with _patched_permissions():
            # The serializer itself enforces the read boundary, so a future
            # caller cannot leak a task by skipping an earlier check.
            alice_access = await todo_access.require_todo_team_access(
                team.id, _actor(alice)
            )
            with pytest.raises(BusinessError):
                await todos._todo_payload(
                    bob_task.id, _actor(alice), alice_access, team.id
                )

            for operation in (
                lambda: todos.get_todo(
                    team_id=team.id, todo_id=bob_task.id, current_user=_actor(alice)
                ),
                lambda: todos.update_todo(
                    team_id=team.id,
                    todo_id=bob_task.id,
                    todo_in=TodoUpdate(title="Hijacked"),
                    current_user=_actor(alice),
                ),
                lambda: todos.delete_todo(
                    team_id=team.id, todo_id=bob_task.id, current_user=_actor(alice)
                ),
            ):
                with pytest.raises(BusinessError) as denied:
                    await operation()
                assert denied.value.status_code == 403

            detail = await todos.get_todo(
                team_id=team.id, todo_id=bob_task.id, current_user=_actor(carol)
            )
            assert detail["data"]["can_edit"] is True
            assert detail["data"]["can_delete"] is False

            updated = await todos.update_todo(
                team_id=team.id,
                todo_id=bob_task.id,
                todo_in=TodoUpdate(
                    title="Admin edited",
                    description="Allowed",
                    status=TodoStatus.IN_PROGRESS.value,
                    priority=TodoPriority.HIGH.value,
                    due_date=date(2026, 12, 1),
                ),
                current_user=_actor(carol),
            )
            assert updated["data"]["title"] == "Admin edited"
            assert updated["data"]["can_delete"] is False

            # Mixing an ownership field invalidates the whole admin update.
            with pytest.raises(BusinessError) as mixed:
                await todos.update_todo(
                    team_id=team.id,
                    todo_id=bob_task.id,
                    todo_in=TodoUpdate(
                        status=TodoStatus.DONE.value, project_id=visible.id
                    ),
                    current_user=_actor(carol),
                )
            assert mixed.value.status_code == 403
            stored = await Todo.filter(id=bob_task.id).first()
            assert stored.status == TodoStatus.IN_PROGRESS.value

            with pytest.raises(BusinessError):
                await todos.delete_todo(
                    team_id=team.id, todo_id=bob_task.id, current_user=_actor(carol)
                )

            # Project choices are checked by the canonical project policy.
            with pytest.raises(BusinessError) as hidden_project:
                await todos.update_todo(
                    team_id=team.id,
                    todo_id=alice_task.id,
                    todo_in=TodoUpdate(project_id=hidden.id),
                    current_user=_actor(alice),
                )
            assert hidden_project.value.code == ResponseCode.PROJECT_ACCESS_DENIED
            with pytest.raises(BusinessError) as deleted_project:
                await todos.update_todo(
                    team_id=team.id,
                    todo_id=alice_task.id,
                    todo_in=TodoUpdate(project_id=deleted.id),
                    current_user=_actor(alice),
                )
            assert deleted_project.value.code == ResponseCode.PROJECT_NOT_FOUND

            with pytest.raises(BusinessError):
                await todos.create_todo(
                    team_id=team.id,
                    todo_in=TodoCreate(title="Hidden project", project_id=hidden.id),
                    current_user=_actor(alice),
                )
            with pytest.raises(BusinessError):
                await todos.create_todo(
                    team_id=team.id,
                    todo_in=TodoCreate(title="Deleted project", project_id=deleted.id),
                    current_user=_actor(alice),
                )

            # A task id from another team is indistinguishable from absent.
            with pytest.raises(BusinessError) as cross_team:
                await todos.get_todo(
                    team_id=team.id,
                    todo_id=foreign_team_task.id,
                    current_user=_actor(alice),
                )
            assert cross_team.value.code == ResponseCode.TODO_NOT_FOUND

            # A blank title fails before any write.
            with pytest.raises(BusinessError):
                await todos.update_todo(
                    team_id=team.id,
                    todo_id=alice_task.id,
                    todo_in=TodoUpdate(title="   "),
                    current_user=_actor(alice),
                )
            with pytest.raises(BusinessError):
                await todos.create_todo(
                    team_id=team.id,
                    todo_in=TodoCreate(title="   "),
                    current_user=_actor(alice),
                )
            with pytest.raises(BusinessError) as null_status:
                await todos.update_todo(
                    team_id=team.id,
                    todo_id=alice_task.id,
                    todo_in=TodoUpdate(status=None),
                    current_user=_actor(alice),
                )
            assert null_status.value.code == ResponseCode.VALIDATION_ERROR

            noop = await todos.update_todo(
                team_id=team.id,
                todo_id=alice_task.id,
                todo_in=TodoUpdate(),
                current_user=_actor(alice),
            )
            assert noop["data"]["title"] == "Alice private"
            cleared = await todos.update_todo(
                team_id=team.id,
                todo_id=alice_task.id,
                todo_in=TodoUpdate(description=None, due_date=None),
                current_user=_actor(alice),
            )
            assert cleared["data"]["description"] is None

            with pytest.raises(BusinessError) as missing_delete:
                await todos.delete_todo(
                    team_id=team.id, todo_id=uuid4(), current_user=_actor(alice)
                )
            assert missing_delete.value.code == ResponseCode.TODO_NOT_FOUND

            stored = await Todo.filter(id=alice_task.id).first()
            assert stored.title == "Alice private"
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_tasks_on_unreadable_projects_are_outside_every_boundary():
    await _init_db()
    try:
        alice = await _make_user("alice")
        carol = await _make_user("carol")
        dave = await _make_user("dave")
        team = await Team.create(name="Team visibility")
        await TeamMember.create(team_id=team.id, user_id=alice.id, role="member")
        await TeamMember.create(team_id=team.id, user_id=carol.id, role="admin")
        await TeamMember.create(team_id=team.id, user_id=dave.id, role="member")
        readable = await Project.create(team_id=team.id, name="Readable")
        unreadable = await Project.create(team_id=team.id, name="Unreadable")
        deleted = await Project.create(
            team_id=team.id, name="Gone", deleted_at=datetime.now(UTC)
        )
        await ProjectMember.create(
            project_id=readable.id, user_id=alice.id, role="editor"
        )
        await ProjectMember.create(
            project_id=deleted.id, user_id=alice.id, role="editor"
        )

        hidden_task = await _make_task(
            team, alice, title="Hidden", project_id=unreadable.id
        )
        deleted_task = await _make_task(
            team, alice, title="Deleted project", project_id=deleted.id
        )
        dave_task = await _make_task(team, dave, title="No projects")

        with _patched_permissions():
            dave_result = await _call_list(team.id, _actor(dave))
            assert [item["id"] for item in dave_result["data"]["items"]] == [
                dave_task.id
            ]
            assert dave_result["data"]["projects"] == []
            assert dave_result["data"]["has_tasks"] is True
            result = await _call_list(team.id, _actor(alice))
            assert result["data"]["items"] == []
            assert result["data"]["has_tasks"] is False
            assert result["data"]["projects"] == [
                {"id": readable.id, "name": "Readable", "icon": None}
            ]

            with pytest.raises(BusinessError) as denied:
                await todos.get_todo(
                    team_id=team.id,
                    todo_id=hidden_task.id,
                    current_user=_actor(alice),
                )
            assert denied.value.status_code == 403
            with pytest.raises(BusinessError):
                await todos.update_todo(
                    team_id=team.id,
                    todo_id=deleted_task.id,
                    todo_in=TodoUpdate(title="Nope"),
                    current_user=_actor(alice),
                )
            with pytest.raises(BusinessError):
                await todos.delete_todo(
                    team_id=team.id,
                    todo_id=hidden_task.id,
                    current_user=_actor(alice),
                )
            with pytest.raises(BusinessError):
                await todos.create_todo(
                    team_id=team.id,
                    todo_in=TodoCreate(title="Child", parent_id=hidden_task.id),
                    current_user=_actor(alice),
                )

            # A team admin's project read rights are the canonical project
            # policy, not a todo-specific widening. Soft-deleted projects stay
            # excluded even for admins.
            admin_result = await _call_list(team.id, _actor(carol), scope="all")
            admin_ids = {item["id"] for item in admin_result["data"]["items"]}
            assert hidden_task.id in admin_ids
            assert deleted_task.id not in admin_ids
            assert [project["id"] for project in admin_result["data"]["projects"]] == [
                readable.id,
                unreadable.id,
            ]
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_subtask_inheritance_progress_and_single_level_rule():
    await _init_db()
    try:
        alice = await _make_user("alice")
        bob = await _make_user("bob")
        carol = await _make_user("carol")
        team = await Team.create(name="Team subtasks")
        for user, role in ((alice, "member"), (bob, "member"), (carol, "admin")):
            await TeamMember.create(team_id=team.id, user_id=user.id, role=role)
        first_project = await Project.create(team_id=team.id, name="First")
        second_project = await Project.create(team_id=team.id, name="Second")
        for project in (first_project, second_project):
            await ProjectMember.create(
                project_id=project.id, user_id=alice.id, role="editor"
            )

        with _patched_permissions():
            parent = await todos.create_todo(
                team_id=team.id,
                todo_in=TodoCreate(title="Parent", project_id=first_project.id),
                current_user=_actor(alice),
            )
            parent_id = parent["data"]["id"]
            child = await todos.create_todo(
                team_id=team.id,
                todo_in=TodoCreate(title="Child", parent_id=parent_id),
                current_user=_actor(alice),
            )
            assert child["data"]["parent_id"] == parent_id
            assert child["data"]["assignee_id"] == alice.id
            assert child["data"]["project_id"] == first_project.id
            assert child["data"]["project_name"] == "First"
            assert child["data"]["priority"] == TodoPriority.NONE.value

            with pytest.raises(BusinessError):
                await todos.create_todo(
                    team_id=team.id,
                    todo_in=TodoCreate(
                        title="Wrong project",
                        parent_id=parent_id,
                        project_id=second_project.id,
                    ),
                    current_user=_actor(alice),
                )
            with pytest.raises(BusinessError):
                await todos.create_todo(
                    team_id=team.id,
                    todo_in=TodoCreate(
                        title="Grandchild", parent_id=child["data"]["id"]
                    ),
                    current_user=_actor(alice),
                )
            with pytest.raises(BusinessError):
                await todos.create_todo(
                    team_id=team.id,
                    todo_in=TodoCreate(title="Not mine", parent_id=parent_id),
                    current_user=_actor(bob),
                )
            with pytest.raises(BusinessError):
                await todos.update_todo(
                    team_id=team.id,
                    todo_id=child["data"]["id"],
                    todo_in=TodoUpdate(project_id=second_project.id),
                    current_user=_actor(alice),
                )

            parent_detail = await todos.get_todo(
                team_id=team.id, todo_id=parent_id, current_user=_actor(alice)
            )
            assert parent_detail["data"]["subtask_total"] == 1
            assert parent_detail["data"]["subtask_completed"] == 0

            await todos.update_todo(
                team_id=team.id,
                todo_id=child["data"]["id"],
                todo_in=TodoUpdate(status=TodoStatus.DONE.value),
                current_user=_actor(alice),
            )
            # Filtering to another status must not change the parent's progress.
            filtered = await _call_list(team.id, _actor(alice), status=["todo"])
            assert [item["id"] for item in filtered["data"]["items"]] == [parent_id]
            assert filtered["data"]["items"][0]["subtask_completed"] == 1
            assert filtered["data"]["items"][0]["subtask_total"] == 1

            parent_detail = await todos.get_todo(
                team_id=team.id, todo_id=parent_id, current_user=_actor(carol)
            )
            assert parent_detail["data"]["subtask_completed"] == 1
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_parent_project_change_cascades_and_rolls_back():
    await _init_db()
    try:
        alice = await _make_user("alice")
        team = await Team.create(name="Team cascade")
        await TeamMember.create(team_id=team.id, user_id=alice.id, role="member")
        first = await Project.create(team_id=team.id, name="First")
        second = await Project.create(team_id=team.id, name="Second")
        for project in (first, second):
            await ProjectMember.create(
                project_id=project.id, user_id=alice.id, role="editor"
            )
        parent = await _make_task(team, alice, title="Parent", project_id=first.id)
        child_one = await _make_task(
            team, alice, title="Child 1", project_id=first.id, parent_id=parent.id
        )
        child_two = await _make_task(
            team, alice, title="Child 2", project_id=first.id, parent_id=parent.id
        )

        with _patched_permissions():
            await todos.update_todo(
                team_id=team.id,
                todo_id=parent.id,
                todo_in=TodoUpdate(project_id=second.id),
                current_user=_actor(alice),
            )
            assert (await Todo.filter(id=parent.id).first()).project_id == second.id
            assert (await Todo.filter(id=child_one.id).first()).project_id == second.id
            assert (await Todo.filter(id=child_two.id).first()).project_id == second.id

            async def move_then_fail(todo_id, project_id, conn):
                await (
                    Todo.filter(parent_id=todo_id)
                    .using_db(conn)
                    .update(project_id=project_id)
                )
                raise RuntimeError("boom")

            with patch.object(todos, "_move_subtasks_to_project", move_then_fail):
                with pytest.raises(RuntimeError):
                    await todos.update_todo(
                        team_id=team.id,
                        todo_id=parent.id,
                        todo_in=TodoUpdate(project_id=first.id),
                        current_user=_actor(alice),
                    )
            # The parent update and the child cascade share one transaction.
            assert (await Todo.filter(id=parent.id).first()).project_id == second.id
            assert (await Todo.filter(id=child_one.id).first()).project_id == second.id
            assert (await Todo.filter(id=child_two.id).first()).project_id == second.id

            await todos.update_todo(
                team_id=team.id,
                todo_id=parent.id,
                todo_in=TodoUpdate(project_id=None),
                current_user=_actor(alice),
            )
            assert (await Todo.filter(id=parent.id).first()).project_id is None
            assert (await Todo.filter(id=child_one.id).first()).project_id is None
            assert (await Todo.filter(id=child_two.id).first()).project_id is None
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_subtree_deletion_is_owner_only_and_atomic():
    await _init_db()
    try:
        alice = await _make_user("alice")
        carol = await _make_user("carol")
        team = await Team.create(name="Team delete")
        await TeamMember.create(team_id=team.id, user_id=alice.id, role="member")
        await TeamMember.create(team_id=team.id, user_id=carol.id, role="admin")
        parent = await _make_task(team, alice, title="Parent")
        child = await _make_task(team, alice, title="Child", parent_id=parent.id)

        with _patched_permissions():
            with pytest.raises(BusinessError):
                await todos.delete_todo(
                    team_id=team.id, todo_id=parent.id, current_user=_actor(carol)
                )
            assert await Todo.filter(id=parent.id).first() is not None
            assert await Todo.filter(id=child.id).first() is not None

            async def delete_then_fail(todo_id, conn):
                await Todo.filter(parent_id=todo_id).using_db(conn).delete()
                raise RuntimeError("boom")

            with patch.object(todos, "_delete_subtasks", delete_then_fail):
                with pytest.raises(RuntimeError):
                    await todos.delete_todo(
                        team_id=team.id,
                        todo_id=parent.id,
                        current_user=_actor(alice),
                    )
            assert await Todo.filter(id=parent.id).first() is not None
            assert await Todo.filter(id=child.id).first() is not None

            await todos.delete_todo(
                team_id=team.id, todo_id=child.id, current_user=_actor(alice)
            )
            assert await Todo.filter(id=child.id).first() is None
            assert await Todo.filter(id=parent.id).first() is not None

            rebuilt = await _make_task(
                team, alice, title="Rebuilt", parent_id=parent.id
            )
            await todos.delete_todo(
                team_id=team.id, todo_id=parent.id, current_user=_actor(alice)
            )
            assert await Todo.filter(id=parent.id).first() is None
            assert await Todo.filter(id=rebuilt.id).first() is None
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_explicit_team_membership_gate_applies_to_superusers():
    await _init_db()
    try:
        root = await _make_user("root")
        team = await Team.create(name="Team gate")

        with _patched_permissions() as permission_check:
            with pytest.raises(BusinessError) as denied:
                await _call_list(team.id, _actor(root, superuser=True))
            assert denied.value.code == ResponseCode.NOT_TEAM_MEMBER
            assert denied.value.status_code == 403
            permission_check.assert_not_awaited()

        await TeamMember.create(team_id=team.id, user_id=root.id, role="member")
        task = await _make_task(team, root, title="Root task")

        with _patched_permissions():
            result = await _call_list(team.id, _actor(root, superuser=True))
            assert [item["id"] for item in result["data"]["items"]] == [task.id]

            stranger = await _make_user("stranger")
            with pytest.raises(BusinessError) as denied:
                await _call_list(team.id, _actor(stranger, superuser=True))
            assert denied.value.code == ResponseCode.NOT_TEAM_MEMBER

            # Removing the team membership revokes access immediately, even
            # while the user's todo row still exists.
            await TeamMember.filter(team_id=team.id, user_id=root.id).delete()
            with pytest.raises(BusinessError) as revoked:
                await _call_list(team.id, _actor(root, superuser=True))
            assert revoked.value.code == ResponseCode.NOT_TEAM_MEMBER
            with pytest.raises(BusinessError):
                await todos.update_todo(
                    team_id=team.id,
                    todo_id=task.id,
                    todo_in=TodoUpdate(title="After revocation"),
                    current_user=_actor(root, superuser=True),
                )
    finally:
        await Tortoise.close_connections()


async def _history(team_id, todo_id, user):
    result = await todos.get_status_history(
        team_id=team_id, todo_id=todo_id, current_user=user
    )
    return result["data"]


@pytest.mark.anyio
async def test_status_history_lifecycle_roles_and_legacy_tasks():
    await _init_db()
    try:
        alice = await _make_user("alice")
        bob = await _make_user("bob")
        carol = await _make_user("carol")
        team = await Team.create(name="Team history")
        for user, role in ((alice, "member"), (bob, "member"), (carol, "admin")):
            await TeamMember.create(team_id=team.id, user_id=user.id, role=role)

        with _patched_permissions():
            created = await todos.create_todo(
                team_id=team.id,
                todo_in=TodoCreate(title="History task"),
                current_user=_actor(alice),
            )
            todo_id = created["data"]["id"]

            history = await _history(team.id, todo_id, _actor(alice))
            assert [
                (event["previous_status"], event["status"], event["actor_name"])
                for event in history
            ] == [(None, TodoStatus.TODO.value, "alice")]
            assert set(history[0]) == {
                "id",
                "previous_status",
                "status",
                "actor_name",
                "created_at",
            }

            await todos.update_todo(
                team_id=team.id,
                todo_id=todo_id,
                todo_in=TodoUpdate(status=TodoStatus.IN_PROGRESS.value),
                current_user=_actor(alice),
            )
            # Repeating the same status and editing another field are not
            # transitions and must not append an event.
            await todos.update_todo(
                team_id=team.id,
                todo_id=todo_id,
                todo_in=TodoUpdate(status=TodoStatus.IN_PROGRESS.value),
                current_user=_actor(alice),
            )
            await todos.update_todo(
                team_id=team.id,
                todo_id=todo_id,
                todo_in=TodoUpdate(title="Renamed"),
                current_user=_actor(alice),
            )
            await todos.update_todo(
                team_id=team.id,
                todo_id=todo_id,
                todo_in=TodoUpdate(status=TodoStatus.DONE.value),
                current_user=_actor(alice),
            )

            history = await _history(team.id, todo_id, _actor(alice))
            assert [event["status"] for event in history] == [
                TodoStatus.DONE.value,
                TodoStatus.IN_PROGRESS.value,
                TodoStatus.TODO.value,
            ]
            assert history[0]["previous_status"] == TodoStatus.IN_PROGRESS.value
            # Newest-first ordering is deterministic across identical reads.
            assert await _history(team.id, todo_id, _actor(alice)) == history

            # Subtasks record their own creation event.
            child = await todos.create_todo(
                team_id=team.id,
                todo_in=TodoCreate(title="Child", parent_id=todo_id),
                current_user=_actor(alice),
            )
            child_id = child["data"]["id"]
            child_history = await _history(team.id, child_id, _actor(alice))
            assert [
                (event["previous_status"], event["status"]) for event in child_history
            ] == [(None, TodoStatus.TODO.value)]

            # A member cannot read another member's timeline even though the
            # task id is known; the detail read guard answers first.
            bob_task = await todos.create_todo(
                team_id=team.id,
                todo_in=TodoCreate(title="Bob task"),
                current_user=_actor(bob),
            )
            bob_task_id = bob_task["data"]["id"]
            with pytest.raises(BusinessError) as denied:
                await _history(team.id, bob_task_id, _actor(alice))
            assert denied.value.code == ResponseCode.TODO_ACCESS_DENIED

            # Team admins may read and transition another member's task; the
            # event attributes the admin, not the assignee.
            assert len(await _history(team.id, bob_task_id, _actor(carol))) == 1
            await todos.update_todo(
                team_id=team.id,
                todo_id=bob_task_id,
                todo_in=TodoUpdate(status=TodoStatus.BLOCKED.value),
                current_user=_actor(carol),
            )
            bob_history = await _history(team.id, bob_task_id, _actor(carol))
            assert [
                (event["previous_status"], event["status"], event["actor_name"])
                for event in bob_history
            ] == [
                (TodoStatus.TODO.value, TodoStatus.BLOCKED.value, "carol"),
                (None, TodoStatus.TODO.value, "bob"),
            ]

            # Tasks created before the timeline existed are never backfilled;
            # their first recorded change still carries the real old status.
            legacy = await _make_task(
                team, alice, title="Legacy", status=TodoStatus.BACKLOG.value
            )
            assert await _history(team.id, legacy.id, _actor(alice)) == []
            await todos.update_todo(
                team_id=team.id,
                todo_id=legacy.id,
                todo_in=TodoUpdate(status=TodoStatus.TODO.value),
                current_user=_actor(alice),
            )
            legacy_history = await _history(team.id, legacy.id, _actor(alice))
            assert [
                (event["previous_status"], event["status"]) for event in legacy_history
            ] == [(TodoStatus.BACKLOG.value, TodoStatus.TODO.value)]

            # The snapshotted actor name survives a later rename.
            await User.filter(id=alice.id).update(username="alice-renamed")
            renamed_history = await _history(team.id, todo_id, _actor(alice))
            assert renamed_history[-1]["actor_name"] == "alice"

            # Deleting a task (and its subtree) removes its history with it.
            await todos.delete_todo(
                team_id=team.id, todo_id=todo_id, current_user=_actor(alice)
            )
            assert await TodoStatusEvent.filter(todo_id=todo_id).count() == 0
            assert await TodoStatusEvent.filter(todo_id=child_id).count() == 0
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_status_history_write_rolls_back_with_its_task():
    await _init_db()
    try:
        alice = await _make_user("alice")
        team = await Team.create(name="Team atomic history")
        await TeamMember.create(team_id=team.id, user_id=alice.id, role="member")

        with _patched_permissions():
            created = await todos.create_todo(
                team_id=team.id,
                todo_in=TodoCreate(title="Atomic"),
                current_user=_actor(alice),
            )
            todo_id = created["data"]["id"]
            before = await _history(team.id, todo_id, _actor(alice))
            assert len(before) == 1

            boom = AsyncMock(side_effect=RuntimeError("boom"))
            with patch.object(todos, "_record_status_event", boom):
                with pytest.raises(RuntimeError):
                    await todos.create_todo(
                        team_id=team.id,
                        todo_in=TodoCreate(title="Never persisted"),
                        current_user=_actor(alice),
                    )
                with pytest.raises(RuntimeError):
                    await todos.update_todo(
                        team_id=team.id,
                        todo_id=todo_id,
                        todo_in=TodoUpdate(status=TodoStatus.CANCELLED.value),
                        current_user=_actor(alice),
                    )

            # The create and its initial event share one transaction; the
            # failed update leaves both the status and the timeline untouched.
            assert await Todo.filter(title="Never persisted").count() == 0
            stored = await Todo.filter(id=todo_id).first()
            assert stored is not None
            assert stored.status == TodoStatus.TODO.value
            assert await _history(team.id, todo_id, _actor(alice)) == before
    finally:
        await Tortoise.close_connections()


def test_request_schemas_reject_assignment_and_reparenting():
    with pytest.raises(ValidationError):
        TodoCreate(title="Task", assignee_id=uuid4())
    with pytest.raises(ValidationError):
        TodoUpdate(parent_id=uuid4())
    with pytest.raises(ValidationError):
        TodoUpdate(assignee_id=uuid4())
    with pytest.raises(ValidationError):
        TodoUpdate(status="not-a-status")
    with pytest.raises(ValidationError):
        TodoCreate(title="Task", status="not-a-status")

    # Explicit nulls are distinguishable from omission for clearable fields.
    assert "project_id" in TodoUpdate(project_id=None).model_fields_set
    assert "project_id" not in TodoUpdate().model_fields_set
    assert TodoCreate(title="Task").status == TodoStatus.TODO.value
    assert TodoCreate(title="Task").priority == TodoPriority.NONE.value
