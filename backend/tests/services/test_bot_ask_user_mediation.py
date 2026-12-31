"""Unit and integration tests for Colsland Bot ask_user mediation layer."""

from __future__ import annotations

import asyncio
import json
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import pytest
from tortoise import Tortoise

from app.core.timezone import now_utc
from app.models.agent import (
    Agent,
    AgentStatus,
    Conversation,
    Message,
    MessageRole,
    MessageRoundRole,
)
from app.models.agent_run import AgentRun, AgentRunMode, AgentRunStatus
from app.models.bot_activity import (
    BotActivity,
    BotActivityCallbackStatus,
    BotActivityKind,
    BotActivityStatus,
    BotActivityTargetType,
)
from app.models.user import User
from app.schemas.response import BusinessError
from app.services import bot_ask_user_mediation as mediation
from app.services.bot_activity import (
    build_active_activities_ledger,
    resolve_pending_interaction_for_activity,
    sweep_lost_bot_activities,
    sync_bot_activity_terminal,
    sync_bot_activity_waiting,
)
from app.services.colsland_bot_coordinator_tools import (
    COORDINATOR_ANSWER_TOOL,
    execute_coordinator_tool,
)


async def _init_db() -> None:
    await Tortoise.init(
        db_url="sqlite://:memory:",
        modules={"models": ["app.models"]},
    )
    await Tortoise.generate_schemas()


@pytest.mark.anyio
async def test_watchdog_recovers_a_waiting_question_with_no_celery_event():
    await _init_db()
    try:
        _, _, _, _, run, activity, call_id = await _create_fixture()
        await BotActivity.filter(id=activity.id).update(
            updated_at=now_utc() - timedelta(minutes=5)
        )
        with (
            patch(
                "app.services.agent_run_store.is_run_lock_owner",
                new=AsyncMock(side_effect=[True, False]),
            ),
            patch.object(
                mediation, "enqueue_ask_user_mediation", new=AsyncMock()
            ) as enqueue,
        ):
            await sweep_lost_bot_activities()
            enqueue.assert_not_awaited()
            await sweep_lost_bot_activities()
            enqueue.assert_awaited_once_with(
                activity_id=activity.id, run_id=run.id, tool_call_id=call_id
            )
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
@pytest.mark.parametrize("leased", [False, True])
async def test_mediation_retries_an_unfinished_claim(leased):
    await _init_db()
    try:
        _, _, _, conv, run, activity, call_id = await _create_fixture(
            question_text="Delete the records?"
        )
        kwargs = dict(activity_id=activity.id, run_id=run.id, tool_call_id=call_id)
        if leased:
            await BotActivity.filter(id=activity.id).update(
                mediation_state="mediating",
                last_mediated_tool_call_id=call_id,
                mediation_lease_until=now_utc() + timedelta(minutes=1),
            )
            assert (await mediation.mediate_bot_ask_user(**kwargs))[
                "outcome"
            ] == "mediation_busy"
            await BotActivity.filter(id=activity.id).update(
                mediation_lease_until=now_utc() - timedelta(seconds=1)
            )
        else:
            with patch.object(
                Message,
                "create",
                new=AsyncMock(side_effect=OSError("temporary write failure")),
            ):
                with pytest.raises(OSError, match="temporary write failure"):
                    await mediation.mediate_bot_ask_user(**kwargs)
            await activity.refresh_from_db()
            assert activity.mediation_state == "mediating"
            assert activity.mediation_lease_until is None

        assert (await mediation.mediate_bot_ask_user(**kwargs))[
            "outcome"
        ] == "escalated"
        assert (
            await Message.filter(
                conversation_id=conv.id, origin="task_question"
            ).count()
            == 1
        )
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_watchdog_dispatches_a_committed_answer_after_worker_loss():
    from app.services.agent_run_store import claim_queued_run
    from app.services.agent_run_worker import run_agent_round

    await _init_db()
    try:
        user, _, _, _, run, activity, call_id = await _create_fixture()
        with patch(
            "app.services.agent_submission.dispatch_run",
            new=AsyncMock(side_effect=KeyboardInterrupt),
        ):
            with pytest.raises(KeyboardInterrupt):
                await mediation.answer_waiting_activity(
                    activity_id=activity.id, user=user, answers={"format": "PDF"}
                )
        await run.refresh_from_db()
        assert run.status == AgentRunStatus.QUEUED
        assert run.pending_tool_call_id is None
        assert (
            await Message.filter(
                conversation_id=run.conversation_id,
                tool_call_id=call_id,
                role=MessageRole.TOOL,
            ).count()
            == 1
        )
        await AgentRun.filter(id=run.id).update(
            updated_at=now_utc() - timedelta(minutes=5)
        )

        with patch(
            "app.services.agent_submission.dispatch_run", new=AsyncMock()
        ) as dispatch:
            await sweep_lost_bot_activities()
        dispatch.assert_awaited_once()
        payload, queued_run = dispatch.await_args.args
        assert queued_run.id == run.id
        generation = payload["bot_dispatch_generation"]
        assert await claim_queued_run(run.id, expected_generation=generation)
        assert (await run_agent_round({**payload, "run_id": str(run.id)}))[
            "status"
        ] == "running"

        await AgentRun.filter(id=run.id).update(
            status=AgentRunStatus.QUEUED, worker_generation=generation + 2
        )
        assert (await run_agent_round({**payload, "run_id": str(run.id)}))[
            "status"
        ] == "queued"
        await run.refresh_from_db()
        assert run.worker_generation == generation + 2
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
@pytest.mark.parametrize("winner", ["answer", "cancel", "new_claim"])
async def test_escalation_does_not_write_a_question_after_losing_its_claim(winner):
    from app.services.bot_activity import BotTimelineInjector

    await _init_db()
    try:
        user, _, _, conv, run, activity, call_id = await _create_fixture(
            question_text="Delete the records?"
        )
        inject = BotTimelineInjector.inject_message

        async def race_before_question(**message):
            if winner == "answer":
                await mediation.answer_waiting_activity(
                    activity_id=activity.id, user=user, answers={"format": "PDF"}
                )
            elif winner == "cancel":
                await BotActivity.filter(id=activity.id).update(
                    status=BotActivityStatus.CANCELLED
                )
            else:
                await BotActivity.filter(id=activity.id).update(
                    mediation_lease_until=now_utc() + timedelta(minutes=2)
                )
            return await inject(**message)

        with (
            patch.object(BotTimelineInjector, "inject_message", race_before_question),
            patch("app.services.agent_submission.dispatch_run", new=AsyncMock()),
        ):
            result = await mediation.mediate_bot_ask_user(
                activity_id=activity.id, run_id=run.id, tool_call_id=call_id
            )
        assert result["outcome"] == (
            "already_consumed" if winner == "answer" else "stale_claim"
        )
        assert not await Message.exists(conversation_id=conv.id, origin="task_question")
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
@pytest.mark.parametrize("automated", [False, True])
async def test_answer_commits_activity_before_next_round_can_park(automated):
    await _init_db()
    try:
        user, bot_agent, _, _, run, activity, call_id = await _create_fixture()
        answers = {"format": "Markdown"}

        async def dispatch_and_park_next_question(_payload, resumed):
            await activity.refresh_from_db()
            assert activity.status == BotActivityStatus.RUNNING
            assert activity.mediation_history[-1]["tool_call_id"] == call_id
            await AgentRun.filter(id=resumed.id).update(
                status=AgentRunStatus.WAITING,
                pending_tool_name="ask_user",
                pending_tool_call_id="next-question",
                pending_tool_input=_sample_questions(),
            )
            await sync_bot_activity_waiting(
                resumed.id, is_approval=False, detail="Second question"
            )

        with (
            patch(
                "app.services.agent_submission.dispatch_run",
                dispatch_and_park_next_question,
            ),
            patch.object(mediation, "enqueue_ask_user_mediation", new=AsyncMock()),
            patch(
                "app.services.colsland_bot.ensure_colsland_bot",
                new=AsyncMock(return_value=(None, bot_agent)),
            ),
            patch(
                "app.api.v1.endpoints.chat_helpers.resolve_agent_chat_model",
                new=AsyncMock(return_value=SimpleNamespace(model_id="test")),
            ),
            patch(
                "app.llm.model_manager.chat",
                new=AsyncMock(
                    return_value=SimpleNamespace(
                        content=json.dumps(
                            {
                                "action": "auto_answer",
                                "confidence": 1,
                                "answers": answers,
                            }
                        )
                    )
                ),
            ),
        ):
            if automated:
                outcome = await mediation.mediate_bot_ask_user(
                    activity_id=activity.id, run_id=run.id, tool_call_id=call_id
                )
                assert outcome["outcome"] == "auto_answered"
            else:
                await mediation.answer_waiting_activity(
                    activity_id=activity.id, user=user, answers=answers
                )
        await activity.refresh_from_db()
        assert activity.status == BotActivityStatus.WAITING_INPUT
        assert activity.progress_summary == "Second question"
        await run.refresh_from_db()
        assert run.pending_tool_call_id == "next-question"
    finally:
        await Tortoise.close_connections()


