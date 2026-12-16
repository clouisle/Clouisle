import asyncio
from types import SimpleNamespace
from uuid import uuid4

import pytest
from pycrdt import (
    Doc,
    XmlElement,
    XmlFragment,
    XmlText,
    YMessageType,
    YSyncMessageType,
    write_message,
)

from app.collab.bus import UPDATE_PREFIX
from app.collab.channel import AuthorizedChannel
from app.collab.context import current_channel
from app.collab.protocol import YUpdateSource
from app.collab.schema import (
    ALL_SCHEMA_CAPABILITIES,
    CAP_AGENT_TASK,
    CAP_MATH,
    CAP_MENTION,
    doc_required_schema_capabilities_cooperative,
    normalize_schema_capabilities,
    required_capabilities_after_update,
    schema_capabilities_from_mapping,
    schema_capabilities_of,
    state_required_schema_capabilities,
    update_has_unresolved_structs,
)
import app.collab.server as server_module
import app.collab.schema as schema_module
from app.collab.server import CollabWebsocketServer

from tests.collab.fakes import InMemoryBusHub, InMemoryCollabBus


class _Underlying:
    path = "/collab/document"

    async def send(self, _message: bytes) -> None:
        return

    async def recv(self) -> bytes:  # pragma: no cover - unused
        raise StopAsyncIteration


class _RecordingBus:
    def __init__(self) -> None:
        self.delivered: list[tuple[object, bytes]] = []

    async def publish(self, document_id, payload: bytes) -> None:
        self.delivered.append((document_id, payload))


def _math_update(tag: str = "mathInline") -> bytes:
    doc = Doc()
    doc.get("document-store", type=XmlFragment).children.append(
        XmlElement(tag, attributes={"latex": "x^2"})
    )
    return doc.get_update()


def _text_update(value: str) -> bytes:
    doc = Doc()
    paragraph = XmlElement("paragraph")
    doc.get("document-store", type=XmlFragment).children.append(paragraph)
    paragraph.children.append(XmlText(value))
    return doc.get_update()


def _pending_formula_updates() -> tuple[bytes, bytes]:
    """Return a formula delta whose parent arrives in a later paragraph update."""
    source = Doc()
    paragraph = XmlElement("paragraph")
    source.get("document-store", type=XmlFragment).children.append(paragraph)
    paragraph.children.append(XmlText("mathInline"))
    paragraph_update = source.get_update()
    state_before_formula = source.get_state()
    paragraph.children.append(XmlElement("mathInline", attributes={"latex": "x^2"}))
    formula_update = source.get_update(state_before_formula)
    return formula_update, paragraph_update


def _pending_formula_deletion_updates() -> tuple[bytes, bytes, bytes]:
    """Return a buffered formula, its parent paragraph, and a later deletion."""
    source = Doc()
    paragraph = XmlElement("paragraph")
    source.get("document-store", type=XmlFragment).children.append(paragraph)
    paragraph.children.append(XmlText("mathInline"))
    paragraph_update = source.get_update()
    state_before_formula = source.get_state()
    paragraph.children.append(XmlElement("mathInline", attributes={"latex": "x^2"}))
    formula_update = source.get_update(state_before_formula)
    state_after_formula = source.get_state()
    del paragraph.children[1]
    deletion_update = source.get_update(state_after_formula)
    return formula_update, paragraph_update, deletion_update


def _has_math(doc: Doc) -> bool:
    stack = [doc.get("document-store", type=XmlFragment)]
    while stack:
        node = stack.pop()
        if isinstance(node, XmlText):
            continue
        if isinstance(node, XmlElement) and node.tag in {"mathInline", "mathBlock"}:
            return True
        stack.extend(node.children)
    return False


def _channel(document_id, close, *, math_schema=False):
    return AuthorizedChannel(
        _Underlying(),
        room=str(document_id),
        user_id=uuid4(),
        read_only=False,
        math_schema=math_schema,
        on_close=close,
    )


