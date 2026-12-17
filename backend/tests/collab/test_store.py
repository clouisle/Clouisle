import hashlib
from datetime import timedelta
from uuid import uuid4

import pytest
from pycrdt import Doc, Text, XmlElement, XmlFragment
from tortoise import Tortoise

from app.collab.attribution import claim_operation_group, classify_local_transaction
from app.collab.mentions import MentionContext, MentionRejected
from app.collab.protocol import MentionIntent, YUpdateSource, update_client_ids
from app.collab.store import (
    append_mention_update,
    append_update,
    build_state,
    create_checkpoint,
    document_requires_mention_schema,
    document_requires_math_schema,
    document_required_schema_capabilities,
    has_updates,
    load_history_page,
    load_state,
    load_updates,
    resolve_history_attribution,
)
from app.core.config import settings
from app.models.colsland import (
    Project,
    ProjectDocument,
    ProjectDocumentCheckpoint,
    ProjectDocumentClient,
    ProjectDocumentMentionEvent,
    ProjectDocumentOperationGroup,
    ProjectDocumentYUpdate,
    ProjectMember,
)
from app.models.user import Team, TeamMember, User


async def _init_db() -> None:
    await Tortoise.init(db_url="sqlite://:memory:", modules={"models": ["app.models"]})
    await Tortoise.generate_schemas()


async def _create_document():
    team = await Team.create(name=f"Colsland team {uuid4()}")
    project = await Project.create(team_id=team.id, name="Launch")
    return await ProjectDocument.create(project_id=project.id, title="Draft")


def _insert(text: Doc, value: str) -> bytes:
    fragment = text.get("document-store", type=Text)
    state = text.get_state()
    fragment.insert(len(fragment), value)
    return text.get_update(state)


@pytest.mark.anyio
async def test_schema_generation_preserves_legacy_update_table():
    await Tortoise.init(db_url="sqlite://:memory:", modules={"models": ["app.models"]})
    try:
        conn = Tortoise.get_connection("default")
        await conn.execute_script(
            "CREATE TABLE project_document_y_updates "
            "(id INTEGER PRIMARY KEY, document_id CHAR(36));"
            "INSERT INTO project_document_y_updates VALUES (1, NULL);"
        )
        await Tortoise.generate_schemas()
        _, rows = await conn.execute_query("SELECT id FROM project_document_y_updates")
        assert [row["id"] for row in rows] == [1]
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_append_and_load_updates_rebuilds_document_state():
    await _init_db()
    try:
        document = await _create_document()
        source = Doc()
        first_client_id = source.client_id
        await append_update(document.id, _insert(source, "hello "))
        await append_update(document.id, _insert(source, "world"))
        rows = await ProjectDocumentYUpdate.filter(document_id=document.id).order_by(
            "id"
        )
        assert [row.client_id for row in rows] == [first_client_id, first_client_id]

        assert await has_updates(document.id) is True
        rebuilt = Doc()
        for update in await load_updates(document.id):
            rebuilt.apply_update(update)
        assert rebuilt.get_state() == source.get_state()
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_checkpoint_keeps_log_rows_and_preserves_state():
    await _init_db()
    try:
        document = await _create_document()
        source = Doc()
        for value in ("a", "b", "c"):
            await append_update(document.id, _insert(source, value))

        checkpoint = await create_checkpoint(document.id, force=True)

        assert checkpoint is not None
        assert await ProjectDocumentYUpdate.filter(document_id=document.id).count() == 3
        assert (
            await ProjectDocumentCheckpoint.filter(document_id=document.id).count() == 1
        )
        state, updates = await load_state(document.id)
        assert state is not None
        assert updates == []
        rebuilt = Doc()
        rebuilt.apply_update(state)
        assert rebuilt.get_state() == source.get_state()
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_automatic_checkpoint_waits_for_threshold():
    await _init_db()
    try:
        document = await _create_document()
        source = Doc()
        await append_update(document.id, _insert(source, "x"))

        assert await create_checkpoint(document.id) is None
        assert await has_updates(uuid4()) is False
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_pinned_checkpoint_rebuilds_an_earlier_state():
    await _init_db()
    try:
        document = await _create_document()
        source = Doc()
        first = _insert(source, "a")
        await append_update(document.id, first)
        state_after_first = source.get_update()
        await append_update(document.id, _insert(source, "b"))

        checkpoint = await create_checkpoint(
            document.id, force=True, through_id=1, reason="marker"
        )

        assert checkpoint is not None
        assert checkpoint.through_update_id == 1
        rebuilt, last_id = await build_state(document.id, through_id=1)
        doc = Doc()
        doc.apply_update(rebuilt)
        assert doc.get_state() == _state_of(state_after_first)
        assert last_id == 1
        latest, _ = await build_state(document.id)
        latest_doc = Doc()
        latest_doc.apply_update(latest)
        assert latest_doc.get_state() == source.get_state()
    finally:
        await Tortoise.close_connections()