def _sample_questions(text: str = "Which output format do you prefer?") -> dict:
    return {
        "questions": [
            {
                "id": "format",
                "question": text,
                "options": ["Markdown", "PDF"],
                "required": True,
            }
        ]
    }


async def _create_fixture(*, question_text: str = "Which output format do you prefer?"):
    suffix = uuid4().hex[:8]
    user = await User.create(
        username=f"med_user_{suffix}",
        email=f"med_{suffix}@example.com",
        hashed_password="x",
        locale="zh",
    )
    bot_agent = await Agent.create(
        name=f"Bot {suffix}",
        status=AgentStatus.PUBLISHED,
        is_colsland_bot=True,
        created_by=user,
    )
    target_agent = await Agent.create(
        name=f"Specialist {suffix}",
        status=AgentStatus.PUBLISHED,
        is_colsland_bot=False,
        enable_user_input_request=True,
        created_by=user,
    )
    bot_conv = await Conversation.create(
        agent=bot_agent,
        user=user,
        title="Bot main chat",
        is_internal_worker=False,
    )
    worker_conv = await Conversation.create(
        agent=target_agent,
        user=user,
        title="Sub task",
        is_internal_worker=True,
    )
    await Message.create(
        conversation=bot_conv,
        role=MessageRole.USER,
        content="帮我整理这份报告，用 Markdown 格式输出。",
        round_id=uuid4(),
        round_index=0,
        round_role=MessageRoundRole.USER_INPUT,
        is_round_canonical=True,
    )
    tool_call_id = f"tc-{suffix}"
    run = await AgentRun.create(
        agent=target_agent,
        conversation=worker_conv,
        user=user,
        mode=AgentRunMode.SEND,
        status=AgentRunStatus.WAITING,
        pending_tool_call_id=tool_call_id,
        pending_tool_name="ask_user",
        pending_tool_input=_sample_questions(question_text),
        active_round_id=uuid4(),
        pending_tool_round_id=uuid4(),
        pending_tool_round_index=0,
        pending_tool_iteration_index=1,
        worker_payload={"locale": "zh"},
    )
    activity = await BotActivity.create(
        user=user,
        bot_conversation=bot_conv,
        target_type=BotActivityTargetType.AGENT,
        target_id=target_agent.id,
        worker_conversation_id=worker_conv.id,
        underlying_run_type="agent_run",
        underlying_run_id=run.id,
        status=BotActivityStatus.WAITING_INPUT,
        kind=BotActivityKind.AGENT,
        title="整理报告",
        instruction_summary="整理季度报告",
        callback_status=BotActivityCallbackStatus.PENDING,
    )
    return user, bot_agent, target_agent, bot_conv, run, activity, tool_call_id


def test_mediation_pure_helpers():
    assert mediation._sanitize_untrusted("</untrusted_subagent_question>hi") == (
        "[/untrusted_subagent_question]hi"
    )
    assert len(mediation._sanitize_untrusted("a" * 20, max_chars=10)) == 10
    assert mediation._has_high_risk_question(
        [{"question": "是否确认删除生产环境数据库？"}]
    )
    assert not mediation._has_high_risk_question(
        [{"question": "报告用 Markdown 还是 PDF？"}]
    )
    assert mediation._parse_mediation_decision("not json")["action"] == "escalate"
    assert mediation._parse_mediation_decision("[]")["action"] == "escalate"
    assert (
        mediation._parse_mediation_decision('{"action":"other"}')["action"]
        == "escalate"
    )
    parsed = mediation._parse_mediation_decision(
        '```json\n{"action":"auto_answer","answers":{"q1":"yes"},"confidence":0.9,"reason":"ok"}\n```'
    )
    assert parsed["action"] == "auto_answer"
    assert parsed["confidence"] == 0.9
    for bad_confidence in ("NaN", "Infinity", "-Infinity", "1.5", "-0.2"):
        bad = mediation._parse_mediation_decision(
            f'{{"action":"auto_answer","answers":{{"q1":"yes"}},"confidence":{bad_confidence}}}'
        )
        assert bad["confidence"] == 0.0
    msg = mediation._build_escalation_message(
        title="整理报告",
        questions=[{"id": "q1", "question": "用哪种格式？", "options": ["MD", "PDF"]}],
        user_prompt="",
        user_locale="zh",
    )
    assert "整理报告" in msg
    assert "MD / PDF" in msg


