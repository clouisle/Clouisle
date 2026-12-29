"""PostgreSQL persistence for Colsland Yjs documents.

The append-only update log is the source of truth for document history. Each
row is one received update event; authorship is only persisted for explicit,
client-id-verified local transactions. A checkpoint stores the full Yjs state
through one update id and is only a replay shortcut: compaction never deletes
log rows, and retention is handled by a separate archival task.
"""

from __future__ import annotations

import base64
import gzip
import hashlib
import json
import time
from collections import defaultdict
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from logging import getLogger
from typing import Any
from uuid import UUID, uuid4, uuid5
from weakref import WeakValueDictionary

from anyio import Lock, Semaphore
from pycrdt import Doc, XmlElement, XmlFragment, XmlText
from tortoise import Tortoise
from tortoise.exceptions import IntegrityError
from tortoise.expressions import Q
from tortoise.transactions import in_transaction

from app.collab.attribution import observe_client_ids
from app.collab.protocol import (
    MentionIntent,
    MentionOperationConflict,
    YUpdateSource,
    update_client_ids,
)
from app.core.config import settings
from app.core.timezone import now_utc
from app.models.colsland import (
    ProjectDocument,
    ProjectDocumentCheckpoint,
    ProjectDocumentClient,
    ProjectDocumentCollab,
    ProjectDocumentMentionEvent,
    ProjectDocumentOperationGroup,
    ProjectDocumentUpdateArchive,
    ProjectDocumentUpdateActor,
    ProjectDocumentYUpdate,
)

from app.collab.mentions import (
    AGENT_NODE_TAGS,
    DOCUMENT_FRAGMENT,
    MENTION_TAG,
    MentionContext,
    MentionRejected,
    mention_excerpt,
    validate_mention_update_for_context,
)
from app.collab.schema import (
    MATH_NODE_TAGS,
    state_required_schema_capabilities,
)

logger = getLogger(__name__)

SLOW_DB_LOG_SECONDS = 0.25
CHECKPOINT_REASONS = frozenset({"auto", "marker", "restore", "archive"})


class HistoryArchiveUnavailable(RuntimeError):
    """An archive segment needed to answer a history request is unreadable.

    History must fail loudly instead of returning a page or a total that
    silently omits retained events.
    """

    def __init__(self, document_id: UUID, archive_id: UUID | None = None) -> None:
        super().__init__(
            f"document history archive unavailable for {document_id}"
            + (f" ({archive_id})" if archive_id else "")
        )
        self.document_id = document_id
        self.archive_id = archive_id


# Namespace for deterministic operation ids. The same user retransmitting the
# same update gets the same id; distinct senders always get distinct ids.
OPERATION_ID_NAMESPACE = UUID("9d13d1b4-0b2b-4b0f-9f4e-6a1a9f7d3c21")

ATTRIBUTION_CLIENT_DECLARED = "client_declared"
ATTRIBUTION_AMBIGUOUS = "ambiguous"
ATTRIBUTION_UNKNOWN = "unknown"


_checkpoint_locks: dict[UUID, Lock] = {}
_write_locks: WeakValueDictionary[UUID, Lock] = WeakValueDictionary()
_db_semaphore: Semaphore | None = None
_append_counts: dict[UUID, int] = {}
_last_checkpoint_at: dict[UUID, float] = {}
_bootstrapped: set[UUID] = set()


def _database_semaphore() -> Semaphore:
    global _db_semaphore
    if _db_semaphore is None:
        _db_semaphore = Semaphore(settings.COLLAB_DB_CONCURRENCY)
    return _db_semaphore


@asynccontextmanager
async def db_slot() -> AsyncIterator[None]:
    """Bound collaboration database work per worker."""
    async with _database_semaphore():
        yield


def _lock_for(document_id: UUID) -> Lock:
    lock = _checkpoint_locks.get(document_id)
    if lock is None:
        lock = Lock()
        _checkpoint_locks[document_id] = lock
    return lock


def start_checkpoint_clock(document_id: UUID) -> None:
    """Start the interval used by automatic checkpoints for an open room."""
    _last_checkpoint_at.setdefault(document_id, time.monotonic())


def forget_document(document_id: UUID) -> None:
    """Drop per-document bookkeeping when a room is closed."""
    _append_counts.pop(document_id, None)
    _checkpoint_locks.pop(document_id, None)
    _last_checkpoint_at.pop(document_id, None)
    _bootstrapped.discard(document_id)


async def has_updates(document_id: UUID) -> bool:
    """Whether a document has any replayable state (log rows or a checkpoint)."""
    if await ProjectDocumentYUpdate.filter(document_id=document_id).exists():
        return True
    return await ProjectDocumentCheckpoint.filter(document_id=document_id).exists()


async def first_update_id(document_id: UUID) -> int | None:
    row = (
        await ProjectDocumentYUpdate.filter(document_id=document_id)
        .order_by("id")
        .limit(1)
        .values_list("id", flat=True)
    )
    return row[0] if row else None


async def latest_update_id(document_id: UUID) -> int | None:
    row = (
        await ProjectDocumentYUpdate.filter(document_id=document_id)
        .order_by("-id")
        .limit(1)
        .values_list("id", flat=True)
    )
    return row[0] if row else None


async def latest_available_update_id(document_id: UUID) -> int | None:
    """Newest update id that history can still serve, hot or archived."""
    hot = await latest_update_id(document_id)
    archived = await (
        ProjectDocumentUpdateArchive.filter(document_id=document_id)
        .order_by("-to_update_id")
        .limit(1)
        .values_list("to_update_id", flat=True)
    )
    candidates = [value for value in (hot, archived[0] if archived else None) if value]
    return max(candidates) if candidates else None


async def group_latest_update_id(document_id: UUID, group_id: UUID) -> int | None:
    """Newest hot update persisted for one editing-session group."""
    row = (
        await ProjectDocumentYUpdate.filter(
            document_id=document_id, operation_group_id=group_id
        )
        .order_by("-id")
        .limit(1)
        .values_list("id", flat=True)
    )
    return int(row[0]) if row else None


