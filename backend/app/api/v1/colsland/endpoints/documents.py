"""Colsland project document endpoints and collaboration tickets."""

from __future__ import annotations

import base64
import json
import logging
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import UUID, uuid4

import jwt
from fastapi import APIRouter, Depends, Query, Request
from tortoise.expressions import Q, Subquery
from tortoise.transactions import in_transaction

from app.api import deps
from app.api.v1.colsland.access import (
    PROJECT_EDITOR_ROLES,
    check_project_access,
    require_trash_manager,
)
from app.api.v1.colsland.presenters import (
    serialize_document,
    serialize_document_summary,
)
from app.collab.mention_events import (
    EVENT_STATUS_CANCELLED,
    EVENT_STATUS_PENDING,
)
from app.collab.mentions import mention_exists_in_state
from app.collab.store import (
    build_state,
    document_requires_mention_schema,
    has_updates,
)
from app.core.config import settings
from app.core.timezone import now_utc
from app.models.asset import Asset
from app.models.colsland import (
    ProjectAsset,
    ProjectAssetFolder,
    ProjectDocument,
    ProjectDocumentCollab,
    ProjectDocumentMedia,
    ProjectDocumentMentionEvent,
    ProjectDocumentYUpdate,
)
from app.models.user import User
from app.schemas.colsland import (
    ProjectDocumentCollabTicket,
    ProjectDocumentCollabTicketRequest,
    ProjectDocumentCreate,
    ProjectDocumentMentionCandidateOut,
    ProjectDocumentMentionCandidatePageOut,
    ProjectDocumentMentionNotificationOut,
    ProjectDocumentMentionNotificationSignal,
    ProjectDocumentMove,
    ProjectDocumentOut,
    ProjectDocumentSummaryOut,
    ProjectDocumentUpdate,
)
from app.schemas.response import (
    BusinessError,
    PageData,
    PageResponse,
    Response,
    ResponseCode,
    success,
)
from app.services.audit_log import AuditLogService
from app.services.media_signing import storage_key_from_media_url

router = APIRouter()

logger = logging.getLogger(__name__)

MAX_DOCUMENT_CONTENT_BYTES = 8 * 1024 * 1024
MENTION_CANDIDATE_DEFAULT_LIMIT = 20
MENTION_CANDIDATE_MAX_LIMIT = 50


def _as_utc(value: datetime) -> datetime:
    """Treat a naive database timestamp as UTC (SQLite returns naive values)."""
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _encode_mention_cursor(username: str, user_id: UUID) -> str:
    payload = json.dumps(
        {"u": username, "i": str(user_id)}, separators=(",", ":")
    ).encode("utf-8")
    return base64.urlsafe_b64encode(payload).decode("ascii").rstrip("=")


def _decode_mention_cursor(cursor: str) -> tuple[str, UUID]:
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        payload = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")))
        username = payload["u"]
        raw_user_id = payload["i"]
        if not isinstance(username, str) or not username:
            raise ValueError("invalid_username")
        if not isinstance(raw_user_id, str):
            raise ValueError("invalid_user_id")
        return username, UUID(raw_user_id)
    except (KeyError, TypeError, ValueError):
        raise BusinessError(
            code=ResponseCode.BAD_REQUEST,
            msg="Invalid cursor",
            status_code=400,
        ) from None


async def _find_mention_candidates(
    *,
    project_id: UUID,
    team_id: UUID,
    current_user: User,
    query: str,
    cursor: str | None,
    limit: int,
) -> tuple[list[User], str | None]:
    """List mentionable project members without per-candidate queries.

    The SQL conditions mirror ``check_project_access(..., write=False)`` for a
    project member: active team membership, an explicit project membership and
    a global ``project:read`` grant. Team admins who never joined the project
    are intentionally not candidates.
    """
    permitted_user_ids = User.filter(
        roles__permissions__code__in=("project:read", "*")
    ).values("id")
    candidates = User.filter(
        Q(is_superuser=True) | Q(id__in=Subquery(permitted_user_ids)),
        is_active=True,
        approval_status="approved",
        project_memberships__project_id=project_id,
        team_memberships__team_id=team_id,
    ).exclude(id=current_user.id)

    search = query.strip()
    if search:
        candidates = candidates.filter(username__icontains=search)

    if cursor is not None:
        last_username, last_user_id = _decode_mention_cursor(cursor)
        candidates = candidates.filter(
            Q(username__gt=last_username)
            | Q(username=last_username, id__gt=last_user_id)
        )

    rows = await candidates.distinct().order_by("username", "id").limit(limit + 1)
    page = rows[:limit]
    next_cursor = (
        _encode_mention_cursor(page[-1].username, page[-1].id)
        if page and len(rows) > limit
        else None
    )
    return page, next_cursor


