"""Ticket validation and access re-checks for the collaboration service."""

from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID

import jwt

from app.api.v1.colsland.access import check_project_access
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


def decode_ticket(token: str, document_id: UUID) -> tuple[UUID, UUID, bool]:
    """Verify signature, expiry, audience and document scope of a ticket.

    Returns ``(user_id, project_id, can_edit)``. Schema capability claims from
    older tickets are ignored: every client is expected to render the current
    document schema.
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

    return user_id, project_id, bool(payload.get("edit"))


async def _document_visible(document_id: UUID, project_id: UUID) -> bool:
    return await ProjectDocument.filter(
        id=document_id,
        project_id=project_id,
        deleted_at__isnull=True,
        folder__deleted_at__isnull=True,
    ).exists()


async def revalidate(user_id: UUID, project_id: UUID, document_id: UUID) -> bool:
    """Re-check a live connection's read access without a ticket."""
    user = await User.filter(id=user_id).prefetch_related("roles__permissions").first()
    if user is None or not user.is_active:
        return False
    try:
        await check_project_access(project_id, user)
    except BusinessError:
        return False
    return await _document_visible(document_id, project_id)


async def revalidate_edit(user_id: UUID, project_id: UUID, document_id: UUID) -> bool:
    """Whether an established writable socket may still write.

    Role changes and account deactivation must take effect on open sockets, not
    only at the next ticket exchange.
    """
    user = await User.filter(id=user_id).prefetch_related("roles__permissions").first()
    if user is None or not user.is_active:
        return False
    try:
        access = await check_project_access(project_id, user, resolve_write=True)
    except BusinessError:
        return False
    if not access.can_write:
        return False
    return await _document_visible(document_id, project_id)


async def authorize(token: str, document_id: UUID) -> CollabIdentity:
    """Resolve the ticket owner and re-check live project access."""
    user_id, project_id, ticket_can_edit = decode_ticket(token, document_id)

    user = await User.filter(id=user_id).prefetch_related("roles__permissions").first()
    if user is None:
        raise CollabRejected(CLOSE_INVALID_TICKET, "unknown_user")
    if not user.is_active:
        raise CollabRejected(CLOSE_FORBIDDEN, "user_inactive")

    try:
        access = await check_project_access(project_id, user, resolve_write=True)
    except BusinessError as exc:
        raise CollabRejected(CLOSE_FORBIDDEN, "project_access_denied") from exc

    if not await _document_visible(document_id, project_id):
        raise CollabRejected(CLOSE_DOCUMENT_NOT_FOUND, "document_not_found")

    can_edit = ticket_can_edit and access.can_write
    return CollabIdentity(user=user, can_edit=can_edit)