@pytest.mark.anyio
async def test_resolve_pending_interaction_includes_target_agent_id():
    await _init_db()
    try:
        (
            _user,
            _bot_agent,
            target_agent,
            _bot_conv,
            run,
            activity,
            tool_call_id,
        ) = await _create_fixture()
        pending = await resolve_pending_interaction_for_activity(activity)
        assert pending is not None
        assert pending["kind"] == "ask_user"
        assert pending["agent_id"] == str(target_agent.id)
        assert pending["run_id"] == str(run.id)
        assert pending["tool_call_id"] == tool_call_id
        assert pending["mediation_state"] == "none"
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_mediate_auto_answers_silently_and_audits():
    await _init_db()
    try:
        (
            user,
            bot_agent,
            _target_agent,
            bot_conv,
            run,
            activity,
            tool_call_id,
        ) = await _create_fixture()
        llm_reply = SimpleNamespace(
            content=json.dumps(
                {
                    "action": "auto_answer",
                    "answers": {"format": "Markdown"},
                    "confidence": 0.95,
                    "reason": "用户首条消息已明确要求 Markdown",
                    "user_prompt": "",
                },
                ensure_ascii=False,
            )
        )
        fake_model = SimpleNamespace(model_id="test-model")
        with (
            patch(
                "app.services.colsland_bot.ensure_colsland_bot",
                new=AsyncMock(return_value=(None, bot_agent)),
            ),
            patch(
                "app.api.v1.endpoints.chat_helpers.resolve_agent_chat_model",
                new=AsyncMock(return_value=fake_model),
            ),
            patch(
                "app.llm.model_manager.chat",
                new=AsyncMock(return_value=llm_reply),
            ),
            patch(
                "app.services.agent_submission.dispatch_run",
                new=AsyncMock(),
            ) as mock_dispatch,
            patch(
                "app.services.audit_log.AuditLogService.log",
                new=AsyncMock(),
            ) as mock_audit,
            patch(
                "app.services.bot_activity.publish_bot_activity_event",
                new=AsyncMock(),
            ),
        ):
            result = await mediation.mediate_bot_ask_user(
                activity_id=activity.id,
                run_id=run.id,
                tool_call_id=tool_call_id,
            )

        assert result["outcome"] == "auto_answered"
        assert result["auto_answer_count"] == 1
        mock_dispatch.assert_awaited_once()
        mock_audit.assert_awaited_once()
        assert mock_audit.await_args.kwargs["action"] == "bot_proxy_answer_ask_user"
        assert mock_audit.await_args.kwargs["metadata"]["source"] == "bot_proxy"

        refreshed_activity = await BotActivity.get(id=activity.id)
        assert refreshed_activity.status == BotActivityStatus.RUNNING
        assert refreshed_activity.mediation_state == "auto_answered"
        assert refreshed_activity.auto_answer_count == 1
        assert len(refreshed_activity.mediation_history) == 1
        assert refreshed_activity.mediation_history[0]["action"] == "auto_answer"

        # Silent auto-answer must NOT inject a message into the primary Bot chat.
        question_msgs = await Message.filter(
            conversation_id=bot_conv.id, origin="task_question"
        ).count()
        assert question_msgs == 0

        refreshed_run = await AgentRun.get(id=run.id)
        assert refreshed_run.status == AgentRunStatus.QUEUED
        tool_msg = await Message.filter(
            conversation_id=refreshed_run.conversation_id,
            role=MessageRole.TOOL,
            tool_call_id=tool_call_id,
        ).first()
        assert tool_msg is not None
        assert json.loads(tool_msg.content) == {"answers": {"format": "Markdown"}}
        assert json.loads(
            refreshed_run.worker_payload["resume_tool_result"]["result"]
        ) == {"answers": {"format": "Markdown"}}
        assert (
            refreshed_run.worker_payload["history_override"][-1]["tool_call_id"]
            == tool_call_id
        )
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_mediate_escalates_high_risk_without_calling_llm():
    await _init_db()
    try:
        (
            _user,
            _bot_agent,
            _target_agent,
            bot_conv,
            run,
            activity,
            tool_call_id,
        ) = await _create_fixture(question_text="是否确认删除生产环境的所有旧记录？")
        with (
            patch("app.llm.model_manager.chat", new=AsyncMock()) as mock_llm,
            patch(
                "app.services.bot_activity.publish_bot_activity_event",
                new=AsyncMock(),
            ),
        ):
            result = await mediation.mediate_bot_ask_user(
                activity_id=activity.id,
                run_id=run.id,
                tool_call_id=tool_call_id,
            )

        assert result["outcome"] == "escalated"
        assert result["reason"] == "high_risk_or_sensitive_question"
        mock_llm.assert_not_awaited()

        refreshed = await BotActivity.get(id=activity.id)
        assert refreshed.status == BotActivityStatus.WAITING_INPUT
        assert refreshed.mediation_state == "escalated"
        assert refreshed.mediation_history[0]["action"] == "escalate"

        injected = await Message.filter(
            conversation_id=bot_conv.id, origin="task_question"
        ).all()
        assert len(injected) == 1
        assert injected[0].linked_activity_id == activity.id

        ledger = await build_active_activities_ledger(refreshed.user_id, bot_conv.id)
        assert "pending_questions=[format:" in ledger
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_mediate_escalates_when_max_auto_answers_reached():
    await _init_db()
    try:
        (
            _user,
            _bot_agent,
            _target_agent,
            bot_conv,
            run,
            activity,
            tool_call_id,
        ) = await _create_fixture()
        activity.auto_answer_count = mediation.MAX_AUTO_ANSWERS_PER_ACTIVITY
        await activity.save(update_fields=["auto_answer_count"])

        with (
            patch("app.llm.model_manager.chat", new=AsyncMock()) as mock_llm,
            patch(
                "app.services.bot_activity.publish_bot_activity_event",
                new=AsyncMock(),
            ),
        ):
            result = await mediation.mediate_bot_ask_user(
                activity_id=activity.id,
                run_id=run.id,
                tool_call_id=tool_call_id,
            )

        assert result["outcome"] == "escalated"
        assert result["reason"] == "max_auto_answers_reached"
        mock_llm.assert_not_awaited()
        assert (
            await Message.filter(
                conversation_id=bot_conv.id, origin="task_question"
            ).count()
            == 1
        )
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_coordinator_answer_activity_resumes_waiting_run():
    await _init_db()
    try:
        (
            user,
            _bot_agent,
            _target_agent,
            bot_conv,
            run,
            activity,
            _tool_call_id,
        ) = await _create_fixture()
        with (
            patch(
                "app.services.agent_submission.dispatch_run",
                new=AsyncMock(),
            ) as mock_dispatch,
            patch(
                "app.services.audit_log.AuditLogService.log",
                new=AsyncMock(),
            ) as mock_audit,
            patch(
                "app.services.bot_activity.publish_bot_activity_event",
                new=AsyncMock(),
            ),
        ):
            raw = await execute_coordinator_tool(
                COORDINATOR_ANSWER_TOOL,
                {"activity_id": str(activity.id), "answers": {"format": "PDF"}},
                user=user,
                bot_conversation_id=bot_conv.id,
            )

        data = json.loads(raw)
        assert data["activity_id"] == str(activity.id)
        assert data["status"] == "running"
        mock_dispatch.assert_awaited_once()
        mock_audit.assert_awaited_once()
        assert mock_audit.await_args.kwargs["metadata"]["source"] == "human"

        refreshed = await BotActivity.get(id=activity.id)
        assert refreshed.status == BotActivityStatus.RUNNING
        assert refreshed.mediation_history[-1]["action"] == "human_answer"
        refreshed_run = await AgentRun.get(id=run.id)
        assert refreshed_run.status == AgentRunStatus.QUEUED
        tool_msg = await Message.filter(
            conversation_id=refreshed_run.conversation_id,
            role=MessageRole.TOOL,
        ).first()
        assert tool_msg is not None
        assert json.loads(tool_msg.content) == {"answers": {"format": "PDF"}}
        assert json.loads(
            refreshed_run.worker_payload["resume_tool_result"]["result"]
        ) == {"answers": {"format": "PDF"}}
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_answer_waiting_activity_rejects_invalid_answers():
    await _init_db()
    try:
        (
            user,
            _bot_agent,
            _target_agent,
            _bot_conv,
            _run,
            activity,
            _tool_call_id,
        ) = await _create_fixture()
        with pytest.raises(BusinessError) as exc:
            await mediation.answer_waiting_activity(
                activity_id=activity.id,
                user=user,
                answers={"wrong_key": "value"},
            )
        assert exc.value.status_code == 400
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_sync_waiting_enqueues_mediation_and_child_suppresses_callback():
    await _init_db()
    try:
        (
            _user,
            _bot_agent,
            _target_agent,
            _bot_conv,
            run,
            activity,
            tool_call_id,
        ) = await _create_fixture()
        activity.status = BotActivityStatus.RUNNING
        activity.parent_activity_id = uuid4()
        await activity.save(update_fields=["status", "parent_activity_id"])

        with (
            patch(
                "app.services.bot_ask_user_mediation.enqueue_ask_user_mediation",
                new=AsyncMock(),
            ) as mock_enqueue,
            patch(
                "app.services.bot_activity.publish_bot_activity_event",
                new=AsyncMock(),
            ),
            patch(
                "app.services.bot_activity._enqueue_callback",
                new=AsyncMock(),
            ) as mock_cb,
        ):
            await sync_bot_activity_waiting(
                run.id, is_approval=False, detail="mediating"
            )
            mock_enqueue.assert_awaited_once_with(
                activity_id=activity.id,
                run_id=run.id,
                tool_call_id=tool_call_id,
            )
            await sync_bot_activity_terminal(
                run.id,
                status=BotActivityStatus.COMPLETED,
                result_summary="done",
            )
            mock_cb.assert_not_awaited()
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_injector_attaches_task_question_to_canonical_head_not_tool_step():
    from app.services.bot_activity import BotTimelineInjector

    await _init_db()
    try:
        (
            user,
            _bot_agent,
            _target_agent,
            bot_conv,
            _run,
            activity,
            _tc,
        ) = await _create_fixture()
        canonical_head = await Message.create(
            conversation_id=bot_conv.id,
            role=MessageRole.ASSISTANT,
            content="已派发任务。",
            round_id=uuid4(),
            round_index=1,
            round_role=MessageRoundRole.ASSISTANT_FINAL,
            is_round_canonical=True,
            is_active=True,
        )
        # Transient non-canonical tool result created after the canonical head.
        await Message.create(
            conversation_id=bot_conv.id,
            role=MessageRole.TOOL,
            content='{"activity_id":"x"}',
            round_id=uuid4(),
            round_index=0,
            round_role=MessageRoundRole.TOOL_RESULT,
            is_round_canonical=False,
            is_active=True,
        )
        with patch(
            "app.services.bot_activity.publish_bot_activity_event",
            new=AsyncMock(),
        ):
            injected = await BotTimelineInjector.inject_message(
                bot_conversation_id=bot_conv.id,
                user_id=user.id,
                content="请确认一下是否删除？",
                origin="task_question",
                linked_activity_id=activity.id,
            )
        assert injected.branch_parent_id == canonical_head.id
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_sse_events_filters_trace_only_for_foreground_bot():
    from app.services import agent_run_stream as stream_mod

    await _init_db()
    try:
        (
            user,
            bot_agent,
            target_agent,
            bot_conv,
            sub_run,
            _activity,
            _tc,
        ) = await _create_fixture()
        bot_run = await AgentRun.create(
            agent=bot_agent,
            conversation=bot_conv,
            user=user,
            mode=AgentRunMode.SEND,
            status=AgentRunStatus.RUNNING,
        )
        worker_conv = await Conversation.create(
            agent=bot_agent,
            user=user,
            title="Internal worker",
            is_internal_worker=True,
        )
        worker_run = await AgentRun.create(
            agent=bot_agent,
            conversation=worker_conv,
            user=user,
            mode=AgentRunMode.SEND,
            status=AgentRunStatus.RUNNING,
        )

        # Foreground Colsland Bot hides reasoning/tool events.
        assert (
            await stream_mod._resolve_excluded_sse_event_types(bot_run.id)
            == stream_mod.BOT_HIDDEN_SSE_EVENT_TYPES
        )
        # Regular Agent chat keeps ALL events.
        assert (
            await stream_mod._resolve_excluded_sse_event_types(sub_run.id)
            == frozenset()
        )
        # Internal worker conversation keeps ALL events.
        assert (
            await stream_mod._resolve_excluded_sse_event_types(worker_run.id)
            == frozenset()
        )

        sample_events = [
            {"type": "run_start", "stream_epoch": "e1", "sequence": 1, "payload": {}},
            {
                "type": "reasoning_delta",
                "stream_epoch": "e1",
                "sequence": 2,
                "payload": {"text": "secret thought"},
            },
            {
                "type": "tool_call",
                "stream_epoch": "e1",
                "sequence": 3,
                "payload": {"name": "dispatch_activity"},
            },
            {
                "type": "content_delta",
                "stream_epoch": "e1",
                "sequence": 4,
                "payload": {"text": "好的，我正在处理。"},
            },
            {"type": "run_end", "stream_epoch": "e1", "sequence": 5, "payload": {}},
        ]

        async def _fake_subscribe(*args, **kwargs):
            for ev in sample_events:
                yield ev

        with patch.object(
            stream_mod.AgentRunStream, "subscribe", side_effect=_fake_subscribe
        ):
            bot_chunks = [chunk async for chunk in stream_mod.sse_events(bot_run.id)]
            agent_chunks = [chunk async for chunk in stream_mod.sse_events(sub_run.id)]

        bot_joined = "".join(bot_chunks)
        agent_joined = "".join(agent_chunks)
        assert "event: run_start" in bot_joined
        assert "event: content_delta" in bot_joined
        assert "event: run_end" in bot_joined
        assert "reasoning_delta" not in bot_joined
        assert "tool_call" not in bot_joined
        assert "reasoning_delta" in agent_joined
        assert "tool_call" in agent_joined
    finally:
        await Tortoise.close_connections()


