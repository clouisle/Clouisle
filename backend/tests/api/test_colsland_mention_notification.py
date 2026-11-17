"""Behavior tests for the debounced mention notification endpoint."""

from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from pycrdt import Doc, XmlElement, XmlFragment
from tortoise import Tortoise

from app.api.v1.colsland.endpoints import documents
from app.collab.protocol import YUpdateSource
from app.collab.store import append_update, latest_update_id
from app.core.config import settings
from app.core.timezone import now_utc
from app.models.colsland import (
    Project,
    ProjectDocument,
    ProjectDocumentMentionEvent,
    ProjectMember,
)
from app.models.user import (
    Permission,
    Role,
    Team,
    TeamMember,
    User,
)
from app.schemas.colsland import ProjectDocumentMentionNotificationSignal
from app.schemas.response import BusinessError, ResponseCode


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


async def _grant(user: User, *codes: str) -> None:
    role = await Role.create(name=f"role-{uuid4().hex[:12]}")
    for code in codes:
        permission, _ = await Permission.get_or_create(
            code=code, defaults={"scope": code.split(":")[0]}
        )
        await role.permissions.add(permission)
    await user.roles.add(role)


async def _setup():
    await Tortoise.init(db_url="sqlite://:memory:", modules={"models": ["app.models"]})
    await Tortoise.generate_schemas()
    team = await Team.create(name=f"Team {uuid4().hex}")
    project = await Project.create(team_id=team.id, name="Launch")
    document = await ProjectDocument.create(project_id=project.id, title="Draft")
    actor = await User.create(
        username=f"actor-{uuid4().hex[:8]}",
        email=f"{uuid4().hex[:8]}@example.com",
        hashed_password="x",
    )
    await TeamMember.create(team_id=team.id, user_id=actor.id, role="member")
    await ProjectMember.create(project_id=project.id, user_id=actor.id, role="editor")
    await _grant(actor, "project:update", "project:read")
    recipient = await User.create(
        username=f"recipient-{uuid4().hex[:8]}",
        email=f"{uuid4().hex[:8]}@example.com",
        hashed_password="x",
    )
    await TeamMember.create(team_id=team.id, user_id=recipient.id, role="member")
    await ProjectMember.create(
        project_id=project.id, user_id=recipient.id, role="viewer"
    )
    await _grant(recipient, "project:read")
    actor = (
        await User.filter(id=actor.id).prefetch_related("roles__permissions").first()
    )
    assert actor is not None
    return team, project, document, actor, recipient


async def _seed_mention_state(document, mention_id, recipient_id) -> None:
    doc = Doc()
    root = doc.get("document-store", type=XmlFragment)
    root.children.append(
        XmlElement(
            "mention",
            attributes={
                "mentionId": str(mention_id),
                "userId": str(recipient_id),
                "label": "recipient",
            },
        )
    )
    await append_update(document.id, doc.get_update())


async def _seed_event(
    team,
    project,
    document,
    actor,
    recipient,
    *,
    mention_state: bool = True,
    barrier: bool = True,
    barrier_age_seconds: int = 0,
):
    mention_id = uuid4()
    if mention_state:
        await _seed_mention_state(document, mention_id, recipient.id)
    else:
        # The barrier needs a persisted watermark even when the mention itself
        # is gone (deleted before the leave-block signal).
        plain = Doc()
        plain.get("document-store", type=XmlFragment).children.append(
            XmlElement("paragraph", attributes={"label": "plain"})
        )
        await append_update(document.id, plain.get_update())
    now = now_utc()
    through_update_id = await latest_update_id(document.id)
    event = await ProjectDocumentMentionEvent.create(
        document_id=document.id,
        project_id=project.id,
        team_id=team.id,
        mention_id=mention_id,
        operation_id=uuid4(),
        update_hash="b" * 64,
        actor_id=actor.id,
        recipient_id=recipient.id,
        through_update_id=through_update_id or 1,
        status="pending",
        attempts=0,
        next_attempt_at=now + timedelta(seconds=5),
        barrier_update_id=through_update_id if barrier else None,
        barrier_at=now - timedelta(seconds=barrier_age_seconds) if barrier else None,
    )
    return event


