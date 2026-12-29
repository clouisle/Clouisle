from __future__ import annotations

import json
from datetime import timedelta
from uuid import uuid4

import pytest
from tortoise import Tortoise

from app.core.timezone import now_utc
from app.llm.tools.interaction import ToolInteractionRequest
from app.models.api_key import APIKey
from app.models.audit_log import AuditLog
from app.models.model import Model, TeamModel
from app.models.tool_approval import ToolApprovalRequest, ToolExecution
from app.models.user import Permission, Role, Team, TeamMember, User
from app.schemas.tool_approval import (
    ApprovalRequestStatus,
    ApprovalVote,
    ToolExecutionStatus,
)
from app.services import tool_approvals
from app.services.colsland_bot import ensure_colsland_bot
from app.services.colsland_bot_platform_tools import (
    build_colsland_bot_platform_tools,
    execute_colsland_bot_platform_tool,
    get_colsland_bot_clearable_platform_tools,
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


@pytest.mark.anyio
async def test_teams_and_team_models_tools():
    await _init_db()
    try:
        alice = await _create_user("alice", permissions=("team:read",))
        bob = await _create_user("bob")
        admin = await _create_user("admin", is_superuser=True)
        _, alice_bot = await ensure_colsland_bot(alice)
        _, bob_bot = await ensure_colsland_bot(bob)
        _, admin_bot = await ensure_colsland_bot(admin)

        team_a = await Team.create(
            id=uuid4(),
            name="Alpha Team",
            description="Core product team " + ("x" * 260),
            owner=alice,
        )
        team_b = await Team.create(
            id=uuid4(),
            name="Beta Ops",
            description="Hidden from alice",
            owner=bob,
        )
        await TeamMember.create(id=uuid4(), team=team_a, user=alice, role="owner")
        await TeamMember.create(id=uuid4(), team=team_a, user=bob, role="member")
        await TeamMember.create(id=uuid4(), team=team_b, user=bob, role="owner")

        assert is_colsland_bot_platform_tool("platform_list_teams") is True
        assert get_colsland_bot_platform_tool_group("platform_list_teams") == "Account"
        clearable = get_colsland_bot_clearable_platform_tools()
        assert "platform_list_teams" in clearable
        assert "platform_get_team" in clearable
        assert "platform_list_team_models" in clearable
        assert "platform_list_api_keys" in clearable
        assert "platform_list_pending_approvals" in clearable

        # Regular user sees only own teams even if include_all=True.
        alice_teams = json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_list_teams",
                {"include_all": True, "limit": True},
                agent=alice_bot,
                user=alice,
            )
        )
        assert alice_teams["total"] == 1
        assert alice_teams["limit"] == 50
        assert alice_teams["has_more"] is False
        assert alice_teams["include_all_applied"] is False
        assert alice_teams["items"][0]["id"] == str(team_a.id)
        assert alice_teams["items"][0]["my_role"] == "owner"
        assert alice_teams["items"][0]["description"].endswith("…")

        # Keyword filter on member path.
        filtered = json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_list_teams",
                {"keyword": "Alpha", "limit": "bad"},
                agent=alice_bot,
                user=alice,
            )
        )
        assert filtered["total"] == 1

        # Superuser with include_all=True sees all teams.
        admin_teams = json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_list_teams",
                {"include_all": True, "keyword": "Beta"},
                agent=admin_bot,
                user=admin,
            )
        )
        assert admin_teams["total"] == 1
        assert admin_teams["include_all_applied"] is True
        assert admin_teams["items"][0]["my_role"] == "superuser"

        # platform_get_team: full roster, truncation, without members, invalid UUID, 403/404.
        team_detail = json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_get_team",
                {"team_id": str(team_a.id), "member_limit": 1},
                agent=alice_bot,
                user=alice,
            )
        )
        assert team_detail["member_count"] == 2
        assert team_detail["my_role"] == "owner"
        assert len(team_detail["members"]) == 1
        assert team_detail["members_truncated"] is True
        assert team_detail["owner"]["username"] == "alice"

        no_members = json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_get_team",
                {"team_id": str(team_a.id), "include_members": False},
                agent=alice_bot,
                user=alice,
            )
        )
        assert no_members["members"] == []
        assert no_members["members_truncated"] is False

        bad_uuid = json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_get_team",
                {"team_id": "not-a-uuid"},
                agent=alice_bot,
                user=alice,
            )
        )
        assert "error" in bad_uuid

        empty_uuid = json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_get_team",
                {"team_id": ""},
                agent=alice_bot,
                user=alice,
            )
        )
        assert "error" in empty_uuid

        denied_get = json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_get_team",
                {"team_id": str(team_b.id)},
                agent=alice_bot,
                user=alice,
            )
        )
        assert "error" in denied_get

        # platform_list_team_models: filters, 403 non-member, 404 missing team.
        chat_model = await Model.create(
            id=uuid4(),
            name="GPT Test",
            provider="openai",
            model_id="gpt-test",
            model_type="chat",
        )
        emb_model = await Model.create(
            id=uuid4(),
            name="Embed Test",
            provider="openai",
            model_id="text-embed",
            model_type="embedding",
        )
        await TeamModel.create(
            id=uuid4(), team=team_a, model=chat_model, is_enabled=True, priority=10
        )
        await TeamModel.create(
            id=uuid4(), team=team_a, model=emb_model, is_enabled=False, priority=1
        )

        all_models = json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_list_team_models",
                {"team_id": str(team_a.id)},
                agent=bob_bot,
                user=bob,
            )
        )
        assert all_models["total"] == 2
        assert all_models["items"][0]["model_identifier"] == "gpt-test"

        enabled_chat = json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_list_team_models",
                {
                    "team_id": str(team_a.id),
                    "model_type": "chat",
                    "enabled_only": True,
                },
                agent=bob_bot,
                user=bob,
            )
        )
        assert enabled_chat["total"] == 1

        not_member = json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_list_team_models",
                {"team_id": str(team_b.id)},
                agent=alice_bot,
                user=alice,
            )
        )
        assert "error" in not_member

        missing_team = json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_list_team_models",
                {"team_id": str(uuid4())},
                agent=admin_bot,
                user=admin,
            )
        )
        assert "error" in missing_team

        # Verify schemas exposed for RBAC.
        bob_names = {
            s["function"]["name"]
            for s in await build_colsland_bot_platform_tools(bob_bot, bob.id)
        }
        assert "platform_list_teams" in bob_names
        assert "platform_list_team_models" in bob_names
        assert "platform_list_pending_approvals" in bob_names
        assert "platform_get_team" not in bob_names
        assert "platform_list_api_keys" not in bob_names
        assert "platform_revoke_api_key" not in bob_names
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_api_keys_revoke_approval_and_pending_approvals_inbox():
    await _init_db()
    try:
        alice = await _create_user(
            "alice",
            permissions=("apikey:read", "apikey:delete"),
        )
        bob = await _create_user(
            "bob",
            permissions=("apikey:read", "apikey:delete"),
        )
        _, alice_bot = await ensure_colsland_bot(alice)
        _, bob_bot = await ensure_colsland_bot(bob)

        team = await Team.create(
            id=uuid4(), name="Key Team", description="", owner=alice
        )
        await TeamMember.create(id=uuid4(), team=team, user=alice, role="owner")

        now = now_utc()
        active_key = await APIKey.create(
            id=uuid4(),
            name="Active Key",
            key_prefix="clou_active1",
            key_hash="hashed",
            user=alice,
            scopes=["chat"],
            is_active=True,
            expires_at=now + timedelta(days=3),
        )
        inactive_key = await APIKey.create(
            id=uuid4(),
            name="Inactive Key",
            key_prefix="clou_inactv1",
            key_hash="hashed",
            user=alice,
            is_active=False,
        )
        expired_key = await APIKey.create(
            id=uuid4(),
            name="Expired Key",
            key_prefix="clou_expire1",
            key_hash="hashed",
            user=alice,
            is_active=True,
            expires_at=now - timedelta(days=1),
        )
        bob_key = await APIKey.create(
            id=uuid4(),
            name="Bob Key",
            key_prefix="clou_bobkey1",
            key_hash="hashed",
            user=bob,
            is_active=True,
        )

        # List own keys only (never includes bob_key or key_hash).
        all_keys = json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_list_api_keys",
                {},
                agent=alice_bot,
                user=alice,
            )
        )
        assert all_keys["total"] == 3
        assert "key_hash" not in json.dumps(all_keys)

        active_res = json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_list_api_keys",
                {"status": "active", "search": "Active"},
                agent=alice_bot,
                user=alice,
            )
        )
        assert [k["id"] for k in active_res["items"]] == [str(active_key.id)]

        inactive_res = json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_list_api_keys",
                {"status": "inactive"},
                agent=alice_bot,
                user=alice,
            )
        )
        assert [k["id"] for k in inactive_res["items"]] == [str(inactive_key.id)]

        expired_res = json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_list_api_keys",
                {"status": "expired"},
                agent=alice_bot,
                user=alice,
            )
        )
        assert [k["id"] for k in expired_res["items"]] == [str(expired_key.id)]
        assert expired_res["items"][0]["is_expired"] is True

        invalid_status = json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_list_api_keys",
                {"status": "unknown"},
                agent=alice_bot,
                user=alice,
            )
        )
        assert "error" in invalid_status
        assert invalid_status["allowed"] == ["active", "expired", "inactive"]

        # Cross-user revoke fails closed (403); missing key returns 404.
        cross_user = json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_revoke_api_key",
                {"api_key_id": str(bob_key.id)},
                agent=alice_bot,
                user=alice,
            )
        )
        assert "error" in cross_user

        missing_key = json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_revoke_api_key",
                {"api_key_id": str(uuid4())},
                agent=alice_bot,
                user=alice,
            )
        )
        assert "error" in missing_key

        # Empty pending approvals inbox works cleanly.
        empty_inbox = json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_list_pending_approvals",
                {},
                agent=alice_bot,
                user=alice,
            )
        )
        assert empty_inbox["total"] == 0
        assert empty_inbox["limit"] == 20
        assert empty_inbox["has_more"] is False
        assert empty_inbox["read_only"] is True
        assert empty_inbox["items"] == []
        assert empty_inbox["action_hint"]

        # Revoke API key pauses for native approval.
        run_id = uuid4()
        identity = RuntimeToolIdentity(
            run_kind="agent",
            run_id=run_id,
            tool_call_id="call_revoke_1",
            entrypoint="agent_chat",
            interactive=True,
        )
        with tool_identity_scope(identity):
            paused = await execute_colsland_bot_platform_tool(
                "platform_revoke_api_key",
                {"api_key_id": str(active_key.id)},
                agent=alice_bot,
                user=alice,
            )
        assert isinstance(paused, ToolInteractionRequest)
        execution_id = paused.arguments["execution_id"]

        # Pending approval shows up in platform_list_pending_approvals (read-only).
        inbox = json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_list_pending_approvals",
                {"limit": 10},
                agent=alice_bot,
                user=alice,
            )
        )
        assert inbox["read_only"] is True
        assert inbox["total"] == 1
        assert inbox["items"][0]["execution_id"] == execution_id
        assert inbox["items"][0]["operation"] == "platform_revoke_api_key"
        assert (
            inbox["items"][0]["execution_status"]
            == ToolExecutionStatus.AWAITING_APPROVAL.value
        )

        # Approve and resume executes the delete + writes audit log diff.
        req_row = await ToolApprovalRequest.filter(
            execution_id=execution_id,
            status=ApprovalRequestStatus.PENDING,
        ).first()
        assert req_row is not None
        await tool_approvals.decide_approval(
            req_row.id,
            alice,
            decision=ApprovalVote.APPROVE,
            reason="confirmed",
            idempotency_key="approve-revoke-1",
        )
        with tool_identity_scope(identity):
            resumed = json.loads(
                await execute_colsland_bot_platform_tool(
                    "platform_revoke_api_key",
                    {},
                    agent=alice_bot,
                    user=alice,
                )
            )
        assert resumed["success"] is True
        assert resumed["api_key_id"] == str(active_key.id)
        assert await APIKey.get_or_none(id=active_key.id) is None

        execution = await ToolExecution.get(id=execution_id)
        assert execution.status == ToolExecutionStatus.SUCCEEDED

        audit = await AuditLog.filter(
            action="delete_api_key", resource_id=str(active_key.id)
        ).first()
        assert audit is not None
        assert "before" in (audit.changes or {})

        # Bob's key remains untouched.
        assert await APIKey.get_or_none(id=bob_key.id) is not None
        assert bob_bot is not None
    finally:
        await Tortoise.close_connections()