async def end_operation_group(
    document_id: UUID, group_id: UUID, user_id: UUID
) -> ProjectDocumentOperationGroup | None:
    """Persist a normal-leave end for a group owned by ``user_id``.

    Only a client that explicitly submits the end event reaches this function:
    a dropped socket, a crash or a failed unload request never closes a
    session. The recorded ``ended_update_id`` is the newest update accepted at
    that moment, so any row persisted later (reconnect retransmit, delayed
    offline flush) falls beyond the end and reopens the session instead of
    being silently hidden under a stale close.

    The write is a single conditional UPDATE: ``ended_update_id`` only moves
    forward, so two concurrent or out-of-order end requests can never roll a
    newer end back to an older one. The returned row is re-read after the
    update, so callers always see the highest id currently recorded.

    Returns ``None`` when the group is unknown or owned by another user, so a
    caller can never close somebody else's session.
    """
    async with db_slot():
        group = await ProjectDocumentOperationGroup.filter(
            document_id=document_id, group_id=group_id
        ).first()
        if group is None or group.user_id != user_id:
            return None
        through = await group_latest_update_id(document_id, group_id)
        if through is None:
            # All rows of this group are already archived: close against the
            # document's newest retained id. That is still wall-clock correct
            # for "ended now" and can never include a row written afterwards.
            through = await latest_available_update_id(document_id) or 0
        await (
            ProjectDocumentOperationGroup.filter(id=group.id, user_id=user_id)
            .filter(Q(ended_update_id__isnull=True) | Q(ended_update_id__lt=through))
            .update(ended_at=now_utc(), ended_update_id=through)
        )
        return await ProjectDocumentOperationGroup.filter(id=group.id).first()


async def load_update_rows(
    document_id: UUID,
    *,
    after_id: int = 0,
    through_id: int | None = None,
) -> list[tuple[int, bytes]]:
    query = ProjectDocumentYUpdate.filter(document_id=document_id, id__gt=after_id)
    if through_id is not None:
        query = query.filter(id__lte=through_id)
    rows = await query.order_by("id").values_list("id", "update")
    return [(int(row_id), bytes(update)) for row_id, update in rows]


async def _archive_storage():
    # Imported lazily so the store can be used without the upload subsystem.
    from app.api.v1.endpoints.upload import UPLOAD_ROOT
    from app.services.upload_storage import get_upload_storage_backend

    return await get_upload_storage_backend(UPLOAD_ROOT)


async def _read_archive_lines(
    archive: ProjectDocumentUpdateArchive,
) -> list[bytes] | None:
    """Read one archive object as JSON lines, or ``None`` when unreadable."""
    storage = await _archive_storage()
    try:
        payload = await storage.read(archive.storage_key)
        decoded = gzip.decompress(payload)
    except Exception:
        logger.error(
            "Unreadable document history archive %s for %s",
            archive.storage_key,
            archive.document_id,
        )
        return None
    return [line for line in decoded.splitlines() if line]


def _parse_archive_lines(
    lines: list[bytes],
    archive: ProjectDocumentUpdateArchive,
    *,
    keep_updates: bool,
) -> list[dict] | None:
    records: list[dict] = []
    for line in lines:
        try:
            record = json.loads(line)
        except json.JSONDecodeError:
            logger.error(
                "Corrupt document history archive record in %s",
                archive.storage_key,
            )
            return None
        if not isinstance(record, dict):
            logger.error(
                "Corrupt document history archive record in %s",
                archive.storage_key,
            )
            return None
        if not keep_updates:
            # History aggregation only needs row metadata. Drop the base64
            # payload before retaining the record so a long archive page does
            # not keep every update in memory at once.
            record.pop("update", None)
        records.append(record)
    return records


async def _read_archive_records(
    archive: ProjectDocumentUpdateArchive,
) -> list[dict] | None:
    """Read one archive object's records, or ``None`` when it is unreadable."""
    lines = await _read_archive_lines(archive)
    if lines is None:
        return None
    return _parse_archive_lines(lines, archive, keep_updates=True)


async def read_archive_metadata(
    archive: ProjectDocumentUpdateArchive,
) -> list[dict] | None:
    """Read one archive's row metadata without the raw update payloads."""
    lines = await _read_archive_lines(archive)
    if lines is None:
        return None
    return _parse_archive_lines(lines, archive, keep_updates=False)


async def load_archived_rows(
    document_id: UUID,
    *,
    after_id: int = 0,
    through_id: int | None = None,
    strict: bool = False,
) -> list[tuple[int, bytes]]:
    """Read archived update segments covering ``(after_id, through_id]``.

    ``strict`` raises :class:`HistoryArchiveUnavailable` when a needed segment
    cannot be read. Callers that must not silently omit retained events (a
    marker checkpoint, an explicit history query) pass ``strict=True``.
    """
    query = ProjectDocumentUpdateArchive.filter(
        document_id=document_id, to_update_id__gt=after_id
    )
    if through_id is not None:
        query = query.filter(from_update_id__lte=through_id)
    archives = await query.order_by("from_update_id")
    if not archives:
        return []

    rows: list[tuple[int, bytes]] = []
    for archive in archives:
        records = await _read_archive_records(archive)
        if records is None:
            if strict:
                raise HistoryArchiveUnavailable(document_id, archive.id)
            continue
        for record in records:
            update_id = int(record["id"])
            if update_id <= after_id:
                continue
            if through_id is not None and update_id > through_id:
                continue
            rows.append((update_id, base64.b64decode(record["update"])))
    rows.sort(key=lambda row: row[0])
    return rows


async def load_all_update_rows(
    document_id: UUID,
    *,
    after_id: int = 0,
    through_id: int | None = None,
    strict: bool = False,
) -> list[tuple[int, bytes]]:
    """Hot log rows plus archived segments, de-duplicated by update id."""
    hot = await load_update_rows(document_id, after_id=after_id, through_id=through_id)
    archived = await load_archived_rows(
        document_id,
        after_id=after_id,
        through_id=through_id,
        strict=strict,
    )
    if not archived:
        return hot
    merged: dict[int, bytes] = {update_id: update for update_id, update in archived}
    merged.update({update_id: update for update_id, update in hot})
    return sorted(merged.items(), key=lambda row: row[0])


