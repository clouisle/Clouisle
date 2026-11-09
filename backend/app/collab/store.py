"""PostgreSQL persistence for Colsland Yjs document updates."""

from __future__ import annotations

import time
from contextlib import asynccontextmanager
from logging import getLogger
from typing import AsyncIterator
from uuid import UUID

from anyio import Lock, Semaphore
from pycrdt import Doc
from tortoise import Tortoise
from tortoise.transactions import in_transaction

from app.core.config import settings
from app.core.timezone import now_utc
from app.models.colsland import ProjectDocumentCollab, ProjectDocumentYUpdate

logger = getLogger(__name__)

# Number of appends between compaction checks; compaction only runs once the
# document holds more than the configured threshold of rows.
COMPACT_CHECK_EVERY = 256
SLOW_DB_LOG_SECONDS = 0.25

_compact_locks: dict[UUID, Lock] = {}
_db_semaphore: Semaphore | None = None
_append_counts: dict[UUID, int] = {}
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
    lock = _compact_locks.get(document_id)
    if lock is None:
        lock = Lock()
        _compact_locks[document_id] = lock
    return lock


def forget_document(document_id: UUID) -> None:
    """Drop per-document bookkeeping when a room is closed."""
    _append_counts.pop(document_id, None)
    _compact_locks.pop(document_id, None)
    _bootstrapped.discard(document_id)


async def has_updates(document_id: UUID) -> bool:
    return await ProjectDocumentYUpdate.filter(document_id=document_id).exists()


async def load_updates(document_id: UUID) -> list[bytes]:
    rows = (
        await ProjectDocumentYUpdate.filter(document_id=document_id)
        .order_by("id")
        .values_list("update", flat=True)
    )
    return [bytes(row) for row in rows]


async def append_update(document_id: UUID, update: bytes) -> None:
    """Append one Yjs update; safe to call concurrently from several workers."""
    started = time.perf_counter()
    async with db_slot():
        await ProjectDocumentYUpdate.create(document_id=document_id, update=update)
        if document_id not in _bootstrapped:
            await _mark_bootstrapped(document_id)
    elapsed = time.perf_counter() - started
    if elapsed > SLOW_DB_LOG_SECONDS:
        logger.warning(
            "Slow collaboration append for %s: %.0f ms", document_id, elapsed * 1000
        )
    count = _append_counts.get(document_id, 0) + 1
    _append_counts[document_id] = count
    if count % COMPACT_CHECK_EVERY == 0:
        await compact_if_needed(document_id)


async def _mark_bootstrapped(document_id: UUID) -> None:
    await ProjectDocumentCollab.get_or_create(document_id=document_id)
    updated = await ProjectDocumentCollab.filter(
        document_id=document_id, bootstrapped_at__isnull=True
    ).update(bootstrapped_at=now_utc(), claim_expires_at=None)
    if updated:
        _bootstrapped.add(document_id)


async def compact_if_needed(document_id: UUID, threshold: int = 1024) -> None:
    async with _lock_for(document_id), db_slot():
        dialect = Tortoise.get_connection("default").capabilities.dialect
        async with in_transaction() as connection:
            # The lock must be taken before reading: another worker may compact
            # or append between the read and the rewrite.
            if dialect == "postgres":
                locked = await connection.execute_query_dict(
                    "SELECT pg_try_advisory_xact_lock(hashtext($1)) AS locked",
                    [str(document_id)],
                )
                if not locked[0]["locked"]:
                    return
            rows = (
                await ProjectDocumentYUpdate.filter(document_id=document_id)
                .order_by("id")
                .values_list("id", "update")
            )
            if len(rows) <= threshold:
                return
            doc = Doc()
            for _row_id, update in rows:
                doc.apply_update(bytes(update))
            merged = doc.get_update()
            # Only rows read above are rewritten; updates appended by another
            # worker after the read stay in the log and are replayed later.
            last_id = rows[-1][0]
            await ProjectDocumentYUpdate.filter(
                document_id=document_id, id__lte=last_id
            ).delete()
            await ProjectDocumentYUpdate.create(document_id=document_id, update=merged)
        _append_counts[document_id] = 1
        logger.info("Compacted collaboration updates for document %s", document_id)
