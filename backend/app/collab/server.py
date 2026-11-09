"""WebSocket room server, Redis fan-out and metadata flush for collaboration."""

from __future__ import annotations

import asyncio
from functools import partial
from logging import Logger, getLogger
from uuid import UUID

from anyio import Lock, sleep
from pycrdt import Doc, Map, YMessageType, read_message
from pycrdt.websocket.yroom import YRoom
from pycrdt.websocket.websocket_server import WebsocketServer
from tortoise.expressions import F, Q, Subquery

from app.collab.bus import AWARENESS_PREFIX, UPDATE_PREFIX, CollabBus
from app.collab.channel import WRITE_SUBTYPES, AuthorizedChannel
from app.collab.store import append_update, db_slot, forget_document, load_updates
from app.core.config import settings
from app.core.timezone import now_utc
from app.models.colsland import (
    ProjectAssetFolder,
    ProjectDocument,
    ProjectDocumentCollab,
)

TITLE_MAX_LENGTH = 255
METADATA_FLUSH_INTERVAL_SECONDS = 1.0
STATE_SIZE_CHECK_EVERY = 30
STATS_LOG_INTERVAL_SECONDS = 60


class CollabStateTooLarge(RuntimeError):
    """The persisted Yjs state exceeds ``COLLAB_MAX_STATE_BYTES``."""


class CollabDocumentGone(RuntimeError):
    """The document disappeared between ticket issuance and room creation."""


class CollabWebsocketServer(WebsocketServer):
    """Room server backed by the shared update log and the Redis fan-out bus."""

    def __init__(
        self,
        *,
        bus: CollabBus,
        compact_threshold: int = 1024,
        log: Logger | None = None,
    ) -> None:
        super().__init__(log=log)
        self._bus = bus
        self._compact_threshold = compact_threshold
        self._room_locks: dict[str, Lock] = {}
        self._projects: dict[str, UUID] = {}
        self._state_checks: dict[str, int] = {}
        self._dirty: set[str] = set()
        self.authors: dict[str, UUID] = {}

    def _lock_for(self, name: str) -> Lock:
        lock = self._room_locks.get(name)
        if lock is None:
            lock = Lock()
            self._room_locks[name] = lock
        return lock

    async def delete_room(
        self, *, name: str | None = None, room: YRoom | None = None
    ) -> None:
        if name is None and room is not None:
            name = self.get_room_name(room)
        if name is not None:
            self.authors.pop(name, None)
            self._dirty.discard(name)
            self._projects.pop(name, None)
            self._state_checks.pop(name, None)
            self._room_locks.pop(name, None)
            document_id = UUID(name)
            await self._bus.unsubscribe(document_id)
            forget_document(document_id)
        await super().delete_room(name=name)

    async def get_room(self, name: str) -> YRoom:
        room = self.rooms.get(name)
        if room is None:
            async with self._lock_for(name):
                room = self.rooms.get(name)
                if room is None:
                    try:
                        room = await self._create_room(name)
                    except Exception:
                        self._room_locks.pop(name, None)
                        raise
        await self.start_room(room)
        return room

    async def _create_room(self, name: str) -> YRoom:
        document_id = UUID(name)
        rows = await ProjectDocument.filter(
            id=document_id, deleted_at__isnull=True
        ).values_list("project_id", flat=True)
        if not rows:
            raise CollabDocumentGone(name)
        project_id = rows[0]

        room = YRoom(
            ready=False,
            exception_handler=self.exception_handler,
            log=self.log,
        )
        for update in await load_updates(document_id):
            room.ydoc.apply_update(update)
        if len(room.ydoc.get_update()) > settings.COLLAB_MAX_STATE_BYTES:
            raise CollabStateTooLarge(name)
        room.on_message = partial(self._handle_client_message, name)
        self.rooms[name] = room
        self._projects[name] = project_id
        await self._bus.subscribe(document_id)
        room.ready = True
        return room

    async def _persist_update(self, document_id: UUID, update: bytes) -> None:
        try:
            await append_update(document_id, update)
        except Exception:  # pragma: no cover - database outage path
            self.log.exception(
                "Failed to persist collaboration update for %s", document_id
            )

    async def _handle_client_message(self, name: str, message: bytes) -> bool:
        """Persist local updates, publish them to peers, and relay presence."""
        if len(message) > 2 and message[0] == YMessageType.SYNC:
            if message[1] in WRITE_SUBTYPES:
                update = read_message(message[2:])
                if update:
                    document_id = UUID(name)
                    await asyncio.gather(
                        self._persist_update(document_id, update),
                        self._bus.publish(document_id, UPDATE_PREFIX + update),
                    )
                    self._dirty.add(name)
        elif message[0] == YMessageType.AWARENESS:
            await self._bus.publish(UUID(name), AWARENESS_PREFIX + message)
        return False

    async def handle_bus_message(self, document_id: UUID, payload: bytes) -> None:
        """Apply an update published by another worker to the local room."""
        if not payload:
            return
        name = str(document_id)
        room = self.rooms.get(name)
        if room is None:
            return
        kind, body = payload[:1], payload[1:]
        if kind == UPDATE_PREFIX:
            room.ydoc.apply_update(body)
            # Persistence and the derived title/revision flush belong to the
            # worker that received the update; other workers only relay it.
        elif kind == AWARENESS_PREFIX:
            await self._relay_awareness(room, body)

    async def _relay_awareness(self, room: YRoom, message: bytes) -> None:
        clients = list(room.clients)

        async def send(client) -> None:
            await asyncio.wait_for(
                client.send(message),
                timeout=settings.COLLAB_SEND_TIMEOUT_SECONDS,
            )

        results = await asyncio.gather(
            *(send(client) for client in clients), return_exceptions=True
        )
        for client, result in zip(clients, results):
            if isinstance(result, BaseException) and isinstance(
                client, AuthorizedChannel
            ):
                # Leave removal to ``YRoom.serve``; touching ``room.clients``
                # here would make its final ``remove`` raise KeyError.
                await client.close(1001)

    async def resync_rooms(self) -> None:
        """Replay the persisted log into every local room (idempotent)."""
        for name, room in list(self.rooms.items()):
            try:
                for update in await load_updates(UUID(name)):
                    room.ydoc.apply_update(update)
            except Exception:  # pragma: no cover - database outage path
                self.log.exception("Failed to resync collaboration room %s", name)

    async def revalidate_connections(self) -> None:
        """Close sockets whose owner lost project access or was demoted."""
        from app.collab.auth import revalidate

        for name, room in list(self.rooms.items()):
            project_id = self._projects.get(name)
            if project_id is None or not room.clients:
                continue
            for client in list(room.clients):
                if not isinstance(client, AuthorizedChannel):
                    continue
                allowed = await revalidate(client.user_id, project_id, UUID(name))
                if not allowed:
                    self.log.info(
                        "Closing collaboration socket without live access: %s", name
                    )
                    await client.close(4403)

    def note_author(self, room: str, user_id: UUID) -> None:
        """Remember who produced the latest update for snapshot attribution."""
        self.authors[room] = user_id

    async def flush_dirty_rooms(self) -> None:
        for name in list(self._dirty):
            self._dirty.discard(name)
            room = self.rooms.get(name)
            if room is None:
                self.authors.pop(name, None)
                continue
            await self._flush_room(name, room)

    async def _flush_room(self, name: str, room: YRoom) -> None:
        document_id = UUID(name)
        checks = self._state_checks.get(name, 0) + 1
        self._state_checks[name] = checks
        if checks % STATE_SIZE_CHECK_EVERY == 0:
            if len(room.ydoc.get_update()) > settings.COLLAB_MAX_STATE_BYTES:
                self.log.error(
                    "Collaboration state for %s exceeds %s bytes; closing room",
                    name,
                    settings.COLLAB_MAX_STATE_BYTES,
                )
                await self.delete_room(name=name)
                return

        author_id = self.authors.get(name)
        fields: dict[str, object] = {
            "title": _read_title(room.ydoc),
            "updated_at": now_utc(),
            "revision": F("revision") + 1,
        }
        if author_id is not None:
            fields["updated_by_id"] = author_id

        async with db_slot():
            updated = (
                await ProjectDocument.filter(
                    id=document_id,
                    deleted_at__isnull=True,
                )
                .filter(
                    Q(folder_id__isnull=True)
                    | Q(
                        folder_id__in=Subquery(
                            ProjectAssetFolder.filter(deleted_at__isnull=True).values(
                                "id"
                            )
                        )
                    )
                )
                .update(**fields)
            )

        if updated == 0:
            self.authors.pop(name, None)
            if name in self.rooms:
                await self.delete_room(name=name)
            return

        await ProjectDocumentCollab.filter(document_id=document_id).update(
            last_edited_by_id=author_id
        )


