from types import SimpleNamespace
from uuid import uuid4

import pytest

import app.collab.auth as auth_module
from app.collab.channel import AuthorizedChannel
from app.collab.server import CollabWebsocketServer

from tests.collab.fakes import InMemoryBusHub, InMemoryCollabBus


class FakeUnderlying:
    path = "/collab/document"

    async def send(self, _message: bytes) -> None:  # pragma: no cover - unused
        return

    async def recv(self) -> bytes:  # pragma: no cover - unused
        raise StopAsyncIteration


def _server_with_client(closed: list[int], *, read_only: bool = False):
    document_id = uuid4()
    project_id = uuid4()
    channel = AuthorizedChannel(
        FakeUnderlying(),
        room=str(document_id),
        user_id=uuid4(),
        read_only=read_only,
        on_close=lambda code: _record(closed, code),
    )
    server = CollabWebsocketServer(bus=InMemoryCollabBus(InMemoryBusHub()))
    room = SimpleNamespace(clients={channel})
    server.rooms[str(document_id)] = room
    server._projects[str(document_id)] = project_id
    return server, document_id, project_id, channel


async def _record(target: list[int], code: int) -> None:
    target.append(code)


@pytest.mark.anyio
async def test_revoked_connection_is_closed(monkeypatch):
    closed: list[int] = []
    server, _document_id, _project_id, _channel = _server_with_client(closed)

    async def denied(*_args, **_kwargs):
        return False

    monkeypatch.setattr(auth_module, "revalidate", denied)
    await server.revalidate_connections()

    assert closed == [4403]


@pytest.mark.anyio
async def test_allowed_connection_stays_open(monkeypatch):
    closed: list[int] = []
    server, _document_id, _project_id, _channel = _server_with_client(closed)

    async def allowed(*_args, **_kwargs):
        return True

    async def writable(*_args, **_kwargs):
        return True

    monkeypatch.setattr(auth_module, "revalidate", allowed)
    monkeypatch.setattr(auth_module, "revalidate_edit", writable)
    await server.revalidate_connections()

    assert closed == []


@pytest.mark.anyio
async def test_demoted_writer_is_downgraded_to_read_only(monkeypatch):
    closed: list[int] = []
    server, _document_id, _project_id, channel = _server_with_client(closed)

    async def allowed(*_args, **_kwargs):
        return True

    async def revoked(*_args, **_kwargs):
        return False

    monkeypatch.setattr(auth_module, "revalidate", allowed)
    monkeypatch.setattr(auth_module, "revalidate_edit", revoked)
    await server.revalidate_connections()

    assert closed == []
    assert channel.read_only is True


@pytest.mark.anyio
async def test_read_only_connection_skips_the_write_check(monkeypatch):
    closed: list[int] = []
    server, _document_id, _project_id, channel = _server_with_client(
        closed, read_only=True
    )

    async def allowed(*_args, **_kwargs):
        return True

    async def unexpected(*_args, **_kwargs):  # pragma: no cover - must not run
        raise AssertionError("read-only sockets must not be write-checked")

    monkeypatch.setattr(auth_module, "revalidate", allowed)
    monkeypatch.setattr(auth_module, "revalidate_edit", unexpected)
    await server.revalidate_connections()

    assert closed == []
    assert channel.read_only is True
