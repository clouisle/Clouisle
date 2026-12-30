"""Colsland Bot coordinator/worker plane boundaries and source-message handoff."""

from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import UUID, uuid4

import pytest
from tortoise import Tortoise

from app.api.v1.endpoints import chat_tools
from app.llm.types import FunctionCall, ToolCall
from app.models.agent import Conversation, Message, MessageRole
from app.models.bot_activity import BotActivity
from app.models.user import User
from app.services.agent_run_worker import _payload_source_message_id
from app.services.colsland_bot import ensure_colsland_bot
from app.services.harness_runtime import AgentLoop, AgentLoopContext


def _schema(name: str) -> dict:
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": name,
            "parameters": {"type": "object", "properties": {}},
        },
    }


def _call(name: str, call_id: str = "call-1") -> ToolCall:
    return ToolCall(
        id=call_id,
        function=FunctionCall(name=name, arguments="{}"),
    )


def _context(
    *,
    tools: list[str],
    is_internal_worker: bool,
    runner,
    source_message_id: UUID | None = None,
) -> AgentLoopContext:
    user_id = uuid4()
    return AgentLoopContext(
        agent=SimpleNamespace(
            id=uuid4(),
            team_id=None,
            is_colsland_bot=True,
            created_by_id=user_id,
        ),
        conversation=SimpleNamespace(id=uuid4(), is_internal_worker=is_internal_worker),
        user=SimpleNamespace(id=user_id, locale="en"),
        user_message="do the task",
        model_id="m",
        tokenizer_model_id=None,
        model_provider="p",
        model_context_limit=100_000,
        model_max_output_tokens=1_000,
        model_used="m",
        max_iterations=1,
        streaming=False,
        working_history_override=[],
        round_id=uuid4(),
        tools=[_schema(name) for name in tools],
        source_message_id=source_message_id,
        enforce_tool_scope=True,
        execute_tool_call=runner,
        formatter=None,
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "fabricated", ["platform_list_teams", "bash", "generate_image"]
)
async def test_l1_fabricated_platform_and_builtin_calls_are_rejected(fabricated):
    runner = AsyncMock(return_value="should-not-run")
    loop = AgentLoop(
        _context(
            tools=["dispatch_activity", "lookup_capabilities"],
            is_internal_worker=False,
            runner=runner,
        )
    )

    _sse, _result_sse, _media, record = await loop._execute_one_tool(
        tc=_call(fabricated), image_pool=[], image_inventory=[]
    )

    runner.assert_not_awaited()
    assert json.loads(record["display_result"])["error"]


@pytest.mark.asyncio
async def test_l2_worker_coordinator_only_call_is_rejected():
    runner = AsyncMock(return_value="should-not-run")
    loop = AgentLoop(
        _context(
            tools=["knowledge_search", "platform_list_teams", "web_search"],
            is_internal_worker=True,
            runner=runner,
        )
    )

    _sse, _result_sse, _media, record = await loop._execute_one_tool(
        tc=_call("dispatch_activity"), image_pool=[], image_inventory=[]
    )

    runner.assert_not_awaited()
    assert json.loads(record["display_result"])["error"]

    direct = json.loads(
        await chat_tools.execute_tool_call(
            "dispatch_activity",
            {},
            agent=SimpleNamespace(is_colsland_bot=True, team_id=None),
            is_internal_worker=True,
        )
    )
    assert direct["error"]


