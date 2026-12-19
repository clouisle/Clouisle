"""Behavior tests for durable Colsland mention notification delivery."""

from datetime import timedelta
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import pytest
import pytest_asyncio
from pycrdt import Doc, XmlElement, XmlFragment, XmlText
from tortoise import Tortoise

from app.collab.store import append_update, build_state
from app.core.timezone import now_utc
from app.models.colsland import (
    Project,
    ProjectDocument,
    ProjectDocumentMentionEvent,
    ProjectMember,
)
from app.models.im import (
    ImConversation,
    ImConversationParticipant,
    ImConversationType,
    ImMessage,
    ImMessageStatus,
    ImMessageType,
)
from app.models.notification import (
    Notification,
    NotificationLevel,
    NotificationScope,
    NotificationSource,
)
from app.models.user import Team, TeamMember, User
from app.services import im_service
from app.services.im_system_bridge import (
    DOCUMENT_MENTION_NOTIFICATION_TYPE,
    sync_legacy_notifications_for_user,
)
from app.tasks import document_mentions as task


@pytest_asyncio.fixture
async def db():
    await Tortoise.init(db_url="sqlite://:memory:", modules={"models": ["app.models"]})
    await Tortoise.generate_schemas()
    try:
        yield
    finally:
        await Tortoise.close_connections()


async def _seed_mention_state(
    document_id,
    mention_id,
    recipient_id,
    *,
    before_text: str = "",
    after_text: str = "",
) -> None:
    """Persist one block whose paragraph directly contains the mention."""
    doc = Doc()
    root = doc.get("document-store", type=XmlFragment)
    block = XmlElement("blockContainer")
    root.children.append(block)
    paragraph = XmlElement("paragraph")
    block.children.append(paragraph)
    if before_text:
        paragraph.children.append(XmlText(before_text))
    paragraph.children.append(
        XmlElement(
            "mention",
            attributes={
                "mentionId": str(mention_id),
                "userId": str(recipient_id),
                "label": "recipient",
            },
        )
    )
    if after_text:
        paragraph.children.append(XmlText(after_text))
    await append_update(document_id, doc.get_update())


async def _seed_event(
    *,
    active: bool = True,
    member: bool = True,
    document_deleted: bool = False,
    mention_id=None,
    operation_id=None,
    seed_mention: bool = True,
    before_text: str = "",
    after_text: str = "",
):
    team = await Team.create(name=f"Team {uuid4()}")
    recipient = await User.create(
        username=f"user-{uuid4()}",
        email=f"{uuid4()}@example.test",
        hashed_password="x",
        is_active=active,
        is_superuser=True,
    )
    await TeamMember.create(team_id=team.id, user_id=recipient.id, role="owner")
    project = await Project.create(team_id=team.id, name="Project")
    if member:
        await ProjectMember.create(
            project_id=project.id, user_id=recipient.id, role="editor"
        )
    document = await ProjectDocument.create(
        project_id=project.id,
        title="Secret roadmap",
        deleted_at=now_utc() if document_deleted else None,
    )
    mention_id = mention_id or uuid4()
    if seed_mention:
        await _seed_mention_state(
            document.id,
            mention_id,
            recipient.id,
            before_text=before_text,
            after_text=after_text,
        )
    event = await ProjectDocumentMentionEvent.create(
        document_id=document.id,
        project_id=project.id,
        team_id=team.id,
        mention_id=mention_id,
        operation_id=operation_id or uuid4(),
        update_hash="a" * 64,
        actor_id=None,
        recipient_id=recipient.id,
        through_update_id=1,
        status=task.EVENT_STATUS_PENDING,
        attempts=0,
        next_attempt_at=now_utc(),
    )
    return team, recipient, project, document, event


