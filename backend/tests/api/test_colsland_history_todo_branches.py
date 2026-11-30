"""Branch-focused behavior tests for Colsland history, todos and presenters.

Each test drives one endpoint/helper path that the coverage baseline reports
as an unexercised branch decision, so the assertions double as the contract
for that branch rather than merely executing it.
"""

from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import pytest
from pycrdt import Doc, Text
from tortoise import Tortoise
from tortoise.exceptions import IntegrityError
from tortoise.transactions import in_transaction

from app.api.v1.colsland import presenters
from app.api.v1.colsland.endpoints import history, todos
from app.collab.protocol import YUpdateSource
from app.collab.store import append_update
from app.models.agent import Agent
from app.models.agent_run import AgentRunStatus
from app.models.asset import Asset, AssetSource
from app.models.im import (
    ImConversation,
    ImConversationParticipant,
    ImConversationType,
    ImMessage,
    ImMessageStatus,
    ImMessageType,
)
from app.services import feishu_agent_runtime, im_service
from app.models.colsland import (
    Project,
    ProjectAgent,
    ProjectAsset,
    ProjectAssetFolder,
    ProjectDocument,
    ProjectDocumentCheckpoint,
    ProjectDocumentVersionMarker,
    ProjectMember,
    Todo,
    TodoPriority,
    TodoStatus,
)
from app.models.user import Team, TeamMember, User
from app.schemas.colsland import (
    ProjectDocumentRestoreRequest,
    ProjectDocumentVersionMarkerCreate,
    ProjectDocumentVersionMarkerUpdate,
    TodoSubtaskAttach,
    TodoUpdate,
)
from app.schemas.response import BusinessError, ResponseCode


async def _init_db() -> None:
    await Tortoise.init(db_url="sqlite://:memory:", modules={"models": ["app.models"]})
    await Tortoise.generate_schemas()


async def _make_user(username: str, *, superuser: bool = False) -> User:
    return await User.create(
        username=username,
        email=f"{username}@example.com",
        hashed_password="x",
        is_superuser=superuser,
    )


def _actor(user: User, *, superuser: bool | None = None) -> SimpleNamespace:
    return SimpleNamespace(
        id=user.id,
        username=user.username,
        avatar_url=user.avatar_url,
        is_superuser=user.is_superuser if superuser is None else superuser,
    )


def _access(project: Project) -> SimpleNamespace:
    return SimpleNamespace(project=project, effective_role="owner")


def _insert(doc: Doc, text: str) -> bytes:
    fragment = doc.get("document-store", type=Text)
    state = doc.get_state()
    fragment.insert(len(fragment), text)
    return doc.get_update(state)


async def _history_fixture() -> tuple[Project, ProjectDocument, User]:
    await _init_db()
    team = await Team.create(name=f"history_{uuid4().hex[:8]}")
    project = await Project.create(team_id=team.id, name="Launch")
    document = await ProjectDocument.create(project_id=project.id, title="Draft")
    user = await _make_user(f"historian_{uuid4().hex[:8]}")
    return project, document, user


async def _make_task(
    team: Team | None,
    user: User,
    *,
    title: str = "Task",
    project_id=None,
    parent_id=None,
    assignee: User | None | object = ...,
) -> Todo:
    return await Todo.create(
        team_id=team.id if team is not None else None,
        assignee_id=(
            user.id
            if assignee is ...
            else (assignee.id if isinstance(assignee, User) else None)
        ),
        created_by_id=user.id,
        project_id=project_id,
        parent_id=parent_id,
        title=title,
        status=TodoStatus.TODO.value,
        priority=TodoPriority.NORMAL.value,
    )


# ---------------------------------------------------------------------------
# presenters.py
# ---------------------------------------------------------------------------


@pytest.mark.anyio
async def test_project_counts_and_roles_cover_empty_and_populated_inputs():
    await _init_db()
    try:
        owner = await _make_user("owner")
        admin = await _make_user("team-admin")
        superuser = await _make_user("root", superuser=True)
        team_a = await Team.create(name="Team A")
        team_b = await Team.create(name="Team B")

        project_a = await Project.create(
            team_id=team_a.id, name="Alpha", icon="/alpha.png"
        )
        project_b = await Project.create(team_id=team_b.id, name="Beta")
        project_c = await Project.create(team_id=team_b.id, name="Gamma")

        await ProjectMember.create(
            project_id=project_a.id, user_id=owner.id, role="editor"
        )
        agent = await Agent.create(
            team_id=team_a.id, name="Helper", status="published", visibility="team"
        )
        await ProjectAgent.create(project_id=project_a.id, agent_id=agent.id)

        deleted_folder = await ProjectAssetFolder.create(
            project_id=project_a.id, name="Trash", deleted_at=datetime.now(timezone.utc)
        )
        await ProjectDocument.create(project_id=project_a.id, title="Active")
        await ProjectDocument.create(
            project_id=project_a.id,
            title="Soft deleted",
            deleted_at=datetime.now(timezone.utc),
        )
        await ProjectDocument.create(
            project_id=project_a.id,
            title="In deleted folder",
            folder_id=deleted_folder.id,
        )

        active_asset = await Asset.create(
            team_id=team_a.id,
            storage_key=f"projects/{uuid4().hex}.png",
            original_filename="diagram.png",
            display_filename="diagram.png",
            content_type="image/png",
            size=64,
            checksum="0" * 64,
            source=AssetSource.UPLOAD,
        )
        await ProjectAsset.create(project_id=project_a.id, asset_id=active_asset.id)
        deleted_asset = await Asset.create(
            team_id=team_a.id,
            storage_key=f"projects/{uuid4().hex}.png",
            original_filename="old.png",
            display_filename="old.png",
            content_type="image/png",
            size=8,
            checksum="1" * 64,
            source=AssetSource.UPLOAD,
        )
        await ProjectAsset.create(
            project_id=project_a.id,
            asset_id=deleted_asset.id,
            deleted_at=datetime.now(timezone.utc),
        )

        # Empty input short-circuits before any aggregate query.
        assert await presenters.project_counts([]) == {}

        counts = await presenters.project_counts([project_a.id, project_b.id])
        assert counts[project_a.id] == {
            "member_count": 1,
            "agent_count": 1,
            "document_count": 1,
            "asset_count": 1,
        }
        assert counts[project_b.id] == {
            "member_count": 0,
            "agent_count": 0,
            "document_count": 0,
            "asset_count": 0,
        }

        # A user with no projects resolves no roles at all.
        assert await presenters.resolve_project_roles(owner, []) == {}

        # Superusers own everything without a membership lookup.
        assert await presenters.resolve_project_roles(
            superuser, [project_a, project_b]
        ) == {
            project_a.id: "owner",
            project_b.id: "owner",
        }

        await TeamMember.create(team_id=team_a.id, user_id=admin.id, role="admin")
        await ProjectMember.create(
            project_id=project_b.id, user_id=admin.id, role="editor"
        )
        roles = await presenters.resolve_project_roles(
            admin, [project_a, project_b, project_c]
        )
        assert roles == {
            project_a.id: "owner",  # team admin
            project_b.id: "editor",  # explicit project membership
            project_c.id: "viewer",  # neither
        }
    finally:
        await Tortoise.close_connections()


