from types import SimpleNamespace
from uuid import uuid4

import pytest
from pycrdt import Doc, XmlElement, XmlFragment, XmlText, YMessageType, write_message
from tortoise import Tortoise

from app.collab.bus import MENTION_UPDATE_PREFIX, UPDATE_PREFIX
from app.collab.channel import CLOSE_SCHEMA_UPGRADE_REQUIRED, AuthorizedChannel
from app.collab.context import current_channel, current_connection_user_id
from app.collab.mentions import (
    MentionContext,
    mention_excerpt,
    validate_mention_permissions,
)
from app.collab.protocol import MentionIntent, create_mention_intent_message
from app.collab.server import CollabWebsocketServer
from app.collab.store import append_update, latest_update_id
from app.models.colsland import (
    Project,
    ProjectDocument,
    ProjectDocumentMentionEvent,
    ProjectDocumentYUpdate,
    ProjectMember,
)
from app.models.user import Team, TeamMember, User


class _Channel:
    def __init__(self) -> None:
        self.sent: list[bytes] = []
        self.closed: list[int] = []

    async def send(self, message: bytes) -> None:
        self.sent.append(message)

    async def close(self, code: int) -> None:
        self.closed.append(code)


class _FailOnceBus:
    def __init__(self) -> None:
        self.attempts = 0
        self.delivered: list[tuple[object, bytes]] = []

    async def publish(self, document_id, payload: bytes) -> None:
        self.attempts += 1
        if self.attempts == 1:
            raise RuntimeError("temporary fan-out failure")
        self.delivered.append((document_id, payload))


def _mention_intent(recipient_id) -> MentionIntent:
    mention_id = uuid4()
    update_doc = Doc()
    before = update_doc.get_state()
    update_doc.get("document-store", type=XmlFragment).children.append(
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
        operation_id=uuid4(),
        operation_group_id=uuid4(),
        mention_id=mention_id,
        recipient_id=recipient_id,
        update=update_doc.get_update(before),
    )


def test_mention_excerpt_returns_the_containing_block_text():
    base = Doc()
    root = base.get("document-store", type=XmlFragment)
    block = XmlElement("blockContainer")
    root.children.append(block)
    block.children.append(XmlText("请 "))

    mention_id = uuid4()
    recipient_id = uuid4()
    edited = Doc()
    edited.apply_update(base.get_update())
    edited_block = edited.get("document-store", type=XmlFragment).children[0]
    edited_block.children.append(
        XmlElement(
            "mention",
            attributes={
                "mentionId": str(mention_id),
                "userId": str(recipient_id),
                "label": "小明",
            },
        )
    )
    intent = MentionIntent(
        operation_id=uuid4(),
        operation_group_id=uuid4(),
        mention_id=mention_id,
        recipient_id=recipient_id,
        update=edited.get_update(base.get_state()),
    )

    assert mention_excerpt(base.get_update(), intent) == "请 @小明"


def test_mention_excerpt_uses_only_the_containing_block():
    base = Doc()
    root = base.get("document-store", type=XmlFragment)
    group = XmlElement("blockGroup")
    root.children.append(group)

    def add_paragraph(text: str) -> None:
        container = XmlElement("blockContainer")
        group.children.append(container)
        paragraph = XmlElement("paragraph")
        container.children.append(paragraph)
        paragraph.children.append(XmlText(text))

    add_paragraph("第一段内容")
    add_paragraph("第二段内容 ")

    mention_id = uuid4()
    recipient_id = uuid4()
    edited = Doc()
    edited.apply_update(base.get_update())
    edited_group = edited.get("document-store", type=XmlFragment).children[0]
    edited_paragraph = edited_group.children[1].children[0]
    edited_paragraph.children.append(
        XmlElement(
            "mention",
            attributes={
                "mentionId": str(mention_id),
                "userId": str(recipient_id),
                "label": "小明",
            },
        )
    )
    intent = MentionIntent(
        operation_id=uuid4(),
        operation_group_id=uuid4(),
        mention_id=mention_id,
        recipient_id=recipient_id,
        update=edited.get_update(base.get_state()),
    )

    assert mention_excerpt(base.get_update(), intent) == "第二段内容 @小明"