async def load_updates(document_id: UUID) -> list[bytes]:
    """Return the remaining log rows for tests and diagnostics."""
    return [update for _row_id, update in await load_update_rows(document_id)]


async def latest_checkpoint(
    document_id: UUID, *, through_id: int | None = None
) -> ProjectDocumentCheckpoint | None:
    query = ProjectDocumentCheckpoint.filter(document_id=document_id)
    if through_id is not None:
        query = query.filter(through_update_id__lte=through_id)
    return await query.order_by("-through_update_id").first()


async def load_state(document_id: UUID) -> tuple[bytes | None, list[bytes]]:
    """Return the newest checkpoint state and the updates that follow it."""
    checkpoint = await latest_checkpoint(document_id)
    after_id = checkpoint.through_update_id if checkpoint else 0
    updates = [
        update
        for _row_id, update in await load_all_update_rows(
            document_id, after_id=after_id
        )
    ]
    return (bytes(checkpoint.state) if checkpoint else None), updates


def doc_contains_mention(doc: Doc) -> bool:
    """Walk the document fragment for inline ``mention`` elements."""
    root = doc.get(DOCUMENT_FRAGMENT, type=XmlFragment)
    stack: list[XmlFragment | XmlElement | XmlText] = [root]
    while stack:
        node = stack.pop()
        if isinstance(node, XmlText):
            continue
        if isinstance(node, XmlElement) and node.tag == MENTION_TAG:
            return True
        stack.extend(node.children)
    return False


def doc_contains_agent_node(doc: Doc) -> bool:
    """Walk the document fragment for inline agent mentions or task blocks."""
    root = doc.get(DOCUMENT_FRAGMENT, type=XmlFragment)
    stack: list[XmlFragment | XmlElement | XmlText] = [root]
    while stack:
        node = stack.pop()
        if isinstance(node, XmlText):
            continue
        if isinstance(node, XmlElement) and node.tag in AGENT_NODE_TAGS:
            return True
        stack.extend(node.children)
    return False


def doc_contains_math(doc: Doc) -> bool:
    """Walk the document fragment for inline or block formula nodes."""
    root = doc.get(DOCUMENT_FRAGMENT, type=XmlFragment)
    stack: list[XmlFragment | XmlElement | XmlText] = [root]
    while stack:
        node = stack.pop()
        if isinstance(node, XmlText):
            continue
        if isinstance(node, XmlElement) and node.tag in MATH_NODE_TAGS:
            return True
        stack.extend(node.children)
    return False


def state_contains_agent_node(checkpoint: bytes | None, updates: list[bytes]) -> bool:
    """Whether a checkpoint plus its following updates contain agent nodes.

    A state that cannot be decoded is treated as agent-bearing (fail closed),
    exactly like the mention check.
    """
    if checkpoint is None and not updates:
        return False

    doc = Doc()
    try:
        if checkpoint is not None:
            doc.apply_update(checkpoint)
        for update in updates:
            doc.apply_update(update)
        return doc_contains_agent_node(doc)
    except Exception:
        logger.warning(
            "Unable to inspect Yjs state for agent task nodes", exc_info=True
        )
        return True


async def document_requires_agent_schema(document_id: UUID) -> bool:
    """Whether the authoritative Yjs state contains agent task nodes.

    Reads the checkpoint plus the update log, never the derived JSON snapshot,
    so a stale cache cannot let a legacy client open a document it would
    corrupt.
    """
    checkpoint, updates = await load_state(document_id)
    return state_contains_agent_node(checkpoint, updates)


def state_contains_mention(checkpoint: bytes | None, updates: list[bytes]) -> bool:
    """Whether a checkpoint plus its following updates contain a mention node.

    A state that cannot be decoded is treated as mention-bearing (fail closed)
    so callers never release collaborators into content they cannot inspect.
    """
    if checkpoint is None and not updates:
        return False

    doc = Doc()
    try:
        if checkpoint is not None:
            doc.apply_update(checkpoint)
        for update in updates:
            doc.apply_update(update)
        return doc_contains_mention(doc)
    except Exception:
        logger.warning("Unable to inspect Yjs state for inline mentions", exc_info=True)
        return True


async def document_requires_mention_schema(document_id: UUID) -> bool:
    """Whether the authoritative Yjs state contains an inline mention node.

    Reads the checkpoint plus the update log after it, never the derived JSON
    snapshot, so a stale snapshot cannot let a legacy client read a document
    whose collaborative body already contains a node it cannot represent.
    """
    checkpoint, updates = await load_state(document_id)
    return state_contains_mention(checkpoint, updates)


def state_contains_math(checkpoint: bytes | None, updates: list[bytes]) -> bool:
    """Whether a checkpoint plus its following updates contain a formula node.

    A state that cannot be decoded is treated as formula-bearing (fail closed)
    so old clients never open content the server cannot inspect.
    """
    if checkpoint is None and not updates:
        return False

    doc = Doc()
    try:
        if checkpoint is not None:
            doc.apply_update(checkpoint)
        for update in updates:
            doc.apply_update(update)
        return doc_contains_math(doc)
    except Exception:
        logger.warning("Unable to inspect Yjs state for math nodes", exc_info=True)
        return True


async def document_requires_math_schema(document_id: UUID) -> bool:
    """Whether the authoritative Yjs state contains formula nodes."""
    checkpoint, updates = await load_state(document_id)
    return state_contains_math(checkpoint, updates)


async def document_required_schema_capabilities(
    document_id: UUID,
) -> frozenset[str]:
    """All schema capabilities needed to represent the authoritative state.

    Reads the checkpoint plus the update log (including archived segments) so
    a stale JSON snapshot cannot release an old client into incompatible Yjs
    content. An undecodable state fails closed for every known capability.
    """
    checkpoint, updates = await load_state(document_id)
    return state_required_schema_capabilities(checkpoint, updates)


