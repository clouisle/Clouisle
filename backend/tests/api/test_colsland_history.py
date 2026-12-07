import base64
from datetime import datetime, timedelta, timezone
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
    ProjectDocumentCheckpoint,
    ProjectDocumentUpdateArchive,
    ProjectDocumentVersionMarker,
    ProjectDocumentYUpdate,
)
from app.models.user import Team, User
from app.schemas.colsland import (
    ProjectDocumentRestoreRequest,
    ProjectDocumentVersionMarkerCreate,
    ProjectDocumentVersionMarkerUpdate,
)
from app.schemas.response import BusinessError, ResponseCode


async def _setup():
    await Tortoise.init(db_url="sqlite://:memory:", modules={"models": ["app.models"]})
    await Tortoise.generate_schemas()
    team = await Team.create(id=uuid4(), name=f"history_{uuid4().hex[:8]}")
    project = await Project.create(team_id=team.id, name="Launch")
    document = await ProjectDocument.create(project_id=project.id, title="Draft")
    user = await User.create(
        id=uuid4(),
        username=f"user_{uuid4().hex[:8]}",
        email=f"user_{uuid4().hex[:8]}@example.com",
        hashed_password="x",
    )
    return project, document, user


def _access(project):
    return SimpleNamespace(project=project, effective_role="owner")


def _insert(doc: Doc, text: str) -> bytes:
    fragment = doc.get("document-store", type=Text)
    state = doc.get_state()
    fragment.insert(len(fragment), text)
    return doc.get_update(state)


