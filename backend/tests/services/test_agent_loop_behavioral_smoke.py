"""
End-to-end behavioral smoke through the production AgentLoop.

Drives the real production loop, compaction, and run wiring with a scripted
fake provider and fake tools — no services, no browser. The scripted provider
performs: two tool turns, a turn-aware compaction, an injected steering, the
final completion turn, and (in a second scenario) a cooperative stop.

Exercise order matches the canonical agent-run success criteria:

1. model -> multi-tool -> steering -> model -> final, persisted as one
   canonical assistant message,
2. compaction emits compression events at the loop position and retains the
   recent tail,
3. stop produces a stopped terminal with partial content.
"""

import json

from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from app.llm.types import (
    ChatResponse,
    ChatStreamChunk,
    ChatStreamDelta,
    FinishReason,
    FunctionCall,
    Message as LLMMessage,
    MessageRole,
    ToolCall,
    Usage,
)
from app.llm.types import ToolDefinition, FunctionDefinition
from app.llm.tools.interaction import ToolInteractionRequest
from app.services.harness_runtime import AgentLoop, AgentLoopContext, ContextTurn


def _tool(name, call_id):
    return ToolCall(
        id=call_id,
        function=FunctionCall(
            name=name,
            arguments=json.dumps({"ref": "asset-ref"})
            if name == "view_asset"
            else "{}",
        ),
    )


def _resp(*, content="", tool_calls=None, reasoning=None):
    return ChatResponse(
        id="r",
        model="m",
        content=content,
        reasoning_content=reasoning,
        tool_calls=tool_calls,
        finish_reason=(FinishReason.TOOL_CALLS if tool_calls else FinishReason.STOP),
        usage=Usage(prompt_tokens=10, completion_tokens=5, total_tokens=15),
    )


class _ScriptedProvider:
    """Provider replaying a scripted sequence: 2 tool turns -> steering ->
    final. The steering is injected by the test AFTER the first provider turn
    (the loop consumes it at the next safe boundary)."""

    def __init__(self):
        self.turn = 0
        self.steered = False
        self.script = [
            _resp(tool_calls=[_tool("read_a", "c1")]),
            _resp(tool_calls=[_tool("read_b", "c2")]),
            _resp(content="final answer"),
        ]

    async def __call__(self, **kwargs):
        messages = kwargs.get("messages", [])
        if any(
            isinstance(m.get("content"), str) and "steer" in str(m.get("content", ""))
            for m in messages
        ):
            self.steered = True
            return _resp(content="steered answer")
        resp = self.script[min(self.turn, len(self.script) - 1)]
        self.turn += 1
        return resp


