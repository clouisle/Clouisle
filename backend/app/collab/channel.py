"""Per-connection WebSocket channel wrapper for collaboration rooms."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any
from uuid import UUID, uuid4

from pycrdt import YMessageType, YSyncMessageType, read_message

from app.collab.context import (
    current_channel,
    current_connection_id,
    current_connection_user_id,
)
from app.collab.protocol import (
    LOCAL_TRANSACTION_SUBTYPE,
    MENTION_INTENT_SUBTYPE,
    OPERATION_GROUP_ID_LENGTH,
    OPERATION_GROUP_SUBTYPE,
    split_mention_intent_payload,
)
from app.collab.schema import (
    CAP_AGENT_TASK,
    CAP_MATH,
    CAP_MENTION,
    normalize_schema_capabilities,
)
from app.core.config import settings

# Messages that carry document content. A viewer may still request the
# document state (SYNC_STEP1) and exchange awareness messages, but must never
# be able to push content changes, including declared local transactions.
WRITE_SUBTYPES = frozenset(
    {
        YSyncMessageType.SYNC_STEP2,
        YSyncMessageType.SYNC_UPDATE,
        LOCAL_TRANSACTION_SUBTYPE,
        OPERATION_GROUP_SUBTYPE,
        MENTION_INTENT_SUBTYPE,
    }
)

CLOSE_PAYLOAD_TOO_LARGE = 4409
# A live socket whose editor cannot represent inline mention nodes is closed
# before the room applies a mention-bearing update.
CLOSE_SCHEMA_UPGRADE_REQUIRED = 4406


class AuthorizedChannel:
    """Filters viewer writes, tracks the frame sender and enforces payload limits."""

    def __init__(
        self,
        channel: Any,
        *,
        room: str,
        user_id: UUID | None,
        read_only: bool,
        on_close: Callable[[int], Awaitable[None]] | None = None,
        max_update_bytes: int | None = None,
        max_awareness_bytes: int | None = None,
        schema_capabilities: object = None,
        mention_schema: bool | None = None,
        agent_task_schema: bool | None = None,
        math_schema: bool | None = None,
    ) -> None:
        self._channel = channel
        self.room = room
        self.user_id = user_id
        self.connection_id = uuid4()
        self.read_only = read_only
        self._closed = False
        self._on_close = on_close
        self.schema_capabilities = normalize_schema_capabilities(
            schema_capabilities,
            mention_schema=mention_schema,
            agent_task_schema=agent_task_schema,
            math_schema=math_schema,
        )
        self._max_update_bytes = (
            max_update_bytes
            if max_update_bytes is not None
            else settings.COLLAB_MAX_UPDATE_BYTES
        )
        self._max_awareness_bytes = (
            max_awareness_bytes
            if max_awareness_bytes is not None
            else settings.COLLAB_MAX_AWARENESS_BYTES
        )

    @property
    def path(self) -> str:
        # The room server keys rooms by ``channel.path``; expose the document
        # id instead of the WebSocket URL path.
        return self.room

    @property
    def mention_schema(self) -> bool:
        return CAP_MENTION in self.schema_capabilities

    @property
    def agent_task_schema(self) -> bool:
        return CAP_AGENT_TASK in self.schema_capabilities

    @property
    def math_schema(self) -> bool:
        return CAP_MATH in self.schema_capabilities

    def supports_schema(self, required: object) -> bool:
        """Whether this client can represent every required schema capability."""
        return normalize_schema_capabilities(required).issubset(
            self.schema_capabilities
        )

    async def send(self, message: bytes) -> None:
        # Once closed, a room broadcast may still iterate this channel until
        # ``YRoom.serve`` unwinds and removes it. Dropping here guarantees a
        # legacy-schema socket never receives state from the update that
        # triggered its close.
        if self._closed:
            return
        await self._channel.send(message)

    async def recv(self) -> bytes:
        while True:
            message = await self._channel.recv()
            if self._violates_limits(message):
                await self.close(CLOSE_PAYLOAD_TOO_LARGE)
                raise StopAsyncIteration
            if self._is_blocked(message):
                continue
            # ``YRoom.serve`` processes this message in the same task right
            # after ``recv`` returns, so the room can read the socket sender.
            current_connection_user_id.set(self.user_id)
            current_connection_id.set(self.connection_id)
            current_channel.set(self)
            return message

    async def close(self, code: int = 1000) -> None:
        """Close the underlying socket, e.g. on payload or schema mismatch."""
        if self._closed:
            return
        # Set before awaiting the transport close so concurrent sends drop.
        self._closed = True
        if self._on_close is not None:
            await self._on_close(code)

    def _is_blocked(self, message: bytes) -> bool:
        if not self.read_only or len(message) < 2:
            return False
        if message[0] != YMessageType.SYNC:
            return False
        return message[1] in WRITE_SUBTYPES

    def _violates_limits(self, message: bytes) -> bool:
        if len(message) < 2:
            return False
        if message[0] == YMessageType.AWARENESS:
            return len(message) > self._max_awareness_bytes
        if message[0] != YMessageType.SYNC or message[1] not in WRITE_SUBTYPES:
            return False
        if message[1] == MENTION_INTENT_SUBTYPE:
            intent = split_mention_intent_payload(message[2:])
            return intent is None or len(intent.update) > self._max_update_bytes
        if message[1] == OPERATION_GROUP_SUBTYPE:
            body = message[2:]
            if len(body) < OPERATION_GROUP_ID_LENGTH:
                # Malformed framing is rejected by the room server, not here.
                return False
            try:
                update = read_message(body[OPERATION_GROUP_ID_LENGTH:])
            except Exception:
                return True
            return len(update) > self._max_update_bytes
        try:
            update = read_message(message[2:])
        except Exception:
            return True
        return len(update) > self._max_update_bytes

    def __aiter__(self) -> AuthorizedChannel:
        return self

    async def __anext__(self) -> bytes:
        return await self.recv()
