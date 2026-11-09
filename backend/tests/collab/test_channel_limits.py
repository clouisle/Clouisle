import pytest
from pycrdt import YMessageType, create_update_message

from app.collab.channel import AuthorizedChannel, CLOSE_PAYLOAD_TOO_LARGE


class FakeChannel:
    path = "/collab/document"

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


@pytest.mark.anyio
async def test_oversized_update_closes_the_socket():
    underlying = FakeChannel([create_update_message(b"x" * 64)])
    closed: list[int] = []

    async def on_close(code: int) -> None:
        closed.append(code)

    channel = AuthorizedChannel(
        underlying,
        room="doc",
        user_id=None,
        read_only=False,
        on_close=on_close,
        max_update_bytes=8,
    )

    with pytest.raises(StopAsyncIteration):
        await channel.recv()

    assert closed == [CLOSE_PAYLOAD_TOO_LARGE]
    assert underlying.sent == []


@pytest.mark.anyio
async def test_update_within_limit_passes_through():
    update = create_update_message(b"x" * 8)
    underlying = FakeChannel([update])
    channel = AuthorizedChannel(
        underlying,
        room="doc",
        user_id=None,
        read_only=False,
        max_update_bytes=64,
    )

    assert await channel.recv() == update


@pytest.mark.anyio
async def test_oversized_awareness_closes_the_socket():
    message = bytes([YMessageType.AWARENESS]) + b"x" * 128
    closed: list[int] = []

    async def on_close(code: int) -> None:
        closed.append(code)

    channel = AuthorizedChannel(
        FakeChannel([message]),
        room="doc",
        user_id=None,
        read_only=False,
        on_close=on_close,
        max_awareness_bytes=16,
    )

    with pytest.raises(StopAsyncIteration):
        await channel.recv()
    assert closed == [CLOSE_PAYLOAD_TOO_LARGE]
