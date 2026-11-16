"""Ticket validation and access re-checks for the collaboration service."""

from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID

import jwt

from app.api.v1.colsland.access import PROJECT_EDITOR_ROLES, check_project_access
from app.collab.store import document_requires_mention_schema
from app.core.config import settings
from app.models.colsland import ProjectDocument
from app.models.user import User
from app.schemas.response import BusinessError

COLLAB_AUDIENCE = "colsland-collab"
COLLAB_TICKET_TYPE = "collab"

# WebSocket close codes used by the collaboration endpoint.
CLOSE_INVALID_TICKET = 4401
CLOSE_FORBIDDEN = 4403
CLOSE_DOCUMENT_NOT_FOUND = 4404


class CollabRejected(Exception):
    """Connection rejected before the WebSocket handshake completes."""

    def __init__(self, code: int, reason: str) -> None:
        super().__init__(reason)
        self.code = code
        self.reason = reason


@dataclass(slots=True)
class CollabIdentity:
    """Authenticated collaborator resolved from a ticket and the database."""

    user: User
    can_edit: bool
    mention_schema: bool


def decode_ticket(token: str, document_id: UUID) -> tuple[UUID, UUID, bool, bool]:
    """Verify signature, expiry, audience and document scope of a ticket.

    Returns ``(user_id, project_id, can_edit, mention_schema)``. Tickets
    issued before the inline-mention capability existed have no ``mention``
    claim and therefore decode as legacy clients.
    """
    try:
        payload = jwt.decode(
            token,
            settings.SECRET_KEY,
            algorithms=[settings.ALGORITHM],
            audience=COLLAB_AUDIENCE,
        )
    except jwt.PyJWTError as exc:
        raise CollabRejected(CLOSE_INVALID_TICKET, "invalid_ticket") from exc

    if payload.get("typ") != COLLAB_TICKET_TYPE:
        raise CollabRejected(CLOSE_INVALID_TICKET, "invalid_ticket_type")
    if payload.get("doc") != str(document_id):
        raise CollabRejected(CLOSE_INVALID_TICKET, "ticket_document_mismatch")

    try:
        user_id = UUID(str(payload["sub"]))
        project_id = UUID(str(payload["proj"]))
    except (KeyError, ValueError) as exc:
        raise CollabRejected(CLOSE_INVALID_TICKET, "invalid_ticket_claims") from exc

    return (
        user_id,
        project_id,
        bool(payload.get("edit")),
        payload.get("mention") is True,
    )


async def revalidate(user_id: UUID, project_id: UUID, document_id: UUID) -> bool:
    """Re-check a live connection's access without a ticket."""
    user = await User.filter(id=user_id).prefetch_related("roles__permissions").first()
    if user is None:
        return False
    try:
        await check_project_access(project_id, user)
    except BusinessError:
        return False
    return await ProjectDocument.filter(
        id=document_id,
        project_id=project_id,
        deleted_at__isnull=True,
        folder__deleted_at__isnull=True,
    ).exists()


async def authorize(token: str, document_id: UUID) -> CollabIdentity:
    """Resolve the ticket owner and re-check live project access."""
    user_id, project_id, ticket_can_edit, mention_schema = decode_ticket(
        token, document_id
    )

    user = await User.filter(id=user_id).prefetch_related("roles__permissions").first()
    if user is None:
        raise CollabRejected(CLOSE_INVALID_TICKET, "unknown_user")

    try:
        access = await check_project_access(project_id, user)
    except BusinessError as exc:
        raise CollabRejected(CLOSE_FORBIDDEN, "project_access_denied") from exc

    visible = await ProjectDocument.filter(
        id=document_id,
        project_id=project_id,
        deleted_at__isnull=True,
        folder__deleted_at__isnull=True,
    ).exists()
    if not visible:
        raise CollabRejected(CLOSE_DOCUMENT_NOT_FOUND, "document_not_found")

    # A legacy ticket can race a mention inserted after it was issued (or be
    # replayed within its TTL). Re-check the authoritative state here so no
    # client that cannot represent inline mentions ever receives document data.
    if not mention_schema and await document_requires_mention_schema(document_id):
        raise CollabRejected(CLOSE_FORBIDDEN, "client_schema_upgrade_required")

    can_edit = ticket_can_edit and access.effective_role in PROJECT_EDITOR_ROLES
    return CollabIdentity(user=user, can_edit=can_edit, mention_schema=mention_schema)
