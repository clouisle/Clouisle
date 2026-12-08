"""Boundary conversions in the product harness adapter.

These cover the value mapping the core does not own: provider DTOs, content
parts, usage/stop details, tool directory shapes and event formatting. No
database, no model and no network are involved.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.llm.types import (
    ContentPart,
    ContentType,
    FinishReason,
    FunctionCall,
    ImageContent,
    Message as AppMessage,
    MessageRole,
    StopDetails,
    StopReason,
    ToolCall as AppToolCall,
    Usage as AppUsage,
)
from app.services import harness_runtime as runtime
from clouisle_harness.types import (
    ContentPart as CorePart,
    FinishReason as CoreFinish,
    Message as CoreMessage,
    StopDetails as CoreStop,
    StopReason as CoreStopReason,
    ToolCall as CoreToolCall,
    Usage,
)


def test_message_conversion_round_trips_parts_and_tool_calls():
    app_message = AppMessage(
        role=MessageRole.USER,
        content=[
            ContentPart(type=ContentType.TEXT, text="look"),
            ContentPart(
                type=ContentType.IMAGE,
                image=ImageContent(
                    url="https://example.test/x.png", mime_type="image/png"
                ),
            ),
            ContentPart(type=ContentType.FILE, file=None),
        ],
        reasoning_content="because",
        name="writer",
        tool_call_id="call-1",
        tool_calls=[
            AppToolCall(
                id="t1",
                function=FunctionCall(name="read_file", arguments='{"path": "a"}'),
            )
        ],
    )
    core = runtime.to_core_message(app_message)
    assert core.role == "user"
    assert core.content[0].type == "text"
    assert core.content[1].image["url"] == "https://example.test/x.png"
    assert core.tool_calls[0].name == "read_file"

    provider = runtime.to_provider_dict(core)
    assert provider["role"] == "user"
    assert provider["content"][0]["type"] == "text"
    assert provider["content"][1]["image"]["mime_type"] == "image/png"
    assert provider["tool_calls"][0]["function"]["name"] == "read_file"

    back = runtime.to_app_message(core)
    assert back.role == MessageRole.USER
    assert back.tool_call_id == "call-1"
    assert back.reasoning_content == "because"


def test_provider_message_stub_uses_model_dump():
    class Stub:
        def model_dump(self, **_kwargs):
            return {"role": "assistant", "content": "text"}

    message = runtime.provider_message_to_core(Stub())
    assert message.role == "assistant"
    assert message.content == "text"


def test_tool_call_arguments_accept_non_text():
    core = runtime._core_tool_call(
        SimpleNamespace(
            id="t", function=SimpleNamespace(name="n", arguments={"path": "a"})
        )
    )
    assert core.arguments == '{"path": "a"}'
    assert (
        runtime.AgentLoop._core_call(
            SimpleNamespace(id="x", name="n", arguments={})
        ).arguments
        == "{}"
    )
    assert (
        runtime.AgentLoop._core_call(SimpleNamespace(id="y", function=None)).id == "y"
    )


def test_usage_and_stop_details_conversions():
    assert runtime._to_core_usage(None) is None
    zero = runtime._to_core_usage(AppUsage())
    assert zero.prompt_tokens is None
    assert (
        runtime._to_core_usage(
            AppUsage(prompt_tokens=3, completion_tokens=2, cache_read_tokens=1)
        ).cache_read_tokens
        == 1
    )
    assert runtime._to_app_tool(None) is None
    assert runtime._to_app_tool(Usage(prompt_tokens=2)).prompt_tokens == 2

    assert runtime._core_stop_details(None) is None
    assert runtime._core_finish_reason(None) is None
    assert runtime._core_finish_reason(FinishReason.LENGTH) == CoreFinish.LENGTH
    assert (
        runtime._core_stop_details(StopDetails(reason=StopReason.PAUSE_TURN)).reason
        == CoreStopReason.PAUSE_TURN
    )
    assert (
        runtime._core_stop_details(SimpleNamespace(reason="native", raw="x")).reason
        is CoreStopReason.OTHER
    )
    assert runtime._core_stop_details(
        SimpleNamespace(reason=None, raw=None)
    ) == CoreStop(reason=None, raw=None)


def test_content_part_and_json_mapping_edge_cases():
    part = runtime._content_part_to_app(
        CorePart(type="image", image={"url": "u", "mime_type": "image/png"})
    )
    assert part.image.url == "u"
    assert runtime._content_part_from_app(part).image["mime_type"] == "image/png"

    class Slotted:
        __slots__ = ("stage",)

        def __init__(self):
            self.stage = "macro"

    assert runtime._json_mapping(SimpleNamespace(stage="macro"))["stage"] == "macro"
    assert runtime._json_mapping(Slotted()) == {"stage": "macro"}
    assert runtime._json_mapping(object()) == {}


def test_definition_name_and_workspace_reset_payloads():
    assert runtime._definition_name({"function": {"name": "a"}}) == "a"
    assert (
        runtime._definition_name(SimpleNamespace(function=SimpleNamespace(name="b")))
        == "b"
    )
    assert runtime._definition_name({"function": {}}) == ""
    notice = {"code": "WORKSPACE_RESET"}
    plain = runtime._include_workspace_reset_result("plain", [notice])
    assert "plain" in plain and "WORKSPACE_RESET" in plain
    listed = runtime._include_workspace_reset_result('["a"]', [notice])
    assert '{"result": ["a"]' in listed
    assert runtime._include_workspace_reset_result("{}", [notice]).startswith("{")


def _context(**overrides):
    values = dict(
        agent=SimpleNamespace(id="a", team_id="t"),
        conversation=SimpleNamespace(id="c"),
        user=SimpleNamespace(id="u"),
        model_id="m",
        tokenizer_model_id=None,
        model_provider="p",
        model_context_limit=1000,
        model_max_output_tokens=100,
        model_used="m",
        round_id=None,
        working_history_override=None,
        tools=None,
        tool_discovery=None,
        formatter=None,
        collect_dependency_metrics=False,
        persist_step_per_tool=False,
    )
    values.update(overrides)
    return runtime.AgentLoopContext(**values)


def test_state_and_provider_directory_shapes():
    context = _context(created_message_count=4, first_round_index=2)
    state = runtime._ProductState(context)
    assert state.created_message_count == 4
    state.created_message_count = 5
    assert context.created_message_count == 5
    assert state.next_round_index() == 2
    assert state.next_round_index() == 3
    state.mark_metrics_truncated()
    assert state.dependency_metrics_truncated is True
    state.result_owner = runtime.AgentLoopResult()
    state.mark_metrics_truncated()
    assert state.result_owner.dependency_metrics_truncated is True

    provider = runtime.ClouisleToolProvider(context, state)
    assert provider.declared_names() == []
    context.tools = [
        {"type": "function", "function": {"name": "dict_tool", "parameters": {}}},
        SimpleNamespace(
            function=SimpleNamespace(
                name="object_tool", description="d", parameters={"type": "object"}
            )
        ),
        SimpleNamespace(function=SimpleNamespace(name="")),
    ]
    context.tool_concurrency = lambda name: (
        "shared" if name == "dict_tool" else "exclusive"
    )
    specs = provider.tools_for_iteration(1)
    assert [(spec.name, spec.concurrency) for spec in specs] == [
        ("dict_tool", "shared"),
        ("object_tool", "exclusive"),
    ]
    assert provider.declared_names() == ["dict_tool", "object_tool"]


@pytest.mark.asyncio
async def test_provider_reduce_and_truncated_call_paths():
    context = _context(observability_run_id=None, round_id=None)
    state = runtime._ProductState(context)
    provider = runtime.ClouisleToolProvider(context, state)
    assert await provider.reduce_for_retry() == []

    class SecretDiscovery:
        async def reduce_for_retry(self):
            raise RuntimeError("no")

    context.tool_discovery = SecretDiscovery()
    assert await provider.reduce_for_retry() == []

    class UnsupportedDiscovery:
        pass

    context.tool_discovery = UnsupportedDiscovery()
    assert await provider.reduce_for_retry() == []

    from clouisle_harness.types import ToolContext

    truncated = await provider.execute(
        CoreToolCall(id="empty", name="", arguments="{}"),
        ToolContext(run_id="r", call_index=1),
    )
    assert truncated.is_error
    assert "truncated" in truncated.model_content


def test_event_formatting_edge_cases():
    context = _context(tool_display_names={"tool": "Tool"})
    loop = runtime.AgentLoop(context)
    assert (
        loop._map_event(
            runtime.RunEvent(
                sequence=1,
                type=runtime.EVENT_COMPRESSION_END,
                iteration=1,
                tool_call_id=None,
                payload={"compression": {}, "trigger": "x"},
            )
        )[0]
        == runtime.COMPRESSION_END
    )
    assert (
        loop._map_event(
            runtime.RunEvent(
                sequence=2,
                type=runtime.EVENT_TOOL_CALL_PAUSE,
                iteration=1,
                tool_call_id="c",
                payload={"id": "c", "name": "", "arguments": "{}"},
            )
        )
        is None
    )
    assert (
        loop._map_event(
            runtime.RunEvent(
                sequence=3,
                type=runtime.EVENT_TOOL_CALL_START,
                iteration=1,
                tool_call_id="c",
                payload={"id": "c", "name": "mcp_prefix", "arguments": "{}"},
            )
        )
        is None
    )
    assert (
        loop._map_event(
            runtime.RunEvent(
                sequence=4,
                type="unknown",
                iteration=1,
                tool_call_id=None,
                payload={},
            )
        )
        is None
    )
    assert loop._map_event(
        runtime.RunEvent(
            sequence=5,
            type=runtime.EVENT_COMPRESSION_START,
            iteration=1,
            tool_call_id=None,
            payload={},
        )
    ) == (runtime.COMPRESSION_START, {"stage": "macro", "trigger": "context_limit"})
    assert loop._map_event(
        runtime.RunEvent(
            sequence=6,
            type=runtime.EVENT_ITERATION_CAP_REACHED,
            iteration=1,
            tool_call_id=None,
            payload={"content": "cap"},
        )
    ) == (runtime.ITERATION_CAP_REACHED, {"content": "cap"})


def test_estimate_tokens_fallbacks(monkeypatch):
    context = _context()
    loop = runtime.AgentLoop(context)

    def boom(*_args, **_kwargs):
        raise RuntimeError("counter down")

    monkeypatch.setattr(runtime, "count_message_tokens", boom, raising=False)
    from app.llm import token_counter

    monkeypatch.setattr(token_counter, "count_message_tokens", boom)
    loop.context.count_tool_definition_tokens = boom
    from clouisle_harness.types import ToolSpec

    total = loop._estimate_tokens(
        [CoreMessage(role="user", content="abcd")],
        [ToolSpec(name="t", description=None, parameters={})],
    )
    assert total >= 1


@pytest.mark.asyncio
async def test_stream_without_a_provider_yields_nothing():
    context = _context(team_chat_stream=None)
    adapter = runtime.ClouisleModelAdapter(context)
    chunks = [
        chunk
        async for chunk in adapter.stream(runtime.ModelRequest(messages=[], tools=()))
    ]
    assert chunks == []


@pytest.mark.asyncio
async def test_unclassified_context_error_keeps_its_type(monkeypatch):
    from app.llm.errors import ContextLengthError

    async def failing_stream(**_kwargs):
        raise ContextLengthError(message="some other context problem")
        yield  # pragma: no cover

    context = _context(team_chat_stream=failing_stream)
    adapter = runtime.ClouisleModelAdapter(context)
    with pytest.raises(ContextLengthError):
        async for _chunk in adapter.stream(runtime.ModelRequest(messages=[], tools=())):
            pass


def test_state_metrics_without_a_result_owner_use_their_own_list():
    context = _context()
    state = runtime._ProductState(context)
    assert state.metrics() is state.dependency_metrics


@pytest.mark.asyncio
async def test_incomplete_readback_page_is_not_treated_as_a_stall():
    async def runner(name, _arguments, **_kwargs):
        if name == "read_tool_result":
            return {"ref": "r"}
        return {"ok": True}

    context = _context(execute_tool_call=runner)
    state = runtime._ProductState(context)
    provider = runtime.ClouisleToolProvider(context, state)
    result = await provider.execute(
        CoreToolCall(id="r1", name="read_tool_result", arguments="{}"),
        runtime.ToolContext(run_id="r", call_index=1),
    )
    assert not result.is_error
    assert state.readback_stalled is False


@pytest.mark.asyncio
async def test_host_persistence_no_ops_for_nameless_and_empty_content():
    context = _context(round_id=None, working_history_override=[])
    state = runtime._ProductState(context)
    provider = runtime.ClouisleToolProvider(context, state)
    adapter = runtime.ClouisleModelAdapter(context)
    host = runtime._ProductHost(context, state, provider, adapter)
    state.records["nameless"] = {
        "id": "nameless",
        "name": "",
        "display_name": "",
        "arguments": {},
        "display_result": "x",
        "llm_result": "x",
        "persist_result": None,
    }
    await host.persist_assistant_step(
        ["nameless"], iteration=1, content="", reasoning=""
    )
    await host.append_assistant_history(content="", reasoning="", iteration=1)
    assert context.working_history_override == []


def test_core_call_keeps_text_arguments():
    core = runtime.AgentLoop._core_call(
        SimpleNamespace(
            id="c",
            function=SimpleNamespace(name="n", arguments="{}"),
            provider_id="provider-call",
            thought_signature="signature",
        )
    )
    assert core.name == "n"
    assert core.arguments == "{}"
    assert core.provider_id == "provider-call"
    assert core.thought_signature == "signature"


def test_provider_metadata_round_trips_through_tool_call_conversions():
    app_call = AppToolCall(
        id="c1",
        function=FunctionCall(name="read_file", arguments='{"path": "a"}'),
        provider_id="provider-c1",
        thought_signature="c2ln",
    )

    core = runtime._core_tool_call(app_call)
    assert core.provider_id == "provider-c1"
    assert core.thought_signature == "c2ln"

    back = runtime._app_tool_call(core)
    assert back.provider_id == "provider-c1"
    assert back.thought_signature == "c2ln"

    provider = runtime.to_provider_dict(
        CoreMessage(role="assistant", content="", tool_calls=[core])
    )
    assert provider["tool_calls"][0]["provider_id"] == "provider-c1"
    assert provider["tool_calls"][0]["thought_signature"] == "c2ln"


def test_plain_tool_calls_omit_absent_provider_metadata():
    core = runtime._core_tool_call(
        AppToolCall(id="c1", function=FunctionCall(name="n", arguments="{}"))
    )
    assert core.provider_id is None
    assert core.thought_signature is None
    app_call = runtime._app_tool_call(core)
    assert app_call.provider_id is None
    assert app_call.thought_signature is None


def test_provider_parts_round_trip_without_leaking_into_tool_arguments():
    parts = [
        {"text": "plan", "thought_signature": "c2ln"},
        {"function_call": {"name": "read_file", "args": {"path": "a"}}},
    ]
    core = CoreMessage(
        role="assistant",
        content="plan",
        tool_calls=[CoreToolCall(id="c1", name="read_file", arguments='{"path":"a"}')],
        provider_parts=parts,
    )

    app_message = runtime.to_app_message(core)
    assert app_message.provider_parts == parts
    assert app_message.tool_calls[0].function.arguments == '{"path":"a"}'

    back = runtime.to_core_message(app_message)
    assert back.provider_parts == parts
    provider = runtime.to_provider_dict(core)
    assert provider["provider_parts"] == parts
    assert "thought_signature" not in provider["tool_calls"][0]["function"]


def test_compression_end_with_a_non_mapping_payload():
    context = _context()
    loop = runtime.AgentLoop(context)
    from types import SimpleNamespace as NS

    mapped = loop._map_event(
        runtime.RunEvent(
            sequence=1,
            type=runtime.EVENT_COMPRESSION_END,
            iteration=1,
            tool_call_id=None,
            payload={"compression": NS(stage="macro"), "trigger": "x"},
        )
    )
    assert mapped[0] == runtime.COMPRESSION_END
    assert mapped[1]["compression"].stage == "macro"


@pytest.mark.asyncio
async def test_facade_rethrows_an_uncaused_overflow():
    from clouisle_harness.errors import ContextOverflowError

    async def build(**_kwargs):
        raise ContextOverflowError("preflight overflow")

    context = _context(build_turn=build, formatter=None)
    context.max_iterations = 1
    loop = runtime.AgentLoop(context)
    with pytest.raises(ContextOverflowError):
        async for _event in loop.run():
            pass


def test_context_strategy_rejects_bad_turn_shapes():
    import asyncio

    context = _context()
    state = runtime._ProductState(context)
    provider = runtime.ClouisleToolProvider(context, state)
    strategy = runtime.ClouisleContextStrategy(context, state, provider)

    async def bad(**_kwargs):
        return object()

    context.build_turn = bad
    from clouisle_harness.types import ContextRequest, Message as CoreMessage

    request = ContextRequest(
        messages=[CoreMessage(role="user", content="hi")],
        tools=[],
        input_budget=100,
        retry=0,
        estimate_tokens=lambda *_args: 1,
        model=object(),
    )
    with pytest.raises(TypeError):
        asyncio.run(strategy.prepare(request))


@pytest.mark.asyncio
async def test_persist_assistant_step_includes_core_synthesized_calls(monkeypatch):
    from clouisle_harness.types import ToolCall as CoreToolCall

    context = _context()
    context.round_id = "round-1"
    context.tool_display_names = {"search": "Web Search"}
    state = runtime._ProductState(context)
    provider = runtime.ClouisleToolProvider(context, state)
    adapter = runtime.ClouisleModelAdapter(context)
    host = runtime._ProductHost(context, state, provider, adapter)

    persisted_calls: list[list[dict]] = []

    async def fake_persist_assistant_step(**kwargs):
        persisted_calls.append(list(kwargs["tool_calls"]))

    monkeypatch.setattr(
        runtime.agent_round, "persist_assistant_step", fake_persist_assistant_step
    )
    # Call ID is not in state.records (e.g. skipped on cooperative stop before execute()).
    await host.persist_assistant_step(
        ["skip-1"],
        iteration=1,
        content="checking",
        reasoning="",
        calls=[CoreToolCall(id="skip-1", name="search", arguments='{"q": "test"}')],
    )
    assert persisted_calls == [
        [
            {
                "id": "skip-1",
                "name": "search",
                "display_name": "Web Search",
                "arguments": {"q": "test"},
            }
        ]
    ]
    assert len(context.working_history_override) == 1
    assert context.working_history_override[0]["tool_calls"][0]["id"] == "skip-1"


@pytest.mark.asyncio
async def test_persist_assistant_step_merges_metadata_into_execution_record(
    monkeypatch,
):
    from clouisle_harness.types import ToolCall as CoreToolCall

    context = _context()
    context.round_id = "round-1"
    context.tool_display_names = {"search": "Web Search"}
    state = runtime._ProductState(context)
    state.records["c1"] = {
        "id": "c1",
        "name": "search",
        "display_name": "Web Search",
        "arguments": {"q": "x"},
        "display_result": "x",
        "llm_result": "x",
        "persist_result": None,
    }
    provider = runtime.ClouisleToolProvider(context, state)
    adapter = runtime.ClouisleModelAdapter(context)
    host = runtime._ProductHost(context, state, provider, adapter)

    persisted_calls: list[list[dict]] = []

    async def fake_persist_assistant_step(**kwargs):
        persisted_calls.append(list(kwargs["tool_calls"]))

    monkeypatch.setattr(
        runtime.agent_round, "persist_assistant_step", fake_persist_assistant_step
    )
    await host.persist_assistant_step(
        ["c1"],
        iteration=1,
        content="checking",
        reasoning="",
        calls=[
            CoreToolCall(
                id="c1",
                name="search",
                arguments='{"q": "x"}',
                provider_id="provider-c1",
                thought_signature="c2ln",
            )
        ],
    )
    assert persisted_calls == [
        [
            {
                "id": "c1",
                "name": "search",
                "display_name": "Web Search",
                "arguments": {"q": "x"},
                "provider_id": "provider-c1",
                "thought_signature": "c2ln",
            }
        ]
    ]
    history_calls = context.working_history_override[0]["tool_calls"]
    assert history_calls[0]["provider_id"] == "provider-c1"
    assert history_calls[0]["thought_signature"] == "c2ln"
