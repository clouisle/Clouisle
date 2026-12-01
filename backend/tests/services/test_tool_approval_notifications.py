"""Tool approvals are delivered as messages, not collected in an inbox page.

The tests pin the three properties that make the message surface trustworthy:
the set of notified users equals the set the approval list shows the request
to, a request stops being actionable once it is decided, expired or cancelled,
and its message survives with the outcome recorded on it.
"""

from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from tortoise import Tortoise

from app.models.notification import (
    AutoNotificationType,
    Notification,
    NotificationLevel,
)
from app.models.tool import CustomToolType, Tool, ToolType
from app.models.tool_approval import (
    ApprovalGateKind,
    ApprovalRequestStatus,
    ExecutionRunKind,
    ToolApprovalRequest,
    ToolExecution,
    ToolExecutionStatus,
)
from app.models.user import Team, TeamMember, User
from app.schemas.tool_approval import ExecutionEntrypoint
from app.services import tool_approval_notifications as notify


@asynccontextmanager
async def _database():
    await Tortoise.init(db_url="sqlite://:memory:", modules={"models": ["app.models"]})
    try:
        await Tortoise.generate_schemas()
        yield
    finally:
        await Tortoise.close_connections()


async def _user(label: str, *, is_active: bool = True, locale: str = "en") -> User:
    return await User.create(
        id=uuid4(),
        username=f"{label}_{uuid4().hex[:8]}",
        email=f"{label}_{uuid4().hex[:8]}@notify.test",
        hashed_password="x",
        is_active=is_active,
        locale=locale,
    )


async def _team(team_id, owner: User) -> Team:
    team = await Team.create(id=team_id, name=f"t_{uuid4().hex[:8]}")
    await TeamMember.create(id=uuid4(), team_id=team.id, user_id=owner.id, role="owner")
    return team


async def _execution(
    *,
    team_id,
    actor: User,
    run_kind: ExecutionRunKind = ExecutionRunKind.WORKFLOW,
    run_id=None,
) -> ToolExecution:
    tool = await Tool.create(
        id=uuid4(),
        team_id=team_id,
        name=f"tool_{uuid4().hex[:8]}",
        display_name="Approval tool",
        description="notify test",
        type=ToolType.CUSTOM,
        custom_type=CustomToolType.HTTP,
        approval_policy={"default_decision": "require_approval"},
    )
    return await ToolExecution.create(
        id=uuid4(),
        actor_user_id=actor.id,
        effective_user_id=actor.id,
        team_id=team_id,
        tool_id=tool.id,
        tool_definition_version=1,
        operation="run",
        entrypoint=ExecutionEntrypoint.WORKFLOW,
        run_kind=run_kind,
        run_id=run_id,
        parameters_cipher="x",
        parameters_digest="d" * 64,
        policy_snapshot={},
        policy_hash="h" * 64,
        binding_hash="b" * 64,
        status=ToolExecutionStatus.AWAITING_APPROVAL,
        expires_at=datetime.now(timezone.utc) + timedelta(hours=1),
    )


async def _request(
    execution: ToolExecution,
    *,
    gate_kind: ApprovalGateKind = ApprovalGateKind.CALLER,
    approver_user_ids: list[str] | None = None,
) -> ToolApprovalRequest:
    return await ToolApprovalRequest.create(
        id=uuid4(),
        execution_id=execution.id,
        stage_index=0,
        stage_key=f"gate-{uuid4().hex[:6]}",
        gate_kind=gate_kind,
        approver_user_ids=approver_user_ids or [],
        approver_roles=[],
        masked_display={"tool_name": "get_current_time", "operation": "run"},
        status=ApprovalRequestStatus.PENDING,
        expires_at=execution.expires_at,
    )


async def _notifications(user_id):
    return await Notification.filter(
        type=AutoNotificationType.TOOL_APPROVAL_PENDING.value, user_id=user_id
    ).all()


@pytest.mark.asyncio
async def test_workflow_caller_gate_notifies_initiator_and_team_admins():
    async with _database():
        team_id = uuid4()
        initiator = await _user("initiator")
        admin = await _user("admin")
        member = await _user("member")
        await _team(team_id, initiator)
        await TeamMember.create(
            id=uuid4(), team_id=team_id, user_id=admin.id, role="admin"
        )
        await TeamMember.create(
            id=uuid4(), team_id=team_id, user_id=member.id, role="member"
        )
        execution = await _execution(team_id=team_id, actor=initiator)
        request = await _request(execution)

        await notify.notify_pending_approval(execution, request)

        assert len(await _notifications(initiator.id)) == 1
        assert len(await _notifications(admin.id)) == 1
        # A plain member is not part of the audience, so nothing is delivered —
        # the message surface must not widen who may decide.
        assert await _notifications(member.id) == []