def _state_of(update: bytes) -> bytes:
    doc = Doc()
    doc.apply_update(update)
    return doc.get_state()


async def _create_user() -> User:
    return await User.create(
        id=uuid4(),
        username=f"store_{uuid4().hex[:8]}",
        email=f"store_{uuid4().hex[:8]}@example.com",
        hashed_password="x",
    )


def _mention_intent(actor_id, recipient_id, group_id=None):
    mention_id = uuid4()
    operation_id = uuid4()
    doc = Doc()
    state = doc.get_state()
    doc.get("document-store", type=XmlFragment).children.append(
        XmlElement(
            "mention",
            attributes={
                "mentionId": str(mention_id),
                "userId": str(recipient_id),
                "label": "recipient",
            },
        )
    )
    return MentionIntent(
        operation_id=operation_id,
        operation_group_id=group_id or uuid4(),
        mention_id=mention_id,
        recipient_id=recipient_id,
        update=doc.get_update(state),
    )


@pytest.mark.anyio
async def test_append_mention_update_is_atomic_and_idempotent():
    await _init_db()
    try:
        team = await Team.create(name="Mention team")
        project = await Project.create(team_id=team.id, name="Mention project")
        document = await ProjectDocument.create(project_id=project.id, title="Draft")
        actor = await _create_user()
        recipient = await _create_user()
        await TeamMember.create(team_id=team.id, user_id=actor.id)
        await TeamMember.create(team_id=team.id, user_id=recipient.id)
        await ProjectMember.create(project_id=project.id, user_id=actor.id)
        await ProjectMember.create(project_id=project.id, user_id=recipient.id)
        intent = _mention_intent(actor.id, recipient.id)
        context = MentionContext(project.id, team.id, actor.id, recipient.id, 0)

        first = await append_mention_update(document.id, intent, context)
        replay = await append_mention_update(document.id, intent, context)

        assert first.inserted is True
        assert replay == type(first)(inserted=False, update_id=first.update_id)
        assert await ProjectDocumentYUpdate.filter(document_id=document.id).count() == 1
        event = await ProjectDocumentMentionEvent.get(document_id=document.id)
        assert event.mention_id == intent.mention_id
        assert event.recipient_id == recipient.id
        assert event.actor_id == actor.id
        assert event.through_update_id == first.update_id
        assert event.status == "pending"
        # auto_now_add must not clobber the explicit debounce deadline.
        assert event.next_attempt_at >= event.created_at + timedelta(
            seconds=settings.COLLAB_MENTION_IDLE_SECONDS
        ) - timedelta(seconds=1)
        binding = await ProjectDocumentClient.get(document_id=document.id)
        assert binding.user_id == actor.id
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_append_mention_update_rejects_extra_content_without_partial_rows():
    await _init_db()
    try:
        team = await Team.create(name="Mention team")
        project = await Project.create(team_id=team.id, name="Mention project")
        document = await ProjectDocument.create(project_id=project.id, title="Draft")
        actor = await _create_user()
        recipient = await _create_user()
        intent = _mention_intent(actor.id, recipient.id)
        malicious = Doc()
        state = malicious.get_state()
        root = malicious.get("document-store", type=XmlFragment)
        root.children.append(
            XmlElement(
                "mention",
                attributes={
                    "mentionId": str(intent.mention_id),
                    "userId": str(intent.recipient_id),
                    "label": "recipient",
                },
            )
        )
        root.children.append("hidden content")
        intent = type(intent)(
            operation_id=intent.operation_id,
            operation_group_id=intent.operation_group_id,
            mention_id=intent.mention_id,
            recipient_id=intent.recipient_id,
            update=malicious.get_update(state),
        )
        context = MentionContext(project.id, team.id, actor.id, recipient.id, 0)

        with pytest.raises(MentionRejected, match="update_changes_other_content"):
            await append_mention_update(document.id, intent, context)

        assert await ProjectDocumentYUpdate.filter(document_id=document.id).count() == 0
        assert (
            await ProjectDocumentMentionEvent.filter(document_id=document.id).count()
            == 0
        )
        assert await ProjectDocumentClient.filter(document_id=document.id).count() == 0
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_append_update_persists_provenance_and_deterministic_operation_id():
    await _init_db()
    try:
        document = await _create_document()
        user = await _create_user()
        source = Doc()
        update = _insert(source, "hello")
        group_id = uuid4()

        await append_update(
            document.id,
            update,
            source=YUpdateSource.LOCAL_TRANSACTION,
            author_id=user.id,
            operation_group_id=group_id,
        )
        # The same client retransmitting the same bytes is the same operation:
        # it is not appended twice.
        await append_update(
            document.id,
            update,
            source=YUpdateSource.LOCAL_TRANSACTION,
            author_id=user.id,
            operation_group_id=group_id,
        )

        rows = await ProjectDocumentYUpdate.filter(document_id=document.id).order_by(
            "id"
        )
        assert [row.author_id for row in rows] == [user.id]
        assert rows[0].source == YUpdateSource.LOCAL_TRANSACTION.value
        assert rows[0].client_ids == [source.client_id]
        assert rows[0].operation_group_id == group_id
        assert rows[0].update_hash == hashlib.sha256(update).hexdigest()
        assert rows[0].operation_conflict is False

        page = await load_history_page(document.id, after_id=0, limit=10)
        resolved = await resolve_history_attribution(document.id, page.items)
        assert all(item.attribution == "client_declared" for item in resolved)
        assert all(item.author_id == user.id for item in resolved)
        assert all(item.row.operation_group_id == group_id for item in resolved)
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_plain_and_legacy_rows_are_never_attributed():
    await _init_db()
    try:
        document = await _create_document()
        user = await _create_user()
        source = Doc()
        plain = _insert(source, "a")
        legacy = _insert(source, "b")

        await append_update(
            document.id,
            plain,
            source=YUpdateSource.SYNC_UPDATE,
            author_id=user.id,
        )
        await ProjectDocumentYUpdate.create(
            document_id=document.id,
            update=legacy,
            author_id=user.id,
            byte_size=len(legacy),
        )

        rows = await ProjectDocumentYUpdate.filter(document_id=document.id).order_by(
            "id"
        )
        assert rows[0].author_id is None  # never persisted for a plain update
        assert rows[0].source == YUpdateSource.SYNC_UPDATE.value
        assert rows[1].source is None

        page = await load_history_page(document.id, after_id=0, limit=10)
        resolved = await resolve_history_attribution(document.id, page.items)
        assert [item.attribution for item in resolved] == ["unknown", "unknown"]
        assert [item.author_id for item in resolved] == [None, None]
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_identical_concurrent_deletes_from_two_users_are_ambiguous():
    await _init_db()
    try:
        document = await _create_document()
        first_user = await _create_user()
        second_user = await _create_user()

        base = Doc()
        base_update = _insert(base, "abc")
        await append_update(document.id, base_update, source=YUpdateSource.SYNC_UPDATE)

        first = Doc()
        first.apply_update(base_update)
        fragment = first.get("document-store", type=Text)
        state = first.get_state()
        del fragment[1]
        first_delete = first.get_update(state)

        second = Doc()
        second.apply_update(base_update)
        fragment = second.get("document-store", type=Text)
        state = second.get_state()
        del fragment[1]
        second_delete = second.get_update(state)
        assert first_delete == second_delete

        await append_update(
            document.id,
            first_delete,
            source=YUpdateSource.LOCAL_TRANSACTION,
            author_id=first_user.id,
        )
        await append_update(
            document.id,
            second_delete,
            source=YUpdateSource.LOCAL_TRANSACTION,
            author_id=second_user.id,
        )

        page = await load_history_page(document.id, after_id=0, limit=10)
        resolved = await resolve_history_attribution(document.id, page.items)
        deletes = resolved[1:]
        assert [item.attribution for item in deletes] == ["ambiguous", "ambiguous"]
        assert [item.author_id for item in deletes] == [None, None]
        stored = await ProjectDocumentYUpdate.filter(document_id=document.id).order_by(
            "id"
        )
        assert all(row.operation_conflict for row in stored[1:])
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_local_transaction_verifies_client_id_ownership():
    await _init_db()
    try:
        document = await _create_document()
        first_user = await _create_user()
        second_user = await _create_user()

        # Delete-set-only updates carry no structs and are declarable.
        assert await classify_local_transaction(document.id, first_user.id, []) is True
        # Undecodable payloads are never declarable.
        assert (
            await classify_local_transaction(document.id, first_user.id, None) is False
        )
        # An unbound client id is claimed by its first user.
        assert (
            await classify_local_transaction(document.id, first_user.id, [4242]) is True
        )
        # The original user's later updates with the same id are not blocked.
        assert (
            await classify_local_transaction(document.id, first_user.id, [4242]) is True
        )
        # Another user can neither reuse it nor relay its structs.
        assert (
            await classify_local_transaction(document.id, second_user.id, [4242])
            is False
        )
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_client_ids_seen_in_plain_updates_can_never_be_claimed():
    await _init_db()
    try:
        document = await _create_document()
        claimant = await _create_user()
        source = Doc()
        plain = _insert(source, "relayed")
        await append_update(document.id, plain, source=YUpdateSource.SYNC_UPDATE)

        # A plain/step update records the ids as seen-but-unowned.
        observed = await ProjectDocumentClient.filter(
            document_id=document.id
        ).values_list("client_id", "user_id")
        assert observed == [(source.client_id, None)]

        # Replaying the same bytes as a local transaction cannot claim them.
        assert (
            await classify_local_transaction(
                document.id, claimant.id, update_client_ids(plain)
            )
            is False
        )
        # A fresh client id is still claimable.
        assert (
            await classify_local_transaction(document.id, claimant.id, [999999]) is True
        )
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_operation_group_owner_is_durable_and_never_reassigned():
    await _init_db()
    try:
        document = await _create_document()
        first_user = await _create_user()
        second_user = await _create_user()
        group_id = uuid4()

        # The first authenticated user claims the group.
        assert await claim_operation_group(document.id, group_id, first_user.id) is True
        # The same user may resume it on a new connection after a reconnect.
        assert await claim_operation_group(document.id, group_id, first_user.id) is True
        # No other user can ever take it over.
        assert (
            await claim_operation_group(document.id, group_id, second_user.id) is False
        )

        # A retired group (owner deleted) cannot be reclaimed either.
        await ProjectDocumentOperationGroup.filter(
            document_id=document.id, group_id=group_id
        ).update(user_id=None)
        assert (
            await claim_operation_group(document.id, group_id, first_user.id) is False
        )
        assert (
            await claim_operation_group(document.id, group_id, second_user.id) is False
        )
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_unattributed_update_never_persists_a_group():
    await _init_db()
    try:
        document = await _create_document()
        source = Doc()
        update = _insert(source, "anonymous")

        await append_update(
            document.id,
            update,
            source=YUpdateSource.LOCAL_TRANSACTION,
            author_id=None,
            operation_group_id=uuid4(),
        )

        row = await ProjectDocumentYUpdate.filter(document_id=document.id).first()
        assert row.author_id is None
        assert row.operation_group_id is None
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_conflict_index_marks_a_row_even_when_the_peer_is_off_page():
    await _init_db()
    try:
        document = await _create_document()
        first_user = await _create_user()
        second_user = await _create_user()

        base = Doc()
        base_update = _insert(base, "abc")
        await append_update(document.id, base_update, source=YUpdateSource.SYNC_UPDATE)

        first = Doc()
        first.apply_update(base_update)
        fragment = first.get("document-store", type=Text)
        state = first.get_state()
        del fragment[1]
        delete = first.get_update(state)

        await append_update(
            document.id,
            delete,
            source=YUpdateSource.LOCAL_TRANSACTION,
            author_id=first_user.id,
        )
        await append_update(
            document.id,
            delete,
            source=YUpdateSource.LOCAL_TRANSACTION,
            author_id=second_user.id,
        )

        # Page past the first delete row: only the second row is returned, yet
        # the durable actor index still makes it ambiguous.
        page = await load_history_page(document.id, after_id=2, limit=10)
        assert [row.id for row in page.items] == [3]
        resolved = await resolve_history_attribution(document.id, page.items)
        assert [(item.attribution, item.author_id) for item in resolved] == [
            ("ambiguous", None)
        ]
    finally:
        await Tortoise.close_connections()


