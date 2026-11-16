from types import SimpleNamespace
from uuid import uuid4

import pytest

import app.collab.auth as auth_module
import app.collab.server as server_module
from app.collab.channel import CLOSE_SCHEMA_UPGRADE_REQUIRED, AuthorizedChannel
from app.collab.server import CollabWebsocketServer

from tests.collab.fakes import InMemoryBusHub, InMemoryCollabBus


class FakeUnderlying:
    path = "/collab/document"

    async def send(self, _message: bytes) -> None:  # pragma: no cover - unused
        return

    async def recv(self) -> bytes:  # pragma: no cover - unused
        raise StopAsyncIteration


def _server_with_client(closed: list[int]):
    document_id = uuid4()
    project_id = uuid4()
    channel = AuthorizedChannel(
        FakeUnderlying(),
        room=str(document_id),
        user_id=uuid4(),
        read_only=False,
        on_close=lambda code: _record(closed, code),
    )
    server = CollabWebsocketServer(bus=InMemoryCollabBus(InMemoryBusHub()))
    room = SimpleNamespace(clients={channel})
    server.rooms[str(document_id)] = room
    server._projects[str(document_id)] = project_id
    return server, document_id, project_id


async def _record(target: list[int], code: int) -> None:
    target.append(code)


@pytest.mark.anyio
async def test_revoked_connection_is_closed(monkeypatch):
    closed: list[int] = []
    server, document_id, project_id = _server_with_client(closed)

    async def denied(*_args, **_kwargs):
        return False

    monkeypatch.setattr(auth_module, "revalidate", denied)
    await server.revalidate_connections()

    assert closed == [4403]


@pytest.mark.anyio
async def test_allowed_connection_stays_open(monkeypatch):
    closed: list[int] = []
    server, document_id, _project_id = _server_with_client(closed)

    async def allowed(*_args, **_kwargs):
        return True

    monkeypatch.setattr(auth_module, "revalidate", allowed)
    await server.revalidate_connections()

    assert closed == []


@pytest.mark.anyio
async def test_legacy_schema_connection_is_closed_when_state_has_mention(monkeypatch):
    closed: list[int] = []
    server, document_id, _project_id = _server_with_client(closed)

    async def has_mention(_document_id):
        return True

    async def allowed(*_args, **_kwargs):
        return True

    monkeypatch.setattr(server_module, "document_requires_mention_schema", has_mention)
    monkeypatch.setattr(auth_module, "revalidate", allowed)
    await server.revalidate_connections()

    assert closed == [CLOSE_SCHEMA_UPGRADE_REQUIRED]
