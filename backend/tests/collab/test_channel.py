from uuid import uuid4

import pytest
from pycrdt import YMessageType, YSyncMessageType

from app.collab.channel import AuthorizedChannel


class FakeChannel:
    path = "/collab/whatever"

    def __init__(self, messages):
        self._messages = list(messages)
        self.sent: list[bytes] = []

    async def send(self, message: bytes) -> None:
        self.sent.append(message)

    async def recv(self) -> bytes:
        if not self._messages:
            raise StopAsyncIteration
        return self._messages.pop(0)

    def __aiter__(self):
        return self

    async def __anext__(self):
        return await self.recv()


def _sync(subtype: YSyncMessageType) -> bytes:
    return bytes([YMessageType.SYNC, subtype]) + b"payload"


def _awareness() -> bytes:
    return bytes([YMessageType.AWARENESS]) + b"payload"


@pytest.mark.anyio
async def test_read_only_channel_drops_content_updates_but_allows_state_requests():
    channel = FakeChannel(
        [
            _sync(YSyncMessageType.SYNC_STEP1),
            _sync(YSyncMessageType.SYNC_STEP2),
            _sync(YSyncMessageType.SYNC_UPDATE),
            _awareness(),
        ]
    )
    seen = []
    wrapper = AuthorizedChannel(
        channel,
        room=str(uuid4()),
        user_id=uuid4(),
        read_only=True,
        on_update=lambda room, user: seen.append((room, user)),
    )

    messages = [message async for message in wrapper]

    assert messages == [_sync(YSyncMessageType.SYNC_STEP1), _awareness()]
    assert seen == []


@pytest.mark.anyio
async def test_writable_channel_passes_updates_and_attributes_author():
    room = str(uuid4())
    user_id = uuid4()
    seen = []
    channel = FakeChannel([_sync(YSyncMessageType.SYNC_UPDATE), _awareness()])
    wrapper = AuthorizedChannel(
        channel,
        room=room,
        user_id=user_id,
        read_only=False,
        on_update=lambda room_name, author: seen.append((room_name, author)),
    )

    messages = [message async for message in wrapper]

    assert len(messages) == 2
    assert seen == [(room, user_id)]
    assert wrapper.path == room