@pytest.mark.asyncio
async def test_l1_direct_plane_guard_rejects_platform_and_builtin():
    agent = SimpleNamespace(is_colsland_bot=True, team_id=None)
    for tool_name in (
        "platform_list_teams",
        "bash",
        "write",
        "artifact",
        "generate_image",
    ):
        direct = json.loads(
            await chat_tools.execute_tool_call(
                tool_name, {}, agent=agent, is_internal_worker=False
            )
        )
        assert direct["error"]
    for fast_tool in (
        "web_search",
        "fetch_webpage",
        "get_current_time",
        "knowledge_search",
        "list_knowledge_bases",
    ):
        assert (
            chat_tools._plane_tool_error(fast_tool, agent, is_internal_worker=False)
            is None
        )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("is_internal_worker", "tool_name"),
    [(False, "dispatch_activity"), (True, "knowledge_search")],
)
async def test_provider_forwards_source_message_and_plane(
    is_internal_worker, tool_name
):
    source_message_id = uuid4()
    seen: dict = {}

    async def runner(name, arguments, **kwargs):
        seen.update(name=name, kwargs=kwargs)
        return "ok"

    loop = AgentLoop(
        _context(
            tools=[tool_name, "ask_user"],
            is_internal_worker=is_internal_worker,
            runner=runner,
            source_message_id=source_message_id,
        )
    )
    _sse, _result_sse, _media, record = await loop._execute_one_tool(
        tc=_call(tool_name), image_pool=[], image_inventory=[]
    )

    assert record["display_result"] == "ok"
    assert seen["name"] == tool_name
    assert seen["kwargs"]["source_message_id"] == source_message_id
    assert seen["kwargs"]["is_internal_worker"] is is_internal_worker


def test_payload_source_message_id_prefers_payload_then_run():
    payload_id = uuid4()
    run_id = uuid4()
    run = SimpleNamespace(source_message_id=run_id)

    assert _payload_source_message_id(
        {"source_message_id": str(payload_id)}, run
    ) == str(payload_id)
    assert _payload_source_message_id({}, run) == str(run_id)
    assert _payload_source_message_id({}, SimpleNamespace(source_message_id=None)) is (
        None
    )


@pytest.mark.asyncio
async def test_coordinator_dispatch_stores_source_message_and_transfers_attachments(
    monkeypatch,
):
    from app.services import agent_submission, audit_log, bot_activity

    await Tortoise.init(db_url="sqlite://:memory:", modules={"models": ["app.models"]})
    try:
        await Tortoise.generate_schemas()
        user = await User.create(
            id=uuid4(),
            username="coordinator-owner",
            email="coordinator@example.test",
            hashed_password="x",
            is_active=True,
            locale="zh",
        )
        _bot, bot_agent = await ensure_colsland_bot(user)
        primary = await Conversation.create(
            id=uuid4(),
            agent_id=bot_agent.id,
            user_id=user.id,
            title="Bot chat",
            is_internal_worker=False,
        )
        image_asset_id = uuid4()
        file_asset_id = uuid4()
        source_message = await Message.create(
            id=uuid4(),
            conversation_id=primary.id,
            role=MessageRole.USER,
            content="please analyze these",
            images=[
                {
                    "asset_id": str(image_asset_id),
                    "asset_ref": "primary-image-ref",
                    "type": "image_url",
                    "url": "https://example.test/image.png",
                }
            ],
            file_urls=[
                {
                    "asset_id": str(file_asset_id),
                    "asset_ref": "primary-file-ref",
                    "filename": "report.pdf",
                    "url": "https://example.test/report.pdf",
                    "size": 12,
                    "mime_type": "application/pdf",
                }
            ],
        )
        captured: dict = {}

        async def fake_submit_chat_run(**kwargs):
            captured["chat_in"] = kwargs["chat_in"]
            return SimpleNamespace(run_id=uuid4(), dispatch=AsyncMock())

        monkeypatch.setattr(agent_submission, "submit_chat_run", fake_submit_chat_run)
        monkeypatch.setattr(bot_activity, "publish_bot_activity_event", AsyncMock())
        monkeypatch.setattr(audit_log.AuditLogService, "log", AsyncMock())

        raw = await chat_tools.execute_tool_call(
            "dispatch_activity",
            {"title": "Analyze files", "instruction": "summarize these"},
            agent=bot_agent,
            user=user,
            conversation_id=primary.id,
            source_message_id=source_message.id,
            is_internal_worker=False,
        )
        result = json.loads(raw)
        activity = await BotActivity.get(id=UUID(result["activity_id"]))

        assert activity.source_message_id == source_message.id
        worker_conv = await Conversation.get(id=activity.worker_conversation_id)
        assert worker_conv.is_internal_worker is True

        chat_in = captured["chat_in"]
        assert len(chat_in.images) == 1
        assert chat_in.images[0].asset_id == image_asset_id
        assert chat_in.images[0].asset_ref is None
        assert len(chat_in.file_urls) == 1
        assert chat_in.file_urls[0].asset_id == file_asset_id
        assert chat_in.file_urls[0].filename == "report.pdf"
        assert chat_in.file_urls[0].asset_ref is None
    finally:
        await Tortoise.close_connections()


