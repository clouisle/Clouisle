from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import pytest
from tortoise import Tortoise

from app.api.v1.endpoints import chat as chat_api
from app.api.v1.endpoints import chat_tools as chat_tools_api
from app.llm.tools import tool_registry
from app.llm.tools.interaction import ToolInteractionRequest
from app.models.agent import Conversation
from app.models.model import Model, ModelProvider, ModelType
from app.models.skill import Skill
from app.models.tool import (
    Tool,
    ToolShare,
    ToolSharePermission,
    ToolType,
    ToolVisibility,
)
from app.models.user import Team, TeamMember, User
from app.schemas.response import BusinessError
from app.services.colsland_bot import ensure_colsland_bot
from app.services.colsland_bot_tools import (
    COLSLAND_BOT_CORE_BUILTINS,
    MCP_SERVER_PLACEHOLDER_PREFIX,
    build_colsland_bot_builtin_tools,
    build_colsland_bot_discoverable_tools,
    build_colsland_bot_lazy_mcp_loaders,
    execute_colsland_bot_skill_tool,
    execute_colsland_bot_stored_tool,
    get_colsland_bot_builtin_display_names,
    resolve_colsland_bot_skills,
    resolve_colsland_bot_stored_tools,
)
from app.services.system_prompt import CHAT_MODE, _ask_user_applies, has_sandbox_tools
from app.services.tool_discovery import build_tool_discovery
from app.services.tool_execution import PendingToolApproval


async def _init_db() -> None:
    await Tortoise.init(
        db_url="sqlite://:memory:",
        modules={"models": ["app.models"]},
    )
    await Tortoise.generate_schemas()


async def _create_user(username: str, *, is_superuser: bool = False) -> User:
    return await User.create(
        id=uuid4(),
        username=username,
        email=f"{username}@example.com",
        hashed_password="x",
        is_active=True,
        is_superuser=is_superuser,
        locale="en",
    )


async def _create_tool(
    team: Team,
    name: str,
    *,
    tool_type: ToolType = ToolType.CUSTOM,
    visibility: ToolVisibility = ToolVisibility.TEAM,
    created_by: User | None = None,
    is_enabled: bool = True,
    description: str = "desc",
    parameters: list | None = None,
    mcp_config: dict | None = None,
) -> Tool:
    return await Tool.create(
        id=uuid4(),
        team=team,
        name=name,
        display_name=name.title(),
        description=description,
        type=tool_type,
        visibility=visibility,
        created_by=created_by,
        is_enabled=is_enabled,
        parameters=parameters or [],
        mcp_config=mcp_config or {},
    )


async def _create_skill(
    name: str,
    *,
    team: Team | None = None,
    is_enabled: bool = True,
    description: str = "skill desc",
) -> Skill:
    return await Skill.create(
        id=uuid4(),
        team=team,
        name=name,
        display_name=name.title(),
        description=description,
        is_enabled=is_enabled,
    )