# ---------------------------------------------------------------------------
# history.py
# ---------------------------------------------------------------------------


@pytest.mark.anyio
async def test_history_guards_and_timestamp_parsing_branches():
    project, document, user = await _history_fixture()
    try:
        await append_update(
            document.id,
            _insert(Doc(), "entry"),
            source=YUpdateSource.LOCAL_TRANSACTION,
            author_id=user.id,
        )
        with patch.object(
            history, "check_project_access", AsyncMock(return_value=_access(project))
        ):
            missing = await _expect_business_error(
                history.list_document_history(
                    project_id=project.id,
                    document_id=uuid4(),
                    before_id=None,
                    limit=10,
                    current_user=user,
                )
            )
            blank_at = await _expect_business_error(
                history.get_document_state_at(
                    project_id=project.id,
                    document_id=document.id,
                    at="   ",
                    current_user=user,
                )
            )
            naive = await history.get_document_state_at(
                project_id=project.id,
                document_id=document.id,
                at="2999-01-01T00:00:00",
                current_user=user,
            )

        assert missing.code == ResponseCode.PROJECT_DOCUMENT_NOT_FOUND
        assert missing.status_code == 404
        assert blank_at.code == ResponseCode.PROJECT_HISTORY_INVALID
        assert blank_at.status_code == 400
        # A naive timestamp is interpreted as UTC rather than rejected.
        assert naive.headers["x-history-update-id"] == "1"
        rebuilt = Doc()
        rebuilt.apply_update(naive.body)
        assert rebuilt.get("document-store", type=Text).to_py() == "entry"
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_history_checkpoint_cursor_and_marker_through_id_branches():
    project, document, user = await _history_fixture()
    try:
        await append_update(
            document.id,
            _insert(Doc(), "a"),
            source=YUpdateSource.LOCAL_TRANSACTION,
            author_id=user.id,
        )
        with (
            patch.object(
                history,
                "check_project_access",
                AsyncMock(return_value=_access(project)),
            ),
            patch.object(history.AuditLogService, "log", AsyncMock()),
        ):
            # An explicit through id pins a checkpoint at that update.
            pinned = await history.create_version_marker(
                request=None,
                project_id=project.id,
                document_id=document.id,
                body=ProjectDocumentVersionMarkerCreate(
                    name="Pinned", through_update_id=1
                ),
                current_user=user,
            )
            # Zero means "no checkpoint yet" and must not query the log.
            unpinned = await history.create_version_marker(
                request=None,
                project_id=project.id,
                document_id=document.id,
                body=ProjectDocumentVersionMarkerCreate(
                    name="Unpinned", through_update_id=0
                ),
                current_user=user,
            )
            foreign = await _expect_business_error(
                history.create_version_marker(
                    request=None,
                    project_id=project.id,
                    document_id=document.id,
                    body=ProjectDocumentVersionMarkerCreate(
                        name="Foreign", through_update_id=999
                    ),
                    current_user=user,
                )
            )
            # The before_id cursor filters checkpoints by through id.
            older = await history.list_document_checkpoints(
                project_id=project.id,
                document_id=document.id,
                before_id=2,
                limit=30,
                current_user=user,
            )
            newer = await history.list_document_checkpoints(
                project_id=project.id,
                document_id=document.id,
                before_id=0,
                limit=30,
                current_user=user,
            )

        assert pinned["data"]["checkpoint_id"] is not None
        assert unpinned["data"]["checkpoint_id"] is None
        assert foreign.code == ResponseCode.PROJECT_HISTORY_INVALID
        assert [row["through_update_id"] for row in older["data"]] == [1]
        # The cursor is exclusive, so nothing sits before update 0.
        assert newer["data"] == []
        assert (
            await ProjectDocumentCheckpoint.filter(document_id=document.id).count() == 1
        )
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_marker_lookup_misses_and_restore_validation_branches():
    project, document, user = await _history_fixture()
    try:
        marker = await ProjectDocumentVersionMarker.create(
            document_id=document.id,
            through_update_id=1,
            name="Pinned",
            created_by_id=user.id,
        )
        with (
            patch.object(
                history,
                "check_project_access",
                AsyncMock(return_value=_access(project)),
            ),
            patch.object(history.AuditLogService, "log", AsyncMock()),
        ):
            rename_missing = await _expect_business_error(
                history.rename_version_marker(
                    request=None,
                    project_id=project.id,
                    document_id=document.id,
                    marker_id=uuid4(),
                    body=ProjectDocumentVersionMarkerUpdate(name="Nope"),
                    current_user=user,
                )
            )
            delete_missing = await _expect_business_error(
                history.delete_version_marker(
                    request=None,
                    project_id=project.id,
                    document_id=document.id,
                    marker_id=uuid4(),
                    current_user=user,
                )
            )
            restore_missing_marker = await _expect_business_error(
                history.record_document_restore(
                    request=None,
                    project_id=project.id,
                    document_id=document.id,
                    body=ProjectDocumentRestoreRequest(
                        through_update_id=1, marker_id=uuid4()
                    ),
                    current_user=user,
                )
            )
            restore_mismatch = await _expect_business_error(
                history.record_document_restore(
                    request=None,
                    project_id=project.id,
                    document_id=document.id,
                    body=ProjectDocumentRestoreRequest(
                        through_update_id=2, marker_id=marker.id
                    ),
                    current_user=user,
                )
            )
            restored = await history.record_document_restore(
                request=None,
                project_id=project.id,
                document_id=document.id,
                body=ProjectDocumentRestoreRequest(
                    through_update_id=1, marker_id=marker.id
                ),
                current_user=user,
            )
            # Without a marker the audit path is still valid.
            anonymous = await history.record_document_restore(
                request=None,
                project_id=project.id,
                document_id=document.id,
                body=ProjectDocumentRestoreRequest(through_update_id=1),
                current_user=user,
            )

        assert rename_missing.code == ResponseCode.PROJECT_VERSION_NOT_FOUND
        assert delete_missing.code == ResponseCode.PROJECT_VERSION_NOT_FOUND
        assert restore_missing_marker.code == ResponseCode.PROJECT_VERSION_NOT_FOUND
        assert restore_mismatch.code == ResponseCode.PROJECT_HISTORY_INVALID
        assert restored["data"] == {"through_update_id": 1, "marker_id": marker.id}
        assert anonymous["data"] == {"through_update_id": 1, "marker_id": None}
    finally:
        await Tortoise.close_connections()


