"""Behavioral tests for multi-round steering across harness, worker, context, chat payloads, and migration."""

from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest


@asynccontextmanager
async def _no_transaction():
    """The steering unit test fakes every write, so no connection is needed."""
    yield SimpleNamespace()


@pytest.mark.asyncio
async def test_product_host_begin_input_round_syncs_usage_and_resets_counters():
    from app.services.harness_runtime import (
        AgentLoopContext,
        AgentLoopResult,
        ClouisleModelAdapter,
        ClouisleToolProvider,
        _ProductHost,
        _ProductState,
    )
    from clouisle_harness.types import Usage

    captured: list[tuple[list[object], str, str, int, int, int, int]] = []

    async def _begin_input_round(
        items,
        *,
        content: str,
        reasoning: str,
        round_index: int,
        created_message_count: int,
    ) -> None:
        captured.append(
            (
                list(items),
                content,
                reasoning,
                round_index,
                created_message_count,
                result.aggregate_input_tokens,
                result.aggregate_output_tokens,
            )
        )

    consumed_fallback: list[object] = []

    async def _input_consumed(item) -> None:
        consumed_fallback.append(item)

    ctx = AgentLoopContext(
        agent=SimpleNamespace(id=uuid4(), team_id=None),
        conversation=SimpleNamespace(id=uuid4(), user_id=uuid4()),
        user=SimpleNamespace(id=uuid4()),
        model_id="gpt-4o",
        tokenizer_model_id=None,
        model_provider=None,
        model_context_limit=None,
        model_max_output_tokens=None,
        model_used=None,
        user_message="hi",
        first_round_index=4,
        created_message_count=5,
        begin_input_round=_begin_input_round,
        input_consumed=_input_consumed,
    )
    state = _ProductState(ctx)
    result = AgentLoopResult()
    state.result_owner = result
    state.engine = SimpleNamespace(
        usage=Usage(
            prompt_tokens=120,
            completion_tokens=45,
            cache_read_tokens=10,
            cache_creation_tokens=5,
            total_input_tokens=135,
        ),
        _elapsed_ms=lambda: 850,
        _first_token_time=1.25,
        _started_monotonic=1.0,
    )
    host = _ProductHost(
        ctx,
        state,
        ClouisleToolProvider(ctx, state),
        ClouisleModelAdapter(ctx),
    )

    await host.begin_input_round(
        ["item-1"], content="partial", reasoning="think", iteration=2
    )

    assert captured == [(["item-1"], "partial", "think", 4, 5, 120, 45)]
    assert result.duration_ms == 850
    assert result.first_token_ms == 250
    assert state.round_index == 1
    assert state.created_message_count == 2

    # Without begin_input_round, property exposes None so engine falls back to input_consumed.
    ctx.begin_input_round = None
    assert host.begin_input_round is None
    await host._begin_input_round(["fallback-1"], content="", reasoning="", iteration=3)
    assert consumed_fallback == ["fallback-1"]


