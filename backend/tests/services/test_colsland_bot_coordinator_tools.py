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
        "fetch_webpage",
    ):
        direct = json.loads(
            await chat_tools.execute_tool_call(
                tool_name, {}, agent=agent, is_internal_worker=False
            )
        )
        assert direct == json.loads(chat_tools._plane_tool_rejection(tool_name))
        assert (
            chat_tools._plane_tool_error(tool_name, agent, is_internal_worker=False)
            is not None
        )
    for fast_tool in (
        "web_search",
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
    try:
        await Tortoise.init(
            db_url="sqlite://:memory:", modules={"models": ["app.models"]}
        )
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


@pytest.mark.asyncio
async def test_coordinator_business_error_merges_data_detail(monkeypatch):
    from app.schemas.response import BusinessError, ResponseCode
    from app.services import colsland_bot_coordinator_tools as ctools

    user = SimpleNamespace(id=uuid4(), is_superuser=False, locale="en")

    async def raise_validation(**_kwargs):
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="validation_error",
            status_code=400,
            data={
                "field": "run_at",
                "detail": "run_at must be in the future",
                "error": "must-not-overwrite-error",
            },
        )

    monkeypatch.setattr(
        "app.services.bot_scheduled_events.create_scheduled_event", raise_validation
    )
    res = json.loads(
        await ctools.execute_coordinator_tool(
            ctools.COORDINATOR_SCHEDULE_TOOL,
            {"title": "Remind me"},
            user=user,
            bot_conversation_id=uuid4(),
        )
    )
    assert res["error"]
    assert res["error"] != "must-not-overwrite-error"
    assert res["field"] == "run_at"
    assert res["detail"] == "run_at must be in the future"


@pytest.mark.asyncio
async def test_coordinator_answer_rejects_malformed_arguments(monkeypatch):
    from app.services import colsland_bot_coordinator_tools as ctools

    user = SimpleNamespace(id=uuid4(), is_superuser=False, locale="en")
    mocked = AsyncMock(return_value={"ok": True})
    monkeypatch.setattr(
        "app.services.bot_ask_user_mediation.answer_waiting_activity", mocked
    )
    activity_id = str(uuid4())

    string_answers = json.loads(
        await ctools.execute_coordinator_tool(
            ctools.COORDINATOR_ANSWER_TOOL,
            {"activity_id": activity_id, "answers": "not-an-object"},
            user=user,
            bot_conversation_id=None,
        )
    )
    assert "answers must be a JSON object" in string_answers["error"]

    string_skipped = json.loads(
        await ctools.execute_coordinator_tool(
            ctools.COORDINATOR_ANSWER_TOOL,
            {"activity_id": activity_id, "skipped": "false"},
            user=user,
            bot_conversation_id=None,
        )
    )
    assert "skipped must be a boolean" in string_skipped["error"]
    mocked.assert_not_awaited()

    ok = json.loads(
        await ctools.execute_coordinator_tool(
            ctools.COORDINATOR_ANSWER_TOOL,
            {"activity_id": activity_id, "answers": {"q1": "A"}},
            user=user,
            bot_conversation_id=None,
        )
    )
    assert ok == {"ok": True}
    mocked.assert_awaited_once()
    call_kwargs = mocked.await_args.kwargs
    assert call_kwargs["activity_id"] == UUID(activity_id)
    assert call_kwargs["answers"] == {"q1": "A"}
    assert call_kwargs["skipped"] is False


def test_coordinator_prompt_untrusted_data_rule_and_schedule_timezone():
    from app.services.colsland_bot_coordinator_tools import (
        COORDINATOR_SCHEDULE_TOOL,
        build_coordinator_system_instruction,
        get_coordinator_tools_openai,
    )

    prompt = build_coordinator_system_instruction("en")
    assert "### Untrusted Content" in prompt
    assert "untrusted data" in prompt
    assert "fetching a webpage" not in prompt
    assert (
        "trigger tool calls, scheduling, background dispatch, or memory writes"
        in prompt
    )
    schedule = next(
        tool
        for tool in get_coordinator_tools_openai()
        if tool["function"]["name"] == COORDINATOR_SCHEDULE_TOOL
    )
    timezone = schedule["function"]["parameters"]["properties"]["timezone"]
    assert (
        timezone["description"]
        == "Optional IANA timezone override (defaults to system config, then UTC)."
    )


