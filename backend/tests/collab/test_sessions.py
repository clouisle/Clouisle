"""Behavior tests for edit-session aggregation over the raw update log."""

import asyncio
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import pytest
from pycrdt import Doc, Text
from tortoise import Tortoise

from app.collab import store as collab_store
from app.collab.protocol import YUpdateSource
from app.collab.sessions import (
    STATUS_CLOSED,
    STATUS_OPEN,
    STATUS_UNKNOWN,
    load_edit_sessions,
)
from app.collab.store import (
    HistoryArchiveUnavailable,
    append_update,
    end_operation_group,
)
from app.models.colsland import (
    Project,
    ProjectDocument,
    ProjectDocumentOperationGroup,
    ProjectDocumentUpdateActor,
    ProjectDocumentUpdateArchive,
    ProjectDocumentVersionMarker,
    ProjectDocumentYUpdate,
)
from app.models.user import Team, User


async def _init_db() -> None:
    await Tortoise.init(db_url="sqlite://:memory:", modules={"models": ["app.models"]})
    await Tortoise.generate_schemas()


async def _create_document() -> tuple[ProjectDocument, User, User]:
    team = await Team.create(name="Sessions team")
    project = await Project.create(team_id=team.id, name="Launch")
    document = await ProjectDocument.create(project_id=project.id, title="Draft")
    first = await User.create(
        username=f"first_{uuid4().hex[:8]}",
        email=f"first_{uuid4().hex[:8]}@example.com",
        hashed_password="x",
    )
    second = await User.create(
        username=f"second_{uuid4().hex[:8]}",
        email=f"second_{uuid4().hex[:8]}@example.com",
        hashed_password="x",
    )
    return document, first, second


async def _claim(document: ProjectDocument, group_id, user: User) -> None:
    await ProjectDocumentOperationGroup.create(
        document_id=document.id, group_id=group_id, user_id=user.id
    )


def _yjs_payload(label: str) -> bytes:
    """A real v1 update; the write fence refuses opaque placeholder bytes."""
    doc = Doc()
    text = doc.get("document-store", type=Text)
    text.insert(0, label)
    return doc.get_update()


async def _append(
    document: ProjectDocument,
    *,
    author: User | None,
    group_id=None,
    source: YUpdateSource = YUpdateSource.LOCAL_TRANSACTION,
    payload: bytes | None = None,
    client_id: int | None = None,
) -> int:
    update = payload if payload is not None else _yjs_payload(uuid4().hex)
    await append_update(
        document.id,
        update,
        source=source,
        author_id=author.id if author is not None else None,
        client_ids=[client_id] if client_id is not None else [uuid4().int % 10**9],
        operation_group_id=group_id,
    )
    row = (
        await ProjectDocumentYUpdate.filter(document_id=document.id)
        .order_by("-id")
        .first()
    )
    assert row is not None
    return row.id


async def _set_created_at(update_id: int, value: datetime) -> None:
    await ProjectDocumentYUpdate.filter(id=update_id).update(created_at=value)