@pytest.mark.asyncio
async def test_product_host_persists_memory_only_assistant_history_before_switch(
    monkeypatch,
):
    from app.services import agent_round
    from app.services.harness_runtime import (
        AgentLoopContext,
        AgentLoopResult,
        ClouisleModelAdapter,
        ClouisleToolProvider,
        _ProductHost,
        _ProductState,
    )
    from clouisle_harness.types import Usage

    persisted = AsyncMock(return_value=2)
    monkeypatch.setattr(agent_round, "persist_assistant_step", persisted)

    switched: list[tuple[int, int]] = []

    async def _begin_input_round(
        items,
        *,
        content: str,
        reasoning: str,
        round_index: int,
        created_message_count: int,
    ) -> None:
        switched.append((round_index, created_message_count))

    ctx = AgentLoopContext(
        agent=SimpleNamespace(id=uuid4(), team_id=None),
        conversation=SimpleNamespace(id=uuid4(), user_id=uuid4()),
        user=SimpleNamespace(id=uuid4()),
        model_id="gpt-4o",
        tokenizer_model_id=None,
        model_provider=None,
        model_context_limit=None,
        model_max_output_tokens=None,
        model_used="gpt-4o",
        user_message="hi",
        round_id=uuid4(),
        first_round_index=1,
        created_message_count=2,
        begin_input_round=_begin_input_round,
    )
    state = _ProductState(ctx)
    state.result_owner = AgentLoopResult()
    state.engine = SimpleNamespace(
        usage=Usage(
            prompt_tokens=1,
            completion_tokens=1,
            cache_read_tokens=0,
            cache_creation_tokens=0,
            total_input_tokens=1,
        ),
        _elapsed_ms=lambda: 10,
        _first_token_time=None,
        _started_monotonic=0.0,
    )
    host = _ProductHost(
        ctx, state, ClouisleToolProvider(ctx, state), ClouisleModelAdapter(ctx)
    )

    await host.append_assistant_history(
        content="pause narrative",
        reasoning="thinking",
        iteration=4,
        provider_parts=[{"type": "text", "text": "pause narrative"}],
    )
    await host.begin_input_round(["steer"], content="", reasoning="", iteration=5)

    # The narrative is durable before the round switch and counts as a step.
    assert switched == [(2, 3)]
    call = persisted.await_args
    assert call.kwargs["content"] == "pause narrative"
    assert call.kwargs["reasoning_content"] == "thinking"
    assert call.kwargs["tool_calls"] is None
    assert call.kwargs["provider_parts"] == [
        {"type": "text", "text": "pause narrative"}
    ]
    assert call.kwargs["round_id"] == ctx.round_id
    assert call.kwargs["round_index"] == 1

    # The override mirror still carries the entry; a later switch must not
    # write a duplicate row for it.
    await host.begin_input_round(["steer"], content="", reasoning="", iteration=6)
    persisted.assert_awaited_once()


@pytest.mark.asyncio
async def test_product_host_persists_pause_turn_narrative_before_parking(
    monkeypatch,
):
    from app.services import agent_round
    from app.services.harness_runtime import (
        AgentLoopContext,
        AgentLoopResult,
        ClouisleModelAdapter,
        ClouisleToolProvider,
        _ProductHost,
        _ProductState,
    )
    from clouisle_harness.types import (
        Checkpoint,
        PauseKind,
        ToolCall,
        ToolPause,
    )

    persisted = AsyncMock(return_value=3)
    monkeypatch.setattr(agent_round, "persist_assistant_step", persisted)
    parked: list[dict] = []

    async def _pause_for_user(**interaction) -> None:
        parked.append(interaction)

    ctx = AgentLoopContext(
        agent=SimpleNamespace(id=uuid4(), team_id=None),
        conversation=SimpleNamespace(id=uuid4(), user_id=uuid4()),
        user=SimpleNamespace(id=uuid4()),
        model_id="gpt-4o",
        tokenizer_model_id=None,
        model_provider=None,
        model_context_limit=None,
        model_max_output_tokens=None,
        model_used="gpt-4o",
        user_message="hi",
        round_id=uuid4(),
        first_round_index=1,
        created_message_count=2,
        pause_for_user=_pause_for_user,
    )
    state = _ProductState(ctx)
    state.result_owner = AgentLoopResult()
    host = _ProductHost(
        ctx, state, ClouisleToolProvider(ctx, state), ClouisleModelAdapter(ctx)
    )

    await host.append_assistant_history(
        content="pause narrative",
        reasoning="thinking",
        iteration=2,
        provider_parts=[{"type": "text", "text": "pause narrative"}],
    )
    checkpoint = Checkpoint(
        schema_version=1,
        run_id="run",
        iteration=2,
        messages=(),
        pending_tool_call=ToolCall(id="call-1", name="ask_user"),
        pending_pause=ToolPause(kind=PauseKind.QUESTION, input={"questions": []}),
    )

    await host.pause(checkpoint)

    # The narrative gets a durable row before the worker parks the run.
    persisted.assert_awaited_once()
    call = persisted.await_args
    assert call.kwargs["content"] == "pause narrative"
    assert call.kwargs["reasoning_content"] == "thinking"
    assert call.kwargs["tool_calls"] is None
    assert call.kwargs["round_index"] == 1
    assert call.kwargs["iteration_index"] == 2
    assert parked[0]["created_message_count"] == 3
    assert parked[0]["tool_call_id"] == "call-1"

    # A resumed host restores the override but not the in-memory narrative
    # bookkeeping; its first steer must not write the row a second time.
    resumed_ctx = AgentLoopContext(
        agent=ctx.agent,
        conversation=ctx.conversation,
        user=ctx.user,
        model_id=ctx.model_id,
        tokenizer_model_id=None,
        model_provider=None,
        model_context_limit=None,
        model_max_output_tokens=None,
        model_used=ctx.model_used,
        user_message=ctx.user_message,
        round_id=uuid4(),
        first_round_index=3,
        created_message_count=3,
        working_history_override=list(ctx.working_history_override or []),
    )
    switched: list[object] = []

    async def _begin_input_round(items, **_kwargs) -> None:
        switched.extend(items)

    resumed_ctx.begin_input_round = _begin_input_round
    resumed_state = _ProductState(resumed_ctx)
    resumed_host = _ProductHost(
        resumed_ctx,
        resumed_state,
        ClouisleToolProvider(resumed_ctx, resumed_state),
        ClouisleModelAdapter(resumed_ctx),
    )

    await resumed_host.begin_input_round(
        ["steer"], content="", reasoning="", iteration=3
    )

    assert switched == ["steer"]
    persisted.assert_awaited_once()


