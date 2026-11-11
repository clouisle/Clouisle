"""Client-id ownership checks for attributable collaboration updates.

Every Yjs client id that appears in the document is durably observed in
``project_document_clients``. Observation without a user means "seen, author
unproven" and can never be claimed later. A local transaction may only claim a
client id that has never appeared in the document before, so a relayed plain
update cannot be replayed as somebody's own operation.
"""

from __future__ import annotations

from uuid import UUID

from tortoise.exceptions import IntegrityError

from app.models.colsland import (
    ProjectDocumentClient,
    ProjectDocumentOperationGroup,
)


async def claim_operation_group(
    document_id: UUID, group_id: UUID, user_id: UUID
) -> bool:
    """Bind a client-declared group to its authenticated owner.

    The first claim wins and is never reassigned. A group owned by another
    user, or retired because its owner was deleted, returns ``False``; the
    caller must then persist the update without a group id. The same user may
    keep sending the group from a new connection after a reconnect, which is
    why the durable binding is user-scoped rather than connection-scoped.
    """
    group = await ProjectDocumentOperationGroup.filter(
        document_id=document_id, group_id=group_id
    ).first()
    if group is not None:
        return group.user_id == user_id
    try:
        await ProjectDocumentOperationGroup.create(
            document_id=document_id, group_id=group_id, user_id=user_id
        )
    except IntegrityError:
        owner = (
            await ProjectDocumentOperationGroup.filter(
                document_id=document_id, group_id=group_id
            )
            .values_list("user_id", flat=True)
            .first()
        )
        return owner == user_id
    return True


async def observe_client_ids(document_id: UUID, client_ids: list[int]) -> None:
    """Record client ids as seen-but-unowned, without overriding bindings."""
    ids = sorted({int(client_id) for client_id in client_ids})
    if not ids:
        return
    existing = {
        int(client_id)
        for client_id in await ProjectDocumentClient.filter(
            document_id=document_id, client_id__in=ids
        ).values_list("client_id", flat=True)
    }
    missing = [client_id for client_id in ids if client_id not in existing]
    if missing:
        await ProjectDocumentClient.bulk_create(
            [
                ProjectDocumentClient(
                    document_id=document_id, client_id=client_id, user_id=None
                )
                for client_id in missing
            ],
            ignore_conflicts=True,
        )


async def structs_owned_by(
    document_id: UUID, user_id: UUID, client_ids: list[int]
) -> bool:
    """Whether every client id is already bound to ``user_id``.

    Used for content that arrives in a sync payload: unlike a local
    transaction this must never claim a new client id, because the payload may
    contain structures authored by other clients. Only ids already owned by the
    sender may be credited, so a mixed/relayed payload stays unknown.
    """
    ids = sorted({int(client_id) for client_id in client_ids})
    if not ids:
        return False
    owners = {
        int(client_id): owner
        for client_id, owner in await ProjectDocumentClient.filter(
            document_id=document_id, client_id__in=ids
        ).values_list("client_id", "user_id")
    }
    return all(owners.get(client_id) == user_id for client_id in ids)


async def classify_local_transaction(
    document_id: UUID,
    user_id: UUID,
    client_ids: list[int] | None,
) -> bool:
    """Whether a declared local transaction can be attributed to ``user_id``.

    ``client_ids is None`` means the payload could not be decoded and is never
    attributable. An empty list is a delete-set-only update: it contains no
    structs from any client, so the authenticated client's explicit
    declaration is the only possible attribution source (and identical
    concurrent deletes are still resolved as ambiguous by the caller).

    A client id is attributable only when it is bound to this user, or when it
    has never been observed in this document before. Ids bound to another
    user, retired after their owner was deleted, or merely observed in an
    earlier sync payload are refused.
    """
    if client_ids is None:
        return False

    ids = sorted({int(client_id) for client_id in client_ids})
    if not ids:
        return True

    bindings = await ProjectDocumentClient.filter(
        document_id=document_id, client_id__in=ids
    ).values_list("client_id", "user_id")
    owners: dict[int, UUID | None] = {
        int(client_id): user_id for client_id, user_id in bindings
    }
    for client_id in ids:
        if client_id in owners:
            if owners[client_id] != user_id:
                # Owned by someone else, retired after the owner was deleted,
                # or observed earlier without a proven author.
                return False

    for client_id in ids:
        if client_id in owners:
            continue
        try:
            await ProjectDocumentClient.create(
                document_id=document_id, client_id=client_id, user_id=user_id
            )
        except IntegrityError:
            # Another worker observed or claimed it first.
            owner = (
                await ProjectDocumentClient.filter(
                    document_id=document_id, client_id=client_id
                )
                .values_list("user_id", flat=True)
                .first()
            )
            if owner != user_id:
                return False
    return True
