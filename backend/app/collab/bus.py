"""Cross-worker fan-out for collaboration updates and presence.

Every API worker serves WebSocket rooms for the documents its clients opened.
Updates must reach the other workers hosting the same document, so each worker
publishes them to Redis and applies the updates published by its peers.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from uuid import UUID, uuid4

import redis.asyncio as redis

from app.core.config import settings

logger = logging.getLogger(__name__)

CHANNEL_PREFIX = "colsland:collab:"
ORIGIN_LENGTH = 16
UPDATE_PREFIX = b"U"
# A committed inline-mention delta. Receivers must close legacy-schema clients
# before applying it so they never relay an unknown node; the distinct prefix
# couples the close to the update atomically (a lost message applies neither).
MENTION_UPDATE_PREFIX = b"M"
# Agent-task block updates must reach workers that still hold clients which
# cannot represent the new node, so they close those sockets before applying.
# The byte must not collide with awareness ("A"), or awareness payloads would
# be applied to the room document as Yjs updates.
AGENT_TASK_UPDATE_PREFIX = b"T"
AWARENESS_PREFIX = b"A"

Receiver = Callable[[UUID, bytes], Awaitable[None]]
ReconnectHook = Callable[[], Awaitable[None]]


def channel_for(document_id: UUID) -> bytes:
    return f"{CHANNEL_PREFIX}{document_id}".encode()


class CollabBus:
    """Minimal publish/subscribe interface used by the room server."""

    def set_receiver(self, receiver: Receiver) -> None:  # pragma: no cover - interface
        raise NotImplementedError

    def set_reconnected_hook(  # pragma: no cover - interface
        self, hook: ReconnectHook | None
    ) -> None:
        raise NotImplementedError

    async def start(self) -> None:  # pragma: no cover - interface
        raise NotImplementedError

    async def stop(self) -> None:  # pragma: no cover - interface
        raise NotImplementedError

    async def subscribe(
        self, document_id: UUID
    ) -> None:  # pragma: no cover - interface
        raise NotImplementedError

    async def unsubscribe(
        self, document_id: UUID
    ) -> None:  # pragma: no cover - interface
        raise NotImplementedError

    async def publish(
        self, document_id: UUID, payload: bytes
    ) -> None:  # pragma: no cover
        raise NotImplementedError


class RedisCollabBus(CollabBus):
    """Redis pub/sub bridge shared by every API process."""

    def __init__(self, client: redis.Redis | None = None) -> None:
        self._origin = uuid4().bytes
        self._redis = client or redis.Redis(
            host=settings.REDIS_HOST,
            port=settings.REDIS_PORT,
            password=settings.REDIS_PASSWORD,
            decode_responses=False,
        )
        self._pubsub = self._redis.pubsub()
        self._channels: set[bytes] = set()
        self._receiver: Receiver | None = None
        self._reconnected_hook: ReconnectHook | None = None
        self._task: asyncio.Task[None] | None = None

    def set_receiver(self, receiver: Receiver) -> None:
        self._receiver = receiver

    def set_reconnected_hook(self, hook: ReconnectHook | None) -> None:
        self._reconnected_hook = hook

    async def start(self) -> None:
        # The listener connects lazily on the first subscription: a worker that
        # never hosts a document should not hold a pub/sub connection.
        return

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None
        await self._pubsub.aclose()
        await self._redis.aclose()

    async def subscribe(self, document_id: UUID) -> None:
        channel = channel_for(document_id)
        self._channels.add(channel)
        await self._pubsub.subscribe(channel)
        if self._task is None:
            self._task = asyncio.create_task(self._listen())

    async def unsubscribe(self, document_id: UUID) -> None:
        channel = channel_for(document_id)
        self._channels.discard(channel)
        await self._pubsub.unsubscribe(channel)

    async def publish(self, document_id: UUID, payload: bytes) -> None:
        try:
            await self._redis.publish(channel_for(document_id), self._origin + payload)
        except Exception:  # pragma: no cover - Redis outage path
            logger.exception("Failed to publish collaboration update")

    async def _listen(self) -> None:
        while True:
            try:
                message = await self._pubsub.get_message(
                    ignore_subscribe_messages=True, timeout=1.0
                )
                if message is None:
                    continue
                data = message.get("data") or b""
                if len(data) <= ORIGIN_LENGTH:
                    continue
                if data[:ORIGIN_LENGTH] == self._origin:
                    continue
                channel = message.get("channel") or b""
                try:
                    document_id = UUID(channel.decode().removeprefix(CHANNEL_PREFIX))
                except (UnicodeDecodeError, ValueError):
                    continue
                receiver = self._receiver
                if receiver is not None:
                    await receiver(document_id, data[ORIGIN_LENGTH:])
            except asyncio.CancelledError:
                raise
            except Exception:  # pragma: no cover - Redis outage path
                logger.exception("Collaboration bus listener failed; reconnecting")
                await asyncio.sleep(1)
                try:
                    for channel in list(self._channels):
                        await self._pubsub.subscribe(channel)
                except Exception:
                    logger.exception("Failed to restore collaboration subscription")
                    continue
                hook = self._reconnected_hook
                if hook is not None:
                    await hook()
