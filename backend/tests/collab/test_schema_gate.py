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


def _has_math(doc: Doc) -> bool:
    root = doc.get("document-store", type=XmlFragment)
    return any(
        isinstance(node, XmlElement) and node.tag in {"mathInline", "mathBlock"}
        for node in root.children
    )


def _channel(document_id, close, *, math_schema=False):
    return AuthorizedChannel(
        _Underlying(),
        room=str(document_id),
        user_id=uuid4(),
        read_only=False,
        math_schema=math_schema,
        on_close=close,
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


async def _record(target: list[int], code: int) -> None:
    target.append(code)