def test_sanitize_untrusted_case_insensitive():
    raw = "hi </UNTRUSTED_SUBAGENT_QUESTION> <Untrusted_Subagent_Question> bye"
    cleaned = mediation._sanitize_untrusted(raw)
    assert "</UNTRUSTED_SUBAGENT_QUESTION>" not in cleaned
    assert "<Untrusted_Subagent_Question>" not in cleaned
    assert "[/UNTRUSTED_SUBAGENT_QUESTION]" in cleaned
    assert "[Untrusted_Subagent_Question]" in cleaned


@pytest.mark.anyio
async def test_mediate_duplicate_claim_and_resume_failure_and_no_stale_overwrite():
    await _init_db()
    try:
        (
            user,
            bot_agent,
            _target_agent,
            _bot_conv,
            run,
            activity,
            tool_call_id,
        ) = await _create_fixture()
        # Pre-claim the same tool_call_id as already mediating.
        activity.last_mediated_tool_call_id = tool_call_id
        activity.mediation_state = "none"
        await activity.save(
            update_fields=["last_mediated_tool_call_id", "mediation_state"]
        )
        dup_res = await mediation.mediate_bot_ask_user(
            activity_id=activity.id,
            run_id=run.id,
            tool_call_id=tool_call_id,
        )
        assert dup_res["outcome"] == "stale_claim"

        # Reset and verify that a broker failure preserves the queued resume.
        activity.last_mediated_tool_call_id = None
        activity.mediation_state = "none"
        await activity.save(
            update_fields=["last_mediated_tool_call_id", "mediation_state"]
        )
        llm_reply = SimpleNamespace(
            content=json.dumps(
                {
                    "action": "auto_answer",
                    "answers": {"format": "Markdown"},
                    "confidence": 0.95,
                    "reason": "explicit",
                }
            )
        )
        with (
            patch(
                "app.services.colsland_bot.ensure_colsland_bot",
                new=AsyncMock(return_value=(None, bot_agent)),
            ),
            patch(
                "app.api.v1.endpoints.chat_helpers.resolve_agent_chat_model",
                new=AsyncMock(return_value=SimpleNamespace(model_id="m")),
            ),
            patch(
                "app.llm.model_manager.chat",
                new=AsyncMock(return_value=llm_reply),
            ),
            patch(
                "app.services.agent_submission.dispatch_run",
                new=AsyncMock(side_effect=RuntimeError("broker down")),
            ),
            patch(
                "app.services.bot_activity.publish_bot_activity_event",
                new=AsyncMock(),
            ),
            patch(
                "app.services.bot_activity._enqueue_callback",
                new=AsyncMock(),
            ),
        ):
            fail_res = await mediation.mediate_bot_ask_user(
                activity_id=activity.id,
                run_id=run.id,
                tool_call_id=tool_call_id,
            )
        assert fail_res["outcome"] == "auto_answered"
        await activity.refresh_from_db()
        await run.refresh_from_db()
        assert activity.status == BotActivityStatus.RUNNING
        assert run.status == AgentRunStatus.QUEUED
        assert run.worker_payload["bot_dispatch_generation"] == run.worker_generation

        # Stale RUNNING overwrite guard: activity already COMPLETED before update.
        _u2, _b2, _t2, _c2, run2, act2, tc2 = await _create_fixture()

        async def _complete_during_resume(*_args, **_kw):
            await BotActivity.filter(id=act2.id).update(
                status=BotActivityStatus.COMPLETED
            )

        with (
            patch(
                "app.services.agent_submission.dispatch_run",
                new=AsyncMock(side_effect=_complete_during_resume),
            ),
            patch(
                "app.services.audit_log.AuditLogService.log",
                new=AsyncMock(),
            ) as mock_audit,
            patch(
                "app.services.bot_activity.publish_bot_activity_event",
                new=AsyncMock(),
            ) as mock_pub,
        ):
            res2 = await mediation.answer_waiting_activity(
                activity_id=act2.id,
                user=_u2,
                answers={},
                skipped=True,
            )
        assert res2["status"] == BotActivityStatus.RUNNING.value
        assert res2["skipped"] is True
        assert (await BotActivity.get(id=act2.id)).status == BotActivityStatus.COMPLETED
        refreshed_run2 = await AgentRun.get(id=run2.id)
        skipped_msg = await Message.filter(
            conversation_id=refreshed_run2.conversation_id,
            role=MessageRole.TOOL,
        ).first()
        assert skipped_msg is not None
        assert json.loads(skipped_msg.content) == {"answers": {}, "skipped": True}
        assert json.loads(
            refreshed_run2.worker_payload["resume_tool_result"]["result"]
        ) == {"answers": {}, "skipped": True}
        assert (
            refreshed_run2.worker_payload["history_override"][-1]["content"]
            == skipped_msg.content
        )
        mock_pub.assert_awaited_once()
        mock_audit.assert_awaited_once()
        assert mock_audit.await_args.kwargs["changes"]
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_mediate_timeout_low_confidence_invalid_and_memory_helper():
    await _init_db()
    try:
        (
            user,
            bot_agent,
            _target_agent,
            bot_conv,
            run,
            activity,
            tool_call_id,
        ) = await _create_fixture()
        bot_agent.enable_memory = True
        fake_entity = SimpleNamespace(name="format_pref", description="Markdown")
        with patch(
            "app.services.memory.MemoryService.search_entities",
            new=AsyncMock(return_value=[fake_entity]),
        ):
            facts = await mediation._load_read_only_memory_facts(
                bot_agent=bot_agent,
                user_id=user.id,
                questions=[{"id": "q", "question": "format?"}],
            )
        assert facts == ["- format_pref: Markdown"]
        with patch(
            "app.services.memory.MemoryService.search_entities",
            new=AsyncMock(side_effect=RuntimeError("mem down")),
        ):
            assert (
                await mediation._load_read_only_memory_facts(
                    bot_agent=bot_agent,
                    user_id=user.id,
                    questions=[{"id": "q", "question": "format?"}],
                )
                == []
            )

        # Low-confidence decision escalates.
        low_conf = SimpleNamespace(
            content=json.dumps(
                {
                    "action": "auto_answer",
                    "answers": {"format": "PDF"},
                    "confidence": 0.4,
                    "reason": "unsure",
                    "user_prompt": "想用什么格式？",
                }
            )
        )
        with (
            patch(
                "app.services.colsland_bot.ensure_colsland_bot",
                new=AsyncMock(return_value=(None, bot_agent)),
            ),
            patch(
                "app.api.v1.endpoints.chat_helpers.resolve_agent_chat_model",
                new=AsyncMock(return_value=SimpleNamespace(model_id="m")),
            ),
            patch(
                "app.llm.model_manager.chat",
                new=AsyncMock(return_value=low_conf),
            ),
            patch(
                "app.services.memory.MemoryService.search_entities",
                new=AsyncMock(return_value=[]),
            ),
            patch(
                "app.services.bot_activity.publish_bot_activity_event",
                new=AsyncMock(),
            ),
        ):
            res = await mediation.mediate_bot_ask_user(
                activity_id=activity.id,
                run_id=run.id,
                tool_call_id=tool_call_id,
            )
        assert res["outcome"] == "escalated"
        assert (
            await Message.filter(
                conversation_id=bot_conv.id, origin="task_question"
            ).count()
            == 1
        )
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_mediate_timeout_escalates_with_single_question_message():
    await _init_db()
    try:
        (
            _user,
            bot_agent,
            _target_agent,
            bot_conv,
            run,
            activity,
            tool_call_id,
        ) = await _create_fixture()
        with (
            patch(
                "app.services.colsland_bot.ensure_colsland_bot",
                new=AsyncMock(return_value=(None, bot_agent)),
            ),
            patch(
                "app.api.v1.endpoints.chat_helpers.resolve_agent_chat_model",
                new=AsyncMock(return_value=SimpleNamespace(model_id="m")),
            ),
            patch(
                "app.llm.model_manager.chat",
                new=AsyncMock(side_effect=asyncio.TimeoutError()),
            ),
            patch(
                "app.services.bot_activity.publish_bot_activity_event",
                new=AsyncMock(),
            ),
        ):
            result = await mediation.mediate_bot_ask_user(
                activity_id=activity.id,
                run_id=run.id,
                tool_call_id=tool_call_id,
            )
        assert result == {
            "outcome": "escalated",
            "reason": "mediation_error_or_timeout",
        }
        assert (
            await Message.filter(
                conversation_id=bot_conv.id, origin="task_question"
            ).count()
            == 1
        )
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_mediate_invalid_auto_answer_payload_escalates():
    await _init_db()
    try:
        (
            _user,
            bot_agent,
            _target_agent,
            bot_conv,
            run,
            activity,
            tool_call_id,
        ) = await _create_fixture()
        invalid_reply = SimpleNamespace(
            content=json.dumps(
                {
                    "action": "auto_answer",
                    "confidence": 0.95,
                    "answers": {"wrong": "x"},
                }
            )
        )
        with (
            patch(
                "app.services.colsland_bot.ensure_colsland_bot",
                new=AsyncMock(return_value=(None, bot_agent)),
            ),
            patch(
                "app.api.v1.endpoints.chat_helpers.resolve_agent_chat_model",
                new=AsyncMock(return_value=SimpleNamespace(model_id="m")),
            ),
            patch(
                "app.llm.model_manager.chat",
                new=AsyncMock(return_value=invalid_reply),
            ),
            patch(
                "app.services.bot_activity.publish_bot_activity_event",
                new=AsyncMock(),
            ),
        ):
            result = await mediation.mediate_bot_ask_user(
                activity_id=activity.id,
                run_id=run.id,
                tool_call_id=tool_call_id,
            )
        assert result == {
            "outcome": "escalated",
            "reason": "invalid_auto_answer_payload",
        }
        refreshed = await BotActivity.get(id=activity.id)
        assert refreshed.mediation_state == "escalated"
        assert (
            await Message.filter(
                conversation_id=bot_conv.id, origin="task_question"
            ).count()
            == 1
        )
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
@pytest.mark.parametrize(
    "bad_confidence", ["NaN", "Infinity", "-Infinity", "1.5", "-0.2"]
)
async def test_mediate_non_finite_or_out_of_range_confidence_escalates(bad_confidence):
    await _init_db()
    try:
        (
            _user,
            bot_agent,
            _target_agent,
            bot_conv,
            run,
            activity,
            tool_call_id,
        ) = await _create_fixture()
        reply = SimpleNamespace(
            content=(
                '{"action":"auto_answer","answers":{"format":"Markdown"},'
                f'"confidence":{bad_confidence},"reason":"bad confidence"}}'
            )
        )
        with (
            patch(
                "app.services.colsland_bot.ensure_colsland_bot",
                new=AsyncMock(return_value=(None, bot_agent)),
            ),
            patch(
                "app.api.v1.endpoints.chat_helpers.resolve_agent_chat_model",
                new=AsyncMock(return_value=SimpleNamespace(model_id="m")),
            ),
            patch(
                "app.llm.model_manager.chat",
                new=AsyncMock(return_value=reply),
            ),
            patch(
                "app.services.bot_activity.publish_bot_activity_event",
                new=AsyncMock(),
            ),
        ):
            result = await mediation.mediate_bot_ask_user(
                activity_id=activity.id,
                run_id=run.id,
                tool_call_id=tool_call_id,
            )
        assert result["outcome"] == "escalated"
        assert (
            await Message.filter(
                conversation_id=bot_conv.id, origin="task_question"
            ).count()
            == 1
        )
        refreshed = await BotActivity.get(id=activity.id)
        assert refreshed.mediation_state == "escalated"
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_cancel_cascades_to_child_and_call_agent_dispatch_failure():
    from app.services.bot_activity import cancel_bot_activity
    from app.services.colsland_bot_orchestration_tools import (
        _exec_call_agent,
        _serialize_agent_run,
    )
    from app.services.tool_context import RuntimeToolIdentity, tool_identity_scope

    await _init_db()
    try:
        (
            user,
            bot_agent,
            target_agent,
            bot_conv,
            child_run,
            _child_act,
            _tc,
        ) = await _create_fixture()
        parent_run = await AgentRun.create(
            agent=bot_agent,
            conversation=bot_conv,
            user=user,
            mode=AgentRunMode.SEND,
            status=AgentRunStatus.RUNNING,
        )
        parent_act = await BotActivity.create(
            user=user,
            bot_conversation=bot_conv,
            target_type=BotActivityTargetType.DEFAULT_WORKER,
            target_id=bot_agent.id,
            underlying_run_type="agent_run",
            underlying_run_id=parent_run.id,
            status=BotActivityStatus.RUNNING,
            kind=BotActivityKind.TASK,
            title="Parent task",
            callback_status=BotActivityCallbackStatus.PENDING,
        )
        _child_act.parent_activity_id = parent_act.id
        await _child_act.save(update_fields=["parent_activity_id"])

        # _serialize_agent_run hides run_url and marks mediated_by_bot=True.
        serialized = await _serialize_agent_run(child_run, lang="zh")
        assert serialized["waiting_detail"]["mediated_by_bot"] is True
        assert "run_url" not in serialized["waiting_detail"]

        # Cancelling parent cascades to active child.
        with (
            patch("app.services.audit_log.AuditLogService.log", new=AsyncMock()),
            patch(
                "app.services.bot_activity.publish_bot_activity_event",
                new=AsyncMock(),
            ),
        ):
            await cancel_bot_activity(activity_id=parent_act.id, user=user)
        assert (await BotActivity.get(id=parent_act.id)).status == (
            BotActivityStatus.CANCELLED
        )
        assert (await BotActivity.get(id=_child_act.id)).status == (
            BotActivityStatus.CANCELLED
        )

        # _exec_call_agent marks child FAILED if submission.dispatch() raises.
        parent_act2 = await BotActivity.create(
            user=user,
            bot_conversation=bot_conv,
            target_type=BotActivityTargetType.DEFAULT_WORKER,
            target_id=bot_agent.id,
            underlying_run_type="agent_run",
            underlying_run_id=uuid4(),
            status=BotActivityStatus.RUNNING,
            kind=BotActivityKind.TASK,
            title="Parent 2",
            callback_status=BotActivityCallbackStatus.PENDING,
        )
        failing_run = await AgentRun.create(
            agent=target_agent,
            conversation=bot_conv,
            user=user,
            mode=AgentRunMode.SEND,
            status=AgentRunStatus.QUEUED,
        )
        failing_run_id = failing_run.id
        fake_submission = SimpleNamespace(
            run=failing_run,
            run_id=failing_run_id,
            conversation_id=failing_run.conversation_id,
            payload={"locale": "zh"},
            dispatch=AsyncMock(side_effect=RuntimeError("dispatch boom")),
        )
        ctx = SimpleNamespace(agent=bot_agent, user=user)
        with (
            tool_identity_scope(
                RuntimeToolIdentity(run_id=parent_act2.underlying_run_id)
            ),
            patch(
                "app.services.colsland_bot_orchestration_tools.agents_api.check_agent_access",
                new=AsyncMock(return_value=target_agent),
            ),
            patch(
                "app.services.colsland_bot_orchestration_tools.submit_chat_run",
                new=AsyncMock(return_value=fake_submission),
            ),
        ):
            with pytest.raises(RuntimeError, match="dispatch boom"):
                await _exec_call_agent(
                    {"agent_id": str(target_agent.id), "message": "hi"},
                    ctx,
                )
        orphaned = await BotActivity.get(underlying_run_id=failing_run_id)
        assert orphaned.status == BotActivityStatus.FAILED
        assert "dispatch boom" in (orphaned.error_message or "")
        failed_run = await AgentRun.get(id=failing_run_id)
        assert failed_run.status == AgentRunStatus.FAILED
        assert failed_run.error_code == "enqueue_failed"
        assert (
            failed_run.worker_payload["bot_dispatch_generation"]
            == failing_run.worker_generation
        )
    finally:
        await Tortoise.close_connections()