@pytest.mark.asyncio
async def test_delivery_creates_one_notification_and_message(db):
    team, recipient, project, document, event = await _seed_event()
    refresh = AsyncMock(return_value=True)

    with patch.object(im_service, "refresh_system_message_side_effects", new=refresh):
        first = await task._deliver_due_mention_events()
        second = await task._deliver_due_mention_events()

    assert first["claimed"] == 1
    assert first["delivered"] == 1
    assert second["claimed"] == 0

    notification = await Notification.get(type=DOCUMENT_MENTION_NOTIFICATION_TYPE)
    assert notification.scope == NotificationScope.USER
    assert notification.source == NotificationSource.BIZ
    assert notification.team_id == team.id
    assert notification.user_id == recipient.id
    assert notification.link_url == (
        f"/colsland/projects/{project.id}/documents/{document.id}"
    )
    assert notification.data["mention_id"] == str(event.mention_id)
    assert notification.data["document_id"] == str(document.id)
    assert "Secret" not in notification.title
    # The recipient is an authorized project member; the card names the actor,
    # document and quoted context so the notification is readable on its own.
    assert "Secret roadmap" in notification.content
    assert "Someone" in notification.content

    client_msg_id = task.mention_message_client_msg_id(event)
    assert len(client_msg_id) <= 64
    messages = await ImMessage.filter(client_msg_id=client_msg_id).all()
    assert len(messages) == 1
    assert "Secret roadmap" in messages[0].content

    conversation = await ImConversation.get(id=messages[0].conversation_id)
    assert conversation.latest_seq == messages[0].seq == 1
    assert conversation.last_message_content == im_service._strip_markdown_summary(
        messages[0].content, 200
    )
    assert await ImConversationParticipant.filter(
        conversation_id=conversation.id, user_id=recipient.id
    ).exists()

    delivered = await ProjectDocumentMentionEvent.get(id=event.id)
    assert delivered.status == task.EVENT_STATUS_DELIVERED
    assert delivered.delivered_at is not None
    assert delivered.notification_id == notification.id
    assert delivered.lease_expires_at is None
    assert refresh.await_count == 1


@pytest.mark.asyncio
async def test_delivery_names_the_actor_and_quotes_the_mention_context(db):
    team, _recipient, _project, _document, event = await _seed_event(
        before_text="请 ", after_text=" 看一下这段设计"
    )
    actor = await User.create(
        username=f"actor-{uuid4()}",
        email=f"{uuid4()}@example.test",
        hashed_password="x",
    )
    await ProjectDocumentMentionEvent.filter(id=event.id).update(actor_id=actor.id)
    refresh = AsyncMock(return_value=True)

    with patch.object(im_service, "refresh_system_message_side_effects", new=refresh):
        result = await task._deliver_due_mention_events()

    assert result["delivered"] == 1
    notification = await Notification.get(type=DOCUMENT_MENTION_NOTIFICATION_TYPE)
    assert actor.username in notification.content
    assert "Secret roadmap" in notification.content
    assert "请 @recipient 看一下这段设计" in notification.content
    assert notification.data["actor_id"] == str(actor.id)
    assert notification.data["actor_username"] == actor.username
    assert notification.data["team_id"] == str(team.id)
    assert notification.data["team_name"] == team.name
    assert notification.data["project_name"] == "Project"
    assert notification.data["document_title"] == "Secret roadmap"
    assert notification.data["excerpt"] == "请 @recipient 看一下这段设计"
    message = await ImMessage.get(
        client_msg_id=task.mention_message_client_msg_id(event)
    )
    assert actor.username in message.content
    assert "请 @recipient 看一下这段设计" in message.content


@pytest.mark.asyncio
async def test_revoked_project_member_is_cancelled_without_a_message(db):
    _team, _recipient, project, _document, event = await _seed_event()
    await ProjectMember.filter(project_id=project.id).delete()

    refresh = AsyncMock(return_value=True)
    with patch.object(im_service, "refresh_system_message_side_effects", new=refresh):
        result = await task._deliver_due_mention_events()

    assert result["cancelled"] == 1
    assert (
        await Notification.filter(type=DOCUMENT_MENTION_NOTIFICATION_TYPE).count() == 0
    )
    assert await ImMessage.all().count() == 0
    cancelled = await ProjectDocumentMentionEvent.get(id=event.id)
    assert cancelled.status == task.EVENT_STATUS_CANCELLED
    assert cancelled.notification_id is None
    refresh.assert_not_awaited()