async def _expect_business_error(awaitable) -> BusinessError:
    with pytest.raises(BusinessError) as raised:
        await awaitable
    return raised.value


# ---------------------------------------------------------------------------
# todos.py
# ---------------------------------------------------------------------------


@pytest.mark.anyio
async def test_superuser_listing_filters_by_project_and_hides_deleted_project():
    await _init_db()
    try:
        root = await _make_user("root", superuser=True)
        team = await Team.create(name="Team super")
        project = await Project.create(team_id=team.id, name="Archived")
        await Todo.create(
            team_id=team.id,
            assignee_id=root.id,
            created_by_id=root.id,
            project_id=project.id,
            title="Project task",
            status=TodoStatus.TODO.value,
            priority=TodoPriority.NORMAL.value,
        )
        await Todo.filter(project_id=project.id).update(
            created_at=datetime.now(timezone.utc)
        )

        # A superuser has no allowed-project restriction, so an explicit
        # project filter is used verbatim.
        filtered = await todos.list_todos(
            scope="mine",
            team_id=None,
            member=None,
            q=None,
            status=None,
            priority=None,
            project_id=[uuid4()],
            due=None,
            today=None,
            sort="updated_at",
            direction="desc",
            current_user=_actor(root),
        )
        assert filtered["data"]["items"] == []
        assert filtered["data"]["has_tasks"] is True

        # Soft-deleting the project must clear the serialized name/icon while
        # the superuser can still read the row.
        await Project.filter(id=project.id).update(
            deleted_at=datetime.now(timezone.utc)
        )
        listed = await todos.list_todos(
            scope="mine",
            team_id=None,
            member=None,
            q=None,
            status=None,
            priority=None,
            project_id=None,
            due=None,
            today=None,
            sort="updated_at",
            direction="desc",
            current_user=_actor(root),
        )
        item = listed["data"]["items"][0]
        assert item["project_id"] == project.id
        assert item["project_name"] is None
        assert item["project_icon"] is None
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_todo_lookup_and_subtask_candidate_boundaries():
    await _init_db()
    try:
        alice = await _make_user("alice")
        actor = _actor(alice)

        missing = await _expect_business_error(
            todos.get_todo(todo_id=uuid4(), current_user=actor)
        )
        assert missing.code == ResponseCode.TODO_NOT_FOUND

        parent = await _make_task(None, alice, title="Parent")
        empty = await todos.list_subtask_candidates(
            todo_id=parent.id, q=None, current_user=actor
        )
        assert empty["data"] == []

        child = await _make_task(None, alice, title="Child", parent_id=parent.id)
        nested = await _expect_business_error(
            todos.list_subtask_candidates(todo_id=child.id, q=None, current_user=actor)
        )
        assert nested.code == ResponseCode.VALIDATION_ERROR
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_attach_subtask_rejects_nested_unreadable_foreign_and_self_children():
    await _init_db()
    try:
        alice = await _make_user("alice")
        bob = await _make_user("bob")
        actor = _actor(alice)
        team = await Team.create(name="Team attach")
        project = await Project.create(team_id=team.id, name="Shared")
        for member in (alice, bob):
            await TeamMember.create(team_id=team.id, user_id=member.id, role="member")
            await ProjectMember.create(
                project_id=project.id, user_id=member.id, role="editor"
            )

        # A subtask cannot itself become a parent.
        root = await _make_task(None, alice, title="Root")
        nested_parent = await _make_task(None, alice, title="Nested", parent_id=root.id)
        nested = await _expect_business_error(
            todos.attach_subtask(
                todo_id=nested_parent.id,
                payload=TodoSubtaskAttach(todo_id=root.id),
                current_user=actor,
            )
        )
        assert nested.code == ResponseCode.VALIDATION_ERROR

        # A child the caller cannot read is denied before ownership rules.
        parent = await _make_task(None, alice, title="Mine")
        hidden = await _make_task(None, bob, title="Bob private")
        unreadable = await _expect_business_error(
            todos.attach_subtask(
                todo_id=parent.id,
                payload=TodoSubtaskAttach(todo_id=hidden.id),
                current_user=actor,
            )
        )
        assert unreadable.code == ResponseCode.TODO_ACCESS_DENIED

        # Readable via assignment, but reparenting stays creator-only.
        project_parent = await _make_task(
            team, alice, title="Project parent", project_id=project.id
        )
        shared = await _make_task(
            team, bob, title="Bob's work", project_id=project.id, assignee=alice
        )
        foreign = await _expect_business_error(
            todos.attach_subtask(
                todo_id=project_parent.id,
                payload=TodoSubtaskAttach(todo_id=shared.id),
                current_user=actor,
            )
        )
        assert foreign.code == ResponseCode.TODO_ACCESS_DENIED

        # Self-attachment is a validation error, not a hierarchy rewrite.
        self_attach = await _expect_business_error(
            todos.attach_subtask(
                todo_id=parent.id,
                payload=TodoSubtaskAttach(todo_id=parent.id),
                current_user=actor,
            )
        )
        assert self_attach.code == ResponseCode.VALIDATION_ERROR
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_update_guards_reject_unknown_fields_foreign_assignment_and_null_priority():
    await _init_db()
    try:
        alice = await _make_user("alice")
        bob = await _make_user("bob")
        actor = _actor(alice)
        team = await Team.create(name="Team update")
        project = await Project.create(team_id=team.id, name="Shared")
        for member in (alice, bob):
            await TeamMember.create(team_id=team.id, user_id=member.id, role="member")
            await ProjectMember.create(
                project_id=project.id, user_id=member.id, role="editor"
            )

        own = await _make_task(None, alice, title="Mine")
        forged = TodoUpdate.model_construct(title="Renamed")
        forged.__pydantic_fields_set__ = {"title", "mystery"}
        unknown = await _expect_business_error(
            todos.update_todo(todo_id=own.id, todo_in=forged, current_user=actor)
        )
        assert unknown.code == ResponseCode.VALIDATION_ERROR

        # An assignee who is not the creator/team admin may not reassign.
        assigned = await _make_task(
            team, bob, title="Bob's task", project_id=project.id, assignee=alice
        )
        denied = await _expect_business_error(
            todos.update_todo(
                todo_id=assigned.id,
                todo_in=TodoUpdate(assignee_id=alice.id),
                current_user=actor,
            )
        )
        assert denied.code == ResponseCode.TODO_ACCESS_DENIED

        null_priority = await _expect_business_error(
            todos.update_todo(
                todo_id=own.id,
                todo_in=TodoUpdate(priority=None),
                current_user=actor,
            )
        )
        assert null_priority.code == ResponseCode.VALIDATION_ERROR
    finally:
        await Tortoise.close_connections()