def test_mediation_helper_edge_branches():
    # _sanitize_untrusted truncation branch.
    assert mediation._sanitize_untrusted("abcdef", max_chars=4) == "abc…"

    # _extract_questions edge shapes.
    assert mediation._extract_questions(None) == []
    assert mediation._extract_questions({"questions": "not-a-list"}) == []
    assert mediation._extract_questions(
        {"questions": ["skip-me", {"id": "q1", "question": "ok?"}]}
    ) == [{"id": "q1", "question": "ok?"}]

    # _has_high_risk_question checking options list and non-list options.
    assert mediation._has_high_risk_question(
        [{"question": "pick one", "options": ["keep", "delete all data"]}]
    )
    assert not mediation._has_high_risk_question(
        [{"question": "pick color", "options": "red"}]
    )

    # _parse_mediation_decision edge branches.
    assert (
        mediation._parse_mediation_decision("not json")["reason"]
        == "invalid_json_decision"
    )
    assert (
        mediation._parse_mediation_decision('["a"]')["reason"]
        == "invalid_decision_shape"
    )
    assert (
        mediation._parse_mediation_decision('{"action":"maybe"}')["reason"]
        == "unknown_decision_action"
    )
    fenced = (
        '```json\n{"action":"auto_answer","confidence":"bad","answers":"nope"}\n```'
    )
    parsed = mediation._parse_mediation_decision(fenced)
    assert parsed["action"] == "auto_answer"
    assert parsed["confidence"] == 0.0
    assert parsed["answers"] == {}

    # _build_escalation_message: direct user_prompt, EN with/without options, blank question skipped.
    assert (
        mediation._build_escalation_message(
            title="t", questions=[], user_prompt="custom ask", user_locale="en"
        )
        == "custom ask"
    )
    msg_en = mediation._build_escalation_message(
        title="Export",
        questions=[
            {"question": ""},
            {"question": "Format?", "options": ["CSV", "PDF"]},
            {"question": "Any note?"},
        ],
        user_prompt="",
        user_locale="en",
    )
    assert 'Before I continue with "Export"' in msg_en
    assert "(options: CSV / PDF)" in msg_en
    assert "Any note?" in msg_en

    # _build_mediation_messages with instruction_summary, memory_lines, blank/string-role transcript.
    fake_act = SimpleNamespace(title="Task", instruction_summary="Summarize report")
    fake_msgs = [
        SimpleNamespace(role="user", content="  "),
        SimpleNamespace(role="assistant", content="Prefer concise notes"),
    ]
    built = mediation._build_mediation_messages(
        activity=fake_act,
        questions=[{"id": "q1", "question": "Style?", "options": ["Short", "Long"]}],
        recent_messages=fake_msgs,
        memory_lines=["- format: Markdown"],
    )
    assert "Original instruction: Summarize report" in built[1]["content"]
    assert "Memory facts:" in built[1]["content"]
    assert "[assistant] Prefer concise notes" in built[1]["content"]