def test_capability_claims_accept_aliases_without_granting_disabled_or_unknown():
    assert normalize_schema_capabilities(
        {"math": True, "mentions": True, "agent_task": False, "invalid": True, 3: True}
    ) == {CAP_MATH, CAP_MENTION}
    assert normalize_schema_capabilities("agentMention") == {CAP_AGENT_TASK}
    assert normalize_schema_capabilities("unknown") == set()
    assert normalize_schema_capabilities(["math", None, "invalid"]) == {CAP_MATH}
    assert (
        schema_capabilities_from_mapping(
            {"schema": ["math", "agentTask"], "mention": True}
        )
        == ALL_SCHEMA_CAPABILITIES
    )
    assert schema_capabilities_of(
        SimpleNamespace(schema_capabilities={"math": True})
    ) == {CAP_MATH}


def test_invalid_yjs_state_requires_all_capabilities():
    assert (
        state_required_schema_capabilities(None, [b"invalid"])
        == ALL_SCHEMA_CAPABILITIES
    )
    assert (
        required_capabilities_after_update(Doc(), b"mathInline invalid")
        == ALL_SCHEMA_CAPABILITIES
    )


@pytest.mark.anyio
async def test_bus_update_closes_legacy_before_applying_formula():
    document_id = uuid4()
    server = CollabWebsocketServer(bus=_RecordingBus())
    room = SimpleNamespace(ydoc=Doc(), clients=set())
    legacy_close: list[tuple[int, bool]] = []
    capable_close: list[int] = []

    async def close_legacy(code: int) -> None:
        legacy_close.append((code, _has_math(room.ydoc)))

    legacy = _channel(document_id, close_legacy)
    capable = _channel(
        document_id, lambda code: _record(capable_close, code), math_schema=True
    )
    room.clients = {legacy, capable}
    server.rooms[str(document_id)] = room

    await server.handle_bus_message(document_id, UPDATE_PREFIX + _math_update())

    assert legacy_close == [(4406, False)]
    assert capable_close == []
    assert _has_math(room.ydoc) is True


@pytest.mark.anyio
async def test_capable_live_update_closes_legacy_before_formula_is_applied(
    monkeypatch,
):
    document_id = uuid4()
    server = CollabWebsocketServer(bus=_RecordingBus())
    room = SimpleNamespace(ydoc=Doc(), clients=set())
    legacy_close: list[tuple[int, bool]] = []
    capable_close: list[int] = []

    async def close_legacy(code: int) -> None:
        legacy_close.append((code, _has_math(room.ydoc)))

    legacy = _channel(document_id, close_legacy)
    capable = _channel(
        document_id, lambda code: _record(capable_close, code), math_schema=True
    )
    room.clients = {legacy, capable}
    server.rooms[str(document_id)] = room

    async def classify(*_args, **_kwargs):
        return YUpdateSource.SYNC_UPDATE, None, None

    async def persist(*_args, **_kwargs):
        return None

    monkeypatch.setattr(server, "_classify_update", classify)
    monkeypatch.setattr(server, "_persist_update", persist)
    update = _math_update()
    token = current_channel.set(capable)
    try:
        handled = await server._handle_client_message(
            str(document_id),
            bytes([YMessageType.SYNC, YSyncMessageType.SYNC_UPDATE])
            + write_message(update),
        )
    finally:
        current_channel.reset(token)

    assert handled is True
    assert legacy_close == [(4406, False)]
    assert capable_close == []
    assert _has_math(room.ydoc) is True


@pytest.mark.anyio
async def test_legacy_writer_cannot_introduce_formula():
    document_id = uuid4()
    server = CollabWebsocketServer(bus=_RecordingBus())
    room = SimpleNamespace(ydoc=Doc(), clients=set())
    closed: list[int] = []
    writer = _channel(document_id, lambda code: _record(closed, code))
    room.clients = {writer}
    server.rooms[str(document_id)] = room

    token = current_channel.set(writer)
    try:
        handled = await server._handle_client_message(
            str(document_id),
            bytes([YMessageType.SYNC, YSyncMessageType.SYNC_UPDATE])
            + write_message(_math_update()),
        )
    finally:
        current_channel.reset(token)

    assert handled is True
    assert closed == [4406]
    assert _has_math(room.ydoc) is False