@pytest.mark.asyncio
async def test_behavioral_smoke_two_tool_turns_steering_and_final(monkeypatch):
    """Production loop: model -> multi-tool -> steering -> final, one round."""
    from app.services import agent_round

    persisted: list[dict] = []

    async def _persist_step(**kwargs):
        persisted.append(("step", kwargs["tool_calls"]))
        return kwargs["round_index"] + 1

    async def _persist_result(**kwargs):
        persisted.append(("result", kwargs["tool_name"], kwargs["tool_call_id"]))
        return kwargs["round_index"] + 1

    monkeypatch.setattr(agent_round, "persist_assistant_step", _persist_step)
    monkeypatch.setattr(agent_round, "persist_tool_result", _persist_result)

    provider = _ScriptedProvider()
    steering = {"content": "steer!", "applied": False}
    queue: list[SimpleNamespace] = []

    async def _steer_injector(**kwargs):
        # After the first provider call, inject a steering input.
        if provider.turn == 1 and not queue:
            queue.append(SimpleNamespace(content="steer!", sequence=1))
        resp = await provider(**kwargs)
        return resp

    async def _consume_inputs():
        if queue:
            return [queue.pop(0)]
        return []

    async def _input_consumed(item):
        steering["applied"] = True
        if context.working_history_override is None:
            context.working_history_override = []
        context.working_history_override.append(
            {
                "role": "user",
                "content": item.content or "",
                "round_id": str(uuid4()),
                "round_index": 10_001,
                "round_role": "user_input",
                "is_round_canonical": True,
                "round_status": "completed",
            }
        )

    async def _tool_runner(tool_name, arguments, **kwargs):
        if tool_name == "read_a":
            return {"error": "dependency unavailable"}
        return {"result": f"{tool_name}-ok"}

    async def build_turn(**kwargs):
        return ContextTurn(prepared=_prepared_messages(kwargs))

    context = AgentLoopContext(
        agent=SimpleNamespace(id=uuid4(), team_id=uuid4()),
        conversation=SimpleNamespace(id=uuid4()),
        user=SimpleNamespace(id=uuid4()),
        user_message="do the task",
        model_id="m",
        tokenizer_model_id=None,
        model_provider="p",
        model_context_limit=100_000,
        model_max_output_tokens=1000,
        model_used="m",
        max_iterations=10,
        streaming=False,
        working_history_override=[],
        round_id=uuid4(),
        team_chat=_steer_injector,
        build_turn=build_turn,
        execute_tool_call=_tool_runner,
        consume_inputs=_consume_inputs,
        input_consumed=_input_consumed,
        formatter=None,
        collect_dependency_metrics=True,
    )

    async def _stop():
        return False

    context.stop_requested = _stop

    # Steering arrives mid-run (after the first tool turn completes).
    loop = AgentLoop(context)
    async for _ in loop.run():
        pass

    result = loop.result
    assert result.max_iterations_reached is False
    assert result.manually_stopped is False
    # Both tool turns produced persisted tool results, in model order.
    tool_results = [p for p in persisted if p[0] == "result"]
    assert [p[2] for p in tool_results] == ["c1", "c2"]
    assert [metric["name"] for metric in result.dependency_metrics] == [
        "read_a",
        "read_b",
    ]
    assert [metric["status"] for metric in result.dependency_metrics] == [
        "failed",
        "completed",
    ]
    assert result.dependency_metrics[0]["error_category"] == "tool_error"
    assert all(metric["duration_ms"] >= 0 for metric in result.dependency_metrics)
    assert len({metric["span_id"] for metric in result.dependency_metrics}) == 2
    assert result.dependency_metrics_truncated is False
    # Steering was consumed and appears as a user message in working history.
    assert steering["applied"] is True
    user_msgs = [
        e for e in context.working_history_override or [] if e.get("role") == "user"
    ]
    assert any("steer!" in e.get("content", "") for e in user_msgs)


def _prepared_messages(kwargs):
    history = kwargs.get("history_override") or []
    msgs = [LLMMessage(role=MessageRole.USER, content="do the task")]
    msgs.extend(
        LLMMessage(
            role=MessageRole.USER if h.get("role") == "user" else MessageRole.ASSISTANT,
            content=h.get("content", ""),
        )
        for h in history
        if isinstance(h, dict)
    )
    return SimpleNamespace(messages=msgs)


@pytest.mark.asyncio
@pytest.mark.parametrize("evicted", [False, True])
async def test_duplicate_readback_page_yields_a_turn_without_readback(
    monkeypatch, evicted
):
    from app.services import agent_round
    from app.services.tool_result_readback import build_read_tool_result_schema

    monkeypatch.setattr(agent_round, "persist_assistant_step", AsyncMock())
    monkeypatch.setattr(agent_round, "persist_tool_result", AsyncMock())
    offers = []

    async def reply(*, tools, **_kwargs):
        offers.append([tool["function"]["name"] for tool in tools or []])
        if len(offers) <= 3:
            return _resp(tool_calls=[_tool("read_tool_result", f"call-{len(offers)}")])
        return _resp(content="Finished using recovered evidence.")

    readback = AsyncMock(
        side_effect=[
            json.dumps({"ref": "result", "offset": offset, "content": "page"})
            for offset in (0, 4, 4)
        ]
    )

    async def build_turn(**kwargs):
        prepared = _prepared_messages({})
        for entry in kwargs.get("history_override") or []:
            if entry.get("role") == "tool" and not (evicted and len(offers) == 2):
                prepared.messages.append(
                    LLMMessage(
                        role=MessageRole.TOOL,
                        name="read_tool_result",
                        content=entry["content"],
                    )
                )
        return ContextTurn(prepared=prepared)

    loop = AgentLoop(
        AgentLoopContext(
            agent=SimpleNamespace(id=uuid4(), team_id=uuid4()),
            conversation=SimpleNamespace(id=uuid4()),
            user=SimpleNamespace(id=uuid4()),
            model_id="m",
            tokenizer_model_id=None,
            model_provider="test",
            model_context_limit=10000,
            model_max_output_tokens=1000,
            model_used="m",
            round_id=uuid4(),
            max_iterations=8,
            streaming=False,
            team_chat=reply,
            execute_tool_call=readback,
            build_turn=build_turn,
            tools=[build_read_tool_result_schema()],
        )
    )
    async for _ in loop.run():
        pass

    assert offers == [["read_tool_result"]] * 3 + (
        [["read_tool_result"]] if evicted else [[]]
    )
    assert loop.result.full_content == "Finished using recovered evidence."


