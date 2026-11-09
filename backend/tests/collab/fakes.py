from __future__ import annotations

from uuid import UUID

from app.collab.bus import CollabBus


class InMemoryBusHub:
    """Delivers published messages to peer buses that host the document."""

    def __init__(self) -> None:
        self.buses: list[InMemoryCollabBus] = []

    async def publish(
        self, origin: InMemoryCollabBus, document_id: UUID, payload: bytes
    ) -> None:
        for bus in list(self.buses):
            if bus is origin:
                continue
            await bus.deliver(document_id, payload)


class InMemoryCollabBus(CollabBus):
    def __init__(self, hub: InMemoryBusHub) -> None:
        self._hub = hub
        self._receiver = None
        self._reconnected_hook = None
        self.subscriptions: set[UUID] = set()
        self.deliver_messages = True
        hub.buses.append(self)

    def set_receiver(self, receiver) -> None:
        self._receiver = receiver

    def set_reconnected_hook(self, hook) -> None:
        self._reconnected_hook = hook

    async def start(self) -> None:
        return

    async def stop(self) -> None:
        if self in self._hub.buses:
            self._hub.buses.remove(self)

    async def subscribe(self, document_id: UUID) -> None:
        self.subscriptions.add(document_id)

    async def unsubscribe(self, document_id: UUID) -> None:
        self.subscriptions.discard(document_id)

    async def publish(self, document_id: UUID, payload: bytes) -> None:
        await self._hub.publish(self, document_id, payload)

    async def deliver(self, document_id: UUID, payload: bytes) -> None:
        if not self.deliver_messages:
            return
        if document_id in self.subscriptions and self._receiver is not None:
            await self._receiver(document_id, payload)

    async def reconnect(self) -> None:
        self.deliver_messages = True
        if self._reconnected_hook is not None:
            await self._reconnected_hook()