@pytest.mark.anyio
async def test_admission_rejects_legacy_into_formula_room():
    document_id = uuid4()
    server = CollabWebsocketServer(bus=InMemoryCollabBus(InMemoryBusHub()))
    ydoc = Doc()
    ydoc.apply_update(_math_update("mathBlock"))
    room = SimpleNamespace(ydoc=ydoc, clients=set())
    closed: list[int] = []
    legacy = _channel(document_id, lambda code: _record(closed, code))
    capable = _channel(document_id, lambda _code: None, math_schema=True)

    assert await server._admit(legacy, room) is False
    assert closed == [4406]
    assert legacy not in room.clients
    assert await server._admit(capable, room) is True
    assert capable in room.clients


@pytest.mark.anyio
async def test_plain_text_mentioning_schema_tag_does_not_close_legacy_client():
    document_id = uuid4()
    server = CollabWebsocketServer(bus=_RecordingBus())
    room = SimpleNamespace(ydoc=Doc(), clients=set())
    closed: list[int] = []
    legacy = _channel(document_id, lambda code: _record(closed, code))
    room.clients = {legacy}
    server.rooms[str(document_id)] = room

    await server.handle_bus_message(
        document_id, UPDATE_PREFIX + _text_update("mathInline")
    )

    assert closed == []
    root = room.ydoc.get("document-store", type=XmlFragment)
    assert str(root.children[0].children[0]) == "mathInline"


def test_pending_update_tracking_detects_buffered_structs():
    formula_update, paragraph_update = _pending_formula_updates()
    live = Doc()
    live.apply_update(formula_update)

    assert live.get_update() == b"\x00\x00"
    assert update_has_unresolved_structs(formula_update, live.get_state()) is True

    live.apply_update(paragraph_update)
    assert update_has_unresolved_structs(formula_update, live.get_state()) is False
    assert update_has_unresolved_structs(b"\xff", live.get_state()) is True


@pytest.mark.anyio
async def test_bus_tag_free_update_closes_legacy_before_pending_formula_integrates():
    document_id = uuid4()
    name = str(document_id)
    server = CollabWebsocketServer(bus=_RecordingBus())
    room = SimpleNamespace(ydoc=Doc(), clients=set())
    legacy_close: list[tuple[int, bool]] = []
    capable_close: list[int] = []

    async def close_legacy(code: int) -> None:
        legacy_close.append((code, _has_math(room.ydoc)))

    legacy = _channel(document_id, close_legacy)
    capable = _channel(
        document_id, lambda code: _record(capable_close, code), math_schema=True
    )
    room.clients = {legacy, capable}
    server.rooms[name] = room
    formula_update, paragraph_update = _pending_formula_updates()

    await server.handle_bus_message(document_id, UPDATE_PREFIX + formula_update)
    assert legacy_close == []
    assert server._pending_updates[name] == [formula_update]
    assert _has_math(room.ydoc) is False

    await server.handle_bus_message(document_id, UPDATE_PREFIX + paragraph_update)

    assert legacy_close == [(4406, False)]
    assert capable_close == []
    assert _has_math(room.ydoc) is True
    assert name not in server._pending_updates