# ---------------------------------------------------------------------------
# IM service branch closures (feasible subset) and cheap Feishu runtime guards
# ---------------------------------------------------------------------------


class _InstantLock:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc_info):
        return False


@asynccontextmanager
async def _fake_transaction():
    yield object()


class _FirstQuery:
    def __init__(self, value):
        self._value = value

    async def first(self):
        return self._value


@pytest.mark.anyio
async def test_im_unread_cache_require_cache_and_cached_total():
    user_id = uuid4()
    with (
        patch.object(
            im_service.im_redis, "get_unread_version", AsyncMock(return_value=1)
        ),
        patch.object(
            im_service.im_redis, "rebuild_unread_cache", AsyncMock(return_value=False)
        ),
    ):
        with pytest.raises(RuntimeError, match="Could not rebuild unread cache"):
            await im_service._rebuild_unread_cache_versioned(
                user_id, [], require_cache=True
            )
        assert await im_service._rebuild_unread_cache_versioned(user_id, []) == (0, {})

    with patch.object(
        im_service.im_redis,
        "get_user_unread_counts",
        AsyncMock(return_value=(7, {"conv": 2})),
    ):
        assert await im_service.get_global_unread_count(user_id) == 7


@pytest.mark.anyio
async def test_im_ensure_participants_in_transaction_skips_existing_rows():
    await _init_db()
    try:
        team = await Team.create(name="IM team")
        alice = await _make_user("im-alice")
        bob = await _make_user("im-bob")
        conv = await ImConversation.create(
            team_id=team.id,
            type=ImConversationType.SYSTEM,
            user1_id=alice.id,
        )
        await ImConversationParticipant.create(
            conversation_id=conv.id, user_id=alice.id, is_pinned=False
        )

        async with in_transaction() as conn:
            await im_service._ensure_participants_in_transaction(
                conn, conv.id, [alice.id, bob.id], is_pinned=True
            )

        rows = await ImConversationParticipant.filter(conversation_id=conv.id)
        by_user = {row.user_id: row for row in rows}
        assert set(by_user) == {alice.id, bob.id}
        # The existing row is left untouched; only the missing one is created.
        assert by_user[alice.id].is_pinned is False
        assert by_user[bob.id].is_pinned is True
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_im_create_system_message_in_transaction_missing_and_existing():
    await _init_db()
    try:
        team = await Team.create(name="IM system")
        alice = await _make_user("system-alice")
        conv = await ImConversation.create(
            team_id=team.id,
            type=ImConversationType.SYSTEM,
            user1_id=alice.id,
        )
        async with in_transaction() as conn:
            with pytest.raises(ValueError, match="im_conversation_missing"):
                await im_service.create_system_message_in_transaction(
                    conn,
                    SimpleNamespace(id=uuid4()),
                    alice.id,
                    content="notice",
                    client_msg_id="missing",
                )

        existing = await ImMessage.create(
            conversation_id=conv.id,
            sender_id=None,
            client_msg_id="retry-key",
            seq=1,
            msg_type=ImMessageType.SYSTEM_NOTICE,
            content="notice",
            status=ImMessageStatus.NORMAL,
        )
        async with in_transaction() as conn:
            message, created = await im_service.create_system_message_in_transaction(
                conn,
                conv,
                alice.id,
                content="notice",
                client_msg_id="retry-key",
            )
        assert created is False
        assert message.id == existing.id
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_im_refresh_system_message_side_effects_reports_redis_failures():
    message = SimpleNamespace(
        id=uuid4(),
        conversation_id=uuid4(),
        sender_id=None,
        client_msg_id="client",
        seq=1,
        msg_type=ImMessageType.SYSTEM_NOTICE,
        content="notice",
        payload=None,
        created_at=datetime.now(timezone.utc),
    )
    recipient = uuid4()
    with (
        patch(
            "app.services.im_system_bridge._raise_conversation_seq_counter",
            AsyncMock(side_effect=RuntimeError("redis down")),
        ),
        patch.object(
            im_service, "_rebuild_unread_cache_from_db", AsyncMock(return_value={})
        ),
        patch.object(
            im_service.im_redis, "publish_im_event", AsyncMock(return_value=True)
        ),
    ):
        assert (
            await im_service.refresh_system_message_side_effects(recipient, message)
            is False
        )

    with (
        patch(
            "app.services.im_system_bridge._raise_conversation_seq_counter",
            AsyncMock(return_value=True),
        ),
        patch.object(
            im_service, "_rebuild_unread_cache_from_db", AsyncMock(return_value={})
        ),
        patch.object(
            im_service.im_redis,
            "publish_im_event",
            AsyncMock(side_effect=RuntimeError("publish down")),
        ),
    ):
        assert (
            await im_service.refresh_system_message_side_effects(recipient, message)
            is False
        )