@pytest.mark.asyncio
async def test_trashed_document_and_inactive_recipient_are_cancelled(db):
    _team, _recipient, _project, _document, trashed_event = await _seed_event(
        document_deleted=True
    )
    _team2, recipient2, _project2, _document2, inactive_event = await _seed_event()
    await User.filter(id=recipient2.id).update(is_active=False)

    with patch.object(
        im_service,
        "refresh_system_message_side_effects",
        new=AsyncMock(return_value=True),
    ):
        result = await task._deliver_due_mention_events()

    assert result["cancelled"] == 2
    assert await Notification.all().count() == 0
    assert await ImMessage.all().count() == 0
    assert (
        await ProjectDocumentMentionEvent.get(id=trashed_event.id)
    ).status == task.EVENT_STATUS_CANCELLED
    assert (
        await ProjectDocumentMentionEvent.get(id=inactive_event.id)
    ).status == task.EVENT_STATUS_CANCELLED


@pytest.mark.asyncio
async def test_concurrent_events_share_conversation_with_unique_increasing_seq(db):
    team, recipient, project, document, _first_event = await _seed_event()
    (
        _other_team,
        _other_recipient,
        _other_project,
        _other_document,
        second_event,
    ) = await _seed_event(mention_id=uuid4(), operation_id=uuid4())
    # Put both events on the same recipient and document.
    await ProjectDocumentMentionEvent.filter(id=second_event.id).update(
        recipient_id=recipient.id,
        team_id=team.id,
        document_id=document.id,
        project_id=project.id,
    )
    # The moved event's mention node must exist in the target document.
    await _seed_mention_state(document.id, second_event.mention_id, recipient.id)

    with patch.object(
        im_service,
        "refresh_system_message_side_effects",
        new=AsyncMock(return_value=True),
    ):
        result = await task._deliver_due_mention_events()

    assert result["delivered"] == 2
    messages = await ImMessage.all().order_by("seq")
    assert [message.seq for message in messages] == [1, 2]
    conversation = await ImConversation.get(
        type=ImConversationType.SYSTEM, user1_id=recipient.id
    )
    assert conversation.latest_seq == 2
    assert len({message.seq for message in messages}) == 2


@pytest.mark.asyncio
async def test_recovery_after_commit_reuses_rows_and_repairs_side_effects(db):
    team, recipient, project, document, event = await _seed_event()

    conversation = await im_service.get_or_create_system_conversation(
        recipient.id
    )
    client_msg_id = task.mention_message_client_msg_id(event)
    message = await ImMessage.create(
        conversation_id=conversation.id,
        sender_id=None,
        client_msg_id=client_msg_id,
        seq=1,
        msg_type=ImMessageType.SYSTEM_NOTICE,
        content="already persisted",
        status=ImMessageStatus.NORMAL,
    )
    await ImConversation.filter(id=conversation.id).update(latest_seq=1)
    notification = await Notification.create(
        id=task.mention_notification_id(event),
        scope=NotificationScope.USER,
        team_id=team.id,
        user_id=recipient.id,
        type=DOCUMENT_MENTION_NOTIFICATION_TYPE,
        source=NotificationSource.BIZ,
        title="New document mention",
        content="You were mentioned in a document.",
        level=NotificationLevel.MEDIUM,
        data=task._notification_data(event),
        link_url=task._document_link(project.id, document.id),
    )
    # Simulate a worker that committed and then died before the refresh/ack.
    await ProjectDocumentMentionEvent.filter(id=event.id).update(
        status=task.EVENT_STATUS_PROCESSING,
        notification_id=notification.id,
        attempts=1,
        lease_expires_at=now_utc() - timedelta(seconds=1),
    )

    refresh = AsyncMock(return_value=True)
    with patch.object(im_service, "refresh_system_message_side_effects", new=refresh):
        result = await task._deliver_due_mention_events()

    assert result["delivered"] == 1
    assert (
        await Notification.filter(type=DOCUMENT_MENTION_NOTIFICATION_TYPE).count() == 1
    )
    assert await ImMessage.filter(client_msg_id=client_msg_id).count() == 1
    assert await ImMessage.all().count() == 1
    recovered = await ProjectDocumentMentionEvent.get(id=event.id)
    assert recovered.status == task.EVENT_STATUS_DELIVERED
    assert recovered.delivered_at is not None
    refresh.assert_awaited_once()
    assert refresh.await_args.args[1].id == message.id


