"""Durable delivery for Colsland document mention events.

A comment mention is committed by the collaboration store as a
``ProjectDocumentMentionEvent`` row in the same transaction as the Yjs update.
Delivery is intentionally *not* live in that transaction: the event is the
durable idempotency boundary, and this periodic task turns it into exactly one
``Notification`` and one IM system message.

Concurrency rules:

* A claim is a database lease (``status``/``lease_expires_at``); expired
  processing leases are reclaimed, so a crashed worker cannot lose an event.
* The event row is locked for the write transaction. Derived rows use
  deterministic ids (``Notification.id`` and ``ImMessage.client_msg_id``), so a
  replay finds and reuses the committed rows instead of inserting duplicates.
* The IM conversation row is locked and its sequence is allocated from the
  database, not from Redis. Redis/SSE are refreshed from committed rows.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import timedelta
from typing import Any
from uuid import UUID, uuid5, NAMESPACE_URL

from tortoise.expressions import F, Q
from tortoise.transactions import in_transaction

from app.api.v1.colsland.access import check_project_access
from app.collab.mention_events import (
    EVENT_STATUS_CANCELLED,
    EVENT_STATUS_DELIVERED,
    EVENT_STATUS_DISPATCHING,
    EVENT_STATUS_FAILED,
    EVENT_STATUS_PENDING,
    EVENT_STATUS_PROCESSING,
    TERMINAL_STATUSES,
)
from app.collab.mentions import mention_excerpt_from_state, mention_exists_in_state
from app.collab.store import build_state
from app.core.celery import celery_app
from app.core.i18n import t
from app.core.timezone import now_utc
from app.models.colsland import (
    Project,
    ProjectDocument,
    ProjectDocumentMentionEvent,
    ProjectMember,
)
from app.models.im import ImMessage, ImMessageType
from app.models.notification import (
    Notification,
    NotificationLevel,
    NotificationScope,
    NotificationSource,
)
from app.models.user import Team, TeamMember, User
from app.schemas.response import BusinessError
from app.services import im_service
from app.services.im_system_bridge import (
    DOCUMENT_MENTION_NOTIFICATION_TYPE,
    _build_notification_message,
)

logger = logging.getLogger(__name__)

# Lease covers the delivery transaction plus the post-commit cache refresh. A
# worker that dies anywhere in that window is reclaimed after this long.
MENTION_EVENT_LEASE_SECONDS = 120
MENTION_EVENT_BATCH_SIZE = 100
MENTION_EVENT_MAX_ATTEMPTS = 8
MENTION_EVENT_MAX_BACKOFF_SECONDS = 300

_MENTION_NOTIFICATION_NAMESPACE = uuid5(
    NAMESPACE_URL, "https://clouisle.local/colsland/document-mention"
)
_MENTION_CLIENT_MSG_PREFIX = "mention-"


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


def mention_notification_id(event: ProjectDocumentMentionEvent) -> UUID:
    """Deterministic notification id for one mention event.

    ``(document_id, mention_id)`` is unique, so a replayed delivery derives the
    same id and reuses the committed notification row.
    """
    return uuid5(
        _MENTION_NOTIFICATION_NAMESPACE,
        f"{event.document_id}:{event.mention_id}",
    )


def mention_message_client_msg_id(event: ProjectDocumentMentionEvent) -> str:
    """Deterministic IM retry key (44 chars, within the 64 char column)."""
    return f"{_MENTION_CLIENT_MSG_PREFIX}{mention_notification_id(event)}"


def _document_link(project_id: UUID, document_id: UUID) -> str:
    return f"/colsland/projects/{project_id}/documents/{document_id}"


def _notification_data(event: ProjectDocumentMentionEvent) -> dict[str, str]:
    return {
        "project_id": str(event.project_id),
        "document_id": str(event.document_id),
        "mention_id": str(event.mention_id),
        "operation_id": str(event.operation_id),
    }


async def _claim_due_events(limit: int) -> list[UUID]:
    """Claim due pending/expired events, returning their ids.

    PostgreSQL claims with ``FOR UPDATE SKIP LOCKED`` so concurrently running
    beat tasks never deliver the same event. The SQLite fallback keeps the same
    filter and runs under a write transaction (single-writer in tests).
    """
    from tortoise import Tortoise

    now = now_utc()
    lease_until = now + timedelta(seconds=MENTION_EVENT_LEASE_SECONDS)
    dialect = Tortoise.get_connection("default").capabilities.dialect

    if dialect == "postgres":
        rows = await Tortoise.get_connection("default").execute_query_dict(
            """
            UPDATE project_document_mention_events AS event
            SET status = 'processing',
                attempts = event.attempts + 1,
                lease_expires_at = $2,
                next_attempt_at = $2,
                updated_at = $2
            WHERE event.id IN (
                SELECT due.id
                FROM project_document_mention_events AS due
                WHERE (
                    (due.status = 'pending'
                     AND due.next_attempt_at <= $1)
                    OR (due.status = 'processing'
                        AND (due.lease_expires_at IS NULL
                             OR due.lease_expires_at <= $1))
                    OR (due.status = 'dispatching'
                        AND due.next_attempt_at <= $1
                        AND (due.lease_expires_at IS NULL
                             OR due.lease_expires_at <= $1))
                )
                ORDER BY due.next_attempt_at, due.id
                LIMIT $3
                FOR UPDATE SKIP LOCKED
            )
            RETURNING event.id
            """,
            [now, lease_until, limit],
        )
        return [row["id"] for row in rows]

    claim_filter = (
        Q(status=EVENT_STATUS_PENDING, next_attempt_at__lte=now)
        | (
            Q(status=EVENT_STATUS_PROCESSING)
            & (Q(lease_expires_at__isnull=True) | Q(lease_expires_at__lte=now))
        )
        | (
            Q(status=EVENT_STATUS_DISPATCHING, next_attempt_at__lte=now)
            & (Q(lease_expires_at__isnull=True) | Q(lease_expires_at__lte=now))
        )
    )
    async with in_transaction() as connection:
        rows = (
            await ProjectDocumentMentionEvent.filter(claim_filter)
            .using_db(connection)
            .order_by("next_attempt_at", "id")
            .limit(limit)
            .select_for_update(skip_locked=True)
            .all()
        )
        ids = [row.id for row in rows]
        if ids:
            await (
                ProjectDocumentMentionEvent.filter(id__in=ids)
                .using_db(connection)
                .update(
                    status=EVENT_STATUS_PROCESSING,
                    attempts=F("attempts") + 1,
                    lease_expires_at=lease_until,
                    next_attempt_at=lease_until,
                    updated_at=now,
                )
            )
    return ids


async def _recipient_can_read(
    event: ProjectDocumentMentionEvent, recipient: User
) -> bool:
    """Re-check the recipient's current access before creating any message.

    Mirrors ``validate_mention_permissions`` at mention creation time: active
    and approved account, current team/project membership, and project read
    permission. A trashed document, folder, project, or a deleted row cancels
    delivery.
    """
    if (
        not recipient.is_active
        or getattr(recipient, "approval_status", "") != "approved"
    ):
        return False

    project = await Project.filter(id=event.project_id, deleted_at__isnull=True).first()
    if project is None or project.team_id != event.team_id:
        return False

    document_visible = await ProjectDocument.filter(
        id=event.document_id,
        project_id=event.project_id,
        deleted_at__isnull=True,
        folder__deleted_at__isnull=True,
        project__deleted_at__isnull=True,
    ).exists()
    if not document_visible:
        return False

    if not await TeamMember.filter(
        team_id=event.team_id, user_id=event.recipient_id
    ).exists():
        return False
    if not await ProjectMember.filter(
        project_id=event.project_id, user_id=event.recipient_id
    ).exists():
        return False

    try:
        await check_project_access(event.project_id, recipient)
    except BusinessError:
        return False
    return True


async def _set_status(event_id: UUID, **fields: Any) -> None:
    fields.setdefault("updated_at", now_utc())
    await ProjectDocumentMentionEvent.filter(id=event_id).update(**fields)


async def _set_status_unless_terminal(event_id: UUID, **fields: Any) -> bool:
    """Update a non-terminal event, so a stale attempt cannot resurrect one.

    A paused attempt can outlive its lease while another worker commits the
    same event. Its late failure must not overwrite ``delivered``.
    """
    fields.setdefault("updated_at", now_utc())
    return bool(
        await ProjectDocumentMentionEvent.filter(id=event_id)
        .exclude(status__in=TERMINAL_STATUSES)
        .update(**fields)
    )


async def _cancel_event(event_id: UUID, reason: str) -> None:
    """Cancel a delivery without ever logging document-identifying data.

    ``notification_id IS NULL`` keeps a concurrent commit (which sets it in
    the same transaction as the derived rows) from being overwritten by a
    stale attempt whose lease expired.
    """
    updated = (
        await ProjectDocumentMentionEvent.filter(
            id=event_id, notification_id__isnull=True
        )
        .exclude(status__in=TERMINAL_STATUSES)
        .update(
            status=EVENT_STATUS_CANCELLED,
            lease_expires_at=None,
            next_attempt_at=now_utc(),
            updated_at=now_utc(),
        )
    )
    if updated:
        logger.info("Document mention event %s cancelled: %s", event_id, reason)


async def _mark_dispatching(event_id: UUID) -> None:
    await _set_status(event_id, status=EVENT_STATUS_DISPATCHING)


async def _mark_delivered(event_id: UUID) -> None:
    now = now_utc()
    await _set_status(
        event_id,
        status=EVENT_STATUS_DELIVERED,
        delivered_at=now,
        lease_expires_at=None,
        next_attempt_at=now,
    )


async def _reschedule_event(event_id: UUID) -> None:
    """Release a failed attempt back to the queue with bounded backoff."""
    event = await ProjectDocumentMentionEvent.filter(id=event_id).first()
    if event is None or event.status in TERMINAL_STATUSES:
        return

    now = now_utc()
    attempts = event.attempts or 0
    backoff = min(2**attempts, MENTION_EVENT_MAX_BACKOFF_SECONDS)
    if event.notification_id is not None:
        # The rows are committed; only the post-commit refresh is outstanding.
        status = EVENT_STATUS_DISPATCHING
    elif attempts >= MENTION_EVENT_MAX_ATTEMPTS:
        status = EVENT_STATUS_FAILED
        backoff = 0
    else:
        status = EVENT_STATUS_PENDING

    await _set_status_unless_terminal(
        event_id,
        status=status,
        lease_expires_at=None,
        next_attempt_at=now + timedelta(seconds=backoff),
    )


async def _mention_notification_copy(
    event: ProjectDocumentMentionEvent, recipient: User
) -> tuple[str, str, dict[str, str]]:
    """Name the actor, document and quoted context for the recipient."""
    title = t("notify_document_mention_title", lang=recipient.locale)
    document = await ProjectDocument.filter(id=event.document_id).first()
    document_title = (document.title or "").strip() if document else ""
    project = await Project.filter(id=event.project_id).first()
    team = await Team.filter(id=event.team_id).first()
    actor = await User.filter(id=event.actor_id).first() if event.actor_id else None
    actor_name = (actor.username or "").strip() if actor else ""
    if not actor_name:
        actor_name = t("notify_document_mention_someone", lang=recipient.locale)
    excerpt = (event.excerpt or "").strip()
    if document_title and excerpt:
        content = t(
            "notify_document_mention_detail",
            lang=recipient.locale,
            actor=actor_name,
            document=document_title,
            excerpt=excerpt,
        )
    elif document_title:
        content = t(
            "notify_document_mention_where",
            lang=recipient.locale,
            actor=actor_name,
            document=document_title,
        )
    else:
        content = t("notify_document_mention_content", lang=recipient.locale)
    data = _notification_data(event)
    data.update(
        {
            "team_id": str(event.team_id),
            "team_name": team.name if team else "",
            "project_name": project.name if project else "",
            "document_title": document_title,
            "excerpt": excerpt,
            "actor_id": str(actor.id) if actor else "",
            "actor_username": actor_name,
            "actor_avatar_url": (actor.avatar_url or "") if actor else "",
        }
    )
    return title, content, data


async def _deliver_event(event_id: UUID) -> str:
    """Deliver one claimed event; returns the outcome name for counters."""
    event = await ProjectDocumentMentionEvent.filter(id=event_id).first()
    if event is None:
        return "missing"
    if event.status in TERMINAL_STATUSES:
        return "skipped"

    if (
        event.notification_id is None
        and (event.attempts or 0) > MENTION_EVENT_MAX_ATTEMPTS
    ):
        await _set_status(
            event_id,
            status=EVENT_STATUS_FAILED,
            lease_expires_at=None,
            next_attempt_at=now_utc(),
        )
        return "failed"

    recipient = (
        await User.filter(id=event.recipient_id)
        .prefetch_related("roles__permissions")
        .first()
    )
    if recipient is None:
        await _cancel_event(event_id, "recipient_unavailable")
        return "cancelled"

    client_msg_id = mention_message_client_msg_id(event)

    # A previous attempt may have committed the rows and died before the
    # post-commit refresh. The committed rows are the source of truth: finish
    # the refresh and never insert a second message or notification. Access is
    # not re-checked here because delivery already happened; revoking access
    # cannot undo a committed notification.
    already_committed = event.notification_id is not None
    if already_committed:
        conversation = await im_service.get_or_create_system_conversation(
            event.team_id, event.recipient_id
        )
        existing_message = await ImMessage.filter(
            conversation_id=conversation.id, client_msg_id=client_msg_id
        ).first()
        existing_notification = await Notification.filter(
            id=event.notification_id
        ).first()
        if existing_message is not None and existing_notification is not None:
            await _mark_dispatching(event_id)
            healthy = await im_service.refresh_system_message_side_effects(
                event.recipient_id, existing_message
            )
            if healthy or (event.attempts or 0) >= MENTION_EVENT_MAX_ATTEMPTS:
                # Database truth is already committed; after the retry budget
                # the cache/SSE refresh is best effort only.
                await _mark_delivered(event_id)
                return "delivered"
            return "retried"
    else:
        if not await _recipient_can_read(event, recipient):
            await _cancel_event(event_id, "recipient_ineligible")
            return "cancelled"
        # The mention may have been deleted (or its recipient changed) while
        # the event waited for the author to stop editing. Rebuild the latest
        # persisted state and quote its current block text instead of the
        # excerpt captured at insertion time.
        latest_state, _last_update_id = await build_state(event.document_id)
        if not mention_exists_in_state(
            latest_state, event.mention_id, event.recipient_id
        ):
            await _cancel_event(event_id, "mention_removed")
            return "cancelled"
        excerpt = mention_excerpt_from_state(latest_state, event.mention_id)
        if excerpt != event.excerpt:
            await ProjectDocumentMentionEvent.filter(id=event.id).update(
                excerpt=excerpt, updated_at=now_utc()
            )
            event.excerpt = excerpt
        conversation = await im_service.get_or_create_system_conversation(
            event.team_id, event.recipient_id
        )

    notification_id = mention_notification_id(event)
    link_url = _document_link(event.project_id, event.document_id)

    async with in_transaction() as connection:
        locked = (
            await ProjectDocumentMentionEvent.filter(id=event.id)
            .using_db(connection)
            .select_for_update()
            .first()
        )
        if locked is None or locked.status in TERMINAL_STATUSES:
            return "skipped"

        notification = (
            await Notification.filter(id=notification_id).using_db(connection).first()
        )
        if notification is None:
            title, content, data = await _mention_notification_copy(event, recipient)
            # Deliberately bypasses AutoNotificationService: the per-type
            # opt-out must not suppress a direct mention.
            notification = Notification(
                id=notification_id,
                scope=NotificationScope.USER,
                team_id=event.team_id,
                user_id=event.recipient_id,
                type=DOCUMENT_MENTION_NOTIFICATION_TYPE,
                source=NotificationSource.BIZ,
                title=title,
                content=content,
                level=NotificationLevel.MEDIUM,
                data=data,
                link_url=link_url,
                created_at=now_utc(),
                updated_at=now_utc(),
            )
            await notification.save(using_db=connection)

        message_content, msg_type, payload = _build_notification_message(notification)
        message, _created = await im_service.create_system_message_in_transaction(
            connection,
            conversation,
            event.recipient_id,
            content=message_content,
            client_msg_id=client_msg_id,
            msg_type=msg_type or ImMessageType.SYSTEM_NOTICE,
            payload=payload,
        )

        now = now_utc()
        locked.notification_id = notification.id
        locked.status = EVENT_STATUS_DISPATCHING
        locked.lease_expires_at = now + timedelta(seconds=MENTION_EVENT_LEASE_SECONDS)
        locked.next_attempt_at = now
        await locked.save(
            using_db=connection,
            update_fields=[
                "notification_id",
                "status",
                "lease_expires_at",
                "next_attempt_at",
                "updated_at",
            ],
        )

    healthy = await im_service.refresh_system_message_side_effects(
        event.recipient_id, message
    )
    if not healthy and (event.attempts or 0) < MENTION_EVENT_MAX_ATTEMPTS:
        # Keep the committed event in dispatching; the lease expires and the
        # next run retries only the derived cache/SSE refresh.
        return "retried"

    await _mark_delivered(event_id)
    return "delivered"


async def _deliver_due_mention_events(limit: int | None = None) -> dict[str, int]:
    """Claim one batch of due events and deliver them independently."""
    claimed = await _claim_due_events(
        MENTION_EVENT_BATCH_SIZE if limit is None else limit
    )
    stats = {
        "claimed": len(claimed),
        "delivered": 0,
        "cancelled": 0,
        "failed": 0,
        "retried": 0,
        "skipped": 0,
    }
    for event_id in claimed:
        try:
            outcome = await _deliver_event(event_id)
        except Exception:
            # Includes a seq collision with a non-event writer: roll back and
            # retry later with a fresh sequence allocation.
            logger.exception("Document mention delivery failed for %s", event_id)
            try:
                await _reschedule_event(event_id)
            except Exception:
                logger.exception(
                    "Could not reschedule document mention event %s", event_id
                )
            stats["retried"] += 1
            continue
        if outcome in stats:
            stats[outcome] += 1

    logger.info("Document mention delivery finished: %s", stats)
    return stats


@celery_app.task(
    name="tasks.deliver_document_mention_notifications",
    ignore_result=True,
    queue="default",
)
def deliver_document_mention_notifications_task() -> dict[str, int]:
    """Deliver due document mention events (Celery beat task)."""
    loop = _get_event_loop()
    try:
        return loop.run_until_complete(_deliver_due_mention_events())
    except Exception as exc:
        logger.error("Failed to deliver document mentions: %s", exc, exc_info=True)
        raise