async def build_state(
    document_id: UUID, *, through_id: int | None = None
) -> tuple[bytes, int | None]:
    """Rebuild the full Yjs state at ``through_id`` (or the latest update).

    Returns the encoded state and the id of the last applied update.
    """
    checkpoint = await latest_checkpoint(document_id, through_id=through_id)
    after_id = checkpoint.through_update_id if checkpoint else 0
    doc = Doc()
    if checkpoint is not None:
        doc.apply_update(bytes(checkpoint.state))
    rows = await load_all_update_rows(
        document_id, after_id=after_id, through_id=through_id
    )
    for _row_id, update in rows:
        doc.apply_update(update)
    last_id = (
        rows[-1][0] if rows else (checkpoint.through_update_id if checkpoint else None)
    )
    return doc.get_update(), last_id


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


async def latest_update_id_at(
    document_id: UUID, at: datetime, *, strict: bool = False
) -> int | None:
    """Newest update id received at or before ``at``, hot or archived.

    Retained rows are queried by timestamp; archived rows carry their receive
    time in the segment payload, so a timestamp that predates retention still
    resolves correctly. If an archive needed for an old cutoff is unreadable
    the answer is ``None`` rather than a later cutoff that would include edits
    made after the requested time. With ``strict=True`` an unreadable archive
    raises :class:`HistoryArchiveUnavailable` instead, so a caller that must
    not silently lose events can fail the request.
    """
    cutoff = _as_utc(at)
    row = (
        await ProjectDocumentYUpdate.filter(document_id=document_id, created_at__lte=at)
        .order_by("-id")
        .limit(1)
        .values_list("id", flat=True)
    )
    best = int(row[0]) if row else None
    if best is not None:
        # Archived rows always precede hot rows in update order, so a hot
        # match is already the newest possible answer.
        return best

    best = None
    archives = await ProjectDocumentUpdateArchive.filter(
        document_id=document_id
    ).order_by("from_update_id")
    for archive in archives:
        records = await _read_archive_records(archive)
        if records is None:
            if strict:
                raise HistoryArchiveUnavailable(document_id, archive.id)
            # Cannot prove the timestamp boundary; refusing to answer is
            # safer than returning a later cutoff that includes later edits.
            return None
        for record in records:
            if _as_utc(_parse_created_at(record.get("created_at"))) > cutoff:
                continue
            update_id = int(record["id"])
            if best is None or update_id > best:
                best = update_id
    return best


async def build_state_at(document_id: UUID, at: datetime) -> tuple[bytes, int | None]:
    """Rebuild state at a wall-clock time using the log's receive timestamps."""
    through_id = await latest_update_id_at(document_id, at)
    if through_id is None:
        return Doc().get_update(), None
    return await build_state(document_id, through_id=through_id)


async def _insert_attributed_update(
    connection,
    *,
    document_id: UUID,
    update: bytes,
    source_value: str,
    author_id: UUID,
    client_ids: list[int],
    update_hash: str,
    operation_id: UUID,
    operation_conflict: bool,
    operation_group_id: UUID | None,
) -> int | None:
    """Insert one attributed update unless this exact operation is stored.

    Returns the new row id, or ``None`` when the operation is already stored.
    ``operation_id`` is deterministic for (document, author, update hash), and
    the actor row (document, hash, author) survives log archiving. Checking
    both means a retransmitted frame is recognized even after retention moved
    its hot row to cold storage; it is never inserted a second time, so it
    cannot extend a session past an explicit end or inflate session counts.

    The dedupe is author-scoped, so a byte-identical operation from another
    sender still inserts and still goes through conflict detection. The caller
    holds the document write fence, which makes the preceding absence check
    and this insert atomic across workers.
    """
    if (
        await ProjectDocumentYUpdate.filter(
            document_id=document_id, operation_id=operation_id
        )
        .using_db(connection)
        .exists()
    ):
        return None
    if (
        await ProjectDocumentUpdateActor.filter(
            document_id=document_id,
            update_hash=update_hash,
            author_id=author_id,
        )
        .using_db(connection)
        .exists()
    ):
        return None

    # Record the actor first: inside a transaction it commits together with
    # the row, and it is what later retransmits (including archived ones) are
    # matched against. The write fence makes the preceding absence check and
    # this insert atomic, so a unique-constraint failure here would indicate
    # real corruption; on PostgreSQL continuing after it would also leave the
    # transaction aborted.
    await ProjectDocumentUpdateActor(
        document_id=document_id,
        update_hash=update_hash,
        author_id=author_id,
    ).save(using_db=connection)

    actors = {
        str(value)
        for value in await ProjectDocumentUpdateActor.filter(
            document_id=document_id,
            update_hash=update_hash,
            author_id__isnull=False,
        )
        .using_db(connection)
        .values_list("author_id", flat=True)
    }
    conflict = operation_conflict or len(actors) > 1
    row = ProjectDocumentYUpdate(
        document_id=document_id,
        update=update,
        author_id=author_id,
        client_id=client_ids[0] if client_ids else None,
        client_ids=client_ids,
        source=source_value,
        update_hash=update_hash,
        operation_id=operation_id,
        operation_conflict=conflict,
        operation_group_id=operation_group_id,
        byte_size=len(update),
    )
    await row.save(using_db=connection)
    if conflict:
        await (
            ProjectDocumentYUpdate.filter(
                document_id=document_id, update_hash=update_hash
            )
            .using_db(connection)
            .update(operation_conflict=True)
        )
    return int(row.id)


@dataclass(frozen=True, slots=True)
class MentionAppendResult:
    inserted: bool
    update_id: int


async def get_mention_replay(
    document_id: UUID, intent: MentionIntent, actor_id: UUID
) -> MentionAppendResult | None:
    """Return the committed result for an identical retry, without rechecking ACLs."""
    event = await ProjectDocumentMentionEvent.filter(
        document_id=document_id, operation_id=intent.operation_id
    ).first()
    if event is None:
        return None

    update_hash = hashlib.sha256(intent.update).hexdigest()
    if (
        event.mention_id != intent.mention_id
        or event.recipient_id != intent.recipient_id
        or event.actor_id != actor_id
        or event.operation_group_id != intent.operation_group_id
        or event.update_hash != update_hash
    ):
        raise MentionOperationConflict("operation_id_reused")
    return MentionAppendResult(inserted=False, update_id=event.through_update_id)


