import asyncio
from contextlib import suppress
from uuid import uuid4

import pytest
from pycrdt import (
    YMessageType,
    YSyncMessageType,
    Doc,
    Text,
    create_sync_message,
    handle_sync_message,
    write_message,
)
from pycrdt.websocket.asgi_server import ASGIWebsocket
from tortoise import Tortoise

from app.collab.channel import AuthorizedChannel
from app.collab.protocol import (
    YUpdateSource,
    create_local_transaction_message,
    create_operation_group_message,
)
from app.collab.runtime import CollabRuntime
from app.models.colsland import Project, ProjectDocument, ProjectDocumentYUpdate
from app.models.user import Team, User

from tests.collab.fakes import InMemoryBusHub, InMemoryCollabBus

ROOM_FRAGMENT = "document-store"


class WSClient:
    """Minimal y-websocket client driven through ASGI without a real socket."""

    def __init__(self, server, document_id, user_id=None) -> None:
        self._server = server
        self.user_id = user_id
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

    async def _on_close(self, code: int) -> None:
        # Mirror the production endpoint: close the socket so the client sees
        # that its edit was not accepted.
        self.closed = code
        await self.outbox.put({"type": "websocket.close", "code": code})
        await self.inbox.put({"type": "websocket.disconnect"})

    async def connect(self) -> None:
        channel = AuthorizedChannel(
            ASGIWebsocket(self._receive, self._send, str(self._document_id)),
            room=str(self._document_id),
            user_id=self.user_id,
            read_only=False,
            on_close=self._on_close,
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
        self._pending_update = create_local_transaction_message(
            self.doc.get_update(state)
        )

    def insert_grouped(self, group_id, text: str) -> None:
        fragment = self.doc.get(ROOM_FRAGMENT, type=Text)
        state = self.doc.get_state()
        fragment.insert(len(fragment.to_py()), text)
        self._pending_update = create_operation_group_message(
            group_id, self.doc.get_update(state)
        )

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
async def test_updates_record_the_connection_user_as_author():
    document = await _setup()
    hub = InMemoryBusHub()
    runtime = CollabRuntime(bus=InMemoryCollabBus(hub))
    first_user = await User.create(
        id=uuid4(),
        username=f"writer_{uuid4().hex[:8]}",
        email=f"writer_{uuid4().hex[:8]}@example.com",
        hashed_password="x",
    )
    second_user = await User.create(
        id=uuid4(),
        username=f"writer_{uuid4().hex[:8]}",
        email=f"writer_{uuid4().hex[:8]}@example.com",
        hashed_password="x",
    )
    first = WSClient(runtime.server, document.id, user_id=first_user.id)
    second = WSClient(runtime.server, document.id, user_id=second_user.id)
    try:
        await runtime.start()
        await first.connect()
        await second.connect()
        await _settle(first, second)
        await _settle(first, second)

        first.insert("one")
        await first.flush_update()
        await _settle(first, second)
        second.insert("two")
        await second.flush_update()
        await _settle(first, second)

        rows = await ProjectDocumentYUpdate.filter(document_id=document.id).order_by(
            "id"
        )
        # Only the explicit local transactions are attributable.
        local = [
            row for row in rows if row.source == YUpdateSource.LOCAL_TRANSACTION.value
        ]
        assert {row.author_id for row in local} == {first_user.id, second_user.id}
    finally:
        for client in (first, second):
            if client.task is not None and not client.task.done():
                client.task.cancel()
                with suppress(asyncio.CancelledError):
                    await client.task
        with suppress(RuntimeError):
            await runtime.stop()
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_operation_group_belongs_to_one_user_across_connections():
    document = await _setup()
    hub = InMemoryBusHub()
    runtime = CollabRuntime(bus=InMemoryCollabBus(hub))
    owner = await User.create(
        id=uuid4(),
        username=f"writer_{uuid4().hex[:8]}",
        email=f"writer_{uuid4().hex[:8]}@example.com",
        hashed_password="x",
    )
    other = await User.create(
        id=uuid4(),
        username=f"writer_{uuid4().hex[:8]}",
        email=f"writer_{uuid4().hex[:8]}@example.com",
        hashed_password="x",
    )
    group_id = uuid4()
    first = WSClient(runtime.server, document.id, user_id=owner.id)
    # A reconnected/duplicate connection of the same owner may resume a group.
    resumed = WSClient(runtime.server, document.id, user_id=owner.id)
    intruder = WSClient(runtime.server, document.id, user_id=other.id)
    clients = (first, resumed, intruder)
    try:
        await runtime.start()
        for client in clients:
            await client.connect()
        await _settle(*clients)

        first.insert_grouped(group_id, "one")
        await first.flush_update()
        await _settle(*clients)

        resumed.insert_grouped(group_id, "two")
        await resumed.flush_update()
        await _settle(*clients)

        # The other user's own update is attributed to them, but the group id
        # is dropped: an existing group can never be reassigned.
        intruder.insert_grouped(group_id, "three")
        await intruder.flush_update()
        await _settle(*clients)

        rows = await ProjectDocumentYUpdate.filter(
            document_id=document.id,
            source=YUpdateSource.LOCAL_TRANSACTION.value,
        ).order_by("id")
        assert [row.author_id for row in rows] == [owner.id, owner.id, other.id]
        assert [row.operation_group_id for row in rows] == [
            group_id,
            group_id,
            None,
        ]
    finally:
        for client in clients:
            if client.task is not None and not client.task.done():
                client.task.cancel()
                with suppress(asyncio.CancelledError):
                    await client.task
        with suppress(RuntimeError):
            await runtime.stop()
        await Tortoise.close_connections()


async def _wait_for_row(document_id, *, source, timeout: float = 3.0):
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    row = None
    while loop.time() < deadline:
        row = (
            await ProjectDocumentYUpdate.filter(document_id=document_id, source=source)
            .order_by("id")
            .first()
        )
        if row is not None:
            return row
        await asyncio.sleep(0.01)
    return row


@pytest.mark.anyio
async def test_sync_step_reply_is_persisted_without_an_author():
    document = await _setup()
    hub = InMemoryBusHub()
    runtime = CollabRuntime(bus=InMemoryCollabBus(hub))
    user = await User.create(
        id=uuid4(),
        username=f"writer_{uuid4().hex[:8]}",
        email=f"writer_{uuid4().hex[:8]}@example.com",
        hashed_password="x",
    )
    client = WSClient(runtime.server, document.id, user_id=user.id)
    try:
        await runtime.start()
        await client.connect()
        await _settle(client)

        # A real y-websocket client replies to the server's sync step with a
        # step-2 message containing whatever state it has. That payload may
        # include third-party structs, so it must never be attributed.
        await client.send_raw(
            bytes([YMessageType.SYNC, YSyncMessageType.SYNC_STEP2])
            + write_message(client.doc.get_update())
        )

        row = await _wait_for_row(document.id, source=YUpdateSource.SYNC_STEP2.value)
        assert row is not None
        assert row.author_id is None
        assert row.source == YUpdateSource.SYNC_STEP2.value
    finally:
        if client.task is not None and not client.task.done():
            client.task.cancel()
            with suppress(asyncio.CancelledError):
                await client.task
        with suppress(RuntimeError):
            await runtime.stop()
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_persistence_failure_closes_sender_and_never_publishes(monkeypatch):
    document = await _setup()
    hub = InMemoryBusHub()
    runtime = CollabRuntime(bus=InMemoryCollabBus(hub))
    user = await User.create(
        id=uuid4(),
        username=f"writer_{uuid4().hex[:8]}",
        email=f"writer_{uuid4().hex[:8]}@example.com",
        hashed_password="x",
    )
    first = WSClient(runtime.server, document.id, user_id=user.id)
    second = WSClient(runtime.server, document.id)

    async def fail(*_args, **_kwargs):
        raise RuntimeError("database unavailable")

    try:
        await runtime.start()
        await first.connect()
        await second.connect()
        await _settle(first, second)

        monkeypatch.setattr("app.collab.server.append_update", fail)
        first.insert("not persisted")
        await first.flush_update()

        loop = asyncio.get_running_loop()
        deadline = loop.time() + 3.0
        while first.closed is None and loop.time() < deadline:
            await first.pump()
            await second.pump()
            await asyncio.sleep(0.01)

        assert first.closed == 1011
        assert (
            await ProjectDocumentYUpdate.filter(
                document_id=document.id,
                source=YUpdateSource.LOCAL_TRANSACTION.value,
            ).count()
            == 0
        )
        # Nothing was applied to the room or fanned out to the peer.
        await asyncio.sleep(0.05)
        await second.pump()
        assert second.text() == ""
        # The client keeps its edit and must retry after the close.
        assert first.text() == "not persisted"
    finally:
        for client in (first, second):
            if client.task is not None and not client.task.done():
                client.task.cancel()
                with suppress(asyncio.CancelledError):
                    await client.task
        with suppress(RuntimeError):
            await runtime.stop()
        await Tortoise.close_connections()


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