@pytest.mark.anyio
async def test_history_list_and_state_at_update():
    project, document, user = await _setup()
    try:
        source = Doc()
        group_id = uuid4()
        await append_update(
            document.id,
            _insert(source, "a"),
            source=YUpdateSource.LOCAL_TRANSACTION,
            author_id=user.id,
            operation_group_id=group_id,
        )
        await append_update(
            document.id,
            _insert(source, "b"),
            source=YUpdateSource.LOCAL_TRANSACTION,
            author_id=user.id,
            operation_group_id=group_id,
        )

        with patch.object(
            history, "check_project_access", AsyncMock(return_value=_access(project))
        ):
            listed = await history.list_document_history(
                project_id=project.id,
                document_id=document.id,
                before_id=None,
                limit=50,
                current_user=user,
            )
            response = await history.get_document_state_at(
                project_id=project.id,
                document_id=document.id,
                at="1",
                current_user=user,
            )
            latest = await history.get_document_state_at(
                project_id=project.id,
                document_id=document.id,
                at=None,
                current_user=user,
            )

        entries = listed["data"]["items"]
        assert [entry["id"] for entry in entries] == [2, 1]
        assert entries[0]["author"]["id"] == user.id
        assert [entry["operation_group_id"] for entry in entries] == [
            str(group_id),
            str(group_id),
        ]
        first = Doc()
        first.apply_update(response.body)
        assert first.get("document-store", type=Text).to_py() == "a"
        assert response.headers["x-history-update-id"] == "1"
        latest_doc = Doc()
        latest_doc.apply_update(latest.body)
        assert latest_doc.get("document-store", type=Text).to_py() == "ab"
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_history_stream_reports_provenance_and_keeps_legacy_rows_unknown():
    project, document, user = await _setup()
    try:
        source = Doc()
        await append_update(
            document.id,
            _insert(source, "a"),
            source=YUpdateSource.LOCAL_TRANSACTION,
            author_id=user.id,
        )
        # A plain sync update is never attributable, even with an author_id.
        await append_update(
            document.id,
            _insert(source, "b"),
            source=YUpdateSource.SYNC_UPDATE,
            author_id=user.id,
        )
        # Legacy rows have no provenance column at all.
        legacy_update = _insert(source, "c")
        await ProjectDocumentYUpdate.create(
            document_id=document.id,
            update=legacy_update,
            author_id=user.id,
            byte_size=len(legacy_update),
        )

        with patch.object(
            history, "check_project_access", AsyncMock(return_value=_access(project))
        ):
            page = await history.stream_document_history_updates(
                project_id=project.id,
                document_id=document.id,
                after_id=0,
                through_id=None,
                limit=10,
                current_user=user,
            )
            tail = await history.stream_document_history_updates(
                project_id=project.id,
                document_id=document.id,
                after_id=1,
                through_id=2,
                limit=10,
                current_user=user,
            )

        items = page["data"]["items"]
        assert [item["id"] for item in items] == [1, 2, 3]
        assert items[0]["author_verified"] is True
        assert items[0]["author"]["id"] == user.id
        assert items[0]["attribution"] == "client_declared"
        assert items[0]["source"] == "local_transaction"
        assert items[1]["author"] is None
        assert items[1]["author_verified"] is False
        assert items[1]["attribution"] == "unknown"
        assert items[1]["source"] == "sync_update"
        assert items[1]["operation_group_id"] is None
        assert items[2]["author"] is None
        assert items[2]["author_verified"] is False
        assert items[2]["source"] == "legacy"
        assert items[2]["operation_group_id"] is None

        # The stream must be replayable in order.
        rebuilt = Doc()
        for item in items:
            rebuilt.apply_update(base64.b64decode(item["update"]))
        assert rebuilt.get("document-store", type=Text).to_py() == "abc"

        assert page["data"]["through_update_id"] == 3
        assert page["data"]["has_more"] is False
        assert [item["id"] for item in tail["data"]["items"]] == [2]
        assert tail["data"]["through_update_id"] == 2
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_state_at_timestamp_returns_the_state_as_of_that_time():
    project, document, user = await _setup()
    try:
        await append_update(
            document.id,
            _insert(Doc(), "first"),
            source=YUpdateSource.LOCAL_TRANSACTION,
            author_id=user.id,
        )
        row = await ProjectDocumentYUpdate.filter(document_id=document.id).first()
        assert row is not None
        cutoff = row.created_at + timedelta(microseconds=1)
        with patch.object(
            history, "check_project_access", AsyncMock(return_value=_access(project))
        ):
            response = await history.get_document_state_at(
                project_id=project.id,
                document_id=document.id,
                at=(cutoff.isoformat()),
                current_user=user,
            )
        assert response.headers["x-history-update-id"] == "1"
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_marker_create_rename_and_delete():
    project, document, user = await _setup()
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
            created = await history.create_version_marker(
                request=None,
                project_id=project.id,
                document_id=document.id,
                body=ProjectDocumentVersionMarkerCreate(name="Launch copy"),
                current_user=user,
            )
            marker_id = created["data"]["id"]
            checkpoints = await history.list_document_checkpoints(
                project_id=project.id,
                document_id=document.id,
                before_id=None,
                limit=30,
                current_user=user,
            )
            renamed = await history.rename_version_marker(
                request=None,
                project_id=project.id,
                document_id=document.id,
                marker_id=marker_id,
                body=ProjectDocumentVersionMarkerUpdate(name="Renamed"),
                current_user=user,
            )
            deleted = await history.delete_version_marker(
                request=None,
                project_id=project.id,
                document_id=document.id,
                marker_id=marker_id,
                current_user=user,
            )

        assert created["data"]["through_update_id"] == 1
        assert created["data"]["checkpoint_id"] is not None
        assert checkpoints["data"][0]["editor_ids"] == []
        assert checkpoints["data"][0]["editors_verified"] is False
        assert renamed["data"]["name"] == "Renamed"
        assert deleted["data"]["id"] == marker_id
        assert (
            await ProjectDocumentVersionMarker.filter(document_id=document.id).count()
            == 0
        )
        assert await ProjectDocumentYUpdate.filter(document_id=document.id).count() == 1
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_restore_records_the_target_and_keeps_the_log():
    project, document, user = await _setup()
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
            result = await history.record_document_restore(
                request=None,
                project_id=project.id,
                document_id=document.id,
                body=ProjectDocumentRestoreRequest(through_update_id=1),
                current_user=user,
            )
        assert result["data"]["through_update_id"] == 1
        assert await ProjectDocumentYUpdate.filter(document_id=document.id).count() == 1
    finally:
        await Tortoise.close_connections()


