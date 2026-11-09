import asyncio
from contextlib import suppress

import pytest
from tortoise import Tortoise

from app.collab.runtime import CollabRuntime
from app.models.colsland import ProjectDocumentYUpdate

from tests.collab.fakes import InMemoryBusHub, InMemoryCollabBus
from tests.collab.test_convergence import WSClient, _settle, _setup


@pytest.mark.anyio
async def test_bus_reconnect_replays_missed_updates():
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

        # Worker 0 misses the bus entirely, like a Redis outage.
        runtimes[0].bus.deliver_messages = False
        clients[1].insert("missed")
        await clients[1].flush_update()
        for _ in range(100):
            if await ProjectDocumentYUpdate.filter(document_id=document.id).count():
                break
            await asyncio.sleep(0.01)
        await _settle(clients[1])
        assert clients[0].text() == ""

        await runtimes[0].bus.reconnect()
        await _settle(*clients)
        assert clients[0].text() == clients[1].text() == "missed"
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