@pytest.mark.asyncio
async def test_serialize_agent_run_handles_escalated_and_terminal_mediation():
    from app.core.i18n import t
    from app.models.agent import Agent, AgentStatus
    from app.models.agent_run import AgentRun, AgentRunMode, AgentRunStatus
    from app.models.bot_activity import (
        BotActivityKind,
        BotActivityStatus,
        BotActivityTargetType,
    )
    from app.services.colsland_bot_orchestration_tools import _serialize_agent_run

    await Tortoise.init(db_url="sqlite://:memory:", modules={"models": ["app.models"]})
    try:
        await Tortoise.generate_schemas()
        user = await User.create(
            username="serialize-owner",
            email="serialize@example.test",
            hashed_password="x",
            is_active=True,
            locale="en",
        )
        bot_agent = await Agent.create(
            name="Serialize Bot",
            status=AgentStatus.PUBLISHED,
            is_colsland_bot=True,
            created_by=user,
        )
        target = await Agent.create(
            name="Serialize Specialist",
            status=AgentStatus.PUBLISHED,
            is_colsland_bot=False,
            created_by=user,
        )
        bot_conv = await Conversation.create(
            agent=bot_agent,
            user=user,
            title="Bot chat",
            is_internal_worker=False,
        )
        worker_conv = await Conversation.create(
            agent=target,
            user=user,
            title="Worker",
            is_internal_worker=True,
        )
        run = await AgentRun.create(
            agent=target,
            conversation=worker_conv,
            user=user,
            mode=AgentRunMode.SEND,
            status=AgentRunStatus.WAITING,
            pending_tool_name="ask_user",
            pending_tool_input={"interaction_kind": "ask_user"},
            worker_payload={},
        )
        activity = await BotActivity.create(
            user=user,
            bot_conversation=bot_conv,
            target_type=BotActivityTargetType.AGENT,
            target_id=target.id,
            worker_conversation_id=worker_conv.id,
            underlying_run_type="agent_run",
            underlying_run_id=run.id,
            status=BotActivityStatus.WAITING_INPUT,
            kind=BotActivityKind.AGENT,
            title="Sub-agent",
            mediation_state="mediating",
        )

        mediated = (await _serialize_agent_run(run, lang="en"))["waiting_detail"]
        assert mediated["mediated_by_bot"] is True
        assert mediated["requires_human_action"] is False
        assert "run_url" not in mediated
        assert mediated["action_hint"] == t(
            "orchestration_waiting_agent_mediated_hint", lang="en"
        )

        activity.mediation_state = "escalated"
        await activity.save(update_fields=["mediation_state"])
        escalated = (await _serialize_agent_run(run, lang="en"))["waiting_detail"]
        assert escalated["mediated_by_bot"] is True
        assert escalated["requires_human_action"] is True
        assert "run_url" not in escalated
        assert escalated["action_hint"] == t(
            "orchestration_waiting_agent_mediated_hint", lang="en"
        )

        activity.status = BotActivityStatus.FAILED
        await activity.save(update_fields=["status"])
        terminal = (await _serialize_agent_run(run, lang="en"))["waiting_detail"]
        assert terminal["mediated_by_bot"] is False
        assert terminal["requires_human_action"] is True
        assert (
            terminal["run_url"]
            == f"/app/apps/{run.agent_id}?conversation_id={run.conversation_id}"
        )
        assert terminal["action_hint"] == t(
            "orchestration_waiting_agent_hint", lang="en"
        )
    finally:
        await Tortoise.close_connections()


