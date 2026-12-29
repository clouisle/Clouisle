from __future__ import annotations

import json
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import pytest
from tortoise import Tortoise

from app.api.v1.endpoints import chat as chat_api
from app.api.v1.endpoints import chat_tools as chat_tools_api
from app.core.bot_activity_migration import init_bot_activity_schema
from app.core.timezone import now_utc
from app.models.agent import AgentStatus, Conversation, Message, MessageRole
from app.models.agent_run import (
    AgentRun,
    AgentRunInput,
    AgentRunInputKind,
    AgentRunMode,
    AgentRunStatus,
)
from app.models.bot_activity import (
    BotActivity,
    BotActivityCallbackStatus,
    BotActivityKind,
    BotActivityStatus,
    BotActivityTargetType,
)
from app.models.user import User
from app.schemas.response import BusinessError
from app.services.bot_activity import (
    MAX_ACTIVE_ACTIVITIES_PER_USER,
    BotTimelineInjector,
    build_active_activities_ledger,
    cancel_bot_activity,
    deliver_bot_activity_callbacks,
    dispatch_bot_activity,
    get_owned_bot_activity,
    steer_bot_activity,
    sweep_lost_bot_activities,
    sync_bot_activity_progress,
    sync_bot_activity_terminal,
    sync_bot_activity_waiting,
)
from app.services.colsland_bot import ensure_colsland_bot
from app.services.colsland_bot_coordinator_tools import (
    COORDINATOR_CANCEL_TOOL,
    COORDINATOR_CAPABILITIES_TOOL,
    COORDINATOR_DETAIL_TOOL,
    COORDINATOR_DISPATCH_TOOL,
    COORDINATOR_STEER_TOOL,
    COORDINATOR_TOOL_NAMES,
    execute_coordinator_tool,
)
from app.services.system_prompt import CHAT_MODE, build_system_prompt


async def _init_db() -> None:
    await Tortoise.init(
        db_url="sqlite://:memory:",
        modules={"models": ["app.models"]},
    )
    await Tortoise.generate_schemas()


async def _create_user(username: str) -> User:
    return await User.create(
        id=uuid4(),
        username=username,
        email=f"{username}@example.com",
        hashed_password="x",
        is_active=True,
        locale="zh",
    )