@pytest.mark.anyio
async def test_socket_tag_free_update_closes_legacy_before_pending_formula_integrates(
    monkeypatch,
):
    document_id = uuid4()
    name = str(document_id)
    server = CollabWebsocketServer(bus=_RecordingBus())
    room = SimpleNamespace(ydoc=Doc(), clients=set())
    legacy_close: list[tuple[int, bool]] = []
    capable_close: list[int] = []

    async def close_legacy(code: int) -> None:
        legacy_close.append((code, _has_math(room.ydoc)))

    legacy = _channel(document_id, close_legacy)
    capable = _channel(
        document_id, lambda code: _record(capable_close, code), math_schema=True
    )
    room.clients = {legacy, capable}
    server.rooms[name] = room
    formula_update, paragraph_update = _pending_formula_updates()
    server._apply_room_update(name, room, formula_update)
    assert _has_math(room.ydoc) is False

    async def classify(*_args, **_kwargs):
        return YUpdateSource.SYNC_UPDATE, None, None

    async def persist(*_args, **_kwargs):
        return None

    monkeypatch.setattr(server, "_classify_update", classify)
    monkeypatch.setattr(server, "_persist_update", persist)
    token = current_channel.set(capable)
    try:
        handled = await server._handle_client_message(
            name,
            bytes([YMessageType.SYNC, YSyncMessageType.SYNC_UPDATE])
            + write_message(paragraph_update),
        )
    finally:
        current_channel.reset(token)

    assert handled is True
    assert legacy_close == [(4406, False)]
    assert capable_close == []
    assert _has_math(room.ydoc) is True
    assert name not in server._pending_updates


@pytest.mark.anyio
async def test_repeated_unresolved_update_is_retained_once():
    document_id = uuid4()
    name = str(document_id)
    server = CollabWebsocketServer(bus=_RecordingBus())
    room = SimpleNamespace(ydoc=Doc(), clients=set())
    server.rooms[name] = room
    formula_update, paragraph_update = _pending_formula_updates()

    for _ in range(5):
        await server.handle_bus_message(document_id, UPDATE_PREFIX + formula_update)

    assert server._pending_updates[name] == [formula_update]
    assert _has_math(room.ydoc) is False

    await server.handle_bus_message(document_id, UPDATE_PREFIX + paragraph_update)

    assert name not in server._pending_updates
    assert _has_math(room.ydoc) is True


@pytest.mark.anyio
async def test_resync_deduplicates_retained_pending_updates(monkeypatch):
    document_id = uuid4()
    name = str(document_id)
    server = CollabWebsocketServer(bus=_RecordingBus())
    room = SimpleNamespace(ydoc=Doc(), clients=set())
    server.rooms[name] = room
    formula_update, _paragraph_update = _pending_formula_updates()
    server._apply_room_update(name, room, formula_update)

    async def load_repeated_formula(_document_id):
        return None, [formula_update, formula_update]

    monkeypatch.setattr(server_module, "load_state", load_repeated_formula)
    await server.resync_rooms()

    assert server._pending_updates[name] == [formula_update]
    assert _has_math(room.ydoc) is False


@pytest.mark.anyio
async def test_resync_closes_legacy_before_pending_formula_integrates(monkeypatch):
    document_id = uuid4()
    name = str(document_id)
    server = CollabWebsocketServer(bus=_RecordingBus())
    room = SimpleNamespace(ydoc=Doc(), clients=set())
    legacy_close: list[tuple[int, bool]] = []
    capable_close: list[int] = []

    async def close_legacy(code: int) -> None:
        legacy_close.append((code, _has_math(room.ydoc)))

    legacy = _channel(document_id, close_legacy)
    capable = _channel(
        document_id, lambda code: _record(capable_close, code), math_schema=True
    )
    room.clients = {legacy, capable}
    server.rooms[name] = room
    formula_update, paragraph_update = _pending_formula_updates()
    server._apply_room_update(name, room, formula_update)
    assert _has_math(room.ydoc) is False

    async def load_checkpoint_plus_dependency(_document_id):
        checkpoint = Doc()
        checkpoint.apply_update(formula_update)
        return checkpoint.get_update(), [paragraph_update]

    monkeypatch.setattr(server_module, "load_state", load_checkpoint_plus_dependency)
    await server.resync_rooms()

    assert legacy_close == [(4406, False)]
    assert capable_close == []
    assert _has_math(room.ydoc) is True
    assert name not in server._pending_updates