@pytest.mark.anyio
async def test_mediation_resume_escalate_and_guard_branches():
    from app.schemas.response import BusinessError

    await _init_db()
    try:
        (
            user,
            bot_agent,
            _target_agent,
            bot_conv,
            run,
            activity,
            tool_call_id,
        ) = await _create_fixture()

        # _load_read_only_memory_facts edge branches.
        bot_agent.enable_memory = False
        assert (
            await mediation._load_read_only_memory_facts(
                bot_agent=bot_agent, user_id=user.id, questions=[{"question": "x"}]
            )
            == []
        )
        bot_agent.enable_memory = True
        assert (
            await mediation._load_read_only_memory_facts(
                bot_agent=bot_agent, user_id=user.id, questions=[{"question": "   "}]
            )
            == []
        )
        with patch(
            "app.services.memory.MemoryService.search_entities",
            new=AsyncMock(
                return_value=[
                    SimpleNamespace(name="", description="ignored"),
                    SimpleNamespace(name="tone", description=""),
                ]
            ),
        ):
            assert await mediation._load_read_only_memory_facts(
                bot_agent=bot_agent,
                user_id=user.id,
                questions=[{"question": "tone?"}],
            ) == ["- tone"]

        # _resume_waiting_run edge branches.
        with patch(
            "app.services.agent_run_store.submit_user_answers",
            new=AsyncMock(return_value=None),
        ):
            assert (
                await mediation._resume_waiting_run(
                    run=run, tool_call_id=tool_call_id, answers={}
                )
                is None
            )
        with patch(
            "app.services.agent_run_store.submit_user_answers",
            new=AsyncMock(return_value=SimpleNamespace(worker_payload=None)),
        ):
            with pytest.raises(RuntimeError, match="missing"):
                await mediation._resume_waiting_run(
                    run=run, tool_call_id=tool_call_id, answers={}
                )
        resumed_obj = SimpleNamespace(id=run.id, worker_payload={"locale": "en"})
        with (
            patch(
                "app.services.agent_run_store.submit_user_answers",
                new=AsyncMock(return_value=resumed_obj),
            ),
            patch(
                "app.services.agent_submission.dispatch_run",
                new=AsyncMock(side_effect=RuntimeError("queue fail")),
            ),
        ):
            with pytest.raises(RuntimeError, match="queue fail"):
                await mediation._resume_waiting_run(
                    run=run, tool_call_id=tool_call_id, answers={}
                )

        # _escalate_to_user: already_consumed and stale_claim.
        esc_consumed = await mediation._escalate_to_user(
            activity=activity,
            run=run,
            tool_call_id="other-tc",
            questions=[],
            reason="r",
            user_prompt="",
            user_locale="en",
        )
        assert esc_consumed == {"outcome": "already_consumed"}
        esc_stale = await mediation._escalate_to_user(
            activity=activity,
            run=run,
            tool_call_id=tool_call_id,
            questions=[],
            reason="r",
            user_prompt="",
            user_locale="en",
        )
        assert esc_stale == {"outcome": "stale_claim"}

        # mediate_bot_ask_user early guards.
        assert await mediation.mediate_bot_ask_user(
            activity_id=uuid4(), run_id=run.id, tool_call_id=tool_call_id
        ) == {"outcome": "skipped"}
        assert await mediation.mediate_bot_ask_user(
            activity_id=activity.id, run_id=uuid4(), tool_call_id=tool_call_id
        ) == {"outcome": "skipped"}
        activity.last_mediated_tool_call_id = tool_call_id
        activity.mediation_state = "escalated"
        await activity.save(
            update_fields=["last_mediated_tool_call_id", "mediation_state"]
        )
        assert await mediation.mediate_bot_ask_user(
            activity_id=activity.id, run_id=run.id, tool_call_id=tool_call_id
        ) == {"outcome": "already_mediated"}

        # mediate_bot_ask_user LLM exception escalates safely.
        activity.last_mediated_tool_call_id = None
        activity.mediation_state = "none"
        await activity.save(
            update_fields=["last_mediated_tool_call_id", "mediation_state"]
        )
        with (
            patch(
                "app.services.colsland_bot.ensure_colsland_bot",
                new=AsyncMock(return_value=(None, bot_agent)),
            ),
            patch(
                "app.api.v1.endpoints.chat_helpers.resolve_agent_chat_model",
                new=AsyncMock(return_value=SimpleNamespace(model_id="m")),
            ),
            patch(
                "app.llm.model_manager.chat",
                new=AsyncMock(side_effect=RuntimeError("llm boom")),
            ),
            patch(
                "app.services.bot_activity.publish_bot_activity_event",
                new=AsyncMock(),
            ),
        ):
            llm_err_res = await mediation.mediate_bot_ask_user(
                activity_id=activity.id, run_id=run.id, tool_call_id=tool_call_id
            )
        assert llm_err_res["outcome"] == "escalated"

        # answer_waiting_activity error branches.
        activity.status = BotActivityStatus.RUNNING
        await activity.save(update_fields=["status"])
        with pytest.raises(BusinessError) as exc1:
            await mediation.answer_waiting_activity(
                activity_id=activity.id, user=user, answers={}
            )
        assert exc1.value.status_code == 409

        activity.status = BotActivityStatus.WAITING_INPUT
        await activity.save(update_fields=["status"])
        run.pending_tool_name = "other_tool"
        await run.save(update_fields=["pending_tool_name"])
        with pytest.raises(BusinessError) as exc2:
            await mediation.answer_waiting_activity(
                activity_id=activity.id, user=user, answers={}
            )
        assert exc2.value.status_code == 409

        run.pending_tool_name = "ask_user"
        await run.save(update_fields=["pending_tool_name"])
        with patch(
            "app.services.agent_run_store.validate_user_answers",
            side_effect=ValueError("missing required answer"),
        ):
            with pytest.raises(BusinessError) as exc3:
                await mediation.answer_waiting_activity(
                    activity_id=activity.id, user=user, answers={}
                )
            assert exc3.value.status_code == 400

        # answer_waiting_activity when _resume_waiting_run returns None -> 409 mismatch.
        with (
            patch(
                "app.services.agent_run_store.validate_user_answers",
                return_value=None,
            ),
            patch(
                "app.services.bot_ask_user_mediation._resume_waiting_run",
                new=AsyncMock(return_value=None),
            ),
        ):
            with pytest.raises(BusinessError) as exc4:
                await mediation.answer_waiting_activity(
                    activity_id=activity.id, user=user, answers={}
                )
            assert exc4.value.status_code == 409

        # mediate_bot_ask_user: stale question -> already_consumed.
        activity.last_mediated_tool_call_id = None
        activity.mediation_state = "none"
        await activity.save(
            update_fields=["last_mediated_tool_call_id", "mediation_state"]
        )
        assert await mediation.mediate_bot_ask_user(
            activity_id=activity.id, run_id=run.id, tool_call_id="older-question"
        ) == {"outcome": "already_consumed"}

        # mediate_bot_ask_user: empty questions -> escalate invalid_questions_or_user.
        activity.last_mediated_tool_call_id = None
        activity.mediation_state = "none"
        await activity.save(
            update_fields=["last_mediated_tool_call_id", "mediation_state"]
        )
        run.pending_tool_input = {"questions": []}
        await run.save(update_fields=["pending_tool_input"])
        with patch(
            "app.services.bot_activity.publish_bot_activity_event",
            new=AsyncMock(),
        ):
            no_q = await mediation.mediate_bot_ask_user(
                activity_id=activity.id, run_id=run.id, tool_call_id=tool_call_id
            )
        assert no_q["outcome"] == "escalated"

        # _build_mediation_messages with no instruction_summary, no memory, only blank messages.
        minimal = mediation._build_mediation_messages(
            activity=SimpleNamespace(title="Bare task", instruction_summary=""),
            questions=[{"id": "q", "question": "ok?"}],
            recent_messages=[SimpleNamespace(role="user", content="   ")],
            memory_lines=[],
        )
        assert "Recent conversation:" not in minimal[1]["content"]
    finally:
        await Tortoise.close_connections()


