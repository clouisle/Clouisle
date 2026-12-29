from __future__ import annotations

import json
from uuid import uuid4

import pytest
from tortoise import Tortoise

from app.llm.tools.interaction import ToolInteractionRequest
from app.models.audit_log import AuditLog
from app.models.user import Permission, Role, Team, TeamMember, User
from app.schemas.tool_approval import (
    ApprovalRequestStatus,
    ApprovalVote,
    ToolExecutionStatus,
)
from app.models.tool_approval import ToolApprovalRequest, ToolExecution
from app.services import tool_approvals
from app.services.colsland_bot import ensure_colsland_bot
from app.services.colsland_bot_platform_tools import (
    execute_colsland_bot_platform_tool,
    get_colsland_bot_platform_tool_group,
    is_colsland_bot_platform_tool,
)
from app.services.tool_context import RuntimeToolIdentity, tool_identity_scope


async def _init_db() -> None:
    await Tortoise.init(
        db_url="sqlite://:memory:",
        modules={"models": ["app.models"]},
    )
    await Tortoise.generate_schemas()


async def _create_user(
    username: str,
    *,
    is_superuser: bool = False,
    permissions: tuple[str, ...] = (),
) -> User:
    user = await User.create(
        id=uuid4(),
        username=username,
        email=f"{username}@example.com",
        hashed_password="x",
        is_active=True,
        is_superuser=is_superuser,
        locale="en",
    )
    if permissions:
        role = await Role.create(
            id=uuid4(),
            name=f"role_{username}_{uuid4().hex[:6]}",
            description="test role",
        )
        for code in permissions:
            perm, _ = await Permission.get_or_create(
                code=code,
                defaults={
                    "id": uuid4(),
                    "scope": code.split(":", 1)[0],
                    "description": code,
                },
            )
            await role.permissions.add(perm)
        await user.roles.add(role)
    return user


async def _approve_and_resume(
    tool_name: str,
    args: dict,
    *,
    agent,
    user,
    call_id: str,
) -> dict:
    identity = RuntimeToolIdentity(
        run_kind="agent",
        run_id=uuid4(),
        tool_call_id=call_id,
        entrypoint="agent_chat",
        interactive=True,
    )
    with tool_identity_scope(identity):
        paused = await execute_colsland_bot_platform_tool(
            tool_name, args, agent=agent, user=user
        )
    assert isinstance(paused, ToolInteractionRequest)
    execution_id = paused.arguments["execution_id"]
    req_row = await ToolApprovalRequest.filter(
        execution_id=execution_id,
        status=ApprovalRequestStatus.PENDING,
    ).first()
    assert req_row is not None
    await tool_approvals.decide_approval(
        req_row.id,
        user,
        decision=ApprovalVote.APPROVE,
        reason="ok",
        idempotency_key=f"approve-{call_id}",
    )
    with tool_identity_scope(identity):
        resumed = json.loads(
            await execute_colsland_bot_platform_tool(
                tool_name, {}, agent=agent, user=user
            )
        )
    execution = await ToolExecution.get(id=execution_id)
    assert execution.status == ToolExecutionStatus.SUCCEEDED
    return resumed