def _archive_records(updates: list[bytes], *, author_id, group_id) -> list[dict]:
    created_at = datetime.now(timezone.utc).isoformat()
    return [
        {
            "id": index,
            "author_id": str(author_id),
            "source": YUpdateSource.LOCAL_TRANSACTION.value,
            "client_id": None,
            "client_ids": [],
            "update_hash": None,
            "operation_id": None,
            "operation_conflict": False,
            "operation_group_id": str(group_id),
            "byte_size": len(update),
            "created_at": created_at,
            "update": base64.b64encode(update).decode("ascii"),
        }
        for index, update in enumerate(updates, start=1)
    ]


@pytest.mark.anyio
async def test_history_endpoints_page_and_pin_archived_rows():
    project, document, user = await _setup()
    try:
        source = Doc()
        updates = [_insert(source, "a"), _insert(source, "b")]
        group_id = uuid4()
        records = _archive_records(updates, author_id=user.id, group_id=group_id)
        await ProjectDocumentUpdateArchive.create(
            document_id=document.id,
            from_update_id=1,
            to_update_id=2,
            storage_key="document-history/test.jsonl.gz",
            size_bytes=1,
            row_count=2,
        )

        with (
            patch(
                "app.collab.store._read_archive_records",
                AsyncMock(return_value=records),
            ),
            patch.object(
                history,
                "check_project_access",
                AsyncMock(return_value=_access(project)),
            ),
            patch.object(history.AuditLogService, "log", AsyncMock()),
        ):
            listed = await history.list_document_history(
                project_id=project.id,
                document_id=document.id,
                before_id=None,
                limit=1,
                current_user=user,
            )
            older = await history.list_document_history(
                project_id=project.id,
                document_id=document.id,
                before_id=2,
                limit=10,
                current_user=user,
            )
            newest = await history.resolve_history_target(
                project_id=project.id,
                document_id=document.id,
                at=None,
                current_user=user,
            )
            pinned = await history.resolve_history_target(
                project_id=project.id,
                document_id=document.id,
                at="1",
                current_user=user,
            )
            marker = await history.create_version_marker(
                request=None,
                project_id=project.id,
                document_id=document.id,
                body=ProjectDocumentVersionMarkerCreate(name="Archived"),
                current_user=user,
            )

        assert [item["id"] for item in listed["data"]["items"]] == [2]
        assert listed["data"]["total"] == 2
        assert [item["id"] for item in older["data"]["items"]] == [1]
        assert listed["data"]["items"][0]["operation_group_id"] == str(group_id)
        assert newest["data"]["through_update_id"] == 2
        assert pinned["data"]["through_update_id"] == 1
        assert marker["data"]["through_update_id"] == 2
        assert marker["data"]["checkpoint_id"] is not None
        checkpoint = await ProjectDocumentCheckpoint.filter(
            document_id=document.id, through_update_id=2
        ).first()
        assert checkpoint is not None
        rebuilt = Doc()
        rebuilt.apply_update(bytes(checkpoint.state))
        assert rebuilt.get("document-store", type=Text).to_py() == "ab"
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_unreadable_history_archive_is_an_explicit_error():
    project, document, user = await _setup()
    try:
        await ProjectDocumentUpdateArchive.create(
            document_id=document.id,
            from_update_id=1,
            to_update_id=2,
            storage_key="document-history/missing.jsonl.gz",
            size_bytes=1,
            row_count=2,
        )
        with (
            patch(
                "app.collab.store._read_archive_records",
                AsyncMock(return_value=None),
            ),
            patch.object(
                history,
                "check_project_access",
                AsyncMock(return_value=_access(project)),
            ),
        ):
            with pytest.raises(BusinessError) as page_error:
                await history.list_document_history(
                    project_id=project.id,
                    document_id=document.id,
                    before_id=None,
                    limit=10,
                    current_user=user,
                )
            with pytest.raises(BusinessError) as target_error:
                await history.resolve_history_target(
                    project_id=project.id,
                    document_id=document.id,
                    at="2020-01-01T00:00:00+00:00",
                    current_user=user,
                )

        expected = ResponseCode.PROJECT_HISTORY_ARCHIVE_UNAVAILABLE
        assert page_error.value.code == expected
        assert page_error.value.status_code == 503
        assert target_error.value.code == expected
    finally:
        await Tortoise.close_connections()