@pytest.mark.asyncio
async def test_worker_multi_round_steering_combines_inputs_and_tracks_usage_deltas(
    monkeypatch,
):
    from app.models.agent import MessageRole, MessageRoundRole, MessageRoundStatus
    from app.models.agent_run import AgentRunInputKind, AgentRunStatus
    from app.services import agent_run_worker as worker

    run_id = uuid4()
    conv_id = uuid4()
    agent_id = uuid4()
    user_id = uuid4()
    round1_id = uuid4()
    user1_id = uuid4()

    run = SimpleNamespace(
        id=run_id,
        agent_id=agent_id,
        conversation_id=conv_id,
        user_id=user_id,
        status=AgentRunStatus.RUNNING,
        active_round_id=round1_id,
        canonical_message_id=None,
        message_started_at=None,
        first_token_ms=None,
        save=AsyncMock(),
    )
    agent = SimpleNamespace(
        id=agent_id, message_count=10, total_tokens=100, rag_mode=None
    )
    conversation = SimpleNamespace(
        id=conv_id,
        user_id=user_id,
        title=None,
        message_count=4,
        token_usage=50,
    )
    user_msg = SimpleNamespace(
        id=user1_id,
        conversation_id=conv_id,
        content="Initial request",
        round_id=round1_id,
        rag_context=None,
    )
    canonical_1 = SimpleNamespace(
        id=uuid4(),
        conversation_id=conv_id,
        role=MessageRole.ASSISTANT,
        content="",
        reasoning_content=None,
        branch_parent_id=user1_id,
        round_id=round1_id,
        round_index=0,
        round_role=MessageRoundRole.ASSISTANT_FINAL,
        is_round_canonical=True,
        agent_run_id=run_id,
        save=AsyncMock(),
    )

    created_records: list[SimpleNamespace] = []

    async def _message_create(**kwargs):
        msg = SimpleNamespace(
            id=uuid4(),
            created_at=datetime.now(UTC),
            save=AsyncMock(),
            **kwargs,
        )
        created_records.append(msg)
        return msg

    placeholders_created: list[SimpleNamespace] = []

    async def _placeholder(conv, u_msg, r, *, round_id=None, using_db=None):
        msg = SimpleNamespace(
            id=uuid4(),
            conversation_id=conv.id,
            role=MessageRole.ASSISTANT,
            content="",
            reasoning_content=None,
            branch_parent_id=u_msg.id,
            round_id=round_id or r.active_round_id,
            round_index=0,
            round_role=MessageRoundRole.ASSISTANT_FINAL,
            is_round_canonical=True,
            agent_run_id=r.id,
            save=AsyncMock(),
        )
        placeholders_created.append(msg)
        return msg

    published: list[tuple[str, dict, dict]] = []
    stream = SimpleNamespace(
        seed_sequence=AsyncMock(),
        publish=AsyncMock(
            side_effect=lambda ev, pl=None, **kw: published.append(
                (ev, dict(pl or {}), kw)
            )
        ),
    )

    class _Loop:
        def __init__(self, context):
            self.context = context
            self.result = SimpleNamespace(
                waiting_for_user=False,
                deadline_exceeded=False,
                manually_stopped=False,
                max_iterations_reached=False,
                output_truncated=False,
                full_content="",
                full_reasoning="",
                aggregate_input_tokens=0,
                aggregate_output_tokens=0,
                aggregate_cache_read_tokens=0,
                aggregate_cache_creation_tokens=0,
                aggregate_total_input_tokens=0,
                duration_ms=0,
                first_token_ms=15,
                dependency_metrics=[],
                dependency_metrics_truncated=False,
                created_message_count=2,
                final_round_index=1,
            )

        async def run(self):
            # Timing (a): mid-tool steer with empty content -> STEERED
            self.result.aggregate_input_tokens = 30
            self.result.aggregate_output_tokens = 10
            self.result.aggregate_total_input_tokens = 30
            self.result.duration_ms = 100
            await self.context.begin_input_round(
                [
                    SimpleNamespace(
                        kind=AgentRunInputKind.STEER,
                        content="Focus on tests",
                        sequence=1,
                        request_id="r-1",
                    ),
                    SimpleNamespace(
                        kind=AgentRunInputKind.FOLLOW_UP,
                        content="And check edge cases",
                        sequence=2,
                        request_id="r-2",
                    ),
                ],
                content="",
                reasoning="",
                round_index=3,
                created_message_count=4,
            )

            # Timing (b): after model final reply -> COMPLETED, followed by new round
            self.result.aggregate_input_tokens = 80
            self.result.aggregate_output_tokens = 25
            self.result.aggregate_total_input_tokens = 80
            self.result.duration_ms = 260
            await self.context.begin_input_round(
                [
                    SimpleNamespace(
                        kind=AgentRunInputKind.FOLLOW_UP,
                        content="Summarize changes",
                        sequence=3,
                        request_id="r-3",
                    )
                ],
                content="Intermediate final answer",
                reasoning="thought",
                round_index=1,
                created_message_count=2,
            )

            # Final round completes
            self.result.aggregate_input_tokens = 100
            self.result.aggregate_output_tokens = 40
            self.result.aggregate_total_input_tokens = 100
            self.result.duration_ms = 350
            self.result.full_content = "Final summary"
            self.result.final_round_index = 1
            if False:
                yield None

    loop_holder: list[_Loop] = []

    async def _rebuild(_payload, *, agent, conversation, event_queue):
        ctx = SimpleNamespace(
            agent=agent,
            conversation=conversation,
            user=SimpleNamespace(id=user_id),
            model_id="m",
            model_used="m",
            sandbox_session_id=None,
            round_id=round1_id,
            protected_round_id=round1_id,
            current_user_message_id=user1_id,
            user_message=user_msg.content,
            working_history_override=[{"role": "assistant", "content": "stale"}],
            history_before_message_created_at=datetime.now(UTC),
            include_current_user_message=True,
            current_images=[{"url": "x"}],
            exclude_message_ids=[canonical_1.id],
            deadline_seconds=None,
            global_timeout=60.0,
        )
        lp = _Loop(ctx)
        loop_holder.append(lp)
        return ctx, user_msg, lp

    async def _heartbeat(_r, _c, stop):
        await stop.wait()

    async def _transition(run_obj, expected, status, **_kw):
        assert run_obj.status == expected
        run_obj.status = status
        return run_obj

    monkeypatch.setattr(worker.agent_run_store, "get_run", AsyncMock(return_value=run))
    monkeypatch.setattr(worker.Agent, "get_or_none", AsyncMock(return_value=agent))
    monkeypatch.setattr(
        worker.Conversation, "get_or_none", AsyncMock(return_value=conversation)
    )
    monkeypatch.setattr(
        worker.Conversation,
        "filter",
        lambda **_k: SimpleNamespace(update=AsyncMock()),
    )
    monkeypatch.setattr(
        worker.Agent, "filter", lambda **_k: SimpleNamespace(update=AsyncMock())
    )
    monkeypatch.setattr(
        "app.services.message_branching.activate_conversation_branch", AsyncMock()
    )
    monkeypatch.setattr(
        "app.services.message_branching.get_prefix_path_before",
        AsyncMock(return_value=[]),
    )
    monkeypatch.setattr(worker.Message, "get_or_none", AsyncMock(return_value=None))
    monkeypatch.setattr(worker, "in_transaction", _no_transaction)
    monkeypatch.setattr(worker.Message, "create", _message_create)
    monkeypatch.setattr(worker, "_create_placeholder", _placeholder)
    monkeypatch.setattr(worker, "_rebuild_context", _rebuild)
    monkeypatch.setattr(worker, "AgentRunStream", lambda _id: stream)
    monkeypatch.setattr(
        worker.agent_run_store, "acquire_run_lock", AsyncMock(return_value=True)
    )
    monkeypatch.setattr(worker.agent_run_store, "release_run_lock", AsyncMock())
    monkeypatch.setattr(worker.agent_run_store, "heartbeat_run_lock", _heartbeat)
    monkeypatch.setattr(
        worker.agent_run_store, "has_pending_inputs", AsyncMock(return_value=False)
    )
    monkeypatch.setattr(worker.agent_run_store, "drop_pending_inputs", AsyncMock())
    monkeypatch.setattr(worker.agent_run_store, "transition_run_if_status", _transition)
    monkeypatch.setattr(
        worker.agent_run_store, "record_observability_progress", lambda *a, **k: None
    )
    monkeypatch.setattr(worker, "record_dependency_metrics", AsyncMock())
    monkeypatch.setattr(
        worker,
        "sandbox_gateway",
        SimpleNamespace(begin_round=AsyncMock(), finish_round=AsyncMock()),
    )
    monkeypatch.setattr(
        "app.models.user.User.get_or_none",
        AsyncMock(return_value=SimpleNamespace(id=user_id)),
    )
    monkeypatch.setattr(
        "app.services.audit_log.AuditLogService.snapshot", lambda *a, **k: {"id": "m"}
    )
    monkeypatch.setattr(
        "app.services.audit_log.AuditLogService.build_changes", lambda *a, **k: {}
    )
    audit_log = AsyncMock()
    monkeypatch.setattr("app.services.audit_log.AuditLogService.log", audit_log)
    monkeypatch.setattr(
        "app.tasks.memory.schedule_background_memory_extraction", AsyncMock()
    )

    run.canonical_message_id = canonical_1.id
    # Return canonical_1 for initial load, None for branch parent lookup fallback
    get_or_none_calls = 0

    async def _msg_get_or_none(**kwargs):
        nonlocal get_or_none_calls
        get_or_none_calls += 1
        if kwargs.get("id") == canonical_1.id:
            return canonical_1
        return None

    monkeypatch.setattr(worker.Message, "get_or_none", _msg_get_or_none)

    out = await worker.run_agent_round(
        {
            "run_id": str(run_id),
            "agent_id": str(agent_id),
            "conversation_id": str(conv_id),
        }
    )

    assert out["status"] == AgentRunStatus.COMPLETED.value
    # First round finalized as STEERED with delta (30, 10)
    assert canonical_1.round_status == MessageRoundStatus.STEERED
    assert canonical_1.token_usage["prompt"] == 30
    assert canonical_1.token_usage["completion"] == 10
    assert canonical_1.duration_ms == 100
    assert canonical_1.first_token_ms == 15

    # Two steered user messages + two placeholders created
    assert len(created_records) == 2
    assert created_records[0].content == "Focus on tests\n\nAnd check edge cases"
    assert created_records[0].branch_parent_id == canonical_1.id
    assert created_records[0].agent_run_id == run_id
    assert len(placeholders_created) == 2

    # Second round finalized as COMPLETED with delta (50, 15) and duration 160ms
    canonical_2 = placeholders_created[0]
    assert canonical_2.round_status == MessageRoundStatus.COMPLETED
    assert canonical_2.content == "Intermediate final answer"
    assert canonical_2.token_usage["prompt"] == 50
    assert canonical_2.token_usage["completion"] == 15
    assert canonical_2.duration_ms == 160
    assert canonical_2.first_token_ms is None

    # Third (final) round finalized with delta (20, 15) and duration 90ms
    canonical_3 = placeholders_created[1]
    assert canonical_3.round_status == MessageRoundStatus.COMPLETED
    assert canonical_3.content == "Final summary"
    assert canonical_3.token_usage["prompt"] == 20
    assert canonical_3.token_usage["completion"] == 15
    assert canonical_3.duration_ms == 90
    assert run.canonical_message_id == canonical_3.id
    # Title keeps the initial user message
    assert conversation.title == "Initial request"
    # Audit logs recorded for each created user + assistant placeholder (4 total)
    assert audit_log.await_count == 4

    # Event sequence: message_start(1) -> message_end(1) -> input_accepted(2) -> message_start(2) -> ...
    accepted_events = [(pl, kw) for ev, pl, kw in published if ev == "input_accepted"]
    assert len(accepted_events) == 2
    assert accepted_events[0][0]["request_id"] == "r-2"
    assert accepted_events[0][0]["request_ids"] == ["r-1", "r-2"]
    assert accepted_events[0][0]["user_message_id"] == str(created_records[0].id)
    assert accepted_events[0][1]["message_id"] == canonical_2.id