@pytest.mark.asyncio
async def test_behavioral_smoke_compaction_events_at_loop_position(monkeypatch):
    """Compression events emitted mid-pipeline keep the recent tail."""
    from app.services import agent_round

    monkeypatch.setattr(
        agent_round, "persist_assistant_step", AsyncMock(return_value=1)
    )
    monkeypatch.setattr(agent_round, "persist_tool_result", AsyncMock(return_value=2))

    provider = _ScriptedProvider()

    async def _tool_runner(tool_name, arguments, **kwargs):
        return {"result": "ok"}

    # A plan that WILL summarize: oversized history forces compaction.
    async def build_turn(**kwargs):
        class _Plan:
            will_summarize = True
            compression = SimpleNamespace(
                stage="macro",
                actions=["context_summary"],
            )

            async def finalize(self):
                tail = kwargs.get("history_override") or []
                msgs = [LLMMessage(role=MessageRole.SYSTEM, content="sys")]
                msgs.append(
                    LLMMessage(
                        role=MessageRole.USER,
                        content="Earlier conversation summary: ...",
                    )
                )
                msgs.extend(
                    LLMMessage(role=MessageRole.ASSISTANT, content="tail a")
                    for _ in tail[-1:]
                )
                return SimpleNamespace(messages=msgs, compression=self.compression)

        return ContextTurn(plan=_Plan(), will_summarize=True)

    context = AgentLoopContext(
        agent=SimpleNamespace(id=uuid4(), team_id=uuid4()),
        conversation=SimpleNamespace(id=uuid4()),
        user=SimpleNamespace(id=uuid4()),
        user_message="do the task",
        model_id="m",
        tokenizer_model_id=None,
        model_provider="p",
        model_context_limit=100_000,
        model_max_output_tokens=1000,
        model_used="m",
        max_iterations=3,
        streaming=False,
        working_history_override=[],
        round_id=uuid4(),
        team_chat=provider,
        build_turn=build_turn,
        execute_tool_call=_tool_runner,
        formatter=lambda name, payload: f"event: {name}\n",
    )

    events: list[str] = []
    async for chunk in context and AgentLoop(context).run() or ():
        if chunk:
            events.append(chunk)

    names = [e.split(": ", 1)[-1].strip() for e in events]
    assert "compression_start" in names
    assert "compression_end" in names
    start = names.index("compression_start")
    end = names.index("compression_end")
    # Compression events are ordered before later content.
    assert start < end


