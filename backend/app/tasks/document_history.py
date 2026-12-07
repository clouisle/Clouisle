"""Retention and cold-storage archiving for Colsland document history."""

from __future__ import annotations

import asyncio
import base64
import gzip
import json
import logging
from datetime import timedelta

from app.core.celery import celery_app
from app.core.timezone import now_utc
from app.models.colsland import (
    ProjectDocumentUpdateArchive,
    ProjectDocumentYUpdate,
)
from app.models.site_setting import SiteSetting

logger = logging.getLogger(__name__)

ARCHIVE_CHUNK_ROWS = 1000


def _get_event_loop():
    try:
        loop = asyncio.get_event_loop()
        if loop.is_closed():
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
        return loop
    except RuntimeError:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        return loop


def _segment_payload(rows: list[ProjectDocumentYUpdate]) -> bytes:
    lines = []
    for row in rows:
        lines.append(
            json.dumps(
                {
                    "id": row.id,
                    "author_id": str(row.author_id) if row.author_id else None,
                    "source": row.source,
                    "client_id": row.client_id,
                    "client_ids": row.client_ids or [],
                    "update_hash": row.update_hash,
                    "operation_id": str(row.operation_id) if row.operation_id else None,
                    "operation_conflict": bool(row.operation_conflict),
                    "operation_group_id": (
                        str(row.operation_group_id) if row.operation_group_id else None
                    ),
                    "byte_size": row.byte_size,
                    "created_at": row.created_at.isoformat(),
                    "update": base64.b64encode(bytes(row.update)).decode("ascii"),
                },
                separators=(",", ":"),
            )
        )
    return gzip.compress("\n".join(lines).encode("utf-8"))


@celery_app.task(name="tasks.archive_document_history")
def archive_document_history():
    """Apply the admin retention setting to every document with old updates."""
    loop = _get_event_loop()
    try:
        return loop.run_until_complete(_archive_document_history())
    except Exception as exc:
        logger.error("Failed to archive document history: %s", exc, exc_info=True)
        raise


async def _archive_document_history() -> dict:
    from app.api.v1.endpoints.upload import UPLOAD_ROOT
    from app.collab.store import create_checkpoint
    from app.services.upload_storage import get_upload_storage_backend

    retention_days = int(
        await SiteSetting.get_value("document_history_retention_days", 365)
    )
    archive_enabled = bool(
        await SiteSetting.get_value("document_history_archive_enabled", True)
    )
    cutoff = now_utc() - timedelta(days=retention_days)

    document_ids = [
        row["document_id"]
        for row in await ProjectDocumentYUpdate.filter(created_at__lt=cutoff)
        .distinct()
        .values("document_id")
    ]
    if not document_ids:
        return {
            "status": "success",
            "documents": 0,
            "archived": 0,
            "deleted": 0,
            "retention_days": retention_days,
            "archive_enabled": archive_enabled,
        }

    storage = await get_upload_storage_backend(UPLOAD_ROOT) if archive_enabled else None
    archived_total = 0
    deleted_total = 0
    processed_documents = 0

    for document_id in document_ids:
        # Always extend the checkpoint to the newest update before pruning;
        # rows are only deleted when a checkpoint covers them.
        checkpoint = await create_checkpoint(document_id, force=True)
        if checkpoint is None or checkpoint.through_update_id <= 0:
            continue

        processed_documents += 1
        while True:
            rows = (
                await ProjectDocumentYUpdate.filter(
                    document_id=document_id,
                    created_at__lt=cutoff,
                    id__lte=checkpoint.through_update_id,
                )
                .order_by("id")
                .limit(ARCHIVE_CHUNK_ROWS)
            )
            if not rows:
                break

            from_update_id = rows[0].id
            to_update_id = rows[-1].id
            if archive_enabled and storage is not None:
                existing = await ProjectDocumentUpdateArchive.filter(
                    document_id=document_id,
                    from_update_id=from_update_id,
                    to_update_id=to_update_id,
                ).first()
                if existing is None:
                    payload = _segment_payload(rows)
                    key = (
                        f"document-history/{document_id}/"
                        f"{from_update_id}-{to_update_id}.jsonl.gz"
                    )
                    await storage.save(key, payload, "application/gzip")
                    await ProjectDocumentUpdateArchive.create(
                        document_id=document_id,
                        from_update_id=from_update_id,
                        to_update_id=to_update_id,
                        storage_key=key,
                        size_bytes=len(payload),
                        row_count=len(rows),
                    )
                    archived_total += len(rows)

            deleted = await ProjectDocumentYUpdate.filter(
                document_id=document_id, id__in=[row.id for row in rows]
            ).delete()
            deleted_total += deleted
            if len(rows) < ARCHIVE_CHUNK_ROWS:
                break

    result = {
        "status": "success",
        "documents": processed_documents,
        "archived": archived_total,
        "deleted": deleted_total,
        "retention_days": retention_days,
        "archive_enabled": archive_enabled,
    }
    logger.info("Document history retention finished: %s", result)
    return result
