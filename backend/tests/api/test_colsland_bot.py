from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import pytest
from pydantic import ValidationError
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
from app.api.v1.endpoints import embed as embed_api
from app.api.v1.endpoints import users as platform_users_api
from app.api.v1.endpoints.chat_helpers.model_utils import resolve_agent_chat_model
from app.core.init_data import init_colsland_bot_fields
from app.llm.errors import ModelNotFoundError
from app.llm.manager import model_manager
from app.models.agent import Agent, AgentStatus, AgentVisibility, Conversation
from app.models.audit_log import AuditLog
from app.models.colsland import ColslandBot, Project
from app.models.model import Model, ModelProvider, ModelType
from app.models.user import Team, TeamMember, User
from app.schemas.agent import AgentUpdate
from app.schemas.colsland import ColslandBotUpdate
from app.schemas.response import BusinessError, ResponseCode
from app.services.colsland_bot import (
    assert_not_colsland_bot_agent,
    delete_user_colsland_bot,
    ensure_colsland_bot,
)
from app.services.feishu_agent_preferences import (
    available_agents as feishu_available_agents,
)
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
        assert alice_agent.status == AgentStatus.PUBLISHED
        assert alice_agent.visibility == AgentVisibility.PRIVATE
        assert alice_agent.created_by_id == alice.id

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

        # get_public_agent_info falls back to ["text"] when no chat model exists yet.
        info = await chat_api.get_public_agent_info(
            agent_id=alice_agent.id, current_user=alice
        )
        assert info["data"].input_modalities == ["text"]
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
        conv = await Conversation.create(
            id=uuid4(),
            agent_id=alice_initial["data"].agent_id,
            user_id=alice.id,
            title="Personal thread",
        )

        updated = await update_my_colsland_bot(
            data=ColslandBotUpdate(
                name="  Shiying  ",
                description="  Warm audio companion  ",
                system_prompt="  Speak clearly and gently.  ",
                opening_message="  Hey there!  ",
            ),
            request=request,  # type: ignore[arg-type]
            current_user=alice,
        )
        assert updated["data"].name == "Shiying"
        assert updated["data"].description == "Warm audio companion"
        assert updated["data"].system_prompt == "Speak clearly and gently."
        assert updated["data"].opening_message == "Hey there!"
        assert updated["data"].conversation_id == conv.id

        # GET reflects persisted updates.
        fetched = await get_my_colsland_bot(current_user=alice)
        assert fetched["data"].name == "Shiying"
        assert fetched["data"].system_prompt == "Speak clearly and gently."
        assert fetched["data"].opening_message == "Hey there!"

        # Audit log records before/after diff.
        logs = await AuditLog.filter(
            action="update_colsland_bot",
            resource_id=alice_initial["data"].agent_id,
        )
        assert len(logs) == 1
        assert logs[0].changes is not None
        assert logs[0].changes["after"]["name"] == "Shiying"
        assert logs[0].changes["after"]["opening_message"] == "Hey there!"

        # Clearing optional fields via blank strings / None works cleanly.
        cleared = await update_my_colsland_bot(
            data=ColslandBotUpdate(
                description="",
                system_prompt="   ",
                opening_message=None,
            ),
            request=request,  # type: ignore[arg-type]
            current_user=alice,
        )
        assert cleared["data"].name == "Shiying"
        assert cleared["data"].description is None
        assert cleared["data"].system_prompt is None
        assert cleared["data"].opening_message is None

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

        # Blank or None name is rejected by schema validation.
        with pytest.raises(ValidationError):
            ColslandBotUpdate(name="   ")
        with pytest.raises(ValidationError):
            ColslandBotUpdate(name=None)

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