@pytest.mark.anyio
async def test_im_direct_and_system_conversation_recheck_branches():
    team_id, alice_id, bob_id = uuid4(), uuid4(), uuid4()
    concurrent = SimpleNamespace(id=uuid4())

    with (
        patch.object(im_service, "check_users_in_same_team", AsyncMock()),
        patch.object(im_service, "_ensure_participants", AsyncMock()) as participants,
        patch.object(
            im_service.im_redis,
            "get_create_conversation_lock",
            MagicMock(return_value=_InstantLock()),
        ),
        patch.object(im_service, "in_transaction", _fake_transaction),
        patch.object(
            im_service.ImConversation,
            "create",
            AsyncMock(side_effect=IntegrityError("duplicate")),
        ),
        patch.object(
            im_service.ImConversation,
            "filter",
            MagicMock(
                side_effect=[
                    _FirstQuery(None),  # fast read
                    _FirstQuery(None),  # double check under the lock
                    _FirstQuery(concurrent),  # recovery read after IntegrityError
                ]
            ),
        ),
    ):
        recovered = await im_service.get_or_create_direct_conversation(
            team_id, alice_id, bob_id
        )
    assert recovered is concurrent
    participants.assert_awaited_once()
    called_args = participants.await_args.args
    assert called_args[0] == concurrent.id
    assert set(called_args[1]) == {alice_id, bob_id}

    system_conv = SimpleNamespace(id=uuid4())
    inner_query = MagicMock()
    inner_query.using_db.return_value = inner_query
    inner_query.first = AsyncMock(return_value=system_conv)
    user_query = MagicMock()
    user_query.using_db.return_value.select_for_update.return_value.get = AsyncMock()
    with (
        patch.object(im_service, "in_transaction", _fake_transaction),
        patch.object(im_service, "_ensure_participants", AsyncMock()) as system_members,
        patch.object(im_service.User, "filter", MagicMock(return_value=user_query)),
        patch.object(
            im_service.ImConversation,
            "filter",
            MagicMock(side_effect=[_FirstQuery(None), inner_query]),
        ),
    ):
        created = await im_service.get_or_create_system_conversation(team_id, alice_id)
    assert created is system_conv
    system_members.assert_awaited_once_with(system_conv.id, [alice_id], is_pinned=True)


@pytest.mark.anyio
async def test_im_send_direct_message_cached_miss_unread_rebuild_and_receiver_absent():
    await _init_db()
    try:
        team = await Team.create(name="IM direct")
        alice = await _make_user("direct-alice")
        bob = await _make_user("direct-bob")
        for member in (alice, bob):
            await TeamMember.create(team_id=team.id, user_id=member.id, role="member")
        conv = await ImConversation.create(
            team_id=team.id,
            type=ImConversationType.DIRECT,
            user1_id=alice.id,
            user2_id=bob.id,
        )
        receiverless = await ImConversation.create(
            team_id=team.id,
            type=ImConversationType.DIRECT,
            user1_id=alice.id,
            user2_id=None,
        )

        with (
            patch.object(
                im_service.im_redis,
                "get_cached_message_result",
                AsyncMock(return_value={"id": str(uuid4()), "seq": 0}),
            ),
            patch.object(
                im_service.im_redis,
                "get_conversation_lock",
                MagicMock(return_value=_InstantLock()),
            ),
            patch.object(
                im_service.im_redis,
                "get_user_unread_counts",
                AsyncMock(return_value=(None, {})),
            ),
            patch.object(
                im_service,
                "_rebuild_unread_cache_from_db",
                AsyncMock(return_value={}),
            ) as rebuild,
            patch.object(
                im_service.im_redis, "generate_next_seq", AsyncMock(return_value=1)
            ),
            patch.object(im_service.im_redis, "increment_user_unread", AsyncMock()),
            patch.object(
                im_service.im_redis, "publish_im_event", AsyncMock(return_value=True)
            ) as publish,
            patch.object(
                im_service.im_redis, "cache_message_result", AsyncMock()
            ) as cache,
        ):
            # The cached id no longer exists, so the durable lookup runs.
            sent = await im_service.send_direct_message(
                conv.id, alice.id, "hello bob", client_msg_id="cached"
            )
            # No second participant means no unread increment or broadcast.
            silent = await im_service.send_direct_message(
                receiverless.id, alice.id, "note to self"
            )

        assert sent.seq == 1
        rebuild.assert_awaited_once_with(bob.id)
        publish.assert_awaited_once()
        cache.assert_awaited_once()
        assert silent.seq == 1
        assert publish.await_count == 1
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_im_list_conversations_peerless_and_peer_entries():
    await _init_db()
    try:
        team = await Team.create(name="IM list")
        alice = await _make_user("list-alice")
        bob = await _make_user("list-bob")
        peerless = await ImConversation.create(
            team_id=team.id,
            type=ImConversationType.DIRECT,
            user1_id=alice.id,
            user2_id=None,
        )
        paired = await ImConversation.create(
            team_id=team.id,
            type=ImConversationType.DIRECT,
            user1_id=alice.id,
            user2_id=bob.id,
        )
        for conv in (peerless, paired):
            await ImConversationParticipant.create(
                conversation_id=conv.id, user_id=alice.id
            )

        with (
            patch(
                "app.services.im_system_bridge.sync_legacy_notifications_for_user",
                AsyncMock(return_value=None),
            ),
            patch.object(
                im_service.im_redis,
                "get_user_unread_counts",
                AsyncMock(return_value=(None, None)),
            ),
            patch.object(
                im_service.im_redis, "get_unread_version", AsyncMock(return_value=1)
            ),
            patch.object(
                im_service.im_redis,
                "rebuild_unread_cache",
                AsyncMock(return_value=True),
            ),
        ):
            listed = await im_service.list_conversations(team.id, alice.id)

        by_id = {item["id"]: item for item in listed}
        assert by_id[str(peerless.id)]["peer"] is None
        assert by_id[str(paired.id)]["peer"]["id"] == str(bob.id)
        assert by_id[str(paired.id)]["peer"]["username"] == "list-bob"
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_im_search_messages_peer_and_peerless_conversations():
    await _init_db()
    try:
        team = await Team.create(name="IM search")
        alice = await _make_user("search-alice")
        bob = await _make_user("search-bob")
        peerless = await ImConversation.create(
            team_id=team.id,
            type=ImConversationType.DIRECT,
            user1_id=alice.id,
            user2_id=None,
        )
        paired = await ImConversation.create(
            team_id=team.id,
            type=ImConversationType.DIRECT,
            user1_id=alice.id,
            user2_id=bob.id,
        )
        await ImConversationParticipant.create(
            conversation_id=peerless.id, user_id=alice.id
        )
        await ImConversationParticipant.create(
            conversation_id=paired.id, user_id=alice.id
        )
        await ImMessage.create(
            conversation_id=peerless.id,
            sender_id=alice.id,
            seq=1,
            msg_type=ImMessageType.TEXT,
            content="hello self",
            status=ImMessageStatus.NORMAL,
        )
        await ImMessage.create(
            conversation_id=paired.id,
            sender_id=bob.id,
            seq=1,
            msg_type=ImMessageType.TEXT,
            content="hello alice",
            status=ImMessageStatus.NORMAL,
        )

        found = await im_service.search_messages(team.id, alice.id, "hello")
        by_conv = {item["conversation_id"]: item for item in found}
        assert by_conv[str(peerless.id)]["peer"] is None
        assert by_conv[str(paired.id)]["peer"]["id"] == str(bob.id)
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_im_system_conversation_access_and_partial_read_remaining():
    await _init_db()
    try:
        team = await Team.create(name="IM access")
        alice = await _make_user("access-alice")
        bob = await _make_user("access-bob")
        system = await ImConversation.create(
            team_id=team.id,
            type=ImConversationType.SYSTEM,
            user1_id=bob.id,
        )
        denied = await _expect_business_error(
            im_service.get_messages(system.id, alice.id)
        )
        assert denied.status_code == 403

        direct = await ImConversation.create(
            team_id=team.id,
            type=ImConversationType.DIRECT,
            user1_id=alice.id,
            user2_id=bob.id,
            latest_seq=3,
        )
        participant = await ImConversationParticipant.create(
            conversation_id=direct.id, user_id=alice.id, last_read_seq=1
        )
        for seq in (2, 3):
            await ImMessage.create(
                conversation_id=direct.id,
                sender_id=bob.id,
                seq=seq,
                msg_type=ImMessageType.TEXT,
                content=f"message {seq}",
                status=ImMessageStatus.NORMAL,
            )

        with (
            patch.object(im_service, "_ensure_active_team_member", AsyncMock()),
            patch.object(
                im_service.im_redis,
                "mark_conversation_read_in_cache",
                AsyncMock(return_value=1),
            ),
            patch.object(
                im_service.im_redis, "publish_im_event", AsyncMock(return_value=True)
            ),
        ):
            cleared = await im_service.mark_conversation_read(
                direct.id, alice.id, up_to_seq=2
            )

        assert cleared == 1
        refreshed = await ImConversationParticipant.filter(id=participant.id).first()
        assert refreshed.last_read_seq == 2
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_feishu_session_agent_and_approval_cutoff_guards():
    assert (
        await feishu_agent_runtime._session_agent(
            None, SimpleNamespace(), SimpleNamespace()
        )
        is None
    )
    assert (
        await feishu_agent_runtime._approval_cutoff(
            SimpleNamespace(pending_tool_input={})
        )
        is None
    )

    receipt_query = MagicMock()
    receipt_query.values_list = AsyncMock(return_value=[])
    with patch.object(
        feishu_agent_runtime.FeishuAgentReceipt,
        "filter",
        MagicMock(return_value=receipt_query),
    ):
        assert (
            await feishu_agent_runtime._approval_cutoff(
                SimpleNamespace(
                    pending_tool_input={"execution_id": "exec-1"}, id=uuid4()
                )
            )
            is None
        )


