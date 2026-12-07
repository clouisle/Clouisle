"""Periodic recovery for durable document-agent video generations."""

from __future__ import annotations

import asyncio
import logging

from app.core.celery import celery_app

logger = logging.getLogger(__name__)


def _get_event_loop() -> asyncio.AbstractEventLoop:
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


@celery_app.task(name="tasks.recover_pending_document_videos", ignore_result=False)
def recover_pending_document_videos(
    batch_size: int | None = None,
    lease_seconds: int | None = None,
) -> dict[str, int]:
    """Poll provider tasks persisted when a document video outlived its run."""
    from app.services.document_pending_videos import (
        PENDING_VIDEO_BATCH_SIZE,
        PENDING_VIDEO_LEASE_SECONDS,
        recover_pending_videos,
    )

    loop = _get_event_loop()
    try:
        return loop.run_until_complete(
            recover_pending_videos(
                batch_size=batch_size or PENDING_VIDEO_BATCH_SIZE,
                lease_seconds=lease_seconds or PENDING_VIDEO_LEASE_SECONDS,
            )
        )
    except Exception:
        logger.exception("Pending document video recovery failed")
        raise


__all__ = ["recover_pending_document_videos"]