def _not_in_trashed_folder(project_id: UUID) -> Q:
    """Match documents that are not inside a trashed folder.

    Written as a subquery rather than ``folder__deleted_at__isnull=True``
    because Tortoise turns relation filters in ``QuerySet.update()`` into
    ``UPDATE ... FROM <same table> JOIN ...``, which PostgreSQL rejects with
    "invalid reference to FROM-clause entry".
    """
    active_folder_ids = Subquery(
        ProjectAssetFolder.filter(
            project_id=project_id, deleted_at__isnull=True
        ).values("id")
    )
    return Q(folder_id__isnull=True) | Q(folder_id__in=active_folder_ids)


def _content_has_inline_mention(content: Any) -> bool:
    """Whether a BlockNote JSON snapshot contains an inline mention node.

    Only used before the first Yjs state exists: then the stored snapshot is
    the exact content a bootstrap client would seed. Afterwards the Yjs state
    is authoritative, so a stale snapshot must not decide access.
    """
    if isinstance(content, list):
        return any(_content_has_inline_mention(item) for item in content)
    if isinstance(content, dict):
        if content.get("type") == "mention":
            return True
        return any(_content_has_inline_mention(value) for value in content.values())
    return False


def _document_or_404(document: ProjectDocument | None) -> ProjectDocument:
    if document is None:
        raise BusinessError(
            code=ResponseCode.PROJECT_DOCUMENT_NOT_FOUND,
            msg_key="project_document_not_found",
            status_code=404,
        )
    return document


def _validate_content_size(content: list[dict[str, Any]]) -> None:
    size = len(json.dumps(content, ensure_ascii=False).encode("utf-8"))
    if size > MAX_DOCUMENT_CONTENT_BYTES:
        raise BusinessError(
            code=ResponseCode.PROJECT_DOCUMENT_TOO_LARGE,
            msg_key="project_document_too_large",
            data={"max_bytes": MAX_DOCUMENT_CONTENT_BYTES, "size": size},
        )


async def _validate_folder(project_id: UUID, folder_id: UUID | None) -> None:
    if folder_id is None:
        return
    exists = await ProjectAssetFolder.filter(
        id=folder_id, project_id=project_id, deleted_at__isnull=True
    ).exists()
    if not exists:
        raise BusinessError(
            code=ResponseCode.PROJECT_FOLDER_NOT_FOUND,
            msg_key="project_folder_not_found",
            status_code=404,
        )


def _collect_media_refs(
    content: list[dict[str, Any]] | None,
) -> tuple[set[UUID], set[str]]:
    asset_ids: set[UUID] = set()
    storage_keys: set[str] = set()

    def add_ref(raw_id: Any, url: Any) -> None:
        if isinstance(raw_id, str) and raw_id:
            try:
                asset_ids.add(UUID(raw_id))
            except ValueError:
                pass
        if isinstance(url, str):
            key = storage_key_from_media_url(url)
            if key:
                storage_keys.add(key)

    def walk(blocks: Any) -> None:
        for block in blocks or []:
            if not isinstance(block, dict):
                continue
            props = block.get("props")
            if isinstance(props, dict):
                add_ref(props.get("assetId"), props.get("url"))
                raw_items = props.get("items")
                if isinstance(raw_items, str):
                    try:
                        items = json.loads(raw_items)
                    except (TypeError, ValueError):
                        items = None
                    if isinstance(items, list):
                        for item in items:
                            if isinstance(item, dict):
                                add_ref(item.get("assetId"), item.get("url"))
            children = block.get("children")
            if isinstance(children, list):
                walk(children)

    walk(content)
    return asset_ids, storage_keys