@pytest.mark.anyio
async def test_im_system_message_second_idempotency_check_and_peerless_listing():
    existing = SimpleNamespace(id=uuid4())
    conv = SimpleNamespace(id=uuid4())
    first = MagicMock()
    first.first = AsyncMock(return_value=None)
    second = MagicMock()
    second.first = AsyncMock(return_value=existing)
    with (
        patch.object(
            im_service,
            "get_or_create_system_conversation",
            AsyncMock(return_value=conv),
        ),
        patch.object(
            im_service.im_redis,
            "get_conversation_lock",
            MagicMock(return_value=_InstantLock()),
        ),
        patch.object(
            im_service.ImMessage,
            "filter",
            MagicMock(side_effect=[first, second]),
        ),
    ):
        returned = await im_service.send_system_message(
            uuid4(), uuid4(), "notice", client_msg_id="retry"
        )
    assert returned is existing

    # Both idempotency probes miss, so the message is written and broadcast.
    fresh_conv = SimpleNamespace(
        id=uuid4(),
        last_message_content=None,
        last_message_at=None,
        latest_seq=0,
        save=AsyncMock(),
    )
    fresh_message = SimpleNamespace(
        id=uuid4(), seq=1, created_at=datetime.now(timezone.utc)
    )
    with (
        patch.object(
            im_service,
            "get_or_create_system_conversation",
            AsyncMock(return_value=fresh_conv),
        ),
        patch.object(
            im_service.im_redis,
            "get_conversation_lock",
            MagicMock(return_value=_InstantLock()),
        ),
        patch.object(
            im_service.ImMessage,
            "filter",
            MagicMock(return_value=MagicMock(first=AsyncMock(return_value=None))),
        ),
        patch.object(
            im_service.ImMessage, "create", AsyncMock(return_value=fresh_message)
        ),
        patch.object(
            im_service.im_redis, "generate_next_seq", AsyncMock(return_value=1)
        ),
        patch.object(im_service.im_redis, "increment_user_unread", AsyncMock()),
        patch.object(
            im_service.im_redis, "publish_im_event", AsyncMock(return_value=True)
        ) as system_publish,
    ):
        written = await im_service.send_system_message(
            uuid4(), uuid4(), "fresh notice", client_msg_id="fresh"
        )
    assert written is fresh_message
    system_publish.assert_awaited_once()

    await _init_db()
    try:
        team = await Team.create(name="IM peerless")
        carol = await _make_user("peerless-carol")
        with (
            patch(
                "app.services.im_system_bridge.sync_legacy_notifications_for_user",
                AsyncMock(return_value=None),
            ),
            patch.object(
                im_service.im_redis,
                "get_user_unread_counts",
                AsyncMock(return_value=(None, None)),
            ),
            patch.object(
                im_service.im_redis, "get_unread_version", AsyncMock(return_value=1)
            ),
            patch.object(
                im_service.im_redis,
                "rebuild_unread_cache",
                AsyncMock(return_value=True),
            ),
        ):
            listed = await im_service.list_conversations(team.id, carol.id)
        assert [item["type"] for item in listed] == ["system"]
        assert listed[0]["peer"] is None
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_im_untyped_conversation_and_foreign_message_defensive_guards():
    conversation_id = uuid4()
    conversation = SimpleNamespace(id=conversation_id, type="group", team_id=uuid4())
    conv_query = MagicMock()
    conv_query.first = AsyncMock(return_value=conversation)
    message_query = MagicMock()
    message_query.order_by.return_value.limit.return_value.all = AsyncMock(
        return_value=[]
    )
    with (
        patch.object(
            im_service.ImConversation, "filter", MagicMock(return_value=conv_query)
        ),
        patch.object(im_service, "_ensure_active_team_member", AsyncMock()),
        patch.object(
            im_service.ImMessage, "filter", MagicMock(return_value=message_query)
        ),
    ):
        # A conversation type outside DIRECT/SYSTEM falls through the access
        # checks instead of being treated as an implicit participant.
        messages, has_more = await im_service.get_messages(conversation_id, uuid4())
    assert (messages, has_more) == ([], False)

    participant = SimpleNamespace(
        conversation=SimpleNamespace(id=conversation_id, team_id=uuid4())
    )
    participant_query = MagicMock()
    participant_query.prefetch_related.return_value.all = AsyncMock(
        return_value=[participant]
    )
    foreign_message = SimpleNamespace(
        conversation_id=uuid4(),
        id=uuid4(),
        seq=1,
        content="hello",
        msg_type=ImMessageType.TEXT,
    )
    search_query = MagicMock()
    search_query.order_by.return_value.limit.return_value.all = AsyncMock(
        return_value=[foreign_message]
    )
    with (
        patch.object(
            im_service.ImConversationParticipant,
            "filter",
            MagicMock(return_value=participant_query),
        ),
        patch.object(
            im_service.ImMessage, "filter", MagicMock(return_value=search_query)
        ),
    ):
        found = await im_service.search_messages(
            participant.conversation.team_id, uuid4(), "hello"
        )
    assert found == []