@pytest.mark.asyncio
async def test_agent_caller_gate_notifies_only_the_actor():
    async with _database():
        team_id = uuid4()
        actor = await _user("actor")
        admin = await _user("admin")
        await _team(team_id, admin)
        await TeamMember.create(
            id=uuid4(), team_id=team_id, user_id=actor.id, role="member"
        )
        execution = await _execution(
            team_id=team_id, actor=actor, run_kind=ExecutionRunKind.AGENT
        )
        request = await _request(execution)

        await notify.notify_pending_approval(execution, request)

        assert len(await _notifications(actor.id)) == 1
        # The team-admin fallback exists for unattended workflow runs only.
        assert await _notifications(admin.id) == []


@pytest.mark.asyncio
async def test_pinned_user_gate_is_not_delivered_because_it_cannot_be_decided():
    """A non-caller gate has no message audience.

    ``_request_audience_matches`` refuses every non-``caller`` gate, so its
    pinned users cannot decide either. Notifying them would render an
    actionable-looking card that always fails.
    """
    async with _database():
        team_id = uuid4()
        owner = await _user("owner")
        chosen = await _user("chosen")
        await _team(team_id, owner)
        await TeamMember.create(
            id=uuid4(), team_id=team_id, user_id=chosen.id, role="member"
        )
        execution = await _execution(team_id=team_id, actor=owner)
        request = await _request(
            execution,
            gate_kind=ApprovalGateKind.USER,
            approver_user_ids=[str(chosen.id)],
        )

        await notify.notify_pending_approval(execution, request)

        assert await notify.resolve_approval_recipient_ids(execution, request) == []
        assert await _notifications(chosen.id) == []
        assert await _notifications(owner.id) == []


@pytest.mark.asyncio
async def test_inactive_recipient_is_not_delivered_but_others_are():
    async with _database():
        team_id = uuid4()
        initiator = await _user("initiator", is_active=False)
        admin = await _user("admin")
        await _team(team_id, admin)
        await TeamMember.create(
            id=uuid4(), team_id=team_id, user_id=initiator.id, role="member"
        )
        execution = await _execution(team_id=team_id, actor=initiator)
        request = await _request(execution)

        await notify.notify_pending_approval(execution, request)

        assert await _notifications(initiator.id) == []
        assert len(await _notifications(admin.id)) == 1


@pytest.mark.asyncio
async def test_notification_carries_execution_and_request_coordinates():
    async with _database():
        team_id = uuid4()
        initiator = await _user("initiator")
        await _team(team_id, initiator)
        execution = await _execution(team_id=team_id, actor=initiator)
        request = await _request(execution)

        await notify.notify_pending_approval(execution, request)

        row = (await _notifications(initiator.id))[0]
        assert row.level is NotificationLevel.HIGH
        assert row.data[notify.EXECUTION_ID_KEY] == str(execution.id)
        assert row.data[notify.REQUEST_ID_KEY] == str(request.id)
        assert row.data["tool_name"] == "get_current_time"
        # The card decides the execution, so the row needs no page of its own.
        assert row.link_url is None or row.link_url.startswith("/run/")


