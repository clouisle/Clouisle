"""WebSocket room server, Redis fan-out and metadata flush for collaboration."""

from __future__ import annotations

import asyncio
from functools import partial
from logging import Logger, getLogger
from uuid import UUID

from anyio import Lock, create_task_group, sleep
from anyio.lowlevel import checkpoint
from pycrdt import Doc, Map, YMessageType, YSyncMessageType, read_message
from pycrdt.websocket.yroom import YRoom
from pycrdt.websocket.websocket_server import WebsocketServer
from tortoise.expressions import F, Q, Subquery
from app.collab.attribution import (
    claim_operation_group,
    classify_local_transaction,
    observe_client_ids,
    structs_owned_by,
)
from app.collab.bus import (
    AGENT_TASK_UPDATE_PREFIX,
    AWARENESS_PREFIX,
    MENTION_UPDATE_PREFIX,
    UPDATE_PREFIX,
    CollabBus,
)
from app.collab.channel import (
    AuthorizedChannel,
    CLOSE_SCHEMA_UPGRADE_REQUIRED,
    WRITE_SUBTYPES,
)
from app.collab.context import (
    current_channel,
    current_connection_id,
    current_connection_user_id,
)
from app.collab.mention_events import (
    EVENT_STATUS_PENDING,
    TERMINAL_STATUSES,
)
from app.collab.protocol import (
    LOCAL_TRANSACTION_SUBTYPE,
    MENTION_BARRIER_SUBTYPE,
    MENTION_INTENT_SUBTYPE,
    OPERATION_GROUP_SUBTYPE,
    MentionOperationConflict,
    YUpdateSource,
    create_mention_ack_message,
    create_mention_barrier_ack_message,
    introduces_new_structs,
    split_mention_barrier_payload,
    split_mention_intent_payload,
    split_operation_group_payload,
    state_vector_client_ids,
    update_client_ids,
)
from app.collab.store import (
    append_mention_update,
    append_update,
    create_checkpoint,
    db_slot,
    first_update_id,
    forget_document,
    get_mention_replay,
    latest_update_id,
    load_state,
    start_checkpoint_clock,
)
from app.collab.schema import (
    ALL_SCHEMA_CAPABILITIES,
    CAP_AGENT_TASK,
    CAP_MENTION,
    doc_required_schema_capabilities,
    doc_required_schema_capabilities_cooperative,
    required_capabilities_after_update,
    update_has_unresolved_structs,
)
from app.core.config import settings
from app.core.timezone import now_utc
from app.models.colsland import (
    ProjectAssetFolder,
    ProjectDocument,
    ProjectDocumentCollab,
    ProjectDocumentMentionEvent,
)

from app.collab.mentions import MentionRejected, validate_mention_permissions