@pytest.mark.asyncio
async def test_stale_attempt_cannot_resurrect_a_delivered_event(db):
    _team, _recipient, _project, _document, event = await _seed_event()
    await ProjectDocumentMentionEvent.filter(id=event.id).update(
        status=task.EVENT_STATUS_DELIVERED,
        attempts=2,
        notification_id=task.mention_notification_id(event),
        delivered_at=now_utc(),
        lease_expires_at=None,
    )

    # A paused attempt whose lease was reclaimed can fail or lose access after
    # another worker delivered the same event. Its late writes must not regress
    # the terminal row, which would re-open delivery and lose the outcome.
    await task._reschedule_event(event.id)
    await task._cancel_event(event.id, "recipient_ineligible")

    current = await ProjectDocumentMentionEvent.get(id=event.id)
    assert current.status == task.EVENT_STATUS_DELIVERED
    assert current.attempts == 2
    assert current.notification_id is not None
    assert current.delivered_at is not None

    await ProjectDocumentMentionEvent.filter(id=event.id).update(
        status=task.EVENT_STATUS_FAILED
    )
    await task._reschedule_event(event.id)
    assert (
        await ProjectDocumentMentionEvent.get(id=event.id)
    ).status == task.EVENT_STATUS_FAILED
    assert await task._deliver_due_mention_events() == {
        "claimed": 0,
        "delivered": 0,
        "cancelled": 0,
        "retried": 0,
        "failed": 0,
        "skipped": 0,
    }


@pytest.mark.asyncio
async def test_refresh_failure_retries_committed_message_after_lease_expires(db):
    team, recipient, _project, _document, event = await _seed_event()
    refresh = AsyncMock(side_effect=[False, True])
    with patch.object(im_service, "refresh_system_message_side_effects", new=refresh):
        first = await task._deliver_due_mention_events()
        pending = await ProjectDocumentMentionEvent.get(id=event.id)
        message = await ImMessage.get(
            client_msg_id=task.mention_message_client_msg_id(event)
        )
        assert first["retried"] == 1
        assert pending.status == task.EVENT_STATUS_DISPATCHING
        assert pending.notification_id is not None
        assert (await task._deliver_due_mention_events())["claimed"] == 0

        await ProjectDocumentMentionEvent.filter(id=event.id).update(
            lease_expires_at=now_utc() - timedelta(seconds=1)
        )
        second = await task._deliver_due_mention_events()

    recovered = await ProjectDocumentMentionEvent.get(id=event.id)
    assert second["delivered"] == 1
    assert recovered.status == task.EVENT_STATUS_DELIVERED
    assert await Notification.filter(id=pending.notification_id).count() == 1
    assert await ImMessage.filter(conversation_id=message.conversation_id).count() == 1
    conversation = await ImConversation.get(
        type=ImConversationType.SYSTEM, user1_id=recipient.id
    )
    assert conversation.latest_seq == message.seq
    assert refresh.await_count == 2
    assert refresh.await_args.args[1].id == message.id


@pytest.mark.asyncio
async def test_redis_failure_keeps_committed_mention_retryable(db):
    _team, _recipient, _project, _document, event = await _seed_event()
    with patch.object(
        im_service.im_redis,
        "get_redis",
        new=AsyncMock(side_effect=ConnectionError("down")),
    ):
        first = await task._deliver_due_mention_events()

    pending = await ProjectDocumentMentionEvent.get(id=event.id)
    assert first["retried"] == 1
    assert pending.status == task.EVENT_STATUS_DISPATCHING
    assert pending.notification_id is not None
    assert (
        await ImMessage.filter(
            client_msg_id=task.mention_message_client_msg_id(event)
        ).count()
        == 1
    )


