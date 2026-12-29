from __future__ import annotations

import json
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import pytest
from tortoise import Tortoise

from app.llm.tools.interaction import ToolInteractionRequest
from app.models.skill import Skill
from app.models.tool import Tool, ToolType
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
async def test_custom_tool_and_skill_authoring_lifecycle():
    await _init_db()
    try:
        owner = await _create_user(
            "owner",
            permissions=(
                "team:read",
                "team:manage",
                "tool:read",
                "tool:create",
                "tool:update",
                "tool:delete",
                "skill:read",
                "skill:create",
                "skill:update",
                "skill:delete",
            ),
        )
        _, owner_bot = await ensure_colsland_bot(owner)

        team = await Team.create(
            id=uuid4(), name="Auth Team", description="", owner=owner
        )
        await TeamMember.create(id=uuid4(), team=team, user=owner, role="owner")

        assert is_colsland_bot_platform_tool("platform_create_custom_tool") is True
        assert (
            get_colsland_bot_platform_tool_group("platform_create_custom_tool")
            == "Authoring"
        )
        clearable = get_colsland_bot_clearable_platform_tools()
        assert "platform_list_tools_and_skills" in clearable
        assert "platform_get_tool" in clearable
        assert "platform_get_skill" in clearable
        schemas = await build_colsland_bot_platform_tools(owner_bot, owner.id)
        schema_names = {s["function"]["name"] for s in schemas}
        assert "platform_create_custom_tool" in schema_names
        assert "platform_delete_skill" in schema_names

        # Inline plaintext secret rejected on create.
        secret_err = json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_create_custom_tool",
                {
                    "team_id": str(team.id),
                    "name": "bad_secret_tool",
                    "display_name": "Bad",
                    "description": "Leaks key",
                    "custom_type": "http",
                    "http_config": {
                        "method": "GET",
                        "url": "https://example.com/api",
                        "headers": {
                            "Authorization": "Bearer sk-real-plaintext-secret-123456"
                        },
                    },
                },
                agent=owner_bot,
                user=owner,
            )
        )
        assert "error" in secret_err

        # Invalid name/fields/type/visibility rejected.
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_create_custom_tool",
                {
                    "team_id": str(team.id),
                    "name": "123-bad",
                    "display_name": "Bad",
                    "description": "d",
                    "custom_type": "http",
                },
                agent=owner_bot,
                user=owner,
            )
        )
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_create_custom_tool",
                {
                    "team_id": str(team.id),
                    "name": "ok_name",
                    "display_name": "",
                    "description": "d",
                    "custom_type": "http",
                },
                agent=owner_bot,
                user=owner,
            )
        )
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_create_custom_tool",
                {
                    "team_id": str(team.id),
                    "name": "ok_name",
                    "display_name": "OK",
                    "description": "d",
                    "custom_type": "grpc",
                },
                agent=owner_bot,
                user=owner,
            )
        )
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_create_custom_tool",
                {
                    "team_id": str(team.id),
                    "name": "ok_name",
                    "display_name": "OK",
                    "description": "d",
                    "custom_type": "http",
                    "visibility": "global",
                },
                agent=owner_bot,
                user=owner,
            )
        )

        # Create custom HTTP tool (disabled draft by default).
        created_tool = json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_create_custom_tool",
                {
                    "team_id": str(team.id),
                    "name": "echo_api",
                    "display_name": "Echo API",
                    "description": "Echo helper",
                    "custom_type": "http",
                    "category": "invalid_falls_back",
                    "http_config": {
                        "method": "GET",
                        "url": "https://api.example.com/echo",
                    },
                    "parameters": [{"name": "q", "type": "string"}],
                },
                agent=owner_bot,
                user=owner,
            )
        )
        assert created_tool["success"] is True
        assert created_tool["is_enabled"] is False
        assert "next_action_hint" in created_tool
        tool_id = created_tool["id"]

        # Duplicate name rejected.
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_create_custom_tool",
                {
                    "team_id": str(team.id),
                    "name": "echo_api",
                    "display_name": "Dup",
                    "description": "Dup",
                    "custom_type": "code",
                },
                agent=owner_bot,
                user=owner,
            )
        )

        # Get & update custom tool.
        fetched_tool = json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_get_tool", {"tool_id": tool_id}, agent=owner_bot, user=owner
            )
        )
        assert fetched_tool["credentials_configured"] is False
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_get_tool",
                {"tool_id": str(uuid4())},
                agent=owner_bot,
                user=owner,
            )
        )
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_get_tool",
                {"tool_id": "bad-uuid"},
                agent=owner_bot,
                user=owner,
            )
        )
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_update_custom_tool",
                {"tool_id": str(uuid4()), "display_name": "Missing"},
                agent=owner_bot,
                user=owner,
            )
        )

        updated_tool = json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_update_custom_tool",
                {
                    "tool_id": tool_id,
                    "display_name": "Echo API v2",
                    "description": "Echo v2",
                    "category": "api",
                    "visibility": "team",
                    "http_config": {
                        "method": "POST",
                        "url": "https://api.example.com/v2",
                    },
                    "code_config": {
                        "language": "python",
                        "code": "print('hi')",
                    },
                    "parameters": [{"name": "text", "type": "string"}],
                },
                agent=owner_bot,
                user=owner,
            )
        )
        assert updated_tool["success"] is True
        assert updated_tool["definition_version"] == 2
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_update_custom_tool",
                {"tool_id": tool_id, "visibility": "bad"},
                agent=owner_bot,
                user=owner,
            )
        )
        assert (
            json.loads(
                await execute_colsland_bot_platform_tool(
                    "platform_update_custom_tool",
                    {"tool_id": tool_id},
                    agent=owner_bot,
                    user=owner,
                )
            )["changed"]
            == []
        )

        # Builtin tool cannot be edited/deleted as custom tool.
        builtin_tool = await Tool.create(
            id=uuid4(),
            team=team,
            name="builtin_demo",
            display_name="Builtin",
            description="d",
            type=ToolType.BUILTIN,
            is_enabled=True,
            created_by=owner,
        )
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_update_custom_tool",
                {"tool_id": str(builtin_tool.id), "display_name": "Hack"},
                agent=owner_bot,
                user=owner,
            )
        )

        # Toggle & delete tool via approval.
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_toggle_tool",
                {"tool_id": tool_id, "is_enabled": "yes"},
                agent=owner_bot,
                user=owner,
            )
        )
        toggled_tool = await _approve_and_resume(
            "platform_toggle_tool",
            {"tool_id": tool_id, "is_enabled": True},
            agent=owner_bot,
            user=owner,
            call_id="toggle-tool-1",
        )
        assert toggled_tool["is_enabled"] is True

        # Create skill (draft disabled by default).
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_create_skill",
                {
                    "team_id": str(team.id),
                    "name": "",
                    "display_name": "",
                    "instructions": "",
                },
                agent=owner_bot,
                user=owner,
            )
        )
        created_skill = json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_create_skill",
                {
                    "team_id": str(team.id),
                    "name": "qa_skill",
                    "display_name": "QA Skill",
                    "description": "Helps QA",
                    "instructions": "# QA\nStep 1",
                    "category": "invalid_cat",
                },
                agent=owner_bot,
                user=owner,
            )
        )
        assert created_skill["success"] is True
        assert created_skill["is_enabled"] is False
        skill_id = created_skill["id"]

        # Duplicate skill name rejected.
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_create_skill",
                {
                    "team_id": str(team.id),
                    "name": "qa_skill",
                    "display_name": "Dup",
                    "instructions": "x",
                },
                agent=owner_bot,
                user=owner,
            )
        )

        # Get & update skill.
        assert (
            json.loads(
                await execute_colsland_bot_platform_tool(
                    "platform_get_skill",
                    {"skill_id": skill_id},
                    agent=owner_bot,
                    user=owner,
                )
            )["name"]
            == "qa_skill"
        )
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_get_skill",
                {"skill_id": str(uuid4())},
                agent=owner_bot,
                user=owner,
            )
        )
        updated_skill = json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_update_skill",
                {
                    "skill_id": skill_id,
                    "display_name": "QA Skill v2",
                    "description": "v2",
                    "category": "data",
                    "version": "1.1.0",
                    "instructions": "# QA v2",
                    "input_schema": {"type": "object"},
                },
                agent=owner_bot,
                user=owner,
            )
        )
        assert updated_skill["success"] is True
        assert updated_skill["version"] == "1.1.0"
        assert (
            json.loads(
                await execute_colsland_bot_platform_tool(
                    "platform_update_skill",
                    {"skill_id": skill_id},
                    agent=owner_bot,
                    user=owner,
                )
            )["changed"]
            == []
        )

        # List tools and skills (with & without filters).
        listed = json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_list_tools_and_skills",
                {"team_id": str(team.id), "search": "Echo", "enabled_only": True},
                agent=owner_bot,
                user=owner,
            )
        )
        assert listed["tools"]["total"] == 1
        assert listed["skills"]["total"] == 0

        listed_all = json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_list_tools_and_skills", {}, agent=owner_bot, user=owner
            )
        )
        assert listed_all["tools"]["total"] == 1
        assert listed_all["skills"]["total"] == 1

        # System skill cannot be edited by non-superuser.
        sys_skill = await Skill.create(
            id=uuid4(),
            team=None,
            name="sys_skill",
            display_name="Sys",
            instructions="# Sys",
        )
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_update_skill",
                {"skill_id": str(sys_skill.id), "display_name": "Hack"},
                agent=owner_bot,
                user=owner,
            )
        )

        # Toggle & delete skill and tool via approval.
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_toggle_skill",
                {"skill_id": skill_id, "is_enabled": "yes"},
                agent=owner_bot,
                user=owner,
            )
        )
        toggled_skill = await _approve_and_resume(
            "platform_toggle_skill",
            {"skill_id": skill_id, "is_enabled": True},
            agent=owner_bot,
            user=owner,
            call_id="toggle-skill-1",
        )
        assert toggled_skill["is_enabled"] is True

        deleted_skill = await _approve_and_resume(
            "platform_delete_skill",
            {"skill_id": skill_id},
            agent=owner_bot,
            user=owner,
            call_id="del-skill-1",
        )
        assert deleted_skill["success"] is True
        assert await Skill.get_or_none(id=skill_id) is None

        deleted_tool = await _approve_and_resume(
            "platform_delete_tool",
            {"tool_id": tool_id},
            agent=owner_bot,
            user=owner,
            call_id="del-tool-1",
        )
        assert deleted_tool["success"] is True
        assert await Tool.get_or_none(id=tool_id) is None

        # Non-member/plain user list branch + superuser list branch.
        plain_user = await _create_user("plain_no_team", permissions=("skill:read",))
        _, plain_bot = await ensure_colsland_bot(plain_user)
        plain_list = json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_list_tools_and_skills",
                {"search": "Sys", "enabled_only": True, "limit": True},
                agent=plain_bot,
                user=plain_user,
            )
        )
        assert plain_list["tools"]["total"] == 0
        assert plain_list["skills"]["total"] == 1

        su = await _create_user("su_author", is_superuser=True)
        _, su_bot = await ensure_colsland_bot(su)
        su_list = json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_list_tools_and_skills", {}, agent=su_bot, user=su
            )
        )
        assert su_list["skills"]["total"] == 1
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_delete_skill",
                {"skill_id": str(sys_skill.id)},
                agent=owner_bot,
                user=owner,
            )
        )
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_toggle_tool",
                {"tool_id": str(uuid4()), "is_enabled": False},
                agent=owner_bot,
                user=owner,
            )
        )
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_group_c1_asset_authoring_regressions():
    await _init_db()
    try:
        from app.models.tool import ToolShare, ToolSharePermission, ToolVisibility

        admin = await _create_user(
            "c1_asset_admin",
            permissions=(
                "team:read",
                "tool:read",
                "tool:create",
                "tool:update",
                "tool:delete",
                "skill:read",
                "skill:create",
                "skill:update",
                "skill:delete",
            ),
        )
        member = await _create_user(
            "c1_asset_member",
            permissions=("team:read", "tool:read", "tool:create", "skill:create"),
        )
        other_team_user = await _create_user(
            "c1_other_user", permissions=("team:read",)
        )
        _, admin_bot = await ensure_colsland_bot(admin)
        _, member_bot = await ensure_colsland_bot(member)

        team = await Team.create(
            id=uuid4(), name="Asset C1 Team", description="", owner=admin
        )
        target_team = await Team.create(
            id=uuid4(), name="Asset Target Team", description="", owner=other_team_user
        )
        await TeamMember.create(id=uuid4(), team=team, user=admin, role="owner")
        await TeamMember.create(id=uuid4(), team=team, user=member, role="member")

        # Finding 5: PRIVATE custom tools hidden from other team members
        await Tool.create(
            id=uuid4(),
            team=team,
            name="admin_private_tool",
            display_name="Admin Private",
            description="secret",
            type=ToolType.CUSTOM,
            visibility=ToolVisibility.PRIVATE,
            created_by=admin,
        )
        team_tool = await Tool.create(
            id=uuid4(),
            team=team,
            name="shared_team_tool",
            display_name="Team Tool",
            description="public to team",
            type=ToolType.CUSTOM,
            visibility=ToolVisibility.TEAM,
            created_by=admin,
        )
        member_listed = json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_list_tools_and_skills",
                {"team_id": str(team.id)},
                agent=member_bot,
                user=member,
            )
        )
        names = [item["name"] for item in member_listed["tools"]["items"]]
        assert "shared_team_tool" in names
        assert "admin_private_tool" not in names

        # Finding 6: Pydantic validation on http_config / code_config / parameters
        bad_http = json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_create_custom_tool",
                {
                    "team_id": str(team.id),
                    "name": "bad_http_cfg",
                    "display_name": "Bad HTTP",
                    "description": "missing url",
                    "custom_type": "http",
                    "http_config": {"method": "GET"},
                },
                agent=admin_bot,
                user=admin,
            )
        )
        assert "error" in bad_http
        bad_param = json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_create_custom_tool",
                {
                    "team_id": str(team.id),
                    "name": "bad_param_cfg",
                    "display_name": "Bad Param",
                    "description": "missing type",
                    "custom_type": "http",
                    "parameters": [{"name": "x"}],
                },
                agent=admin_bot,
                user=admin,
            )
        )
        assert "error" in bad_param

        # Finding 7: changing visibility TEAM -> PRIVATE deletes ToolShare rows
        await ToolShare.create(
            id=uuid4(),
            tool=team_tool,
            shared_with_team=target_team,
            permission=ToolSharePermission.READ_ONLY,
            shared_by=admin,
        )
        upd_priv = json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_update_custom_tool",
                {"tool_id": str(team_tool.id), "visibility": "private"},
                agent=admin_bot,
                user=admin,
            )
        )
        assert upd_priv["success"] is True
        assert await ToolShare.filter(tool_id=team_tool.id).count() == 0

        # Finding 8: platform_create_skill requires team admin & validates name pattern
        non_admin_skill = json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_create_skill",
                {
                    "team_id": str(team.id),
                    "name": "valid_name",
                    "display_name": "Valid",
                    "instructions": "# Do work",
                },
                agent=member_bot,
                user=member,
            )
        )
        assert "error" in non_admin_skill
        bad_skill_name = json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_create_skill",
                {
                    "team_id": str(team.id),
                    "name": "123 invalid name",
                    "display_name": "Bad",
                    "instructions": "# Do work",
                },
                agent=admin_bot,
                user=admin,
            )
        )
        assert "error" in bad_skill_name

        # Finding 9: specs use tool:update / tool:delete (not tool:create)
        member_schemas = {
            s["function"]["name"]
            for s in await build_colsland_bot_platform_tools(member_bot, member.id)
        }
        assert "platform_create_custom_tool" in member_schemas
        assert "platform_update_custom_tool" not in member_schemas
        assert "platform_toggle_tool" not in member_schemas
        assert "platform_delete_tool" not in member_schemas

        # Creator who is not team admin cannot delete even with tool:delete
        creator_non_admin = await _create_user(
            "c1_creator_non_admin",
            permissions=("team:read", "tool:create", "tool:update", "tool:delete"),
        )
        _, cna_bot = await ensure_colsland_bot(creator_non_admin)
        await TeamMember.create(
            id=uuid4(), team=team, user=creator_non_admin, role="member"
        )
        own_tool = await Tool.create(
            id=uuid4(),
            team=team,
            name="cna_tool",
            display_name="CNA",
            description="d",
            type=ToolType.CUSTOM,
            visibility=ToolVisibility.TEAM,
            created_by=creator_non_admin,
        )
        del_denied = json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_delete_tool",
                {"tool_id": str(own_tool.id)},
                agent=cna_bot,
                user=creator_non_admin,
            )
        )
        assert "error" in del_denied
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_round4_asset_authoring_hardening():
    from app.models.agent import Agent, AgentStatus
    from app.schemas.response import BusinessError
    from app.services.audit_log import AuditLogService
    from app.services.colsland_bot_asset_authoring_tools import _exec_delete_skill
    from app.services.colsland_bot_platform_tools import BotPlatformToolContext
    from app.services.skill_import import SkillImportService

    await _init_db()
    try:
        owner = await _create_user(
            "r4_asset_owner",
            permissions=(
                "team:read",
                "team:manage",
                "tool:read",
                "tool:create",
                "tool:update",
                "tool:delete",
                "skill:read",
                "skill:create",
                "skill:update",
                "skill:delete",
            ),
        )
        _, owner_bot = await ensure_colsland_bot(owner)
        team = await Team.create(
            id=uuid4(), name="R4 Asset Team", description="", owner=owner
        )
        await TeamMember.create(id=uuid4(), team=team, user=owner, role="owner")

        viewer = await _create_user(
            "r4_asset_viewer", permissions=("team:read", "tool:create")
        )
        _, viewer_bot = await ensure_colsland_bot(viewer)
        await TeamMember.create(id=uuid4(), team=team, user=viewer, role="viewer")

        # Viewers cannot bypass write denial with global tool:create.
        viewer_create = json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_create_custom_tool",
                {
                    "team_id": str(team.id),
                    "name": "viewer_tool",
                    "display_name": "Viewer Tool",
                    "description": "d",
                    "custom_type": "http",
                },
                agent=viewer_bot,
                user=viewer,
            )
        )
        assert "error" in viewer_create

        # Empty config objects must not bypass required config fields.
        for name, custom_type, config_key in (
            ("empty_http_cfg", "http", "http_config"),
            ("empty_code_cfg", "code", "code_config"),
        ):
            rejected = json.loads(
                await execute_colsland_bot_platform_tool(
                    "platform_create_custom_tool",
                    {
                        "team_id": str(team.id),
                        "name": name,
                        "display_name": "Empty Config",
                        "description": "d",
                        "custom_type": custom_type,
                        config_key: {},
                    },
                    agent=owner_bot,
                    user=owner,
                )
            )
            assert "error" in rejected
        assert (
            await Tool.filter(
                team_id=team.id,
                name__in=["empty_http_cfg", "empty_code_cfg"],
            ).count()
            == 0
        )

        # display_name/name bounds on create.
        too_long_display = json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_create_custom_tool",
                {
                    "team_id": str(team.id),
                    "name": "long_display_tool",
                    "display_name": "x" * 101,
                    "description": "d",
                    "custom_type": "http",
                },
                agent=owner_bot,
                user=owner,
            )
        )
        assert "error" in too_long_display
        too_long_name = json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_create_custom_tool",
                {
                    "team_id": str(team.id),
                    "name": "t" * 101,
                    "display_name": "Long Name",
                    "description": "d",
                    "custom_type": "http",
                },
                agent=owner_bot,
                user=owner,
            )
        )
        assert "error" in too_long_name

        created_tool = json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_create_custom_tool",
                {
                    "team_id": str(team.id),
                    "name": "r4_tool",
                    "display_name": "R4 Tool",
                    "description": "d",
                    "custom_type": "http",
                    "http_config": {
                        "method": "GET",
                        "url": "https://api.example.com/v2",
                    },
                },
                agent=owner_bot,
                user=owner,
            )
        )
        assert created_tool["success"] is True
        tool_id = created_tool["id"]

        # Invalid tool updates must not persist or bump definition_version.
        for bad_patch in (
            {"display_name": "   "},
            {"display_name": "x" * 101},
            {"http_config": {}},
            {"code_config": {}},
            {"category": "not_a_category"},
        ):
            rejected = json.loads(
                await execute_colsland_bot_platform_tool(
                    "platform_update_custom_tool",
                    {"tool_id": tool_id, **bad_patch},
                    agent=owner_bot,
                    user=owner,
                )
            )
            assert "error" in rejected
        reloaded_tool = await Tool.get(id=tool_id)
        assert reloaded_tool.display_name == "R4 Tool"
        assert reloaded_tool.definition_version == 1

        # Tool detail exposes MCP config, approval policy, and identity policy.
        await Tool.filter(id=tool_id).update(
            mcp_config={"transport": "sse", "url": "https://mcp.example.com"},
            approval_policy={"default": "allow"},
            identity_policy="team_only",
        )
        detail = json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_get_tool", {"tool_id": tool_id}, agent=owner_bot, user=owner
            )
        )
        assert detail["mcp_config"] == {
            "transport": "sse",
            "url": "https://mcp.example.com",
        }
        assert detail["approval_policy"] == {"default": "allow"}
        assert detail["identity_policy"] == "team_only"

        # Skill update bounds.
        skill = await Skill.create(
            id=uuid4(),
            team=team,
            name="r4_skill",
            display_name="R4 Skill",
            instructions="# R4",
            version="1.0.0",
            package_storage_path="skills/r4/package.zip",
        )
        for bad_patch in (
            {"display_name": ""},
            {"display_name": "x" * 101},
            {"version": ""},
            {"version": "x" * 51},
        ):
            rejected = json.loads(
                await execute_colsland_bot_platform_tool(
                    "platform_update_skill",
                    {"skill_id": str(skill.id), **bad_patch},
                    agent=owner_bot,
                    user=owner,
                )
            )
            assert "error" in rejected
        reloaded_skill = await Skill.get(id=skill.id)
        assert reloaded_skill.display_name == "R4 Skill"
        assert reloaded_skill.version == "1.0.0"

        # Referenced skill cannot be deleted.
        referencing_agent = await Agent.create(
            id=uuid4(),
            team=team,
            name="Skill Ref Agent",
            created_by=owner,
            status=AgentStatus.DRAFT,
            tools_config=[{"type": "skill", "skill_id": str(skill.id)}],
            is_colsland_bot=False,
        )
        ctx = BotPlatformToolContext(agent=owner_bot, user=owner)
        with pytest.raises(BusinessError) as exc:
            await _exec_delete_skill({"skill_id": str(skill.id)}, ctx)
        assert exc.value.msg_key == "skill_referenced_by_agent"
        assert await Skill.get_or_none(id=skill.id) is not None
        await referencing_agent.delete()

        # Storage cleanup happens before deletion, and audit is written after success.
        events: list[tuple[str, object]] = []

        async def _fake_storage(path):
            events.append(("storage", path))

        async def _fake_audit(*_args, **kwargs):
            events.append(("audit", kwargs.get("action")))

        original_delete = Skill.delete

        async def _wrapped_delete(self):
            events.append(("delete", None))
            return await original_delete(self)

        with (
            patch.object(
                SkillImportService,
                "delete_private_storage",
                new=AsyncMock(side_effect=_fake_storage),
            ),
            patch.object(
                AuditLogService, "log", new=AsyncMock(side_effect=_fake_audit)
            ),
            patch.object(Skill, "delete", new=_wrapped_delete),
        ):
            deleted = json.loads(
                await _exec_delete_skill({"skill_id": str(skill.id)}, ctx)
            )
        assert deleted["success"] is True
        assert events == [
            ("storage", "skills/r4/package.zip"),
            ("delete", None),
            ("audit", "delete_skill"),
        ]
        assert await Skill.get_or_none(id=skill.id) is None
    finally:
        await Tortoise.close_connections()