TITLE_MAX_LENGTH = 255
# Standard "internal error" close: the client's edit was not persisted, so it
# must retry instead of assuming the update reached the document.
CLOSE_PERSISTENCE_FAILED = 1011
# The frame announced a group id but could not carry one. Nothing was
# persisted and the client must not assume the edit reached the document.
CLOSE_INVALID_FRAME = 4400
# A plain Yjs frame tried to insert an agentTask block. Such blocks require a
# fenced intent so lease/atomicity checks cannot be bypassed by a stale client.
CLOSE_AGENT_TASK_INTENT_REQUIRED = 4407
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
        log: Logger | None = None,
    ) -> None:
        super().__init__(log=log)
        self._bus = bus
        self._room_locks: dict[str, Lock] = {}
        self._projects: dict[str, UUID] = {}
        self._state_checks: dict[str, int] = {}
        self._dirty: set[str] = set()
        self._pending_updates: dict[str, list[bytes]] = {}
        self.authors: dict[str, UUID] = {}
        # Room-scoped cache of the durable group binding. ``_groups`` maps a
        # declared group to its owner; ``_group_connections`` records which
        # socket is currently using it. A same-user reconnect may take over;
        # a different user never can.
        self._groups: dict[str, dict[UUID, UUID]] = {}
        self._group_connections: dict[str, dict[UUID, UUID | None]] = {}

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
            self._pending_updates.pop(name, None)
            self._groups.pop(name, None)
            self._group_connections.pop(name, None)
            self._projects.pop(name, None)
            self._state_checks.pop(name, None)
            self._room_locks.pop(name, None)
            document_id = UUID(name)
            try:
                await create_checkpoint(document_id, force=True)
            except Exception:  # pragma: no cover - database outage path
                self.log.exception(
                    "Failed to checkpoint collaboration document %s on close", name
                )
            await self._bus.unsubscribe(document_id)
            forget_document(document_id)
        await super().delete_room(name=name)

    async def serve(self, channel: AuthorizedChannel) -> None:
        """Admit an authenticated channel, then serve it in its document room.

        Admission shares the per-document lock with mention application, so a
        legacy socket can never slip between "the room state has no mention"
        and the first mention-bearing update.
        """
        if self._task_group is None:
            raise RuntimeError(
                "The WebsocketServer is not running: use `async with websocket_server:` or "
                "`await websocket_server.start()`"
            )

        try:
            async with create_task_group():
                room = await self.get_room(channel.path)
                await self.start_room(room)
                if not await self._admit(channel, room):
                    if self.auto_clean_rooms:
                        await self._release_unused_room(channel.path, room)
                    return
                await room.serve(channel)
                if self.auto_clean_rooms and not room.clients:
                    await self.delete_room(room=room)
        except Exception as exception:
            self._handle_exception(exception)

    async def _admit(self, channel: AuthorizedChannel, room: YRoom) -> bool:
        """Register a channel only if it can safely receive the current state."""
        async with self._lock_for(channel.path):
            if not self._channel_supports(
                channel, self._room_schema_capabilities(room)
            ):
                await channel.close(CLOSE_SCHEMA_UPGRADE_REQUIRED)
                return False
            room.clients.add(channel)
            return True

    async def _release_unused_room(self, name: str, room: YRoom) -> None:
        """Drop a room loaded for a rejected admission when nobody joined it."""
        async with self._lock_for(name):
            if self.rooms.get(name) is not room or room.clients:
                return
            await self.delete_room(room=room)

    def _room_schema_capabilities(self, room: YRoom) -> frozenset[str]:
        try:
            return doc_required_schema_capabilities(room.ydoc)
        except Exception:
            self.log.exception("Unable to inspect collaboration schema state")
            return ALL_SCHEMA_CAPABILITIES

    def _schema_required_after_update(
        self,
        name: str,
        room: YRoom,
        update: bytes,
        *,
        required_hint: tuple[str, ...] = (),
    ) -> frozenset[str]:
        try:
            return required_capabilities_after_update(
                room.ydoc,
                update,
                required_hint=required_hint,
                pending_updates=self._pending_updates.get(name, ()),
            )
        except Exception:
            self.log.exception("Unable to inspect incoming collaboration update")
            return ALL_SCHEMA_CAPABILITIES

    def _refresh_pending_updates(
        self, name: str, room: YRoom, updates: list[bytes]
    ) -> None:
        """Keep one copy of each update whose structs the live document has not absorbed."""
        state = room.ydoc.get_state()
        pending = [
            update
            for update in dict.fromkeys(updates)
            if update_has_unresolved_structs(update, state)
        ]
        if pending:
            self._pending_updates[name] = pending
        else:
            self._pending_updates.pop(name, None)

    def _apply_room_update(self, name: str, room: YRoom, update: bytes) -> None:
        room.ydoc.apply_update(update)
        self._refresh_pending_updates(
            name, room, [*self._pending_updates.get(name, ()), update]
        )

    @staticmethod
    def _channel_supports(channel: object, required: frozenset[str]) -> bool:
        if not required:
            return True
        checker = getattr(channel, "supports_schema", None)
        if checker is None:
            return True
        return bool(checker(required))

    async def _close_incompatible_clients(
        self, room: YRoom, required: frozenset[str]
    ) -> None:
        """Close legacy-schema sockets before an incompatible update is applied."""
        if not required:
            return
        for client in list(getattr(room, "clients", ())):
            if self._channel_supports(client, required):
                continue
            close = getattr(client, "close", None)
            if close is None:
                continue
            try:
                await close(CLOSE_SCHEMA_UPGRADE_REQUIRED)
            except Exception:  # pragma: no cover - socket already gone
                self.log.exception("Failed to close legacy-schema collaboration socket")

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
        checkpoint_state, updates = await load_state(document_id)
        if checkpoint_state is not None:
            room.ydoc.apply_update(checkpoint_state)
        elif updates:
            # Seed a baseline checkpoint at the first update so the newest
            # document is never invisible in history before the first interval.
            first_id = await first_update_id(document_id)
            if first_id is not None:
                await create_checkpoint(
                    document_id, force=True, through_id=first_id, reason="auto"
                )
        for update in updates:
            room.ydoc.apply_update(update)
        # Every client id already present in the document is observed without
        # an owner, so legacy structs can never be claimed by a user who
        # connects later. Bound ids keep their owner.
        await observe_client_ids(
            document_id, state_vector_client_ids(room.ydoc.get_state())
        )
        start_checkpoint_clock(document_id)
        if len(room.ydoc.get_update()) > settings.COLLAB_MAX_STATE_BYTES:
            raise CollabStateTooLarge(name)
        self._refresh_pending_updates(name, room, updates)
        room.on_message = partial(self._handle_client_message, name)
        self.rooms[name] = room
        self._projects[name] = project_id
        await self._bus.subscribe(document_id)
        room.ready = True
        return room

    async def _persist_update(
        self,
        document_id: UUID,
        update: bytes,
        *,
        source: YUpdateSource,
        author_id: UUID | None,
        client_ids: list[int] | None = None,
        operation_group_id: UUID | None = None,
    ) -> None:
        """Append the event; failures propagate so the caller can fail closed."""
        await append_update(
            document_id,
            update,
            source=source,
            author_id=author_id,
            client_ids=client_ids,
            operation_group_id=operation_group_id,
        )

    async def _close_failed_sender(self, code: int = CLOSE_PERSISTENCE_FAILED) -> None:
        channel = current_channel.get()
        if channel is None:
            return
        try:
            await channel.close(code)
        except Exception:  # pragma: no cover - socket already gone
            self.log.exception("Failed to close collaboration socket")

    async def _classify_update(
        self,
        document_id: UUID,
        subtype: int,
        update: bytes,
        sender_id: UUID | None,
        room: YRoom | None = None,
    ) -> tuple[YUpdateSource, UUID | None, list[int] | None]:
        """Decide provenance strictly from the frame and the payload.

        A sync step reply or a plain sync update is never attributable: the
        payload may contain structs authored by another client. Only an
        explicit local transaction whose Yjs client ids are exclusively bound
        to the sending user is credited to that user.
        """
        if subtype in (LOCAL_TRANSACTION_SUBTYPE, OPERATION_GROUP_SUBTYPE):
            client_ids = update_client_ids(update)
            verified = sender_id is not None and await classify_local_transaction(
                document_id, sender_id, client_ids
            )
            if not verified:
                self.log.info(
                    "Unverified local transaction for %s from client ids %s",
                    document_id,
                    client_ids,
                )
            return (
                YUpdateSource.LOCAL_TRANSACTION,
                sender_id if verified else None,
                client_ids,
            )
        # A sync payload normally repeats structures the document already has.
        # When it introduces new ones (a reloaded client pushing its state) the
        # content is real and must stay in history; it may only be credited to
        # the sender when every one of those client ids is already bound to
        # them. Otherwise it is a content-bearing but unattributed operation.
        current_state = room.ydoc.get_state() if room is not None else b""
        if room is not None and introduces_new_structs(update, current_state):
            client_ids = update_client_ids(update)
            verified = sender_id is not None and await structs_owned_by(
                document_id, sender_id, client_ids or []
            )
            return (
                YUpdateSource.SYNC_CONTENT,
                sender_id if verified else None,
                client_ids,
            )
        if subtype == YSyncMessageType.SYNC_STEP2:
            return YUpdateSource.SYNC_STEP2, None, None
        return YUpdateSource.SYNC_UPDATE, None, None

    async def _resolve_operation_group(
        self,
        name: str,
        document_id: UUID,
        group_id: UUID | None,
        sender_id: UUID | None,
        connection_id: UUID | None,
    ) -> UUID | None:
        """Return the group id the sender may use, or ``None`` to drop it.

        The group is a client-declared label, never proof of authorship. The
        first authenticated user to send it becomes its permanent owner; a
        different user reusing the id is refused (the update is still stored,
        just without a group). The same user may resume the group on a new
        connection after a reconnect, which is why the durable binding is
        user-scoped while the live connection is only tracked here.
        """
        if group_id is None or sender_id is None:
            return None
        groups = self._groups.setdefault(name, {})
        connections = self._group_connections.setdefault(name, {})
        owner = groups.get(group_id)
        if owner is None:
            if not await claim_operation_group(document_id, group_id, sender_id):
                self.log.info(
                    "Refusing operation group %s for %s: already owned by another user",
                    group_id,
                    document_id,
                )
                return None
            groups[group_id] = sender_id
            connections[group_id] = connection_id
            return group_id
        if owner != sender_id:
            self.log.info(
                "Refusing operation group %s for %s: sender %s is not the owner",
                group_id,
                document_id,
                sender_id,
            )
            return None
        if connections.get(group_id) != connection_id:
            self.log.info(
                "Operation group %s resumed for %s on a new connection",
                group_id,
                document_id,
            )
            connections[group_id] = connection_id
        return group_id

    async def _handle_client_message(self, name: str, message: bytes) -> bool:
        """Persist content updates before fan-out and handle mention intents."""
        if len(message) >= 2 and message[0] == YMessageType.SYNC:
            if message[1] == MENTION_BARRIER_SUBTYPE:
                # Checked before the generic sync path so a truncated barrier
                # closes the socket instead of reaching pycrdt's dispatcher.
                await self._handle_mention_barrier(name, message[2:])
                return True
        if len(message) > 2 and message[0] == YMessageType.SYNC:
            if message[1] == MENTION_INTENT_SUBTYPE:
                await self._handle_mention_intent(name, message[2:])
                return True
            if message[1] in WRITE_SUBTYPES:
                body = message[2:]
                group_id: UUID | None = None
                update: bytes | None = None
                room = self.rooms.get(name)
                if message[1] == OPERATION_GROUP_SUBTYPE:
                    parsed = split_operation_group_payload(body)
                    if parsed is None:
                        self.log.info("Malformed operation group frame for %s", name)
                        await self._close_failed_sender(CLOSE_INVALID_FRAME)
                        return True
                    group_id, update = parsed
                else:
                    update = read_message(body)
                if update:
                    if room is None:
                        self.log.info(
                            "Rejecting collaboration update for unloaded room %s", name
                        )
                        await self._close_failed_sender(CLOSE_INVALID_FRAME)
                        return True
                    document_id = UUID(name)
                    required_schema = self._schema_required_after_update(
                        name, room, update
                    )
                    sender_channel = current_channel.get()
                    if not self._channel_supports(sender_channel, required_schema):
                        close = getattr(sender_channel, "close", None)
                        if close is not None:
                            await close(CLOSE_SCHEMA_UPGRADE_REQUIRED)
                        return True
                    sender_id = current_connection_user_id.get()
                    try:
                        source, author_id, client_ids = await self._classify_update(
                            document_id,
                            message[1],
                            update,
                            sender_id,
                            room,
                        )
                        try:
                            operation_group_id = await self._resolve_operation_group(
                                name,
                                document_id,
                                group_id,
                                sender_id,
                                current_connection_id.get(),
                            )
                        except Exception:
                            self.log.exception(
                                "Could not resolve operation group for %s", name
                            )
                            operation_group_id = None
                        await self._persist_update(
                            document_id,
                            update,
                            source=source,
                            author_id=author_id,
                            client_ids=client_ids,
                            operation_group_id=operation_group_id,
                        )
                    except Exception:
                        self.log.exception(
                            "Refusing unpersisted collaboration update for %s", name
                        )
                        await self._close_failed_sender()
                        return True
                    if author_id is not None:
                        self.note_author(name, author_id)
                    await self._bus.publish(document_id, UPDATE_PREFIX + update)
                    self._dirty.add(name)
                    async with self._lock_for(name):
                        required_schema = self._schema_required_after_update(
                            name, room, update
                        )
                        await self._close_incompatible_clients(room, required_schema)
                        self._apply_room_update(name, room, update)
                # Apply all write subtypes here, under the admission lock;
                # YRoom must not apply the same sync frame after the lock exits.
                return True
        elif message[0] == YMessageType.AWARENESS:
            await self._bus.publish(UUID(name), AWARENESS_PREFIX + message)
        return False

    async def _handle_mention_barrier(self, name: str, payload: bytes) -> None:
        """Record the same-socket persistence point a leave-block release uses.

        The room's ``on_message`` coroutine is awaited frame by frame, so every
        earlier update on this connection (including delete sets, which never
        advance a state vector) is already committed when this runs. The ACK
        therefore certifies an ordering fact, not a client-supplied claim.
        """
        mention_id = split_mention_barrier_payload(payload)
        channel = current_channel.get()
        sender_id = current_connection_user_id.get()
        if mention_id is None or channel is None or sender_id is None:
            await self._close_failed_sender(CLOSE_INVALID_FRAME)
            return
        if name not in self.rooms:
            await self._close_failed_sender(CLOSE_INVALID_FRAME)
            return

        durable = False
        try:
            event = await ProjectDocumentMentionEvent.filter(
                document_id=UUID(name),
                mention_id=mention_id,
                actor_id=sender_id,
            ).first()
            if event is not None and event.status not in TERMINAL_STATUSES:
                update_id = await latest_update_id(UUID(name))
                if update_id is not None:
                    now = now_utc()
                    updated = await ProjectDocumentMentionEvent.filter(
                        id=event.id, status=EVENT_STATUS_PENDING
                    ).update(
                        barrier_update_id=update_id,
                        barrier_at=now,
                        updated_at=now,
                    )
                    # A concurrent release may already have consumed this
                    # barrier; a non-terminal event is still safe to release.
                    durable = bool(updated) or event.status != EVENT_STATUS_PENDING
        except Exception:
            self.log.exception(
                "Failed to record mention durability barrier for %s", name
            )

        try:
            await channel.send(
                create_mention_barrier_ack_message(mention_id, durable=durable)
            )
        except Exception:  # pragma: no cover - socket already gone
            self.log.exception(
                "Failed to acknowledge mention durability barrier for %s", name
            )

    async def _handle_mention_intent(self, name: str, payload: bytes) -> None:
        intent = split_mention_intent_payload(payload)
        channel = current_channel.get()
        sender_id = current_connection_user_id.get()
        if intent is None or channel is None or sender_id is None:
            await self._close_failed_sender(CLOSE_INVALID_FRAME)
            return
        if not self._channel_supports(channel, frozenset({CAP_MENTION})):
            close = getattr(channel, "close", None)
            if close is not None:
                await close(CLOSE_SCHEMA_UPGRADE_REQUIRED)
            return

        document_id = UUID(name)
        room = self.rooms.get(name)
        if room is None:
            await self._close_failed_sender(CLOSE_INVALID_FRAME)
            return

        try:
            result = await get_mention_replay(document_id, intent, sender_id)
            if result is None:
                context = await validate_mention_permissions(
                    document_id, sender_id, intent.recipient_id
                )
                result = await append_mention_update(document_id, intent, context)
        except MentionOperationConflict:
            await channel.send(
                create_mention_ack_message(intent.operation_id, error_code=2)
            )
            return
        except MentionRejected as exc:
            # The ACK only carries a generic rejection code; keep the reason in
            # the server log so operators can tell eligibility from protocol
            # failures. Reason strings never include document content.
            self.log.info("Document mention rejected for %s: %s", name, exc)
            await channel.send(
                create_mention_ack_message(intent.operation_id, error_code=1)
            )
            return
        except Exception:
            self.log.exception("Refusing unpersisted document mention for %s", name)
            await self._close_failed_sender()
            return
        try:
            # Re-applying a committed Yjs delta is idempotent. Retries therefore
            # repair both a missed ACK and a partial cross-worker fan-out.
            async with self._lock_for(name):
                await self._close_incompatible_clients(
                    room,
                    self._schema_required_after_update(
                        name,
                        room,
                        intent.update,
                        required_hint=(CAP_MENTION,),
                    ),
                )
                self._apply_room_update(name, room, intent.update)
            await self._bus.publish(document_id, MENTION_UPDATE_PREFIX + intent.update)
            await channel.send(
                create_mention_ack_message(intent.operation_id, update=intent.update)
            )
            self._dirty.add(name)
            self.note_author(name, sender_id)
        except Exception:
            self.log.exception(
                "Mention persisted but WebSocket acknowledgement/fan-out failed for %s",
                name,
            )
            await self._close_failed_sender()

    async def handle_bus_message(self, document_id: UUID, payload: bytes) -> None:
        """Apply an update published by another worker to the local room."""
        if not payload:
            return
        name = str(document_id)
        room = self.rooms.get(name)
        if room is None:
            return
        kind, body = payload[:1], payload[1:]
        if kind in (
            UPDATE_PREFIX,
            MENTION_UPDATE_PREFIX,
            AGENT_TASK_UPDATE_PREFIX,
        ):
            async with self._lock_for(name):
                if kind == AGENT_TASK_UPDATE_PREFIX:
                    hint = (CAP_AGENT_TASK,)
                elif kind == MENTION_UPDATE_PREFIX:
                    hint = (CAP_MENTION,)
                else:
                    hint = ()
                await self._close_incompatible_clients(
                    room,
                    self._schema_required_after_update(
                        name, room, body, required_hint=hint
                    ),
                )
                self._apply_room_update(name, room, body)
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

    async def _resync_schema_capabilities(
        self,
        room: YRoom,
        pending_updates: list[bytes],
        checkpoint_state: bytes | None,
        updates: list[bytes],
    ) -> frozenset[str]:
        """Capabilities needed once resync state reaches the live room.

        The durable checkpoint may omit structs Yjs buffered while waiting for
        a dependency, and the live room may still retain them as pending
        updates. Replay live state, pending updates, and loaded rows together so
        a dependency arriving in the log cannot integrate a formula into a room
        whose legacy clients were never closed. Accumulate requirements after
        every replay step because a formula introduced by one update and
        deleted by a later one still briefly reaches the room's broadcast
        queue. The caller holds the room lock across these awaits so admission
        stays excluded while analysis yields to the event loop.
        """
        required: set[str] = set()
        candidate = Doc()

        async def replay(state: bytes) -> None:
            candidate.apply_update(state)
            required.update(
                await doc_required_schema_capabilities_cooperative(candidate)
            )
            await checkpoint()

        try:
            await replay(room.ydoc.get_update())
            for pending_update in pending_updates:
                await replay(pending_update)
            if checkpoint_state is not None:
                await replay(checkpoint_state)
            for update in updates:
                await replay(update)
            return frozenset(required)
        except Exception:
            self.log.exception("Unable to inspect collaboration resync state")
            return ALL_SCHEMA_CAPABILITIES

    async def resync_rooms(self) -> None:
        """Replay the persisted log into every local room (idempotent)."""
        for name, room in list(self.rooms.items()):
            try:
                checkpoint_state, updates = await load_state(UUID(name))
                async with self._lock_for(name):
                    pending_updates = self._pending_updates.get(name, ())
                    await self._close_incompatible_clients(
                        room,
                        await self._resync_schema_capabilities(
                            room, pending_updates, checkpoint_state, updates
                        ),
                    )
                    if checkpoint_state is not None:
                        room.ydoc.apply_update(checkpoint_state)
                    for update in updates:
                        room.ydoc.apply_update(update)
                    self._refresh_pending_updates(
                        name, room, [*pending_updates, *updates]
                    )
            except Exception:  # pragma: no cover - database outage path
                self.log.exception("Failed to resync collaboration room %s", name)

    async def revalidate_connections(self) -> None:
        """Close sockets whose owner lost access; downgrade revoked editors."""
        from app.collab.auth import revalidate, revalidate_edit

        for name, room in list(self.rooms.items()):
            project_id = self._projects.get(name)
            if project_id is None or not room.clients:
                continue
            required_schema = (
                self._room_schema_capabilities(room)
                if getattr(room, "ydoc", None) is not None
                else frozenset()
            )
            for client in list(room.clients):
                if not isinstance(client, AuthorizedChannel):
                    continue
                if not self._channel_supports(client, required_schema):
                    self.log.info(
                        "Closing legacy-schema collaboration socket: %s", name
                    )
                    await client.close(CLOSE_SCHEMA_UPGRADE_REQUIRED)
                    continue
                allowed = await revalidate(client.user_id, project_id, UUID(name))
                if not allowed:
                    self.log.info(
                        "Closing collaboration socket without live access: %s", name
                    )
                    await client.close(4403)
                    continue
                if client.read_only:
                    continue
                # A live socket keeps its original writable channel; re-check the
                # write capability so a demoted editor cannot keep editing.
                if not await revalidate_edit(client.user_id, project_id, UUID(name)):
                    self.log.info(
                        "Downgrading collaboration socket to read-only: %s", name
                    )
                    client.read_only = True

    def note_author(self, room: str, user_id: UUID) -> None:
        """Remember the latest verified local editor for document metadata.

        Never called for sync step replies or unverified updates: the document
        ``updated_by`` field must not claim whoever happened to send a frame.
        """
        self.authors[room] = user_id

    async def checkpoint_rooms(self) -> None:
        """Create interval checkpoints for open rooms with new updates."""
        for name in list(self.rooms):
            try:
                await create_checkpoint(UUID(name))
            except Exception:  # pragma: no cover - database outage path
                self.log.exception("Collaboration checkpoint failed for %s", name)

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
    checkpoint_every = max(
        1, int(settings.COLLAB_CHECKPOINT_INTERVAL_SECONDS / interval)
    )
    while True:
        await sleep(interval)
        ticks += 1
        try:
            await server.flush_dirty_rooms()
            if ticks % checkpoint_every == 0:
                await server.checkpoint_rooms()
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
