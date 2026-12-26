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
from app.collab.schema import (
    ALL_SCHEMA_CAPABILITIES,
    CAP_AGENT_TASK,
    CAP_MATH,
    CAP_MENTION,
    SCHEMA_TAGS,
    normalize_schema_capabilities,
)
from app.collab.store import (
    build_state,
    document_required_schema_capabilities,
    has_updates,
)
from app.core.config import settings
from app.core.timezone import now_utc
from app.models.asset import Asset
from app.models.agent_run import AgentRun
from app.models.colsland import (
    ProjectAsset,
    ProjectAssetFolder,
    ProjectDocument,
    ProjectDocumentAgentTask,
    ProjectDocumentCollab,
    ProjectDocumentMedia,
    ProjectDocumentMentionEvent,
    ProjectDocumentUpdateArchive,
    ProjectDocumentYUpdate,
)
from app.models.user import User
from app.schemas.colsland import (
    ProjectDocumentAgentTaskCancelOut,
    ProjectDocumentAgentTaskCreate,
    ProjectDocumentAgentTaskOut,
    ProjectDocumentAgentTaskStartOut,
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
    return CAP_MENTION in _content_required_schema_capabilities(content)


def _content_has_agent_nodes(content: Any) -> bool:
    """Whether a BlockNote JSON snapshot contains agent task/mention nodes.

    Only used when no Yjs state exists yet; afterwards the update log is
    authoritative and a stale JSON cache must not decide this.
    """
    return CAP_AGENT_TASK in _content_required_schema_capabilities(content)


def _content_has_agent_task_blocks(content: Any) -> bool:
    """Whether a BlockNote JSON snapshot contains an Agent result block."""
    if isinstance(content, list):
        return any(_content_has_agent_task_blocks(item) for item in content)
    if isinstance(content, dict):
        if content.get("type") == "agentTask":
            return True
        return any(_content_has_agent_task_blocks(value) for value in content.values())
    return False


def _content_required_schema_capabilities(content: Any) -> frozenset[str]:
    """Schema capabilities needed to render a BlockNote JSON snapshot."""
    required: set[str] = set()
    stack: list[Any] = [content]
    while stack:
        item = stack.pop()
        if isinstance(item, list):
            stack.extend(item)
        elif isinstance(item, dict):
            node_type = item.get("type")
            capability = (
                SCHEMA_TAGS.get(node_type) if isinstance(node_type, str) else None
            )
            if capability is not None:
                required.add(capability)
            stack.extend(item.values())
    return frozenset(required)


def _content_has_math_nodes(content: Any) -> bool:
    """Whether a BlockNote JSON snapshot contains inline or block formulas."""
    return CAP_MATH in _content_required_schema_capabilities(content)


async def _required_schema_for_document(
    project_id: UUID, document_id: UUID
) -> frozenset[str]:
    """Capabilities required by authoritative Yjs state or a bootstrap snapshot.

    Checked before issuing a ticket so a legacy client cannot consume the
    bootstrap claim or receive state containing nodes it would corrupt.
    """
    if await _document_has_authoritative_state(document_id):
        return await document_required_schema_capabilities(document_id)
    document = await ProjectDocument.filter(
        id=document_id,
        project_id=project_id,
        deleted_at__isnull=True,
        folder__deleted_at__isnull=True,
    ).first()
    return _content_required_schema_capabilities(
        getattr(document, "content", None) or []
    )


async def _document_has_authoritative_state(document_id: UUID) -> bool:
    """Whether persisted collaborative state exists beyond the JSON cache."""
    return (
        await has_updates(document_id)
        or await ProjectDocumentUpdateArchive.filter(document_id=document_id).exists()
    )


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
        # Before the first Yjs update, this JSON is exactly the seed a
        # bootstrap client materializes, so an Agent result block here would
        # bypass the fenced intent. Once state exists the snapshot is only a
        # derived cache and legal write-back must keep working.
        if _content_has_agent_task_blocks(
            document_in.content
        ) and not await _document_has_authoritative_state(document_id):
            raise BusinessError(
                code=ResponseCode.PROJECT_DOCUMENT_CONFLICT,
                msg=(
                    "Agent task blocks cannot be introduced through the JSON "
                    "snapshot before the document has collaborative state."
                ),
                status_code=409,
                data={"reason": "agent_task_snapshot_unverified"},
            )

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
    if await _document_has_authoritative_state(document_id):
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
    """Issue a short-lived ticket for the collaboration WebSocket."""
    # Resolve write capability through the same guard the REST endpoints use;
    # a read-only check alone would let a team viewer with a project editor role
    # (or a role lacking ``project:update``) write over the WebSocket.
    access = await check_project_access(project_id, current_user, resolve_write=True)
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

    can_edit = access.can_write

    requested_schema = normalize_schema_capabilities(
        mention_schema=bool(ticket_in and ticket_in.mention_schema),
        agent_task_schema=bool(ticket_in and ticket_in.agent_task_schema),
        math_schema=bool(ticket_in and ticket_in.math_schema),
    )
    missing_schema = ALL_SCHEMA_CAPABILITIES - requested_schema
    if missing_schema:
        required_schema = await _required_schema_for_document(project_id, document_id)
        if required_schema & missing_schema:
            raise BusinessError(
                code=ResponseCode.PROJECT_DOCUMENT_CONFLICT,
                msg_key="project_document_conflict",
                status_code=426,
                data={"reason": "client_schema_upgrade_required"},
            )

    if can_edit:
        bootstrap_required = await _claim_bootstrap(document_id)
    else:
        # Viewers can never seed: the read-only channel drops their updates.
        # Make them wait until an editor has materialized the Yjs state.
        if not await _document_has_authoritative_state(document_id):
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
            "mention_schema": bool(ticket_in and ticket_in.mention_schema),
            "agent_task_schema": bool(ticket_in and ticket_in.agent_task_schema),
            "math_schema": bool(ticket_in and ticket_in.math_schema),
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


# ============ Document agent tasks ============


def _require_project_agent_callable(agent: Any) -> None:
    """Mirror the project candidate rules at execution time.

    A project link is not enough: unpublishing an agent, or changing it to
    private, must stop new document runs even while the link row remains.
    """
    from app.models.agent import AgentStatus, AgentVisibility

    if agent.status != AgentStatus.PUBLISHED:
        raise BusinessError(
            code=ResponseCode.AGENT_NOT_PUBLISHED,
            msg_key="agent_not_published",
            status_code=400,
        )
    if agent.visibility not in (AgentVisibility.TEAM, AgentVisibility.PUBLIC):
        raise BusinessError(
            code=ResponseCode.PROJECT_AGENT_NOT_AVAILABLE,
            msg_key="project_agent_not_available",
            status_code=400,
        )


def _agent_task_or_404(
    task: ProjectDocumentAgentTask | None,
) -> ProjectDocumentAgentTask:
    if task is None:
        raise BusinessError(
            code=ResponseCode.PROJECT_AGENT_TASK_NOT_FOUND,
            msg_key="project_agent_task_not_found",
            status_code=404,
        )
    return task


def _task_status(task: ProjectDocumentAgentTask, run: "AgentRun | None") -> str:
    """Map the durable AgentRun to the block-visible task status."""
    from app.models.agent_run import AgentRunStatus

    if run is not None:
        if run.status == AgentRunStatus.WAITING:
            return (
                "waiting_input"
                if run.pending_tool_name == "ask_user"
                else "waiting_approval"
            )
        if run.status == AgentRunStatus.STOPPING:
            return "cancelling"
        return {
            AgentRunStatus.QUEUED: "queued",
            AgentRunStatus.RUNNING: "running",
            AgentRunStatus.COMPLETING: "running",
            AgentRunStatus.COMPLETED: "completed",
            AgentRunStatus.FAILED: "failed",
            AgentRunStatus.STOPPED: "cancelled",
            AgentRunStatus.INTERRUPTED: "interrupted",
        }.get(run.status, "running")
    if task.state == "failed":
        return "failed"
    if task.state == "cancelled":
        return "cancelled"
    # Crash window: the task row committed but no run was ever linked. Only
    # report interrupted after a short grace period so an in-flight submit
    # is not mislabelled.
    age = now_utc() - _as_utc(task.created_at)
    if age.total_seconds() > 60:
        return "interrupted"
    return "queued"


async def _task_run(task: ProjectDocumentAgentTask) -> "AgentRun | None":
    from app.models.agent_run import AgentRun

    if task.run_id is None:
        return None
    return await AgentRun.get_or_none(id=task.run_id)


READING_POSITION_LIMIT = 50
READING_LABEL_CHARS = 80


async def _reading_positions(task: ProjectDocumentAgentTask) -> dict[str, Any]:
    """Safe, ordered list of the positions a run actually read.

    Labels come from the frozen snapshot (short preview) rather than the raw
    tool arguments or results, so this projection cannot leak tool payloads.
    The endpoint already requires project/document read access.
    """
    from app.models.colsland import ProjectDocumentAgentRead

    rows = (
        await ProjectDocumentAgentRead.filter(task_id=task.id)
        .order_by("created_at", "id")
        .values_list("block_ids", flat=True)
    )
    snapshot = {
        str(block.get("id")): block
        for block in (task.snapshot_blocks or [])
        if isinstance(block, dict) and block.get("id")
    }
    locations: list[dict[str, Any]] = []
    seen: set[str] = set()
    truncated = False
    for block_ids in rows:
        if not isinstance(block_ids, list):
            continue
        for raw_id in block_ids:
            block_id = str(raw_id)
            if not block_id or block_id in seen:
                continue
            if len(locations) >= READING_POSITION_LIMIT:
                truncated = True
                break
            seen.add(block_id)
            block = snapshot.get(block_id)
            title = None
            chars = None
            if block is not None:
                text = " ".join(str(block.get("text") or "").split())
                title = text[:READING_LABEL_CHARS] or None
                chars = len(str(block.get("text") or ""))
            locations.append({"block_id": block_id, "title": title, "chars": chars})
        if truncated:
            break
    return {"locations": locations, "locations_truncated": truncated}


async def _task_out(
    *,
    task: ProjectDocumentAgentTask,
    run: "AgentRun | None",
    current_user: User,
    effective_role: str,
    artifacts: list[dict[str, Any]] | None = None,
    pending_videos: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    from app.models.agent import Agent, Message

    status = _task_status(task, run)
    agent = await Agent.get_or_none(id=task.agent_id)
    initiator_username = None
    if task.initiator_id is not None:
        initiator = await User.get_or_none(id=task.initiator_id)
        if initiator is not None:
            initiator_username = initiator.username
    is_initiator = task.initiator_id == current_user.id
    can_manage = is_initiator or effective_role in PROJECT_EDITOR_ROLES

    result = None
    if status == "completed":
        text = task.result_text
        if text is None and run is not None and run.canonical_message_id:
            message = await Message.get_or_none(id=run.canonical_message_id)
            if message is not None and isinstance(message.content, str):
                text = message.content
        if artifacts is None:
            from app.services.document_agent_outputs import task_output_artifacts

            artifacts = (await task_output_artifacts([task])).get(task.id, [])
        if pending_videos is None:
            from app.services.document_pending_videos import task_pending_videos

            pending_videos = (await task_pending_videos([task])).get(task.id, [])
        if text is not None or artifacts or pending_videos:
            # A run may produce only files or still-pending videos; the block
            # still needs a result.
            result = {
                "text": text or "",
                "format": "markdown",
                "artifacts": artifacts,
                "pending_videos": pending_videos,
            }

    reading_positions = await _reading_positions(task)

    error_code = None
    if status in {"failed", "interrupted"}:
        error_code = (run.error_code if run is not None else None) or task.error_code
        if status == "interrupted" and run is None and error_code is None:
            error_code = "submission_interrupted"

    return {
        "id": task.id,
        "status": status,
        "instruction": task.instruction,
        "agent_id": task.agent_id,
        "agent_name": agent.name if agent is not None else None,
        "agent_icon": agent.icon if agent is not None else None,
        "initiator_username": initiator_username,
        "initiator_id": initiator.id if initiator_username is not None else None,
        "result": result,
        "reading": {
            "calls": task.read_calls,
            "blocks": task.read_blocks,
            "chars": task.read_chars,
            "truncated": task.read_truncated,
            **reading_positions,
        },
        "error_code": error_code,
        "created_at": task.created_at,
        "updated_at": run.updated_at if run is not None else task.updated_at,
        "anchor_block_id": task.anchor_block_id,
        "result_block_id": task.block_id,
        "parent_task_id": getattr(task, "parent_task_id", None),
        "can_view_chat": bool(is_initiator and task.conversation_id),
        # Document readers never receive the run, tool calls or reasoning.
        "conversation_id": (
            task.conversation_id if is_initiator and task.conversation_id else None
        ),
        "can_manage": can_manage,
    }


async def _visible_document(project_id: UUID, document_id: UUID) -> ProjectDocument:
    document = await ProjectDocument.filter(
        _not_in_trashed_folder(project_id),
        id=document_id,
        project_id=project_id,
        deleted_at__isnull=True,
    ).first()
    return _document_or_404(document)


@router.post(
    "/{project_id}/documents/{document_id}/agent-tasks",
    response_model=Response[ProjectDocumentAgentTaskStartOut],
)
async def create_document_agent_task(
    *,
    project_id: UUID,
    document_id: UUID,
    task_in: ProjectDocumentAgentTaskCreate,
    current_user: User = Depends(deps.PermissionChecker("project:update")),
) -> Any:
    """Start one explicit document-agent run.

    The task row is inserted before the AgentRun submission, so the run always
    has a durable task to attach its result to. The caller creates the task
    exactly once; there is no request-level dedupe.
    """
    from app.api.v1.endpoints.agents import check_agent_access
    from app.collab.store import build_state
    from app.models.colsland import ProjectAgent
    from app.models.user import User as UserModel
    from app.services.agent_submission import submit_chat_run
    from app.services.document_agent import (
        DocumentSnapshotTooLarge,
        blocks_from_json,
        blocks_from_yjs,
        build_snapshot,
        build_task_message,
        resolve_agent_result_blocks,
    )

    access = await check_project_access(project_id, current_user, write=True)
    document = await _visible_document(project_id, document_id)

    link = await ProjectAgent.filter(
        project_id=project_id, agent_id=task_in.agent_id
    ).first()
    if link is None:
        raise BusinessError(
            code=ResponseCode.PROJECT_AGENT_NOT_FOUND,
            msg_key="project_agent_not_found",
            status_code=404,
        )
    agent = await check_agent_access(task_in.agent_id, current_user)
    _require_project_agent_callable(agent)
    if str(agent.team_id) != str(access.project.team_id):
        # A project-scoped link can only name an agent of the same team.
        raise BusinessError(
            code=ResponseCode.PROJECT_AGENT_NOT_AVAILABLE,
            msg_key="project_agent_not_available",
            status_code=400,
        )

    parent_task: ProjectDocumentAgentTask | None = None
    reuse_conversation_id: UUID | None = None
    previous_instruction: str | None = None
    previous_result: str | None = None
    if task_in.parent_task_id is not None:
        from app.models.agent import Conversation, Message

        parent_task = await ProjectDocumentAgentTask.filter(
            id=task_in.parent_task_id,
            document_id=document.id,
            project_id=project_id,
        ).first()
        if parent_task is None:
            raise BusinessError(
                code=ResponseCode.PROJECT_AGENT_TASK_NOT_FOUND,
                msg_key="project_agent_task_not_found",
                status_code=404,
            )
        if str(parent_task.agent_id) != str(task_in.agent_id):
            raise BusinessError(
                code=ResponseCode.VALIDATION_ERROR,
                msg_key="validation_error",
                status_code=400,
                data={"field": "parent_task_id"},
            )
        parent_run = await _task_run(parent_task)
        parent_status = _task_status(parent_task, parent_run)
        if parent_status in {
            "queued",
            "running",
            "waiting_input",
            "waiting_approval",
            "cancelling",
        }:
            raise BusinessError(
                code=ResponseCode.PROJECT_AGENT_TASK_CONFLICT,
                msg_key="project_agent_task_conflict",
                status_code=409,
            )
        if (
            parent_task.initiator_id == current_user.id
            and parent_task.conversation_id is not None
            and await Conversation.filter(
                id=parent_task.conversation_id,
                agent_id=agent.id,
                user_id=current_user.id,
            ).exists()
        ):
            reuse_conversation_id = parent_task.conversation_id
        else:
            previous_instruction = parent_task.instruction
            previous_result = parent_task.result_text
            if (
                previous_result is None
                and parent_run is not None
                and parent_run.canonical_message_id
            ):
                prev_msg = await Message.get_or_none(id=parent_run.canonical_message_id)
                if prev_msg is not None and isinstance(prev_msg.content, str):
                    previous_result = prev_msg.content
            # Walk up the thread so A -> B -> A reuses A's existing conversation
            # in this thread instead of fragmenting into a third one, while still
            # injecting B's public Q/A above and keeping conversations isolated.
            visited_task_ids: set[UUID] = {parent_task.id}
            ancestor_id = parent_task.parent_task_id
            for _ in range(50):
                if ancestor_id is None or ancestor_id in visited_task_ids:
                    break
                visited_task_ids.add(ancestor_id)
                ancestor = await ProjectDocumentAgentTask.filter(
                    id=ancestor_id,
                    document_id=document.id,
                    project_id=project_id,
                    agent_id=agent.id,
                ).first()
                if ancestor is None:
                    break
                if (
                    ancestor.initiator_id == current_user.id
                    and ancestor.conversation_id is not None
                    and await Conversation.filter(
                        id=ancestor.conversation_id,
                        agent_id=agent.id,
                        user_id=current_user.id,
                    ).exists()
                ):
                    reuse_conversation_id = ancestor.conversation_id
                    break
                ancestor_id = ancestor.parent_task_id

    state: bytes | None = None
    update_id: int | None = None
    # The JSON snapshot is a derived cache. Use it only when there is provably
    # no authoritative state at all: no hot update rows, no checkpoint and no
    # archived segment. Anything else must be rebuilt from the Yjs log.
    bootstrapped = await _document_has_authoritative_state(document.id)
    if bootstrapped:
        state, update_id = await build_state(document.id)
        if update_id is None:
            # An authoritative document with no replayable update id is not an
            # empty document; refuse instead of freezing stale JSON content.
            raise BusinessError(
                code=ResponseCode.PROJECT_DOCUMENT_NOT_READY,
                msg_key="project_document_not_ready",
                status_code=409,
                data={"retry_after_ms": 500},
            )
    source_blocks = (
        blocks_from_yjs(state, include_agent_tasks=True)
        if state is not None
        else blocks_from_json(document.content, include_agent_tasks=True)
    )
    source_blocks = await resolve_agent_result_blocks(
        source_blocks, document_id=document.id, project_id=project_id
    )
    from app.services.document_agent_assets import freeze_snapshot_media_blocks

    source_blocks = await freeze_snapshot_media_blocks(
        source_blocks, project_id=project_id
    )
    try:
        blocks, snapshot_hash = build_snapshot(
            title=document.title or "",
            content=document.content,
            state=state,
            update_id=update_id,
            blocks=source_blocks,
        )
    except DocumentSnapshotTooLarge as exc:
        # Never send a truncated snapshot: the model would treat a partial
        # document as the complete input.
        raise BusinessError(
            code=ResponseCode.PROJECT_AGENT_SNAPSHOT_TOO_LARGE,
            msg_key="project_agent_snapshot_too_large",
            status_code=413,
            data={
                "size_bytes": exc.size,
                "max_bytes": exc.max_bytes,
                "blocks": exc.blocks,
            },
        ) from exc
    result_block_id = (task_in.result_block_id or task_in.block_id or "").strip()
    instruction = task_in.instruction.strip()
    if not instruction:
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="validation_error",
            data={"field": "instruction"},
        )

    task = await ProjectDocumentAgentTask.create(
        document_id=document.id,
        project_id=project_id,
        team_id=access.project.team_id,
        operation_id=uuid4(),
        mention_id=task_in.mention_id,
        block_id=result_block_id,
        anchor_block_id=task_in.anchor_block_id,
        parent_task_id=parent_task.id if parent_task is not None else None,
        agent_id=task_in.agent_id,
        initiator_id=current_user.id,
        instruction=instruction,
        state="queued",
        snapshot_title=document.title or "",
        snapshot_update_id=update_id,
        snapshot_hash=snapshot_hash,
        snapshot_blocks=blocks,
    )
    message = build_task_message(
        instruction=instruction,
        title=document.title or "",
        blocks=blocks,
        anchor_block_id=task.anchor_block_id,
        block_id=task.block_id,
        is_follow_up=parent_task is not None,
        snapshot_changed=(
            parent_task is None or snapshot_hash != parent_task.snapshot_hash
        ),
        previous_instruction=previous_instruction,
        previous_result=previous_result,
    )
    from app.schemas.agent import ChatRequest

    initiator = await UserModel.get_or_none(id=current_user.id)
    if initiator is None or not initiator.is_active:
        await ProjectDocumentAgentTask.filter(id=task.id).update(
            state="failed", error_code="initiator_unavailable"
        )
        raise BusinessError(
            code=ResponseCode.INACTIVE_USER, msg_key="inactive_user", status_code=401
        )

    try:
        submission = await submit_chat_run(
            task_in.agent_id,
            ChatRequest(message=message),
            initiator,
            conversation_id=reuse_conversation_id,
            defer_dispatch=True,
            document_task_id=task.id,
        )
    except Exception as exc:
        from app.models.agent_run import AgentRunStatus
        from app.services.agent_run_store import transition_run_if_status

        linked = await ProjectDocumentAgentTask.get_or_none(id=task.id)
        if linked is not None and linked.run_id is not None:
            linked_run = await _task_run(linked)
            if linked_run is not None:
                await transition_run_if_status(
                    linked_run,
                    AgentRunStatus.QUEUED,
                    AgentRunStatus.FAILED,
                    error_code="submission_failed",
                    error_message=str(exc),
                )
        await ProjectDocumentAgentTask.filter(id=task.id).update(
            state="failed", error_code="submission_failed"
        )
        logger.exception("Document agent task %s submission failed: %s", task.id, exc)
        raise

    # ``submit_chat_run`` already linked the run while it held the submission
    # path. Re-read the row: a cancellation may have won in between, in which
    # case the queued run must be stopped instead of dispatched.
    current = await ProjectDocumentAgentTask.get_or_none(id=task.id)
    if current is None or current.state == "cancelled":
        from app.services.agent_run_store import stop_queued_run

        await stop_queued_run(submission.run_id)
        if current is not None:
            task.state = "cancelled"
        return success(
            data=ProjectDocumentAgentTaskStartOut(
                task_id=task.id,
                status="cancelled",
                conversation_id=None,
                result_block_id=task.block_id,
            )
        )
    task.conversation_id = current.conversation_id or submission.conversation_id
    task.run_id = current.run_id or submission.run_id
    task.state = current.state

    try:
        await submission.dispatch()
    except Exception:
        # ``apply_async`` can raise after the broker accepted the message
        # (lost response / timeout). The run may therefore already be queued
        # or running, so a QUEUED -> FAILED transition here could either lose
        # a successful submission or race a worker that is already executing.
        # Keep the run QUEUED and let the periodic sweeper re-publish it; the
        # worker claims queued runs atomically and a duplicate delivery for a
        # RUNNING run returns without touching it. Task state stays
        # ``submitted`` so the sweeper still selects it.
        logger.warning(
            "Document agent task %s dispatch uncertain; leaving run %s QUEUED "
            "for sweeper recovery",
            task.id,
            submission.run_id,
            exc_info=True,
        )

    run = await _task_run(task)
    return success(
        data=ProjectDocumentAgentTaskStartOut(
            task_id=task.id,
            status=_task_status(task, run),
            conversation_id=submission.conversation_id,
            result_block_id=task.block_id,
        )
    )


@router.get(
    "/{project_id}/documents/{document_id}/agent-tasks",
    response_model=Response[list[ProjectDocumentAgentTaskOut]],
)
async def list_document_agent_tasks(
    project_id: UUID,
    document_id: UUID,
    current_user: User = Depends(deps.PermissionChecker("project:read")),
) -> Any:
    """List agent tasks for one document. Non-initiators only receive safe public fields."""
    access = await check_project_access(project_id, current_user)
    await _visible_document(project_id, document_id)
    tasks = (
        await ProjectDocumentAgentTask.filter(
            project_id=project_id, document_id=document_id
        )
        .order_by("-created_at")
        .limit(100)
    )
    from app.services.document_agent_outputs import task_output_artifacts
    from app.services.document_pending_videos import task_pending_videos

    artifacts_by_task = await task_output_artifacts(tasks)
    pending_by_task = await task_pending_videos(tasks)
    items: list[ProjectDocumentAgentTaskOut] = []
    for task in tasks:
        run = await _task_run(task)
        data = await _task_out(
            task=task,
            run=run,
            current_user=current_user,
            effective_role=access.effective_role,
            artifacts=artifacts_by_task.get(task.id, []),
            pending_videos=pending_by_task.get(task.id, []),
        )
        items.append(ProjectDocumentAgentTaskOut.model_validate(data))
    return success(data=items)


@router.get(
    "/{project_id}/documents/{document_id}/agent-tasks/{task_id}",
    response_model=Response[ProjectDocumentAgentTaskOut],
)
async def get_document_agent_task(
    project_id: UUID,
    document_id: UUID,
    task_id: UUID,
    current_user: User = Depends(deps.PermissionChecker("project:read")),
) -> Any:
    """Read the task block state. Document readers only get safe fields."""
    access = await check_project_access(project_id, current_user)
    await _visible_document(project_id, document_id)
    task = await ProjectDocumentAgentTask.filter(
        id=task_id, document_id=document_id, project_id=project_id
    ).first()
    _agent_task_or_404(task)
    assert task is not None
    run = await _task_run(task)
    data = await _task_out(
        task=task,
        run=run,
        current_user=current_user,
        effective_role=access.effective_role,
    )
    return success(data=ProjectDocumentAgentTaskOut.model_validate(data))


@router.post(
    "/{project_id}/documents/{document_id}/agent-tasks/{task_id}/cancel",
    response_model=Response[ProjectDocumentAgentTaskCancelOut],
)
async def cancel_document_agent_task(
    project_id: UUID,
    document_id: UUID,
    task_id: UUID,
    current_user: User = Depends(deps.PermissionChecker("project:read")),
) -> Any:
    """Request cancellation; only the initiator or an editor may do so."""
    from app.models.agent_run import AgentRunStatus
    from app.services.agent_run_store import (
        stop_queued_run,
        stop_waiting_run,
        transition_run_if_status,
    )

    access = await check_project_access(project_id, current_user)
    await _visible_document(project_id, document_id)
    task = await ProjectDocumentAgentTask.filter(
        id=task_id, document_id=document_id, project_id=project_id
    ).first()
    _agent_task_or_404(task)
    assert task is not None
    if (
        task.initiator_id != current_user.id
        and access.effective_role not in PROJECT_EDITOR_ROLES
    ):
        raise BusinessError(
            code=ResponseCode.PROJECT_ACCESS_DENIED,
            msg_key="project_access_denied",
            status_code=403,
        )

    run = await _task_run(task)
    if run is None:
        await ProjectDocumentAgentTask.filter(
            id=task.id, state__in=["queued", "submitted"]
        ).update(state="cancelled")
        return success(
            data=ProjectDocumentAgentTaskCancelOut(task_id=task.id, status="cancelled")
        )

    if run.status == AgentRunStatus.WAITING:
        await stop_waiting_run(run.id)
    elif run.status == AgentRunStatus.QUEUED:
        await stop_queued_run(run.id)
    elif run.status == AgentRunStatus.RUNNING:
        await transition_run_if_status(
            run, AgentRunStatus.RUNNING, AgentRunStatus.STOPPING
        )

    current = await _task_run(task)
    return success(
        data=ProjectDocumentAgentTaskCancelOut(
            task_id=task.id,
            status=_task_status(task, current),
        )
    )