@pytest.mark.asyncio
async def test_legacy_backfill_skips_mention_notifications(db):
    team, recipient, _project, _document, _event = await _seed_event()
    await im_service.get_or_create_system_conversation(recipient.id)

    ordinary = await Notification.create(
        scope=NotificationScope.USER,
        team_id=team.id,
        user_id=recipient.id,
        type="notice",
        source=NotificationSource.USER,
        title="Ordinary",
        content="Ordinary notification",
        level=NotificationLevel.LOW,
    )
    await Notification.create(
        scope=NotificationScope.USER,
        team_id=team.id,
        user_id=recipient.id,
        type=DOCUMENT_MENTION_NOTIFICATION_TYPE,
        source=NotificationSource.BIZ,
        title="New document mention",
        content="You were mentioned in a document.",
        level=NotificationLevel.MEDIUM,
    )

    # Redis is optional for this path; locks degrade open and the seq counter
    # bump is best effort.
    with patch(
        "app.services.im_redis.get_redis",
        new=AsyncMock(side_effect=RuntimeError("redis unavailable")),
    ):
        await sync_legacy_notifications_for_user(recipient.id)

    messages = await ImMessage.all()
    assert len(messages) == 1
    assert messages[0].client_msg_id == f"legacy-notif-{ordinary.id}"


@pytest.mark.asyncio
async def test_mention_missing_from_latest_state_is_cancelled(db):
    _team, _recipient, _project, _document, event = await _seed_event(
        seed_mention=False
    )
    refresh = AsyncMock(return_value=True)

    with patch.object(im_service, "refresh_system_message_side_effects", new=refresh):
        result = await task._deliver_due_mention_events()

    assert result["cancelled"] == 1
    assert (
        await Notification.filter(type=DOCUMENT_MENTION_NOTIFICATION_TYPE).count() == 0
    )
    assert await ImMessage.all().count() == 0
    cancelled = await ProjectDocumentMentionEvent.get(id=event.id)
    assert cancelled.status == task.EVENT_STATUS_CANCELLED
    assert cancelled.notification_id is None
    refresh.assert_not_awaited()


@pytest.mark.asyncio
async def test_delivery_refreshes_excerpt_from_latest_persisted_block(db):
    _team, _recipient, _project, document, event = await _seed_event(before_text="old ")
    latest, _last_update_id = await build_state(document.id)
    edited = Doc()
    edited.apply_update(latest)
    paragraph = edited.get("document-store", type=XmlFragment).children[0].children[0]
    before = edited.get_state()
    paragraph.children[0].insert(0, "NEW ")
    await append_update(document.id, edited.get_update(before))

    with patch.object(
        im_service,
        "refresh_system_message_side_effects",
        new=AsyncMock(return_value=True),
    ):
        result = await task._deliver_due_mention_events()

    assert result["delivered"] == 1
    notification = await Notification.get(type=DOCUMENT_MENTION_NOTIFICATION_TYPE)
    assert "NEW old @recipient" in notification.content
    assert notification.data["excerpt"] == "NEW old @recipient"
    delivered = await ProjectDocumentMentionEvent.get(id=event.id)
    assert delivered.excerpt == "NEW old @recipient"


@pytest.mark.asyncio
async def test_cancel_does_not_overwrite_a_committed_dispatch(db):
    _team, _recipient, _project, _document, event = await _seed_event(
        seed_mention=False
    )
    notification_id = uuid4()
    await ProjectDocumentMentionEvent.filter(id=event.id).update(
        status=task.EVENT_STATUS_DISPATCHING,
        notification_id=notification_id,
        attempts=1,
        lease_expires_at=now_utc() - timedelta(seconds=1),
    )

    await task._cancel_event(event.id, "mention_removed")

    current = await ProjectDocumentMentionEvent.get(id=event.id)
    assert current.status == task.EVENT_STATUS_DISPATCHING
    assert current.notification_id == notification_id


def test_task_wrapper_runs_on_worker_loop():
    loop = AsyncMock()
    loop.run_until_complete = lambda coro: (
        coro.close(),
        {"claimed": 0},
    )[1]
    with patch.object(task, "_get_event_loop", return_value=loop):
        assert task.deliver_document_mention_notifications_task() == {"claimed": 0}
