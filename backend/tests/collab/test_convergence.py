import asyncio
from contextlib import suppress
from uuid import uuid4

import pytest
from pycrdt import (
    YMessageType,
    Doc,
    Text,
    create_sync_message,
    create_update_message,
    handle_sync_message,
)
from pycrdt.websocket.asgi_server import ASGIWebsocket
from tortoise import Tortoise

from app.collab.channel import AuthorizedChannel
from app.collab.runtime import CollabRuntime
from app.models.colsland import Project, ProjectDocument, ProjectDocumentYUpdate
from app.models.user import Team

from tests.collab.fakes import InMemoryBusHub, InMemoryCollabBus

ROOM_FRAGMENT = "document-store"


class WSClient:
    """Minimal y-websocket client driven through ASGI without a real socket."""

    def __init__(self, server, document_id) -> None:
        self._server = server
        self.doc = Doc()
        self.inbox: asyncio.Queue = asyncio.Queue()
        self.outbox: asyncio.Queue = asyncio.Queue()
        self.task: asyncio.Task | None = None
        self.closed: int | None = None
        self._document_id = document_id
        self._pending_update = b""

    async def _receive(self):
        return await self.inbox.get()

    async def _send(self, message):
        await self.outbox.put(message)

    async def connect(self) -> None:
        channel = AuthorizedChannel(
            ASGIWebsocket(self._receive, self._send, str(self._document_id)),
            room=str(self._document_id),
            user_id=uuid4(),
            read_only=False,
            on_update=self._server.note_author,
        )
        self.task = asyncio.create_task(self._server.serve(channel))
        await self.send_raw(create_sync_message(self.doc))
        await asyncio.sleep(0)

    async def send_raw(self, data: bytes) -> None:
        await self.inbox.put({"type": "websocket.receive", "bytes": data})

    def insert(self, text: str) -> None:
        fragment = self.doc.get(ROOM_FRAGMENT, type=Text)
        state = self.doc.get_state()
        fragment.insert(len(fragment.to_py()), text)
        self._pending_update = create_update_message(self.doc.get_update(state))

    async def flush_update(self) -> None:
        await self.send_raw(self._pending_update)
        self._pending_update = b""

    async def pump(self) -> None:
        while True:
            try:
                message = self.outbox.get_nowait()
            except asyncio.QueueEmpty:
                return
            if message["type"] == "websocket.close":
                self.closed = message["code"]
                return
            if message["type"] != "websocket.send":
                continue
            data = message.get("bytes") or b""
            if len(data) >= 2 and data[0] == YMessageType.SYNC:
                reply = handle_sync_message(data[1:], self.doc)
                if reply:
                    await self.send_raw(reply)

    def text(self) -> str:
        return self.doc.get(ROOM_FRAGMENT, type=Text).to_py()

    async def close(self) -> None:
        if self.task is not None:
            self.task.cancel()
            with suppress(asyncio.CancelledError):
                await self.task


async def _settle(*clients: WSClient, timeout: float = 3.0) -> None:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    stable = 0
    while loop.time() < deadline:
        for client in clients:
            await client.pump()
        states = [client.doc.get_state() for client in clients]
        if all(state == states[0] for state in states):
            stable += 1
            if stable >= 3:
                return
        else:
            stable = 0
        await asyncio.sleep(0.01)
    raise AssertionError("clients did not converge before timeout")


async def _setup():
    await Tortoise.init(db_url="sqlite://:memory:", modules={"models": ["app.models"]})
    await Tortoise.generate_schemas()
    team = await Team.create(id=uuid4(), name=f"collab_{uuid4().hex[:8]}")
    project = await Project.create(team_id=team.id, name="Launch")
    document = await ProjectDocument.create(project_id=project.id, title="Draft")
    return document


@pytest.mark.anyio
async def test_workers_converge_through_the_shared_bus():
    document = await _setup()
    hub = InMemoryBusHub()
    runtimes = [
        CollabRuntime(bus=InMemoryCollabBus(hub)),
        CollabRuntime(bus=InMemoryCollabBus(hub)),
    ]
    clients = [
        WSClient(runtimes[0].server, document.id),
        WSClient(runtimes[1].server, document.id),
    ]
    try:
        for runtime in runtimes:
            await runtime.start()
        for client in clients:
            await client.connect()
        await _settle(*clients)

        clients[0].insert("hello ")
        await clients[0].flush_update()
        await _settle(*clients)

        clients[1].insert("world")
        await clients[1].flush_update()
        await _settle(*clients)

        assert clients[0].text() == clients[1].text() == "hello world"

        # One worker losing its client must not disturb the other worker.
        await clients[1].close()
        clients[0].insert("!")
        await clients[0].flush_update()
        await _settle(clients[0])
        assert clients[0].text() == "hello world!"
    finally:
        for client in clients:
            if client.task is not None and not client.task.done():
                client.task.cancel()
                with suppress(asyncio.CancelledError):
                    await client.task
        for runtime in runtimes:
            with suppress(RuntimeError):
                await runtime.stop()
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_worker_joining_later_loads_persisted_state():
    document = await _setup()
    hub = InMemoryBusHub()
    first = CollabRuntime(bus=InMemoryCollabBus(hub))
    second = CollabRuntime(bus=InMemoryCollabBus(hub))
    try:
        await first.start()
        writer = WSClient(first.server, document.id)
        await writer.connect()
        await asyncio.sleep(0)
        writer.insert("persisted")
        await writer.flush_update()
        for _ in range(100):
            if await ProjectDocumentYUpdate.filter(document_id=document.id).count():
                break
            await asyncio.sleep(0.01)
        assert await ProjectDocumentYUpdate.filter(document_id=document.id).count() > 0

        await second.start()
        reader = WSClient(second.server, document.id)
        await reader.connect()
        await _settle(reader)

        assert reader.text() == "persisted"

        reader.task.cancel()
        with suppress(asyncio.CancelledError):
            await reader.task
        writer.task.cancel()
        with suppress(asyncio.CancelledError):
            await writer.task
    finally:
        for runtime in (first, second):
            with suppress(RuntimeError):
                await runtime.stop()
        await Tortoise.close_connections()