@pytest.mark.asyncio
async def test_coordinator_tool_validation_and_error_branches(monkeypatch):
    from app.schemas.response import BusinessError, ResponseCode
    from app.services import colsland_bot_coordinator_tools as ctools

    user = SimpleNamespace(id=uuid4(), is_superuser=False, locale="en")
    for tool_name, args, expected in (
        (ctools.COORDINATOR_ANSWER_TOOL, {}, "activity_id is required"),
        (ctools.COORDINATOR_CANCEL_TOOL, {}, "activity_id is required"),
        (ctools.COORDINATOR_DETAIL_TOOL, {}, "activity_id is required"),
        (ctools.COORDINATOR_SCHEDULE_TOOL, {"title": "x"}, "Missing bot conversation"),
        (ctools.COORDINATOR_CANCEL_SCHEDULE_TOOL, {}, "event_id is required"),
        ("nonexistent_coord_tool", {}, "Unknown coordinator tool"),
    ):
        res = json.loads(
            await ctools.execute_coordinator_tool(
                tool_name,
                args,
                user=user,
                bot_conversation_id=None,
            )
        )
        assert expected in res["error"]

    monkeypatch.setattr(
        "app.services.bot_activity.cancel_bot_activity",
        AsyncMock(
            side_effect=BusinessError(
                code=ResponseCode.NOT_FOUND, msg_key="not_found", status_code=404
            )
        ),
    )
    biz_err = json.loads(
        await ctools.execute_coordinator_tool(
            ctools.COORDINATOR_CANCEL_TOOL,
            {"activity_id": str(uuid4())},
            user=user,
            bot_conversation_id=uuid4(),
        )
    )
    assert biz_err["error"]

    monkeypatch.setattr(
        "app.services.bot_activity.cancel_bot_activity",
        AsyncMock(side_effect=RuntimeError("unexpected boom")),
    )
    gen_err = json.loads(
        await ctools.execute_coordinator_tool(
            ctools.COORDINATOR_CANCEL_TOOL,
            {"activity_id": str(uuid4())},
            user=user,
            bot_conversation_id=uuid4(),
        )
    )
    assert "unexpected boom" in gen_err["error"]

    # lookup_capabilities branches: superuser with keyword, and non-superuser with no teams.
    await Tortoise.init(db_url="sqlite://:memory:", modules={"models": ["app.models"]})
    try:
        await Tortoise.generate_schemas()
        owner = await User.create(
            id=uuid4(),
            username="cap-owner",
            email="cap-owner@example.test",
            hashed_password="x",
            is_active=True,
            is_superuser=True,
            locale="en",
        )
        member = await User.create(
            id=uuid4(),
            username="cap-member",
            email="cap-member@example.test",
            hashed_password="x",
            is_active=True,
            is_superuser=False,
            locale="en",
        )
        su_res = json.loads(
            await ctools.execute_coordinator_tool(
                ctools.COORDINATOR_CAPABILITIES_TOOL,
                {"query": "missing"},
                user=owner,
                bot_conversation_id=None,
            )
        )
        assert su_res == {"agents": [], "workflows": []}
        mem_res = json.loads(
            await ctools.execute_coordinator_tool(
                ctools.COORDINATOR_CAPABILITIES_TOOL,
                {},
                user=member,
                bot_conversation_id=None,
            )
        )
        assert mem_res == {"agents": [], "workflows": []}
    finally:
        await Tortoise.close_connections()
