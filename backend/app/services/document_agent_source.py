"""Batch conversation -> document-agent task source markers.

Chat history must show where a conversation came from without trusting any
client-provided variable. The marker is derived from the durable task row and
re-authorized against the *viewing* user, so revoking document access turns it
into ``available=False`` without leaking the title or path.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable
from uuid import UUID

from tortoise import Tortoise

from app.api.v1.colsland.access import check_project_access
from app.models.colsland import ProjectDocument, ProjectDocumentAgentTask
from app.models.user import User
from app.schemas.agent import ConversationDocumentSource
from app.schemas.response import BusinessError

logger = logging.getLogger(__name__)

_UNAVAILABLE = ConversationDocumentSource(available=False)


def _unavailable() -> ConversationDocumentSource:
    return _UNAVAILABLE.model_copy()


async def resolve_document_sources(
    conversation_ids: Iterable[UUID], viewer: User
) -> dict[UUID, ConversationDocumentSource]:
    """Return a source marker for every document-task conversation.

    One query loads the task rows, one query loads the live document rows and
    project authorization is cached per project. Conversations that were not
    started from a document task are absent from the mapping.
    """
    ids = {UUID(str(value)) for value in conversation_ids}
    if not ids:
        return {}

    if not Tortoise.is_inited():
        # Unit tests that fake the conversation ORM have no live connection;
        # source enrichment is additive and must not break the list/detail.
        return {}
    tasks = await ProjectDocumentAgentTask.filter(conversation_id__in=ids).order_by(
        "created_at"
    )
    if not tasks:
        return {}

    documents = {
        document.id: document
        for document in await ProjectDocument.filter(
            id__in={task.document_id for task in tasks},
            deleted_at__isnull=True,
            folder__deleted_at__isnull=True,
        )
    }

    access_cache: dict[UUID, bool] = {}
    for task in tasks:
        if task.project_id in access_cache:
            continue
        try:
            await check_project_access(task.project_id, viewer)
            access_cache[task.project_id] = True
        except BusinessError:
            access_cache[task.project_id] = False

    sources: dict[UUID, ConversationDocumentSource] = {}
    for task in tasks:
        if task.conversation_id is None:
            continue
        document = documents.get(task.document_id)
        if (
            document is None
            or not access_cache.get(task.project_id, False)
            or document.project_id != task.project_id
        ):
            sources[task.conversation_id] = _unavailable()
            continue
        sources[task.conversation_id] = ConversationDocumentSource(
            available=True,
            task_id=task.id,
            project_id=task.project_id,
            document_id=task.document_id,
            document_title=document.title or task.snapshot_title,
            # Navigation target: the result block when known, otherwise the
            # mention's paragraph.
            block_id=task.block_id or task.anchor_block_id,
        )
    return sources


async def resolve_document_source(
    conversation_id: UUID, viewer: User
) -> ConversationDocumentSource | None:
    sources = await resolve_document_sources([conversation_id], viewer)
    return sources.get(conversation_id)


async def attach_document_sources(
    conversations: Iterable[object], viewer: User
) -> None:
    """Attach ``document_source`` to ORM conversations in place (bulk)."""
    items = list(conversations)
    if not items:
        return
    sources = await resolve_document_sources(
        [conversation.id for conversation in items], viewer
    )
    for conversation in items:
        # Pydantic ``from_attributes`` reads this attribute if it exists;
        # setting it also lets ``model_dump`` include the marker.
        setattr(conversation, "document_source", sources.get(conversation.id))
