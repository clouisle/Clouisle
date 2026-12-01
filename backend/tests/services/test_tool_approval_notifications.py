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
async def test_resolving_an_execution_records_the_outcome_on_every_message():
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
        await notify.notify_pending_approval(execution, request)
        assert len(await _notifications(admin.id)) == 1

        await notify.mark_execution_resolved(
            execution.id,
            notify.Resolution(
                status=notify.ResolutionStatus.APPROVED,
                decided_by_id=admin.id,
                decided_by_name="admin",
                decided_at=datetime.now(timezone.utc),
            ),
        )

        for user in (initiator, admin):
            rows = await _notifications(user.id)
            assert len(rows) == 1, "the message must survive the decision"
            resolution = rows[0].data[notify.RESOLUTION_KEY]
            assert resolution["status"] == "approved"
            assert resolution["decided_by_id"] == str(admin.id)
            assert resolution["pending_others"] is False


@pytest.mark.asyncio
async def test_one_decider_records_their_vote_while_others_keep_theirs_open():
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
        await notify.notify_pending_approval(execution, request)

        await notify.mark_request_decided_for(
            request.id,
            admin.id,
            notify.Resolution(
                status=notify.ResolutionStatus.APPROVED,
                decided_by_id=admin.id,
                decided_by_name="admin",
                pending_others=True,
            ),
        )

        [decided] = await _notifications(admin.id)
        assert decided.data[notify.RESOLUTION_KEY]["status"] == "approved"
        assert decided.data[notify.RESOLUTION_KEY]["pending_others"] is True
        # The gate is still waiting on the initiator, so their card stays open.
        [waiting] = await _notifications(initiator.id)
        assert notify.RESOLUTION_KEY not in waiting.data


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
async def test_the_bridged_im_card_records_the_outcome_too():
    """The IM copy must carry the outcome, because it is the card users see.

    The message center renders the bridged card, so recording the outcome only
    on the Notification row would leave live approve/reject buttons on a
    request that is already decided. This was observed in a real browser
    session, not predicted.
    """
    from app.models.im import (
        ImConversation,
        ImConversationType,
        ImMessage,
        ImMessageStatus,
        ImMessageType,
    )

    async with _database():
        team_id = uuid4()
        initiator = await _user("initiator")
        await _team(team_id, initiator)
        execution = await _execution(team_id=team_id, actor=initiator)
        request = await _request(execution)
        await notify.notify_pending_approval(execution, request)

        row = (await _notifications(initiator.id))[0]
        conversation = await ImConversation.create(
            id=uuid4(),
            team_id=team_id,
            type=ImConversationType.SYSTEM,
            user1_id=initiator.id,
            latest_seq=0,
        )
        # Stand in for the bridge's write, using the key the bridge really uses:
        # the outcome is addressed by that key, not by scanning payloads.
        from app.services.im_system_bridge import bridged_client_msg_ids

        bridged_key = bridged_client_msg_ids(row.id, initiator.id)[0]
        bridge_card = await ImMessage.create(
            id=uuid4(),
            conversation_id=conversation.id,
            client_msg_id=bridged_key,
            seq=1,
            msg_type=ImMessageType.CARD,
            content="card",
            payload={"notification_id": str(row.id), "type": row.type, "data": {}},
            status=ImMessageStatus.NORMAL,
        )

        await notify.mark_execution_resolved(
            execution.id, notify.Resolution(status=notify.ResolutionStatus.CANCELLED)
        )

        message = await ImMessage.get(id=bridge_card.id)
        resolution = (message.payload or {})["data"][notify.RESOLUTION_KEY]
        assert resolution["status"] == "cancelled"
        # The card stays in the conversation as the record of the request.
        assert await ImMessage.filter(id=message.id).exists()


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
