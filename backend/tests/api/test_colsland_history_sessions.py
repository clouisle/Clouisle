"""API tests for the user edit-session history endpoint."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import pytest
from pycrdt import Doc, Text
from tortoise import Tortoise

from app.api.v1.colsland.endpoints import history
from app.collab.protocol import YUpdateSource
from app.collab.store import append_update
from app.models.colsland import (
    Project,
    ProjectDocument,
    ProjectDocumentOperationGroup,
    ProjectDocumentUpdateArchive,
    ProjectDocumentYUpdate,
)
from app.models.user import Team, User
from app.schemas.response import BusinessError, ResponseCode


async def _setup():
    await Tortoise.init(db_url="sqlite://:memory:", modules={"models": ["app.models"]})
    await Tortoise.generate_schemas()
    team = await Team.create(id=uuid4(), name=f"sessions_{uuid4().hex[:8]}")
    project = await Project.create(team_id=team.id, name="Launch")
    document = await ProjectDocument.create(project_id=project.id, title="Draft")
    first = await User.create(
        id=uuid4(),
        username=f"first_{uuid4().hex[:8]}",
        email=f"first_{uuid4().hex[:8]}@example.com",
        hashed_password="x",
    )
    second = await User.create(
        id=uuid4(),
        username=f"second_{uuid4().hex[:8]}",
        email=f"second_{uuid4().hex[:8]}@example.com",
        hashed_password="x",
    )
    return project, document, first, second


def _access(project):
    return SimpleNamespace(project=project, effective_role="owner")


async def _append(document, user, group_id):
    doc = Doc()
    doc.get("document-store", type=Text).insert(0, uuid4().hex)
    await append_update(
        document.id,
        doc.get_update(),
        source=YUpdateSource.LOCAL_TRANSACTION,
        author_id=user.id,
        client_ids=[uuid4().int % 10**9],
        operation_group_id=group_id,
    )
    row = (
        await ProjectDocumentYUpdate.filter(document_id=document.id)
        .order_by("-id")
        .first()
    )
    return row.id


@pytest.mark.anyio
async def test_history_sessions_list_authors_status_and_pagination():
    project, document, first, second = await _setup()
    try:
        first_group = uuid4()
        second_group = uuid4()
        await ProjectDocumentOperationGroup.create(
            document_id=document.id, group_id=first_group, user_id=first.id
        )
        await ProjectDocumentOperationGroup.create(
            document_id=document.id, group_id=second_group, user_id=second.id
        )
        await _append(document, first, first_group)
        await _append(document, first, first_group)
        await _append(document, second, second_group)

        with patch.object(
            history, "check_project_access", AsyncMock(return_value=_access(project))
        ):
            listed = await history.list_document_history_sessions(
                project_id=project.id,
                document_id=document.id,
                before_id=None,
                through_update_id=None,
                limit=10,
                current_user=first,
            )
            first_page = await history.list_document_history_sessions(
                project_id=project.id,
                document_id=document.id,
                before_id=None,
                through_update_id=None,
                limit=1,
                current_user=first,
            )
            second_page = await history.list_document_history_sessions(
                project_id=project.id,
                document_id=document.id,
                before_id=3,
                through_update_id=3,
                limit=1,
                current_user=first,
            )

        data = listed["data"]
        assert data["total_sessions"] == 2
        assert data["through_update_id"] == 3
        assert data["latest_update_id"] == 3
        assert data["has_more"] is False
        newest, older = data["items"]
        # Newest first: the single second-user row is the current tail.
        assert newest["author"]["id"] == second.id
        assert newest["operation_group_id"] == str(second_group)
        assert newest["start_update_id"] == 3
        assert newest["end_update_id"] == 3
        assert newest["through_update_id"] == 3
        assert newest["update_count"] == 1
        assert newest["status"] == "open"
        assert newest["legacy"] is False
        assert newest["part"] == newest["parts"] == 1
        # The first user's continuous edits are one closed session.
        assert older["author"]["id"] == first.id
        assert older["operation_group_id"] == str(first_group)
        assert older["start_update_id"] == 1
        assert older["end_update_id"] == 2
        assert older["update_count"] == 2
        assert older["status"] == "unknown"
        assert older["author_verified"] is True

        assert first_page["data"]["has_more"] is True
        assert first_page["data"]["next_before_id"] == 3
        assert [item["end_update_id"] for item in second_page["data"]["items"]] == [2]
        assert second_page["data"]["has_more"] is False
        assert second_page["data"]["next_before_id"] is None
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_history_sessions_fail_closed_on_unreadable_archive():
    project, document, first, _second = await _setup()
    try:
        group_id = uuid4()
        await ProjectDocumentOperationGroup.create(
            document_id=document.id, group_id=group_id, user_id=first.id
        )
        update_id = await _append(document, first, group_id)
        await ProjectDocumentUpdateArchive.create(
            document_id=document.id,
            from_update_id=update_id,
            to_update_id=update_id,
            storage_key="history/broken.jsonl.gz",
            row_count=1,
        )
        await ProjectDocumentYUpdate.filter(document_id=document.id).delete()

        with (
            patch.object(
                history,
                "check_project_access",
                AsyncMock(return_value=_access(project)),
            ),
            patch(
                "app.collab.sessions.read_archive_metadata",
                AsyncMock(return_value=None),
            ),
        ):
            with pytest.raises(BusinessError) as raised:
                await history.list_document_history_sessions(
                    project_id=project.id,
                    document_id=document.id,
                    before_id=None,
                    through_update_id=None,
                    limit=10,
                    current_user=first,
                )

        assert raised.value.code == ResponseCode.PROJECT_HISTORY_ARCHIVE_UNAVAILABLE
        assert raised.value.status_code == 503
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_history_sessions_hide_a_deleted_author_as_unknown():
    project, document, first, _second = await _setup()
    try:
        group_id = uuid4()
        await ProjectDocumentOperationGroup.create(
            document_id=document.id, group_id=group_id, user_id=first.id
        )
        await _append(document, first, group_id)
        await first.delete()

        with patch.object(
            history, "check_project_access", AsyncMock(return_value=_access(project))
        ):
            listed = await history.list_document_history_sessions(
                project_id=project.id,
                document_id=document.id,
                before_id=None,
                through_update_id=None,
                limit=10,
                current_user=first,
            )

        item = listed["data"]["items"][0]
        assert item["author"] is None
        assert item["author_verified"] is False
        assert item["attribution"] == "unknown"
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_history_sessions_end_records_a_normal_leave_and_rejects_foreign_groups():
    project, document, first, second = await _setup()
    try:
        first_group = uuid4()
        second_group = uuid4()
        await ProjectDocumentOperationGroup.create(
            document_id=document.id, group_id=first_group, user_id=first.id
        )
        await ProjectDocumentOperationGroup.create(
            document_id=document.id, group_id=second_group, user_id=second.id
        )
        await _append(document, first, first_group)

        with patch.object(
            history, "check_project_access", AsyncMock(return_value=_access(project))
        ):
            ended = await history.end_document_history_session(
                project_id=project.id,
                document_id=document.id,
                group_id=first_group,
                current_user=first,
            )
            listed = await history.list_document_history_sessions(
                project_id=project.id,
                document_id=document.id,
                before_id=None,
                through_update_id=None,
                limit=10,
                current_user=first,
            )

        assert ended["data"]["group_id"] == str(first_group)
        assert ended["data"]["ended_update_id"] == 1
        assert ended["data"]["ended_at"] is not None
        assert listed["data"]["items"][0]["status"] == "closed"
        assert listed["data"]["items"][0]["status_known"] is True

        # The second user owns the other group; the first user cannot end it.
        with patch.object(
            history, "check_project_access", AsyncMock(return_value=_access(project))
        ):
            with pytest.raises(BusinessError) as raised:
                await history.end_document_history_session(
                    project_id=project.id,
                    document_id=document.id,
                    group_id=second_group,
                    current_user=first,
                )

        assert raised.value.code == ResponseCode.PROJECT_HISTORY_SESSION_NOT_FOUND
        assert raised.value.status_code == 404
    finally:
        await Tortoise.close_connections()
