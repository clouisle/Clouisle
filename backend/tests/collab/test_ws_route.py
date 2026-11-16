from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.api.v1.colsland.endpoints import collab as collab_endpoint
from app.collab.auth import CollabRejected


class FakeWebSocket:
    def __init__(self, ticket: str, headers: dict | None = None) -> None:
        self.query_params = {"ticket": ticket} if ticket else {}
        self.headers = headers or {}
        self.accepted = False
        self.subprotocol: str | None = None
        self.close_code: int | None = None

    async def accept(self, subprotocol: str | None = None) -> None:
        self.accepted = True
        self.subprotocol = subprotocol

    async def close(self, code: int = 1000) -> None:
        self.close_code = code

    async def receive(self):  # pragma: no cover - never reached in these tests
        raise AssertionError("receive should not be called")

    async def send(self, _message) -> None:  # pragma: no cover - never reached
        raise AssertionError("send should not be called")


@pytest.mark.anyio
async def test_socket_rejects_missing_ticket():
    websocket = FakeWebSocket("")
    await collab_endpoint.document_collab_socket(websocket, uuid4())
    assert websocket.accepted is False
    assert websocket.close_code == 4401


@pytest.mark.anyio
async def test_socket_closes_with_the_rejection_code(monkeypatch):
    async def _reject(_ticket, _document_id):
        raise CollabRejected(4403, "project_access_denied")

    monkeypatch.setattr(collab_endpoint, "authorize", _reject)
    websocket = FakeWebSocket("ticket")
    await collab_endpoint.document_collab_socket(websocket, uuid4())
    assert websocket.accepted is False
    assert websocket.close_code == 4403


@pytest.mark.anyio
async def test_socket_accepts_the_ticket_from_the_subprotocol(monkeypatch):
    identity = SimpleNamespace(
        user=SimpleNamespace(id=uuid4()), can_edit=True, mention_schema=True
    )

    async def _authorize(ticket, _document_id):
        assert ticket == "subprotocol-ticket"
        return identity

    captured = {}

    async def _serve(channel):
        captured["channel"] = channel

    monkeypatch.setattr(collab_endpoint, "authorize", _authorize)
    monkeypatch.setattr(collab_endpoint.collab_runtime.server, "serve", _serve)

    websocket = FakeWebSocket(
        "", headers={"sec-websocket-protocol": "subprotocol-ticket"}
    )
    await collab_endpoint.document_collab_socket(websocket, uuid4())

    assert websocket.accepted is True
    assert websocket.subprotocol == "subprotocol-ticket"
    assert captured["channel"].read_only is False
    assert captured["channel"].mention_schema is True


@pytest.mark.anyio
async def test_socket_marks_viewer_connections_read_only(monkeypatch):
    identity = SimpleNamespace(
        user=SimpleNamespace(id=uuid4()), can_edit=False, mention_schema=True
    )

    async def _authorize(_ticket, _document_id):
        return identity

    captured = {}

    async def _serve(channel):
        captured["channel"] = channel

    monkeypatch.setattr(collab_endpoint, "authorize", _authorize)
    monkeypatch.setattr(collab_endpoint.collab_runtime.server, "serve", _serve)

    websocket = FakeWebSocket("ticket")
    await collab_endpoint.document_collab_socket(websocket, uuid4())

    assert websocket.accepted is True
    channel = captured["channel"]
    assert channel.read_only is True
    assert channel.user_id == identity.user.id
    assert channel.mention_schema is True