@pytest.mark.asyncio
async def test_notified_recipients_match_the_approval_list_audience():
    """Every recipient sees the request, and nobody else is notified.

    Notifier and list used to be computed separately (that split is what the
    inbox page drifted into), so this pins the two together for both kinds of
    gate.
    """
    from app.services import tool_approvals

    async with _database():
        team_id = uuid4()
        initiator = await _user("initiator")
        admin = await _user("admin")
        member = await _user("member")
        pin = await _user("pin")
        outsider = await _user("outsider")
        await _team(team_id, initiator)
        for user, role in ((admin, "admin"), (member, "member"), (pin, "member")):
            await TeamMember.create(
                id=uuid4(), team_id=team_id, user_id=user.id, role=role
            )

        for gate, approvers in (
            (ApprovalGateKind.CALLER, []),
            (ApprovalGateKind.USER, [str(pin.id)]),
        ):
            # Each gate starts from a clean message surface so one iteration's
            # notifications cannot be attributed to the next.
            await Notification.filter(
                type=AutoNotificationType.TOOL_APPROVAL_PENDING.value
            ).delete()
            execution = await _execution(team_id=team_id, actor=initiator)
            request = await _request(
                execution, gate_kind=gate, approver_user_ids=approvers
            )
            await notify.notify_pending_approval(execution, request)

            notified = {
                user
                for user in (initiator, admin, member, pin, outsider)
                if await _notifications(user.id)
            }
            visible = set()
            for user in (initiator, admin, member, pin, outsider):
                rows, _total = await tool_approvals.list_pending_approvals_for_user(
                    user
                )
                if any(row.id == request.id for row in rows):
                    visible.add(user)

            assert notified == visible, gate


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "vote, expected", [("approve", "approved"), ("reject", "rejected")]
)
async def test_message_page_reads_current_outcome_without_rewriting_history(
    vote, expected
):
    from app.api.v1.endpoints import im
    from app.models.im import (
        ImConversation,
        ImConversationType,
        ImMessage,
        ImMessageType,
    )
    from app.schemas.tool_approval import ApprovalVote
    from app.services import tool_approvals

    async with _database():
        team_id = uuid4()
        actor = await _user("actor")
        admin = await _user("admin")
        await _team(team_id, actor)
        await TeamMember.create(
            id=uuid4(), team_id=team_id, user_id=admin.id, role="admin"
        )
        execution = await _execution(team_id=team_id, actor=actor)
        execution.binding_hash = tool_approvals.binding_hash_for_execution(execution)
        await execution.save(update_fields=["binding_hash"])
        request = await _request(execution)
        await notify.notify_pending_approval(execution, request)
        [notification] = await _notifications(actor.id)
        conversation, _ = await ImConversation.get_or_create(
            team_id=team_id, type=ImConversationType.SYSTEM, user1_id=actor.id
        )
        earlier = await ImMessage.create(
            conversation_id=conversation.id,
            seq=10,
            msg_type=ImMessageType.CARD,
            content="Approval request",
            payload={"type": notification.type, "data": notification.data},
        )
        await ImMessage.create(
            conversation_id=conversation.id,
            seq=11,
            msg_type=ImMessageType.TEXT,
            content="Later",
        )

        async def page(**cursor):
            return (
                await im.get_messages(
                    conversation.id,
                    current_user=actor,
                    limit=1,
                    before_seq=cursor.get("before_seq"),
                    after_seq=None,
                    around_seq=None,
                )
            )["data"]

        [pending] = (await page(before_seq=11)).messages
        assert "resolution" not in pending.payload["data"]
        assert pending.payload["data"]["approval_preview"] == {
            "operation": "run",
            "parameters": {},
            "account_label": None,
        }
        await tool_approvals.decide_approval(
            request.id, admin, decision=ApprovalVote(vote), idempotency_key=str(uuid4())
        )
        assert (await page()).messages[0].content == "Later"
        [decided] = (await page(before_seq=11)).messages
        assert decided.id == str(earlier.id)
        resolution = decided.payload["data"]["resolution"]
        assert resolution["status"] == expected
        assert resolution["decided_by_name"] == admin.username
        assert "resolution" not in (await ImMessage.get(id=earlier.id)).payload["data"]
        assert "resolution" not in (await Notification.get(id=notification.id)).data

        # A stale copy addressed to a viewer outside the audience is not actionable.
        outsider = await _user("outsider")
        [hidden] = await notify.approval_data_for_page(
            [{**notification.data, "resolution": resolution}], outsider
        )
        assert "resolution" not in hidden
        assert notify.EXECUTION_ID_KEY not in hidden
        assert notify.PREVIEW_KEY not in hidden

        # Another recipient can get the original delivery payload after the vote.
        [late] = await notify.approval_data_for_page([notification.data], admin)
        assert late["resolution"] == resolution
        assert notify.PREVIEW_KEY not in late


@pytest.mark.asyncio
async def test_one_failing_recipient_does_not_silence_the_others(monkeypatch):
    """A delivery failure for one approver must not skip the rest.

    ``send_to_user`` can fail after the row was created (audit, external
    channels). Propagating that out of the loop used to leave later approvers
    with no message at all while the run stayed parked.
    """
    from app.services.auto_notification import AutoNotificationService

    async with _database():
        team_id = uuid4()
        initiator = await _user("initiator")
        admin = await _user("admin")
        await _team(team_id, initiator)
        await TeamMember.create(
            id=uuid4(), team_id=team_id, user_id=admin.id, role="admin"
        )
        execution = await _execution(team_id=team_id, actor=initiator)
        request = await _request(execution)

        original = AutoNotificationService.send_to_user
        calls: list[str] = []

        async def flaky(**kwargs):
            calls.append(str(kwargs["user_id"]))
            if len(calls) == 1:
                raise RuntimeError("audit exploded")
            return await original(**kwargs)

        monkeypatch.setattr(AutoNotificationService, "send_to_user", flaky)

        await notify.notify_pending_approval(execution, request)

        # Both approvers were attempted, and the second one really was told.
        assert len(calls) == 2
        assert len(await _notifications(admin.id)) == 1