@pytest.mark.asyncio
async def test_chat_context_skips_empty_steered_assistant_and_orders_round_rows(
    monkeypatch,
):
    from app.llm.types import MessageRole
    from app.models.agent import (
        MessageRole as ConvRole,
        MessageRoundRole,
        MessageRoundStatus,
    )
    from app.services import chat_context

    round1_id = uuid4()
    round2_id = uuid4()
    t0 = datetime(2026, 12, 1, 10, 0, 0, tzinfo=UTC)

    user1 = SimpleNamespace(
        id=uuid4(),
        role=ConvRole.USER,
        content="Check status",
        file_urls=[],
        images=[],
        round_id=round1_id,
        round_index=0,
        round_role=MessageRoundRole.USER_INPUT,
        is_round_canonical=True,
        created_at=t0,
    )
    # Placeholder created before step/tool rows in wall-clock time
    steered_final = SimpleNamespace(
        id=uuid4(),
        role=ConvRole.ASSISTANT,
        content="",
        reasoning_content=None,
        tool_calls=None,
        provider_parts=None,
        round_id=round1_id,
        round_index=3,
        round_role=MessageRoundRole.ASSISTANT_FINAL,
        round_status=MessageRoundStatus.STEERED,
        is_round_canonical=True,
        created_at=t0 + timedelta(milliseconds=10),
    )
    step1 = SimpleNamespace(
        id=uuid4(),
        role=ConvRole.ASSISTANT,
        content="",
        reasoning_content=None,
        tool_calls=[{"id": "tc-1", "name": "ping", "arguments": {}}],
        provider_parts=None,
        round_id=round1_id,
        round_index=1,
        round_role=MessageRoundRole.ASSISTANT_STEP,
        is_round_canonical=False,
        iteration_index=1,
        created_at=t0 + timedelta(milliseconds=20),
    )
    tool1 = SimpleNamespace(
        id=uuid4(),
        role=ConvRole.TOOL,
        content="pong",
        tool_call_id="tc-1",
        tool_name="ping",
        round_id=round1_id,
        round_index=2,
        round_role=MessageRoundRole.TOOL_RESULT,
        is_round_canonical=False,
        created_at=t0 + timedelta(milliseconds=30),
    )
    user2 = SimpleNamespace(
        id=uuid4(),
        role=ConvRole.USER,
        content="Also check logs",
        file_urls=[],
        images=[],
        round_id=round2_id,
        round_index=0,
        round_role=MessageRoundRole.USER_INPUT,
        is_round_canonical=True,
        created_at=t0 + timedelta(milliseconds=40),
    )
    placeholder2 = SimpleNamespace(
        id=uuid4(),
        role=ConvRole.ASSISTANT,
        content="",
        reasoning_content=None,
        tool_calls=None,
        provider_parts=None,
        round_id=round2_id,
        round_index=0,
        round_role=MessageRoundRole.ASSISTANT_FINAL,
        round_status=None,
        is_round_canonical=True,
        created_at=t0 + timedelta(milliseconds=45),
    )

    monkeypatch.setattr(
        chat_context,
        "get_visible_conversation_messages",
        AsyncMock(
            return_value=[user1, steered_final, step1, tool1, user2, placeholder2]
        ),
    )
    monkeypatch.setattr(
        "app.models.asset.MessageAsset.filter",
        lambda **_k: SimpleNamespace(
            prefetch_related=lambda *_a: SimpleNamespace(
                order_by=AsyncMock(return_value=[])
            )
        ),
    )
    monkeypatch.setattr(chat_context, "_build_system_prompt", lambda **_k: "sys")

    agent = SimpleNamespace(
        id=uuid4(),
        team_id=None,
        enable_memory=False,
        rag_mode=None,
    )
    conversation = SimpleNamespace(
        id=uuid4(),
        context_summary_text=None,
        context_summary_watermark_id=None,
    )

    messages, _protected, _meta = await chat_context._build_messages_with_file_content(
        agent=agent,
        conversation=conversation,
        user_message="Also check logs",
        file_content=None,
        user_locale=None,
        history_override=None,
        current_images=None,
        input_capabilities=None,
        model_config=None,
        current_user_message_id=user2.id,
        include_current_user_message=True,
        exclude_message_ids=None,
        history_before_message_created_at=None,
        protected_round_id=round2_id,
    )

    # Sequence must be: system -> user1 -> assistant(tool_calls) -> tool -> user2
    assert [m.role for m in messages] == [
        MessageRole.SYSTEM,
        MessageRole.USER,
        MessageRole.ASSISTANT,
        MessageRole.TOOL,
        MessageRole.USER,
    ]
    assert messages[2].tool_calls and messages[2].tool_calls[0].id == "tc-1"
    assert messages[3].tool_call_id == "tc-1"
    assert messages[4].content == "Also check logs"