def _read_title(ydoc: Doc) -> str:
    try:
        title = ydoc.get("document-meta", type=Map).to_py().get("title")
    except Exception:  # pragma: no cover - defensive against malformed shared types
        return ""
    return str(title).strip()[:TITLE_MAX_LENGTH] if title else ""


async def run_metadata_flush(
    server: CollabWebsocketServer,
    *,
    interval: float = METADATA_FLUSH_INTERVAL_SECONDS,
    log: Logger | None = None,
) -> None:
    """Flush derived fields and emit periodic room statistics."""
    logger = log or getLogger(__name__)
    ticks = 0
    while True:
        await sleep(interval)
        ticks += 1
        try:
            await server.flush_dirty_rooms()
            if ticks % int(STATS_LOG_INTERVAL_SECONDS / interval) == 0:
                logger.info(
                    "Collaboration rooms=%s clients=%s dirty=%s",
                    len(server.rooms),
                    sum(len(room.clients) for room in server.rooms.values()),
                    len(server._dirty),
                )
        except Exception:  # pragma: no cover - keep the loop alive
            logger.exception("Collaboration metadata flush failed")


async def run_auth_recheck(
    server: CollabWebsocketServer,
    *,
    interval: float | None = None,
    log: Logger | None = None,
) -> None:
    logger = log or getLogger(__name__)
    delay = (
        interval
        if interval is not None
        else float(settings.COLLAB_AUTH_RECHECK_SECONDS)
    )
    while True:
        await sleep(delay)
        try:
            await server.revalidate_connections()
        except Exception:  # pragma: no cover - keep the loop alive
            logger.exception("Collaboration authorization recheck failed")
