from __future__ import annotations

from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import pytest
from fastapi import UploadFile
from PIL import Image
from pydantic import ValidationError
from starlette.datastructures import Headers
from tortoise import Tortoise
from tortoise.exceptions import IntegrityError

from app.api.v1.admin.endpoints import agents as admin_agents_api
from app.api.v1.admin.endpoints import dashboard as admin_dashboard_api
from app.api.v1.admin.endpoints import users as admin_users_api
from app.api.v1.colsland.endpoints.bot import (
    get_my_colsland_bot,
    update_my_colsland_bot,
)
from app.api.v1.colsland.endpoints.projects import _available_agents
from app.api.v1.endpoints import agents as platform_agents_api
from app.api.v1.endpoints import chat as chat_api
from app.api.v1.endpoints import chat_tools as chat_tools_api
from app.api.v1.endpoints import embed as embed_api
from app.api.v1.endpoints import upload as upload_api
from app.api.v1.endpoints import users as platform_users_api
from app.api.v1.endpoints.chat_helpers.model_utils import resolve_agent_chat_model
from app.core.init_data import (
    enable_colsland_bot_memory_and_attachments,
    init_colsland_bot_fields,
)
from app.llm.errors import ModelNotFoundError
from app.llm.manager import model_manager
from app.models.agent import Agent, AgentStatus, AgentVisibility, Conversation
from app.models.asset import Asset, AssetStatus
from app.models.audit_log import AuditLog
from app.models.colsland import ColslandBot, Project
from app.models.model import Model, ModelProvider, ModelType
from app.models.user import Team, TeamMember, User
from app.schemas.agent import AgentUpdate
from app.schemas.colsland import ColslandBotUpdate
from app.schemas.response import BusinessError, ResponseCode
from app.services.asset_access import COLSLAND_BOT_AVATAR_CATEGORY
from app.services.colsland_bot import (
    assert_not_colsland_bot_agent,
    delete_user_colsland_bot,
    ensure_colsland_bot,
)
from app.services.colsland_bot_avatars import purge_retired_bot_avatars
from app.services.feishu_agent_preferences import (
    available_agents as feishu_available_agents,
)
from app.services.upload_storage import LocalUploadStorage
from app.services.harness_runtime import (
    AgentLoopContext,
    ClouisleModelAdapter,
)
from app.services.wechat_purpose import available_agents as wechat_available_agents
from clouisle_harness.types import Message as ModelMessage, ModelRequest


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


