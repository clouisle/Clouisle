"""Per-connection WebSocket channel wrapper for collaboration rooms."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any
from uuid import UUID

from pycrdt import YMessageType, YSyncMessageType, read_message

from app.core.config import settings

# Messages that carry document content. A viewer may still request the
# document state (SYNC_STEP1) and exchange awareness messages, but must never
# be able to push content changes.
WRITE_SUBTYPES = frozenset({YSyncMessageType.SYNC_STEP2, YSyncMessageType.SYNC_UPDATE})

CLOSE_PAYLOAD_TOO_LARGE = 4409


class AuthorizedChannel:
    """Filters viewer writes, attributes updates and enforces payload limits."""

    def __init__(
        self,
        channel: Any,
        *,
        room: str,
        user_id: UUID,
        read_only: bool,
        on_update: Callable[[str, UUID], None] | None = None,
        on_close: Callable[[int], Awaitable[None]] | None = None,
        max_update_bytes: int | None = None,
        max_awareness_bytes: int | None = None,
    ) -> None:
        self._channel = channel
        self.room = room
        self.user_id = user_id
        self.read_only = read_only
        self._on_update = on_update
        self._on_close = on_close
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

    async def send(self, message: bytes) -> None:
        await self._channel.send(message)

    async def recv(self) -> bytes:
        while True:
            message = await self._channel.recv()
            if self._violates_limits(message):
                await self.close(CLOSE_PAYLOAD_TOO_LARGE)
                raise StopAsyncIteration
            if self._is_blocked(message):
                continue
            if (
                self._on_update is not None
                and len(message) > 1
                and message[0] == YMessageType.SYNC
                and message[1] in WRITE_SUBTYPES
            ):
                self._on_update(self.room, self.user_id)
            return message

    async def close(self, code: int = 1000) -> None:
        """Close the underlying socket, e.g. on payload or authorization failure."""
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
        try:
            update = read_message(message[2:])
        except Exception:
            return True
        return len(update) > self._max_update_bytes

    def __aiter__(self) -> AuthorizedChannel:
        return self

    async def __anext__(self) -> bytes:
        return await self.recv()