@pytest.mark.asyncio
async def test_agent_approval_link_opens_owning_conversation(monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, Mock

    from app.models.agent_run import AgentRun

    run_id, agent_id, conversation_id = uuid4(), uuid4(), uuid4()
    query = Mock()
    query.only.return_value.first = AsyncMock(
        return_value=SimpleNamespace(agent_id=agent_id, conversation_id=conversation_id)
    )
    filter_runs = Mock(return_value=query)
    monkeypatch.setattr(AgentRun, "filter", filter_runs)
    assert (
        await notify._run_link(
            SimpleNamespace(run_id=run_id, run_kind=ExecutionRunKind.AGENT)
        )
        == f"/run/{agent_id}?type=agent&conversation={conversation_id}"
    )
    filter_runs.assert_called_once_with(id=run_id)
    query.only.assert_called_once_with("agent_id", "conversation_id")


@pytest.mark.asyncio
async def test_actor_who_left_the_team_keeps_the_details_they_can_act_on():
    """A caller gate stays decidable for its actor after they leave the team.

    ``_assert_can_decide`` passes membership through rather than requiring it, so
    dropping the card's run link and preview on missing membership would hide the
    details of a decision the actor is still allowed to make.
    """
    from app.services.tool_approvals import _request_audience_matches

    async with _database():
        team_id = uuid4()
        actor = await _user("departed")
        await _team(team_id, actor)
        execution = await _execution(team_id=team_id, actor=actor)
        request = await _request(execution)
        await notify.notify_pending_approval(execution, request)
        [notification] = await _notifications(actor.id)

        # Leaving the team does not change the execution's actor.
        await TeamMember.filter(team_id=team_id, user_id=actor.id).delete()

        [data] = await notify.approval_data_for_page([notification.data], actor)
        assert data[notify.EXECUTION_ID_KEY] == str(execution.id)
        assert data[notify.PREVIEW_KEY]["operation"] == "run"
        assert _request_audience_matches(
            request, execution, actor, team_role=None, is_team_member=False
        )

        # A member who is neither actor nor admin still gets nothing.
        outsider = await _user("outsider")
        [hidden] = await notify.approval_data_for_page([notification.data], outsider)
        assert notify.EXECUTION_ID_KEY not in hidden
        assert notify.PREVIEW_KEY not in hidden


@pytest.mark.asyncio
async def test_upgrade_restores_only_live_workflow_cards_in_owning_team(monkeypatch):
    from itertools import count
    from unittest.mock import AsyncMock

    from app.models.im import ImMessage
    from app.services import im_redis

    @asynccontextmanager
    async def lock(_conversation_id):
        yield

    seq = count(1)

    async def next_seq(_conversation_id):
        return next(seq)

    monkeypatch.setattr(im_redis, "get_conversation_lock", lock)
    monkeypatch.setattr(im_redis, "generate_next_seq", next_seq)
    monkeypatch.setattr(im_redis, "increment_user_unread", AsyncMock())
    monkeypatch.setattr(im_redis, "publish_im_event", AsyncMock())
    service = notify.AutoNotificationService
    monkeypatch.setattr(service, "is_enabled", AsyncMock(return_value=True))
    channels = AsyncMock()
    monkeypatch.setattr(service, "get_channels", channels)

    async with _database():
        actor = await _user("actor")
        default_team = await _team(uuid4(), actor)
        await Team.filter(id=default_team.id).update(is_default=True)
        owning_team = await _team(uuid4(), actor)
        execution = await _execution(team_id=owning_team.id, actor=actor)
        request = await _request(execution)
        expired = await _request(await _execution(team_id=owning_team.id, actor=actor))
        await ToolApprovalRequest.filter(id=expired.id).update(
            expires_at=datetime.now(timezone.utc) - timedelta(minutes=1)
        )
        agent = await _execution(
            team_id=owning_team.id, actor=actor, run_kind=ExecutionRunKind.AGENT
        )
        await _request(agent)
        assert await _notifications(actor.id) == []

        await notify.backfill_pending_workflow_approval_messages()
        await notify.backfill_pending_workflow_approval_messages()
        [notification] = await _notifications(actor.id)
        assert notification.team_id == owning_team.id
        assert notification.data[notify.REQUEST_ID_KEY] == str(request.id)
        [card] = await ImMessage.all().select_related("conversation")
        assert card.conversation.team_id == owning_team.id
        assert card.payload["notification_id"] == str(notification.id)
        im_redis.publish_im_event.assert_awaited_once()
        channels.assert_not_awaited()
