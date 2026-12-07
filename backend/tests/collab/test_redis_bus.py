import asyncio
from uuid import uuid4

import fakeredis
import pytest

from app.collab.bus import RedisCollabBus

pytestmark = pytest.mark.anyio


def _bus(server: fakeredis.FakeServer) -> RedisCollabBus:
    return RedisCollabBus(
        client=fakeredis.aioredis.FakeRedis(server=server, decode_responses=False)
    )


async def _wait_for(condition, attempts: int = 100) -> bool:
    for _ in range(attempts):
        if condition():
            return True
        await asyncio.sleep(0.01)
    return False


async def test_redis_bus_delivers_between_workers_and_skips_origin():
    server = fakeredis.FakeServer()
    document_id = uuid4()
    received: list[tuple] = []
    self_received: list[tuple] = []

    a = _bus(server)
    b = _bus(server)

    async def on_b(doc_id, payload):
        received.append((doc_id, payload))

    async def on_a(doc_id, payload):
        self_received.append((doc_id, payload))

    b.set_receiver(on_b)
    a.set_receiver(on_a)
    await a.start()
    await b.start()
    try:
        await a.subscribe(document_id)
        await b.subscribe(document_id)
        await a.publish(document_id, b"Uhello")

        assert await _wait_for(lambda: len(received) == 1)
        assert received == [(document_id, b"Uhello")]
        assert self_received == []
    finally:
        await a.stop()
        await b.stop()


async def test_redis_bus_unsubscribe_stops_delivery():
    server = fakeredis.FakeServer()
    document_id = uuid4()
    received: list[tuple] = []

    a = _bus(server)
    b = _bus(server)

    async def on_b(doc_id, payload):
        received.append((doc_id, payload))

    b.set_receiver(on_b)
    await a.start()
    await b.start()
    try:
        await b.subscribe(document_id)
        await b.unsubscribe(document_id)
        await a.publish(document_id, b"Uignored")
        await asyncio.sleep(0.1)
        assert received == []
    finally:
        await a.stop()
        await b.stop()
