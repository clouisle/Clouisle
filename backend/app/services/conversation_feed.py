"""Owner-scoped wakeups for active Agent conversations.

A PostgreSQL LISTEN connection is shared by subscribers in an API process. The
notification is only a wakeup: all visible data comes from authorized rows.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from typing import Any, cast
from uuid import UUID

import asyncpg
from tortoise import Tortoise
from tortoise.backends.asyncpg.client import AsyncpgDBClient

from app.api.chat_history_origin import history_origin_filter, run_matches_origin
from app.models.agent import Conversation
from app.models.agent_run import AgentRun, AgentRunStatus
from app.services.conversation_origin import external_conversation_ids

CHANNEL = "clouisle_chat_feed"
HEARTBEAT_SECONDS = 15
# Reconnect regularly so token expiry and access revocation are rechecked.
MAX_CONNECTION_SECONDS = 600
ACTIVE_STATUSES = (
    AgentRunStatus.QUEUED,
    AgentRunStatus.RUNNING,
    AgentRunStatus.STOPPING,
    AgentRunStatus.COMPLETING,
    AgentRunStatus.WAITING,
)


class ConversationFeedHub:
    def __init__(self) -> None:
        self._lock = asyncio.Lock()
        self._connection: Any = None
        self._subscribers: dict[str, set[asyncio.Queue[str]]] = {}

    def _notify(self, _connection: Any, _pid: int, _channel: str, payload: str) -> None:
        scope, _, table = payload.rpartition(":")
        for queue in tuple(self._subscribers.get(scope, ())):
            notification = "conversation" if table == "conversations" else "run"
            # A conversation change takes precedence over a run change.
            if not queue.empty():
                previous = queue.get_nowait()
                if previous in {"closed", "conversation"}:
                    notification = previous
            queue.put_nowait(notification)

    def _terminated(self, connection: Any) -> None:
        if connection is not self._connection:
            return
        self._connection = None
        for queues in tuple(self._subscribers.values()):
            for queue in tuple(queues):
                if not queue.empty():
                    queue.get_nowait()
                queue.put_nowait("closed")

    async def subscribe(self, scope: str) -> asyncio.Queue[str]:
        async with self._lock:
            if self._connection is None or self._connection.is_closed():
                database = cast(AsyncpgDBClient, Tortoise.get_connection("default"))
                connection = await asyncpg.connect(
                    host=database.host,
                    port=database.port,
                    user=database.user,
                    password=database.password,
                    database=database.database,
                    server_settings=database.server_settings,
                    **database.extra,
                )
                try:
                    connection.add_termination_listener(self._terminated)
                    await connection.add_listener(CHANNEL, self._notify)
                except BaseException:
                    await connection.close()
                    raise
                self._connection = connection
            queue: asyncio.Queue[str] = asyncio.Queue(maxsize=1)
            self._subscribers.setdefault(scope, set()).add(queue)
            return queue

    async def unsubscribe(self, scope: str, queue: asyncio.Queue[str]) -> None:
        async with self._lock:
            subscribers = self._subscribers.get(scope)
            if subscribers is not None:
                subscribers.discard(queue)
                if not subscribers:
                    self._subscribers.pop(scope, None)
            if not self._subscribers and self._connection is not None:
                connection, self._connection = self._connection, None
                await connection.close()


hub = ConversationFeedHub()


async def active_conversation_snapshot(
    agent_id: UUID, user: Any
) -> list[dict[str, str]]:
    """Read only platform-chat runs belonging to an owned, visible history."""
    runs = await AgentRun.filter(
        agent_id=agent_id,
        user_id=user.id,
        api_key_id__isnull=True,
        status__in=ACTIVE_STATUSES,
    ).order_by("-submitted_at")
    if not runs:
        return []
    candidates = list({run.conversation_id for run in runs if run_matches_origin(run)})
    if not candidates:
        return []
    conversations = cast(
        list[UUID],
        await Conversation.filter(
            id__in=candidates,
            agent_id=agent_id,
            user_id=user.id,
            **history_origin_filter(),
        ).values_list("id", flat=True),
    )
    excluded = await external_conversation_ids(conversations)
    visible = set(conversations) - excluded
    items: list[dict[str, str]] = []
    seen: set[UUID] = set()
    for run in runs:
        if run.conversation_id not in visible or run.conversation_id in seen:
            continue
        seen.add(run.conversation_id)
        items.append(
            {
                "conversation_id": str(run.conversation_id),
                "run_id": str(run.id),
                "status": run.status.value,
            }
        )
    return items


async def conversation_feed(agent_id: UUID, user: Any) -> AsyncIterator[str]:
    scope = f"{user.id}:{agent_id}"
    # LISTEN must commit before the initial read, so concurrent changes cannot
    # fall in the gap between the snapshot and notification registration.
    queue = await hub.subscribe(scope)
    loop = asyncio.get_running_loop()
    deadline = loop.time() + MAX_CONNECTION_SECONDS
    changed = False
    conversations_changed = False
    try:
        while True:
            items = await active_conversation_snapshot(agent_id, user)
            data = json.dumps(
                {
                    "items": items,
                    "changed": changed,
                    "conversations_changed": conversations_changed,
                }
            )
            yield f"event: snapshot\ndata: {data}\n\n"
            remaining = deadline - loop.time()
            if remaining <= 0:
                break
            while remaining > 0:
                try:
                    notification = await asyncio.wait_for(
                        queue.get(), timeout=min(HEARTBEAT_SECONDS, remaining)
                    )
                except TimeoutError:
                    yield ": ping\n\n"
                    remaining = deadline - loop.time()
                    continue
                if notification == "closed":
                    return
                changed = True
                conversations_changed = notification == "conversation"
                break
            else:
                break
    finally:
        await hub.unsubscribe(scope, queue)