@pytest.mark.asyncio
async def test_behavioral_smoke_cooperative_stop_partial(monkeypatch):
    """A stop requested between turns persists partial content as stopped."""
    from app.services import agent_round

    monkeypatch.setattr(
        agent_round, "persist_assistant_step", AsyncMock(return_value=1)
    )
    monkeypatch.setattr(agent_round, "persist_tool_result", AsyncMock(return_value=2))

    partial_content = {"value": ""}
    stop_now = {"flag": False}

    async def _team_chat(**kwargs):
        partial_content["value"] = "partial sentence"
        return _resp(content="partial sentence")

    async def build_turn(**kwargs):
        msgs = [LLMMessage(role=MessageRole.USER, content="hi")]
        return ContextTurn(prepared=SimpleNamespace(messages=msgs))

    async def _stop():
        return stop_now["flag"]

    calls = {"n": 0}

    async def _team_chat_after_stop(**kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            stop_now["flag"] = True
        return _resp(content="final")

    context = AgentLoopContext(
        agent=SimpleNamespace(id=uuid4(), team_id=uuid4()),
        conversation=SimpleNamespace(id=uuid4()),
        user=SimpleNamespace(id=uuid4()),
        user_message="hi",
        model_id="m",
        tokenizer_model_id=None,
        model_provider="p",
        model_context_limit=100_000,
        model_max_output_tokens=1000,
        model_used="m",
        max_iterations=5,
        streaming=False,
        working_history_override=[],
        round_id=uuid4(),
        team_chat=_team_chat_after_stop,
        build_turn=build_turn,
        stop_requested=_stop,
        formatter=None,
    )
    loop = AgentLoop(context)
    async for _ in loop.run():
        pass
    assert loop.result.manually_stopped is True


@pytest.mark.asyncio
@pytest.mark.parametrize("tool_name", ["write", "mcp_tasks_create_task"])
async def test_stream_emits_tool_call_before_tool_execution(monkeypatch, tool_name):
    """Only complete tool identities are visible before their execution."""
    from app.services import agent_round

    monkeypatch.setattr(
        agent_round, "persist_assistant_step", AsyncMock(return_value=1)
    )
    monkeypatch.setattr(agent_round, "persist_tool_result", AsyncMock(return_value=2))

    call_id = "call-write"
    provider_calls = 0
    events: list[tuple[str, dict]] = []

    async def provider_stream(**_kwargs):
        nonlocal provider_calls
        provider_calls += 1
        if provider_calls == 1:
            if tool_name.startswith("mcp_"):
                for fragment in ("m", "mc", "mcp_", "mcp_tasks_", "mcp_tasks_create_"):
                    yield ChatStreamChunk(
                        id="response-1",
                        model="m",
                        delta=ChatStreamDelta(
                            tool_call_starts=[_tool(fragment, call_id)]
                        ),
                    )
            yield ChatStreamChunk(
                id="response-1",
                model="m",
                delta=ChatStreamDelta(
                    tool_call_starts=[
                        ToolCall(
                            id=call_id,
                            function=FunctionCall(name=tool_name, arguments="{}"),
                        )
                    ]
                ),
            )
            yield ChatStreamChunk(
                id="response-1",
                model="m",
                delta=ChatStreamDelta(
                    tool_calls=[
                        ToolCall(
                            id=call_id,
                            function=FunctionCall(
                                name=tool_name,
                                arguments='{"path":"notes.txt","content":"hello"}',
                            ),
                        )
                    ]
                ),
                finish_reason=FinishReason.TOOL_CALLS,
                usage=Usage(prompt_tokens=10, completion_tokens=4, total_tokens=14),
            )
            return

        yield ChatStreamChunk(
            id="response-2",
            model="m",
            delta=ChatStreamDelta(content="done"),
            finish_reason=FinishReason.STOP,
            usage=Usage(prompt_tokens=12, completion_tokens=1, total_tokens=13),
        )

    def formatter(name: str, payload: dict) -> str:
        raw = payload.get("sse")
        if isinstance(raw, str):
            data = next(
                line[5:].strip()
                for line in raw.splitlines()
                if line.startswith("data:")
            )
            event_payload = json.loads(data)
        else:
            event_payload = payload
        events.append((name, event_payload))
        return f"event: {name}\n"

    async def tool_runner(name, arguments, **_kwargs):
        assert name == tool_name
        assert arguments == {"path": "notes.txt", "content": "hello"}
        assert events[0][0] == "tool_call"
        assert events[0][1]["tool_name"] == tool_name
        assert events[0][1]["arguments"] == {}
        assert events[1][0] == "tool_call"
        assert events[1][1]["arguments"] == arguments
        events.append(("tool_execution_started", {}))
        return {"result": "written"}

    async def build_turn(**_kwargs):
        return ContextTurn(
            prepared=SimpleNamespace(
                messages=[LLMMessage(role=MessageRole.USER, content="write it")]
            )
        )

    context = AgentLoopContext(
        agent=SimpleNamespace(id=uuid4(), team_id=uuid4()),
        conversation=SimpleNamespace(id=uuid4()),
        user=SimpleNamespace(id=uuid4()),
        user_message="write it",
        model_id="m",
        tokenizer_model_id=None,
        model_provider="p",
        model_context_limit=100_000,
        model_max_output_tokens=1000,
        model_used="m",
        max_iterations=3,
        streaming=True,
        round_id=uuid4(),
        team_chat_stream=provider_stream,
        build_turn=build_turn,
        execute_tool_call=tool_runner,
        tools=[{"type": "function", "function": {"name": tool_name}}],
        tool_display_names={tool_name: "Write"},
        formatter=formatter,
    )

    loop = AgentLoop(context)
    async for _ in loop.run():
        pass

    assert [name for name, _payload in events] == [
        "tool_call",
        "tool_call",
        "tool_execution_started",
        "tool_result",
        "content_delta",
    ]
    assert events[3][1]["is_error"] is False
    assert loop.result.full_content == "done"


@pytest.mark.asyncio
@pytest.mark.parametrize("description", ["Delete the selected event", "", None])
async def test_approval_pause_captures_only_matching_tool_description(
    monkeypatch, description
):
    from app.services import agent_round

    monkeypatch.setattr(
        agent_round, "persist_assistant_step", AsyncMock(return_value=2)
    )
    monkeypatch.setattr(agent_round, "persist_tool_result", AsyncMock(return_value=3))
    response = _resp(tool_calls=[_tool("mcp_calendar_delete", "call-1")])
    pause = {}

    async def team_chat(**_kwargs):
        return response

    async def build_turn(**_kwargs):
        return ContextTurn(
            prepared=SimpleNamespace(
                messages=[LLMMessage(role=MessageRole.USER, content="delete")]
            )
        )

    async def tool_runner(tool_name, _arguments, **_kwargs):
        return ToolInteractionRequest(
            tool_name=tool_name,
            arguments={"interaction_kind": "tool_approval", "execution_id": "exec-1"},
        )

    async def pause_for_user(**kwargs):
        pause.update(kwargs)

    context = AgentLoopContext(
        agent=SimpleNamespace(id=uuid4(), team_id=uuid4()),
        conversation=SimpleNamespace(id=uuid4()),
        user=SimpleNamespace(id=uuid4()),
        user_message="delete",
        model_id="m",
        tokenizer_model_id=None,
        model_provider="p",
        model_context_limit=100_000,
        model_max_output_tokens=1000,
        model_used="m",
        max_iterations=3,
        streaming=False,
        round_id=uuid4(),
        tools=[
            {
                "type": "function",
                "function": {"name": "other", "description": "Wrong operation"},
            },
            ToolDefinition(
                function=FunctionDefinition(
                    name="mcp_calendar_delete", description=description
                )
            ),
        ],
        team_chat=team_chat,
        build_turn=build_turn,
        execute_tool_call=tool_runner,
        pause_for_user=pause_for_user,
        formatter=lambda name, payload: name,
    )
    loop = AgentLoop(context)
    _ = [chunk async for chunk in loop.run()]
    assert loop.result.waiting_for_user
    assert pause["arguments"].get("tool_description") == (description or None)


@pytest.mark.asyncio
async def test_approval_pause_persists_original_tool_arguments(monkeypatch):
    """The paused call shows and stores the model's arguments, not the marker."""

    from app.services import agent_round

    persist_step = AsyncMock(return_value=2)
    monkeypatch.setattr(agent_round, "persist_assistant_step", persist_step)
    monkeypatch.setattr(agent_round, "persist_tool_result", AsyncMock(return_value=3))

    original = {"order_id": "A-100", "customer": {"id": "c-9"}}
    pause: dict = {}
    events: list[tuple[str, dict]] = []

    async def team_chat(**_kwargs):
        return _resp(
            tool_calls=[
                ToolCall(
                    id="call-cancel",
                    function=FunctionCall(
                        name="mcp_orders_cancel",
                        arguments=json.dumps(original),
                    ),
                )
            ]
        )

    async def build_turn(**_kwargs):
        return ContextTurn(
            prepared=SimpleNamespace(
                messages=[LLMMessage(role=MessageRole.USER, content="cancel")]
            )
        )

    async def tool_runner(tool_name, arguments, **_kwargs):
        # Tools may normalize their input in place; the paused call must not
        # inherit that mutation.
        arguments["search_engine"] = "auto"
        return ToolInteractionRequest(
            tool_name=tool_name,
            arguments={
                "interaction_kind": "tool_approval",
                "execution_id": "exec-cancel",
            },
        )

    async def pause_for_user(**kwargs):
        pause.update(kwargs)

    def formatter(name: str, payload: dict) -> str:
        raw = payload.get("sse")
        if isinstance(raw, str):
            data = next(
                line[5:].strip()
                for line in raw.splitlines()
                if line.startswith("data:")
            )
            events.append((name, json.loads(data)))
        else:
            events.append((name, payload))
        return name

    context = AgentLoopContext(
        agent=SimpleNamespace(id=uuid4(), team_id=uuid4()),
        conversation=SimpleNamespace(id=uuid4()),
        user=SimpleNamespace(id=uuid4()),
        user_message="cancel",
        model_id="m",
        tokenizer_model_id=None,
        model_provider="p",
        model_context_limit=100_000,
        model_max_output_tokens=1000,
        model_used="m",
        max_iterations=3,
        streaming=False,
        round_id=uuid4(),
        tools=[
            ToolDefinition(
                function=FunctionDefinition(
                    name="mcp_orders_cancel", description="Cancel an order"
                )
            )
        ],
        team_chat=team_chat,
        build_turn=build_turn,
        execute_tool_call=tool_runner,
        pause_for_user=pause_for_user,
        formatter=formatter,
    )
    loop = AgentLoop(context)
    output = [chunk async for chunk in loop.run()]

    # One complete-input event before execution, one after the pause; both
    # carry the original call. The interaction marker is never the arguments.
    assert output == ["tool_call", "tool_call"]
    assert loop.result.waiting_for_user is True
    # The durable marker still carries the execution reference.
    assert pause["arguments"] == {
        "interaction_kind": "tool_approval",
        "execution_id": "exec-cancel",
        "tool_description": "Cancel an order",
    }
    # Display/history/persistence keep exactly what the model supplied.
    assert persist_step.await_args.kwargs["tool_calls"][0]["arguments"] == original
    assert [name for name, _payload in events] == ["tool_call", "tool_call"]
    for _name, payload in events:
        assert payload == {
            "tool_call_id": "call-cancel",
            "tool_name": "mcp_orders_cancel",
            "tool_display_name": "mcp_orders_cancel",
            "arguments": original,
        }


@pytest.mark.asyncio
async def test_agent_loop_pauses_after_persisting_ask_user_call(monkeypatch):
    """An ask_user call persists its assistant step and waits non-terminally."""
    from app.services import agent_round

    persist_step = AsyncMock(return_value=2)
    persist_result = AsyncMock(return_value=3)
    monkeypatch.setattr(agent_round, "persist_assistant_step", persist_step)
    monkeypatch.setattr(agent_round, "persist_tool_result", persist_result)

    call_id = "call-ask"
    response = _resp(
        tool_calls=[
            ToolCall(
                id=call_id,
                function=FunctionCall(
                    name="ask_user",
                    arguments=json.dumps(
                        {
                            "questions": [
                                {
                                    "id": "target",
                                    "question": "Where?",
                                    "options": ["cloud", "local"],
                                },
                                {"id": "note", "question": "Note?", "required": False},
                            ]
                        }
                    ),
                ),
            )
        ]
    )
    pause = {}
    events: list[tuple[str, dict]] = []

    async def team_chat(**_kwargs):
        return response

    async def build_turn(**_kwargs):
        return ContextTurn(
            prepared=SimpleNamespace(
                messages=[LLMMessage(role=MessageRole.USER, content="choose")]
            )
        )

    async def tool_runner(tool_name, _arguments, **_kwargs):
        assert tool_name == "ask_user"
        return ToolInteractionRequest(
            tool_name="ask_user",
            arguments={
                "questions": [
                    {
                        "id": "target",
                        "question": "Where?",
                        "options": ["cloud", "local"],
                        "required": True,
                    },
                    {"id": "note", "question": "Note?", "required": False},
                ]
            },
        )

    async def pause_for_user(**kwargs):
        pause.update(kwargs)

    def formatter(name: str, payload: dict) -> str:
        events.append((name, payload))
        return name

    context = AgentLoopContext(
        agent=SimpleNamespace(id=uuid4(), team_id=uuid4()),
        conversation=SimpleNamespace(id=uuid4()),
        user=SimpleNamespace(id=uuid4()),
        user_message="choose",
        model_id="m",
        tokenizer_model_id=None,
        model_provider="p",
        model_context_limit=100_000,
        model_max_output_tokens=1000,
        model_used="m",
        max_iterations=3,
        streaming=False,
        round_id=uuid4(),
        team_chat=team_chat,
        build_turn=build_turn,
        execute_tool_call=tool_runner,
        pause_for_user=pause_for_user,
        formatter=formatter,
    )

    loop = AgentLoop(context)
    output = [chunk async for chunk in loop.run()]

    assert output == ["tool_call"]
    assert loop.result.waiting_for_user is True
    assert pause["tool_call_id"] == call_id
    assert pause["tool_name"] == "ask_user"
    assert pause["arguments"]["questions"][0]["id"] == "target"
    persist_step.assert_awaited_once()
    assert persist_step.await_args.kwargs["tool_calls"][0]["id"] == call_id
    persist_result.assert_not_awaited()


@pytest.mark.asyncio
async def test_agent_loop_pauses_ask_user_with_persist_step_per_tool(monkeypatch):
    """ask_user pauses correctly even when persist_step_per_tool is True."""
    from app.services import agent_round

    persist_step = AsyncMock(return_value=2)
    persist_result = AsyncMock(return_value=3)
    monkeypatch.setattr(agent_round, "persist_assistant_step", persist_step)
    monkeypatch.setattr(agent_round, "persist_tool_result", persist_result)

    call_id = "call-ask-step"
    response = _resp(
        tool_calls=[
            ToolCall(
                id=call_id,
                function=FunctionCall(
                    name="ask_user",
                    arguments=json.dumps(
                        {"questions": [{"id": "target", "question": "Where?"}]}
                    ),
                ),
            )
        ]
    )
    pause = {}

    async def team_chat(**_kwargs):
        return response

    async def build_turn(**_kwargs):
        return ContextTurn(
            prepared=SimpleNamespace(
                messages=[LLMMessage(role=MessageRole.USER, content="choose")]
            )
        )

    async def tool_runner(tool_name, _arguments, **_kwargs):
        return ToolInteractionRequest(
            tool_name="ask_user",
            arguments={
                "questions": [{"id": "target", "question": "Where?", "required": True}]
            },
        )

    async def pause_for_user(**kwargs):
        pause.update(kwargs)

    context = AgentLoopContext(
        agent=SimpleNamespace(id=uuid4(), team_id=uuid4()),
        conversation=SimpleNamespace(id=uuid4()),
        user=SimpleNamespace(id=uuid4()),
        user_message="choose",
        model_id="m",
        tokenizer_model_id=None,
        model_provider="p",
        model_context_limit=100_000,
        model_max_output_tokens=1000,
        model_used="m",
        max_iterations=3,
        streaming=False,
        persist_step_per_tool=True,
        round_id=uuid4(),
        team_chat=team_chat,
        build_turn=build_turn,
        execute_tool_call=tool_runner,
        pause_for_user=pause_for_user,
        formatter=lambda name, payload: name,
    )

    loop = AgentLoop(context)
    output = [chunk async for chunk in loop.run()]

    assert output == ["tool_call"]
    assert loop.result.waiting_for_user is True
    assert pause["tool_call_id"] == call_id
    persist_step.assert_awaited_once()
    assert persist_step.await_args.kwargs["tool_calls"][0]["id"] == call_id
    persist_result.assert_not_awaited()