async def _sync_document_media(
    document: ProjectDocument, content: list[dict[str, Any]]
) -> None:
    """Replace the asset-reference rows for a document snapshot."""
    asset_ids, storage_keys = _collect_media_refs(content)
    if storage_keys:
        asset_ids |= set(
            await Asset.filter(storage_key__in=storage_keys).values_list(
                "id", flat=True
            )
        )
    if asset_ids:
        visible = set(
            await ProjectAsset.filter(
                project_id=document.project_id,
                asset_id__in=asset_ids,
                deleted_at__isnull=True,
            ).values_list("asset_id", flat=True)
        )
        asset_ids &= visible
    existing = set(
        await ProjectDocumentMedia.filter(document_id=document.id).values_list(
            "asset_id", flat=True
        )
    )
    if existing == asset_ids:
        return
    async with in_transaction():
        await ProjectDocumentMedia.filter(document_id=document.id).delete()
        if asset_ids:
            await ProjectDocumentMedia.bulk_create(
                [
                    ProjectDocumentMedia(
                        id=uuid4(),
                        document_id=document.id,
                        project_id=document.project_id,
                        asset_id=asset_id,
                    )
                    for asset_id in asset_ids
                ]
            )


@router.get(
    "/{project_id}/documents",
    response_model=PageResponse[ProjectDocumentSummaryOut],
)
async def list_documents(
    project_id: UUID,
    trash: bool = False,
    folder_id: UUID | None = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=100),
    current_user: User = Depends(deps.PermissionChecker("project:read")),
) -> Any:
    access = await check_project_access(project_id, current_user)
    if trash:
        await require_trash_manager(access, current_user)
    query = ProjectDocument.filter(project_id=project_id)
    query = query.filter(deleted_at__isnull=not trash)
    query = query.filter(folder__deleted_at__isnull=True)
    if folder_id is not None:
        query = query.filter(folder_id=folder_id)
    total = await query.count()
    documents = (
        await query.prefetch_related("created_by", "updated_by")
        .order_by("-updated_at")
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    return success(
        data=PageData(
            items=[serialize_document_summary(document) for document in documents],
            total=total,
            page=page,
            page_size=page_size,
        )
    )


@router.post("/{project_id}/documents", response_model=Response[ProjectDocumentOut])
async def create_document(
    *,
    request: Request,
    project_id: UUID,
    document_in: ProjectDocumentCreate,
    current_user: User = Depends(deps.PermissionChecker("project:update")),
) -> Any:
    access = await check_project_access(project_id, current_user, write=True)
    await _validate_folder(project_id, document_in.folder_id)
    document = await ProjectDocument.create(
        project_id=project_id,
        folder_id=document_in.folder_id,
        title=(document_in.title or "").strip(),
        content=[],
        created_by_id=current_user.id,
        updated_by_id=current_user.id,
    )
    document = (
        await ProjectDocument.filter(id=document.id)
        .prefetch_related("created_by", "updated_by")
        .first()
    )
    await AuditLogService.log(
        user=current_user,
        action="create_project_document",
        resource_type="project_document",
        resource_id=document.id,
        resource_name=document.title,
        operation="create",
        status="success",
        request=request,
        metadata={"project_id": str(access.project.id)},
    )
    return success(
        data=serialize_document(document), msg_key="project_document_created"
    )


@router.get(
    "/{project_id}/documents/{document_id}",
    response_model=Response[ProjectDocumentOut],
)
async def get_document(
    project_id: UUID,
    document_id: UUID,
    current_user: User = Depends(deps.PermissionChecker("project:read")),
) -> Any:
    await check_project_access(project_id, current_user)
    document = (
        await ProjectDocument.filter(
            id=document_id,
            project_id=project_id,
            deleted_at__isnull=True,
            folder__deleted_at__isnull=True,
        )
        .prefetch_related("created_by", "updated_by")
        .first()
    )
    return success(data=serialize_document(_document_or_404(document)))


@router.get(
    "/{project_id}/documents/{document_id}/mention-candidates",
    response_model=Response[ProjectDocumentMentionCandidatePageOut],
)
async def list_document_mention_candidates(
    project_id: UUID,
    document_id: UUID,
    query: str = Query("", max_length=100),
    cursor: str | None = Query(None, max_length=1024),
    limit: int = Query(
        MENTION_CANDIDATE_DEFAULT_LIMIT,
        ge=1,
        le=MENTION_CANDIDATE_MAX_LIMIT,
    ),
    current_user: User = Depends(deps.PermissionChecker("project:update")),
) -> Any:
    access = await check_project_access(project_id, current_user, write=True)
    visible = await ProjectDocument.filter(
        _not_in_trashed_folder(project_id),
        id=document_id,
        project_id=project_id,
        deleted_at__isnull=True,
    ).exists()
    if not visible:
        raise BusinessError(
            code=ResponseCode.PROJECT_DOCUMENT_NOT_FOUND,
            msg_key="project_document_not_found",
            status_code=404,
        )

    candidates, next_cursor = await _find_mention_candidates(
        project_id=project_id,
        team_id=access.project.team_id,
        current_user=current_user,
        query=query,
        cursor=cursor,
        limit=limit,
    )
    return success(
        data=ProjectDocumentMentionCandidatePageOut(
            items=[
                ProjectDocumentMentionCandidateOut(
                    id=candidate.id,
                    username=candidate.username,
                    avatar_url=candidate.avatar_url,
                )
                for candidate in candidates
            ],
            next_cursor=next_cursor,
        )
    )


def _mention_notification_out(
    event: ProjectDocumentMentionEvent,
) -> ProjectDocumentMentionNotificationOut:
    return ProjectDocumentMentionNotificationOut(
        status=event.status,
        notify_at=_as_utc(event.next_attempt_at),
        max_notify_at=_as_utc(event.created_at)
        + timedelta(seconds=settings.COLLAB_MENTION_MAX_WAIT_SECONDS),
    )


@router.post(
    "/{project_id}/documents/{document_id}/mentions/{mention_id}/notification",
    response_model=Response[ProjectDocumentMentionNotificationOut],
)
async def signal_document_mention_notification(
    project_id: UUID,
    document_id: UUID,
    mention_id: UUID,
    signal_in: ProjectDocumentMentionNotificationSignal,
    current_user: User = Depends(deps.PermissionChecker("project:update")),
) -> Any:
    """Debounce or release one pending mention notification.

    ``activity`` keeps a pending event's persisted due time at
    ``now + IDLE`` (capped at ``created_at + MAX_WAIT``) while the author
    keeps editing the block. ``release`` is only accepted after the author's
    same-socket durability barrier proved that every preceding edit, including
    a delete set, was persisted; it then makes the event due immediately.

    Both signals are conditional single-statement updates, so a late
    ``activity`` can never postpone a released event and concurrent duplicate
    requests are idempotent. A released worker may already have claimed the
    row; the response then reports that state instead of re-scheduling it.
    """
    await check_project_access(project_id, current_user, write=True)
    visible = await ProjectDocument.filter(
        _not_in_trashed_folder(project_id),
        id=document_id,
        project_id=project_id,
        deleted_at__isnull=True,
    ).exists()
    if not visible:
        raise BusinessError(
            code=ResponseCode.PROJECT_DOCUMENT_NOT_FOUND,
            msg_key="project_document_not_found",
            status_code=404,
        )

    event = await ProjectDocumentMentionEvent.filter(
        project_id=project_id,
        document_id=document_id,
        mention_id=mention_id,
        actor_id=current_user.id,
    ).first()
    if event is None:
        raise BusinessError(
            code=ResponseCode.PROJECT_MENTION_NOTIFICATION_NOT_FOUND,
            msg="Mention notification not found",
            status_code=404,
        )
    if event.status != EVENT_STATUS_PENDING:
        # Terminal, or already claimed by the delivery worker: report the
        # current state instead of re-scheduling a non-pending event.
        return success(data=_mention_notification_out(event))
    if event.release_requested_at is not None:
        # Duplicate release: the event is already due; never rebuild state or
        # enqueue a second delivery on the idempotent path.
        return success(data=_mention_notification_out(event))

    now = now_utc()
    if signal_in.signal == "activity":
        cap = _as_utc(event.created_at) + timedelta(
            seconds=settings.COLLAB_MENTION_MAX_WAIT_SECONDS
        )
        target = min(
            now + timedelta(seconds=settings.COLLAB_MENTION_IDLE_SECONDS),
            cap,
        )
        if (
            event.status == EVENT_STATUS_PENDING
            and _as_utc(event.next_attempt_at) > now
            and _as_utc(event.next_attempt_at) < target
        ):
            await ProjectDocumentMentionEvent.filter(
                id=event.id,
                status=EVENT_STATUS_PENDING,
                release_requested_at__isnull=True,
                next_attempt_at__lt=target,
            ).update(next_attempt_at=target, updated_at=now)
            refreshed = await ProjectDocumentMentionEvent.filter(id=event.id).first()
            if refreshed is not None:
                event = refreshed
        return success(data=_mention_notification_out(event))

    barrier_stale = (
        event.barrier_update_id is None
        or event.barrier_at is None
        or _as_utc(event.barrier_at)
        < now - timedelta(seconds=settings.COLLAB_MENTION_BARRIER_TTL_SECONDS)
    )
    if not barrier_stale:
        # An edit stored after the barrier means the barrier no longer covers
        # the author's latest state (for example a delete that raced the ACK).
        barrier_stale = await ProjectDocumentYUpdate.filter(
            document_id=document_id,
            author_id=current_user.id,
            id__gt=event.barrier_update_id,
        ).exists()
    if barrier_stale:
        raise BusinessError(
            code=ResponseCode.PROJECT_MENTION_NOTIFICATION_NOT_DURABLE,
            msg="Durability barrier is missing or stale; resend it before releasing",
            status_code=409,
            data={"reason": "stale_durability_barrier", "retry_after_ms": 100},
        )

    latest_state, _last_update_id = await build_state(document_id)
    if not mention_exists_in_state(latest_state, event.mention_id, event.recipient_id):
        # Only an unclaimed pending event may be cancelled here: a worker
        # that already holds the lease (or committed the rows) owns the
        # outcome, so a racing release must not overwrite it.
        await ProjectDocumentMentionEvent.filter(
            id=event.id,
            status=EVENT_STATUS_PENDING,
            release_requested_at__isnull=True,
            notification_id__isnull=True,
        ).update(
            status=EVENT_STATUS_CANCELLED,
            lease_expires_at=None,
            next_attempt_at=now,
            updated_at=now,
        )
        refreshed = await ProjectDocumentMentionEvent.filter(id=event.id).first()
        if refreshed is not None:
            event = refreshed
        return success(data=_mention_notification_out(event))

    released = await ProjectDocumentMentionEvent.filter(
        id=event.id,
        status=EVENT_STATUS_PENDING,
        release_requested_at__isnull=True,
    ).update(
        release_requested_at=now,
        next_attempt_at=now,
        updated_at=now,
    )
    refreshed = await ProjectDocumentMentionEvent.filter(id=event.id).first()
    if refreshed is not None:
        event = refreshed
    if released:
        try:
            from app.tasks.document_mentions import (
                deliver_document_mention_notifications_task,
            )

            deliver_document_mention_notifications_task.delay()
        except Exception:
            # The persisted due time still makes the periodic beat task
            # deliver the event; a broker outage only adds latency.
            logger.warning(
                "Could not enqueue document mention delivery; beat fallback applies",
                exc_info=True,
            )
    return success(data=_mention_notification_out(event))


@router.put(
    "/{project_id}/documents/{document_id}",
    response_model=Response[ProjectDocumentOut],
)
async def update_document(
    *,
    request: Request,
    project_id: UUID,
    document_id: UUID,
    document_in: ProjectDocumentUpdate,
    current_user: User = Depends(deps.PermissionChecker("project:update")),
) -> Any:
    access = await check_project_access(project_id, current_user, write=True)
    if document_in.content is not None:
        _validate_content_size(document_in.content)

    fields: dict[str, Any] = {
        "updated_by_id": current_user.id,
        "updated_at": now_utc(),
    }
    if document_in.content is not None:
        fields["content"] = document_in.content
    if document_in.title is not None:
        fields["title"] = document_in.title.strip()[:255]

    updated = await ProjectDocument.filter(
        _not_in_trashed_folder(project_id),
        id=document_id,
        project_id=project_id,
        deleted_at__isnull=True,
    ).update(**fields)
    if updated == 0:
        raise BusinessError(
            code=ResponseCode.PROJECT_DOCUMENT_NOT_FOUND,
            msg_key="project_document_not_found",
            status_code=404,
        )

    document = (
        await ProjectDocument.filter(id=document_id)
        .prefetch_related("created_by", "updated_by")
        .first()
    )
    if document_in.content is not None:
        await _sync_document_media(document, document_in.content)
    await AuditLogService.log(
        user=current_user,
        action="update_project_document",
        resource_type="project_document",
        resource_id=document.id,
        resource_name=document.title,
        operation="update",
        status="success",
        request=request,
        metadata={
            "project_id": str(access.project.id),
            "revision": document.revision,
        },
    )
    return success(
        data=serialize_document(document), msg_key="project_document_updated"
    )


async def _claim_bootstrap(document_id: UUID) -> bool:
    """Reserve the one client allowed to seed a document's initial Yjs state.

    Legacy documents only have a JSON snapshot, and BlockNote JSON can only be
    converted to Yjs in the browser. The first editor claims a short lease so
    two clients cannot seed the same document concurrently.
    """
    if await has_updates(document_id):
        return False

    await ProjectDocumentCollab.get_or_create(document_id=document_id)
    now = now_utc()
    claimed = (
        await ProjectDocumentCollab.filter(
            document_id=document_id,
            bootstrapped_at__isnull=True,
        )
        .filter(Q(claim_expires_at__isnull=True) | Q(claim_expires_at__lte=now))
        .update(
            claim_expires_at=now
            + timedelta(seconds=settings.COLLAB_BOOTSTRAP_CLAIM_SECONDS)
        )
    )
    if claimed:
        return True
    raise BusinessError(
        code=ResponseCode.PROJECT_DOCUMENT_NOT_READY,
        msg_key="project_document_not_ready",
        status_code=409,
        data={"retry_after_ms": 500},
    )


@router.post(
    "/{project_id}/documents/{document_id}/collab-ticket",
    response_model=Response[ProjectDocumentCollabTicket],
)
async def create_collab_ticket(
    project_id: UUID,
    document_id: UUID,
    ticket_in: ProjectDocumentCollabTicketRequest | None = None,
    current_user: User = Depends(deps.PermissionChecker("project:read")),
) -> Any:
    """Issue a short-lived ticket for the collaboration WebSocket.

    ``ticket_in.mention_schema`` is the client's opt-in to the inline-mention
    schema. Legacy clients omit it and are refused before a ticket is signed
    when the authoritative Yjs state already contains a mention node, because
    an unknown inline node would be dropped or corrupted by their editor.
    """
    access = await check_project_access(project_id, current_user)
    visible = await ProjectDocument.filter(
        id=document_id,
        project_id=project_id,
        deleted_at__isnull=True,
        folder__deleted_at__isnull=True,
    ).exists()
    if not visible:
        raise BusinessError(
            code=ResponseCode.PROJECT_DOCUMENT_NOT_FOUND,
            msg_key="project_document_not_found",
            status_code=404,
        )

    can_edit = access.effective_role in PROJECT_EDITOR_ROLES
    mention_schema = ticket_in.mention_schema if ticket_in is not None else False
    # Reject before ``_claim_bootstrap`` so a denied legacy editor never
    # consumes the lease another (capable) editor needs.
    if not mention_schema:
        requires_mention_schema = await document_requires_mention_schema(document_id)
        if not requires_mention_schema and not await has_updates(document_id):
            # No Yjs state yet: the stored snapshot is what a bootstrap client
            # would seed, so an inline mention there must block legacy clients
            # too. Once state exists it is authoritative and the snapshot is
            # only a derived, possibly stale cache.
            snapshot_rows = await ProjectDocument.filter(id=document_id).values_list(
                "content", flat=True
            )
            snapshot = snapshot_rows[0] if snapshot_rows else None
            requires_mention_schema = _content_has_inline_mention(snapshot)
        if requires_mention_schema:
            raise BusinessError(
                code=ResponseCode.BAD_REQUEST,
                msg=(
                    "This client cannot open a document that contains mentions. "
                    "Refresh to update."
                ),
                status_code=426,
                data={"reason": "client_schema_upgrade_required"},
            )

    if can_edit:
        bootstrap_required = await _claim_bootstrap(document_id)
    else:
        # Viewers can never seed: the read-only channel drops their updates.
        # Make them wait until an editor has materialized the Yjs state.
        if not await has_updates(document_id):
            raise BusinessError(
                code=ResponseCode.PROJECT_DOCUMENT_NOT_READY,
                msg_key="project_document_not_ready",
                status_code=409,
                data={"retry_after_ms": 500},
            )
        bootstrap_required = False
    expires_in = settings.COLLAB_TICKET_TTL_SECONDS
    issued_at = now_utc()
    ticket = jwt.encode(
        {
            "typ": "collab",
            "aud": "colsland-collab",
            "sub": str(current_user.id),
            "doc": str(document_id),
            "proj": str(project_id),
            "edit": can_edit,
            "mention": mention_schema,
            "iat": issued_at,
            "exp": issued_at + timedelta(seconds=expires_in),
        },
        settings.SECRET_KEY,
        algorithm=settings.ALGORITHM,
    )
    return success(
        data=ProjectDocumentCollabTicket(
            ticket=ticket,
            room=str(document_id),
            can_edit=can_edit,
            bootstrap_required=bootstrap_required,
            mentions_enabled=settings.COLLAB_MENTIONS_ENABLED,
            expires_in=expires_in,
        )
    )


@router.delete(
    "/{project_id}/documents/{document_id}/collab-ticket",
    response_model=Response[dict],
)
async def release_collab_ticket(
    project_id: UUID,
    document_id: UUID,
    current_user: User = Depends(deps.PermissionChecker("project:update")),
) -> Any:
    """Release an unused bootstrap claim so another editor can seed the doc."""
    await check_project_access(project_id, current_user, write=True)
    visible = await ProjectDocument.filter(
        id=document_id,
        project_id=project_id,
        deleted_at__isnull=True,
    ).exists()
    if not visible:
        raise BusinessError(
            code=ResponseCode.PROJECT_DOCUMENT_NOT_FOUND,
            msg_key="project_document_not_found",
            status_code=404,
        )
    await ProjectDocumentCollab.filter(
        document_id=document_id, bootstrapped_at__isnull=True
    ).update(claim_expires_at=None)
    return success(data={"document_id": str(document_id)})


@router.patch(
    "/{project_id}/documents/{document_id}/move",
    response_model=Response[ProjectDocumentOut],
)
async def move_document(
    *,
    request: Request,
    project_id: UUID,
    document_id: UUID,
    document_in: ProjectDocumentMove,
    current_user: User = Depends(deps.PermissionChecker("project:update")),
) -> Any:
    access = await check_project_access(project_id, current_user, write=True)
    await _validate_folder(project_id, document_in.folder_id)
    updated = await ProjectDocument.filter(
        _not_in_trashed_folder(project_id),
        id=document_id,
        project_id=project_id,
        deleted_at__isnull=True,
    ).update(folder_id=document_in.folder_id)
    if updated == 0:
        raise BusinessError(
            code=ResponseCode.PROJECT_DOCUMENT_NOT_FOUND,
            msg_key="project_document_not_found",
            status_code=404,
        )
    document = (
        await ProjectDocument.filter(id=document_id)
        .prefetch_related("created_by", "updated_by")
        .first()
    )
    await AuditLogService.log(
        user=current_user,
        action="move_project_document",
        resource_type="project_document",
        resource_id=document.id,
        resource_name=document.title,
        operation="update",
        status="success",
        request=request,
        metadata={
            "project_id": str(access.project.id),
            "folder_id": str(document_in.folder_id) if document_in.folder_id else None,
        },
    )
    return success(data=serialize_document(document))


@router.delete("/{project_id}/documents/{document_id}", response_model=Response[dict])
async def delete_document(
    *,
    request: Request,
    project_id: UUID,
    document_id: UUID,
    current_user: User = Depends(deps.PermissionChecker("project:update")),
) -> Any:
    access = await check_project_access(project_id, current_user, write=True)
    document = await ProjectDocument.filter(
        id=document_id,
        project_id=project_id,
        deleted_at__isnull=True,
        folder__deleted_at__isnull=True,
    ).first()
    _document_or_404(document)
    await ProjectDocument.filter(id=document.id).update(
        deleted_at=now_utc(), deleted_by_id=current_user.id
    )
    await AuditLogService.log(
        user=current_user,
        action="delete_project_document",
        resource_type="project_document",
        resource_id=document.id,
        resource_name=document.title,
        operation="delete",
        status="success",
        request=request,
        metadata={"project_id": str(access.project.id)},
    )
    return success(
        data={"document_id": str(document.id)},
        msg_key="project_document_deleted",
    )


@router.post(
    "/{project_id}/documents/{document_id}/restore",
    response_model=Response[ProjectDocumentOut],
)
async def restore_document(
    *,
    request: Request,
    project_id: UUID,
    document_id: UUID,
    current_user: User = Depends(deps.PermissionChecker("project:update")),
) -> Any:
    access = await check_project_access(project_id, current_user, write=True)
    await require_trash_manager(access, current_user)
    document = await ProjectDocument.filter(
        id=document_id,
        project_id=project_id,
        deleted_at__isnull=False,
        folder__deleted_at__isnull=True,
    ).first()
    _document_or_404(document)
    await ProjectDocument.filter(id=document.id).update(
        deleted_at=None, deleted_by_id=None
    )
    document = (
        await ProjectDocument.filter(id=document.id)
        .prefetch_related("created_by", "updated_by")
        .first()
    )
    await AuditLogService.log(
        user=current_user,
        action="restore_project_document",
        resource_type="project_document",
        resource_id=document.id,
        resource_name=document.title,
        operation="update",
        status="success",
        request=request,
        metadata={"project_id": str(access.project.id)},
    )
    return success(
        data=serialize_document(document), msg_key="project_document_restored"
    )


@router.delete(
    "/{project_id}/trash/documents/{document_id}", response_model=Response[dict]
)
async def purge_trashed_document(
    *,
    request: Request,
    project_id: UUID,
    document_id: UUID,
    current_user: User = Depends(deps.PermissionChecker("project:update")),
) -> Any:
    access = await check_project_access(project_id, current_user, write=True)
    await require_trash_manager(access, current_user)
    document = await ProjectDocument.filter(
        id=document_id,
        project_id=project_id,
        deleted_at__isnull=False,
        folder__deleted_at__isnull=True,
    ).first()
    _document_or_404(document)
    await ProjectDocument.filter(id=document.id).delete()
    await AuditLogService.log(
        user=current_user,
        action="purge_project_document",
        resource_type="project_document",
        resource_id=document.id,
        resource_name=document.title,
        operation="delete",
        status="success",
        request=request,
        metadata={"project_id": str(access.project.id)},
    )
    return success(
        data={"document_id": str(document.id)},
        msg_key="project_document_purged",
    )