class _TaskStub:
    def __init__(self) -> None:
        self.calls = 0

    def delay(self) -> None:
        self.calls += 1


async def _signal(project, document, event, actor, signal: str):
    return await documents.signal_document_mention_notification(
        project_id=project.id,
        document_id=document.id,
        mention_id=event.mention_id,
        signal_in=ProjectDocumentMentionNotificationSignal(signal=signal),
        current_user=actor,
    )


@pytest.mark.anyio
async def test_activity_extends_the_persisted_deadline():
    team, project, document, actor, recipient = await _setup()
    try:
        event = await _seed_event(team, project, document, actor, recipient)
        before = (await ProjectDocumentMentionEvent.get(id=event.id)).next_attempt_at

        result = await _signal(project, document, event, actor, "activity")

        refreshed = await ProjectDocumentMentionEvent.get(id=event.id)
        assert result["data"].status == "pending"
        assert refreshed.next_attempt_at > before
        assert refreshed.next_attempt_at <= refreshed.created_at + timedelta(
            seconds=settings.COLLAB_MENTION_MAX_WAIT_SECONDS
        )
        assert refreshed.release_requested_at is None
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_late_activity_cannot_postpone_a_released_event():
    team, project, document, actor, recipient = await _setup()
    try:
        event = await _seed_event(team, project, document, actor, recipient)
        await ProjectDocumentMentionEvent.filter(id=event.id).update(
            release_requested_at=now_utc(), next_attempt_at=now_utc()
        )
        released_at = (
            await ProjectDocumentMentionEvent.get(id=event.id)
        ).next_attempt_at

        await _signal(project, document, event, actor, "activity")

        refreshed = await ProjectDocumentMentionEvent.get(id=event.id)
        assert refreshed.next_attempt_at == released_at
        assert refreshed.release_requested_at is not None
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_activity_stops_at_the_maximum_wait_cap():
    team, project, document, actor, recipient = await _setup()
    try:
        event = await _seed_event(team, project, document, actor, recipient)
        await ProjectDocumentMentionEvent.filter(id=event.id).update(
            created_at=now_utc()
            - timedelta(seconds=settings.COLLAB_MENTION_MAX_WAIT_SECONDS - 5),
            next_attempt_at=now_utc().replace(tzinfo=None) + timedelta(seconds=1),
        )
        capped = await ProjectDocumentMentionEvent.get(id=event.id)
        cap = capped.created_at + timedelta(
            seconds=settings.COLLAB_MENTION_MAX_WAIT_SECONDS
        )

        await _signal(project, document, event, actor, "activity")

        refreshed = await ProjectDocumentMentionEvent.get(id=event.id)
        assert (
            -timedelta(seconds=1)
            <= refreshed.next_attempt_at - cap
            <= timedelta(seconds=1)
        )
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_release_requires_a_fresh_durability_barrier():
    team, project, document, actor, recipient = await _setup()
    try:
        event = await _seed_event(
            team, project, document, actor, recipient, barrier=False
        )

        with pytest.raises(BusinessError) as error:
            await _signal(project, document, event, actor, "release")

        assert error.value.code == ResponseCode.PROJECT_MENTION_NOTIFICATION_NOT_DURABLE
        assert error.value.status_code == 409
        assert error.value.data == {
            "reason": "stale_durability_barrier",
            "retry_after_ms": 100,
        }
        assert (
            await ProjectDocumentMentionEvent.get(id=event.id)
        ).release_requested_at is None
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_stale_barrier_is_rejected():
    team, project, document, actor, recipient = await _setup()
    try:
        event = await _seed_event(
            team,
            project,
            document,
            actor,
            recipient,
            barrier_age_seconds=settings.COLLAB_MENTION_BARRIER_TTL_SECONDS + 1,
        )

        with pytest.raises(BusinessError) as error:
            await _signal(project, document, event, actor, "release")

        assert error.value.status_code == 409
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_actor_edit_after_barrier_invalidates_release():
    team, project, document, actor, recipient = await _setup()
    try:
        event = await _seed_event(team, project, document, actor, recipient)
        # A delete-set-only update would not move a state vector; the event
        # ordering check catches any later attributed update instead.
        edit = Doc()
        edit.get("document-store", type=XmlFragment).children.append(
            XmlElement("paragraph", attributes={"label": "later"})
        )
        await append_update(
            document.id,
            edit.get_update(),
            source=YUpdateSource.LOCAL_TRANSACTION,
            author_id=actor.id,
        )

        with pytest.raises(BusinessError) as error:
            await _signal(project, document, event, actor, "release")

        assert error.value.status_code == 409
        assert error.value.data["reason"] == "stale_durability_barrier"
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_release_makes_the_event_due_once_and_enqueues(monkeypatch):
    team, project, document, actor, recipient = await _setup()
    stub = _TaskStub()
    monkeypatch.setattr(
        "app.tasks.document_mentions.deliver_document_mention_notifications_task",
        stub,
    )
    try:
        event = await _seed_event(team, project, document, actor, recipient)

        result = await _signal(project, document, event, actor, "release")
        duplicate = await _signal(project, document, event, actor, "release")

        refreshed = await ProjectDocumentMentionEvent.get(id=event.id)
        assert result["data"].status == "pending"
        assert duplicate["data"].status == "pending"
        assert refreshed.release_requested_at is not None
        assert _as_utc(refreshed.next_attempt_at) <= now_utc()
        assert stub.calls == 1
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_release_cancels_a_mention_deleted_before_delivery(monkeypatch):
    team, project, document, actor, recipient = await _setup()
    stub = _TaskStub()
    monkeypatch.setattr(
        "app.tasks.document_mentions.deliver_document_mention_notifications_task",
        stub,
    )
    try:
        event = await _seed_event(
            team, project, document, actor, recipient, mention_state=False
        )

        result = await _signal(project, document, event, actor, "release")

        refreshed = await ProjectDocumentMentionEvent.get(id=event.id)
        assert result["data"].status == "cancelled"
        assert refreshed.status == "cancelled"
        assert stub.calls == 0
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_claimed_event_is_not_cancelled_by_a_racing_release(monkeypatch):
    team, project, document, actor, recipient = await _setup()
    stub = _TaskStub()
    monkeypatch.setattr(
        "app.tasks.document_mentions.deliver_document_mention_notifications_task",
        stub,
    )
    try:
        event = await _seed_event(
            team, project, document, actor, recipient, mention_state=False
        )
        # The worker already owns the event: it decides the final outcome.
        await ProjectDocumentMentionEvent.filter(id=event.id).update(
            status="processing", lease_expires_at=now_utc() + timedelta(seconds=30)
        )

        result = await _signal(project, document, event, actor, "release")

        refreshed = await ProjectDocumentMentionEvent.get(id=event.id)
        assert result["data"].status == "processing"
        assert refreshed.status == "processing"
        assert stub.calls == 0
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_only_the_mention_author_can_signal():
    team, project, document, actor, recipient = await _setup()
    try:
        event = await _seed_event(team, project, document, actor, recipient)
        other = await User.create(
            username=f"other-{uuid4().hex[:8]}",
            email=f"{uuid4().hex[:8]}@example.com",
            hashed_password="x",
            is_superuser=True,
        )

        with pytest.raises(BusinessError) as error:
            await _signal(project, document, event, other, "activity")

        assert error.value.code == ResponseCode.PROJECT_MENTION_NOTIFICATION_NOT_FOUND
        assert error.value.status_code == 404
    finally:
        await Tortoise.close_connections()