@pytest.mark.anyio
async def test_feishu_announce_approval_duplicate_and_cutoff_owner_paths():
    receipt = SimpleNamespace(id=uuid4(), created_at=datetime.now(timezone.utc))
    run = SimpleNamespace(id=uuid4(), pending_tool_input={"execution_id": "exec-1"})
    user = SimpleNamespace(locale=None)
    integration = SimpleNamespace(id=uuid4())

    delivery_filter = MagicMock()
    delivery_filter.exists = AsyncMock(side_effect=[False, True])
    with (
        patch.object(
            feishu_agent_runtime.IntegrationDelivery,
            "filter",
            MagicMock(return_value=delivery_filter),
        ),
        patch(
            "app.services.channel_tool_approval.approval_preview",
            AsyncMock(return_value=("code-1", "please approve")),
        ),
        patch.object(feishu_agent_runtime, "_create_delivery", AsyncMock()) as create,
    ):
        await feishu_agent_runtime._announce_approval(receipt, run, integration, user)
    # The second existence check proves it was already announced.
    create.assert_not_awaited()

    owner = SimpleNamespace(id=uuid4())
    owner_query = MagicMock()
    owner_query.first = AsyncMock(return_value=owner)
    command_run = SimpleNamespace(
        id=uuid4(),
        status=AgentRunStatus.WAITING,
        pending_tool_input={"interaction_kind": "tool_approval"},
    )
    with (
        patch.object(
            feishu_agent_runtime, "_session_bound_to_run", MagicMock(return_value=True)
        ),
        patch.object(
            feishu_agent_runtime, "_approval_cutoff", AsyncMock(return_value=None)
        ),
        patch.object(
            feishu_agent_runtime.FeishuAgentReceipt,
            "filter",
            MagicMock(return_value=owner_query),
        ),
        patch.object(
            feishu_agent_runtime, "_announce_approval", AsyncMock()
        ) as announce,
        patch.object(feishu_agent_runtime, "_reply_text", AsyncMock()),
        patch.object(feishu_agent_runtime, "_consume", AsyncMock()),
    ):
        await feishu_agent_runtime._handle_approval_command(
            receipt, SimpleNamespace(), command_run, "approve", "", integration, user
        )
        announce.assert_awaited_once()

        # No owning receipt: the preview is skipped but the command is still
        # consumed as invalid because the cutoff never materialises.
        owner_query.first = AsyncMock(return_value=None)
        announce.reset_mock()
        await feishu_agent_runtime._handle_approval_command(
            receipt, SimpleNamespace(), command_run, "reject", "", integration, user
        )
        announce.assert_not_awaited()