async def append_mention_update(
    document_id: UUID,
    intent: MentionIntent,
    context: MentionContext,
) -> MentionAppendResult:
    """Commit the mention update, client binding and durable event atomically.

    The event and the Yjs row commit together so a retried intent finds the
    committed event instead of appending twice.
    """
    started = time.perf_counter()
    update_hash = hashlib.sha256(intent.update).hexdigest()
    try:
        async with db_slot(), in_transaction() as connection:
            existing = (
                await ProjectDocumentMentionEvent.filter(
                    document_id=document_id, operation_id=intent.operation_id
                )
                .using_db(connection)
                .first()
            )
            if existing is not None:
                if (
                    existing.mention_id != intent.mention_id
                    or existing.recipient_id != context.recipient_id
                    or existing.actor_id != context.actor_id
                    or existing.operation_group_id != intent.operation_group_id
                    or existing.update_hash != update_hash
                ):
                    raise MentionOperationConflict("operation_id_reused")
                return MentionAppendResult(
                    inserted=False, update_id=existing.through_update_id
                )

            if (
                await ProjectDocumentMentionEvent.filter(
                    document_id=document_id, mention_id=intent.mention_id
                )
                .using_db(connection)
                .exists()
            ):
                raise MentionOperationConflict("mention_id_reused")

            document = (
                await ProjectDocument.filter(
                    id=document_id,
                    project_id=context.project_id,
                    deleted_at__isnull=True,
                    folder__deleted_at__isnull=True,
                    project__deleted_at__isnull=True,
                )
                .using_db(connection)
                .first()
            )
            if document is None:
                raise MentionRejected("unavailable")

            current_state, _through_id = await build_state(document_id)
            excerpt = mention_excerpt(current_state, intent)
            context = validate_mention_update_for_context(
                current_state, intent, context
            )

            binding = (
                await ProjectDocumentClient.filter(
                    document_id=document_id, client_id=context.client_id
                )
                .using_db(connection)
                .first()
            )
            if binding is not None and binding.user_id != context.actor_id:
                raise MentionRejected("client_id_unavailable")
            if binding is None:
                await ProjectDocumentClient(
                    document_id=document_id,
                    client_id=context.client_id,
                    user_id=context.actor_id,
                ).save(using_db=connection)

            group = (
                await ProjectDocumentOperationGroup.filter(
                    document_id=document_id, group_id=intent.operation_group_id
                )
                .using_db(connection)
                .first()
            )
            if group is not None and group.user_id != context.actor_id:
                raise MentionRejected("operation_group_unavailable")
            if group is None:
                await ProjectDocumentOperationGroup(
                    document_id=document_id,
                    group_id=intent.operation_group_id,
                    user_id=context.actor_id,
                ).save(using_db=connection)

            await ProjectDocumentUpdateActor(
                document_id=document_id,
                update_hash=update_hash,
                author_id=context.actor_id,
            ).save(using_db=connection)
            row = ProjectDocumentYUpdate(
                document_id=document_id,
                update=intent.update,
                author_id=context.actor_id,
                client_id=context.client_id,
                client_ids=[context.client_id],
                source=YUpdateSource.LOCAL_TRANSACTION.value,
                update_hash=update_hash,
                operation_id=intent.operation_id,
                operation_conflict=False,
                operation_group_id=intent.operation_group_id,
                byte_size=len(intent.update),
            )
            await row.save(using_db=connection)
            event = ProjectDocumentMentionEvent(
                document_id=document_id,
                project_id=context.project_id,
                team_id=context.team_id,
                mention_id=intent.mention_id,
                operation_id=intent.operation_id,
                operation_group_id=intent.operation_group_id,
                update_hash=update_hash,
                excerpt=excerpt,
                through_update_id=row.id,
                actor_id=context.actor_id,
                recipient_id=context.recipient_id,
                status="pending",
                attempts=0,
                # The event is armed but not due: it becomes due after the
                # author stops editing for COLLAB_MENTION_IDLE_SECONDS. HTTP
                # activity signals extend this persisted deadline.
                next_attempt_at=now_utc()
                + timedelta(seconds=settings.COLLAB_MENTION_IDLE_SECONDS),
            )
            await event.save(using_db=connection)
    except MentionRejected:
        raise

    _append_counts[document_id] = _append_counts.get(document_id, 0) + 1
    if (
        _append_counts[document_id] % max(1, settings.COLLAB_CHECKPOINT_EVERY_UPDATES)
        == 0
    ):
        await create_checkpoint(document_id)
    elapsed = time.perf_counter() - started
    if elapsed > SLOW_DB_LOG_SECONDS:
        logger.warning(
            "Slow collaboration mention append for %s: %.0f ms",
            document_id,
            elapsed * 1000,
        )
    return MentionAppendResult(inserted=True, update_id=row.id)