@pytest.mark.asyncio
async def test_build_message_round_payloads_links_steered_rounds_via_agent_run_id(
    monkeypatch,
):
    from app.api.v1.endpoints import chat
    from app.models.agent import MessageRole, MessageRoundRole, MessageRoundStatus
    from app.models.agent_run import AgentRunStatus

    run_id = uuid4()
    r1_id, r2_id = uuid4(), uuid4()
    m1_id, m2_id = uuid4(), uuid4()

    msg1 = SimpleNamespace(
        id=m1_id,
        role=MessageRole.ASSISTANT,
        round_id=r1_id,
        round_role=MessageRoundRole.ASSISTANT_FINAL,
        round_status=MessageRoundStatus.STEERED,
        is_round_canonical=True,
        is_output_truncated=False,
        agent_run_id=run_id,
    )
    msg2 = SimpleNamespace(
        id=m2_id,
        role=MessageRole.ASSISTANT,
        round_id=r2_id,
        round_role=MessageRoundRole.ASSISTANT_FINAL,
        round_status=MessageRoundStatus.ERROR,
        is_round_canonical=True,
        is_output_truncated=False,
        agent_run_id=run_id,
    )

    ev1 = {
        "message_id": str(m1_id),
        "round_id": str(r1_id),
        "payload": {"stage": "micro"},
    }
    ev2 = {
        "message_id": str(m2_id),
        "round_id": str(r2_id),
        "payload": {"stage": "macro"},
    }
    run_row = {
        "id": run_id,
        "canonical_message_id": m2_id,
        "active_round_id": r2_id,
        "compression_events": [ev1, ev2],
        "status": AgentRunStatus.FAILED,
        "error_code": "upstream_error",
        "error_message": "Upstream failed",
        "error_detail": "trace",
        "finished_at": "2026-12-09T10:00:00Z",
    }

    monkeypatch.setattr(chat, "build_round_steps_map", AsyncMock(return_value={}))
    monkeypatch.setattr(
        chat.MessageOut,
        "model_validate",
        MagicMock(
            side_effect=lambda m: SimpleNamespace(
                model_dump=lambda: {"id": m.id, "round_status": m.round_status.value}
            )
        ),
    )

    def _run_filter(**kwargs):
        rows = (
            [run_row]
            if "canonical_message_id__in" in kwargs or "id__in" in kwargs
            else []
        )
        q = MagicMock()
        q.annotate.return_value = q
        q.values = AsyncMock(return_value=rows)
        return q

    monkeypatch.setattr(chat._AgentRunModel, "filter", _run_filter)

    payloads = await chat.build_message_round_payloads(
        [msg1, msg2], include_error_detail=True
    )

    assert len(payloads) == 2
    assert payloads[0]["run_id"] == str(run_id)
    assert payloads[0]["compression_events"] == [ev1]
    assert "error_message" not in payloads[0]
    assert payloads[1]["run_id"] == str(run_id)
    assert payloads[1]["compression_events"] == [ev2]
    assert payloads[1]["error_message"] == "Upstream failed"
    assert payloads[1]["error_detail"] == "trace"


@pytest.mark.asyncio
async def test_init_message_agent_run_field_is_idempotent_on_sqlite(monkeypatch):
    from app.core import init_data

    executed: list[str] = []
    has_column = False

    class _FakeConn:
        class capabilities:
            dialect = "sqlite"

        async def execute_query(self, sql: str):
            executed.append(sql.strip())
            if "sqlite_master" in sql:
                return (1, [{"name": "messages"}])
            if "PRAGMA table_info" in sql:
                cols = [{"name": "id"}]
                if has_column:
                    cols.append({"name": "agent_run_id"})
                return (len(cols), cols)
            return (0, [])

    monkeypatch.setattr(init_data.Tortoise, "get_connection", lambda _name: _FakeConn())

    await init_data.init_message_agent_run_field()
    assert any("ADD COLUMN agent_run_id CHAR(36) NULL" in s for s in executed)
    assert any("idx_messages_agent_run_id" in s for s in executed)

    executed.clear()
    has_column = True
    await init_data.init_message_agent_run_field()
    assert not any("ADD COLUMN" in s for s in executed)
    assert any(
        "CREATE INDEX IF NOT EXISTS idx_messages_agent_run_id" in s for s in executed
    )
