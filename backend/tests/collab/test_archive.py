from datetime import timedelta
from uuid import uuid4

import pytest
from pycrdt import Doc, Text
from tortoise import Tortoise

from app.collab.protocol import YUpdateSource
from app.collab.store import (
    HistoryArchiveUnavailable,
    append_update,
    build_state,
    build_state_at,
    count_history_rows,
    create_checkpoint,
    latest_available_update_id,
    latest_update_id,
    latest_update_id_at,
    load_history_page,
    load_history_page_desc,
    resolve_history_attribution,
    update_exists,
)
from app.models.colsland import (
    Project,
    ProjectDocument,
    ProjectDocumentUpdateArchive,
    ProjectDocumentYUpdate,
)
from app.models.site_setting import SiteSetting
from app.models.user import Team, User
from app.services.upload_storage import LocalUploadStorage
from app.tasks import document_history


def _insert(doc: Doc, text: str) -> bytes:
    fragment = doc.get("document-store", type=Text)
    state = doc.get_state()
    fragment.insert(len(fragment), text)
    return doc.get_update(state)


async def _setup(tmp_path):
    await Tortoise.init(
        db_url=f"sqlite://{tmp_path}/archive.db", modules={"models": ["app.models"]}
    )
    await Tortoise.generate_schemas()
    team = await Team.create(id=uuid4(), name=f"archive_{uuid4().hex[:8]}")
    project = await Project.create(team_id=team.id, name="Launch")
    document = await ProjectDocument.create(project_id=project.id, title="Draft")
    user = await User.create(
        id=uuid4(),
        username=f"user_{uuid4().hex[:8]}",
        email=f"user_{uuid4().hex[:8]}@example.com",
        hashed_password="x",
    )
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
    return project, document, user, source, group_id


@pytest.mark.anyio
async def test_retention_archives_rows_and_replay_still_rebuilds_state(
    tmp_path, monkeypatch
):
    project, document, user, source, group_id = await _setup(tmp_path)
    try:
        await create_checkpoint(document.id, force=True)
        from app.core.timezone import now_utc

        await ProjectDocumentYUpdate.filter(document_id=document.id).update(
            created_at=now_utc() - timedelta(days=400)
        )
        await SiteSetting.set_value(
            "document_history_retention_days", 365, value_type="int"
        )
        await SiteSetting.set_value(
            "document_history_archive_enabled", True, value_type="bool"
        )

        storage = LocalUploadStorage(tmp_path)

        async def fake_storage(_root):
            return storage

        monkeypatch.setattr(
            "app.services.upload_storage.get_upload_storage_backend", fake_storage
        )
        result = await document_history._archive_document_history()

        assert result["archived"] == 2
        assert await ProjectDocumentYUpdate.filter(document_id=document.id).count() == 0
        archive = await ProjectDocumentUpdateArchive.filter(
            document_id=document.id
        ).first()
        assert archive is not None
        assert await storage.exists(archive.storage_key)
        state, _last = await build_state(document.id)
        rebuilt = Doc()
        rebuilt.apply_update(state)
        assert rebuilt.get_state() == source.get_state()

        # Archived events keep their provenance for the history stream.
        page = await load_history_page(document.id, after_id=0, limit=10)
        resolved = await resolve_history_attribution(document.id, page.items)
        assert [item.row.id for item in resolved] == [1, 2]
        assert all(item.attribution == "client_declared" for item in resolved)
        assert all(item.author_id == user.id for item in resolved)
        assert all(item.row.update_hash for item in resolved)
        # The logical editing session survives retention.
        assert all(item.row.operation_group_id == group_id for item in resolved)

        # Newest-first pagination is merged across hot rows and archives.
        newest = await load_history_page_desc(document.id, limit=1)
        assert [row.id for row in newest.items] == [2]
        assert newest.has_more is True
        assert newest.total == 2
        second = await load_history_page_desc(document.id, before_id=2, limit=1)
        assert [row.id for row in second.items] == [1]
        assert second.has_more is False
        assert second.total == 2
        assert await count_history_rows(document.id) == 2
        assert await latest_available_update_id(document.id) == 2
        assert await latest_update_id(document.id) is None
        assert await update_exists(document.id, 2) is True
        assert await update_exists(document.id, 99) is False

        # A marker pinned to an archived update rebuilds the real state from
        # the archive instead of an empty hot log.
        archived_checkpoint = await create_checkpoint(
            document.id,
            force=True,
            through_id=1,
            reason="marker",
            strict=True,
        )
        assert archived_checkpoint is not None
        assert archived_checkpoint.through_update_id == 1
        checkpoint_doc = Doc()
        checkpoint_doc.apply_update(bytes(archived_checkpoint.state))
        assert checkpoint_doc.get("document-store", type=Text).to_py() == "a"

        # Timestamp resolution sees archived rows, not just the hot log.
        now = now_utc()
        assert await latest_update_id_at(document.id, now) == 2
        assert await latest_update_id_at(document.id, now - timedelta(days=401)) is None
        archived_state, archived_through = await build_state_at(
            document.id, now - timedelta(days=399)
        )
        assert archived_through == 2
        archived_doc = Doc()
        archived_doc.apply_update(archived_state)
        assert archived_doc.get_state() == source.get_state()

        # An unreadable archive is a gap, and the page must fail safe.
        async def broken_read(_key):
            raise OSError("archive offline")

        monkeypatch.setattr(storage, "read", broken_read)
        # A page that needs the archive fails loudly instead of pretending the
        # history ended there.
        with pytest.raises(HistoryArchiveUnavailable):
            await load_history_page_desc(document.id, limit=10)
        # A persisted row count still answers the total without reading the
        # object, but a legacy segment without one must not fake a total.
        assert await count_history_rows(document.id) == 2
        await ProjectDocumentUpdateArchive.filter(document_id=document.id).update(
            row_count=None
        )
        with pytest.raises(HistoryArchiveUnavailable):
            await count_history_rows(document.id)
        broken_page = await load_history_page(document.id, after_id=0, limit=10)
        assert broken_page.archive_complete is False
        assert broken_page.missing_ranges == [{"from_update_id": 1, "to_update_id": 2}]
        # Whatever rows are still readable in a partially unreadable range
        # must come back unattributed (the API passes this flag whenever
        # archive_complete is false).
        broken_resolved = await resolve_history_attribution(
            document.id, page.items, force_unknown=True
        )
        assert [item.attribution for item in broken_resolved] == [
            "unknown",
            "unknown",
        ]
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_retention_without_archive_deletes_only_checkpointed_rows(
    tmp_path, monkeypatch
):
    project, document, user, source, _group_id = await _setup(tmp_path)
    try:
        await create_checkpoint(document.id, force=True)
        from app.core.timezone import now_utc

        await ProjectDocumentYUpdate.filter(document_id=document.id).update(
            created_at=now_utc() - timedelta(days=400)
        )
        await SiteSetting.set_value(
            "document_history_retention_days", 365, value_type="int"
        )
        await SiteSetting.set_value(
            "document_history_archive_enabled", False, value_type="bool"
        )

        result = await document_history._archive_document_history()

        assert result["deleted"] == 2
        assert (
            await ProjectDocumentUpdateArchive.filter(document_id=document.id).count()
            == 0
        )
        state, _last = await build_state(document.id)
        rebuilt = Doc()
        rebuilt.apply_update(state)
        assert rebuilt.get_state() == source.get_state()
    finally:
        await Tortoise.close_connections()