async def append_update(
    document_id: UUID,
    update: bytes,
    *,
    source: YUpdateSource | str | None = None,
    author_id: UUID | None = None,
    client_ids: list[int] | None = None,
    operation_conflict: bool = False,
    operation_group_id: UUID | None = None,
    using_db: Any = None,
) -> None:
    """Append one Yjs update event.

    ``author_id`` is only persisted for an explicit local transaction; every
    other source is stored as unknown. Byte-identical operations that arrive
    from distinct declared senders are flagged as ambiguous instead of being
    attributed to whichever one arrived first.

    ``operation_group_id`` is the client-declared editing session. It is only
    stored for an attributed update, so an unverified payload can never join
    or label an existing operation. Group ownership is validated separately
    and is not a second attribution source.

    Retransmission is idempotent: an attributed update whose
    ``(document, author, operation_id)`` was already accepted is not written
    again. The check uses the hot log and the archive-surviving actor row, so
    a reconnect flush cannot extend a session past its explicit end.

    ``using_db`` lets a caller that already owns a transaction (for example
    the Colsland bot document edit path, which must commit metadata and media
    rows atomically with this update) persist the log row in that same
    transaction. Standalone callers keep their own transaction and deferred
    checkpoint bookkeeping.
    """
    started = time.perf_counter()
    source_value = YUpdateSource(source).value if source is not None else None
    if source_value != YUpdateSource.LOCAL_TRANSACTION.value:
        author_id = None
    if author_id is None:
        operation_group_id = None
    resolved = client_ids if client_ids is not None else update_client_ids(update)
    resolved_client_ids = [int(client_id) for client_id in resolved or []]
    update_hash = hashlib.sha256(update).hexdigest()
    operation_id = (
        uuid5(
            OPERATION_ID_NAMESPACE,
            f"{document_id}:{author_id}:{update_hash}",
        )
        if author_id is not None
        else uuid4()
    )

    async def _insert_on(connection: Any) -> int | None:
        inserted_id: int | None = None
        if author_id is None:
            # Every client id in an unattributed payload is now known to
            # exist in this document. Record it without an owner so a later
            # local-transaction replay cannot claim it.
            await observe_client_ids(document_id, resolved_client_ids)
            row = ProjectDocumentYUpdate(
                document_id=document_id,
                update=update,
                author_id=None,
                client_id=resolved_client_ids[0] if resolved_client_ids else None,
                client_ids=resolved_client_ids,
                source=source_value,
                update_hash=update_hash,
                operation_id=operation_id,
                operation_conflict=operation_conflict,
                operation_group_id=None,
                byte_size=len(update),
            )
            await row.save(using_db=connection)
            inserted_id = int(row.id)
        else:
            inserted_id = await _insert_attributed_update(
                connection,
                document_id=document_id,
                update=update,
                source_value=source_value,
                author_id=author_id,
                client_ids=resolved_client_ids,
                update_hash=update_hash,
                operation_id=operation_id,
                operation_conflict=operation_conflict,
                operation_group_id=operation_group_id,
            )

        if document_id not in _bootstrapped:
            await _mark_bootstrapped(document_id, connection)
        return inserted_id

    if using_db is not None:
        await _insert_on(using_db)
    else:
        async with db_slot(), in_transaction() as connection:
            inserted_id = await _insert_on(connection)
        elapsed = time.perf_counter() - started
        if elapsed > SLOW_DB_LOG_SECONDS:
            logger.warning(
                "Slow collaboration append for %s: %.0f ms",
                document_id,
                elapsed * 1000,
            )

        if inserted_id is not None:
            count = _append_counts.get(document_id, 0) + 1
            _append_counts[document_id] = count
            if count % max(1, settings.COLLAB_CHECKPOINT_EVERY_UPDATES) == 0:
                await create_checkpoint(document_id)


async def _mark_bootstrapped(document_id: UUID, connection=None) -> None:
    """Record the first persisted update inside the caller's transaction.

    ``using_db(None)`` falls back to the default connection, so the standalone
    callers keep working while the write-fence path stays in one transaction.
    """
    await ProjectDocumentCollab.get_or_create(
        document_id=document_id, using_db=connection
    )
    updated = (
        await ProjectDocumentCollab.filter(
            document_id=document_id, bootstrapped_at__isnull=True
        )
        .using_db(connection)
        .update(bootstrapped_at=now_utc(), claim_expires_at=None)
    )
    if updated:
        _bootstrapped.add(document_id)


async def create_checkpoint(
    document_id: UUID,
    *,
    force: bool = False,
    through_id: int | None = None,
    reason: str = "auto",
    strict: bool = False,
) -> ProjectDocumentCheckpoint | None:
    """Create a replay checkpoint without deleting any update rows.

    ``through_id`` pins a checkpoint at a past point for a named version.
    Automatic checkpoints are skipped until the configured row or time
    interval is reached; named-version pins and restores force creation.

    Rows come from the hot log *and* archives, so a version pinned at an
    already-archived update is rebuilt correctly. ``strict`` makes an
    unreadable archive raise instead of producing a checkpoint with silently
    missing history.
    """
    if reason not in CHECKPOINT_REASONS:
        raise ValueError(f"unknown checkpoint reason: {reason}")

    async with _lock_for(document_id), db_slot():
        dialect = Tortoise.get_connection("default").capabilities.dialect
        async with in_transaction() as connection:
            if dialect == "postgres":
                locked = await connection.execute_query_dict(
                    "SELECT pg_try_advisory_xact_lock(hashtext($1)) AS locked",
                    [str(document_id)],
                )
                if not locked[0]["locked"]:
                    return None

            checkpoint = await latest_checkpoint(document_id, through_id=through_id)
            target_id = (
                through_id
                if through_id is not None
                else await latest_update_id(document_id)
            )
            if target_id is None:
                return None
            if checkpoint is not None and checkpoint.through_update_id >= target_id:
                return checkpoint

            after_id = checkpoint.through_update_id if checkpoint else 0
            rows = await load_all_update_rows(
                document_id,
                after_id=after_id,
                through_id=target_id,
                strict=strict,
            )
            if not force:
                last_at = _last_checkpoint_at.get(document_id)
                interval_elapsed = (
                    last_at is not None
                    and time.monotonic() - last_at
                    >= settings.COLLAB_CHECKPOINT_INTERVAL_SECONDS
                )
                if (
                    len(rows) < settings.COLLAB_CHECKPOINT_EVERY_UPDATES
                    and not interval_elapsed
                ):
                    return checkpoint

            doc = Doc()
            if checkpoint is not None:
                doc.apply_update(bytes(checkpoint.state))
            for _row_id, update in rows:
                doc.apply_update(update)
            state = doc.get_update()
            state_hash = hashlib.sha256(state).hexdigest()
            try:
                created = await ProjectDocumentCheckpoint.create(
                    document_id=document_id,
                    through_update_id=target_id,
                    state=state,
                    state_hash=state_hash,
                    size_bytes=len(state),
                    # Never exposed: a later duplicate can prove a window
                    # editor ambiguous, which would make this aggregate stale.
                    editor_ids=[],
                    reason=reason,
                )
            except IntegrityError:
                # Another worker won the race for this exact update id.
                return await latest_checkpoint(document_id, through_id=target_id)
        _last_checkpoint_at[document_id] = time.monotonic()
        logger.info(
            "Created %s checkpoint for document %s through update %s",
            reason,
            document_id,
            target_id,
        )
        return created


@dataclass(frozen=True)
class HistoryRow:
    """One update event, independent of whether it is hot or archived."""

    id: int
    update: bytes
    byte_size: int
    created_at: datetime
    author_id: UUID | None
    source: str | None
    client_ids: list[int]
    update_hash: str | None
    operation_id: UUID | None
    operation_conflict: bool = False
    operation_group_id: UUID | None = None