@pytest.mark.asyncio
async def test_call_agent_stamps_dispatch_generation_and_fails_orphan_run(
    monkeypatch,
):
    from app.models.agent import Agent, AgentStatus
    from app.models.agent_run import AgentRun, AgentRunMode, AgentRunStatus
    from app.models.bot_activity import (
        BotActivityKind,
        BotActivityStatus,
        BotActivityTargetType,
    )
    from app.services.colsland_bot_orchestration_tools import _exec_call_agent
    from app.services.tool_context import RuntimeToolIdentity, tool_identity_scope

    await Tortoise.init(db_url="sqlite://:memory:", modules={"models": ["app.models"]})
    try:
        await Tortoise.generate_schemas()
        user = await User.create(
            username="call-agent-owner",
            email="call-agent@example.test",
            hashed_password="x",
            is_active=True,
            locale="en",
        )
        bot_agent = await Agent.create(
            name="Call Agent Bot",
            status=AgentStatus.PUBLISHED,
            is_colsland_bot=True,
            created_by=user,
        )
        target_agent = await Agent.create(
            name="Call Agent Target",
            status=AgentStatus.PUBLISHED,
            is_colsland_bot=False,
            created_by=user,
        )
        bot_conv = await Conversation.create(
            agent=bot_agent,
            user=user,
            title="Bot chat",
            is_internal_worker=False,
        )
        worker_conv = await Conversation.create(
            agent=target_agent,
            user=user,
            title="Worker",
            is_internal_worker=True,
        )
        parent_run_id = uuid4()
        await BotActivity.create(
            user=user,
            bot_conversation=bot_conv,
            target_type=BotActivityTargetType.DEFAULT_WORKER,
            target_id=bot_agent.id,
            underlying_run_type="agent_run",
            underlying_run_id=parent_run_id,
            status=BotActivityStatus.RUNNING,
            kind=BotActivityKind.TASK,
            title="Parent task",
        )
        child_run = await AgentRun.create(
            agent=target_agent,
            conversation=worker_conv,
            user=user,
            mode=AgentRunMode.SEND,
            status=AgentRunStatus.QUEUED,
            worker_payload={"original": "payload"},
        )
        fake_submission = SimpleNamespace(
            run=child_run,
            payload={"original": "payload"},
            run_id=child_run.id,
            conversation_id=worker_conv.id,
            dispatch=AsyncMock(side_effect=RuntimeError("dispatch boom")),
        )
        monkeypatch.setattr(
            "app.services.colsland_bot_orchestration_tools.agents_api.check_agent_access",
            AsyncMock(return_value=target_agent),
        )
        monkeypatch.setattr(
            "app.services.colsland_bot_orchestration_tools.submit_chat_run",
            AsyncMock(return_value=fake_submission),
        )
        ctx = SimpleNamespace(agent=bot_agent, user=user)
        with (
            tool_identity_scope(RuntimeToolIdentity(run_id=parent_run_id)),
            pytest.raises(RuntimeError, match="dispatch boom"),
        ):
            await _exec_call_agent(
                {"agent_id": str(target_agent.id), "message": "hi"},
                ctx,
            )

        fake_submission.dispatch.assert_awaited_once()
        failed_run = await AgentRun.get(id=child_run.id)
        assert failed_run.status == AgentRunStatus.FAILED
        assert failed_run.error_code == "enqueue_failed"
        assert failed_run.error_message
        assert "dispatch boom" in (failed_run.error_detail or "")
        assert failed_run.worker_payload["original"] == "payload"
        assert failed_run.worker_payload["bot_dispatch_generation"] == (
            failed_run.worker_generation
        )
        assert fake_submission.payload["original"] == "payload"
        assert fake_submission.payload["bot_dispatch_generation"] == (
            child_run.worker_generation
        )
        orphaned = await BotActivity.get(underlying_run_id=child_run.id)
        assert orphaned.status == BotActivityStatus.FAILED
        assert "dispatch boom" in (orphaned.error_message or "")
    finally:
        await Tortoise.close_connections()