@pytest.mark.anyio
async def test_resync_closes_legacy_before_transient_formula_is_deleted(monkeypatch):
    document_id = uuid4()
    name = str(document_id)
    server = CollabWebsocketServer(bus=_RecordingBus())
    room = SimpleNamespace(ydoc=Doc(), clients=set())
    order: list[str] = []
    queued_updates: list[bytes] = []
    legacy_close: list[tuple[int, bool]] = []
    capable_close: list[int] = []

    async def close_legacy(code: int) -> None:
        order.append("close")
        legacy_close.append((code, _has_math(room.ydoc)))

    legacy = _channel(document_id, close_legacy)
    capable = _channel(
        document_id, lambda code: _record(capable_close, code), math_schema=True
    )
    room.clients = {legacy, capable}
    server.rooms[name] = room
    formula_update, paragraph_update, deletion_update = (
        _pending_formula_deletion_updates()
    )
    server._apply_room_update(name, room, formula_update)
    assert _has_math(room.ydoc) is False

    def observe(event) -> None:
        order.append("update")
        queued_updates.append(event.update)

    room.ydoc.observe(observe)

    async def load_dependency_then_deletion(_document_id):
        return None, [paragraph_update, deletion_update]

    monkeypatch.setattr(server_module, "load_state", load_dependency_then_deletion)
    await server.resync_rooms()

    assert legacy_close == [(4406, False)]
    assert capable_close == []
    assert order == ["close", "update", "update"]
    assert _has_math(room.ydoc) is False
    assert name not in server._pending_updates

    legacy_view = Doc()
    states: list[bool] = []
    for update in queued_updates:
        legacy_view.apply_update(update)
        states.append(_has_math(legacy_view))
    assert states == [True, False]


@pytest.mark.anyio
async def test_cooperative_schema_scan_yields_in_bounded_batches(monkeypatch):
    doc = Doc()
    fragment = doc.get("document-store", type=XmlFragment)
    first = XmlElement("paragraph")
    fragment.children.append(first)
    first.children.append(XmlText("plain"))
    second = XmlElement("paragraph")
    fragment.children.append(second)
    math = XmlElement("mathInline")
    second.children.append(math)
    math.children.append(XmlText("x^2"))

    yields = 0

    async def counting_checkpoint() -> None:
        nonlocal yields
        yields += 1

    monkeypatch.setattr(schema_module, "checkpoint", counting_checkpoint)
    required = await doc_required_schema_capabilities_cooperative(doc, batch_size=2)

    assert required == {CAP_MATH}
    assert required == schema_module.doc_required_schema_capabilities(doc)
    assert yields >= 3


@pytest.mark.anyio
async def test_resync_yields_under_room_lock_to_block_admission(monkeypatch):
    document_id = uuid4()
    name = str(document_id)
    server = CollabWebsocketServer(bus=_RecordingBus())
    room = SimpleNamespace(ydoc=Doc(), clients=set())
    server.rooms[name] = room
    closed: list[int] = []
    legacy = _channel(document_id, lambda code: _record(closed, code))

    async def load_formula(_document_id):
        return None, [_math_update()]

    entered = asyncio.Event()
    release = asyncio.Event()

    async def gated_checkpoint() -> None:
        entered.set()
        await release.wait()

    monkeypatch.setattr(server_module, "load_state", load_formula)
    monkeypatch.setattr(server_module, "checkpoint", gated_checkpoint)

    resync = asyncio.create_task(server.resync_rooms())
    try:
        await entered.wait()
        admission = asyncio.create_task(server._admit(legacy, room))
        for _ in range(5):
            await asyncio.sleep(0)
        assert not admission.done()
        assert legacy not in room.clients
        assert closed == []
        release.set()
        await resync
        assert await admission is False
    finally:
        release.set()
        if not resync.done():
            resync.cancel()

    assert closed == [4406]
    assert legacy not in room.clients
    assert _has_math(room.ydoc) is True