@dataclass(frozen=True)
class HistoryDescPage:
    """A newest-first history page covering hot rows and archived segments."""

    items: list[HistoryRow]
    has_more: bool
    total: int


@dataclass(frozen=True)
class ResolvedHistoryRow:
    row: HistoryRow
    attribution: str
    author_id: UUID | None


@dataclass
class HistoryPage:
    items: list[HistoryRow]
    has_more: bool
    next_after_id: int
    missing_ranges: list[dict[str, int]] = field(default_factory=list)
    # False when an archive segment in the requested range could not be read.
    # Callers must fail safe and withhold attribution for the page.
    archive_complete: bool = True


def _parse_optional_uuid(value: object) -> UUID | None:
    if value in (None, ""):
        return None
    try:
        return UUID(str(value))
    except (TypeError, ValueError):
        return None


def _parse_created_at(value: object) -> datetime:
    if isinstance(value, datetime):
        return value
    if isinstance(value, str):
        try:
            return datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            pass
    return now_utc()


def _history_row(
    *,
    update_id: int,
    update: bytes,
    byte_size: int | None,
    created_at: object,
    author_id: object,
    source: object,
    client_ids: object,
    update_hash: object,
    operation_id: object,
    operation_conflict: object,
    operation_group_id: object = None,
) -> HistoryRow:
    resolved_client_ids = (
        [int(value) for value in client_ids]
        if isinstance(client_ids, list)
        else (update_client_ids(update) or [])
    )
    return HistoryRow(
        id=int(update_id),
        update=update,
        byte_size=int(byte_size) if byte_size else len(update),
        created_at=_parse_created_at(created_at),
        author_id=_parse_optional_uuid(author_id),
        source=str(source) if source else None,
        client_ids=resolved_client_ids,
        update_hash=str(update_hash)
        if update_hash
        else hashlib.sha256(update).hexdigest(),
        operation_id=_parse_optional_uuid(operation_id),
        operation_conflict=bool(operation_conflict),
        operation_group_id=_parse_optional_uuid(operation_group_id),
    )


def _history_row_from_record(record: dict) -> HistoryRow:
    update = base64.b64decode(record["update"])
    return _history_row(
        update_id=int(record["id"]),
        update=update,
        byte_size=record.get("byte_size"),
        created_at=record.get("created_at"),
        author_id=record.get("author_id"),
        source=record.get("source"),
        client_ids=(
            record.get("client_ids")
            if record.get("client_ids")
            else (
                [record["client_id"]] if record.get("client_id") is not None else None
            )
        ),
        update_hash=record.get("update_hash"),
        operation_id=record.get("operation_id"),
        operation_conflict=record.get("operation_conflict"),
        operation_group_id=record.get("operation_group_id"),
    )


def history_row_from_model(row: ProjectDocumentYUpdate) -> HistoryRow:
    return _history_row(
        update_id=row.id,
        update=bytes(row.update),
        byte_size=row.byte_size,
        created_at=row.created_at,
        author_id=row.author_id,
        source=row.source,
        client_ids=(
            row.client_ids
            if row.client_ids
            else ([row.client_id] if row.client_id is not None else None)
        ),
        update_hash=row.update_hash,
        operation_id=row.operation_id,
        operation_conflict=row.operation_conflict,
        operation_group_id=row.operation_group_id,
    )


async def load_history_page(
    document_id: UUID,
    *,
    after_id: int = 0,
    through_id: int | None = None,
    limit: int = 100,
) -> HistoryPage:
    """Load the ascending update stream across hot rows and archives.

    Archived segments are read oldest first and at most ``limit`` rows (plus
    one to detect ``has_more``) are returned. Unreadable archive objects are
    reported in ``missing_ranges`` instead of silently closing the gap.
    """
    merged: dict[int, HistoryRow] = {}
    missing: dict[tuple[int, int], dict[str, int]] = {}
    archive_complete = True

    query = ProjectDocumentUpdateArchive.filter(
        document_id=document_id, to_update_id__gt=after_id
    )
    if through_id is not None:
        query = query.filter(from_update_id__lte=through_id)
    archives = await query.order_by("from_update_id")
    for archive in archives:
        if len(merged) > limit:
            break
        records = await _read_archive_records(archive)
        if records is None:
            archive_complete = False
            missing_from = max(archive.from_update_id, after_id + 1)
            missing_to = (
                archive.to_update_id
                if through_id is None
                else min(archive.to_update_id, through_id)
            )
            if missing_from <= missing_to:
                missing[(missing_from, missing_to)] = {
                    "from_update_id": missing_from,
                    "to_update_id": missing_to,
                }
            continue
        for record in records:
            row = _history_row_from_record(record)
            if row.id <= after_id:
                continue
            if through_id is not None and row.id > through_id:
                continue
            merged[row.id] = row
        if len(merged) > limit:
            break

    if len(merged) <= limit:
        hot_query = ProjectDocumentYUpdate.filter(
            document_id=document_id, id__gt=after_id
        )
        if through_id is not None:
            hot_query = hot_query.filter(id__lte=through_id)
        hot_rows = await hot_query.order_by("id").limit(limit + 1)
        for hot_row in hot_rows:
            merged[hot_row.id] = history_row_from_model(hot_row)

    ordered = sorted(merged.values(), key=lambda row: row.id)
    items = ordered[:limit]
    has_more = len(ordered) > limit
    next_after_id = items[-1].id if items else after_id

    # Ids come from a global sequence shared by every document, so gaps are
    # normal and must never be reported as missing updates. Only unreadable
    # archive objects are missing ranges.
    missing_ranges = sorted(missing.values(), key=lambda item: item["from_update_id"])

    return HistoryPage(
        items=items,
        has_more=has_more,
        next_after_id=next_after_id,
        missing_ranges=missing_ranges,
        archive_complete=archive_complete,
    )