@pytest.mark.anyio
async def test_team_update_and_member_lifecycle_with_approvals():
    await _init_db()
    try:
        owner = await _create_user(
            "owner", permissions=("team:read", "team:update", "team:manage")
        )
        team_admin = await _create_user(
            "tadmin", permissions=("team:read", "team:update", "team:manage")
        )
        member = await _create_user("member", permissions=("team:read",))
        plain = await _create_user("plain")
        _, owner_bot = await ensure_colsland_bot(owner)
        _, tadmin_bot = await ensure_colsland_bot(team_admin)

        team = await Team.create(
            id=uuid4(), name="Core", description="old", owner=owner
        )
        other = await Team.create(id=uuid4(), name="Taken", description="", owner=owner)
        await TeamMember.create(id=uuid4(), team=team, user=owner, role="owner")
        await TeamMember.create(id=uuid4(), team=team, user=team_admin, role="admin")

        assert is_colsland_bot_platform_tool("platform_update_team") is True
        assert get_colsland_bot_platform_tool_group("platform_update_team") == "Team"

        # Update team: validation errors, duplicate name, no-op, success.
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_update_team",
                {"team_id": "bad"},
                agent=owner_bot,
                user=owner,
            )
        )
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_update_team",
                {"team_id": str(team.id), "name": "   "},
                agent=owner_bot,
                user=owner,
            )
        )
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_update_team",
                {"team_id": str(team.id), "name": other.name},
                agent=owner_bot,
                user=owner,
            )
        )
        noop = json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_update_team",
                {"team_id": str(team.id)},
                agent=owner_bot,
                user=owner,
            )
        )
        assert noop["changed"] == []

        updated = json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_update_team",
                {
                    "team_id": str(team.id),
                    "name": "Core Renamed",
                    "description": "new desc",
                    "avatar_url": "https://example.com/a.png",
                },
                agent=owner_bot,
                user=owner,
            )
        )
        assert updated["success"] is True
        assert set(updated["changed"]) == {"name", "description", "avatar_url"}
        assert await AuditLog.filter(
            action="update_team", resource_id=str(team.id)
        ).exists()

        # Add team member validation edges.
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_add_team_member",
                {"team_id": str(team.id)},
                agent=owner_bot,
                user=owner,
            )
        )
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_add_team_member",
                {"team_id": str(team.id), "identifier": "nobody"},
                agent=owner_bot,
                user=owner,
            )
        )
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_add_team_member",
                {"team_id": str(team.id), "user_id": str(owner.id), "role": "member"},
                agent=owner_bot,
                user=owner,
            )
        )
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_add_team_member",
                {"team_id": str(team.id), "identifier": "member", "role": "owner"},
                agent=owner_bot,
                user=owner,
            )
        )
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_add_team_member",
                {"team_id": str(team.id), "identifier": "member", "role": "invalid"},
                agent=owner_bot,
                user=owner,
            )
        )
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_add_team_member",
                {"team_id": str(team.id), "user_id": str(plain.id), "role": "admin"},
                agent=owner_bot,
                user=owner,
            )
        )

        # Add member via approval (by identifier).
        added = await _approve_and_resume(
            "platform_add_team_member",
            {"team_id": str(team.id), "identifier": "member", "role": "member"},
            agent=owner_bot,
            user=owner,
            call_id="add-mem-1",
        )
        assert added["success"] is True
        assert added["username"] == "member"

        # Update member role validation edges.
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_update_team_member_role",
                {"team_id": str(team.id), "user_id": str(member.id), "role": "admin"},
                agent=tadmin_bot,
                user=team_admin,
            )
        )
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_update_team_member_role",
                {"team_id": str(team.id), "user_id": str(plain.id), "role": "member"},
                agent=owner_bot,
                user=owner,
            )
        )
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_update_team_member_role",
                {"team_id": str(team.id), "user_id": str(owner.id), "role": "member"},
                agent=owner_bot,
                user=owner,
            )
        )
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_update_team_member_role",
                {"team_id": str(team.id), "user_id": str(member.id), "role": "admin"},
                agent=owner_bot,
                user=owner,
            )
        )

        # Demote team_admin to member via approval.
        role_updated = await _approve_and_resume(
            "platform_update_team_member_role",
            {"team_id": str(team.id), "user_id": str(team_admin.id), "role": "member"},
            agent=owner_bot,
            user=owner,
            call_id="role-upd-1",
        )
        assert role_updated["old_role"] == "admin"
        assert role_updated["role"] == "member"

        # Remove member validation edges.
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_remove_team_member",
                {"team_id": str(team.id), "user_id": str(owner.id)},
                agent=owner_bot,
                user=owner,
            )
        )
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_remove_team_member",
                {"team_id": str(team.id), "user_id": str(plain.id)},
                agent=owner_bot,
                user=owner,
            )
        )

        # Remove member via approval.
        removed = await _approve_and_resume(
            "platform_remove_team_member",
            {"team_id": str(team.id), "user_id": str(member.id)},
            agent=owner_bot,
            user=owner,
            call_id="rem-mem-1",
        )
        assert removed["success"] is True
        assert not await TeamMember.filter(team=team, user=member).exists()
        assert await AuditLog.filter(
            action="remove_team_member", resource_id=str(team.id)
        ).exists()
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_team_member_self_removal_and_detach_order():
    await _init_db()
    try:
        from unittest.mock import AsyncMock, patch

        owner = await _create_user(
            "self_owner", permissions=("team:read", "team:update", "team:manage")
        )
        member = await _create_user("self_member", permissions=("team:read",))
        _, owner_bot = await ensure_colsland_bot(owner)
        _, member_bot = await ensure_colsland_bot(member)
        team = await Team.create(
            id=uuid4(), name="SelfTeam", description="", owner=owner
        )
        await TeamMember.create(id=uuid4(), team=team, user=owner, role="owner")
        await TeamMember.create(id=uuid4(), team=team, user=member, role="member")
        target = await _create_user("detach_target", permissions=("team:read",))
        await TeamMember.create(id=uuid4(), team=team, user=target, role="member")

        # team:read availability does not allow removing another member.
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_remove_team_member",
                {"team_id": str(team.id), "user_id": str(target.id)},
                agent=member_bot,
                user=member,
            )
        )

        # Self-removal with only team:read passes the dynamic check.
        removed = await _approve_and_resume(
            "platform_remove_team_member",
            {"team_id": str(team.id), "user_id": str(member.id)},
            agent=member_bot,
            user=member,
            call_id="self-rem-1",
        )
        assert removed["success"] is True
        assert not await TeamMember.filter(team=team, user=member).exists()

        # Membership is deleted before project detachment (canonical order).
        async def _detach_after_membership(team_id, user_id):
            assert not await TeamMember.filter(
                team_id=team_id, user_id=user_id
            ).exists()

        with patch(
            "app.services.colsland_bot_team_tools.remove_user_from_team_projects",
            new=AsyncMock(side_effect=_detach_after_membership),
        ) as mock_detach:
            res = await _approve_and_resume(
                "platform_remove_team_member",
                {"team_id": str(team.id), "user_id": str(target.id)},
                agent=owner_bot,
                user=owner,
                call_id="order-rem-1",
            )
        assert res["success"] is True
        mock_detach.assert_awaited_once_with(team.id, target.id)
    finally:
        await Tortoise.close_connections()
