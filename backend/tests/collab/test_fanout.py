import asyncio
from types import SimpleNamespace
from uuid import uuid4

import pytest
from pycrdt import Doc

from app.collab.bus import AWARENESS_PREFIX
from app.collab.channel import AuthorizedChannel
from app.collab.server import CollabWebsocketServer
from app.core.config import settings

from tests.collab.fakes import InMemoryBusHub, InMemoryCollabBus


class RecordingUnderlying:
    path = "/collab/document"

    def __init__(self, delay: float = 0) -> None:
        self.delay = delay
        self.received: list[bytes] = []

    async def send(self, message: bytes) -> None:
        if self.delay:
            await asyncio.sleep(self.delay)
        self.received.append(message)

    async def recv(self) -> bytes:  # pragma: no cover - unused
        raise StopAsyncIteration


@pytest.mark.anyio
async def test_slow_client_does_not_block_awareness_fanout(monkeypatch):
    monkeypatch.setattr(settings, "COLLAB_SEND_TIMEOUT_SECONDS", 0.05)
    document_id = uuid4()
    closed: list[int] = []

    fast = AuthorizedChannel(
        RecordingUnderlying(), room=str(document_id), user_id=uuid4(), read_only=False
    )
    slow = AuthorizedChannel(
        RecordingUnderlying(delay=1),
        room=str(document_id),
        user_id=uuid4(),
        read_only=False,
        on_close=lambda code: _record(closed, code),
    )

    server = CollabWebsocketServer(bus=InMemoryCollabBus(InMemoryBusHub()))
    room = SimpleNamespace(clients={fast, slow}, ydoc=Doc())
    server.rooms[str(document_id)] = room

    await server.handle_bus_message(document_id, AWARENESS_PREFIX + b"presence")

    assert fast._channel.received == [b"presence"]
    assert closed == [1001]


async def _record(target: list[int], code: int) -> None:
    target.append(code)
