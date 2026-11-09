"""Per-process collaboration runtime embedded in the API service."""

from __future__ import annotations

import asyncio
import contextlib

from app.collab.bus import CollabBus, RedisCollabBus
from app.collab.server import (
    CollabWebsocketServer,
    run_auth_recheck,
    run_metadata_flush,
)
from app.core.config import settings


class CollabRuntime:
    """Owns the room server and the cross-worker bridge of one API worker."""

    def __init__(self, *, bus: CollabBus | None = None) -> None:
        self.bus = bus or RedisCollabBus()
        self.server = CollabWebsocketServer(
            bus=self.bus,
            compact_threshold=settings.COLLAB_COMPACT_THRESHOLD,
        )
        self._server_task: asyncio.Task[None] | None = None
        self._flush_task: asyncio.Task[None] | None = None
        self._recheck_task: asyncio.Task[None] | None = None

    async def start(self) -> None:
        await self.bus.start()
        self.bus.set_receiver(self.server.handle_bus_message)
        self.bus.set_reconnected_hook(self.server.resync_rooms)
        # ``WebsocketServer.start`` runs until the server stops.
        self._server_task = asyncio.create_task(self.server.start())
        await self.server.started.wait()
        self._flush_task = asyncio.create_task(run_metadata_flush(self.server))
        self._recheck_task = asyncio.create_task(run_auth_recheck(self.server))

    async def stop(self) -> None:
        if self._recheck_task is not None:
            self._recheck_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._recheck_task
            self._recheck_task = None
        if self._flush_task is not None:
            self._flush_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._flush_task
            self._flush_task = None
        if self.server.running:
            await self.server.stop()
        if self._server_task is not None:
            self._server_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._server_task
            self._server_task = None
        await self.bus.stop()


collab_runtime = CollabRuntime()