@pytest.mark.anyio
async def test_mention_permissions_resolve_actual_project_team():
    await Tortoise.init(db_url="sqlite://:memory:", modules={"models": ["app.models"]})
    await Tortoise.generate_schemas()
    try:
        team = await Team.create(name=f"mention-{uuid4().hex}")
        project = await Project.create(team_id=team.id, name="Project")
        document = await ProjectDocument.create(project_id=project.id, title="Draft")
        users = []
        for name in ("actor", "recipient"):
            user = await User.create(
                username=f"{name}_{uuid4().hex}",
                email=f"{uuid4().hex}@example.com",
                hashed_password="x",
                is_superuser=True,
                approval_status="approved",
            )
            await TeamMember.create(team_id=team.id, user_id=user.id, role="owner")
            await ProjectMember.create(
                project_id=project.id, user_id=user.id, role="owner"
            )
            users.append(user)
        context = await validate_mention_permissions(
            document.id, users[0].id, users[1].id
        )
        assert context.project_id == project.id
        assert context.team_id == team.id
        assert context.recipient_id == users[1].id
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_replaying_committed_mention_recovers_ack_and_fanout_after_acl_revoke(
    monkeypatch,
):
    await Tortoise.init(db_url="sqlite://:memory:", modules={"models": ["app.models"]})
    await Tortoise.generate_schemas()
    try:
        team = await Team.create(name=f"mention-{uuid4().hex}")
        project = await Project.create(team_id=team.id, name="Project")
        document = await ProjectDocument.create(project_id=project.id, title="Draft")
        actor = await User.create(
            id=uuid4(),
            username=f"actor_{uuid4().hex[:8]}",
            email=f"actor_{uuid4().hex[:8]}@example.com",
            hashed_password="x",
        )
        recipient = await User.create(
            id=uuid4(),
            username=f"recipient_{uuid4().hex[:8]}",
            email=f"recipient_{uuid4().hex[:8]}@example.com",
            hashed_password="x",
        )
        context = MentionContext(project.id, team.id, actor.id, recipient.id, 0)
        permission_checks = 0

        async def authorize(*_args, **_kwargs):
            nonlocal permission_checks
            permission_checks += 1
            if permission_checks > 1:
                raise AssertionError("committed replay must not require current ACL")
            return context

        monkeypatch.setattr("app.collab.server.validate_mention_permissions", authorize)
        monkeypatch.setattr("app.collab.server.settings.COLLAB_MENTIONS_ENABLED", False)
        bus = _FailOnceBus()
        server = CollabWebsocketServer(bus=bus)
        room = SimpleNamespace(ydoc=Doc())
        server.rooms[str(document.id)] = room
        channel = _Channel()
        intent = _mention_intent(recipient.id)
        payload = create_mention_intent_message(
            operation_id=intent.operation_id,
            operation_group_id=intent.operation_group_id,
            mention_id=intent.mention_id,
            recipient_id=intent.recipient_id,
            update=intent.update,
        )[2:]
        channel_token = current_channel.set(channel)
        actor_token = current_connection_user_id.set(actor.id)
        try:
            await server._handle_mention_intent(str(document.id), payload)
            assert (
                channel.sent[-1]
                == bytes([YMessageType.SYNC, 6])
                + intent.operation_id.bytes
                + b"\x00\x01"
            )
            assert (
                await ProjectDocumentMentionEvent.filter(
                    document_id=document.id
                ).count()
                == 0
            )
            channel.sent.clear()
            monkeypatch.setattr(
                "app.collab.server.settings.COLLAB_MENTIONS_ENABLED", True
            )
            await server._handle_mention_intent(str(document.id), payload)
            monkeypatch.setattr(
                "app.collab.server.settings.COLLAB_MENTIONS_ENABLED", False
            )
            await server._handle_mention_intent(str(document.id), payload)
        finally:
            current_connection_user_id.reset(actor_token)
            current_channel.reset(channel_token)

        expected_ack_prefix = (
            bytes([YMessageType.SYNC, 6]) + intent.operation_id.bytes + b"\x01"
        )
        assert len(channel.sent) == 1
        assert all(message.startswith(expected_ack_prefix) for message in channel.sent)
        assert channel.closed == [1011]
        assert permission_checks == 1
        assert bus.attempts == 2
        assert bus.delivered == [(document.id, MENTION_UPDATE_PREFIX + intent.update)]
        assert await ProjectDocumentYUpdate.filter(document_id=document.id).count() == 1
        event = await ProjectDocumentMentionEvent.get(
            document_id=document.id, mention_id=intent.mention_id
        )
        assert event.through_update_id == 1
    finally:
        await Tortoise.close_connections()


