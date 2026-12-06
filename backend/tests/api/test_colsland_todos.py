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
from app.api.v1.colsland import services as colsland_services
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
from app.schemas.colsland import TodoCreate, TodoSubtaskAttach, TodoUpdate
from app.schemas.response import BusinessError, ResponseCode


async def _init_db() -> None:
    await Tortoise.init(db_url="sqlite://:memory:", modules={"models": ["app.models"]})
    await Tortoise.generate_schemas()


def _actor(user: User, *, superuser: bool = False) -> SimpleNamespace:
    return SimpleNamespace(
        id=user.id,
        username=user.username,
        avatar_url=user.avatar_url,
        is_superuser=superuser,
    )


async def _make_user(username: str) -> User:
    return await User.create(
        username=username,
        email=f"{username}@example.com",
        hashed_password="x",
    )


_UNSET = object()


async def _make_task(
    team: Team | None,
    user: User,
    *,
    title: str = "Task",
    status: str = TodoStatus.TODO.value,
    priority: str = TodoPriority.NORMAL.value,
    due_date: date | None = None,
    project_id=None,
    parent_id=None,
    description: str | None = None,
    assignee=_UNSET,
) -> Todo:
    return await Todo.create(
        team_id=team.id if team is not None else None,
        assignee_id=(
            user.id
            if assignee is _UNSET
            else (assignee.id if assignee is not None else None)
        ),
        created_by_id=user.id,
        project_id=project_id,
        parent_id=parent_id,
        title=title,
        description=description,
        status=status,
        priority=priority,
        due_date=due_date,
    )