@pytest.mark.anyio
async def test_update_for_unloaded_room_closes_sender_before_persisting(monkeypatch):
    document_id = uuid4()
    bus = _RecordingBus()
    server = CollabWebsocketServer(bus=bus)
    closed: list[int] = []
    writer = _channel(document_id, lambda code: _record(closed, code))
    persisted: list[tuple[object, object]] = []

    async def persist(*args, **kwargs) -> None:
        persisted.append((args, kwargs))

    monkeypatch.setattr(server, "_persist_update", persist)
    token = current_channel.set(writer)
    try:
        handled = await server._handle_client_message(
            str(document_id),
            bytes([YMessageType.SYNC, YSyncMessageType.SYNC_UPDATE])
            + write_message(_math_update()),
        )
    finally:
        current_channel.reset(token)

    assert handled is True
    assert closed == [4400]
    assert persisted == []
    assert bus.delivered == []


async def _serve_rejected_room(
    monkeypatch,
    *,
    room_clients: set | None = None,
    auto_clean_rooms: bool = True,
) -> tuple[list[int], list[str], SimpleNamespace]:
    document_id = uuid4()
    name = str(document_id)
    closed: list[int] = []
    deleted: list[str] = []
    server = CollabWebsocketServer(bus=_RecordingBus())
    server._task_group = object()
    server.auto_clean_rooms = auto_clean_rooms
    ydoc = Doc()
    ydoc.apply_update(_math_update("mathBlock"))
    room = SimpleNamespace(ydoc=ydoc, clients=set(room_clients or ()))
    server.rooms[name] = room
    legacy = _channel(document_id, lambda code: _record(closed, code))

    async def get_room(_name: str):
        return room

    async def start_room(_room) -> None:
        return None

    async def delete_room(*, name=None, room=None) -> None:
        deleted.append(name or str(id(room)))

    monkeypatch.setattr(server, "get_room", get_room)
    monkeypatch.setattr(server, "start_room", start_room)
    monkeypatch.setattr(server, "delete_room", delete_room)

    await server.serve(legacy)
    return closed, deleted, room


@pytest.mark.anyio
async def test_serve_releases_unused_room_after_rejected_admission(monkeypatch):
    closed, deleted, _room = await _serve_rejected_room(monkeypatch)

    assert closed == [4406]
    assert len(deleted) == 1


@pytest.mark.anyio
async def test_serve_keeps_room_when_another_connection_joined(monkeypatch):
    document_id = uuid4()
    capable = _channel(document_id, lambda _code: None, math_schema=True)

    closed, deleted, room = await _serve_rejected_room(
        monkeypatch, room_clients={capable}
    )

    assert closed == [4406]
    assert deleted == []
    assert room.clients == {capable}


@pytest.mark.anyio
async def test_serve_keeps_rejected_room_when_auto_clean_disabled(monkeypatch):
    closed, deleted, _room = await _serve_rejected_room(
        monkeypatch, auto_clean_rooms=False
    )

    assert closed == [4406]
    assert deleted == []


@pytest.mark.anyio
async def test_release_unused_room_ignores_unregistered_room(monkeypatch):
    name = str(uuid4())
    server = CollabWebsocketServer(bus=_RecordingBus())
    stale = SimpleNamespace(ydoc=Doc(), clients=set())
    replacement = SimpleNamespace(ydoc=Doc(), clients=set())
    server.rooms[name] = replacement
    deleted: list[str] = []

    async def delete_room(*, name=None, room=None) -> None:
        deleted.append(name or str(id(room)))

    monkeypatch.setattr(server, "delete_room", delete_room)
    await server._release_unused_room(name, stale)

    assert deleted == []
    assert server.rooms[name] is replacement


async def _record(target: list[int], code: int) -> None:
    target.append(code)