class _Underlying:
    path = "/collab/document"

    def __init__(self) -> None:
        self.sent: list[bytes] = []

    async def send(self, message: bytes) -> None:
        self.sent.append(message)

    async def recv(self) -> bytes:  # pragma: no cover - unused
        raise StopAsyncIteration


class _RecordingBus:
    def __init__(self) -> None:
        self.delivered: list[tuple[object, bytes]] = []

    async def publish(self, document_id, payload: bytes) -> None:
        self.delivered.append((document_id, payload))


def _has_mention(ydoc: Doc) -> bool:
    root = ydoc.get("document-store", type=XmlFragment)
    return any(
        isinstance(child, XmlElement) and child.tag == "mention"
        for child in root.children
    )


async def _record(target: list[int], code: int) -> None:
    target.append(code)


@pytest.mark.anyio
async def test_mention_commit_closes_legacy_room_clients_before_apply(monkeypatch):
    monkeypatch.setattr("app.collab.server.settings.COLLAB_MENTIONS_ENABLED", True)
    await Tortoise.init(db_url="sqlite://:memory:", modules={"models": ["app.models"]})
    await Tortoise.generate_schemas()
    try:
        team = await Team.create(name=f"mention-{uuid4().hex}")
        project = await Project.create(team_id=team.id, name="Project")
        document = await ProjectDocument.create(project_id=project.id, title="Draft")
        actor = await User.create(
            id=uuid4(),
            username=f"actor_{uuid4().hex[:8]}",
            email=f"actor_{uuid4().hex[:8]}@example.com",
            hashed_password="x",
        )
        recipient = await User.create(
            id=uuid4(),
            username=f"recipient_{uuid4().hex[:8]}",
            email=f"recipient_{uuid4().hex[:8]}@example.com",
            hashed_password="x",
        )
        context = MentionContext(project.id, team.id, actor.id, recipient.id, 0)

        async def authorize(*_args, **_kwargs):
            return context

        monkeypatch.setattr("app.collab.server.validate_mention_permissions", authorize)
        bus = _RecordingBus()
        server = CollabWebsocketServer(bus=bus)
        room = SimpleNamespace(ydoc=Doc(), clients=set())
        mention_seen_at_close: list[bool] = []
        legacy_closed: list[int] = []

        async def close_legacy(code: int) -> None:
            legacy_closed.append(code)
            mention_seen_at_close.append(_has_mention(room.ydoc))

        capable_closed: list[int] = []
        legacy = AuthorizedChannel(
            _Underlying(),
            room=str(document.id),
            user_id=uuid4(),
            read_only=False,
            mention_schema=False,
            on_close=close_legacy,
        )
        capable = AuthorizedChannel(
            _Underlying(),
            room=str(document.id),
            user_id=uuid4(),
            read_only=False,
            mention_schema=True,
            on_close=lambda code: _record(capable_closed, code),
        )
        room.clients = {legacy, capable}
        server.rooms[str(document.id)] = room

        sender = _Channel()
        intent = _mention_intent(recipient.id)
        payload = create_mention_intent_message(
            operation_id=intent.operation_id,
            operation_group_id=intent.operation_group_id,
            mention_id=intent.mention_id,
            recipient_id=intent.recipient_id,
            update=intent.update,
        )[2:]
        channel_token = current_channel.set(sender)
        actor_token = current_connection_user_id.set(actor.id)
        try:
            await server._handle_mention_intent(str(document.id), payload)
        finally:
            current_connection_user_id.reset(actor_token)
            current_channel.reset(channel_token)

        # The legacy socket was closed while the room state was still clean,
        # and only the capable socket stayed attached.
        assert mention_seen_at_close == [False]
        assert capable_closed == []
        assert _has_mention(room.ydoc) is True
        assert bus.delivered == [(document.id, MENTION_UPDATE_PREFIX + intent.update)]
        assert legacy_closed == [CLOSE_SCHEMA_UPGRADE_REQUIRED]
        assert sender.sent
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_mention_bus_message_closes_legacy_clients_before_apply():
    document_id = uuid4()
    server = CollabWebsocketServer(bus=_RecordingBus())
    room = SimpleNamespace(ydoc=Doc(), clients=set())
    mention_seen_at_close: list[bool] = []

    async def close_legacy(code: int) -> None:
        mention_seen_at_close.append(_has_mention(room.ydoc))

    capable_closed: list[int] = []
    legacy = AuthorizedChannel(
        _Underlying(),
        room=str(document_id),
        user_id=uuid4(),
        read_only=False,
        mention_schema=False,
        on_close=close_legacy,
    )
    capable = AuthorizedChannel(
        _Underlying(),
        room=str(document_id),
        user_id=uuid4(),
        read_only=False,
        mention_schema=True,
        on_close=lambda code: _record(capable_closed, code),
    )
    room.clients = {legacy, capable}
    server.rooms[str(document_id)] = room

    intent = _mention_intent(uuid4())
    await server.handle_bus_message(document_id, MENTION_UPDATE_PREFIX + intent.update)

    assert mention_seen_at_close == [False]
    assert capable_closed == []
    assert _has_mention(room.ydoc) is True