@pytest.mark.anyio
async def test_colsland_bot_lazy_provisioning_and_isolation():
    await _init_db()
    try:
        alice = await _create_user("alice")
        bob = await _create_user("bob")

        first = await get_my_colsland_bot(current_user=alice)
        second = await get_my_colsland_bot(current_user=alice)
        bob_resp = await get_my_colsland_bot(current_user=bob)

        assert first["data"].id == second["data"].id
        assert first["data"].agent_id == second["data"].agent_id
        assert first["data"].agent_id != bob_resp["data"].agent_id
        assert first["data"].conversation_id is None

        alice_agent = await Agent.get(id=first["data"].agent_id)
        assert alice_agent.team_id is None
        assert alice_agent.is_colsland_bot is True
        assert alice_agent.enable_memory is True
        assert alice_agent.enable_attachments is True
        assert alice_agent.status == AgentStatus.PUBLISHED
        assert alice_agent.visibility == AgentVisibility.PRIVATE
        assert alice_agent.created_by_id == alice.id
        assert alice_agent.description is None

        # Owner can read chat access / public agent info.
        assert (
            await chat_api.get_public_agent(alice_agent.id, alice)
        ).id == alice_agent.id
        assert (
            await chat_api.check_agent_chat_access(alice_agent.id, alice)
        ).id == alice_agent.id
        assert (
            await platform_agents_api.check_agent_access(alice_agent.id, alice)
        ).id == alice_agent.id

        # Another user (even superuser) cannot access Alice's personal Bot chat.
        admin = await _create_user("root", is_superuser=True)
        for other in (bob, admin):
            with pytest.raises(BusinessError) as exc:
                await chat_api.get_public_agent(alice_agent.id, other)
            assert exc.value.code == ResponseCode.AGENT_ACCESS_DENIED
            with pytest.raises(BusinessError) as exc:
                await chat_api.check_agent_chat_access(alice_agent.id, other)
            assert exc.value.code == ResponseCode.AGENT_ACCESS_DENIED
            with pytest.raises(BusinessError) as exc:
                await platform_agents_api.check_agent_access(alice_agent.id, other)
            assert exc.value.code == ResponseCode.AGENT_ACCESS_DENIED

        # Chat metadata hides legacy customization and handles a missing chat model.
        alice_agent.description = "Legacy description"
        alice_agent.opening_message = "Legacy greeting"
        await alice_agent.save(update_fields=["description", "opening_message"])
        info = await chat_api.get_public_agent_info(
            agent_id=alice_agent.id, current_user=alice
        )
        assert info["data"].input_modalities == ["text"]
        assert info["data"].description is None
        assert info["data"].opening_message is None
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_ensure_colsland_bot_handles_integrity_race():
    await _init_db()
    try:
        alice = await _create_user("alice")
        existing_agent = await Agent.create(
            id=uuid4(),
            team=None,
            is_colsland_bot=True,
            name="Winner Bot",
            status=AgentStatus.PUBLISHED,
            visibility=AgentVisibility.PRIVATE,
            created_by=alice,
        )
        existing_bot = await ColslandBot.create(
            id=uuid4(), user=alice, agent=existing_agent
        )

        # Simulate first fast-path read missing and losing the create race.
        filter_calls = 0
        real_filter = ColslandBot.filter

        def racing_filter(*args, **kwargs):
            nonlocal filter_calls
            filter_calls += 1
            if filter_calls <= 2:
                return real_filter(id=uuid4())
            return real_filter(*args, **kwargs)

        with (
            patch.object(ColslandBot, "filter", side_effect=racing_filter),
            patch.object(ColslandBot, "create", side_effect=IntegrityError("dup")),
        ):
            bot, agent = await ensure_colsland_bot(alice)

        assert bot.id == existing_bot.id
        assert agent.id == existing_agent.id
        assert await Agent.filter(is_colsland_bot=True).count() == 1

        # Transaction re-check wins when the fast-path missed but row exists before create.
        recheck_calls = 0

        def recheck_filter(*args, **kwargs):
            nonlocal recheck_calls
            recheck_calls += 1
            if recheck_calls == 1:
                return real_filter(id=uuid4())
            return real_filter(*args, **kwargs)

        with patch.object(ColslandBot, "filter", side_effect=recheck_filter):
            bot2, agent2 = await ensure_colsland_bot(alice)
        assert bot2.id == existing_bot.id
        assert agent2.id == existing_agent.id

        # IntegrityError with no surviving row re-raises cleanly.
        with (
            patch.object(ColslandBot, "filter", return_value=real_filter(id=uuid4())),
            patch.object(ColslandBot, "create", side_effect=IntegrityError("dup")),
        ):
            with pytest.raises(IntegrityError):
                await ensure_colsland_bot(alice)
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_colsland_bot_hidden_and_protected_everywhere():
    await _init_db()
    try:
        alice = await _create_user("alice")
        bob = await _create_user("bob")
        admin = await _create_user("admin", is_superuser=True)
        team = await Team.create(id=uuid4(), name="Team A")
        await TeamMember.create(id=uuid4(), team=team, user=alice, role="owner")
        project = await Project.create(id=uuid4(), team=team, name="Proj")
        regular_agent = await Agent.create(
            id=uuid4(),
            team=team,
            name="Regular Agent",
            status=AgentStatus.PUBLISHED,
            visibility=AgentVisibility.TEAM,
            created_by=alice,
        )
        _, bot_agent = await ensure_colsland_bot(alice)

        # Hidden from platform list, admin list, dashboard stats, project picker, feishu, wechat.
        plat_list = await platform_agents_api.list_agents(current_user=admin)
        assert [item["id"] for item in plat_list["data"]["items"]] == [regular_agent.id]

        adm_list = await admin_agents_api.list_agents(
            page=1,
            page_size=20,
            search=None,
            status=None,
            visibility=None,
            team_id=None,
            creator=None,
            current_user=admin,
        )
        assert [item["id"] for item in adm_list["data"]["items"]] == [regular_agent.id]

        top_resp = await admin_dashboard_api.get_top_agents(
            metric="message_count",
            limit=10,
            time_range="all",
            current_user=admin,
        )
        assert [item["agent_id"] for item in top_resp["data"]] == [
            str(regular_agent.id)
        ]

        proj_agents = await _available_agents(project)
        assert [agent.id for agent in proj_agents] == [regular_agent.id]

        feishu_agents = await feishu_available_agents(alice)
        assert [agent.id for agent in feishu_agents] == [regular_agent.id]

        wechat_agents = await wechat_available_agents(alice)
        assert [agent.id for agent in wechat_agents] == [regular_agent.id]

        # Hidden from platform/admin get_agent and embed.
        with pytest.raises(BusinessError) as exc:
            await platform_agents_api.get_agent(
                agent_id=bot_agent.id, current_user=alice
            )
        assert exc.value.code == ResponseCode.AGENT_NOT_FOUND

        with pytest.raises(BusinessError) as exc:
            await admin_agents_api.get_agent(agent_id=bot_agent.id, current_user=admin)
        assert exc.value.code == ResponseCode.AGENT_NOT_FOUND

        with patch.object(
            embed_api.deps, "check_api_key_agent_access", new=AsyncMock()
        ):
            with pytest.raises(BusinessError) as exc:
                await embed_api._get_embed_agent(
                    bot_agent.id,
                    SimpleNamespace(),
                    SimpleNamespace(headers={}),
                )
            assert exc.value.code == ResponseCode.AGENT_NOT_FOUND

        # Non-owner blocked with 403 AGENT_ACCESS_DENIED on platform mutation endpoints.
        fake_request = SimpleNamespace(client=None, headers={}, state=SimpleNamespace())
        with pytest.raises(BusinessError) as exc:
            await platform_agents_api.delete_agent(
                request=fake_request, agent_id=bot_agent.id, current_user=bob
            )
        assert exc.value.code == ResponseCode.AGENT_ACCESS_DENIED

        # Owner & superuser hard-blocked from modifying, publishing, unpublishing, duplicating, deleting.
        for actor in (alice, admin):
            if actor is admin:
                with pytest.raises(BusinessError) as exc:
                    await platform_agents_api.delete_agent(
                        request=fake_request, agent_id=bot_agent.id, current_user=actor
                    )
                assert exc.value.code == ResponseCode.AGENT_ACCESS_DENIED
                continue
            with pytest.raises(BusinessError) as exc:
                await platform_agents_api.delete_agent(
                    request=fake_request, agent_id=bot_agent.id, current_user=actor
                )
            assert exc.value.code == ResponseCode.CANNOT_DELETE_COLSLAND_BOT
            with pytest.raises(BusinessError) as exc:
                await platform_agents_api.update_agent(
                    request=fake_request,
                    agent_id=bot_agent.id,
                    agent_in=AgentUpdate(name="Renamed"),
                    current_user=actor,
                )
            assert exc.value.code == ResponseCode.CANNOT_MODIFY_COLSLAND_BOT
            with pytest.raises(BusinessError) as exc:
                await platform_agents_api.publish_agent(
                    request=fake_request, agent_id=bot_agent.id, current_user=actor
                )
            assert exc.value.code == ResponseCode.CANNOT_MODIFY_COLSLAND_BOT
            with pytest.raises(BusinessError) as exc:
                await platform_agents_api.unpublish_agent(
                    request=fake_request, agent_id=bot_agent.id, current_user=actor
                )
            assert exc.value.code == ResponseCode.CANNOT_MODIFY_COLSLAND_BOT
            with pytest.raises(BusinessError) as exc:
                await platform_agents_api.duplicate_agent(
                    agent_id=bot_agent.id, request=fake_request, current_user=actor
                )
            assert exc.value.code == ResponseCode.CANNOT_MODIFY_COLSLAND_BOT

        with pytest.raises(BusinessError) as exc:
            await admin_agents_api.delete_agent(
                request=fake_request, agent_id=bot_agent.id, current_user=admin
            )
        assert exc.value.code == ResponseCode.CANNOT_DELETE_COLSLAND_BOT
        with pytest.raises(BusinessError) as exc:
            await admin_agents_api.update_agent(
                request=fake_request,
                agent_id=bot_agent.id,
                agent_in=AgentUpdate(name="Renamed"),
                current_user=admin,
            )
        assert exc.value.code == ResponseCode.CANNOT_MODIFY_COLSLAND_BOT
        with pytest.raises(BusinessError) as exc:
            await admin_agents_api.publish_agent(
                request=fake_request, agent_id=bot_agent.id, current_user=admin
            )
        assert exc.value.code == ResponseCode.CANNOT_MODIFY_COLSLAND_BOT
        with pytest.raises(BusinessError) as exc:
            await admin_agents_api.unpublish_agent(
                request=fake_request, agent_id=bot_agent.id, current_user=admin
            )
        assert exc.value.code == ResponseCode.CANNOT_MODIFY_COLSLAND_BOT
        with pytest.raises(BusinessError) as exc:
            await admin_agents_api.duplicate_agent(
                request=fake_request, agent_id=bot_agent.id, current_user=admin
            )
        assert exc.value.code == ResponseCode.CANNOT_MODIFY_COLSLAND_BOT

        # Helper is a no-op for regular agents.
        assert_not_colsland_bot_agent(regular_agent, deleting=True)
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_teamless_model_resolution_and_chat_helpers():
    await _init_db()
    try:
        alice = await _create_user("alice")
        _, bot_agent = await ensure_colsland_bot(alice)

        # No enabled chat models raises ModelNotFoundError.
        with pytest.raises(ModelNotFoundError):
            await model_manager.resolve_system_chat_model()

        # Falls back to first enabled chat model when none is marked default.
        first_model = await Model.create(
            id=uuid4(),
            name="Fallback Chat",
            provider=ModelProvider.OPENAI,
            model_id="gpt-fallback",
            model_type=ModelType.CHAT,
            is_enabled=True,
            is_default=False,
            sort_order=1,
            api_key="sk-test",
            base_url="https://api.openai.com/v1",
        )
        with patch.object(
            model_manager, "_ensure_model_endpoint_allowed", new=AsyncMock()
        ):
            resolved = await resolve_agent_chat_model(bot_agent)
            assert resolved.model.id == first_model.id
            assert resolved.team_model is None

            # Default chat model wins when present.
            default_model = await Model.create(
                id=uuid4(),
                name="Default Chat",
                provider=ModelProvider.OPENAI,
                model_id="gpt-default",
                model_type=ModelType.CHAT,
                is_enabled=True,
                is_default=True,
                sort_order=10,
                api_key="sk-test",
                base_url="https://api.openai.com/v1",
            )
            resolved_default = await resolve_agent_chat_model(bot_agent)
            assert resolved_default.model.id == default_model.id

        # Conversation creation reuses the single persistent thread for Colsland Bot.
        conv = await chat_api.get_or_create_conversation(bot_agent, alice, None, {})
        conv_again = await chat_api.get_or_create_conversation(
            bot_agent, alice, None, {}
        )
        assert isinstance(conv, Conversation)
        assert conv_again.id == conv.id
        bot_info = await get_my_colsland_bot(current_user=alice)
        assert bot_info["data"].conversation_id == conv.id
        await chat_api.update_message_stats(bot_agent, {"prompt": 10, "completion": 5})
        refreshed = await Agent.get(id=bot_agent.id)
        assert refreshed.conversation_count == 1
        assert refreshed.message_count == 1
        assert refreshed.total_tokens == 15

        # Harness adapter dispatches to system_chat/system_chat_stream for team-less agents.
        async def fake_system_stream(**_kwargs):
            yield SimpleNamespace(
                delta=SimpleNamespace(
                    content="hello",
                    reasoning_content=None,
                    tool_call_starts=None,
                    tool_calls=None,
                    tool_call_delta=None,
                    stream_activity=None,
                ),
                finish_reason="stop",
                stop_details=None,
                usage=None,
                provider_parts=None,
            )

        fake_system_chat = AsyncMock(
            return_value=SimpleNamespace(
                content="hi",
                reasoning_content=None,
                tool_calls=None,
                finish_reason="stop",
                stop_details=None,
                usage=None,
                provider_parts=None,
            )
        )
        ctx = AgentLoopContext(
            agent=bot_agent,
            conversation=conv,
            user=alice,
            model_id=str(default_model.id),
            tokenizer_model_id=default_model.model_id,
            model_provider=default_model.provider.value,
            model_context_limit=None,
            model_max_output_tokens=None,
            model_used=default_model.model_id,
            system_chat_stream=fake_system_stream,
            system_chat=fake_system_chat,
        )
        adapter = ClouisleModelAdapter(ctx)
        req = ModelRequest(
            messages=[ModelMessage(role="user", content="ping")],
            tools=(),
        )
        chunks = [chunk async for chunk in adapter.stream(req)]
        assert [c.content for c in chunks] == ["hello"]
        reply = await adapter.complete(req)
        assert reply.content == "hi"
        fake_system_chat.assert_awaited_once()
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_delete_user_cleans_up_colsland_bot_and_agent():
    await _init_db()
    try:
        alice = await _create_user("alice")
        bob = await _create_user("bob")
        _, alice_agent = await ensure_colsland_bot(alice)
        _, bob_agent = await ensure_colsland_bot(bob)

        await delete_user_colsland_bot(alice.id)
        assert await ColslandBot.filter(user_id=alice.id).count() == 0
        assert await Agent.filter(id=alice_agent.id).count() == 0

        # Bob's Bot remains untouched; repeating deletion is a safe no-op.
        await delete_user_colsland_bot(alice.id)
        assert await ColslandBot.filter(user_id=bob.id).count() == 1
        assert await Agent.filter(id=bob_agent.id).count() == 1

        # Verify module imports expose the cleanup hook cleanly.
        assert hasattr(platform_users_api, "delete_my_account") or hasattr(
            platform_users_api, "router"
        )
        assert hasattr(admin_users_api, "delete_user")
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_init_colsland_bot_fields_postgres_and_sqlite():
    await _init_db()
    try:
        # On SQLite, helper logs and returns cleanly.
        await init_colsland_bot_fields()

        # On PostgreSQL, helper runs the three idempotent DDL statements.
        fake_conn = SimpleNamespace(
            capabilities=SimpleNamespace(dialect="postgres"),
            execute_query=AsyncMock(),
        )
        with (
            patch("app.core.init_data.Tortoise.get_connection", return_value=fake_conn),
            patch(
                "app.core.init_data.execute_startup_migration_query", new=AsyncMock()
            ) as exec_mock,
        ):
            await init_colsland_bot_fields()

        assert exec_mock.await_count == 3
        sqls = [call.args[1] for call in exec_mock.await_args_list]
        assert any("ALTER COLUMN team_id DROP NOT NULL" in s for s in sqls)
        assert any("ADD COLUMN IF NOT EXISTS is_colsland_bot" in s for s in sqls)
        assert any(
            "CREATE INDEX IF NOT EXISTS idx_agents_is_colsland_bot" in s for s in sqls
        )
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_enable_colsland_bot_memory_and_attachments_migration():
    await _init_db()
    try:
        alice = await _create_user("alice")
        team = await Team.create(id=uuid4(), name="Team A")
        regular_agent = await Agent.create(
            id=uuid4(),
            team=team,
            name="Regular",
            status=AgentStatus.PUBLISHED,
            visibility=AgentVisibility.TEAM,
            enable_memory=False,
            enable_attachments=False,
            created_by=alice,
        )
        legacy_bot = await Agent.create(
            id=uuid4(),
            team=None,
            is_colsland_bot=True,
            name="Legacy Bot",
            status=AgentStatus.PUBLISHED,
            visibility=AgentVisibility.PRIVATE,
            enable_memory=False,
            enable_attachments=False,
            created_by=alice,
        )

        # SQLite path updates only Colsland Bots and is idempotent.
        await enable_colsland_bot_memory_and_attachments()
        await enable_colsland_bot_memory_and_attachments()

        refreshed_bot = await Agent.get(id=legacy_bot.id)
        refreshed_regular = await Agent.get(id=regular_agent.id)
        assert refreshed_bot.enable_memory is True
        assert refreshed_bot.enable_attachments is True
        assert refreshed_regular.enable_memory is False
        assert refreshed_regular.enable_attachments is False

        # PostgreSQL path executes via execute_startup_migration_query.
        fake_conn = SimpleNamespace(
            capabilities=SimpleNamespace(dialect="postgres"),
            execute_query=AsyncMock(),
        )
        with (
            patch("app.core.init_data.Tortoise.get_connection", return_value=fake_conn),
            patch(
                "app.core.init_data.execute_startup_migration_query", new=AsyncMock()
            ) as exec_mock,
        ):
            await enable_colsland_bot_memory_and_attachments()
        assert exec_mock.await_count == 1
        assert "is_colsland_bot = TRUE" in exec_mock.await_args.args[1]
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_colsland_bot_teamless_memory_and_asset_tool_execution():
    import json

    await _init_db()
    try:
        alice = await _create_user("alice")
        bob = await _create_user("bob")
        _, alice_bot = await ensure_colsland_bot(alice)
        conv = await Conversation.create(
            id=uuid4(),
            agent_id=alice_bot.id,
            user_id=alice.id,
            title="Bot thread",
        )

        # Owner can execute memory, asset, and read_tool_result tools.
        with patch.object(
            chat_tools_api,
            "_execute_memory_tool",
            new=AsyncMock(return_value=json.dumps({"results": []})),
        ) as mem_mock:
            mem_res = await chat_tools_api.execute_tool_call(
                "search_memory",
                {"query": "coffee"},
                agent=alice_bot,
                user=alice,
                conversation_id=conv.id,
            )
            assert json.loads(mem_res) == {"results": []}
            mem_mock.assert_awaited_once_with(
                "search_memory", {"query": "coffee"}, alice
            )

        with patch.object(
            chat_tools_api,
            "_execute_asset_tool",
            new=AsyncMock(return_value=json.dumps({"assets": []})),
        ) as asset_mock:
            asset_res = await chat_tools_api.execute_tool_call(
                "list_assets",
                {},
                agent=alice_bot,
                user=alice,
                conversation_id=conv.id,
            )
            assert json.loads(asset_res) == {"assets": []}
            asset_mock.assert_awaited_once()

        with patch(
            "app.services.tool_result_readback.execute_read_tool_result",
            new=AsyncMock(return_value=json.dumps({"content": "ok"})),
        ) as read_mock:
            read_res = await chat_tools_api.execute_tool_call(
                "read_tool_result",
                {"tool_call_id": "tc-1"},
                agent=alice_bot,
                user=alice,
                conversation_id=conv.id,
            )
            assert json.loads(read_res) == {"content": "ok"}
            read_mock.assert_awaited_once()

        # Non-owner is rejected even for allowlisted personal Bot tools.
        denied_res = await chat_tools_api.execute_tool_call(
            "list_assets",
            {},
            agent=alice_bot,
            user=bob,
            conversation_id=conv.id,
        )
        assert "error" in json.loads(denied_res)

        # Non-allowlisted tools (e.g. skill_*) remain blocked for team-less Bots.
        skill_res = await chat_tools_api.execute_tool_call(
            "skill_secret",
            {},
            agent=alice_bot,
            user=alice,
            conversation_id=conv.id,
        )
        assert "error" in json.loads(skill_res)
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_update_my_colsland_bot_persists_audits_and_isolates_users():
    await _init_db()
    try:
        alice = await _create_user("alice")
        bob = await _create_user("bob")
        request = SimpleNamespace(
            headers={"user-agent": "pytest"},
            client=SimpleNamespace(host="127.0.0.1"),
        )

        # Ensure both bots exist and check Alice's original state.
        alice_initial = await get_my_colsland_bot(current_user=alice)
        bob_initial = await get_my_colsland_bot(current_user=bob)
        await Agent.filter(id=alice_initial["data"].agent_id).update(
            description="Legacy description", opening_message="Legacy greeting"
        )
        conv = await Conversation.create(
            id=uuid4(),
            agent_id=alice_initial["data"].agent_id,
            user_id=alice.id,
            title="Personal thread",
        )

        updated = await update_my_colsland_bot(
            data=ColslandBotUpdate(
                name="  Shiying  ",
                system_prompt="  Speak clearly and gently.  ",
            ),
            request=request,  # type: ignore[arg-type]
            current_user=alice,
        )
        assert updated["data"].name == "Shiying"
        assert updated["data"].system_prompt == "Speak clearly and gently."
        assert "description" not in updated["data"].model_dump()
        assert "opening_message" not in updated["data"].model_dump()
        assert updated["data"].conversation_id == conv.id

        # GET reflects persisted updates.
        fetched = await get_my_colsland_bot(current_user=alice)
        assert fetched["data"].name == "Shiying"
        assert fetched["data"].system_prompt == "Speak clearly and gently."
        assert "description" not in fetched["data"].model_dump()
        assert "opening_message" not in fetched["data"].model_dump()

        # Audit log records before/after diff.
        logs = await AuditLog.filter(
            action="update_colsland_bot",
            resource_id=alice_initial["data"].agent_id,
        )
        assert len(logs) == 1
        assert logs[0].changes is not None
        assert logs[0].changes["after"]["name"] == "Shiying"
        assert logs[0].changes["after"]["system_prompt"] == "Speak clearly and gently."

        # A blank system prompt clears the saved value.
        cleared = await update_my_colsland_bot(
            data=ColslandBotUpdate(system_prompt="   "),
            request=request,  # type: ignore[arg-type]
            current_user=alice,
        )
        assert cleared["data"].name == "Shiying"
        assert cleared["data"].system_prompt is None

        # Empty update is a no-op with changes=None.
        await update_my_colsland_bot(
            data=ColslandBotUpdate(),
            request=request,  # type: ignore[arg-type]
            current_user=alice,
        )
        all_alice_logs = await AuditLog.filter(
            action="update_colsland_bot",
            resource_id=alice_initial["data"].agent_id,
        ).order_by("created_at")
        assert len(all_alice_logs) == 3
        assert all_alice_logs[-1].changes is None

        # Schema validation rejects blank names and the removed fields.
        with pytest.raises(ValidationError):
            ColslandBotUpdate(name="   ")
        with pytest.raises(ValidationError):
            ColslandBotUpdate(name=None)
        for field in ("description", "opening_message"):
            with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
                ColslandBotUpdate.model_validate({field: "New value"})

        # Bob updating his bot never mutates Alice's bot.
        bob_updated = await update_my_colsland_bot(
            data=ColslandBotUpdate(name="BobBot"),
            request=request,  # type: ignore[arg-type]
            current_user=bob,
        )
        assert bob_updated["data"].id == bob_initial["data"].id
        assert bob_updated["data"].name == "BobBot"
        alice_agent = await Agent.get(id=alice_initial["data"].agent_id)
        assert alice_agent.name == "Shiying"
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_colsland_bot_avatar_upload_owner_access_and_reset(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    await _init_db()
    monkeypatch.setattr(
        upload_api,
        "_upload_storage",
        AsyncMock(return_value=LocalUploadStorage(tmp_path)),
    )
    try:
        alice = await _create_user("alice")
        bob = await _create_user("bob")
        request = SimpleNamespace(headers={}, client=None)
        initial = await get_my_colsland_bot(current_user=alice)
        assert initial["data"].avatar_url is None

        avatar_bytes = BytesIO()
        Image.new("RGB", (8, 8), "blue").save(avatar_bytes, format="PNG")
        avatar_bytes.seek(0)
        image_headers = Headers({"content-type": "image/png"})
        with pytest.raises(BusinessError) as invalid:
            await upload_api.upload_image(
                request=request,
                file=UploadFile(
                    BytesIO(b"not an image"),
                    filename="avatar.png",
                    headers=image_headers,
                ),
                category=COLSLAND_BOT_AVATAR_CATEGORY,
                current_user=alice,
            )
        assert invalid.value.msg_key == "invalid_file_type"

        upload = await upload_api.upload_image(
            request=request,
            file=UploadFile(avatar_bytes, filename="avatar.png", headers=image_headers),
            category=COLSLAND_BOT_AVATAR_CATEGORY,
            current_user=alice,
        )
        data = ColslandBotUpdate.model_validate(
            {"avatar_asset_id": upload["data"]["asset_id"]}
        )
        updated = await update_my_colsland_bot(
            data=data, request=request, current_user=alice
        )
        url = upload["data"]["url"]
        assert updated["data"].avatar_url == url
        assert (await get_my_colsland_bot(current_user=alice))["data"].avatar_url == url

        with pytest.raises(BusinessError) as denied:
            await update_my_colsland_bot(data=data, request=request, current_user=bob)
        assert denied.value.status_code == 404
        assert (await get_my_colsland_bot(current_user=bob))["data"].avatar_url is None

        category, year, month, filename = url.rsplit("/", 4)[1:]
        for viewer, status in ((None, 401), ((bob, None), 404)):
            with pytest.raises(BusinessError) as unreadable:
                await upload_api.get_file(
                    category,
                    year,
                    month,
                    filename,
                    exp=None,
                    sig=None,
                    authenticated=viewer,
                )
            assert unreadable.value.status_code == status
        file_response = await upload_api.get_file(
            category,
            year,
            month,
            filename,
            exp=None,
            sig=None,
            authenticated=(alice, None),
        )
        assert file_response.media_type == "image/png"

        reset = await update_my_colsland_bot(
            data=ColslandBotUpdate(avatar_asset_id=None),
            request=request,
            current_user=alice,
        )
        assert reset["data"].avatar_url is None
        assert not (tmp_path / category / year / month / filename).exists()
        assert not await Asset.filter(id=data.avatar_asset_id).exists()
        logs = await AuditLog.filter(
            action="update_colsland_bot", resource_id=initial["data"].agent_id
        ).order_by("created_at")
        assert [log.changes for log in logs] == [
            {"before": {"avatar_url": None}, "after": {"avatar_url": url}},
            {"before": {"avatar_url": url}, "after": {"avatar_url": None}},
        ]
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_bot_avatar_replacement_preserves_shared_files_and_retries_deletion(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    await _init_db()
    storage = LocalUploadStorage(tmp_path)
    monkeypatch.setattr(upload_api, "_upload_storage", AsyncMock(return_value=storage))
    try:
        user = await _create_user("alice")
        request = SimpleNamespace(headers={}, client=None)

        async def set_avatar(color: str) -> Asset:
            image = BytesIO()
            Image.new("RGB", (8, 8), color).save(image, format="PNG")
            image.seek(0)
            result = await upload_api.upload_image(
                request=request,
                file=UploadFile(
                    image,
                    filename="avatar.png",
                    headers=Headers({"content-type": "image/png"}),
                ),
                category=COLSLAND_BOT_AVATAR_CATEGORY,
                current_user=user,
            )
            data = ColslandBotUpdate.model_validate(
                {"avatar_asset_id": result["data"]["asset_id"]}
            )
            await update_my_colsland_bot(data=data, request=request, current_user=user)
            return await Asset.get(id=data.avatar_asset_id)

        shared = await set_avatar("blue")
        user.avatar_url = (
            f"https://clouisle.example/api/v1/upload/files/{shared.storage_key}"
        )
        await user.save(update_fields=["avatar_url"])

        replaced = await set_avatar("red")
        assert await storage.exists(shared.storage_key)
        assert (await Asset.get(id=shared.id)).status == AssetStatus.AVAILABLE

        with monkeypatch.context() as scoped_patch:
            scoped_patch.setattr(
                storage, "delete", AsyncMock(side_effect=OSError("storage offline"))
            )
            current = await set_avatar("green")
            assert (await Asset.get(id=replaced.id)).status == AssetStatus.DELETED
            assert await storage.exists(replaced.storage_key)
            assert await storage.exists(current.storage_key)

        assert await purge_retired_bot_avatars() == 1
        assert await purge_retired_bot_avatars() == 0
        assert not await storage.exists(replaced.storage_key)
        assert not await Asset.filter(id=replaced.id).exists()
        assert await storage.exists(shared.storage_key)
        assert await storage.exists(current.storage_key)
    finally:
        await Tortoise.close_connections()


async def _create_kb(
    team: Team,
    name: str,
    *,
    creator: User | None = None,
    visibility: str = "team",
    status: str = "active",
    document_count: int = 3,
    description: str | None = None,
):
    from app.models.knowledge_base import (
        KnowledgeBase,
        KnowledgeBaseStatus,
        KnowledgeBaseVisibility,
    )

    return await KnowledgeBase.create(
        id=uuid4(),
        team=team,
        name=name,
        description=description,
        visibility=KnowledgeBaseVisibility(visibility),
        status=KnowledgeBaseStatus(status),
        document_count=document_count,
        created_by=creator,
    )


@pytest.mark.anyio
async def test_colsland_bot_kb_tools_registration_and_display_names():
    from app.services.colsland_bot_kb import (
        KNOWLEDGE_SEARCH_TOOL,
        LIST_KNOWLEDGE_BASES_TOOL,
        build_colsland_bot_kb_tools,
    )
    from app.services.system_prompt import has_source_citation_capability

    await _init_db()
    try:
        alice = await _create_user("alice")
        admin = await _create_user("admin", is_superuser=True)
        team_a = await Team.create(id=uuid4(), name="Team Alpha")
        await TeamMember.create(id=uuid4(), team=team_a, user=alice, role="member")

        _, alice_bot = await ensure_colsland_bot(alice)
        _, admin_bot = await ensure_colsland_bot(admin)

        assert has_source_citation_capability(alice_bot) is True

        # Missing user id / unknown user returns empty tool list.
        assert (
            await build_colsland_bot_kb_tools(
                SimpleNamespace(created_by_id=None)  # type: ignore[arg-type]
            )
            == []
        )
        assert (
            await build_colsland_bot_kb_tools(
                SimpleNamespace(created_by_id=uuid4())  # type: ignore[arg-type]
            )
            == []
        )

        # 0 active KBs: regular user gets no KB tools; superuser still gets both tools.
        assert await build_colsland_bot_kb_tools(alice_bot, user_id=alice.id) == []
        admin_tools_empty = await build_colsland_bot_kb_tools(
            admin_bot, user_id=admin.id
        )
        assert [t["function"]["name"] for t in admin_tools_empty] == [
            LIST_KNOWLEDGE_BASES_TOOL,
            KNOWLEDGE_SEARCH_TOOL,
        ]
        assert (
            "include_all_teams"
            in admin_tools_empty[0]["function"]["parameters"]["properties"]
        )
        assert admin_tools_empty[1]["function"]["parameters"]["required"] == [
            "query",
            "kb_ids",
        ]

        # Archived-only KBs expose no tools for regular users.
        await _create_kb(team_a, "Archived KB", status="archived", document_count=5)
        assert await build_colsland_bot_kb_tools(alice_bot, user_id=alice.id) == []

        # Empty active KBs still appear in list_knowledge_bases, while skipped in direct-search scope.
        import json

        empty_kb = await _create_kb(
            team_a, "Empty KB", status="active", document_count=0
        )
        empty_only_tools = await build_colsland_bot_kb_tools(
            alice_bot, user_id=alice.id
        )
        assert [t["function"]["name"] for t in empty_only_tools] == [
            LIST_KNOWLEDGE_BASES_TOOL,
            KNOWLEDGE_SEARCH_TOOL,
        ]
        assert empty_only_tools[1]["function"]["parameters"]["required"] == [
            "query",
            "kb_ids",
        ]
        conv_tmp = await Conversation.create(
            id=uuid4(), agent_id=alice_bot.id, user_id=alice.id, title="Tmp"
        )
        listed_empty = json.loads(
            await chat_tools_api.execute_tool_call(
                "list_knowledge_bases",
                {},
                agent=alice_bot,
                user=alice,
                conversation_id=conv_tmp.id,
            )
        )
        assert [i["id"] for i in listed_empty["knowledge_bases"]] == [str(empty_kb.id)]
        assert listed_empty["knowledge_bases"][0]["document_count"] == 0

        # Searching an empty KB skips it instead of querying retrieval.
        search_empty = json.loads(
            await chat_tools_api.execute_tool_call(
                "knowledge_search",
                {"query": "anything", "kb_ids": [str(empty_kb.id)]},
                agent=alice_bot,
                user=alice,
                conversation_id=conv_tmp.id,
            )
        )
        assert search_empty["contexts"] == []
        assert search_empty["skipped_kb_ids"] == [str(empty_kb.id)]

        # 1..5 active non-empty KBs: compact list embedded, kb_ids optional, include_all_teams hidden for regular user.
        kb1 = await _create_kb(team_a, "Handbook", creator=alice)
        small_tools = await chat_api.get_agent_tools(
            alice_bot, user_id=alice.id, is_internal_worker=True
        )
        tool_map = {t["function"]["name"]: t["function"] for t in small_tools}
        assert LIST_KNOWLEDGE_BASES_TOOL in tool_map
        assert KNOWLEDGE_SEARCH_TOOL in tool_map
        assert (
            "include_all_teams"
            not in tool_map[LIST_KNOWLEDGE_BASES_TOOL]["parameters"]["properties"]
        )
        assert tool_map[KNOWLEDGE_SEARCH_TOOL]["parameters"]["required"] == ["query"]
        assert str(kb1.id) in tool_map[KNOWLEDGE_SEARCH_TOOL]["description"]
        assert str(empty_kb.id) not in tool_map[KNOWLEDGE_SEARCH_TOOL]["description"]
        assert "Team Alpha" in tool_map[KNOWLEDGE_SEARCH_TOOL]["description"]

        # Display names include both KB tools localized.
        en_names = await chat_api.get_tool_display_names(alice_bot, "en")
        zh_names = await chat_api.get_tool_display_names(alice_bot, "zh")
        assert en_names[LIST_KNOWLEDGE_BASES_TOOL] == "List Knowledge Bases"
        assert en_names[KNOWLEDGE_SEARCH_TOOL] == "Knowledge Search"
        assert zh_names[LIST_KNOWLEDGE_BASES_TOOL] == "查看知识库"
        assert zh_names[KNOWLEDGE_SEARCH_TOOL] == "知识库搜索"

        # > 5 active KBs: omits full list and requires kb_ids.
        for idx in range(5):
            await _create_kb(team_a, f"Extra KB {idx}", creator=alice)
        large_tools = await build_colsland_bot_kb_tools(alice_bot, user_id=alice.id)
        search_fn = large_tools[1]["function"]
        assert search_fn["parameters"]["required"] == ["query", "kb_ids"]
        assert str(kb1.id) not in search_fn["description"]
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_colsland_bot_kb_list_and_search_permissions_and_edge_cases():
    import json

    from app.models.knowledge_base import KnowledgeBaseShare
    from app.services.knowledge_base_access import build_kb_read_visibility_filter
    from app.services.retrieval import (
        RetrievalDiagnostic,
        RetrievalError,
        RetrievalResponse,
    )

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

        conv_a = await Conversation.create(
            id=uuid4(), agent_id=alice_bot.id, user_id=alice.id, title="Alice Bot"
        )
        conv_admin = await Conversation.create(
            id=uuid4(), agent_id=admin_bot.id, user_id=admin.id, title="Admin Bot"
        )

        long_desc = "word " * 60
        kb_team_a = await _create_kb(
            team_a, "Alpha Guide", creator=alice, description=long_desc
        )
        kb_alice_priv = await _create_kb(
            team_a, "Alice Private", creator=alice, visibility="private"
        )
        kb_bob_in_a_priv = await _create_kb(
            team_a, "Bob Private In A", creator=bob, visibility="private"
        )
        kb_legacy_priv = await _create_kb(
            team_a, "Legacy Private", creator=None, visibility="private"
        )
        kb_shared_b = await _create_kb(
            team_b, "Shared Beta KB", creator=bob, visibility="team"
        )
        await KnowledgeBaseShare.create(
            id=uuid4(),
            knowledge_base=kb_shared_b,
            shared_with_team=team_a,
        )
        kb_unjoined_b = await _create_kb(
            team_b, "Secret Beta Team KB", creator=bob, visibility="team"
        )
        kb_bob_priv_b = await _create_kb(
            team_b, "Bob Private Beta", creator=bob, visibility="private"
        )
        await _create_kb(
            team_a, "Archived A", creator=alice, status="archived", document_count=2
        )

        # build_kb_read_visibility_filter fallback paths (superuser, team_id, no memberships arg, no user id).
        assert await build_kb_read_visibility_filter(admin) is not None
        assert (
            await build_kb_read_visibility_filter(admin, team_id=team_a.id) is not None
        )
        assert await build_kb_read_visibility_filter(alice) is not None
        assert (
            await build_kb_read_visibility_filter(
                SimpleNamespace(id=None, is_superuser=False),
                team_id=team_a.id,  # type: ignore[arg-type]
            )
            is not None
        )

        # Regular user: own team + own private + legacy private + shared; never others' private or unjoined.
        list_raw = await chat_tools_api.execute_tool_call(
            "list_knowledge_bases",
            {"include_all_teams": True, "limit": 999},
            agent=alice_bot,
            user=alice,
            conversation_id=conv_a.id,
        )
        listed = json.loads(list_raw)
        assert listed["scope"] == "my_teams"
        listed_ids = {item["id"] for item in listed["knowledge_bases"]}
        assert listed_ids == {
            str(kb_team_a.id),
            str(kb_alice_priv.id),
            str(kb_legacy_priv.id),
            str(kb_shared_b.id),
        }
        shared_entry = next(
            i for i in listed["knowledge_bases"] if i["id"] == str(kb_shared_b.id)
        )
        assert shared_entry["is_shared"] is True
        alpha_entry = next(
            i for i in listed["knowledge_bases"] if i["id"] == str(kb_team_a.id)
        )
        assert alpha_entry["is_shared"] is False
        assert alpha_entry["description"].endswith("…")

        # Keyword filter, invalid team_id, unjoined team_id, invalid limit type.
        kw_res = json.loads(
            await chat_tools_api.execute_tool_call(
                "list_knowledge_bases",
                {"keyword": "Alpha", "limit": True},
                agent=alice_bot,
                user=alice,
                conversation_id=conv_a.id,
            )
        )
        assert [i["id"] for i in kw_res["knowledge_bases"]] == [str(kb_team_a.id)]
        bad_limit_res = json.loads(
            await chat_tools_api.execute_tool_call(
                "list_knowledge_bases",
                {"keyword": "Alpha", "limit": "bad"},
                agent=alice_bot,
                user=alice,
                conversation_id=conv_a.id,
            )
        )
        assert len(bad_limit_res["knowledge_bases"]) == 1
        bad_team_res = json.loads(
            await chat_tools_api.execute_tool_call(
                "list_knowledge_bases",
                {"team_id": "not-a-uuid"},
                agent=alice_bot,
                user=alice,
                conversation_id=conv_a.id,
            )
        )
        assert "error" in bad_team_res
        unjoined_res = json.loads(
            await chat_tools_api.execute_tool_call(
                "list_knowledge_bases",
                {"team_id": str(team_b.id)},
                agent=alice_bot,
                user=alice,
                conversation_id=conv_a.id,
            )
        )
        assert unjoined_res["knowledge_bases"] == []

        # Superuser default scope matches joined teams (no cross-team noise).
        admin_default = json.loads(
            await chat_tools_api.execute_tool_call(
                "list_knowledge_bases",
                {},
                agent=admin_bot,
                user=admin,
                conversation_id=conv_admin.id,
            )
        )
        assert admin_default["scope"] == "my_teams"
        assert {i["id"] for i in admin_default["knowledge_bases"]} == {
            str(kb_team_a.id),
            str(kb_legacy_priv.id),
            str(kb_shared_b.id),
        }

        # Superuser include_all_teams=True exposes all active KBs including other users' private KBs.
        admin_all = json.loads(
            await chat_tools_api.execute_tool_call(
                "list_knowledge_bases",
                {"include_all_teams": True},
                agent=admin_bot,
                user=admin,
                conversation_id=conv_admin.id,
            )
        )
        assert admin_all["scope"] == "all_teams"
        all_ids = {i["id"] for i in admin_all["knowledge_bases"]}
        assert str(kb_unjoined_b.id) in all_ids
        assert str(kb_bob_priv_b.id) in all_ids
        assert str(kb_bob_in_a_priv.id) in all_ids
        bob_priv_entry = next(
            i for i in admin_all["knowledge_bases"] if i["id"] == str(kb_bob_priv_b.id)
        )
        assert bob_priv_entry["owner_username"] == "bob"

        # Superuser explicit team_id filter includes shared KBs for that team.
        admin_team_b = json.loads(
            await chat_tools_api.execute_tool_call(
                "list_knowledge_bases",
                {"team_id": str(team_b.id)},
                agent=admin_bot,
                user=admin,
                conversation_id=conv_admin.id,
            )
        )
        assert admin_team_b["scope"] == "team"
        assert {i["id"] for i in admin_team_b["knowledge_bases"]} == {
            str(kb_shared_b.id),
            str(kb_unjoined_b.id),
            str(kb_bob_priv_b.id),
        }

        # Direct helper options: own_only and include_shared=False.
        from app.services.knowledge_base_access import build_user_accessible_kb_query

        own_q, _ = await build_user_accessible_kb_query(
            alice, include_shared=False, own_only=True
        )
        own_ids = set(await own_q.values_list("id", flat=True))
        assert kb_team_a.id in own_ids
        assert kb_alice_priv.id in own_ids
        assert kb_shared_b.id not in own_ids

        su_team_own_q, _ = await build_user_accessible_kb_query(
            admin, team_id=team_b.id, include_shared=False, own_only=True
        )
        su_team_ids = set(await su_team_own_q.values_list("id", flat=True))
        assert kb_unjoined_b.id in su_team_ids

        # Non-member with no teams gets empty queryset.
        loner = await _create_user("loner")
        loner_q, loner_teams = await build_user_accessible_kb_query(loner)
        assert loner_teams == set()
        assert await loner_q.count() == 0

        # Non-owner fails closed for both KB tools.
        assert "error" in json.loads(
            await chat_tools_api.execute_tool_call(
                "list_knowledge_bases",
                {},
                agent=alice_bot,
                user=bob,
                conversation_id=conv_a.id,
            )
        )
        assert "error" in json.loads(
            await chat_tools_api.execute_tool_call(
                "knowledge_search",
                {"query": "hello"},
                agent=alice_bot,
                user=bob,
                conversation_id=conv_a.id,
            )
        )

        # Validation errors on knowledge_search.
        assert "error" in json.loads(
            await chat_tools_api.execute_tool_call(
                "knowledge_search",
                {"query": "   "},
                agent=alice_bot,
                user=alice,
                conversation_id=conv_a.id,
            )
        )
        assert "error" in json.loads(
            await chat_tools_api.execute_tool_call(
                "knowledge_search",
                {"query": "ok", "kb_ids": "not-a-list"},
                agent=alice_bot,
                user=alice,
                conversation_id=conv_a.id,
            )
        )
        assert "error" in json.loads(
            await chat_tools_api.execute_tool_call(
                "knowledge_search",
                {"query": "ok", "kb_ids": ["bad-uuid"]},
                agent=alice_bot,
                user=alice,
                conversation_id=conv_a.id,
            )
        )
        assert "error" in json.loads(
            await chat_tools_api.execute_tool_call(
                "knowledge_search",
                {"query": "ok", "kb_ids": [str(uuid4()) for _ in range(9)]},
                agent=alice_bot,
                user=alice,
                conversation_id=conv_a.id,
            )
        )

        # Small-scope direct search omits kb_ids, enriches team metadata & citations, includes diagnostics.
        fake_response = RetrievalResponse(
            results=(
                {
                    "kb_id": str(kb_shared_b.id),
                    "kb_name": kb_shared_b.name,
                    "document_id": str(uuid4()),
                    "document_name": "doc.md",
                    "content": "hello world",
                    "score": 0.9,
                },
            ),
            diagnostics=(RetrievalDiagnostic(kb_team_a.id, "timeout"),),
            timings=(),
        )
        with patch(
            "app.services.colsland_bot_kb.retrieve",
            new=AsyncMock(return_value=fake_response),
        ) as retrieve_mock:
            search_res = json.loads(
                await chat_tools_api.execute_tool_call(
                    "knowledge_search",
                    {"query": "hello"},
                    agent=alice_bot,
                    user=alice,
                    conversation_id=conv_a.id,
                )
            )
            assert retrieve_mock.await_count == 1
            assert len(search_res["contexts"]) == 1
            ctx = search_res["contexts"][0]
            assert ctx["team_id"] == str(team_b.id)
            assert ctx["team_name"] == "Team Beta"
            assert ctx["is_shared"] is True
            assert "citation_id" in ctx
            assert search_res["diagnostics"] == [
                {"kb_id": str(kb_team_a.id), "code": "timeout"}
            ]

        # Unauthorized kb_ids skipped; all-unauthorized returns error.
        with patch(
            "app.services.colsland_bot_kb.retrieve",
            new=AsyncMock(return_value=fake_response),
        ):
            mixed_res = json.loads(
                await chat_tools_api.execute_tool_call(
                    "knowledge_search",
                    {
                        "query": "hello",
                        "kb_ids": [
                            str(kb_shared_b.id),
                            str(kb_shared_b.id),
                            str(kb_unjoined_b.id),
                        ],
                    },
                    agent=alice_bot,
                    user=alice,
                    conversation_id=conv_a.id,
                )
            )
            assert mixed_res["skipped_kb_ids"] == [str(kb_unjoined_b.id)]

        denied_search = json.loads(
            await chat_tools_api.execute_tool_call(
                "knowledge_search",
                {"query": "hello", "kb_ids": [str(kb_bob_priv_b.id)]},
                agent=alice_bot,
                user=alice,
                conversation_id=conv_a.id,
            )
        )
        assert denied_search["contexts"] == []
        assert denied_search["skipped_kb_ids"] == [str(kb_bob_priv_b.id)]
        assert "error" in denied_search

        # Superuser can explicitly search another user's private KB ID.
        su_priv_response = RetrievalResponse(
            results=(
                {
                    "kb_id": str(kb_bob_priv_b.id),
                    "kb_name": kb_bob_priv_b.name,
                    "document_id": str(uuid4()),
                    "document_name": "priv.md",
                    "content": "private note",
                    "score": 0.95,
                },
            ),
            diagnostics=(),
            timings=(),
        )
        with patch(
            "app.services.colsland_bot_kb.retrieve",
            new=AsyncMock(return_value=su_priv_response),
        ):
            su_res = json.loads(
                await chat_tools_api.execute_tool_call(
                    "knowledge_search",
                    {"query": "note", "kb_ids": [str(kb_bob_priv_b.id)]},
                    agent=admin_bot,
                    user=admin,
                    conversation_id=conv_admin.id,
                )
            )
            assert su_res["contexts"][0]["visibility"] == "private"
            assert su_res["contexts"][0]["team_name"] == "Team Beta"

        # Revoking share takes effect immediately on next search.
        await KnowledgeBaseShare.filter(knowledge_base=kb_shared_b).delete()
        revoked_res = json.loads(
            await chat_tools_api.execute_tool_call(
                "knowledge_search",
                {"query": "hello", "kb_ids": [str(kb_shared_b.id)]},
                agent=alice_bot,
                user=alice,
                conversation_id=conv_a.id,
            )
        )
        assert revoked_res["skipped_kb_ids"] == [str(kb_shared_b.id)]
        assert "error" in revoked_res

        # RetrievalError and unexpected RuntimeError return sanitized error JSON.
        with patch(
            "app.services.colsland_bot_kb.retrieve",
            new=AsyncMock(
                side_effect=RetrievalError(
                    "boom", (RetrievalDiagnostic(kb_team_a.id, "failed"),)
                )
            ),
        ):
            err_res = json.loads(
                await chat_tools_api.execute_tool_call(
                    "knowledge_search",
                    {
                        "query": "hello",
                        "kb_ids": [str(kb_team_a.id), str(kb_unjoined_b.id)],
                    },
                    agent=alice_bot,
                    user=alice,
                    conversation_id=conv_a.id,
                )
            )
            assert "error" in err_res
            assert err_res["diagnostics"] == [
                {"kb_id": str(kb_team_a.id), "code": "failed"}
            ]
            assert err_res["skipped_kb_ids"] == [str(kb_unjoined_b.id)]

        with patch(
            "app.services.colsland_bot_kb.retrieve",
            new=AsyncMock(side_effect=RuntimeError("unexpected")),
        ):
            err_res2 = json.loads(
                await chat_tools_api.execute_tool_call(
                    "knowledge_search",
                    {"query": "hello", "kb_ids": [str(kb_team_a.id)]},
                    agent=alice_bot,
                    user=alice,
                    conversation_id=conv_a.id,
                )
            )
            assert "error" in err_res2

        # No default KBs returns friendly empty message for both regular user and superuser.
        _, loner_bot = await ensure_colsland_bot(loner)
        loner_conv = await Conversation.create(
            id=uuid4(), agent_id=loner_bot.id, user_id=loner.id, title="Loner"
        )
        empty_res = json.loads(
            await chat_tools_api.execute_tool_call(
                "knowledge_search",
                {"query": "hello"},
                agent=loner_bot,
                user=loner,
                conversation_id=loner_conv.id,
            )
        )
        assert empty_res["contexts"] == []
        assert "message" in empty_res

        # > 5 default KBs omitting kb_ids returns error instructing to call list_knowledge_bases.
        for idx in range(5):
            await _create_kb(team_a, f"Overflow {idx}", creator=alice)
        too_many_res = json.loads(
            await chat_tools_api.execute_tool_call(
                "knowledge_search",
                {"query": "hello"},
                agent=alice_bot,
                user=alice,
                conversation_id=conv_a.id,
            )
        )
        assert "list_knowledge_bases" in too_many_res["error"]
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_colsland_bot_tools_hydrate_lightweight_worker_user_namespace():
    import json

    from app.services.colsland_bot_kb import (
        execute_colsland_bot_knowledge_search,
        execute_colsland_bot_list_kbs,
    )
    from app.services.retrieval import RetrievalResponse

    await _init_db()
    try:
        alice = await _create_user("alice")
        admin = await _create_user("admin", is_superuser=True)
        bob = await _create_user("bob")
        team_a = await Team.create(id=uuid4(), name="Team Alpha")
        team_b = await Team.create(id=uuid4(), name="Team Beta")
        await TeamMember.create(id=uuid4(), team=team_a, user=alice, role="member")
        await TeamMember.create(id=uuid4(), team=team_a, user=admin, role="admin")
        await TeamMember.create(id=uuid4(), team=team_b, user=bob, role="member")

        _, alice_bot = await ensure_colsland_bot(alice)
        _, admin_bot = await ensure_colsland_bot(admin)
        conv_a = await Conversation.create(
            id=uuid4(), agent_id=alice_bot.id, user_id=alice.id, title="Alice Bot"
        )
        conv_admin = await Conversation.create(
            id=uuid4(), agent_id=admin_bot.id, user_id=admin.id, title="Admin Bot"
        )

        kb_a = await _create_kb(team_a, "Alpha Handbook", creator=alice)
        kb_bob_priv = await _create_kb(
            team_b, "Bob Private Note", creator=bob, visibility="private"
        )

        # Worker passes SimpleNamespace(id=..., locale=...) with no is_superuser attribute.
        alice_ns = SimpleNamespace(id=alice.id, locale="zh")
        admin_ns = SimpleNamespace(id=admin.id, locale="zh")

        alice_listed = json.loads(
            await chat_tools_api.execute_tool_call(
                "list_knowledge_bases",
                {"include_all_teams": True},
                agent=alice_bot,
                user=alice_ns,
                conversation_id=conv_a.id,
            )
        )
        assert alice_listed["scope"] == "my_teams"
        assert [i["id"] for i in alice_listed["knowledge_bases"]] == [str(kb_a.id)]

        admin_listed = json.loads(
            await chat_tools_api.execute_tool_call(
                "list_knowledge_bases",
                {"include_all_teams": True},
                agent=admin_bot,
                user=admin_ns,
                conversation_id=conv_admin.id,
            )
        )
        assert admin_listed["scope"] == "all_teams"
        assert {i["id"] for i in admin_listed["knowledge_bases"]} == {
            str(kb_a.id),
            str(kb_bob_priv.id),
        }

        su_response = RetrievalResponse(
            results=(
                {
                    "kb_id": str(kb_bob_priv.id),
                    "kb_name": kb_bob_priv.name,
                    "document_id": str(uuid4()),
                    "document_name": "secret.md",
                    "content": "note",
                    "score": 0.9,
                },
            ),
            diagnostics=(),
            timings=(),
        )
        with patch(
            "app.services.colsland_bot_kb.retrieve",
            new=AsyncMock(return_value=su_response),
        ):
            admin_search = json.loads(
                await chat_tools_api.execute_tool_call(
                    "knowledge_search",
                    {"query": "note", "kb_ids": [str(kb_bob_priv.id)]},
                    agent=admin_bot,
                    user=admin_ns,
                    conversation_id=conv_admin.id,
                )
            )
            assert admin_search["contexts"][0]["visibility"] == "private"

        # Asset tool also receives hydrated User model cleanly.
        with patch.object(
            chat_tools_api,
            "_execute_asset_tool",
            new=AsyncMock(return_value=json.dumps({"assets": []})),
        ) as asset_mock:
            asset_res = json.loads(
                await chat_tools_api.execute_tool_call(
                    "list_assets",
                    {},
                    agent=alice_bot,
                    user=alice_ns,
                    conversation_id=conv_a.id,
                )
            )
            assert asset_res == {"assets": []}
            passed_user = asset_mock.await_args.kwargs["user"]
            assert isinstance(passed_user, User)
            assert passed_user.id == alice.id

        # Non-existent user id in SimpleNamespace fails closed with error JSON.
        ghost_id = uuid4()
        ghost_bot = SimpleNamespace(
            id=uuid4(),
            is_colsland_bot=True,
            team_id=None,
            created_by_id=ghost_id,
        )
        ghost_res = json.loads(
            await chat_tools_api.execute_tool_call(
                "list_knowledge_bases",
                {},
                agent=ghost_bot,  # type: ignore[arg-type]
                user=SimpleNamespace(id=ghost_id, locale="zh"),
                conversation_id=conv_a.id,
            )
        )
        assert "error" in ghost_res

        # Direct service calls hydrate SimpleNamespace and reject missing/unknown ids.
        direct_list = json.loads(
            await execute_colsland_bot_list_kbs({}, user=alice_ns)  # type: ignore[arg-type]
        )
        assert [i["id"] for i in direct_list["knowledge_bases"]] == [str(kb_a.id)]
        assert "error" in json.loads(
            await execute_colsland_bot_list_kbs(
                {},
                user=SimpleNamespace(id=None),  # type: ignore[arg-type]
            )
        )
        assert "error" in json.loads(
            await execute_colsland_bot_knowledge_search(
                {"query": "hello"},
                user=SimpleNamespace(id=None),  # type: ignore[arg-type]
            )
        )
        with patch(
            "app.services.colsland_bot_kb.retrieve",
            new=AsyncMock(return_value=su_response),
        ):
            direct_search = json.loads(
                await execute_colsland_bot_knowledge_search(
                    {"query": "note", "kb_ids": [str(kb_bob_priv.id)]},
                    user=admin_ns,  # type: ignore[arg-type]
                )
            )
            assert len(direct_search["contexts"]) == 1
    finally:
        await Tortoise.close_connections()