@pytest.mark.anyio
async def test_bot_activity_migration_is_idempotent():
    await _init_db()
    try:
        await init_bot_activity_schema()
        await init_bot_activity_schema()
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_bot_primary_conversation_never_selects_internal_worker():
    await _init_db()
    try:
        alice = await _create_user("alice")
        _bot, bot_agent = await ensure_colsland_bot(alice)
        worker_conv = await Conversation.create(
            id=uuid4(),
            agent_id=bot_agent.id,
            user_id=alice.id,
            title="Internal worker thread",
            is_internal_worker=True,
        )
        # When no primary conversation exists, get_or_create_conversation MUST
        # create a fresh primary thread instead of hijacking worker_conv.
        primary = await chat_api.get_or_create_conversation(
            bot_agent,
            alice,
            None,
            {},
            api_key=None,
        )
        assert primary.id != worker_conv.id
        assert primary.is_internal_worker is False
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_l1_coordinator_vs_l2_worker_tools_and_prompt():
    await _init_db()
    try:
        alice = await _create_user("alice")
        _bot, bot_agent = await ensure_colsland_bot(alice)

        # L1 Coordinator (default, is_internal_worker=False) exposes ONLY slim tools.
        l1_tools = await chat_api.get_agent_tools(bot_agent, user_id=alice.id)
        l1_names = {t["function"]["name"] for t in l1_tools}
        assert COORDINATOR_TOOL_NAMES.issubset(l1_names)
        assert "web_search" not in l1_names
        assert "bash" not in l1_names
        assert "list_knowledge_bases" not in l1_names

        # L2 Worker (is_internal_worker=True) keeps full toolset.
        l2_tools = await chat_api.get_agent_tools(
            bot_agent, user_id=alice.id, is_internal_worker=True
        )
        l2_names = {t["function"]["name"] for t in l2_tools}
        assert "web_search" in l2_names
        assert "bash" in l2_names
        assert COORDINATOR_DISPATCH_TOOL not in l2_names

        # L1 Coordinator system prompt omits sandbox and ask_user instructions.
        l1_prompt = build_system_prompt(
            bot_agent,
            user_locale="en",
            invocation_mode=CHAT_MODE,
            is_bot_coordinator=True,
        )
        l2_prompt = build_system_prompt(
            bot_agent,
            user_locale="en",
            invocation_mode=CHAT_MODE,
            is_bot_coordinator=False,
        )
        assert "ask_user" not in l1_prompt
        assert "ask_user" in l2_prompt
        assert len(l1_prompt) < len(l2_prompt)

        # Bot identity (agent.name) is injected in both L1 and L2 prompts (zh & en),
        # updates dynamically on rename, and does not affect non-bot agents.
        bot_agent.name = "云海"
        l1_zh_prompt = build_system_prompt(
            bot_agent,
            user_locale="zh",
            invocation_mode=CHAT_MODE,
            is_bot_coordinator=True,
        )
        l2_zh_prompt = build_system_prompt(
            bot_agent,
            user_locale="zh",
            invocation_mode=CHAT_MODE,
            is_bot_coordinator=False,
        )
        l1_en_prompt = build_system_prompt(
            bot_agent,
            user_locale="en",
            invocation_mode=CHAT_MODE,
            is_bot_coordinator=True,
        )
        assert "云海" in l1_zh_prompt
        assert "你的名字是" in l1_zh_prompt
        assert "云海" in l2_zh_prompt
        assert 'Your name is "云海"' in l1_en_prompt

        regular_agent = SimpleNamespace(
            id=uuid4(),
            name="Regular Helper",
            is_colsland_bot=False,
            system_prompt="",
            tools_config=[],
            enable_memory=False,
            enable_user_input_request=False,
            enable_citations=False,
            enable_attachments=False,
            rag_mode="off",
        )
        regular_prompt = build_system_prompt(
            regular_agent,
            user_locale="zh",
            invocation_mode=CHAT_MODE,
        )
        assert "Regular Helper" not in regular_prompt
        assert "你的名字是" not in regular_prompt
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_dispatch_dedup_cap_idor_and_ledger():
    await _init_db()
    try:
        alice = await _create_user("alice")
        bob = await _create_user("bob")
        _bot, bot_agent = await ensure_colsland_bot(alice)
        conv = await Conversation.create(
            id=uuid4(),
            agent_id=bot_agent.id,
            user_id=alice.id,
            title="Primary",
            is_internal_worker=False,
        )

        fake_run_ids: list = []

        async def _fake_submit_chat_run(**kwargs):
            run_id = uuid4()
            fake_run_ids.append(run_id)
            run = await AgentRun.create(
                id=run_id,
                agent_id=kwargs["agent_id"],
                conversation_id=kwargs["conversation_id"],
                user_id=alice.id,
                mode=AgentRunMode.SEND,
                status=AgentRunStatus.QUEUED,
            )
            return SimpleNamespace(
                run=run,
                run_id=run_id,
                dispatch=AsyncMock(),
            )

        with (
            patch(
                "app.services.agent_submission.submit_chat_run",
                side_effect=_fake_submit_chat_run,
            ),
            patch(
                "app.services.bot_activity.publish_bot_activity_event",
                new=AsyncMock(),
            ),
            patch(
                "app.services.audit_log.AuditLogService.log",
                new=AsyncMock(),
            ),
        ):
            act1 = await dispatch_bot_activity(
                user=alice,
                bot_conversation_id=conv.id,
                title="Research report",
                instruction="Summarize Q3 metrics",
                idempotency_key="idem-1",
            )
            assert act1.worker_conversation_id is not None
            worker_conv = await Conversation.get(id=act1.worker_conversation_id)
            assert worker_conv.is_internal_worker is True

            # Idempotent replay returns the exact same activity.
            act1_dup = await dispatch_bot_activity(
                user=alice,
                bot_conversation_id=conv.id,
                title="Research report",
                instruction="Summarize Q3 metrics",
                idempotency_key="idem-1",
            )
            assert act1_dup.id == act1.id

            # IDOR: Bob cannot inspect Alice's activity.
            with pytest.raises(BusinessError) as exc_info:
                await get_owned_bot_activity(act1.id, bob.id)
            assert exc_info.value.status_code == 404

            # Active ledger includes act1.
            ledger = await build_active_activities_ledger(alice.id, conv.id)
            assert "Research report" in ledger
            assert str(act1.id) in ledger

            # Fill up to cap, next dispatch returns 429.
            for idx in range(MAX_ACTIVE_ACTIVITIES_PER_USER - 1):
                await dispatch_bot_activity(
                    user=alice,
                    bot_conversation_id=conv.id,
                    title=f"Task {idx}",
                    instruction="Do work",
                )
            with pytest.raises(BusinessError) as cap_exc:
                await dispatch_bot_activity(
                    user=alice,
                    bot_conversation_id=conv.id,
                    title="Overflow",
                    instruction="Too many",
                )
            assert cap_exc.value.status_code == 429
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_steer_cancel_lifecycle_callbacks_and_watchdog():
    await _init_db()
    try:
        alice = await _create_user("alice")
        _bot, bot_agent = await ensure_colsland_bot(alice)
        conv = await Conversation.create(
            id=uuid4(),
            agent_id=bot_agent.id,
            user_id=alice.id,
            title="Primary",
            is_internal_worker=False,
        )
        worker_conv = await Conversation.create(
            id=uuid4(),
            agent_id=bot_agent.id,
            user_id=alice.id,
            title="Worker",
            is_internal_worker=True,
        )
        run = await AgentRun.create(
            id=uuid4(),
            agent_id=bot_agent.id,
            conversation_id=worker_conv.id,
            user_id=alice.id,
            mode=AgentRunMode.SEND,
            status=AgentRunStatus.RUNNING,
        )
        activity = await BotActivity.create(
            id=uuid4(),
            user_id=alice.id,
            bot_conversation_id=conv.id,
            worker_conversation_id=worker_conv.id,
            target_type=BotActivityTargetType.DEFAULT_WORKER,
            target_id=bot_agent.id,
            underlying_run_type="agent_run",
            underlying_run_id=run.id,
            status=BotActivityStatus.QUEUED,
            kind=BotActivityKind.TASK,
            title="Competitor Analysis",
        )

        with (
            patch(
                "app.services.bot_activity.publish_bot_activity_event",
                new=AsyncMock(),
            ),
            patch(
                "app.services.audit_log.AuditLogService.log",
                new=AsyncMock(),
            ),
            patch(
                "app.services.bot_activity._enqueue_callback",
                new=AsyncMock(),
            ),
        ):
            # Progress patch
            await sync_bot_activity_progress(
                run.id,
                status=BotActivityStatus.RUNNING,
                progress_summary="Searching web",
                artifact_refs=[{"filename": "report.pdf", "url": "/files/report.pdf"}],
            )
            activity = await BotActivity.get(id=activity.id)
            assert activity.status == BotActivityStatus.RUNNING
            assert activity.progress_summary == "Searching web"
            assert len(activity.artifact_refs) == 1

            # Waiting approval state
            await sync_bot_activity_waiting(
                run.id, is_approval=True, detail="Approve email"
            )
            activity = await BotActivity.get(id=activity.id)
            assert activity.status == BotActivityStatus.WAITING_APPROVAL

            # Steer running run enqueues AgentRunInput(STEER)
            steer_res = await steer_bot_activity(
                activity_id=activity.id,
                user=alice,
                instruction="Also include Competitor B",
            )
            assert steer_res["mode"] == "steered"
            steer_input = await AgentRunInput.filter(
                run_id=run.id, kind=AgentRunInputKind.STEER
            ).first()
            assert steer_input is not None
            assert steer_input.content == "Also include Competitor B"

            # Terminal sync + coalesced batch callback
            batch_id = uuid4()
            activity.batch_id = batch_id
            await activity.save(update_fields=["batch_id"])

            sib = await BotActivity.create(
                id=uuid4(),
                user_id=alice.id,
                bot_conversation_id=conv.id,
                target_type=BotActivityTargetType.DEFAULT_WORKER,
                status=BotActivityStatus.COMPLETED,
                kind=BotActivityKind.TASK,
                title="Pricing Summary",
                result_summary="Pricing table ready.",
                batch_id=batch_id,
                finished_at=now_utc(),
            )

            # While activity is still active, batch callback waits.
            assert (
                await deliver_bot_activity_callbacks(
                    bot_conversation_id=conv.id, batch_id=batch_id
                )
                == 0
            )

            await sync_bot_activity_terminal(
                run.id,
                status=BotActivityStatus.COMPLETED,
                result_summary="Competitor analysis complete.",
            )
            finished_act = await BotActivity.get(id=activity.id)
            assert finished_act.progress_summary is None

            fake_response = SimpleNamespace(
                content="我已为你汇总好了竞品分析与定价结果，请查看以下重点。",
                model="test-default-model",
                usage=SimpleNamespace(prompt_tokens=120, completion_tokens=30),
            )
            with (
                patch(
                    "app.api.v1.endpoints.chat_helpers.resolve_agent_chat_model",
                    new=AsyncMock(return_value=SimpleNamespace(model_id="test-default-model")),
                ),
                patch(
                    "app.llm.model_manager.chat",
                    new=AsyncMock(return_value=fake_response),
                ) as chat_mock,
                patch(
                    "app.services.auto_notification.AutoNotificationService.send",
                    new=AsyncMock(),
                ) as notify_mock,
            ):
                delivered = await deliver_bot_activity_callbacks(
                    bot_conversation_id=conv.id, batch_id=batch_id
                )
                assert delivered == 2
                assert notify_mock.await_count == 1
                assert chat_mock.await_count == 1
                # Internal handoff message contains both finished task outputs.
                sent_messages = chat_mock.await_args.args[0]
                assert "Competitor Analysis" in sent_messages[-1]["content"]
                assert "Pricing Summary" in sent_messages[-1]["content"]

            activity = await BotActivity.get(id=activity.id)
            sib = await BotActivity.get(id=sib.id)
            assert activity.callback_status == BotActivityCallbackStatus.DELIVERED
            assert sib.callback_status == BotActivityCallbackStatus.DELIVERED
            cb_msg = await Message.get(id=activity.card_message_id)
            assert cb_msg.origin == "task_callback"
            assert cb_msg.content == "我已为你汇总好了竞品分析与定价结果，请查看以下重点。"
            assert cb_msg.model_used == "test-default-model"
            assert cb_msg.token_usage == {"prompt": 120, "completion": 30}
            # Ensure no fake USER handoff message was persisted to the thread.
            assert await Message.filter(conversation_id=conv.id, role=MessageRole.USER).count() == 0

            # Cancel on a queued activity suppresses callback.
            run2 = await AgentRun.create(
                id=uuid4(),
                agent_id=bot_agent.id,
                conversation_id=worker_conv.id,
                user_id=alice.id,
                mode=AgentRunMode.SEND,
                status=AgentRunStatus.QUEUED,
            )
            act2 = await BotActivity.create(
                id=uuid4(),
                user_id=alice.id,
                bot_conversation_id=conv.id,
                underlying_run_type="agent_run",
                underlying_run_id=run2.id,
                status=BotActivityStatus.QUEUED,
                kind=BotActivityKind.TASK,
                title="Cancel me",
            )
            cancelled = await cancel_bot_activity(activity_id=act2.id, user=alice)
            assert cancelled.status == BotActivityStatus.CANCELLED
            assert cancelled.callback_status == BotActivityCallbackStatus.SUPPRESSED

            # Watchdog marks unlinked stale queued activity as failed.
            stale = await BotActivity.create(
                id=uuid4(),
                user_id=alice.id,
                bot_conversation_id=conv.id,
                status=BotActivityStatus.QUEUED,
                kind=BotActivityKind.TASK,
                title="Stuck task",
                heartbeat_at=now_utc() - timedelta(seconds=600),
            )
            reconciled = await sweep_lost_bot_activities(max_age_seconds=180)
            assert reconciled >= 1
            stale = await BotActivity.get(id=stale.id)
            assert stale.status == BotActivityStatus.FAILED
            assert stale.progress_summary is None

            # Self-heal terminal activity whose callback task was dropped.
            from app.core.celery import celery_app

            assert "app.tasks.bot_activity" in celery_app.conf.include
            dropped = await BotActivity.create(
                id=uuid4(),
                user_id=alice.id,
                bot_conversation_id=conv.id,
                status=BotActivityStatus.COMPLETED,
                kind=BotActivityKind.TASK,
                title="Dropped callback task",
                result_summary="Done but callback dropped.",
                callback_status=BotActivityCallbackStatus.PENDING,
                finished_at=now_utc() - timedelta(seconds=60),
            )
            with (
                patch(
                    "app.api.v1.endpoints.chat_helpers.resolve_agent_chat_model",
                    new=AsyncMock(return_value=SimpleNamespace(model_id="test-default-model")),
                ),
                patch(
                    "app.llm.model_manager.chat",
                    new=AsyncMock(side_effect=RuntimeError("LLM temporarily unavailable")),
                ),
                patch(
                    "app.services.auto_notification.AutoNotificationService.send",
                    new=AsyncMock(),
                ),
            ):
                await sweep_lost_bot_activities(max_age_seconds=180)
            dropped = await BotActivity.get(id=dropped.id)
            assert dropped.callback_status == BotActivityCallbackStatus.DELIVERED
            fallback_msg = await Message.get(id=dropped.card_message_id)
            assert "Dropped callback task" in fallback_msg.content
            assert "Done but callback dropped." in fallback_msg.content

            # Continuing a COMPLETED activity reuses the SAME BotActivity and
            # worker_conversation_id in place (never spawns a duplicate "(续)").
            prev_act_id = activity.id
            prev_worker_conv_id = activity.worker_conversation_id
            prev_gen = int(activity.worker_generation or 0)
            count_before = await BotActivity.filter(bot_conversation_id=conv.id).count()
            next_run_id = uuid4()

            async def _fake_continue_submit(**kwargs):
                assert kwargs["conversation_id"] == prev_worker_conv_id
                assert kwargs["chat_in"].message == "再补充一下成本对比"
                new_run = await AgentRun.create(
                    id=next_run_id,
                    agent_id=kwargs["agent_id"],
                    conversation_id=kwargs["conversation_id"],
                    user_id=alice.id,
                    mode=AgentRunMode.SEND,
                    status=AgentRunStatus.QUEUED,
                )
                return SimpleNamespace(
                    run=new_run,
                    run_id=next_run_id,
                    dispatch=AsyncMock(),
                )

            with patch(
                "app.services.agent_submission.submit_chat_run",
                side_effect=_fake_continue_submit,
            ):
                cont_res = await steer_bot_activity(
                    activity_id=prev_act_id,
                    user=alice,
                    instruction="再补充一下成本对比",
                )

            assert cont_res["mode"] == "continued"
            assert cont_res["activity"]["id"] == str(prev_act_id)
            assert (
                await BotActivity.filter(bot_conversation_id=conv.id).count()
                == count_before
            )
            revived = await BotActivity.get(id=prev_act_id)
            assert revived.worker_conversation_id == prev_worker_conv_id
            assert revived.underlying_run_id == next_run_id
            assert revived.status == BotActivityStatus.QUEUED
            assert revived.callback_status == BotActivityCallbackStatus.PENDING
            assert revived.error_message is None
            assert revived.finished_at is None
            assert revived.worker_generation == prev_gen + 1

            # Future proactive trigger reuses BotTimelineInjector cleanly.
            proactive_msg = await BotTimelineInjector.inject_message(
                bot_conversation_id=conv.id,
                user_id=alice.id,
                content="Reminder: 5pm meeting",
                origin="proactive",
            )
            assert proactive_msg.origin == "proactive"
            assert proactive_msg.role == MessageRole.ASSISTANT
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_coordinator_tool_execution_and_chat_tools_guard():
    await _init_db()
    try:
        alice = await _create_user("alice")
        bob = await _create_user("bob")
        _bot, bot_agent = await ensure_colsland_bot(alice)
        conv = await Conversation.create(
            id=uuid4(),
            agent_id=bot_agent.id,
            user_id=alice.id,
            title="Primary",
            is_internal_worker=False,
        )

        # Lookup capabilities works with empty teams
        caps = json.loads(
            await execute_coordinator_tool(
                COORDINATOR_CAPABILITIES_TOOL, {}, user=alice, bot_conversation_id=conv.id
            )
        )
        assert caps == {"agents": [], "workflows": []}

        # Non-owner blocked in chat_tools.execute_tool_call
        denied = json.loads(
            await chat_tools_api.execute_tool_call(
                COORDINATOR_DETAIL_TOOL,
                {"activity_id": str(uuid4())},
                agent=bot_agent,
                user=bob,
                conversation_id=conv.id,
            )
        )
        assert "error" in denied

        # Owner dispatch through chat_tools routes to coordinator executor
        with patch(
            "app.services.bot_activity.dispatch_bot_activity",
            new=AsyncMock(
                return_value=SimpleNamespace(
                    id=uuid4(),
                    status=BotActivityStatus.QUEUED,
                    title="Test",
                    target_type=BotActivityTargetType.DEFAULT_WORKER,
                )
            ),
        ):
            res = json.loads(
                await chat_tools_api.execute_tool_call(
                    COORDINATOR_DISPATCH_TOOL,
                    {"title": "Test", "instruction": "Run check"},
                    agent=bot_agent,
                    user=alice,
                    conversation_id=conv.id,
                )
            )
            assert res["status"] == "queued"

        # Invalid arguments return clean JSON error
        bad = json.loads(
            await execute_coordinator_tool(
                COORDINATOR_STEER_TOOL,
                "{bad-json",
                user=alice,
                bot_conversation_id=conv.id,
            )
        )
        assert "error" in bad

        missing = json.loads(
            await execute_coordinator_tool(
                COORDINATOR_CANCEL_TOOL,
                {},
                user=alice,
                bot_conversation_id=conv.id,
            )
        )
        assert "error" in missing
        assert bot_agent.status == AgentStatus.PUBLISHED
    finally:
        await Tortoise.close_connections()