@pytest.mark.anyio
async def test_feishu_process_submitted_and_pending_early_returns():
    run = SimpleNamespace(
        id=uuid4(),
        status=AgentRunStatus.WAITING,
        pending_tool_input={"interaction_kind": "tool_approval"},
        pending_tool_name="approve_tool",
    )
    # A session that no longer owns the run must not be notified.
    await feishu_agent_runtime._process_submitted(
        SimpleNamespace(id=uuid4()), None, run, SimpleNamespace(), SimpleNamespace()
    )

    receipt = SimpleNamespace(
        id=uuid4(),
        agent_id=None,
        text="/approve exec-1",
        created_at=datetime.now(timezone.utc),
    )
    with (
        patch.object(feishu_agent_runtime, "_reply_text", AsyncMock()) as reply,
        patch.object(feishu_agent_runtime, "_consume", AsyncMock()) as consume,
    ):
        await feishu_agent_runtime._process_pending(
            receipt,
            SimpleNamespace(id=uuid4()),
            SimpleNamespace(locale=None),
            None,
            None,
        )
    reply.assert_awaited()
    consume.assert_awaited()

    receipt.text = "/help"
    with (
        patch.object(
            feishu_agent_runtime,
            "_apply_command",
            AsyncMock(return_value=(False, None)),
        ),
        patch.object(feishu_agent_runtime, "_reply_text", AsyncMock()) as help_reply,
        patch.object(feishu_agent_runtime, "_consume", AsyncMock()) as help_consume,
    ):
        await feishu_agent_runtime._process_pending(
            receipt,
            SimpleNamespace(id=uuid4()),
            SimpleNamespace(locale=None),
            None,
            None,
        )
    help_reply.assert_awaited_once()
    help_consume.assert_awaited_once()

    # A waiting run that is neither a tool approval nor an ask_user question is
    # answered with the unsupported message.
    waiting_run = SimpleNamespace(
        id=uuid4(),
        status=AgentRunStatus.WAITING,
        pending_tool_input={},
        pending_tool_name="other_tool",
        conversation_id=uuid4(),
        agent_id=uuid4(),
    )
    binding_receipt = SimpleNamespace(
        id=uuid4(),
        agent_id=uuid4(),
        integration_id=uuid4(),
        user_id=uuid4(),
        chat_id="chat",
        text="hello",
        attachments=[],
        created_at=datetime.now(timezone.utc),
    )
    with (
        patch.object(
            feishu_agent_runtime, "_session_agent", AsyncMock(return_value=object())
        ),
        patch.object(feishu_agent_runtime, "_reply_text", AsyncMock()) as unsupported,
        patch.object(feishu_agent_runtime, "_consume", AsyncMock()),
    ):
        await feishu_agent_runtime._process_pending(
            binding_receipt,
            SimpleNamespace(id=uuid4()),
            SimpleNamespace(locale=None),
            SimpleNamespace(pending_answers={}),
            waiting_run,
        )
    unsupported.assert_awaited_once()

    # A missing session row for an ask_user answer cannot be answered.
    ask_run = SimpleNamespace(
        id=uuid4(),
        status=AgentRunStatus.WAITING,
        pending_tool_input={},
        pending_tool_name="ask_user",
        conversation_id=uuid4(),
        agent_id=uuid4(),
    )
    with (
        patch.object(
            feishu_agent_runtime,
            "_session_agent",
            AsyncMock(return_value=object()),
        ),
        patch.object(
            feishu_agent_runtime.FeishuAgentSession,
            "get_or_create",
            AsyncMock(return_value=(None, False)),
        ),
    ):
        await feishu_agent_runtime._process_pending(
            binding_receipt,
            SimpleNamespace(id=uuid4()),
            SimpleNamespace(locale=None),
            None,
            ask_run,
        )


@pytest.mark.anyio
async def test_feishu_process_pending_progress_reply_and_delivery_drain():
    receipt = SimpleNamespace(
        id=uuid4(),
        agent_id=uuid4(),
        integration_id=uuid4(),
        user_id=uuid4(),
        chat_id="chat",
        text="hello",
        attachments=[],
        created_at=datetime.now(timezone.utc),
    )
    delivery_filter = MagicMock()
    delivery_filter.exists = AsyncMock(return_value=False)
    with (
        patch.object(
            feishu_agent_runtime, "_session_agent", AsyncMock(return_value=object())
        ),
        patch.object(feishu_agent_runtime, "_ensure_conversation", AsyncMock()),
        patch.object(
            feishu_agent_runtime.IntegrationDelivery,
            "filter",
            MagicMock(return_value=delivery_filter),
        ),
        patch.object(feishu_agent_runtime, "_reply_text", AsyncMock()) as reply,
        patch.object(feishu_agent_runtime, "_submit_receipt", AsyncMock()) as submit,
    ):
        await feishu_agent_runtime._process_pending(
            receipt,
            SimpleNamespace(id=uuid4()),
            SimpleNamespace(locale=None),
            SimpleNamespace(pending_answers={}),
            None,
        )
    reply.assert_awaited_once()
    submit.assert_awaited_once()

    # A retried submission whose progress delivery already exists must not
    # duplicate the acknowledgement.
    delivery_filter.exists = AsyncMock(return_value=True)
    with (
        patch.object(
            feishu_agent_runtime, "_session_agent", AsyncMock(return_value=object())
        ),
        patch.object(feishu_agent_runtime, "_ensure_conversation", AsyncMock()),
        patch.object(
            feishu_agent_runtime.IntegrationDelivery,
            "filter",
            MagicMock(return_value=delivery_filter),
        ),
        patch.object(feishu_agent_runtime, "_reply_text", AsyncMock()) as retry_reply,
        patch.object(feishu_agent_runtime, "_submit_receipt", AsyncMock()),
    ):
        await feishu_agent_runtime._process_pending(
            receipt,
            SimpleNamespace(id=uuid4()),
            SimpleNamespace(locale=None),
            SimpleNamespace(pending_answers={}),
            None,
        )
    retry_reply.assert_not_awaited()

    integration = SimpleNamespace(is_enabled=True, enabled_capabilities=["agent_chat"])
    receipt_query = MagicMock()
    receipt_query.values_list = AsyncMock(return_value=[uuid4()])
    now = datetime.now(timezone.utc)
    skipped = SimpleNamespace(
        id=uuid4(), receipt_id=uuid4(), user_id=None, status="sent", updated_at=now
    )
    raced = SimpleNamespace(
        id=uuid4(), receipt_id=uuid4(), user_id=None, status="pending", updated_at=now
    )
    claimed = SimpleNamespace(
        id=uuid4(), receipt_id=uuid4(), user_id=None, status="pending", updated_at=now
    )
    delivery_chain = MagicMock()
    delivery_chain.filter.return_value = delivery_chain
    delivery_chain.order_by = AsyncMock(return_value=[skipped, raced, claimed])
    delivery_chain.update = AsyncMock(side_effect=[0, 1])
    with (
        patch.object(
            feishu_agent_runtime.Integration,
            "filter",
            MagicMock(
                return_value=MagicMock(first=AsyncMock(return_value=integration))
            ),
        ),
        patch.object(
            feishu_agent_runtime.FeishuAgentReceipt,
            "filter",
            MagicMock(return_value=receipt_query),
        ),
        patch.object(
            feishu_agent_runtime.IntegrationDelivery,
            "filter",
            MagicMock(return_value=delivery_chain),
        ),
        patch.object(feishu_agent_runtime, "_send_one", AsyncMock()) as send_one,
    ):
        await feishu_agent_runtime.deliver_pending_for_integration(uuid4())
    # One row was already resolved, one lost its claim, one was sent.
    send_one.assert_awaited_once_with(claimed)