async def _call_list(user, **overrides):
    params = {
        "scope": "mine",
        "team_id": None,
        "member": None,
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
def _patched_project_permissions():
    project_check = AsyncMock()
    with patch.object(project_access, "check_team_permission", project_check):
        yield project_check


def _project_option(project: Project, team: Team) -> dict:
    return {
        "id": project.id,
        "name": project.name,
        "icon": project.icon,
        "team_id": team.id,
        "team_name": team.name,
    }


def _item_ids(result) -> set:
    return {item["id"] for item in result["data"]["items"]}


@pytest.mark.anyio
async def test_subtasks_attach_owned_matching_tasks():
    await _init_db()
    try:
        alice = await _make_user("alice")
        parent = await _make_task(None, alice, title="Parent")
        candidate = await _make_task(None, alice, title="Design notes")
        await _make_task(None, alice, title="Unrelated")

        found = await todos.list_subtask_candidates(
            todo_id=parent.id, q="design", current_user=_actor(alice)
        )
        assert [item["id"] for item in found["data"]] == [candidate.id]

        attached = await todos.attach_subtask(
            todo_id=parent.id,
            payload=TodoSubtaskAttach(todo_id=candidate.id),
            current_user=_actor(alice),
        )
        assert attached["data"]["parent_id"] == parent.id
        assert attached["data"]["project_id"] is None

        # A task that is now a subtask is no longer an attach candidate.
        remaining = await todos.list_subtask_candidates(
            todo_id=parent.id, current_user=_actor(alice)
        )
        assert candidate.id not in {item["id"] for item in remaining["data"]}

        # Mismatched assignee and existing children are rejected.
        unassigned = await _make_task(None, alice, title="Unassigned", assignee=None)
        with pytest.raises(BusinessError) as mismatch:
            await todos.attach_subtask(
                todo_id=parent.id,
                payload=TodoSubtaskAttach(todo_id=unassigned.id),
                current_user=_actor(alice),
            )
        assert mismatch.value.code == ResponseCode.VALIDATION_ERROR

        parent_task = await _make_task(None, alice, title="With children")
        await _make_task(None, alice, title="Grandchild", parent_id=parent_task.id)
        with pytest.raises(BusinessError):
            await todos.attach_subtask(
                todo_id=parent.id,
                payload=TodoSubtaskAttach(todo_id=parent_task.id),
                current_user=_actor(alice),
            )
        assert (await Todo.filter(id=candidate.id).first()).parent_id == parent.id
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_todo_exposes_creator_and_assignee_avatars():
    await _init_db()
    try:
        alice = await _make_user("alice")
        alice.avatar_url = "/avatars/alice.png"
        await alice.save()
        task = await _make_task(None, alice, title="Avatar task")
        await Todo.filter(id=task.id).update(assignee_id=alice.id)

        detail = await todos.get_todo(todo_id=task.id, current_user=_actor(alice))
        candidates = await todos.list_assignee_candidates(
            project_id=None, current_user=_actor(alice)
        )

        assert detail["data"]["created_by_avatar_url"] == "/avatars/alice.png"
        assert detail["data"]["assignee_avatar_url"] == "/avatars/alice.png"
        assert candidates["data"] == [
            {"id": alice.id, "name": "alice", "avatar_url": "/avatars/alice.png"}
        ]
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_scopes_cover_personal_managed_and_system_tasks():
    await _init_db()
    try:
        alice = await _make_user("alice")
        bob = await _make_user("bob")
        carol = await _make_user("carol")
        root = await _make_user("root")
        team = await Team.create(name="Team A")
        other_team = await Team.create(name="Team B")
        for user, role in ((alice, "member"), (bob, "member"), (carol, "admin")):
            await TeamMember.create(team_id=team.id, user_id=user.id, role=role)
        await TeamMember.create(team_id=other_team.id, user_id=bob.id, role="member")
        project = await Project.create(team_id=team.id, name="Alpha", icon="/logo.png")
        await ProjectMember.create(
            project_id=project.id, user_id=alice.id, role="editor"
        )

        alice_personal = await _make_task(None, alice, title="Alice personal")
        alice_task = await _make_task(
            team, alice, title="Alice project", project_id=project.id
        )
        bob_personal = await _make_task(None, bob, title="Bob personal")
        bob_task = await _make_task(
            team, bob, title="Bob project", project_id=project.id
        )
        other_project = await Project.create(
            team_id=other_team.id, name="Elsewhere project"
        )
        elsewhere = await _make_task(
            other_team, bob, title="Elsewhere", project_id=other_project.id
        )

        with _patched_project_permissions():
            mine = await _call_list(_actor(alice))
            assert _item_ids(mine) == {alice_personal.id, alice_task.id}
            assert mine["data"]["members"] == []
            assert mine["data"]["can_view_team"] is False
            assert mine["data"]["can_view_system"] is False
            assert mine["data"]["managed_teams"] == []
            assert mine["data"]["projects"] == [_project_option(project, team)]
            assert mine["data"]["has_tasks"] is True

            # A personal-only caller needs no team at all.
            dave = await _make_user("dave")
            dave_task = await _make_task(None, dave, title="Dave personal")
            dave_mine = await _call_list(_actor(dave))
            assert _item_ids(dave_mine) == {dave_task.id}
            assert dave_mine["data"]["projects"] == []
            assert dave_mine["data"]["has_tasks"] is True

            # Team scope requires an explicit managed team.
            with pytest.raises(BusinessError) as missing_team:
                await _call_list(_actor(carol), scope="team")
            assert missing_team.value.code == ResponseCode.VALIDATION_ERROR
            with pytest.raises(BusinessError) as unmanaged:
                await _call_list(_actor(alice), scope="team", team_id=team.id)
            assert unmanaged.value.code == ResponseCode.TODO_ACCESS_DENIED
            with pytest.raises(BusinessError):
                await _call_list(_actor(carol), scope="team", team_id=other_team.id)

            team_view = await _call_list(_actor(carol), scope="team", team_id=team.id)
            # Personal tasks are never part of a team scope.
            assert _item_ids(team_view) == {alice_task.id, bob_task.id}
            assert team_view["data"]["can_view_team"] is True
            assert team_view["data"]["members"] == [
                {"id": alice.id, "name": "alice"},
                {"id": bob.id, "name": "bob"},
                {"id": carol.id, "name": "carol"},
            ]
            assert team_view["data"]["managed_teams"] == [
                {"id": team.id, "name": "Team A"}
            ]
            assert team_view["data"]["projects"] == [_project_option(project, team)]

            bob_only = await _call_list(
                _actor(carol), scope="team", team_id=team.id, member=bob.id
            )
            assert _item_ids(bob_only) == {bob_task.id}
            with pytest.raises(BusinessError):
                await _call_list(
                    _actor(carol),
                    scope="team",
                    team_id=team.id,
                    member=uuid4(),
                )

            with pytest.raises(BusinessError) as not_system:
                await _call_list(_actor(carol), scope="system")
            assert not_system.value.code == ResponseCode.TODO_ACCESS_DENIED

            system = await _call_list(_actor(root, superuser=True), scope="system")
            assert _item_ids(system) == {
                alice_personal.id,
                alice_task.id,
                bob_personal.id,
                bob_task.id,
                elsewhere.id,
                dave_task.id,
            }
            assert system["data"]["can_view_system"] is True
            assert {member["name"] for member in system["data"]["members"]} == {
                "alice",
                "bob",
                "dave",
            }
            scoped_member = await _call_list(
                _actor(root, superuser=True), scope="system", member=alice.id
            )
            assert _item_ids(scoped_member) == {alice_personal.id, alice_task.id}

            # System admins may inspect personal tasks directly.
            detail = await todos.get_todo(
                todo_id=bob_personal.id, current_user=_actor(root, superuser=True)
            )
            assert detail["data"]["id"] == bob_personal.id
            assert detail["data"]["can_edit"] is True
            assert detail["data"]["can_delete"] is False

            # Team scope and member filters are rejected under mine, and
            # team_id is rejected under system.
            for kwargs in (
                {"team_id": team.id},
                {"member": alice.id},
                {"scope": "not-a-scope"},
            ):
                with pytest.raises(BusinessError) as invalid:
                    await _call_list(_actor(alice), **kwargs)
                assert invalid.value.code == ResponseCode.VALIDATION_ERROR
            with pytest.raises(BusinessError) as invalid_system:
                await _call_list(
                    _actor(root, superuser=True),
                    scope="system",
                    team_id=team.id,
                )
            assert invalid_system.value.code == ResponseCode.VALIDATION_ERROR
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
        today_task = await _make_task(None, alice, title="Due today", due_date=today)
        tomorrow = await _make_task(
            None, alice, title="Tomorrow", due_date=today + timedelta(days=1)
        )
        week_edge = await _make_task(
            None, alice, title="Next week", due_date=today + timedelta(days=7)
        )
        await _make_task(
            None, alice, title="Beyond week", due_date=today + timedelta(days=8)
        )
        closed_overdue = await _make_task(
            None,
            alice,
            title="Closed overdue",
            status=TodoStatus.DONE.value,
            due_date=today - timedelta(days=2),
        )
        no_due = await _make_task(None, alice, title="No due")
        unprioritized = await _make_task(
            None,
            alice,
            title="Unrelated title",
            priority=TodoPriority.NONE.value,
            description="db migration notes",
            due_date=today + timedelta(days=30),
        )

        with _patched_project_permissions():

            def ids(result):
                return _item_ids(result)

            assert ids(
                await _call_list(_actor(alice), due="overdue", today=today.isoformat())
            ) == {urgent.id}
            assert ids(
                await _call_list(_actor(alice), due="today", today=today.isoformat())
            ) == {today_task.id}
            assert ids(
                await _call_list(_actor(alice), due="week", today=today.isoformat())
            ) == {tomorrow.id, week_edge.id}
            assert ids(
                await _call_list(_actor(alice), due="none", today=today.isoformat())
            ) == {no_due.id}

            assert ids(await _call_list(_actor(alice), status=["done"])) == {
                closed_overdue.id
            }
            assert ids(
                await _call_list(
                    _actor(alice),
                    priority=[TodoPriority.URGENT.value],
                )
            ) == {urgent.id}
            assert ids(await _call_list(_actor(alice), project_id=[project.id])) == {
                urgent.id
            }
            # An unreadable project id narrows to nothing instead of leaking.
            assert ids(await _call_list(_actor(alice), project_id=[uuid4()])) == set()

            assert ids(await _call_list(_actor(alice), q="release")) == {urgent.id}
            assert ids(await _call_list(_actor(alice), q="db migration")) == set()

            assert ids(await _call_list(_actor(alice), priority=["none"])) == {
                unprioritized.id
            }
            by_priority = await _call_list(
                _actor(alice), sort="priority", direction="asc"
            )
            assert by_priority["data"]["items"][0]["id"] == unprioritized.id
            assert by_priority["data"]["items"][-1]["id"] == urgent.id
            by_priority_desc = await _call_list(
                _actor(alice), sort="priority", direction="desc"
            )
            assert by_priority_desc["data"]["items"][0]["id"] == urgent.id

            dated = await _call_list(_actor(alice), sort="due_date", direction="asc")
            assert dated["data"]["items"][-1]["id"] == no_due.id

            by_status = await _call_list(_actor(alice), sort="status", direction="asc")
            assert by_status["data"]["items"][-1]["id"] == closed_overdue.id

            for kwargs in (
                {"sort": "nope"},
                {"direction": "sideways"},
                {"status": ["nope"]},
                {"priority": ["nope"]},
                {"due": "someday"},
                {"today": "not-a-date"},
            ):
                with pytest.raises(BusinessError) as error:
                    await _call_list(_actor(alice), **kwargs)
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
        root = await _make_user("root")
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
        await ProjectMember.create(project_id=visible.id, user_id=bob.id, role="editor")
        await ProjectMember.create(
            project_id=deleted.id, user_id=alice.id, role="editor"
        )

        bob_task = await _make_task(
            team, bob, title="Bob private", project_id=visible.id
        )
        bob_personal = await _make_task(None, bob, title="Bob personal")
        alice_task = await _make_task(None, alice, title="Alice private")
        foreign_team_task = await _make_task(
            other_team, bob, title="Elsewhere", project_id=None
        )

        with _patched_project_permissions():
            # The serializer itself enforces the read boundary, so a future
            # caller cannot leak a task by skipping an earlier check.
            alice_access = await todo_access.resolve_todo_access(_actor(alice))
            with pytest.raises(BusinessError):
                await todos._todo_payload(
                    bob_task.id, _actor(alice), alice_access, None
                )

            for operation in (
                lambda: todos.get_todo(todo_id=bob_task.id, current_user=_actor(alice)),
                lambda: todos.update_todo(
                    todo_id=bob_task.id,
                    todo_in=TodoUpdate(title="Hijacked"),
                    current_user=_actor(alice),
                ),
                lambda: todos.delete_todo(
                    todo_id=bob_task.id, current_user=_actor(alice)
                ),
            ):
                with pytest.raises(BusinessError) as denied:
                    await operation()
                assert denied.value.status_code == 403

            detail = await todos.get_todo(
                todo_id=bob_task.id, current_user=_actor(carol)
            )
            assert detail["data"]["can_edit"] is True
            assert detail["data"]["can_delete"] is False

            updated = await todos.update_todo(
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
                await todos.delete_todo(todo_id=bob_task.id, current_user=_actor(carol))

            # A personal task is invisible to a team admin, even in their team.
            with pytest.raises(BusinessError):
                await todos.get_todo(
                    todo_id=bob_personal.id, current_user=_actor(carol)
                )
            # A system admin may read and edit the five fields, but never
            # reassign or delete another member's personal task.
            personal = await todos.get_todo(
                todo_id=bob_personal.id, current_user=_actor(root, superuser=True)
            )
            assert personal["data"]["can_edit"] is True
            assert personal["data"]["can_delete"] is False
            await todos.update_todo(
                todo_id=bob_personal.id,
                todo_in=TodoUpdate(title="System edited"),
                current_user=_actor(root, superuser=True),
            )
            with pytest.raises(BusinessError):
                await todos.update_todo(
                    todo_id=bob_personal.id,
                    todo_in=TodoUpdate(project_id=visible.id),
                    current_user=_actor(root, superuser=True),
                )
            with pytest.raises(BusinessError):
                await todos.delete_todo(
                    todo_id=bob_personal.id,
                    current_user=_actor(root, superuser=True),
                )

            # Project choices are checked by the canonical project policy.
            with pytest.raises(BusinessError) as hidden_project:
                await todos.update_todo(
                    todo_id=alice_task.id,
                    todo_in=TodoUpdate(project_id=hidden.id),
                    current_user=_actor(alice),
                )
            assert hidden_project.value.code == ResponseCode.PROJECT_ACCESS_DENIED
            with pytest.raises(BusinessError) as deleted_project:
                await todos.update_todo(
                    todo_id=alice_task.id,
                    todo_in=TodoUpdate(project_id=deleted.id),
                    current_user=_actor(alice),
                )
            assert deleted_project.value.code == ResponseCode.PROJECT_NOT_FOUND

            with pytest.raises(BusinessError):
                await todos.create_todo(
                    todo_in=TodoCreate(title="Hidden project", project_id=hidden.id),
                    current_user=_actor(alice),
                )
            with pytest.raises(BusinessError):
                await todos.create_todo(
                    todo_in=TodoCreate(title="Deleted project", project_id=deleted.id),
                    current_user=_actor(alice),
                )

            # Another team's project task is outside this caller's boundary.
            with pytest.raises(BusinessError) as cross_team:
                await todos.get_todo(
                    todo_id=foreign_team_task.id, current_user=_actor(alice)
                )
            assert cross_team.value.code == ResponseCode.TODO_ACCESS_DENIED

            # A blank title fails before any write.
            with pytest.raises(BusinessError):
                await todos.update_todo(
                    todo_id=alice_task.id,
                    todo_in=TodoUpdate(title="   "),
                    current_user=_actor(alice),
                )
            with pytest.raises(BusinessError):
                await todos.create_todo(
                    todo_in=TodoCreate(title="   "),
                    current_user=_actor(alice),
                )
            with pytest.raises(BusinessError) as null_status:
                await todos.update_todo(
                    todo_id=alice_task.id,
                    todo_in=TodoUpdate(status=None),
                    current_user=_actor(alice),
                )
            assert null_status.value.code == ResponseCode.VALIDATION_ERROR

            noop = await todos.update_todo(
                todo_id=alice_task.id,
                todo_in=TodoUpdate(),
                current_user=_actor(alice),
            )
            assert noop["data"]["title"] == "Alice private"
            cleared = await todos.update_todo(
                todo_id=alice_task.id,
                todo_in=TodoUpdate(description=None, due_date=None),
                current_user=_actor(alice),
            )
            assert cleared["data"]["description"] is None

            with pytest.raises(BusinessError) as missing_delete:
                await todos.delete_todo(todo_id=uuid4(), current_user=_actor(alice))
            assert missing_delete.value.code == ResponseCode.TODO_NOT_FOUND

            stored = await Todo.filter(id=alice_task.id).first()
            assert stored.title == "Alice private"
            assert stored.team_id is None

            # Revoking the team admin role immediately removes access to
            # another member's project task, while the admin's own tasks and
            # the owner's access are unaffected.
            await TeamMember.filter(team_id=team.id, user_id=carol.id).update(
                role="member"
            )
            with pytest.raises(BusinessError) as revoked:
                await todos.get_todo(todo_id=bob_task.id, current_user=_actor(carol))
            assert revoked.value.code == ResponseCode.TODO_ACCESS_DENIED
            assert (
                await todos.get_todo(todo_id=bob_task.id, current_user=_actor(bob))
            )["data"]["id"] == bob_task.id
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_stale_team_binding_never_exposes_a_personal_task():
    await _init_db()
    try:
        bob = await _make_user("bob")
        carol = await _make_user("carol")
        root = await _make_user("root")
        team = await Team.create(name="Team stale")
        await TeamMember.create(team_id=team.id, user_id=bob.id, role="member")
        await TeamMember.create(team_id=team.id, user_id=carol.id, role="admin")

        # A pre-migration row can still carry a team while having no project.
        # Personal access must not depend on the cleanup having run.
        stale = await _make_task(team, bob, title="Stale personal")
        assert stale.team_id == team.id
        assert stale.project_id is None

        with _patched_project_permissions():
            with pytest.raises(BusinessError) as denied:
                await todos.get_todo(todo_id=stale.id, current_user=_actor(carol))
            assert denied.value.code == ResponseCode.TODO_ACCESS_DENIED
            with pytest.raises(BusinessError):
                await _history(stale.id, _actor(carol))

            team_view = await _call_list(_actor(carol), scope="team", team_id=team.id)
            assert team_view["data"]["items"] == []
            assert team_view["data"]["has_tasks"] is False

            # The assignee and a system admin still reach the personal row.
            assert (await todos.get_todo(todo_id=stale.id, current_user=_actor(bob)))[
                "data"
            ]["id"] == stale.id
            assert (
                await todos.get_todo(
                    todo_id=stale.id,
                    current_user=_actor(root, superuser=True),
                )
            )["data"]["id"] == stale.id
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
        dave_personal = await _make_task(None, dave, title="No projects")
        readable_task = await _make_task(
            team, alice, title="Readable task", project_id=readable.id
        )

        with _patched_project_permissions():
            dave_result = await _call_list(_actor(dave))
            assert _item_ids(dave_result) == {dave_personal.id}
            assert dave_result["data"]["projects"] == []
            assert dave_result["data"]["has_tasks"] is True
            result = await _call_list(_actor(alice))
            assert _item_ids(result) == {readable_task.id}
            assert result["data"]["has_tasks"] is True
            assert result["data"]["projects"] == [_project_option(readable, team)]

            with pytest.raises(BusinessError) as denied:
                await todos.get_todo(todo_id=hidden_task.id, current_user=_actor(alice))
            assert denied.value.status_code == 403
            with pytest.raises(BusinessError):
                await todos.update_todo(
                    todo_id=deleted_task.id,
                    todo_in=TodoUpdate(title="Nope"),
                    current_user=_actor(alice),
                )
            with pytest.raises(BusinessError):
                await todos.delete_todo(
                    todo_id=hidden_task.id, current_user=_actor(alice)
                )
            with pytest.raises(BusinessError):
                await todos.create_todo(
                    todo_in=TodoCreate(title="Child", parent_id=hidden_task.id),
                    current_user=_actor(alice),
                )

            # A team admin's project read rights are the canonical project
            # policy, not a todo-specific widening. Soft-deleted projects stay
            # excluded even for admins.
            admin_result = await _call_list(
                _actor(carol), scope="team", team_id=team.id
            )
            admin_ids = _item_ids(admin_result)
            assert hidden_task.id in admin_ids
            assert readable_task.id in admin_ids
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

        with _patched_project_permissions():
            # A personal parent keeps its subtask personal and team-less.
            personal_parent = await todos.create_todo(
                todo_in=TodoCreate(title="Personal parent"),
                current_user=_actor(alice),
            )
            personal_parent_id = personal_parent["data"]["id"]
            personal_child = await todos.create_todo(
                todo_in=TodoCreate(
                    title="Personal child", parent_id=personal_parent_id
                ),
                current_user=_actor(alice),
            )
            assert personal_child["data"]["parent_id"] == personal_parent_id
            assert personal_child["data"]["project_id"] is None
            assert (
                await Todo.filter(id=personal_child["data"]["id"]).first()
            ).team_id is None
            # A team admin can never reach another member's personal subtree.
            with pytest.raises(BusinessError):
                await todos.get_todo(
                    todo_id=personal_parent_id, current_user=_actor(carol)
                )

            parent = await todos.create_todo(
                todo_in=TodoCreate(title="Parent", project_id=first_project.id),
                current_user=_actor(alice),
            )
            parent_id = parent["data"]["id"]
            child = await todos.create_todo(
                todo_in=TodoCreate(title="Child", parent_id=parent_id),
                current_user=_actor(alice),
            )
            assert child["data"]["parent_id"] == parent_id
            assert child["data"]["assignee_id"] is None
            assert child["data"]["project_id"] == first_project.id
            assert child["data"]["project_name"] == "First"
            assert child["data"]["priority"] == TodoPriority.NONE.value

            with pytest.raises(BusinessError):
                await todos.create_todo(
                    todo_in=TodoCreate(
                        title="Wrong project",
                        parent_id=parent_id,
                        project_id=second_project.id,
                    ),
                    current_user=_actor(alice),
                )
            with pytest.raises(BusinessError):
                await todos.create_todo(
                    todo_in=TodoCreate(
                        title="Grandchild", parent_id=child["data"]["id"]
                    ),
                    current_user=_actor(alice),
                )
            with pytest.raises(BusinessError):
                await todos.create_todo(
                    todo_in=TodoCreate(title="Not mine", parent_id=parent_id),
                    current_user=_actor(bob),
                )
            with pytest.raises(BusinessError):
                await todos.update_todo(
                    todo_id=child["data"]["id"],
                    todo_in=TodoUpdate(project_id=second_project.id),
                    current_user=_actor(alice),
                )

            parent_detail = await todos.get_todo(
                todo_id=parent_id, current_user=_actor(alice)
            )
            assert parent_detail["data"]["subtask_total"] == 1
            assert parent_detail["data"]["subtask_completed"] == 0

            await todos.update_todo(
                todo_id=child["data"]["id"],
                todo_in=TodoUpdate(status=TodoStatus.DONE.value),
                current_user=_actor(alice),
            )
            # Filtering to another status must not change the parent's progress.
            filtered = await _call_list(_actor(alice), status=["todo"])
            filtered_parent = next(
                item for item in filtered["data"]["items"] if item["id"] == parent_id
            )
            assert filtered_parent["subtask_completed"] == 1
            assert filtered_parent["subtask_total"] == 1

            parent_detail = await todos.get_todo(
                todo_id=parent_id, current_user=_actor(carol)
            )
            assert parent_detail["data"]["subtask_completed"] == 1
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_parent_project_change_cascades_team_and_rolls_back():
    await _init_db()
    try:
        alice = await _make_user("alice")
        team = await Team.create(name="Team cascade")
        second_team = await Team.create(name="Second team")
        await TeamMember.create(team_id=team.id, user_id=alice.id, role="member")
        await TeamMember.create(team_id=second_team.id, user_id=alice.id, role="member")
        first = await Project.create(team_id=team.id, name="First")
        second = await Project.create(team_id=second_team.id, name="Second")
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

        with _patched_project_permissions():
            await todos.update_todo(
                todo_id=parent.id,
                todo_in=TodoUpdate(project_id=second.id),
                current_user=_actor(alice),
            )
            for todo_id in (parent.id, child_one.id, child_two.id):
                stored = await Todo.filter(id=todo_id).first()
                assert stored.project_id == second.id
                assert stored.team_id == second_team.id

            async def move_then_fail(todo_id, project_id, team_id, conn):
                await (
                    Todo.filter(parent_id=todo_id)
                    .using_db(conn)
                    .update(project_id=project_id, team_id=team_id)
                )
                raise RuntimeError("boom")

            with patch.object(todos, "_move_subtasks_to_project", move_then_fail):
                with pytest.raises(RuntimeError):
                    await todos.update_todo(
                        todo_id=parent.id,
                        todo_in=TodoUpdate(project_id=first.id),
                        current_user=_actor(alice),
                    )
            # The parent update and the child cascade share one transaction.
            for todo_id in (parent.id, child_one.id, child_two.id):
                stored = await Todo.filter(id=todo_id).first()
                assert stored.project_id == second.id
                assert stored.team_id == second_team.id

            await todos.update_todo(
                todo_id=parent.id,
                todo_in=TodoUpdate(project_id=None),
                current_user=_actor(alice),
            )
            for todo_id in (parent.id, child_one.id, child_two.id):
                stored = await Todo.filter(id=todo_id).first()
                assert stored.project_id is None
                assert stored.team_id is None

            # Re-associating the now-personal task restores its team binding.
            await todos.update_todo(
                todo_id=parent.id,
                todo_in=TodoUpdate(project_id=first.id),
                current_user=_actor(alice),
            )
            for todo_id in (parent.id, child_one.id, child_two.id):
                stored = await Todo.filter(id=todo_id).first()
                assert stored.project_id == first.id
                assert stored.team_id == team.id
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

        with _patched_project_permissions():
            with pytest.raises(BusinessError):
                await todos.delete_todo(todo_id=parent.id, current_user=_actor(carol))
            assert await Todo.filter(id=parent.id).first() is not None
            assert await Todo.filter(id=child.id).first() is not None

            async def delete_then_fail(todo_id, conn):
                await Todo.filter(parent_id=todo_id).using_db(conn).delete()
                raise RuntimeError("boom")

            with patch.object(todos, "_delete_subtasks", delete_then_fail):
                with pytest.raises(RuntimeError):
                    await todos.delete_todo(
                        todo_id=parent.id, current_user=_actor(alice)
                    )
            assert await Todo.filter(id=parent.id).first() is not None
            assert await Todo.filter(id=child.id).first() is not None

            await todos.delete_todo(todo_id=child.id, current_user=_actor(alice))
            assert await Todo.filter(id=child.id).first() is None
            assert await Todo.filter(id=parent.id).first() is not None

            rebuilt = await _make_task(
                team, alice, title="Rebuilt", parent_id=parent.id
            )
            await todos.delete_todo(todo_id=parent.id, current_user=_actor(alice))
            assert await Todo.filter(id=parent.id).first() is None
            assert await Todo.filter(id=rebuilt.id).first() is None
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_personal_access_without_team_or_project_permission():
    await _init_db()
    try:
        alice = await _make_user("alice")
        root = await _make_user("root")
        team = await Team.create(name="Team gate")

        # A caller with no team membership and no project permission still
        # owns a complete personal task lifecycle.
        with _patched_project_permissions() as project_check:
            created = await todos.create_todo(
                todo_in=TodoCreate(title="My personal task"),
                current_user=_actor(alice),
            )
            assert created["data"]["project_id"] is None
            assert created["data"]["assignee_id"] is None
            assert created["data"]["created_by_id"] == alice.id
            assert created["data"]["can_assign"] is True
            todo_id = created["data"]["id"]
            project_check.assert_not_awaited()

            listed = await _call_list(_actor(alice))
            assert _item_ids(listed) == {todo_id}

            updated = await todos.update_todo(
                todo_id=todo_id,
                todo_in=TodoUpdate(status=TodoStatus.IN_PROGRESS.value),
                current_user=_actor(alice),
            )
            assert updated["data"]["status"] == TodoStatus.IN_PROGRESS.value

            await todos.delete_todo(todo_id=todo_id, current_user=_actor(alice))
            assert await Todo.filter(id=todo_id).first() is None

        # A superuser needs no team membership to reach personal tasks, but
        # only the system scope widens a list beyond their own rows.
        with _patched_project_permissions():
            other = await todos.create_todo(
                todo_in=TodoCreate(title="Hidden from root list"),
                current_user=_actor(alice),
            )
            root_mine = await _call_list(_actor(root, superuser=True))
            assert _item_ids(root_mine) == set()
            root_system = await _call_list(_actor(root, superuser=True), scope="system")
            assert other["data"]["id"] in _item_ids(root_system)

            # Team scope still requires being an admin of that exact team.
            with pytest.raises(BusinessError) as denied:
                await _call_list(_actor(alice), scope="team", team_id=team.id)
            assert denied.value.code == ResponseCode.TODO_ACCESS_DENIED

            await TeamMember.create(team_id=team.id, user_id=alice.id, role="admin")
            allowed = await _call_list(_actor(alice), scope="team", team_id=team.id)
            assert allowed["data"]["items"] == []
            assert allowed["data"]["can_view_team"] is True

            # Revoking the admin role removes the team scope immediately while
            # the personal task lifecycle stays intact.
            await TeamMember.filter(team_id=team.id, user_id=alice.id).update(
                role="member"
            )
            with pytest.raises(BusinessError):
                await _call_list(_actor(alice), scope="team", team_id=team.id)
            assert _item_ids(await _call_list(_actor(alice))) == {other["data"]["id"]}
    finally:
        await Tortoise.close_connections()


async def _history(todo_id, user):
    result = await todos.get_status_history(todo_id=todo_id, current_user=user)
    return result["data"]


@pytest.mark.anyio
async def test_status_history_lifecycle_roles_and_legacy_tasks():
    await _init_db()
    try:
        alice = await _make_user("alice")
        bob = await _make_user("bob")
        carol = await _make_user("carol")
        root = await _make_user("root")
        team = await Team.create(name="Team history")
        for user, role in ((alice, "member"), (bob, "member"), (carol, "admin")):
            await TeamMember.create(team_id=team.id, user_id=user.id, role=role)
        project = await Project.create(team_id=team.id, name="History project")
        await ProjectMember.create(
            project_id=project.id, user_id=alice.id, role="editor"
        )
        await ProjectMember.create(project_id=project.id, user_id=bob.id, role="editor")

        with _patched_project_permissions():
            created = await todos.create_todo(
                todo_in=TodoCreate(title="History task", project_id=project.id),
                current_user=_actor(alice),
            )
            todo_id = created["data"]["id"]

            history = await _history(todo_id, _actor(alice))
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
                todo_id=todo_id,
                todo_in=TodoUpdate(status=TodoStatus.IN_PROGRESS.value),
                current_user=_actor(alice),
            )
            # Repeating the same status and editing another field are not
            # transitions and must not append an event.
            await todos.update_todo(
                todo_id=todo_id,
                todo_in=TodoUpdate(status=TodoStatus.IN_PROGRESS.value),
                current_user=_actor(alice),
            )
            await todos.update_todo(
                todo_id=todo_id,
                todo_in=TodoUpdate(title="Renamed"),
                current_user=_actor(alice),
            )
            await todos.update_todo(
                todo_id=todo_id,
                todo_in=TodoUpdate(status=TodoStatus.DONE.value),
                current_user=_actor(alice),
            )

            history = await _history(todo_id, _actor(alice))
            assert [event["status"] for event in history] == [
                TodoStatus.DONE.value,
                TodoStatus.IN_PROGRESS.value,
                TodoStatus.TODO.value,
            ]
            assert history[0]["previous_status"] == TodoStatus.IN_PROGRESS.value
            # Newest-first ordering is deterministic across identical reads.
            assert await _history(todo_id, _actor(alice)) == history

            # Subtasks record their own creation event.
            child = await todos.create_todo(
                todo_in=TodoCreate(title="Child", parent_id=todo_id),
                current_user=_actor(alice),
            )
            child_id = child["data"]["id"]
            child_history = await _history(child_id, _actor(alice))
            assert [
                (event["previous_status"], event["status"]) for event in child_history
            ] == [(None, TodoStatus.TODO.value)]

            # A member cannot read another member's timeline, even when the
            # task is a personal task with a known id.
            bob_task = await todos.create_todo(
                todo_in=TodoCreate(title="Bob task"),
                current_user=_actor(bob),
            )
            bob_task_id = bob_task["data"]["id"]
            with pytest.raises(BusinessError) as denied:
                await _history(bob_task_id, _actor(alice))
            assert denied.value.code == ResponseCode.TODO_ACCESS_DENIED
            with pytest.raises(BusinessError):
                await _history(bob_task_id, _actor(carol))

            # Team admins may read and transition another member's project
            # task; the event attributes the admin, not the assignee.
            bob_project = await todos.create_todo(
                todo_in=TodoCreate(title="Bob project", project_id=project.id),
                current_user=_actor(bob),
            )
            bob_project_id = bob_project["data"]["id"]
            assert len(await _history(bob_project_id, _actor(carol))) == 1
            await todos.update_todo(
                todo_id=bob_project_id,
                todo_in=TodoUpdate(status=TodoStatus.BLOCKED.value),
                current_user=_actor(carol),
            )
            bob_history = await _history(bob_project_id, _actor(carol))
            assert [
                (event["previous_status"], event["status"], event["actor_name"])
                for event in bob_history
            ] == [
                (TodoStatus.TODO.value, TodoStatus.BLOCKED.value, "carol"),
                (None, TodoStatus.TODO.value, "bob"),
            ]

            # System admins may read personal history, but cannot transition
            # an unreadable task through the timeline's task guard.
            assert len(await _history(bob_task_id, _actor(root, superuser=True))) == 1

            # Tasks created before the timeline existed are never backfilled;
            # their first recorded change still carries the real old status.
            legacy = await _make_task(
                None, alice, title="Legacy", status=TodoStatus.BACKLOG.value
            )
            assert await _history(legacy.id, _actor(alice)) == []
            await todos.update_todo(
                todo_id=legacy.id,
                todo_in=TodoUpdate(status=TodoStatus.TODO.value),
                current_user=_actor(alice),
            )
            legacy_history = await _history(legacy.id, _actor(alice))
            assert [
                (event["previous_status"], event["status"]) for event in legacy_history
            ] == [(TodoStatus.BACKLOG.value, TodoStatus.TODO.value)]

            # The snapshotted actor name survives a later rename.
            await User.filter(id=alice.id).update(username="alice-renamed")
            renamed_history = await _history(todo_id, _actor(alice))
            assert renamed_history[-1]["actor_name"] == "alice"

            # Deleting a task (and its subtree) removes its history with it.
            await todos.delete_todo(todo_id=todo_id, current_user=_actor(alice))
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

        with _patched_project_permissions():
            created = await todos.create_todo(
                todo_in=TodoCreate(title="Atomic"),
                current_user=_actor(alice),
            )
            todo_id = created["data"]["id"]
            before = await _history(todo_id, _actor(alice))
            assert len(before) == 1

            boom = AsyncMock(side_effect=RuntimeError("boom"))
            with patch.object(todos, "_record_status_event", boom):
                with pytest.raises(RuntimeError):
                    await todos.create_todo(
                        todo_in=TodoCreate(title="Never persisted"),
                        current_user=_actor(alice),
                    )
                with pytest.raises(RuntimeError):
                    await todos.update_todo(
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
            assert await _history(todo_id, _actor(alice)) == before
            assert stored.team_id is None
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_assignment_scope_eligibility_and_subtask_inheritance():
    await _init_db()
    try:
        alice = await _make_user("alice")
        bob = await _make_user("bob")
        carol = await _make_user("carol")
        dave = await _make_user("dave")
        erin = await _make_user("erin")
        root = await _make_user("root")
        team = await Team.create(name="Team assignment")
        other_team = await Team.create(name="Other assignment team")
        for user, role in (
            (alice, "member"),
            (bob, "member"),
            (dave, "member"),
            (carol, "admin"),
        ):
            await TeamMember.create(team_id=team.id, user_id=user.id, role=role)
        await TeamMember.create(team_id=other_team.id, user_id=erin.id, role="member")

        first = await Project.create(team_id=team.id, name="First")
        second = await Project.create(team_id=team.id, name="Second")
        for project in (first, second):
            await ProjectMember.create(
                project_id=project.id, user_id=alice.id, role="editor"
            )
        await ProjectMember.create(project_id=first.id, user_id=bob.id, role="editor")

        with _patched_project_permissions():
            task = await todos.create_todo(
                todo_in=TodoCreate(title="Assignable", project_id=first.id),
                current_user=_actor(alice),
            )
            task_id = task["data"]["id"]
            original_created_at = task["data"]["created_at"]
            assert task["data"]["assignee_id"] is None
            assert task["data"]["assignee_name"] is None
            assert task["data"]["created_by_id"] == alice.id
            assert task["data"]["created_by_name"] == "alice"
            assert task["data"]["can_assign"] is True

            # Only same-team members who can read the project are offered.
            people = await todos.get_todo_assignees(
                todo_id=task_id, current_user=_actor(alice)
            )
            assert {person["id"] for person in people["data"]} == {
                alice.id,
                bob.id,
                carol.id,
            }
            assert [person["name"] for person in people["data"]] == [
                "alice",
                "bob",
                "carol",
            ]

            # A readable project task does not grant assignment to its
            # assignee; only the creator and team admins may change it.
            with pytest.raises(BusinessError) as denied:
                await todos.get_todo_assignees(
                    todo_id=task_id, current_user=_actor(bob)
                )
            assert denied.value.code == ResponseCode.TODO_ACCESS_DENIED
            with pytest.raises(BusinessError):
                await todos.update_todo(
                    todo_id=task_id,
                    todo_in=TodoUpdate(assignee_id=bob.id),
                    current_user=_actor(bob),
                )

            assigned = await todos.update_todo(
                todo_id=task_id,
                todo_in=TodoUpdate(assignee_id=bob.id),
                current_user=_actor(alice),
            )
            assert assigned["data"]["assignee_id"] == bob.id
            assert assigned["data"]["assignee_name"] == "bob"
            # Reassignment never rewrites the creator or creation time.
            assert assigned["data"]["created_by_id"] == alice.id
            assert assigned["data"]["created_at"] == original_created_at
            assert assigned["data"]["can_assign"] is True

            bob_detail = await todos.get_todo(todo_id=task_id, current_user=_actor(bob))
            assert bob_detail["data"]["id"] == task_id
            assert bob_detail["data"]["can_assign"] is False
            # "Mine" includes project work assigned to me, not only what I
            # created.
            assert task_id in _item_ids(await _call_list(_actor(bob)))

            # Membership alone is not eligibility: dave is on the team but has
            # no project access, and erin belongs to another team.
            for candidate in (dave, erin):
                with pytest.raises(BusinessError) as ineligible:
                    await todos.update_todo(
                        todo_id=task_id,
                        todo_in=TodoUpdate(assignee_id=candidate.id),
                        current_user=_actor(alice),
                    )
                assert ineligible.value.code == ResponseCode.VALIDATION_ERROR
            assert (await Todo.filter(id=task_id).first()).assignee_id == bob.id

            # A team admin may reassign and clear project work.
            admin_assigned = await todos.update_todo(
                todo_id=task_id,
                todo_in=TodoUpdate(assignee_id=carol.id),
                current_user=_actor(carol),
            )
            assert admin_assigned["data"]["assignee_id"] == carol.id
            cleared = await todos.update_todo(
                todo_id=task_id,
                todo_in=TodoUpdate(assignee_id=None),
                current_user=_actor(carol),
            )
            assert cleared["data"]["assignee_id"] is None
            assert cleared["data"]["assignee_name"] is None

            # System admins may assign project work through the same
            # eligibility check; an unknown user id is still rejected.
            by_root = await todos.update_todo(
                todo_id=task_id,
                todo_in=TodoUpdate(assignee_id=bob.id),
                current_user=_actor(root, superuser=True),
            )
            assert by_root["data"]["assignee_id"] == bob.id
            with pytest.raises(BusinessError) as unknown_assignee:
                await todos.update_todo(
                    todo_id=task_id,
                    todo_in=TodoUpdate(assignee_id=uuid4()),
                    current_user=_actor(root, superuser=True),
                )
            assert unknown_assignee.value.code == ResponseCode.VALIDATION_ERROR

            # Personal tasks can only be assigned back to their creator.
            personal = await todos.create_todo(
                todo_in=TodoCreate(title="Personal assignment"),
                current_user=_actor(alice),
            )
            personal_id = personal["data"]["id"]
            personal_people = await todos.get_todo_assignees(
                todo_id=personal_id, current_user=_actor(alice)
            )
            assert personal_people["data"] == [
                {"id": alice.id, "name": "alice", "avatar_url": None}
            ]
            with pytest.raises(BusinessError) as personal_other:
                await todos.update_todo(
                    todo_id=personal_id,
                    todo_in=TodoUpdate(assignee_id=bob.id),
                    current_user=_actor(alice),
                )
            assert personal_other.value.code == ResponseCode.VALIDATION_ERROR
            self_assigned = await todos.update_todo(
                todo_id=personal_id,
                todo_in=TodoUpdate(assignee_id=alice.id),
                current_user=_actor(alice),
            )
            assert self_assigned["data"]["assignee_id"] == alice.id
            with pytest.raises(BusinessError):
                await todos.get_todo_assignees(
                    todo_id=personal_id, current_user=_actor(carol)
                )

            # Legacy personal rows keep their assignee, but a personal task is
            # still readable only by its creator (and system admins).
            legacy = await _make_task(
                None,
                bob,
                title="Legacy personal assignment",
                assignee=alice,
            )
            with pytest.raises(BusinessError):
                await todos.get_todo(todo_id=legacy.id, current_user=_actor(alice))
            assert (await todos.get_todo(todo_id=legacy.id, current_user=_actor(bob)))[
                "data"
            ]["assignee_id"] == alice.id

            # Subtasks inherit the parent's assignee and are never assigned
            # directly; a parent change cascades to every direct child.
            parent = await todos.create_todo(
                todo_in=TodoCreate(title="Parent assignee", project_id=first.id),
                current_user=_actor(alice),
            )
            parent_id = parent["data"]["id"]
            await todos.update_todo(
                todo_id=parent_id,
                todo_in=TodoUpdate(assignee_id=bob.id),
                current_user=_actor(alice),
            )
            child = await todos.create_todo(
                todo_in=TodoCreate(title="Child assignee", parent_id=parent_id),
                current_user=_actor(alice),
            )
            child_id = child["data"]["id"]
            assert child["data"]["assignee_id"] == bob.id
            assert child["data"]["can_assign"] is False
            with pytest.raises(BusinessError) as child_assign:
                await todos.update_todo(
                    todo_id=child_id,
                    todo_in=TodoUpdate(assignee_id=alice.id),
                    current_user=_actor(alice),
                )
            assert child_assign.value.code == ResponseCode.VALIDATION_ERROR
            await todos.update_todo(
                todo_id=parent_id,
                todo_in=TodoUpdate(assignee_id=alice.id),
                current_user=_actor(alice),
            )
            assert (await Todo.filter(id=child_id).first()).assignee_id == alice.id

            # Moving a project task whose assignee cannot read the new project
            # is rejected; clearing the assignee first makes the move legal and
            # carries subtasks along.
            movable_parent = await _make_task(
                team,
                alice,
                title="Movable",
                project_id=first.id,
                assignee=bob,
            )
            movable_child = await _make_task(
                team,
                alice,
                title="Movable child",
                project_id=first.id,
                parent_id=movable_parent.id,
                assignee=bob,
            )
            with pytest.raises(BusinessError) as blocked_move:
                await todos.update_todo(
                    todo_id=movable_parent.id,
                    todo_in=TodoUpdate(project_id=second.id),
                    current_user=_actor(alice),
                )
            assert blocked_move.value.code == ResponseCode.VALIDATION_ERROR
            assert (
                await Todo.filter(id=movable_parent.id).first()
            ).project_id == first.id
            await todos.update_todo(
                todo_id=movable_parent.id,
                todo_in=TodoUpdate(assignee_id=None),
                current_user=_actor(alice),
            )
            moved = await todos.update_todo(
                todo_id=movable_parent.id,
                todo_in=TodoUpdate(project_id=second.id),
                current_user=_actor(alice),
            )
            assert moved["data"]["project_id"] == second.id
            stored_child = await Todo.filter(id=movable_child.id).first()
            assert stored_child.project_id == second.id
            assert stored_child.team_id == team.id
            assert stored_child.assignee_id is None
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_creation_assignment_and_candidate_listing():
    await _init_db()
    try:
        alice = await _make_user("alice")
        bob = await _make_user("bob")
        carol = await _make_user("carol")
        dave = await _make_user("dave")
        erin = await _make_user("erin")
        team = await Team.create(name="Team create assignment")
        other_team = await Team.create(name="Other create assignment team")
        for user, role in (
            (alice, "member"),
            (bob, "member"),
            (dave, "member"),
            (carol, "admin"),
        ):
            await TeamMember.create(team_id=team.id, user_id=user.id, role=role)
        await TeamMember.create(team_id=other_team.id, user_id=erin.id, role="member")
        project = await Project.create(team_id=team.id, name="Create project")
        for member in (alice, bob):
            await ProjectMember.create(
                project_id=project.id, user_id=member.id, role="editor"
            )

        with _patched_project_permissions():
            # Without a project the task is personal, so the caller is the
            # only eligible assignee.
            personal_people = await todos.list_assignee_candidates(
                current_user=_actor(alice)
            )
            assert personal_people["data"] == [
                {"id": alice.id, "name": "alice", "avatar_url": None}
            ]

            # With a project, project access authorizes the listing and the
            # candidates match the detail route: same-team members who can
            # read the project.
            people = await todos.list_assignee_candidates(
                project_id=project.id, current_user=_actor(alice)
            )
            assert {person["id"] for person in people["data"]} == {
                alice.id,
                bob.id,
                carol.id,
            }
            assert [person["name"] for person in people["data"]] == [
                "alice",
                "bob",
                "carol",
            ]
            # A team member without project access cannot list candidates.
            with pytest.raises(BusinessError) as denied:
                await todos.list_assignee_candidates(
                    project_id=project.id, current_user=_actor(dave)
                )
            assert denied.value.code == ResponseCode.PROJECT_ACCESS_DENIED
            # An unknown project is indistinguishable from a deleted one.
            with pytest.raises(BusinessError) as missing:
                await todos.list_assignee_candidates(
                    project_id=uuid4(), current_user=_actor(alice)
                )
            assert missing.value.code == ResponseCode.PROJECT_NOT_FOUND

            # A project task may be assigned while it is created, using the
            # same eligibility rule as a later reassignment.
            created = await todos.create_todo(
                todo_in=TodoCreate(
                    title="Created assigned",
                    project_id=project.id,
                    assignee_id=bob.id,
                ),
                current_user=_actor(alice),
            )
            created_id = created["data"]["id"]
            assert created["data"]["assignee_id"] == bob.id
            assert created["data"]["assignee_name"] == "bob"
            assert created["data"]["created_by_id"] == alice.id
            assert await TodoStatusEvent.filter(todo_id=created_id).count() == 1

            # Ineligible candidates fail before anything is persisted, whether
            # they lack project access, belong to another team, or do not exist.
            for candidate_id in (dave.id, erin.id, uuid4()):
                with pytest.raises(BusinessError) as ineligible:
                    await todos.create_todo(
                        todo_in=TodoCreate(
                            title=f"Bad {candidate_id}",
                            project_id=project.id,
                            assignee_id=candidate_id,
                        ),
                        current_user=_actor(alice),
                    )
                assert ineligible.value.code == ResponseCode.VALIDATION_ERROR
            assert await Todo.filter(title__startswith="Bad ").count() == 0

            # A personal task can only be created assigned to its creator.
            personal = await todos.create_todo(
                todo_in=TodoCreate(title="Personal assigned", assignee_id=alice.id),
                current_user=_actor(alice),
            )
            assert personal["data"]["assignee_id"] == alice.id
            assert personal["data"]["assignee_name"] == "alice"
            with pytest.raises(BusinessError) as personal_other:
                await todos.create_todo(
                    todo_in=TodoCreate(title="Bad personal", assignee_id=bob.id),
                    current_user=_actor(alice),
                )
            assert personal_other.value.code == ResponseCode.VALIDATION_ERROR
            assert await Todo.filter(title="Bad personal").count() == 0

            # A subtask inherits its parent's assignee and rejects an explicit
            # one; an explicit null still inherits rather than clearing.
            with pytest.raises(BusinessError) as child_assign:
                await todos.create_todo(
                    todo_in=TodoCreate(
                        title="Child explicit assignee",
                        parent_id=created_id,
                        assignee_id=bob.id,
                    ),
                    current_user=_actor(alice),
                )
            assert child_assign.value.code == ResponseCode.VALIDATION_ERROR
            assert await Todo.filter(title="Child explicit assignee").count() == 0
            child = await todos.create_todo(
                todo_in=TodoCreate(
                    title="Child inherits assignee",
                    parent_id=created_id,
                    assignee_id=None,
                ),
                current_user=_actor(alice),
            )
            assert child["data"]["assignee_id"] == bob.id
            assert child["data"]["can_assign"] is False
    finally:
        await Tortoise.close_connections()


def test_request_schemas_accept_creation_assignment_and_reject_ownership_fields():
    # Assignment is accepted at creation and validated by the endpoint;
    # ownership and hierarchy fields remain create-only/immutable.
    assert TodoCreate(title="Task").assignee_id is None
    assert TodoCreate(title="Task", assignee_id=uuid4()).assignee_id is not None
    with pytest.raises(ValidationError):
        TodoCreate(title="Task", team_id=uuid4())
    with pytest.raises(ValidationError):
        TodoUpdate(parent_id=uuid4())
    with pytest.raises(ValidationError):
        TodoUpdate(team_id=uuid4())
    with pytest.raises(ValidationError):
        TodoUpdate(status="not-a-status")
    with pytest.raises(ValidationError):
        TodoCreate(title="Task", status="not-a-status")

    # Explicit nulls are distinguishable from omission for clearable fields.
    assert "project_id" in TodoUpdate(project_id=None).model_fields_set
    assert "project_id" not in TodoUpdate().model_fields_set
    assert "assignee_id" in TodoUpdate(assignee_id=None).model_fields_set
    assert "assignee_id" not in TodoUpdate().model_fields_set
    assert TodoCreate(title="Task").status == TodoStatus.TODO.value
    assert TodoCreate(title="Task").priority == TodoPriority.NONE.value
    assert TodoCreate(title="Task").project_id is None
    assert TodoCreate(title="Task", assignee_id=None).assignee_id is None


def test_assignee_candidate_route_precedes_dynamic_todo_route():
    # GET /todos/assignees must never be captured by GET /todos/{todo_id}.
    paths = [route.path for route in todos.router.routes]
    assert paths.index("/assignees") < paths.index("/{todo_id}")


@pytest.mark.anyio
async def test_hard_project_delete_detaches_todos_before_team_cascade():
    await _init_db()
    try:
        alice = await _make_user("alice")
        team = await Team.create(name="Team project delete")
        await TeamMember.create(team_id=team.id, user_id=alice.id, role="member")
        project = await Project.create(team_id=team.id, name="Doomed")
        task = await _make_task(
            team, alice, title="Project task", project_id=project.id
        )
        child = await _make_task(
            team,
            alice,
            title="Project child",
            project_id=project.id,
            parent_id=task.id,
        )
        personal = await _make_task(None, alice, title="Personal")

        updated = await colsland_services.detach_project_todos(project.id)
        assert updated == 2

        for todo_id in (task.id, child.id):
            stored = await Todo.filter(id=todo_id).first()
            assert stored.project_id is None
            assert stored.team_id is None
        stored_personal = await Todo.filter(id=personal.id).first()
        assert stored_personal.team_id is None
        assert stored_personal.project_id is None
        # The personal invariant holds for every row: a team binding always
        # implies a project, so no task can later be cascaded away as if it
        # were still project data.
        assert (
            await Todo.filter(team_id__isnull=False, project_id__isnull=True).count()
            == 0
        )
        assert await colsland_services.detach_project_todos(project.id) == 0
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_todo_personal_scope_migration_is_idempotent(monkeypatch):
    from app.core import init_data

    class _FakeConnection:
        capabilities = SimpleNamespace(dialect="postgres")

        def __init__(self) -> None:
            self.queries: list[str] = []

        async def execute_query(self, query: str):
            self.queries.append(query)
            return 0, []

    conn = _FakeConnection()
    monkeypatch.setattr(init_data.Tortoise, "get_connection", lambda _name: conn)

    await init_data.init_colsland_todo_personal_scope()
    await init_data.init_colsland_todo_personal_scope()

    statements = [query for query in conn.queries if "RESET" not in query]
    assert sum("DROP NOT NULL" in query for query in statements) == 2
    assert sum("SET team_id = NULL" in query for query in statements) == 2
    for query in statements:
        assert "DROP TABLE" not in query
        assert "DELETE FROM" not in query

    conn.capabilities = SimpleNamespace(dialect="sqlite")
    conn.queries.clear()
    await init_data.init_colsland_todo_personal_scope()
    assert conn.queries == []


@pytest.mark.anyio
async def test_todo_optional_assignee_migration_is_additive_and_idempotent(
    monkeypatch,
):
    from app.core import init_data

    class _FakeConnection:
        capabilities = SimpleNamespace(dialect="postgres")

        def __init__(self) -> None:
            self.queries: list[str] = []

        async def execute_query(self, query: str):
            self.queries.append(query)
            return 0, []

    conn = _FakeConnection()
    monkeypatch.setattr(init_data.Tortoise, "get_connection", lambda _name: conn)

    await init_data.init_colsland_todo_optional_assignee()
    await init_data.init_colsland_todo_optional_assignee()

    statements = [query for query in conn.queries if "RESET" not in query]
    assert sum("DROP NOT NULL" in query for query in statements) == 2
    for query in statements:
        # Relaxing the column must not rewrite any existing assignment.
        assert "UPDATE todos" not in query
        assert "DELETE FROM" not in query
        assert "DROP TABLE" not in query
        assert "ADD COLUMN" not in query

    conn.capabilities = SimpleNamespace(dialect="sqlite")
    conn.queries.clear()
    await init_data.init_colsland_todo_optional_assignee()
    assert conn.queries == []