@pytest.mark.anyio
async def test_plain_local_update_closes_legacy_before_applying_mention(monkeypatch):
    document_id = uuid4()
    server = CollabWebsocketServer(bus=_RecordingBus())
    room = SimpleNamespace(ydoc=Doc(), clients=set())
    seen = []

    async def close_legacy(code):
        seen.append((code, _has_mention(room.ydoc)))

    async def persist(*args, **kwargs):
        pass

    monkeypatch.setattr(server, "_persist_update", persist)
    legacy = AuthorizedChannel(
        _Underlying(),
        room=str(document_id),
        user_id=uuid4(),
        read_only=False,
        mention_schema=False,
        on_close=close_legacy,
    )
    room.clients = {legacy}
    server.rooms[str(document_id)] = room
    update = _mention_intent(uuid4()).update
    handled = await server._handle_client_message(
        str(document_id), b"\x00\x02" + write_message(update)
    )
    assert handled is True
    assert seen == [(CLOSE_SCHEMA_UPGRADE_REQUIRED, False)]
    assert _has_mention(room.ydoc)


@pytest.mark.anyio
async def test_plain_bus_update_closes_legacy_before_applying_mention():
    document_id = uuid4()
    server = CollabWebsocketServer(bus=_RecordingBus())
    room = SimpleNamespace(ydoc=Doc(), clients=set())
    seen = []

    async def close_legacy(code):
        seen.append((code, _has_mention(room.ydoc)))

    legacy = AuthorizedChannel(
        _Underlying(),
        room=str(document_id),
        user_id=uuid4(),
        read_only=False,
        mention_schema=False,
        on_close=close_legacy,
    )
    room.clients = {legacy}
    server.rooms[str(document_id)] = room
    await server.handle_bus_message(
        document_id, UPDATE_PREFIX + _mention_intent(uuid4()).update
    )
    assert seen == [(CLOSE_SCHEMA_UPGRADE_REQUIRED, False)]
    assert _has_mention(room.ydoc)


@pytest.mark.anyio
async def test_admission_rejects_legacy_channel_when_room_has_mention():
    server = CollabWebsocketServer(bus=_RecordingBus())
    room = SimpleNamespace(ydoc=Doc(), clients=set())
    intent = _mention_intent(uuid4())
    room.ydoc.apply_update(intent.update)

    legacy_closed: list[int] = []
    legacy = AuthorizedChannel(
        _Underlying(),
        room=str(uuid4()),
        user_id=uuid4(),
        read_only=False,
        mention_schema=False,
        on_close=lambda code: _record(legacy_closed, code),
    )
    capable = AuthorizedChannel(
        _Underlying(),
        room=legacy.room,
        user_id=uuid4(),
        read_only=False,
        mention_schema=True,
    )

    assert await server._admit(legacy, room) is False
    assert legacy_closed == [CLOSE_SCHEMA_UPGRADE_REQUIRED]
    assert room.clients == set()

    assert await server._admit(capable, room) is True
    assert room.clients == {capable}


