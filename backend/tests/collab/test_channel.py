from uuid import uuid4

import pytest
from pycrdt import YMessageType, YSyncMessageType, write_message

from app.collab.channel import CLOSE_SCHEMA_UPGRADE_REQUIRED, AuthorizedChannel
from app.collab.protocol import (
    LOCAL_TRANSACTION_SUBTYPE,
    OPERATION_GROUP_SUBTYPE,
    create_operation_group_message,
    split_operation_group_payload,
)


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


def _local_transaction(update: bytes = b"\x00\x00") -> bytes:
    return bytes([YMessageType.SYNC, LOCAL_TRANSACTION_SUBTYPE]) + write_message(update)


def _operation_group(update: bytes = b"\x00\x00", group_id=None) -> bytes:
    return create_operation_group_message(group_id or uuid4(), update)


def _awareness() -> bytes:
    return bytes([YMessageType.AWARENESS]) + b"payload"


def test_operation_group_frame_roundtrips_group_and_update():
    group_id = uuid4()
    update = b"\x01\x02\x03"
    frame = create_operation_group_message(group_id, update)

    assert frame[:2] == bytes([YMessageType.SYNC, OPERATION_GROUP_SUBTYPE])
    assert frame[2:18] == group_id.bytes
    assert split_operation_group_payload(frame[2:]) == (group_id, update)
    assert split_operation_group_payload(b"short") is None


@pytest.mark.anyio
async def test_read_only_channel_drops_content_updates_but_allows_state_requests():
    channel = FakeChannel(
        [
            _sync(YSyncMessageType.SYNC_STEP1),
            _sync(YSyncMessageType.SYNC_STEP2),
            _sync(YSyncMessageType.SYNC_UPDATE),
            _local_transaction(),
            _operation_group(),
            _awareness(),
        ]
    )
    wrapper = AuthorizedChannel(
        channel,
        room=str(uuid4()),
        user_id=uuid4(),
        read_only=True,
    )

    messages = [message async for message in wrapper]

    assert messages == [_sync(YSyncMessageType.SYNC_STEP1), _awareness()]


@pytest.mark.anyio
async def test_writable_channel_passes_updates_and_local_transactions():
    room = str(uuid4())
    grouped = _operation_group()
    channel = FakeChannel(
        [
            _sync(YSyncMessageType.SYNC_UPDATE),
            _local_transaction(),
            grouped,
            _awareness(),
        ]
    )
    wrapper = AuthorizedChannel(
        channel,
        room=room,
        user_id=uuid4(),
        read_only=False,
    )

    messages = [message async for message in wrapper]

    assert messages == [
        _sync(YSyncMessageType.SYNC_UPDATE),
        _local_transaction(),
        grouped,
        _awareness(),
    ]
    assert wrapper.path == room


@pytest.mark.anyio
async def test_local_transaction_obeys_the_update_size_limit():
    channel = FakeChannel(
        [
            bytes([YMessageType.SYNC, LOCAL_TRANSACTION_SUBTYPE])
            + write_message(b"x" * 64)
        ]
    )
    closed: list[int] = []

    async def on_close(code: int) -> None:
        closed.append(code)

    wrapper = AuthorizedChannel(
        channel,
        room=str(uuid4()),
        user_id=uuid4(),
        read_only=False,
        on_close=on_close,
        max_update_bytes=8,
    )

    assert [message async for message in wrapper] == []
    assert closed == [4409]


@pytest.mark.anyio
async def test_operation_group_prefix_does_not_count_toward_the_update_limit():
    frame = _operation_group(b"x" * 8)
    channel = FakeChannel([frame])
    wrapper = AuthorizedChannel(
        channel,
        room=str(uuid4()),
        user_id=uuid4(),
        read_only=False,
        max_update_bytes=8,
    )

    assert [message async for message in wrapper] == [frame]


@pytest.mark.anyio
async def test_truncated_operation_group_is_left_for_the_room_to_reject():
    frame = bytes([YMessageType.SYNC, OPERATION_GROUP_SUBTYPE]) + write_message(
        b"short"
    )
    channel = FakeChannel([frame])
    closed: list[int] = []

    async def on_close(code: int) -> None:
        closed.append(code)

    wrapper = AuthorizedChannel(
        channel,
        room=str(uuid4()),
        user_id=uuid4(),
        read_only=False,
        on_close=on_close,
        max_update_bytes=8,
    )

    assert [message async for message in wrapper] == [frame]
    assert closed == []


@pytest.mark.anyio
async def test_closed_channel_drops_room_broadcasts():
    transport = FakeChannel([])
    closed: list[int] = []

    async def on_close(code: int) -> None:
        closed.append(code)

    wrapper = AuthorizedChannel(
        transport,
        room=str(uuid4()),
        user_id=uuid4(),
        read_only=False,
        mention_schema=False,
        on_close=on_close,
    )

    await wrapper.close(CLOSE_SCHEMA_UPGRADE_REQUIRED)
    await wrapper.close(CLOSE_SCHEMA_UPGRADE_REQUIRED)
    await wrapper.send(b"mention-update")

    assert closed == [CLOSE_SCHEMA_UPGRADE_REQUIRED]
    assert transport.sent == []