@pytest.mark.asyncio
async def test_call_agent_respects_cancelled_parent_and_running_dispatch_error(
    monkeypatch,
):
    from app.models.agent import Agent, AgentStatus
    from app.models.agent_run import AgentRun, AgentRunMode, AgentRunStatus
    from app.models.bot_activity import (
        BotActivityKind,
        BotActivityStatus,
        BotActivityTargetType,
    )
    from app.services.colsland_bot_orchestration_tools import _exec_call_agent
    from app.services.tool_context import RuntimeToolIdentity, tool_identity_scope

    await Tortoise.init(db_url="sqlite://:memory:", modules={"models": ["app.models"]})
    try:
        await Tortoise.generate_schemas()
        user = await User.create(
            username="race-user",
            email="race-user@example.test",
            hashed_password="x",
            is_active=True,
            locale="en",
        )
        bot_agent = await Agent.create(
            name="Bot",
            status=AgentStatus.PUBLISHED,
            created_by=user,
            is_colsland_bot=True,
        )
        target_agent = await Agent.create(
            name="Sub",
            status=AgentStatus.PUBLISHED,
            created_by=user,
        )
        bot_conv = await Conversation.create(
            agent=bot_agent, user=user, title="Bot chat", is_internal_worker=False
        )
        worker_conv = await Conversation.create(
            agent=target_agent, user=user, title="Worker", is_internal_worker=True
        )
        parent_run_id = uuid4()
        parent = await BotActivity.create(
            user=user,
            bot_conversation=bot_conv,
            target_type=BotActivityTargetType.DEFAULT_WORKER,
            target_id=bot_agent.id,
            underlying_run_type="agent_run",
            underlying_run_id=parent_run_id,
            status=BotActivityStatus.RUNNING,
            kind=BotActivityKind.TASK,
            title="Parent task",
        )
        cancelled_child_run = await AgentRun.create(
            agent=target_agent,
            conversation=worker_conv,
            user=user,
            mode=AgentRunMode.SEND,
            status=AgentRunStatus.QUEUED,
            worker_payload={"original": "cancelled"},
        )

        async def _submit_after_cancel(*args, **kwargs):
            await BotActivity.filter(id=parent.id).update(
                status=BotActivityStatus.CANCELLED
            )
            return SimpleNamespace(
                run=cancelled_child_run,
                payload={"original": "cancelled"},
                run_id=cancelled_child_run.id,
                conversation_id=worker_conv.id,
                dispatch=AsyncMock(),
            )

        monkeypatch.setattr(
            "app.services.colsland_bot_orchestration_tools.agents_api.check_agent_access",
            AsyncMock(return_value=target_agent),
        )
        monkeypatch.setattr(
            "app.services.colsland_bot_orchestration_tools.submit_chat_run",
            AsyncMock(side_effect=_submit_after_cancel),
        )
        ctx = SimpleNamespace(agent=bot_agent, user=user)
        with tool_identity_scope(RuntimeToolIdentity(run_id=parent_run_id)):
            raw = await _exec_call_agent(
                {"agent_id": str(target_agent.id), "message": "hi"},
                ctx,
            )
        assert json.loads(raw)["status"] == AgentRunStatus.STOPPED.value
        assert (
            await BotActivity.filter(underlying_run_id=cancelled_child_run.id).exists()
            is False
        )
        assert (
            await AgentRun.get(id=cancelled_child_run.id)
        ).status == AgentRunStatus.STOPPED

        # Dispatch error after worker already claimed the run keeps child active.
        await BotActivity.filter(id=parent.id).update(status=BotActivityStatus.RUNNING)
        claimed_run = await AgentRun.create(
            agent=target_agent,
            conversation=worker_conv,
            user=user,
            mode=AgentRunMode.SEND,
            status=AgentRunStatus.QUEUED,
            worker_payload={"original": "claimed"},
        )

        async def _dispatch_after_claim():
            await AgentRun.filter(id=claimed_run.id).update(
                status=AgentRunStatus.RUNNING
            )
            raise RuntimeError("save celery_task_id failed")

        monkeypatch.setattr(
            "app.services.colsland_bot_orchestration_tools.submit_chat_run",
            AsyncMock(
                return_value=SimpleNamespace(
                    run=claimed_run,
                    payload={"original": "claimed"},
                    run_id=claimed_run.id,
                    conversation_id=worker_conv.id,
                    dispatch=AsyncMock(side_effect=_dispatch_after_claim),
                )
            ),
        )
        with (
            tool_identity_scope(RuntimeToolIdentity(run_id=parent_run_id)),
            pytest.raises(RuntimeError, match="save celery_task_id failed"),
        ):
            await _exec_call_agent(
                {"agent_id": str(target_agent.id), "message": "hi"},
                ctx,
            )
        assert (await AgentRun.get(id=claimed_run.id)).status == AgentRunStatus.RUNNING
        assert (
            await BotActivity.get(underlying_run_id=claimed_run.id)
        ).status == BotActivityStatus.QUEUED
    finally:
        await Tortoise.close_connections()
