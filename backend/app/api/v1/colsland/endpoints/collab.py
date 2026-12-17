"""Colsland document collaboration WebSocket endpoint."""

from __future__ import annotations

import logging
from uuid import UUID

from fastapi import APIRouter, WebSocket
from pycrdt.websocket.asgi_server import ASGIWebsocket

from app.collab.auth import CollabRejected, authorize
from app.collab.channel import AuthorizedChannel
from app.collab.runtime import collab_runtime
from app.collab.schema import schema_capabilities_of
from app.collab.server import CollabDocumentGone, CollabStateTooLarge

logger = logging.getLogger(__name__)

router = APIRouter()


def _extract_ticket(websocket: WebSocket) -> tuple[str, str | None]:
    """Prefer the ``Sec-WebSocket-Protocol`` ticket so URLs stay out of logs."""
    ticket = websocket.query_params.get("ticket", "")
    if ticket:
        return ticket, None
    offered = websocket.headers.get("sec-websocket-protocol", "")
    for token in (part.strip() for part in offered.split(",")):
        if token:
            return token, token
    return "", None


@router.websocket("/{document_id}")
async def document_collab_socket(websocket: WebSocket, document_id: UUID) -> None:
    """Serve one document room over the y-websocket protocol.

    The ticket is validated against the live project membership before the
    handshake completes; viewers receive a read-only channel and their content
    updates are dropped server-side.
    """
    ticket, subprotocol = _extract_ticket(websocket)
    if not ticket:
        await websocket.close(code=4401)
        return

    try:
        identity = await authorize(ticket, document_id)
    except CollabRejected as exc:
        await websocket.close(code=exc.code)
        return
    except Exception:  # pragma: no cover - database outage path
        logger.exception("Collaboration authorization failed")
        await websocket.close(code=1011)
        return

    await websocket.accept(subprotocol=subprotocol)
    channel = AuthorizedChannel(
        ASGIWebsocket(websocket.receive, websocket.send, str(document_id)),
        room=str(document_id),
        user_id=identity.user.id,
        read_only=not identity.can_edit,
        schema_capabilities=schema_capabilities_of(identity),
        on_close=lambda code: websocket.close(code=code),
    )
    try:
        await collab_runtime.server.serve(channel)
    except CollabStateTooLarge:
        logger.warning("Collaboration state limit reached for %s", document_id)
        await websocket.close(code=4409)
    except CollabDocumentGone:
        await websocket.close(code=4404)
    except Exception:  # pragma: no cover - connection failure path
        logger.exception("Collaboration connection failed for %s", document_id)