@pytest.mark.anyio
async def test_mention_barrier_acks_only_after_updates_are_persisted():
    await Tortoise.init(db_url="sqlite://:memory:", modules={"models": ["app.models"]})
    await Tortoise.generate_schemas()
    try:
        team = await Team.create(name=f"barrier-{uuid4().hex}")
        project = await Project.create(team_id=team.id, name="Project")
        document = await ProjectDocument.create(project_id=project.id, title="Draft")
        actor = await User.create(
            username=f"actor_{uuid4().hex[:8]}",
            email=f"actor_{uuid4().hex[:8]}@example.com",
            hashed_password="x",
        )
        recipient = await User.create(
            username=f"recipient_{uuid4().hex[:8]}",
            email=f"recipient_{uuid4().hex[:8]}@example.com",
            hashed_password="x",
        )
        await append_update(document.id, Doc().get_update())
        mention_id = uuid4()
        event = await ProjectDocumentMentionEvent.create(
            document_id=document.id,
            project_id=project.id,
            team_id=team.id,
            mention_id=mention_id,
            operation_id=uuid4(),
            update_hash="c" * 64,
            actor_id=actor.id,
            recipient_id=recipient.id,
            through_update_id=1,
            status="pending",
            attempts=0,
        )
        server = CollabWebsocketServer(bus=_FailOnceBus())
        server.rooms[str(document.id)] = SimpleNamespace(ydoc=Doc())
        channel = _Channel()
        channel_token = current_channel.set(channel)
        actor_token = current_connection_user_id.set(actor.id)
        try:
            await server._handle_mention_barrier(str(document.id), mention_id.bytes)
        finally:
            current_connection_user_id.reset(actor_token)
            current_channel.reset(channel_token)

        update_id = await latest_update_id(document.id)
        refreshed = await ProjectDocumentMentionEvent.get(id=event.id)
        assert channel.sent == [
            bytes([YMessageType.SYNC, 8]) + mention_id.bytes + b"\x01"
        ]
        assert refreshed.barrier_update_id == update_id
        assert refreshed.barrier_at is not None
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_mention_barrier_rejects_unknown_or_foreign_mention():
    await Tortoise.init(db_url="sqlite://:memory:", modules={"models": ["app.models"]})
    await Tortoise.generate_schemas()
    try:
        team = await Team.create(name=f"barrier-{uuid4().hex}")
        project = await Project.create(team_id=team.id, name="Project")
        document = await ProjectDocument.create(project_id=project.id, title="Draft")
        actor = await User.create(
            username=f"actor_{uuid4().hex[:8]}",
            email=f"actor_{uuid4().hex[:8]}@example.com",
            hashed_password="x",
        )
        server = CollabWebsocketServer(bus=_FailOnceBus())
        server.rooms[str(document.id)] = SimpleNamespace(ydoc=Doc())
        channel = _Channel()
        mention_id = uuid4()
        channel_token = current_channel.set(channel)
        actor_token = current_connection_user_id.set(actor.id)
        try:
            await server._handle_mention_barrier(str(document.id), mention_id.bytes)
        finally:
            current_connection_user_id.reset(actor_token)
            current_channel.reset(channel_token)

        assert channel.sent == [
            bytes([YMessageType.SYNC, 8]) + mention_id.bytes + b"\x00"
        ]

        channel.sent.clear()
        channel_token = current_channel.set(channel)
        actor_token = current_connection_user_id.set(actor.id)
        try:
            await server._handle_mention_barrier(str(document.id), b"short")
        finally:
            current_connection_user_id.reset(actor_token)
            current_channel.reset(channel_token)
        assert channel.sent == []
        assert channel.closed == [4400]
    finally:
        await Tortoise.close_connections()