def _mention_update() -> bytes:
    doc = Doc()
    doc.get("document-store", type=XmlFragment).children.append(
        XmlElement(
            "mention",
            attributes={
                "mentionId": str(uuid4()),
                "userId": str(uuid4()),
                "label": "reader",
            },
        )
    )
    return doc.get_update()


def _plain_update() -> bytes:
    doc = Doc()
    doc.get("document-store", type=XmlFragment).children.append(
        XmlElement("paragraph", attributes={"label": "plain"})
    )
    return doc.get_update()


@pytest.mark.anyio
async def test_document_requires_mention_schema_reads_checkpoint_and_update_log():
    await _init_db()
    try:
        document = await _create_document()
        assert await document_requires_mention_schema(document.id) is False

        await append_update(document.id, _plain_update())
        assert await document_requires_mention_schema(document.id) is False
        await create_checkpoint(document.id, force=True, reason="marker")
        assert await document_requires_mention_schema(document.id) is False

        # A mention after the checkpoint must be found in the update log.
        await append_update(document.id, _mention_update())
        assert await document_requires_mention_schema(document.id) is True

        # A checkpoint that already contains the node must be found directly.
        mentioned = await _create_document()
        await append_update(mentioned.id, _mention_update())
        await create_checkpoint(mentioned.id, force=True, reason="marker")
        assert await document_requires_mention_schema(mentioned.id) is True
    finally:
        await Tortoise.close_connections()


def _math_update(tag: str = "mathInline") -> bytes:
    doc = Doc()
    doc.get("document-store", type=XmlFragment).children.append(
        XmlElement(tag, attributes={"latex": "x^2"})
    )
    return doc.get_update()


@pytest.mark.anyio
async def test_document_requires_math_schema_reads_checkpoint_and_update_log():
    await _init_db()
    try:
        document = await _create_document()
        assert await document_requires_math_schema(document.id) is False
        assert await document_required_schema_capabilities(document.id) == frozenset()

        await append_update(document.id, _plain_update())
        assert await document_requires_math_schema(document.id) is False
        await create_checkpoint(document.id, force=True, reason="marker")
        assert await document_requires_math_schema(document.id) is False

        await append_update(document.id, _math_update())
        assert await document_requires_math_schema(document.id) is True
        assert await document_required_schema_capabilities(document.id) == {
            "math_schema"
        }

        blocked = await _create_document()
        await append_update(blocked.id, _math_update("mathBlock"))
        await create_checkpoint(blocked.id, force=True, reason="marker")
        assert await document_requires_math_schema(blocked.id) is True
    finally:
        await Tortoise.close_connections()