async def count_history_rows(document_id: UUID) -> int:
    """Number of log rows retained hot or archived.

    Archive segments persist their row count so this is a metadata sum, not a
    scan of every archived object. A legacy segment without a count is read
    once, counted, and remembered; an unreadable segment raises rather than
    returning a silently low total.
    """
    total = await ProjectDocumentYUpdate.filter(document_id=document_id).count()
    archives = await ProjectDocumentUpdateArchive.filter(
        document_id=document_id
    ).order_by("from_update_id")
    for archive in archives:
        row_count = archive.row_count
        if row_count is None:
            records = await _read_archive_records(archive)
            if records is None:
                raise HistoryArchiveUnavailable(document_id, archive.id)
            row_count = len(records)
            await ProjectDocumentUpdateArchive.filter(id=archive.id).update(
                row_count=row_count
            )
        total += int(row_count)
    return total


async def update_exists(document_id: UUID, update_id: int) -> bool:
    """Whether ``update_id`` is still retained, hot or inside an archive."""
    if await ProjectDocumentYUpdate.filter(
        document_id=document_id, id=update_id
    ).exists():
        return True
    return await ProjectDocumentUpdateArchive.filter(
        document_id=document_id,
        from_update_id__lte=update_id,
        to_update_id__gte=update_id,
    ).exists()


async def load_history_page_desc(
    document_id: UUID,
    *,
    before_id: int | None = None,
    limit: int = 100,
    include_total: bool = True,
) -> HistoryDescPage:
    """Load a newest-first page across hot rows and archived segments.

    Only the newest hot rows and as many archive segments as needed to fill
    ``limit + 1`` rows are read, so a first page stays cheap even with a long
    cold history. An unreadable archive raises
    :class:`HistoryArchiveUnavailable`; history must never silently drop
    retained events.
    """
    hot_query = ProjectDocumentYUpdate.filter(document_id=document_id)
    if before_id is not None:
        hot_query = hot_query.filter(id__lt=before_id)
    hot_rows = await hot_query.order_by("-id").limit(limit + 1)
    rows: list[HistoryRow] = [history_row_from_model(row) for row in hot_rows]

    if len(rows) <= limit:
        archive_query = ProjectDocumentUpdateArchive.filter(document_id=document_id)
        if before_id is not None:
            # Every record in a segment starting at or after the cursor is
            # excluded by the cursor, so those segments never need reading.
            archive_query = archive_query.filter(from_update_id__lt=before_id)
        archives = await archive_query.order_by("-from_update_id")
        for archive in archives:
            if len(rows) > limit:
                break
            records = await _read_archive_records(archive)
            if records is None:
                raise HistoryArchiveUnavailable(document_id, archive.id)
            for record in sorted(
                records, key=lambda item: int(item["id"]), reverse=True
            ):
                update_id = int(record["id"])
                if before_id is not None and update_id >= before_id:
                    continue
                rows.append(_history_row_from_record(record))
                if len(rows) > limit:
                    break

    # Hot rows and archived rows come from one id sequence; sorting also
    # de-duplicates a row that raced between the log and retention.
    unique = {row.id: row for row in rows}
    ordered = sorted(unique.values(), key=lambda row: row.id, reverse=True)
    items = ordered[:limit]
    has_more = len(ordered) > limit
    total = await count_history_rows(document_id) if include_total else 0
    return HistoryDescPage(items=items, has_more=has_more, total=total)


async def resolve_history_attribution(
    document_id: UUID,
    rows: list[HistoryRow],
    *,
    force_unknown: bool = False,
) -> list[ResolvedHistoryRow]:
    """Resolve who, if anyone, can be credited with each event.

    Byte-identical operations received from distinct declared senders are
    ambiguous: concurrent deletes produce the same Yjs delete set, so neither
    arrival order nor de-duplication can identify the operator.

    ``force_unknown`` is used when an archive segment needed for this range
    was unreadable: the hidden rows could contain a conflicting duplicate, so
    failing safe means withholding attribution for the whole page.
    """
    if force_unknown:
        return [
            ResolvedHistoryRow(row=row, attribution=ATTRIBUTION_UNKNOWN, author_id=None)
            for row in rows
        ]

    declared_authors: dict[str, set[UUID]] = defaultdict(set)
    conflicted_hashes: set[str] = set()
    for row in rows:
        if row.operation_conflict and row.update_hash:
            conflicted_hashes.add(row.update_hash)
        if (
            row.source == YUpdateSource.LOCAL_TRANSACTION.value
            and row.author_id is not None
            and row.update_hash
        ):
            declared_authors[row.update_hash].add(row.author_id)

    hashes = {row.update_hash for row in rows if row.update_hash}
    if hashes:
        actor_rows = await ProjectDocumentUpdateActor.filter(
            document_id=document_id,
            update_hash__in=list(hashes),
            author_id__isnull=False,
        ).values_list("update_hash", "author_id")
        for update_hash, author_id in actor_rows:
            declared_authors[update_hash].add(author_id)
        stored = await ProjectDocumentYUpdate.filter(
            document_id=document_id, update_hash__in=list(hashes)
        ).values_list("update_hash", "author_id", "source", "operation_conflict")
        for update_hash, author_id, source, operation_conflict in stored:
            if operation_conflict:
                conflicted_hashes.add(update_hash)
            if source == YUpdateSource.LOCAL_TRANSACTION.value and author_id:
                declared_authors[update_hash].add(author_id)

    for update_hash, authors in declared_authors.items():
        if len(authors) > 1:
            conflicted_hashes.add(update_hash)

    resolved: list[ResolvedHistoryRow] = []
    for row in rows:
        if row.update_hash in conflicted_hashes:
            resolved.append(
                ResolvedHistoryRow(
                    row=row, attribution=ATTRIBUTION_AMBIGUOUS, author_id=None
                )
            )
        elif (
            row.source == YUpdateSource.LOCAL_TRANSACTION.value
            and row.author_id is not None
        ):
            resolved.append(
                ResolvedHistoryRow(
                    row=row,
                    attribution=ATTRIBUTION_CLIENT_DECLARED,
                    author_id=row.author_id,
                )
            )
        else:
            resolved.append(
                ResolvedHistoryRow(
                    row=row, attribution=ATTRIBUTION_UNKNOWN, author_id=None
                )
            )
    return resolved