@pytest.mark.anyio
async def test_sessions_collapse_continuous_edits_without_swallowing_others():
    await _init_db()
    try:
        document, first, second = await _create_document()
        first_group = uuid4()
        second_group = uuid4()
        await _claim(document, first_group, first)
        await _claim(document, second_group, second)

        # Interleaved rows: the two authors' ids must never merge.
        await _append(document, author=first, group_id=first_group)
        await _append(document, author=first, group_id=first_group)
        await _append(document, author=second, group_id=second_group)
        await _append(document, author=None, source=YUpdateSource.SYNC_UPDATE)
        await _append(document, author=first, group_id=first_group)

        page = await load_edit_sessions(document.id, limit=10)

        # The plain sync relay is a transport artifact, never a user session.
        assert page.total == 2
        by_end = {session.end_update_id: session for session in page.items}
        assert set(by_end) == {3, 5}

        first_session = by_end[5]
        assert first_session.operation_group_id == first_group
        assert first_session.author_id == first.id
        assert first_session.start_update_id == 1
        assert first_session.update_count == 3
        assert first_session.legacy is False
        assert first_session.attribution == "client_declared"
        assert first_session.parts == 1
        assert first_session.status == STATUS_OPEN

        second_session = by_end[3]
        assert second_session.operation_group_id == second_group
        assert second_session.author_id == second.id
        assert second_session.update_count == 1
        assert second_session.status == STATUS_UNKNOWN

        # A sync relay carries no operation of its own, so it is not listed.
        assert 4 not in by_end
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_sessions_ignore_reconnect_sync_content_rows():
    await _init_db()
    try:
        document, first, _second = await _create_document()
        group_id = uuid4()
        await _claim(document, group_id, first)
        await _append(document, author=first, group_id=group_id)
        # Every (re)connect re-sends the client's state as a sync payload. The
        # log keeps those rows for replay, but they repeat content the document
        # already has, so they are not an "unknown editor" history record.
        await _append(document, author=None, source=YUpdateSource.SYNC_CONTENT)
        await _append(document, author=None, source=YUpdateSource.SYNC_CONTENT)

        page = await load_edit_sessions(document.id, limit=10)

        assert page.total == 1
        assert [session.end_update_id for session in page.items] == [1]
        # A trailing transport row still moves the document head, so the newest
        # real session remains the open one instead of degrading to unknown.
        assert page.items[0].status == STATUS_OPEN
        assert page.latest_update_id == 3
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_sessions_keep_one_group_across_a_reconnect_retransmit():
    await _init_db()
    try:
        document, first, second = await _create_document()
        group_id = uuid4()
        second_group = uuid4()
        await _claim(document, group_id, first)
        await _claim(document, second_group, second)
        await _append(document, author=first, group_id=group_id)
        await _append(document, author=first, group_id=group_id)
        # A short disconnect does not end the session: the client retransmits
        # pending frames with the original group after reconnecting.
        await _append(document, author=second, group_id=second_group)
        await _append(document, author=first, group_id=group_id)

        page = await load_edit_sessions(document.id, limit=10)

        assert page.total == 2
        owner_session = next(
            session for session in page.items if session.author_id == first.id
        )
        assert owner_session.operation_group_id == group_id
        assert (owner_session.start_update_id, owner_session.end_update_id) == (1, 4)
        assert owner_session.update_count == 3
        assert owner_session.status == STATUS_OPEN
        other_session = next(
            session for session in page.items if session.author_id == second.id
        )
        assert other_session.start_update_id == 3
        assert other_session.end_update_id == 3
        assert other_session.update_count == 1
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_sessions_separate_two_visits_by_the_same_author():
    await _init_db()
    try:
        document, first, _second = await _create_document()
        first_visit = uuid4()
        second_visit = uuid4()
        await _claim(document, first_visit, first)
        await _claim(document, second_visit, first)
        await _append(document, author=first, group_id=first_visit)
        await _append(document, author=first, group_id=first_visit)
        await _append(document, author=first, group_id=second_visit)
        await _append(document, author=first, group_id=second_visit)

        page = await load_edit_sessions(document.id, limit=10)

        assert page.total == 2
        newest, previous = page.items
        assert newest.operation_group_id == second_visit
        assert (newest.start_update_id, newest.end_update_id) == (3, 4)
        assert newest.status == STATUS_OPEN
        assert previous.operation_group_id == first_visit
        assert (previous.start_update_id, previous.end_update_id) == (1, 2)
        # The author opened a later visit, so the earlier one is proven ended
        # even though the two groups never overlap in the log.
        assert previous.status == STATUS_CLOSED
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_sessions_close_only_on_an_explicit_leave_event():
    await _init_db()
    try:
        document, first, second = await _create_document()
        group_id = uuid4()
        await _claim(document, group_id, first)
        await _append(document, author=first, group_id=group_id)
        await _append(document, author=first, group_id=group_id)

        # Without a leave event the newest session is never claimed closed.
        before = await load_edit_sessions(document.id, limit=10)
        assert before.items[0].status == STATUS_OPEN

        ended = await end_operation_group(document.id, group_id, first.id)
        assert ended is not None
        assert ended.ended_update_id == 2
        assert ended.ended_at is not None

        after = await load_edit_sessions(document.id, limit=10)
        assert after.items[0].status == STATUS_CLOSED
        assert after.items[0].status_known is True

        # A row persisted after the end (reconnect retransmit or a delayed
        # offline flush) falls beyond ended_update_id: the session resumes
        # instead of staying hidden under a stale close event.
        await _append(document, author=first, group_id=group_id)
        resumed = await load_edit_sessions(document.id, limit=10)
        assert resumed.items[0].end_update_id == 3
        assert resumed.items[0].status == STATUS_OPEN

        # If the resumed session is no longer the log tail, the stale end is
        # still not treated as closed; its state is simply undetermined.
        await _append(document, author=second, group_id=uuid4())
        stale = await load_edit_sessions(document.id, limit=10)
        first_session = next(
            session for session in stale.items if session.author_id == first.id
        )
        assert first_session.status == STATUS_UNKNOWN
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_sessions_end_event_never_closes_another_users_group():
    await _init_db()
    try:
        document, first, second = await _create_document()
        group_id = uuid4()
        await _claim(document, group_id, second)
        await _append(document, author=second, group_id=group_id)

        # The group exists but belongs to somebody else.
        assert await end_operation_group(document.id, group_id, first.id) is None
        # A group id that was never claimed cannot be closed either.
        assert await end_operation_group(document.id, uuid4(), first.id) is None

        page = await load_edit_sessions(document.id, limit=10)
        assert page.items[0].status != STATUS_CLOSED
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_end_operation_group_keeps_the_highest_end_out_of_order():
    await _init_db()
    try:
        document, first, _second = await _create_document()
        group_id = uuid4()
        await _claim(document, group_id, first)
        await _append(document, author=first, group_id=group_id)

        # A newer end arrives first, then a stale retry recomputes an older
        # update id. The conditional UPDATE must keep the newer one.
        with patch.object(
            collab_store, "group_latest_update_id", AsyncMock(return_value=10)
        ):
            newest = await end_operation_group(document.id, group_id, first.id)
        with patch.object(
            collab_store, "group_latest_update_id", AsyncMock(return_value=5)
        ):
            stale = await end_operation_group(document.id, group_id, first.id)

        assert newest is not None and newest.ended_update_id == 10
        assert stale is not None and stale.ended_update_id == 10
        saved = await ProjectDocumentOperationGroup.filter(
            document_id=document.id, group_id=group_id
        ).first()
        assert saved is not None and saved.ended_update_id == 10
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_end_operation_group_concurrent_calls_never_regress():
    await _init_db()
    try:
        document, first, _second = await _create_document()
        group_id = uuid4()
        await _claim(document, group_id, first)
        await _append(document, author=first, group_id=group_id)

        # Whichever coroutine runs first, the final recorded end is the
        # maximum of the two, and neither result can exceed the saved value.
        with patch.object(
            collab_store,
            "group_latest_update_id",
            AsyncMock(side_effect=[10, 5]),
        ):
            results = await asyncio.gather(
                end_operation_group(document.id, group_id, first.id),
                end_operation_group(document.id, group_id, first.id),
            )

        assert all(result is not None for result in results)
        saved = await ProjectDocumentOperationGroup.filter(
            document_id=document.id, group_id=group_id
        ).first()
        assert saved is not None and saved.ended_update_id == 10
        assert all(result.ended_update_id in (5, 10) for result in results if result)

        # A stale retry after both calls observes the highest persisted value.
        with patch.object(
            collab_store, "group_latest_update_id", AsyncMock(return_value=5)
        ):
            retry = await end_operation_group(document.id, group_id, first.id)
        assert retry is not None and retry.ended_update_id == 10
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_retransmit_after_explicit_end_does_not_reopen_the_session():
    await _init_db()
    try:
        document, first, _second = await _create_document()
        group_id = uuid4()
        await _claim(document, group_id, first)
        payload = _yjs_payload("pending-frame-from-the-socket")

        await append_update(
            document.id,
            payload,
            source=YUpdateSource.LOCAL_TRANSACTION,
            author_id=first.id,
            client_ids=[4242],
            operation_group_id=group_id,
        )
        row = await ProjectDocumentYUpdate.filter(document_id=document.id).first()
        assert row is not None
        first_id = row.id
        ended = await end_operation_group(document.id, group_id, first.id)
        assert ended is not None and ended.ended_update_id == first_id

        # The client flushes the same pending frame after reconnecting.
        await append_update(
            document.id,
            payload,
            source=YUpdateSource.LOCAL_TRANSACTION,
            author_id=first.id,
            client_ids=[4242],
            operation_group_id=group_id,
        )

        rows = await ProjectDocumentYUpdate.filter(document_id=document.id)
        assert [item.id for item in rows] == [first_id]
        page = await load_edit_sessions(document.id, limit=10)
        session = page.items[0]
        assert session.update_count == 1
        assert session.end_update_id == first_id
        assert session.status == STATUS_CLOSED
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_retransmit_is_deduped_by_the_archive_surviving_actor():
    await _init_db()
    try:
        document, first, _second = await _create_document()
        group_id = uuid4()
        await _claim(document, group_id, first)
        payload = _yjs_payload("already-archived-frame")

        await append_update(
            document.id,
            payload,
            source=YUpdateSource.LOCAL_TRANSACTION,
            author_id=first.id,
            client_ids=[5151],
            operation_group_id=group_id,
        )
        assert (
            await ProjectDocumentUpdateActor.filter(document_id=document.id).count()
            == 1
        )
        # Retention moved the hot row to cold storage; the actor row survives.
        await ProjectDocumentYUpdate.filter(document_id=document.id).delete()

        await append_update(
            document.id,
            payload,
            source=YUpdateSource.LOCAL_TRANSACTION,
            author_id=first.id,
            client_ids=[5151],
            operation_group_id=group_id,
        )

        assert await ProjectDocumentYUpdate.filter(document_id=document.id).count() == 0
        assert (
            await ProjectDocumentUpdateActor.filter(document_id=document.id).count()
            == 1
        )
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_concurrent_retransmits_insert_exactly_one_row():
    await _init_db()
    try:
        document, first, _second = await _create_document()
        group_id = uuid4()
        await _claim(document, group_id, first)
        payload = _yjs_payload("same-frame-in-flight")

        await asyncio.gather(
            *[
                append_update(
                    document.id,
                    payload,
                    source=YUpdateSource.LOCAL_TRANSACTION,
                    author_id=first.id,
                    client_ids=[6161],
                    operation_group_id=group_id,
                )
                for _ in range(4)
            ]
        )

        rows = await ProjectDocumentYUpdate.filter(document_id=document.id)
        assert len(rows) == 1
        assert rows[0].operation_conflict is False
        assert (
            await ProjectDocumentUpdateActor.filter(document_id=document.id).count()
            == 1
        )
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_sessions_split_at_a_named_version_boundary():
    await _init_db()
    try:
        document, first, _second = await _create_document()
        group_id = uuid4()
        await _claim(document, group_id, first)
        await _append(document, author=first, group_id=group_id)
        await _append(document, author=first, group_id=group_id)
        marker_end = await _append(document, author=first, group_id=group_id)
        await ProjectDocumentVersionMarker.create(
            document_id=document.id,
            through_update_id=marker_end,
            name="Chapter 1",
        )
        await _append(document, author=first, group_id=group_id)

        page = await load_edit_sessions(document.id, limit=10)

        assert [session.end_update_id for session in page.items] == [4, 3]
        # Items are newest first: part 2 (end 4) precedes part 1 (end 3).
        newest, older = page.items
        assert (older.start_update_id, older.end_update_id) == (1, 3)
        assert (older.part, older.parts) == (1, 2)
        assert older.boundaries == ("marker",)
        assert (newest.start_update_id, newest.end_update_id) == (4, 4)
        assert (newest.part, newest.parts) == (2, 2)
        assert newest.boundaries == ()
        assert newest.status == STATUS_OPEN
        assert older.status == STATUS_CLOSED
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_sessions_degrade_legacy_rows_to_author_buckets():
    await _init_db()
    try:
        document, first, second = await _create_document()
        base = datetime(2026, 1, 2, 10, 0, tzinfo=timezone.utc)

        first_row = await _append(document, author=first)
        second_row = await _append(document, author=first)
        other_row = await _append(document, author=second)
        unknown_row = await _append(
            document, author=None, source=YUpdateSource.SYNC_UPDATE
        )

        # Same author, inside one five-minute bucket -> one degraded session.
        await _set_created_at(first_row, base)
        await _set_created_at(second_row, base + timedelta(minutes=2))
        # A different author in the same window is a separate session.
        await _set_created_at(other_row, base + timedelta(minutes=1))
        await _set_created_at(unknown_row, base + timedelta(minutes=1))

        page = await load_edit_sessions(document.id, limit=10)

        # The plain sync relay row is transport, not an editable operation.
        assert page.total == 2
        by_author = {session.author_id: session for session in page.items}
        assert set(by_author) == {first.id, second.id}
        first_session = by_author[first.id]
        assert first_session.legacy is True
        assert first_session.operation_group_id is None
        assert first_session.start_update_id == first_row
        assert first_session.end_update_id == second_row
        assert first_session.update_count == 2
        assert by_author[second.id].update_count == 1

        # A long pause inside the same author's edits starts a new bucket.
        third_row = await _append(document, author=first)
        await _set_created_at(third_row, base + timedelta(minutes=11))
        later = await load_edit_sessions(document.id, limit=10)
        assert later.total == 3
        first_sessions = [
            session for session in later.items if session.author_id == first.id
        ]
        assert len(first_sessions) == 2
        assert {session.end_update_id for session in first_sessions} == {
            second_row,
            third_row,
        }
        older = next(
            session for session in first_sessions if session.end_update_id == second_row
        )
        newest = next(
            session for session in first_sessions if session.end_update_id == third_row
        )
        # The author demonstrably started a later bucket, so the old one is
        # provably finished.
        assert older.status == STATUS_CLOSED
        assert older.status_known is True
        # The author's last session holds the document tail.
        assert newest.status == STATUS_OPEN
        # Another author's edits later in the log do not prove this author
        # left, so the state stays undetermined instead of being called closed.
        second_sessions = [
            session for session in later.items if session.author_id == second.id
        ]
        assert [session.status for session in second_sessions] == [STATUS_UNKNOWN]
        assert second_sessions[0].status_known is False
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_sessions_never_attach_a_row_to_another_users_claim():
    await _init_db()
    try:
        document, first, second = await _create_document()
        group_id = uuid4()
        # The durable claim belongs to the second user, but the stored row is
        # authored by the first (a racing client or corrupted legacy write).
        await _claim(document, group_id, second)
        await _append(document, author=first, group_id=group_id)

        page = await load_edit_sessions(document.id, limit=10)

        assert page.total == 1
        session = page.items[0]
        # The row is verified for its real author, but the group is not his,
        # so it degrades to a legacy bucket instead of joining the claimant.
        assert session.author_id == first.id
        assert session.operation_group_id is None
        assert session.legacy is True
        assert all(item.author_id != second.id for item in page.items)
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_sessions_withhold_ambiguous_operations_from_the_author():
    await _init_db()
    try:
        document, first, second = await _create_document()
        first_group = uuid4()
        await _claim(document, first_group, first)
        # Byte-identical operations from two senders cannot be credited to
        # either one.
        shared_update = _yjs_payload("identical-delete-set")
        await _append(
            document, author=first, group_id=first_group, payload=shared_update
        )
        await _append(document, author=second, payload=shared_update)

        # The author-scoped retransmission dedupe must not swallow the second
        # sender: both rows exist and both are marked ambiguous.
        rows = await ProjectDocumentYUpdate.filter(document_id=document.id)
        assert len(rows) == 2
        assert all(row.operation_conflict for row in rows)
        assert {row.author_id for row in rows} == {first.id, second.id}

        page = await load_edit_sessions(document.id, limit=10)

        assert page.total == 2
        assert all(session.author_id is None for session in page.items)
        assert all(session.attribution == "unknown" for session in page.items)
        assert all(session.operation_group_id is None for session in page.items)
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_sessions_merge_archived_rows_and_fail_on_unreadable_archive(
    monkeypatch,
):
    await _init_db()
    try:
        document, first, _second = await _create_document()
        group_id = uuid4()
        await _claim(document, group_id, first)
        first_id = await _append(document, author=first, group_id=group_id)
        second_id = await _append(document, author=first, group_id=group_id)
        rows = await ProjectDocumentYUpdate.filter(document_id=document.id).order_by(
            "id"
        )
        archived = list(rows)
        await ProjectDocumentUpdateArchive.create(
            document_id=document.id,
            from_update_id=first_id,
            to_update_id=second_id,
            storage_key="history/test.jsonl.gz",
            row_count=2,
        )
        await ProjectDocumentYUpdate.filter(document_id=document.id).delete()

        async def metadata(_archive):
            return [
                {
                    "id": row.id,
                    "author_id": str(row.author_id),
                    "source": row.source,
                    "operation_group_id": str(row.operation_group_id),
                    "update_hash": row.update_hash,
                    "byte_size": row.byte_size,
                    "created_at": row.created_at.isoformat(),
                    "operation_conflict": row.operation_conflict,
                }
                for row in archived
            ]

        monkeypatch.setattr("app.collab.sessions.read_archive_metadata", metadata)
        page = await load_edit_sessions(document.id, limit=10)
        assert page.total == 1
        session = page.items[0]
        assert (session.start_update_id, session.end_update_id) == (
            first_id,
            second_id,
        )
        assert session.author_id == first.id
        assert session.update_count == 2

        async def broken(_archive):
            return None

        monkeypatch.setattr("app.collab.sessions.read_archive_metadata", broken)
        with pytest.raises(HistoryArchiveUnavailable):
            await load_edit_sessions(document.id, limit=10)
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_sessions_paginate_by_unique_end_id_and_pin_the_snapshot():
    await _init_db()
    try:
        document, first, second = await _create_document()
        first_group = uuid4()
        second_group = uuid4()
        await _claim(document, first_group, first)
        await _claim(document, second_group, second)
        await _append(document, author=first, group_id=first_group)
        await _append(document, author=first, group_id=first_group)
        await _append(document, author=second, group_id=second_group)
        pinned = await load_edit_sessions(document.id, limit=10)
        snapshot = pinned.through_update_id
        assert snapshot == 3

        first_page = await load_edit_sessions(
            document.id, through_update_id=snapshot, limit=1
        )
        assert [session.end_update_id for session in first_page.items] == [3]
        assert first_page.has_more is True
        assert first_page.total == 2

        # A concurrent write must not shift the next page when the client
        # pins the snapshot it started with.
        await _append(document, author=first, group_id=first_group)
        second_page = await load_edit_sessions(
            document.id,
            before_end_id=3,
            through_update_id=snapshot,
            limit=1,
        )
        assert [session.end_update_id for session in second_page.items] == [2]
        assert second_page.has_more is False

        # Without pinning, the new row is visible and the old tail is closed.
        unpinned = await load_edit_sessions(document.id, limit=10)
        assert unpinned.total == 2
        assert unpinned.items[0].end_update_id == 4
        assert unpinned.items[0].status == STATUS_OPEN
        assert unpinned.items[1].status == STATUS_UNKNOWN
    finally:
        await Tortoise.close_connections()