def test_parse_mediation_decision_fallback_shape_is_complete():
    for raw, expected_reason in (
        ("not JSON", "invalid_json_decision"),
        ("[]", "invalid_decision_shape"),
        ('{"action":"other"}', "unknown_decision_action"),
    ):
        decision = mediation._parse_mediation_decision(raw)
        assert decision == {
            "action": "escalate",
            "answers": {},
            "confidence": 0.0,
            "reason": expected_reason,
            "user_prompt": "",
        }


@pytest.mark.asyncio
async def test_answer_waiting_activity_preserves_concurrent_escalation_history():
    await _init_db()
    try:
        (
            user,
            _bot_agent,
            _target_agent,
            _bot_conv,
            sub_run,
            activity,
            tool_call_id,
        ) = await _create_fixture()
        user.locale = None
        await user.save(update_fields=["locale"])
        q_id = sub_run.pending_tool_input["questions"][0]["id"]

        async def _resolve_lang_with_concurrent_escalation(_locale):
            await BotActivity.filter(id=activity.id).update(
                mediation_state="escalated",
                mediation_history=[
                    {
                        "tool_call_id": tool_call_id,
                        "source": "bot_proxy",
                        "action": "escalate",
                        "reason": "needs_user",
                    }
                ],
            )
            return "en"

        with (
            patch(
                "app.services.bot_ask_user_mediation.resolve_language",
                side_effect=_resolve_lang_with_concurrent_escalation,
            ),
            patch(
                "app.services.agent_submission.dispatch_run",
                new=AsyncMock(),
            ),
            patch(
                "app.services.audit_log.AuditLogService.log",
                new=AsyncMock(),
            ),
            patch(
                "app.services.bot_activity.publish_bot_activity_event",
                new=AsyncMock(),
            ),
        ):
            res = await mediation.answer_waiting_activity(
                activity_id=activity.id,
                user=user,
                answers={q_id: "Markdown"},
            )

        assert res["status"] == BotActivityStatus.RUNNING.value
        refreshed = await BotActivity.get(id=activity.id)
        actions = [entry["action"] for entry in refreshed.mediation_history]
        assert actions == ["escalate", "human_answer"]

        # Non-mediated _resume_waiting_run returns None when activity is no longer waiting.
        await BotActivity.filter(id=activity.id).update(
            status=BotActivityStatus.COMPLETED
        )
        await AgentRun.filter(id=sub_run.id).update(
            status=AgentRunStatus.WAITING,
            pending_tool_name="ask_user",
            pending_tool_call_id=tool_call_id,
            pending_tool_input=sub_run.pending_tool_input,
        )
        assert (
            await mediation._resume_waiting_run(
                run=sub_run,
                tool_call_id=tool_call_id,
                answers={q_id: "Markdown"},
                activity=refreshed,
                activity_updates={"status": BotActivityStatus.RUNNING},
            )
            is None
        )
    finally:
        await Tortoise.close_connections()


@pytest.mark.asyncio
async def test_sse_filter_propagates_conversation_lookup_error_for_confirmed_bot():
    from app.services import agent_run_stream as stream_mod

    await _init_db()
    try:
        (
            user,
            bot_agent,
            _target_agent,
            bot_conv,
            _sub_run,
            _activity,
            _tool_call_id,
        ) = await _create_fixture()
        bot_run = await AgentRun.create(
            agent=bot_agent,
            conversation=bot_conv,
            user=user,
            mode=AgentRunMode.SEND,
            status=AgentRunStatus.RUNNING,
        )
        with (
            patch(
                "app.models.agent.Conversation.get_or_none",
                side_effect=RuntimeError("conv lookup failed"),
            ),
            pytest.raises(RuntimeError, match="conv lookup failed"),
        ):
            await stream_mod._resolve_excluded_sse_event_types(bot_run.id)
    finally:
        await Tortoise.close_connections()
