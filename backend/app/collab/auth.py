"""Ticket validation and access re-checks for the collaboration service."""

from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID

import jwt

from app.api.v1.colsland.access import check_project_access
from app.collab.schema import (
    normalize_schema_capabilities,
    schema_capabilities_from_mapping,
)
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


class CollabIdentity:
    """Authenticated collaborator resolved from a ticket and the database."""

    __slots__ = ("user", "can_edit", "schema_capabilities")

    def __init__(
        self,
        user: User,
        can_edit: bool,
        schema_capabilities: object = None,
        *,
        mention_schema: bool | None = None,
        agent_task_schema: bool | None = None,
        math_schema: bool | None = None,
    ) -> None:
        self.user = user
        self.can_edit = can_edit
        self.schema_capabilities = normalize_schema_capabilities(
            schema_capabilities,
            mention_schema=mention_schema,
            agent_task_schema=agent_task_schema,
            math_schema=math_schema,
        )

    @property
    def mention_schema(self) -> bool:
        return "mention_schema" in self.schema_capabilities

    @property
    def agent_task_schema(self) -> bool:
        return "agent_task_schema" in self.schema_capabilities

    @property
    def math_schema(self) -> bool:
        return "math_schema" in self.schema_capabilities


@dataclass(frozen=True, slots=True)
class TicketClaims:
    user_id: UUID
    project_id: UUID
    can_edit: bool
    schema_capabilities: frozenset[str]


def _decode_ticket_claims(token: str, document_id: UUID) -> TicketClaims:
    """Verify signature, expiry, audience, scope and schema capability claims."""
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

    return TicketClaims(
        user_id=user_id,
        project_id=project_id,
        can_edit=bool(payload.get("edit")),
        schema_capabilities=schema_capabilities_from_mapping(payload),
    )


def decode_ticket(token: str, document_id: UUID) -> tuple[UUID, UUID, bool]:
    """Verify signature, expiry, audience and document scope of a ticket.

    Returns ``(user_id, project_id, can_edit)``. Use
    :func:`decode_ticket_capabilities` when the client's schema capabilities are
    needed; tickets without them are legacy clients.
    """
    claims = _decode_ticket_claims(token, document_id)
    return claims.user_id, claims.project_id, claims.can_edit


def decode_ticket_capabilities(token: str, document_id: UUID) -> frozenset[str]:
    """Return the schema capabilities declared by a verified ticket."""
    return _decode_ticket_claims(token, document_id).schema_capabilities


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
    claims = _decode_ticket_claims(token, document_id)
    user_id = claims.user_id
    project_id = claims.project_id
    ticket_can_edit = claims.can_edit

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
    return CollabIdentity(
        user=user,
        can_edit=can_edit,
        schema_capabilities=claims.schema_capabilities,
    )