@pytest.mark.anyio
async def test_colsland_bot_builtin_registration_display_names_and_prompts():
    await _init_db()
    try:
        alice = await _create_user("alice")
        _, bot = await ensure_colsland_bot(alice)

        assert has_sandbox_tools(bot) is True
        assert _ask_user_applies(bot, CHAT_MODE) is True

        # No image/video models enabled -> only core builtins.
        builtins_no_media = await build_colsland_bot_builtin_tools()
        names = {item["function"]["name"] for item in builtins_no_media}
        assert set(COLSLAND_BOT_CORE_BUILTINS) <= names
        assert "generate_image" not in names
        assert "generate_video" not in names

        # Enabling image & video models exposes both media builtins dynamically.
        await Model.create(
            id=uuid4(),
            name="Img",
            provider=ModelProvider.OPENAI,
            model_id="gpt-image-1",
            model_type=ModelType.TEXT_TO_IMAGE,
            is_enabled=True,
            api_key="sk-test",
            base_url="https://api.openai.com/v1",
        )
        await Model.create(
            id=uuid4(),
            name="Vid",
            provider=ModelProvider.OPENAI,
            model_id="sora-1",
            model_type=ModelType.TEXT_TO_VIDEO,
            is_enabled=True,
            api_key="sk-test",
            base_url="https://api.openai.com/v1",
        )
        builtins_media = await build_colsland_bot_builtin_tools()
        media_names = {item["function"]["name"] for item in builtins_media}
        assert "generate_image" in media_names
        assert "generate_video" in media_names

        # Display names include all builtins localized.
        zh_names = get_colsland_bot_builtin_display_names("zh")
        assert zh_names["ask_user"] == "Ask user"
        assert "web_search" in zh_names
        assert "generate_image" in zh_names
        assert "generate_video" in zh_names

        # chat.get_agent_tools & chat.get_tool_display_names include builtins for L2 Colsland Bot worker.
        chat_tools = await chat_api.get_agent_tools(
            bot, user_id=alice.id, is_internal_worker=True
        )
        chat_tool_names = {item["function"]["name"] for item in chat_tools}
        assert "web_search" in chat_tool_names
        assert "bash" in chat_tool_names
        chat_display = await chat_api.get_tool_display_names(bot, "en")
        assert "web_search" in chat_display
        assert "generate_image" in chat_display
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_colsland_bot_builtin_execution_and_guards():
    await _init_db()
    try:
        alice = await _create_user("alice")
        bob = await _create_user("bob")
        _, bot = await ensure_colsland_bot(alice)
        conv = await Conversation.create(
            id=uuid4(), agent_id=bot.id, user_id=alice.id, title="Bot"
        )

        # Owner can run zero-config builtin tools.
        time_res = await chat_tools_api.execute_tool_call(
            "get_current_time",
            {},
            agent=bot,
            user=alice,
            conversation_id=conv.id,
        )
        assert time_res is not None

        # web_search forces site-managed auto engine and empty credentials dict.
        with patch.object(
            tool_registry,
            "execute",
            new=AsyncMock(return_value={"results": [], "success": True}),
        ) as exec_mock:
            res = await chat_tools_api.execute_tool_call(
                "web_search",
                {"query": "clouisle", "search_engine": "tavily"},
                agent=bot,
                user=alice,
                conversation_id=conv.id,
                session_id="sess-1",
                current_images=[],
            )
            assert res == {"results": [], "success": True}
            call_kwargs = exec_mock.await_args.kwargs
            assert call_kwargs["credentials"] == {}
            assert call_kwargs["arguments"]["search_engine"] == "auto"

        # BusinessError and unexpected Exception return error JSON cleanly.
        with patch.object(
            tool_registry,
            "execute",
            new=AsyncMock(
                side_effect=BusinessError(code=400, msg_key="validation_error")
            ),
        ):
            biz_err = await chat_tools_api.execute_tool_call(
                "web_search",
                {"query": "x"},
                agent=bot,
                user=alice,
                conversation_id=conv.id,
            )
            assert "error" in json.loads(biz_err)

        with patch.object(
            tool_registry,
            "execute",
            new=AsyncMock(side_effect=RuntimeError("boom")),
        ):
            gen_err = await chat_tools_api.execute_tool_call(
                "web_search",
                {"query": "x"},
                agent=bot,
                user=alice,
                conversation_id=conv.id,
            )
            assert "error" in json.loads(gen_err)

        # Non-owner is rejected with agent_access_denied.
        denied = await chat_tools_api.execute_tool_call(
            "get_current_time",
            {},
            agent=bot,
            user=bob,
            conversation_id=conv.id,
        )
        assert "error" in json.loads(denied)

        # Database builtins require team ToolConnection and stay blocked.
        db_denied = await chat_tools_api.execute_tool_call(
            "postgresql_query",
            {"sql": "SELECT 1"},
            agent=bot,
            user=alice,
            conversation_id=conv.id,
        )
        assert "error" in json.loads(db_denied)
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_colsland_bot_cross_team_tools_skills_and_disambiguation():
    await _init_db()
    try:
        alice = await _create_user("alice")
        bob = await _create_user("bob")
        admin = await _create_user("admin", is_superuser=True)
        team_a = await Team.create(id=uuid4(), name="Team Alpha")
        team_b = await Team.create(id=uuid4(), name="Team Beta")
        await TeamMember.create(id=uuid4(), team=team_a, user=alice, role="member")
        await TeamMember.create(id=uuid4(), team=team_a, user=admin, role="admin")
        await TeamMember.create(id=uuid4(), team=team_b, user=bob, role="member")

        _, alice_bot = await ensure_colsland_bot(alice)
        _, admin_bot = await ensure_colsland_bot(admin)

        # Missing user returns empty schemas / loaders.
        assert (
            await build_colsland_bot_discoverable_tools(
                SimpleNamespace(created_by_id=None)  # type: ignore[arg-type]
            )
            == []
        )
        assert (
            await build_colsland_bot_discoverable_tools(
                SimpleNamespace(created_by_id=uuid4())  # type: ignore[arg-type]
            )
            == []
        )
        assert await build_colsland_bot_lazy_mcp_loaders(
            SimpleNamespace(created_by_id=None)  # type: ignore[arg-type]
        ) == ({}, {})
        assert await build_colsland_bot_lazy_mcp_loaders(
            SimpleNamespace(created_by_id=uuid4())  # type: ignore[arg-type]
        ) == ({}, {})

        # Custom tools: same name across two teams -> disambiguated schema names.
        custom_a = await _create_tool(
            team_a,
            "crm_lookup",
            created_by=alice,
            parameters=[
                {"name": "id", "type": "string", "description": "ID", "required": True},
                {"name": "", "type": "string"},
            ],
        )
        custom_b_shared = await _create_tool(
            team_b,
            "crm_lookup",
            created_by=bob,
            visibility=ToolVisibility.TEAM,
        )
        await ToolShare.create(
            id=uuid4(),
            tool=custom_b_shared,
            shared_with_team=team_a,
            permission=ToolSharePermission.READ_ONLY,
        )
        # Private tools & stale share of private tool.
        alice_priv = await _create_tool(
            team_a,
            "alice_secret",
            created_by=alice,
            visibility=ToolVisibility.PRIVATE,
        )
        bob_priv_stale = await _create_tool(
            team_b,
            "bob_private",
            created_by=bob,
            visibility=ToolVisibility.PRIVATE,
        )
        await ToolShare.create(
            id=uuid4(),
            tool=bob_priv_stale,
            shared_with_team=team_a,
            permission=ToolSharePermission.READ_ONLY,
        )
        # Legacy private tool with no creator.
        legacy_priv = await _create_tool(
            team_a,
            "legacy_tool",
            created_by=None,
            visibility=ToolVisibility.PRIVATE,
        )

        # Disabled tool must be ignored.
        await _create_tool(team_a, "disabled_tool", is_enabled=False, created_by=alice)

        # MCP servers.
        mcp_a = await _create_tool(
            team_a,
            "github",
            tool_type=ToolType.MCP,
            created_by=alice,
            mcp_config={"url": "https://mcp-a.example/sse"},
        )
        empty_mcp = await _create_tool(
            team_a,
            "empty_mcp",
            tool_type=ToolType.MCP,
            created_by=alice,
            mcp_config=None,
        )

        # Skills (system, team A, team B).
        sys_skill = await _create_skill("sys_helper", team=None)
        team_a_skill = await _create_skill("alpha_skill", team=team_a)
        team_b_skill = await _create_skill("beta_skill", team=team_b)

        # Regular user resolution.
        alice_stored = await resolve_colsland_bot_stored_tools(
            alice, tool_types=(ToolType.CUSTOM, ToolType.MCP)
        )
        alice_ids = {entry.tool.id for entry in alice_stored}
        assert alice_ids == {
            custom_a.id,
            custom_b_shared.id,
            alice_priv.id,
            mcp_a.id,
            empty_mcp.id,
        }
        assert legacy_priv.id not in alice_ids
        assert bob_priv_stale.id not in alice_ids
        alice_schemas = await build_colsland_bot_discoverable_tools(
            alice_bot, user_id=alice.id
        )
        alice_schema_names = {s["function"]["name"] for s in alice_schemas}
        assert f"{MCP_SERVER_PLACEHOLDER_PREFIX}github" in alice_schema_names
        assert f"{MCP_SERVER_PLACEHOLDER_PREFIX}empty_mcp" not in alice_schema_names

        # Duplicate crm_lookup names are disambiguated with UUID prefix.
        crm_names = {
            entry.schema_name
            for entry in alice_stored
            if entry.tool.name == "crm_lookup"
        }
        assert len(crm_names) == 2
        assert all(name.startswith("custom_crm_lookup__") for name in crm_names)

        # Shared tool uses receiving team as effective_team_id.
        shared_entry = next(e for e in alice_stored if e.tool.id == custom_b_shared.id)
        assert shared_entry.effective_team_id == team_a.id
        assert shared_entry.is_shared is True

        # Superuser sees all enabled tools across all teams, joined team first, with owner tag.
        admin_stored = await resolve_colsland_bot_stored_tools(
            admin, tool_types=(ToolType.CUSTOM, ToolType.MCP)
        )
        admin_ids = {e.tool.id for e in admin_stored}
        assert bob_priv_stale.id in admin_ids
        assert legacy_priv.id in admin_ids
        admin_schemas = await build_colsland_bot_discoverable_tools(
            admin_bot, user_id=admin.id
        )
        bob_schema = next(
            s for s in admin_schemas if s["function"]["name"] == "custom_bob_private"
        )
        assert "owner: bob" in bob_schema["function"]["description"]

        # Skills scoping.
        alice_skills = await resolve_colsland_bot_skills(alice)
        assert {s.skill.id for s in alice_skills} == {sys_skill.id, team_a_skill.id}
        admin_skills = await resolve_colsland_bot_skills(admin)
        assert {s.skill.id for s in admin_skills} == {
            sys_skill.id,
            team_a_skill.id,
            team_b_skill.id,
        }

        # User with no teams still gets system skills only.
        loner = await _create_user("loner")
        assert {s.skill.id for s in await resolve_colsland_bot_skills(loner)} == {
            sys_skill.id
        }

        # Execute custom tool -> delegates to ToolExecutor with effective_team_id.
        with patch(
            "app.services.colsland_bot_tools.ToolExecutor.execute",
            new=AsyncMock(return_value={"ok": True}),
        ) as exec_mock:
            out = await chat_tools_api.execute_tool_call(
                shared_entry.schema_name,
                {"q": "1"},
                agent=alice_bot,
                user=alice,
            )
            assert json.loads(out) == {"ok": True}
            ctx = exec_mock.await_args.kwargs["context"]
            assert ctx.team_id == team_a.id

        # PendingToolApproval converts to ToolInteractionRequest.
        pending = PendingToolApproval(
            execution_id=uuid4(), tool_name="custom_crm_lookup"
        )
        with patch(
            "app.services.colsland_bot_tools.ToolExecutor.execute",
            new=AsyncMock(return_value=pending),
        ):
            req = await chat_tools_api.execute_tool_call(
                shared_entry.schema_name,
                {},
                agent=alice_bot,
                user=alice,
            )
            assert isinstance(req, ToolInteractionRequest)
            assert req.arguments["execution_id"] == str(pending.execution_id)

        # Missing / unauthorized stored tool returns 404 / 403.
        with pytest.raises(BusinessError) as exc:
            await execute_colsland_bot_stored_tool(
                alice_bot, "custom_bob_private", {}, alice
            )
        assert exc.value.code == 404
        with pytest.raises(BusinessError) as exc:
            await execute_colsland_bot_stored_tool(
                alice_bot, shared_entry.schema_name, {}, bob
            )
        assert exc.value.code == 403
        with pytest.raises(BusinessError) as exc:
            await execute_colsland_bot_stored_tool(
                alice_bot, shared_entry.schema_name, {}, None
            )
        assert exc.value.code == 403

        # System skill & team skill execution.
        sys_entry = next(s for s in alice_skills if s.skill.id == sys_skill.id)
        team_entry = next(s for s in alice_skills if s.skill.id == team_a_skill.id)

        with patch.object(
            tool_registry,
            "execute_tool_info",
            new=AsyncMock(return_value={"ran": "sys"}),
        ):
            sys_out = await chat_tools_api.execute_tool_call(
                sys_entry.schema_name, {}, agent=alice_bot, user=alice
            )
            assert sys_out == {"ran": "sys"}

        fake_def = SimpleNamespace(id=uuid4(), team_id=team_a.id)
        with (
            patch(
                "app.services.colsland_bot_tools.get_builtin_definition",
                new=AsyncMock(return_value=fake_def),
            ),
            patch(
                "app.services.colsland_bot_tools.execute_stored_tool",
                new=AsyncMock(return_value={"ran": "team"}),
            ) as stored_mock,
        ):
            team_out = await chat_tools_api.execute_tool_call(
                team_entry.schema_name, {}, agent=alice_bot, user=alice
            )
            assert team_out == {"ran": "team"}
            # Ensure invoke closure runs properly.
            invoke_fn = stored_mock.await_args.args[4]
            with patch.object(
                tool_registry,
                "execute_tool_info",
                new=AsyncMock(return_value={"inner": True}),
            ):
                assert await invoke_fn({}, None) == {"inner": True}

        with (
            patch(
                "app.services.colsland_bot_tools.get_builtin_definition",
                new=AsyncMock(return_value=fake_def),
            ),
            patch(
                "app.services.colsland_bot_tools.execute_stored_tool",
                new=AsyncMock(
                    return_value=PendingToolApproval(
                        execution_id=uuid4(), tool_name=team_entry.schema_name
                    )
                ),
            ),
        ):
            skill_req = await execute_colsland_bot_skill_tool(
                alice_bot, team_entry.schema_name, {}, user=alice
            )
            assert isinstance(skill_req, ToolInteractionRequest)

        # Unknown / non-owner skill execution rejected cleanly.
        with pytest.raises(BusinessError) as exc:
            await execute_colsland_bot_skill_tool(
                alice_bot, "skill_missing_12345678", {}, user=alice
            )
        assert exc.value.code == 404
        with pytest.raises(BusinessError) as exc:
            await execute_colsland_bot_skill_tool(
                alice_bot, sys_entry.schema_name, {}, user=bob
            )
        assert exc.value.code == 403
        with pytest.raises(BusinessError) as exc:
            await execute_colsland_bot_skill_tool(
                alice_bot, sys_entry.schema_name, {}, user=None
            )
        assert exc.value.code == 403
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_colsland_bot_progressive_discovery_and_lazy_mcp_expansion():
    await _init_db()
    try:
        alice = await _create_user("alice")
        team_a = await Team.create(id=uuid4(), name="Team Alpha")
        await TeamMember.create(id=uuid4(), team=team_a, user=alice, role="member")
        _, alice_bot = await ensure_colsland_bot(alice)

        await _create_tool(
            team_a,
            "small_mcp",
            tool_type=ToolType.MCP,
            created_by=alice,
            description="Small MCP server",
            mcp_config={"url": "https://small.example/sse"},
        )
        await _create_tool(
            team_a,
            "large_mcp",
            tool_type=ToolType.MCP,
            created_by=alice,
            description="Large MCP server",
            mcp_config={"url": "https://large.example/sse"},
        )
        await _create_tool(
            team_a,
            "broken_mcp",
            tool_type=ToolType.MCP,
            created_by=alice,
            description="Broken MCP server",
            mcp_config={"url": "https://broken.example/sse"},
        )

        # Building tools and discovery MUST make zero network calls to list_mcp_tools.
        with patch(
            "app.llm.tools.mcp_client.list_mcp_tools", new=AsyncMock()
        ) as net_mock:
            tools = await chat_api.get_agent_tools(
                alice_bot, user_id=alice.id, is_internal_worker=True
            )
            state = await build_tool_discovery(tools, agent=alice_bot, user_id=alice.id)
            assert state is not None
            assert net_mock.await_count == 0

        # Builtins stay visible; MCP placeholders stay hidden behind discovery.
        visible_names = {t["function"]["name"] for t in state.tools_for_turn()}
        assert "web_search" in visible_names
        assert "discover_tools" in visible_names
        assert f"{MCP_SERVER_PLACEHOLDER_PREFIX}small_mcp" not in visible_names

        # discover_tools locates the MCP server placeholder.
        found = json.loads(await state.execute("discover_tools", {"query": "small"}))
        assert [item["name"] for item in found["tools"]] == [
            f"{MCP_SERVER_PLACEHOLDER_PREFIX}small_mcp"
        ]
        assert found["tools"][0]["group"] == "MCP Server"

        # Lazy expand small_mcp (<= 8 tools) -> auto-loaded on next turn.
        small_remote = [
            SimpleNamespace(name="search", description="Search items", parameters=None),
            SimpleNamespace(
                name="get",
                description="Get item",
                parameters={"type": "object", "properties": {"id": {"type": "string"}}},
            ),
        ]
        large_remote = [
            SimpleNamespace(name=f"op_{i}", description=f"Op {i}", parameters=None)
            for i in range(10)
        ]

        async def fake_list_mcp_tools(mcp_config, timeout=None):
            url = mcp_config.get("url", "")
            if "small" in url:
                return small_remote
            if "large" in url:
                return large_remote
            raise RuntimeError("server offline")

        with (
            patch(
                "app.services.colsland_bot_tools.authorize_tool_context",
                new=AsyncMock(),
            ),
            patch(
                "app.services.colsland_bot_tools.resolve_tool_connection",
                new=AsyncMock(return_value=(None, None)),
            ),
            patch(
                "app.services.colsland_bot_tools.build_mcp_config",
                new=AsyncMock(side_effect=lambda tool, _conn: dict(tool.mcp_config)),
            ),
            patch(
                "app.llm.tools.mcp_client.list_mcp_tools",
                side_effect=fake_list_mcp_tools,
            ),
        ):
            load_small = json.loads(
                await state.execute(
                    "load_tools",
                    {"names": [f"{MCP_SERVER_PLACEHOLDER_PREFIX}small_mcp"]},
                )
            )
            assert set(load_small["loaded"]) == {
                "mcp_small_mcp_search",
                "mcp_small_mcp_get",
            }
            assert "mcp_small_mcp_search" in state.loaded

            # Loading large_mcp (> 8 tools) expands into catalog without auto-loading all.
            load_large = json.loads(
                await state.execute(
                    "load_tools",
                    {"names": [f"{MCP_SERVER_PLACEHOLDER_PREFIX}large_mcp"]},
                )
            )
            assert load_large["loaded"] == []
            assert len(load_large["expanded_servers"]["mcp_server_large_mcp"]) == 10
            assert "mcp_large_mcp_op_0" in state.catalog

            # Failing MCP server reports error cleanly without raising.
            load_broken = json.loads(
                await state.execute(
                    "load_tools",
                    {"names": [f"{MCP_SERVER_PLACEHOLDER_PREFIX}broken_mcp"]},
                )
            )
            assert "mcp_server_broken_mcp" in load_broken["failed"]

            # Execute an expanded MCP tool via chat_tools.
            with patch(
                "app.services.colsland_bot_tools.ToolExecutor.execute",
                new=AsyncMock(return_value={"items": [1, 2]}),
            ) as mcp_exec:
                mcp_res = await chat_tools_api.execute_tool_call(
                    "mcp_small_mcp_search",
                    {"q": "hi"},
                    agent=alice_bot,
                    user=alice,
                )
                assert json.loads(mcp_res) == {"items": [1, 2]}
                assert mcp_exec.await_args.kwargs["operation"] == "search"

            # Run resume with persisted mcp_small_mcp_search hydrates only small_mcp.
            resumed = await build_tool_discovery(
                tools,
                loaded_names=["mcp_small_mcp_search"],
                agent=alice_bot,
                user_id=alice.id,
            )
            assert resumed is not None
            assert resumed.loaded == ["mcp_small_mcp_search"]
            assert "mcp_large_mcp_op_0" not in resumed.catalog
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_lookup_capabilities_db_keyword_order_and_superuser():
    from app.models.agent import Agent, AgentStatus, AgentVisibility
    from app.models.workflow import Workflow, WorkflowStatus, WorkflowVisibility
    from app.services.colsland_bot_coordinator_tools import (
        COORDINATOR_CAPABILITIES_TOOL,
        execute_coordinator_tool,
    )

    await _init_db()
    try:
        alice = await _create_user("alice")
        other_user = await _create_user("other_user")
        admin = await _create_user("admin", is_superuser=True)
        team_a = await Team.create(id=uuid4(), name="Team A")
        team_b = await Team.create(id=uuid4(), name="Team B")
        await TeamMember.create(id=uuid4(), team=team_a, user=alice, role="member")
        await TeamMember.create(id=uuid4(), team=team_b, user=other_user, role="owner")

        # Create >30 agents & workflows alphabetically before the target match.
        for i in range(35):
            await Agent.create(
                id=uuid4(),
                team=team_a,
                name=f"aaa_agent_{i:02d}",
                description="filler",
                status=AgentStatus.PUBLISHED,
                visibility=AgentVisibility.TEAM,
                created_by=alice,
                is_colsland_bot=False,
            )
            await Workflow.create(
                id=uuid4(),
                team=team_a,
                name=f"aaa_wf_{i:02d}",
                description="filler",
                status=WorkflowStatus.PUBLISHED,
                visibility=WorkflowVisibility.TEAM,
                created_by=alice,
            )

        target_agent = await Agent.create(
            id=uuid4(),
            team=team_a,
            name="zzz_agent_end",
            description="handles NeedleKeyword tasks",
            status=AgentStatus.PUBLISHED,
            visibility=AgentVisibility.TEAM,
            created_by=alice,
            is_colsland_bot=False,
        )
        target_wf = await Workflow.create(
            id=uuid4(),
            team=team_a,
            name="zzz_wf_end",
            description="runs NeedleKeyword flow",
            status=WorkflowStatus.PUBLISHED,
            visibility=WorkflowVisibility.TEAM,
            created_by=alice,
        )
        external_agent = await Agent.create(
            id=uuid4(),
            team=team_b,
            name="zzz_external_agent",
            description="NeedleKeyword cross-team",
            status=AgentStatus.PUBLISHED,
            visibility=AgentVisibility.TEAM,
            created_by=other_user,
            is_colsland_bot=False,
        )
        external_wf = await Workflow.create(
            id=uuid4(),
            team=team_b,
            name="zzz_external_wf",
            description="NeedleKeyword cross-team",
            status=WorkflowStatus.PUBLISHED,
            visibility=WorkflowVisibility.TEAM,
            created_by=other_user,
        )

        # Unfiltered call is capped at 30 and deterministically ordered by (name, id).
        unfiltered = json.loads(
            await execute_coordinator_tool(
                COORDINATOR_CAPABILITIES_TOOL,
                {},
                user=alice,
                bot_conversation_id=None,
            )
        )
        assert len(unfiltered["agents"]) == 30
        assert [a["name"] for a in unfiltered["agents"]] == sorted(
            a["name"] for a in unfiltered["agents"]
        )
        assert len(unfiltered["workflows"]) == 30
        assert [w["name"] for w in unfiltered["workflows"]] == sorted(
            w["name"] for w in unfiltered["workflows"]
        )

        # Keyword filter runs in SQL before limit(30), so zzz_* matches are found.
        filtered_alice = json.loads(
            await execute_coordinator_tool(
                COORDINATOR_CAPABILITIES_TOOL,
                {"query": "needlekeyword"},
                user=alice,
                bot_conversation_id=None,
            )
        )
        assert [a["id"] for a in filtered_alice["agents"]] == [str(target_agent.id)]
        assert [w["id"] for w in filtered_alice["workflows"]] == [str(target_wf.id)]

        # Superuser with zero TeamMember rows still sees published apps across teams.
        filtered_admin = json.loads(
            await execute_coordinator_tool(
                COORDINATOR_CAPABILITIES_TOOL,
                {"query": "needlekeyword"},
                user=admin,
                bot_conversation_id=None,
            )
        )
        assert [a["id"] for a in filtered_admin["agents"]] == [
            str(target_agent.id),
            str(external_agent.id),
        ]
        assert [w["id"] for w in filtered_admin["workflows"]] == [
            str(external_wf.id),
            str(target_wf.id),
        ]
    finally:
        await Tortoise.close_connections()
