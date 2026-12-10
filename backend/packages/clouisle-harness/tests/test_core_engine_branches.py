"""Branch-level contract tests for the core engine and value types."""

from __future__ import annotations

import asyncio
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from clouisle_harness import (
    BudgetedContextStrategy,
    Checkpoint,
    CheckpointError,
    ConfigurationError,
    ContextOverflowError,
    FinishReason,
    Harness,
    Message,
    ModelChunk,
    ModelReply,
    ModelRequest,
    PauseKind,
    ResumeInput,
    RunEvent,
    RunLimits,
    RunRequest,
    RunStatus,
    StaticContextStrategy,
    StopDetails,
    StopReason,
    ToolCall,
    ToolPause,
    ToolResult,
    Usage,
)
from clouisle_harness.engine import reduce_history_messages, safe_arguments
from support import RecordingTools, ScriptedModel, call, user


class ValueTypeTests(unittest.TestCase):
    def test_usage_addition_preserves_unknown_counters(self) -> None:
        left = Usage(prompt_tokens=2, completion_tokens=None)
        right = Usage(prompt_tokens=None, completion_tokens=3, total_tokens=None)
        total = left + right
        self.assertEqual(total.prompt_tokens, 2)
        self.assertEqual(total.completion_tokens, 3)
        self.assertIsNone(total.total_tokens)
        self.assertIn("cache_read_tokens", total.as_dict())

    def test_tool_call_arguments_tolerate_invalid_text(self) -> None:
        self.assertEqual(
            ToolCall(id="a", name="n", arguments="not-json").parsed_arguments(), {}
        )
        self.assertEqual(
            ToolCall(id="a", name="n", arguments='["list"]').parsed_arguments(), {}
        )

    def test_safe_arguments_accepts_mappings_and_ignores_non_objects(self) -> None:
        mapping = {"path": "a.txt"}
        self.assertIs(safe_arguments(mapping), mapping)
        self.assertEqual(safe_arguments("not-json"), {})
        self.assertEqual(safe_arguments('["x"]'), {})

    def test_run_limits_reject_invalid_types(self) -> None:
        cases = (
            {"max_iterations": True},
            {"max_iterations": 0},
            {"context_limit": 0},
            {"context_limit": 100},
            {"max_output_tokens": 10},
            {"deadline_seconds": "soon"},
            {"deadline_seconds": 0},
            {"deadline_seconds": float("nan")},
            {"deadline_seconds": float("inf")},
            {},
        )
        for kwargs in cases:
            with self.subTest(**kwargs):
                with self.assertRaises(ValueError):
                    RunLimits(**kwargs)

    def test_tool_pause_requires_a_mapping(self) -> None:
        with self.assertRaises(TypeError):
            ToolPause(kind=PauseKind.QUESTION, input=["x"])  # type: ignore[arg-type]

    def test_history_reduction_requires_evidence(self) -> None:
        messages = [user("a"), user("b")]
        reduced, dropped, protected, notice = reduce_history_messages(
            messages, drop_all=True
        )
        self.assertEqual(dropped, 0)
        self.assertEqual(reduced, messages)
        self.assertEqual(protected, set())
        self.assertIsNone(notice)


class StaticContextTests(unittest.IsolatedAsyncioTestCase):
    async def test_static_strategy_passes_the_view_through(self) -> None:
        model = ScriptedModel([ModelReply(content="ok", usage=Usage())])
        tools = RecordingTools([], lambda *_: ToolResult("unused"))
        harness = Harness(model, [tools], StaticContextStrategy())
        result = await harness.run(
            RunRequest(
                run_id="static",
                messages=[user("hi")],
                limits=RunLimits(max_iterations=1),
            )
        )
        self.assertEqual(result.status, RunStatus.COMPLETED)
        self.assertEqual([m.content for m in model.requests[0].messages], ["hi"])


class _BrokenStream:
    def __init__(self) -> None:
        self.closed = 0

    def __aiter__(self):
        return self

    async def __anext__(self):
        raise ContextOverflowError("input too long for the context window")

    async def aclose(self):
        self.closed += 1
        raise RuntimeError("close failed")


class _BrokenModel:
    def __init__(self) -> None:
        self.streams: list[_BrokenStream] = []

    def stream(self, request: ModelRequest):
        stream = _BrokenStream()
        self.streams.append(stream)
        return stream

    async def complete(self, request: ModelRequest) -> ModelReply:
        raise AssertionError("complete must not be used")


class _CancellingModel:
    def stream(self, request: ModelRequest):
        raise AssertionError("stream must not be used")

    async def complete(self, request: ModelRequest) -> ModelReply:
        raise asyncio.CancelledError


class _FailingModel:
    def stream(self, request: ModelRequest):
        raise AssertionError("stream must not be used")

    async def complete(self, request: ModelRequest) -> ModelReply:
        raise RuntimeError("provider down")


class EngineErrorTests(unittest.IsolatedAsyncioTestCase):
    def _tools(self):
        return RecordingTools(["noop"], lambda *_: ToolResult("ok"))

    async def test_unrecoverable_stream_overflow_closes_the_stream(self) -> None:
        model = _BrokenModel()
        harness = Harness(model, [self._tools()], BudgetedContextStrategy())
        with self.assertRaises(ContextOverflowError):
            await harness.run(
                RunRequest(
                    run_id="broken-stream",
                    messages=[user("hi")],
                    limits=RunLimits(max_iterations=1),
                )
            )
        self.assertEqual(model.streams[0].closed, 1)

    async def test_cancellation_propagates(self) -> None:
        harness = Harness(
            _CancellingModel(), [self._tools()], BudgetedContextStrategy()
        )
        with self.assertRaises(asyncio.CancelledError):
            await harness.run(
                RunRequest(
                    run_id="cancel",
                    messages=[user("hi")],
                    limits=RunLimits(max_iterations=1),
                    streaming=False,
                )
            )

    async def test_generic_provider_failure_propagates(self) -> None:
        harness = Harness(_FailingModel(), [self._tools()], BudgetedContextStrategy())
        with self.assertRaises(RuntimeError):
            await harness.run(
                RunRequest(
                    run_id="fail",
                    messages=[user("hi")],
                    limits=RunLimits(max_iterations=1),
                    streaming=False,
                )
            )

    async def test_tool_provider_returning_a_bad_value_is_a_configuration_error(
        self,
    ) -> None:
        class BadProvider:
            async def tools(self):
                return await self._specs()

            async def _specs(self):
                from clouisle_harness.types import ToolSpec

                return [ToolSpec(name="bad", description=None, parameters={})]

            async def execute(self, call, context):
                return "not-a-result"

        class ReplyModel:
            def __init__(self):
                self.calls = 0

            def stream(self, request):
                raise AssertionError

            async def complete(self, request):
                self.calls += 1
                if self.calls == 1:
                    return ModelReply(
                        tool_calls=[call("b", "bad")],
                        finish_reason=FinishReason.TOOL_CALLS,
                        usage=Usage(prompt_tokens=1, completion_tokens=1),
                    )
                return ModelReply(content="done", usage=Usage())

        harness = Harness(ReplyModel(), [BadProvider()], BudgetedContextStrategy())
        with self.assertRaises(ConfigurationError):
            await harness.run(
                RunRequest(
                    run_id="bad-tool",
                    messages=[user("hi")],
                    limits=RunLimits(max_iterations=2),
                    streaming=False,
                )
            )

    async def test_shared_tool_cancellation_propagates(self) -> None:
        from clouisle_harness.types import ToolSpec

        class SharedTools:
            def __init__(self) -> None:
                self.calls = 0

            async def tools(self):
                return [
                    ToolSpec(
                        name="a", description=None, parameters={}, concurrency="shared"
                    ),
                    ToolSpec(
                        name="b", description=None, parameters={}, concurrency="shared"
                    ),
                ]

            async def execute(self, call, context):
                raise asyncio.CancelledError

        class Model:
            def stream(self, request):
                raise AssertionError

            async def complete(self, request):
                return ModelReply(
                    tool_calls=[call("a1", "a"), call("b1", "b")],
                    finish_reason=FinishReason.TOOL_CALLS,
                    usage=Usage(prompt_tokens=1, completion_tokens=1),
                )

        harness = Harness(Model(), [SharedTools()], BudgetedContextStrategy())
        with self.assertRaises(asyncio.CancelledError):
            await harness.run(
                RunRequest(
                    run_id="shared-cancel",
                    messages=[user("hi")],
                    limits=RunLimits(max_iterations=2),
                    streaming=False,
                )
            )

    async def test_shared_sibling_failure_becomes_an_error_result(self) -> None:
        from clouisle_harness.types import ToolSpec

        class SharedTools:
            async def tools(self):
                return [
                    ToolSpec(
                        name="a", description=None, parameters={}, concurrency="shared"
                    ),
                    ToolSpec(
                        name="b", description=None, parameters={}, concurrency="shared"
                    ),
                ]

            async def execute(self, call, context):
                if call.name == "a":
                    raise RuntimeError("a failed")
                return ToolResult(model_content="b ok")

        class Model:
            def __init__(self):
                self.requests = []

            def stream(self, request):
                raise AssertionError

            async def complete(self, request):
                self.requests.append(request)
                if len(self.requests) == 1:
                    return ModelReply(
                        tool_calls=[call("a1", "a"), call("b1", "b")],
                        finish_reason=FinishReason.TOOL_CALLS,
                        usage=Usage(prompt_tokens=1, completion_tokens=1),
                    )
                return ModelReply(content="done", usage=Usage())

        model = Model()
        harness = Harness(model, [SharedTools()], BudgetedContextStrategy())
        result = await harness.run(
            RunRequest(
                run_id="shared-fail",
                messages=[user("hi")],
                limits=RunLimits(max_iterations=2),
                streaming=False,
            )
        )
        self.assertEqual(result.content, "done")
        tool_messages = [m for m in model.requests[1].messages if m.role == "tool"]
        self.assertIn("a failed", tool_messages[0].content)
        self.assertEqual(tool_messages[1].content, "b ok")

    async def test_bad_context_preparation_is_a_configuration_error(self) -> None:
        class BadStrategy:
            async def prepare(self, request):
                return object()

        harness = Harness(
            ScriptedModel([ModelReply(content="never")]),
            [self._tools()],
            BadStrategy(),
        )
        with self.assertRaises(ConfigurationError):
            await harness.run(
                RunRequest(
                    run_id="bad-context",
                    messages=[user("hi")],
                    limits=RunLimits(max_iterations=1),
                )
            )


class HarnessValidationTests(unittest.TestCase):
    def test_constructor_rejects_incomplete_components(self) -> None:
        class NoModel:
            pass

        class NoStrategy:
            pass

        class NoProvider:
            pass

        with self.assertRaises(ConfigurationError):
            Harness(NoModel(), [NoProvider()], StaticContextStrategy())
        with self.assertRaises(ConfigurationError):
            Harness(ScriptedModel([]), [], StaticContextStrategy())
        with self.assertRaises(ConfigurationError):
            Harness(ScriptedModel([]), [NoProvider()], StaticContextStrategy())
        with self.assertRaises(ConfigurationError):
            Harness(
                ScriptedModel([]),
                [RecordingTools([], lambda *_: ToolResult("unused"))],
                NoStrategy(),
            )


class CheckpointValidationTests(unittest.IsolatedAsyncioTestCase):
    def _checkpoint(self, **overrides) -> Checkpoint:
        values = dict(
            schema_version=1,
            run_id="run",
            iteration=1,
            messages=[user("go")],
            pending_tool_call=call("p", "ask"),
            pending_pause=ToolPause(kind=PauseKind.QUESTION, input={}),
            visible_tool_names=("ask",),
        )
        values.update(overrides)
        return Checkpoint(**values)

    async def _resume(self, harness: Harness, checkpoint, tool_call_id="p"):
        return await harness.run(
            RunRequest(
                run_id="run",
                messages=[],
                limits=RunLimits(max_iterations=2),
            ),
            resume=ResumeInput(
                tool_call_id=tool_call_id,
                result=ToolResult(model_content="x"),
                checkpoint=checkpoint,
            ),
        )

    async def test_invalid_checkpoints_fail_before_any_io(self) -> None:
        tools = RecordingTools(["ask"], lambda *_: ToolResult("never"))
        cases = [
            ({"schema_version": 2}, "p"),
            ({"run_id": "other"}, "p"),
            ({"plugin_ids": ("x",)}, "p"),
        ]
        for overrides, tool_call_id in cases:
            model = ScriptedModel([ModelReply(content="never")])
            harness = Harness(model, [tools], BudgetedContextStrategy())
            checkpoint = self._checkpoint(**overrides)
            with self.subTest(overrides=overrides):
                with self.assertRaises(CheckpointError):
                    await self._resume(harness, checkpoint, tool_call_id)
                self.assertEqual(model.requests, [])
        # Not a Checkpoint object at all.
        model = ScriptedModel([ModelReply(content="never")])
        harness = Harness(model, [tools], BudgetedContextStrategy())
        with self.assertRaises(CheckpointError):
            await self._resume(harness, {"not": "a checkpoint"})
        self.assertEqual(model.requests, [])

    async def test_no_store_and_no_checkpoint_is_an_error(self) -> None:
        harness = Harness(
            ScriptedModel([ModelReply(content="never")]),
            [RecordingTools(["ask"], lambda *_: ToolResult("never"))],
            BudgetedContextStrategy(),
        )
        with self.assertRaises(CheckpointError):
            await harness.run(
                RunRequest(
                    run_id="run",
                    messages=[],
                    limits=RunLimits(max_iterations=2),
                ),
                resume=ResumeInput(
                    tool_call_id="p", result=ToolResult(model_content="x")
                ),
            )


class StreamStopDetailTests(unittest.IsolatedAsyncioTestCase):
    async def test_pause_turn_without_tools_replays_and_resamples(self) -> None:
        from clouisle_harness.types import StopDetails

        class PausingModel:
            def __init__(self):
                self.calls = 0

            def stream(self, request: ModelRequest):
                return self._stream()

            async def _stream(self):
                self.calls += 1
                if self.calls == 1:
                    yield ModelChunk(
                        content="partial",
                        finish_reason=FinishReason.STOP,
                        stop_details=StopDetails(reason=StopReason.PAUSE_TURN),
                    )
                    return
                yield ModelChunk(content="final")

            async def complete(self, request: ModelRequest) -> ModelReply:
                raise AssertionError

        harness = Harness(
            PausingModel(),
            [RecordingTools([], lambda *_: ToolResult("unused"))],
            BudgetedContextStrategy(),
        )
        result = await harness.run(
            RunRequest(
                run_id="pause-turn",
                messages=[user("hi")],
                limits=RunLimits(max_iterations=4),
            )
        )
        self.assertEqual(result.content, "final")

    async def test_pause_turn_parts_are_not_replaced_by_the_empty_fallback(
        self,
    ) -> None:
        class PauseTurnPartsModel:
            def __init__(self) -> None:
                self.requests: list[ModelRequest] = []
                self.complete_calls = 0

            def stream(self, request: ModelRequest):
                self.requests.append(request)
                return self._stream()

            async def _stream(self):
                if len(self.requests) == 1:
                    # Anthropic's pause_turn can carry only a server_tool_use
                    # block: no text, reasoning or client tool calls.
                    yield ModelChunk(
                        provider_parts=[
                            {
                                "type": "server_tool_use",
                                "id": "s1",
                                "name": "web_search",
                                "input": {},
                            }
                        ],
                        finish_reason=FinishReason.STOP,
                        stop_details=StopDetails(
                            reason=StopReason.PAUSE_TURN, raw="pause_turn"
                        ),
                    )
                    return
                yield ModelChunk(content="final")

            async def complete(self, request: ModelRequest) -> ModelReply:
                self.complete_calls += 1
                return ModelReply(content="fallback")

        model = PauseTurnPartsModel()
        harness = Harness(
            model,
            [RecordingTools([], lambda *_: ToolResult("unused"))],
            BudgetedContextStrategy(),
        )
        result = await harness.run(
            RunRequest(
                run_id="pause-turn-parts",
                messages=[user("hi")],
                limits=RunLimits(max_iterations=4),
            )
        )
        self.assertEqual(result.content, "final")
        # The fallback request cannot include the paused assistant turn.
        self.assertEqual(model.complete_calls, 0)
        self.assertEqual(len(model.requests), 2)
        assistants = [
            message
            for message in model.requests[1].messages
            if message.role == "assistant"
        ]
        self.assertEqual(len(assistants), 1)
        self.assertEqual(
            assistants[0].provider_parts,
            [
                {
                    "type": "server_tool_use",
                    "id": "s1",
                    "name": "web_search",
                    "input": {},
                }
            ],
        )

    async def test_genuinely_empty_stream_still_uses_the_fallback(self) -> None:
        class EmptyStreamModel:
            def __init__(self) -> None:
                self.complete_calls = 0

            def stream(self, request: ModelRequest):
                return self._stream()

            async def _stream(self):
                yield ModelChunk(finish_reason=FinishReason.STOP)

            async def complete(self, request: ModelRequest) -> ModelReply:
                self.complete_calls += 1
                return ModelReply(content="recovered")

        model = EmptyStreamModel()
        harness = Harness(
            model,
            [RecordingTools([], lambda *_: ToolResult("unused"))],
            BudgetedContextStrategy(),
        )
        result = await harness.run(
            RunRequest(
                run_id="empty-stream-fallback",
                messages=[user("hi")],
                limits=RunLimits(max_iterations=2),
            )
        )
        self.assertEqual(result.content, "recovered")
        self.assertEqual(model.complete_calls, 1)

    async def test_incomplete_tool_announcement_emits_event_without_orphan_history(
        self,
    ) -> None:
        class TruncatedModel:
            def __init__(self) -> None:
                self.requests: list[ModelRequest] = []

            def stream(self, request: ModelRequest):
                self.requests.append(request)
                return self._stream()

            async def _stream(self):
                yield ModelChunk(
                    tool_call_starts=[call("t_incomplete", "noop")],
                )
                yield ModelChunk(finish_reason=FinishReason.LENGTH)

            async def complete(self, request: ModelRequest) -> ModelReply:
                raise AssertionError

        events = []

        class Sink:
            def on_event(self, event) -> None:
                events.append(event)

        tools = RecordingTools(["noop"], lambda *_: ToolResult("ok"))
        model = TruncatedModel()
        harness = Harness(model, [tools], BudgetedContextStrategy(), observers=[Sink()])
        result = await harness.run(
            RunRequest(
                run_id="truncated-start",
                messages=[user("hi")],
                limits=RunLimits(max_iterations=1),
            )
        )
        self.assertEqual(result.status, RunStatus.COMPLETED)
        self.assertEqual(tools.calls, [])
        result_events = [e for e in events if e.type == "tool_result"]
        self.assertEqual(len(result_events), 1)
        self.assertEqual(result_events[0].tool_call_id, "t_incomplete")
        self.assertIn("tool_call_truncated", result_events[0].payload["model_result"])

    async def test_stream_closes_on_early_break_and_sync_creation_overflow(
        self,
    ) -> None:
        closed: list[str] = []

        class EarlyCloseStream:
            def __init__(self):
                self.items = [
                    ModelChunk(
                        content="ok",
                        finish_reason=FinishReason.STOP,
                        usage=Usage(prompt_tokens=1, completion_tokens=1),
                    ),
                    ModelChunk(content="ignored"),
                ]

            def __aiter__(self):
                return self

            async def __anext__(self):
                if not self.items:
                    raise StopAsyncIteration
                return self.items.pop(0)

            async def aclose(self):
                closed.append("closed")

        class SyncOverflowThenOkModel:
            def __init__(self):
                self.calls = 0

            def stream(self, request: ModelRequest):
                self.calls += 1
                if self.calls == 1:
                    raise ContextOverflowError("sync overflow", retryable=True)
                return EarlyCloseStream()

            async def complete(self, request: ModelRequest) -> ModelReply:
                raise AssertionError

        tools = RecordingTools([], lambda *_: ToolResult("ok"))
        harness = Harness(SyncOverflowThenOkModel(), [tools], BudgetedContextStrategy())
        result = await harness.run(
            RunRequest(
                run_id="early-close",
                messages=[
                    user("hi"),
                    Message(role="assistant", content="old reply " * 40),
                    user("go"),
                ],
                limits=RunLimits(max_iterations=2),
            )
        )
        self.assertEqual(result.content, "ok")
        self.assertEqual(closed, ["closed"])

    async def test_shared_tool_pause_does_not_replay_completed_siblings(
        self,
    ) -> None:
        from clouisle_harness.types import ToolSpec

        executed: list[str] = []

        class SharedMixedTools:
            async def tools(self):
                return [
                    ToolSpec(
                        name="s1", description=None, parameters={}, concurrency="shared"
                    ),
                    ToolSpec(
                        name="s_pause",
                        description=None,
                        parameters={},
                        concurrency="shared",
                    ),
                    ToolSpec(
                        name="s2", description=None, parameters={}, concurrency="shared"
                    ),
                    ToolSpec(
                        name="after",
                        description=None,
                        parameters={},
                        concurrency="exclusive",
                    ),
                ]

            async def execute(self, tc, _context):
                executed.append(tc.name)
                if tc.name == "s_pause":
                    return ToolPause(kind=PauseKind.APPROVAL, input={})
                return ToolResult(model_content=f"ok:{tc.name}")

        model = ScriptedModel(
            [
                ModelReply(
                    tool_calls=[
                        call("c1", "s1"),
                        call("c2", "s_pause"),
                        call("c3", "s2"),
                        call("c4", "after"),
                    ],
                    finish_reason=FinishReason.TOOL_CALLS,
                    usage=Usage(prompt_tokens=1, completion_tokens=1),
                ),
                ModelReply(content="done", usage=Usage()),
            ]
        )
        harness = Harness(model, [SharedMixedTools()], BudgetedContextStrategy())
        waiting = await harness.run(
            RunRequest(
                run_id="shared-pause",
                messages=[user("go")],
                limits=RunLimits(max_iterations=3),
            )
        )
        self.assertEqual(waiting.status, RunStatus.WAITING)
        assert waiting.checkpoint is not None
        self.assertEqual(waiting.checkpoint.pending_tool_call.id, "c2")
        self.assertEqual(
            [c.id for c in waiting.checkpoint.remaining_tool_calls], ["c4"]
        )
        executed.clear()
        resumed = await harness.run(
            RunRequest(
                run_id="shared-pause",
                messages=[],
                limits=RunLimits(max_iterations=3),
            ),
            resume=ResumeInput(
                tool_call_id="c2",
                result=ToolResult(model_content="approved"),
                checkpoint=waiting.checkpoint,
            ),
        )
        self.assertEqual(resumed.status, RunStatus.COMPLETED)
        self.assertEqual(executed, ["after"])

    async def test_deadline_cancels_hanging_model_and_blocks_second_exclusive_tool(
        self,
    ) -> None:
        class HangingModel:
            def stream(self, request):
                raise AssertionError

            async def complete(self, request):
                await asyncio.sleep(5.0)
                return ModelReply(content="never")

        tools = RecordingTools(["noop"], lambda *_: ToolResult("ok"))
        harness = Harness(HangingModel(), [tools], BudgetedContextStrategy())
        result = await harness.run(
            RunRequest(
                run_id="hang-deadline",
                messages=[user("hi")],
                limits=RunLimits(deadline_seconds=0.02),
                streaming=False,
            )
        )
        self.assertEqual(result.status, RunStatus.DEADLINE_EXCEEDED)

        ran: list[str] = []
        entered_first = asyncio.Event()

        async def slow_tool(tc, _ctx):
            ran.append(tc.name)
            if tc.name == "first":
                entered_first.set()
            await asyncio.sleep(5.0)
            return ToolResult("ok")

        model2 = ScriptedModel(
            [
                ModelReply(
                    tool_calls=[call("a", "first"), call("b", "second")],
                    finish_reason=FinishReason.TOOL_CALLS,
                    usage=Usage(prompt_tokens=1, completion_tokens=1),
                )
            ]
        )
        harness2 = Harness(
            model2,
            [RecordingTools(["first", "second"], slow_tool)],
            BudgetedContextStrategy(),
        )
        task2 = asyncio.create_task(
            harness2.run(
                RunRequest(
                    run_id="batch-deadline",
                    messages=[user("hi")],
                    limits=RunLimits(deadline_seconds=0.15),
                )
            )
        )
        await asyncio.wait_for(entered_first.wait(), timeout=2.0)
        result2 = await task2
        self.assertEqual(result2.status, RunStatus.DEADLINE_EXCEEDED)
        self.assertEqual(ran, ["first"])

    async def test_shared_double_pause_and_multi_provider_resume_routing(self) -> None:
        from clouisle_harness.types import ToolSpec

        class SharedPauseBoth:
            async def tools(self):
                return [
                    ToolSpec(
                        name="p1", description=None, parameters={}, concurrency="shared"
                    ),
                    ToolSpec(
                        name="p2", description=None, parameters={}, concurrency="shared"
                    ),
                ]

            async def execute(self, tc, _ctx):
                return ToolPause(kind=PauseKind.APPROVAL, input={})

        harness_p = Harness(
            ScriptedModel(
                [
                    ModelReply(
                        tool_calls=[call("id1", "p1"), call("id2", "p2")],
                        finish_reason=FinishReason.TOOL_CALLS,
                        usage=Usage(prompt_tokens=1, completion_tokens=1),
                    )
                ]
            ),
            [SharedPauseBoth()],
            BudgetedContextStrategy(),
        )
        wait_p = await harness_p.run(
            RunRequest(
                run_id="double-pause",
                messages=[user("go")],
                limits=RunLimits(max_iterations=2),
            )
        )
        self.assertEqual(wait_p.status, RunStatus.WAITING)

        # Multi-provider routing when a tool disappears from fresh discovery.
        first_provider = RecordingTools(["ask"], _pause_tool_fn("ask"))
        second_provider = RecordingTools(["hidden"], lambda c, _: ToolResult("from-2"))
        harness_m = Harness(
            ScriptedModel(
                [
                    ModelReply(
                        tool_calls=[call("a1", "ask"), call("h1", "hidden")],
                        finish_reason=FinishReason.TOOL_CALLS,
                        usage=Usage(prompt_tokens=1, completion_tokens=1),
                    ),
                    ModelReply(content="done", usage=Usage()),
                ]
            ),
            [first_provider, second_provider],
            BudgetedContextStrategy(),
        )
        wait_m = await harness_m.run(
            RunRequest(
                run_id="multi-route",
                messages=[user("go")],
                limits=RunLimits(max_iterations=3),
            )
        )
        second_provider.names = []
        res_m = await harness_m.run(
            RunRequest(
                run_id="multi-route",
                messages=[],
                limits=RunLimits(max_iterations=3),
            ),
            resume=ResumeInput(
                tool_call_id="a1",
                result=ToolResult("ok"),
                checkpoint=wait_m.checkpoint,
            ),
        )
        self.assertEqual(res_m.status, RunStatus.COMPLETED)
        self.assertEqual([c.id for c in second_provider.calls], ["h1"])

    async def test_pause_turn_hits_max_iterations_and_timeout_error_propagates(
        self,
    ) -> None:
        from clouisle_harness.types import StopDetails

        class AlwaysPauseTurn:
            def stream(self, request):
                raise AssertionError

            async def complete(self, request):
                return ModelReply(
                    content="partial",
                    finish_reason=FinishReason.STOP,
                    stop_details=StopDetails(reason=StopReason.PAUSE_TURN),
                )

        harness_pt = Harness(
            AlwaysPauseTurn(),
            [RecordingTools([], lambda *_: ToolResult("ok"))],
            BudgetedContextStrategy(),
        )
        res_pt = await harness_pt.run(
            RunRequest(
                run_id="pt-cap",
                messages=[user("hi")],
                limits=RunLimits(max_iterations=1),
                streaming=False,
            )
        )
        self.assertEqual(res_pt.status, RunStatus.ITERATION_LIMIT)

        # Also exercise _prepare_resumed_directory fallback via handles()/single provider.
        class HandlesProvider:
            def __init__(self) -> None:
                self.visible = True
                self.calls: list[str] = []

            async def tools(self):
                from clouisle_harness.types import ToolSpec

                if not self.visible:
                    return []
                return [
                    ToolSpec(name="ask", description=None, parameters={}),
                    ToolSpec(name="dyn", description=None, parameters={}),
                ]

            def handles(self, name: str) -> bool:
                return name == "dyn"

            async def execute(self, tc, _ctx):
                self.calls.append(tc.name)
                if tc.name == "ask":
                    return ToolPause(kind=PauseKind.QUESTION, input={})
                return ToolResult("ok")

        hp = HandlesProvider()
        cp = Checkpoint(
            schema_version=1,
            run_id="handles-resume",
            iteration=1,
            messages=[
                user("go"),
                Message(
                    role="assistant",
                    content="",
                    tool_calls=[call("q1", "ask"), call("d1", "dyn")],
                ),
            ],
            pending_tool_call=call("q1", "ask"),
            pending_pause=ToolPause(kind=PauseKind.QUESTION, input={}),
            remaining_tool_calls=[call("d1", "dyn")],
            visible_tool_names=("ask", "dyn"),
        )
        hp.visible = False
        harness_hp = Harness(
            ScriptedModel([ModelReply(content="done", usage=Usage())]),
            [RecordingTools([], lambda *_: ToolResult("unused")), hp],
            BudgetedContextStrategy(),
        )
        harness_hp._pending_checkpoints["handles-resume"] = cp
        res_hp = await harness_hp.run(
            RunRequest(
                run_id="handles-resume",
                messages=[],
                limits=RunLimits(max_iterations=3),
            ),
            resume=ResumeInput(
                tool_call_id="q1",
                result=ToolResult("ok"),
                checkpoint=cp,
            ),
        )
        self.assertEqual(res_hp.status, RunStatus.COMPLETED)
        self.assertEqual(hp.calls, ["dyn"])

        class TimeoutModel:
            def stream(self, request):
                raise AssertionError

            async def complete(self, request):
                raise TimeoutError("provider timeout")

        harness_to = Harness(
            TimeoutModel(),
            [RecordingTools([], lambda *_: ToolResult("ok"))],
            BudgetedContextStrategy(),
        )
        with self.assertRaises(TimeoutError):
            await harness_to.run(
                RunRequest(
                    run_id="to-prop",
                    messages=[user("hi")],
                    limits=RunLimits(max_iterations=1, deadline_seconds=5.0),
                    streaming=False,
                )
            )

    async def test_length_and_blocked_finish_reasons_suppress_tool_dispatch(
        self,
    ) -> None:
        from clouisle_harness.engine import EVENT_OUTPUT_TRUNCATED, EVENT_TOOL_RESULT
        from clouisle_harness.errors import HarnessError

        # 1. Nonstreaming FinishReason.LENGTH suppresses tool dispatch & emits output_truncated.
        tools = RecordingTools(["lookup"], lambda tc, _ctx: ToolResult("ok"))
        truncated_reply = ModelReply(
            content="partial",
            tool_calls=[call("t1", "lookup")],
            finish_reason=FinishReason.LENGTH,
            usage=Usage(prompt_tokens=1, completion_tokens=1),
        )
        events: list[RunEvent] = []

        class _Obs:
            def on_event(self, ev: RunEvent) -> None:
                events.append(ev)

        res_ns = await Harness(
            ScriptedModel([truncated_reply]),
            [tools],
            BudgetedContextStrategy(),
            observers=[_Obs()],
        ).run(
            RunRequest(
                run_id="ns-length",
                messages=[user("go")],
                limits=RunLimits(max_iterations=3),
                streaming=False,
            )
        )
        self.assertEqual(res_ns.status, RunStatus.COMPLETED)
        self.assertEqual(res_ns.content, "partial")
        self.assertTrue(res_ns.output_truncated)
        self.assertEqual(tools.calls, [])
        self.assertTrue(any(e.type == EVENT_OUTPUT_TRUNCATED for e in events))

        # 2. Stream ending with LENGTH after yielding tool_calls suppresses dispatch
        # and emits tool_call_truncated for announced IDs.
        stream_events: list[RunEvent] = []

        class _StreamObs:
            def on_event(self, ev: RunEvent) -> None:
                stream_events.append(ev)

        class _TruncatedToolStreamModel:
            async def stream(self, _request):
                yield ModelChunk(tool_call_starts=[call("st1", "lookup")])
                yield ModelChunk(tool_calls=[call("st1", "lookup")])
                yield ModelChunk(finish_reason=FinishReason.LENGTH)

            async def complete(self, _request):
                raise AssertionError("fallback should not run")

        res_st = await Harness(
            _TruncatedToolStreamModel(),
            [tools],
            BudgetedContextStrategy(),
            observers=[_StreamObs()],
        ).run(
            RunRequest(
                run_id="stream-len-tools",
                messages=[user("go")],
                limits=RunLimits(max_iterations=2),
                streaming=True,
            )
        )
        self.assertEqual(res_st.status, RunStatus.COMPLETED)
        self.assertEqual(tools.calls, [])
        self.assertTrue(any(e.type == EVENT_OUTPUT_TRUNCATED for e in stream_events))
        self.assertTrue(
            any(
                e.type == EVENT_TOOL_RESULT
                and e.tool_call_id == "st1"
                and e.payload.get("is_error") is True
                for e in stream_events
            )
        )

        # 3. Stream ending with LENGTH & no emitted activity does not trigger complete() fallback.
        fallback_called = False

        class _LengthStreamNoActivityModel:
            async def stream(self, _request):
                yield ModelChunk(finish_reason=FinishReason.LENGTH)

            async def complete(self, _request):
                nonlocal fallback_called
                fallback_called = True
                return ModelReply(content="unexpected", finish_reason=FinishReason.STOP)

        res_sl = await Harness(
            _LengthStreamNoActivityModel(),
            [tools],
            BudgetedContextStrategy(),
        ).run(
            RunRequest(
                run_id="stream-len-no-fallback",
                messages=[user("go")],
                limits=RunLimits(max_iterations=2),
                streaming=True,
            )
        )
        self.assertEqual(res_sl.status, RunStatus.COMPLETED)
        self.assertFalse(fallback_called)

        # 4a. Pure ERROR-only stream (no emitted_any) fails with HarnessError without calling complete().
        pure_error_fallback = False

        class _PureErrorStreamModel:
            async def stream(self, _request):
                yield ModelChunk(finish_reason=FinishReason.ERROR)

            async def complete(self, _request):
                nonlocal pure_error_fallback
                pure_error_fallback = True
                return ModelReply(content="unexpected", finish_reason=FinishReason.STOP)

        with self.assertRaises(HarnessError):
            await Harness(
                _PureErrorStreamModel(),
                [tools],
                BudgetedContextStrategy(),
            ).run(
                RunRequest(
                    run_id="stream-pure-error-only",
                    messages=[user("go")],
                    limits=RunLimits(max_iterations=2),
                    streaming=True,
                )
            )
        self.assertFalse(pure_error_fallback)

        # 4b. Stream with announced tool call followed by ERROR emits tool_call_truncated before raising.
        error_fallback = False
        error_events: list[RunEvent] = []

        class _ErrObs:
            def on_event(self, ev: RunEvent) -> None:
                error_events.append(ev)

        class _ErrorOnlyStreamModel:
            async def stream(self, _request):
                yield ModelChunk(tool_call_starts=[call("err-t1", "lookup")])
                yield ModelChunk(finish_reason=FinishReason.ERROR)

            async def complete(self, _request):
                nonlocal error_fallback
                error_fallback = True
                return ModelReply(content="unexpected", finish_reason=FinishReason.STOP)

        with self.assertRaises(HarnessError):
            await Harness(
                _ErrorOnlyStreamModel(),
                [tools],
                BudgetedContextStrategy(),
                observers=[_ErrObs()],
            ).run(
                RunRequest(
                    run_id="stream-error-only",
                    messages=[user("go")],
                    limits=RunLimits(max_iterations=2),
                    streaming=True,
                )
            )
        self.assertFalse(error_fallback)
        self.assertTrue(
            any(
                e.type == EVENT_TOOL_RESULT
                and e.tool_call_id == "err-t1"
                and e.payload.get("is_error") is True
                for e in error_events
            )
        )

    async def test_deadline_preserves_partial_stream_and_shared_sibling_results(
        self,
    ) -> None:
        from clouisle_harness.engine import EVENT_TOOL_RESULT
        from clouisle_harness.types import ToolSpec

        tools = RecordingTools(["lookup"], lambda tc, _ctx: ToolResult("ok"))

        # 1. Deadline preserves partial streamed content, while pre-first-chunk timeout stays empty.
        emitted_partial = asyncio.Event()

        class _StallAfterChunkModel:
            async def stream(self, _request):
                yield ModelChunk(content="streamed-", reasoning_content="think-")
                emitted_partial.set()
                await asyncio.sleep(5.0)

            async def complete(self, _request):
                raise AssertionError

        h_partial = Harness(_StallAfterChunkModel(), [tools], BudgetedContextStrategy())
        t_partial = asyncio.create_task(
            h_partial.run(
                RunRequest(
                    run_id="stall-partial",
                    messages=[user("hi")],
                    limits=RunLimits(deadline_seconds=0.15),
                )
            )
        )
        await asyncio.wait_for(emitted_partial.wait(), timeout=2.0)
        res_partial = await t_partial
        self.assertEqual(res_partial.status, RunStatus.DEADLINE_EXCEEDED)
        self.assertEqual(res_partial.content, "streamed-")
        self.assertEqual(res_partial.reasoning_content, "think-")

        class _StallBeforeChunkModel:
            async def stream(self, _request):
                await asyncio.sleep(5.0)
                yield ModelChunk(content="never")

            async def complete(self, _request):
                raise AssertionError

        res_empty_to = await Harness(
            _StallBeforeChunkModel(), [tools], BudgetedContextStrategy()
        ).run(
            RunRequest(
                run_id="stall-empty",
                messages=[user("hi")],
                limits=RunLimits(deadline_seconds=0.05),
            )
        )
        self.assertEqual(res_empty_to.status, RunStatus.DEADLINE_EXCEEDED)
        self.assertEqual(res_empty_to.content, "")

        # 2. Shared tool deadline keeps already-completed sibling tool results.
        fast_done = asyncio.Event()
        slow_started = asyncio.Event()

        class _SharedTools:
            async def tools(self):
                return [
                    ToolSpec(
                        name="fast",
                        description=None,
                        parameters={},
                        concurrency="shared",
                    ),
                    ToolSpec(
                        name="slow",
                        description=None,
                        parameters={},
                        concurrency="shared",
                    ),
                ]

            async def execute(self, tc, _ctx):
                if tc.name == "fast":
                    fast_done.set()
                    return ToolResult("fast-ok")
                slow_started.set()
                await asyncio.sleep(5.0)
                return ToolResult("slow-ok")

        shared_events: list[RunEvent] = []

        class _SharedObs:
            def on_event(self, ev: RunEvent) -> None:
                shared_events.append(ev)

        res_shared = await Harness(
            ScriptedModel(
                [
                    ModelReply(
                        tool_calls=[call("s1", "fast"), call("s2", "slow")],
                        finish_reason=FinishReason.TOOL_CALLS,
                        usage=Usage(prompt_tokens=1, completion_tokens=1),
                    )
                ]
            ),
            [_SharedTools()],
            BudgetedContextStrategy(),
            observers=[_SharedObs()],
        ).run(
            RunRequest(
                run_id="shared-partial-dl",
                messages=[user("hi")],
                limits=RunLimits(deadline_seconds=0.15),
            )
        )
        self.assertEqual(res_shared.status, RunStatus.DEADLINE_EXCEEDED)
        self.assertTrue(fast_done.is_set() and slow_started.is_set())
        self.assertTrue(
            any(
                e.type == EVENT_TOOL_RESULT and e.tool_call_id == "s1"
                for e in shared_events
            )
        )

    async def test_deadline_recovery_bounds_stalled_persistence_and_preserves_siblings(
        self,
    ) -> None:
        from unittest import mock
        from clouisle_harness import engine as engine_mod
        from clouisle_harness.context import estimate_tokens
        from clouisle_harness.engine import EVENT_TOOL_RESULT, _Engine, _ObserverSink
        from clouisle_harness.types import ToolSpec

        # 1. Both shared tools finish, then deadline fires while persisting A:
        # B is still emitted & persisted, and neither A's event nor A's assistant step is duplicated.
        emitted_ids: list[str] = []
        assistant_steps: list[list[str]] = []
        persisted_ids: list[str] = []

        class _Obs:
            def on_event(self, ev: RunEvent) -> None:
                if ev.type == EVENT_TOOL_RESULT and ev.tool_call_id:
                    emitted_ids.append(ev.tool_call_id)

        class _SlowFirstPersistHost:
            def __init__(self, *, stall_forever: bool = False) -> None:
                self.stall_forever = stall_forever
                self.a_attempts = 0

            async def consume_inputs(self):
                return []

            async def stop_requested(self):
                return False

            async def is_disconnected(self):
                return False

            async def tools_for_turn(self, _iteration=None):
                return [
                    ToolSpec(
                        name="a", description=None, parameters={}, concurrency="shared"
                    ),
                    ToolSpec(
                        name="b", description=None, parameters={}, concurrency="shared"
                    ),
                ]

            def tool_concurrency(self, _name):
                return "shared"

            def persist_step_per_tool(self):
                return True

            async def persist_assistant_step(self, call_ids, **_kw):
                assistant_steps.append(list(call_ids))

            async def persist_tool_result(self, call_id, **_kw):
                if self.stall_forever:
                    await asyncio.sleep(10.0)
                if call_id == "a1" and self.a_attempts == 0:
                    self.a_attempts += 1
                    await asyncio.sleep(5.0)
                persisted_ids.append(call_id)

            async def pause(self, _cp):
                pass

            def calculate_usage(self, **_kw):
                return (1, 1, 0, 0, 1)

        class _TwoFastProvider:
            async def tools(self):
                return []

            def declared_names(self):
                return ("a", "b")

            async def execute(self, tc, _ctx):
                return ToolResult(f"ok-{tc.name}")

        eng = _Engine(
            run_id="pt-interrupt",
            limits=RunLimits(deadline_seconds=0.1),
            streaming=False,
            plugin_ids=(),
            history=[user("hi")],
            resume_calls=None,
            resume_visible_names=None,
            iteration=0,
            model=ScriptedModel(
                [
                    ModelReply(
                        tool_calls=[call("a1", "a"), call("b1", "b")],
                        finish_reason=FinishReason.TOOL_CALLS,
                        usage=Usage(prompt_tokens=1, completion_tokens=1),
                    )
                ]
            ),
            tool_providers=[_TwoFastProvider()],
            context_strategy=BudgetedContextStrategy(),
            host=_SlowFirstPersistHost(),
            sink=_ObserverSink((_Obs(),)),
            checkpoint_store=None,
            estimate_tokens=estimate_tokens,
            save_checkpoint=False,
        )
        res = await eng.execute()
        self.assertEqual(res.status, RunStatus.DEADLINE_EXCEEDED)
        self.assertEqual(emitted_ids, ["a1", "b1"])
        self.assertEqual(assistant_steps, [["a1"], ["b1"]])
        self.assertEqual(persisted_ids, ["a1", "b1"])

        # 2. If recovery persistence stalls indefinitely, grace timeout still returns DEADLINE_EXCEEDED.
        with mock.patch.object(engine_mod, "DEADLINE_RECOVERY_GRACE_SECONDS", 0.05):
            eng_stall = _Engine(
                run_id="pt-stall",
                limits=RunLimits(deadline_seconds=0.05),
                streaming=False,
                plugin_ids=(),
                history=[user("hi")],
                resume_calls=None,
                resume_visible_names=None,
                iteration=0,
                model=ScriptedModel(
                    [
                        ModelReply(
                            tool_calls=[call("a1", "a"), call("b1", "b")],
                            finish_reason=FinishReason.TOOL_CALLS,
                            usage=Usage(prompt_tokens=1, completion_tokens=1),
                        )
                    ]
                ),
                tool_providers=[_TwoFastProvider()],
                context_strategy=BudgetedContextStrategy(),
                host=_SlowFirstPersistHost(stall_forever=True),
                sink=_ObserverSink(()),
                checkpoint_store=None,
                estimate_tokens=estimate_tokens,
                save_checkpoint=False,
            )
            res_stall = await asyncio.wait_for(eng_stall.execute(), timeout=2.0)
            self.assertEqual(res_stall.status, RunStatus.DEADLINE_EXCEEDED)

    async def test_resume_route_identity_and_resumed_concurrency_policy(self) -> None:
        from clouisle_harness.types import ToolSpec

        class _EqProvider:
            def __init__(
                self,
                tag: str,
                specs: list[ToolSpec],
            ) -> None:
                self.tag = tag
                self.specs = specs
                self.calls: list[tuple[str, str]] = []
                self.in_flight = 0
                self.max_in_flight = 0

            def __eq__(self, other: object) -> bool:
                return isinstance(other, _EqProvider)

            async def tools(self):
                return list(self.specs)

            async def execute(self, tc, _ctx):
                self.calls.append((self.tag, tc.id))
                if tc.name == "pause_tool":
                    return ToolPause(kind=PauseKind.QUESTION, input={})
                self.in_flight += 1
                self.max_in_flight = max(self.max_in_flight, self.in_flight)
                await asyncio.sleep(0.03)
                self.in_flight -= 1
                return ToolResult(f"from-{self.tag}")

        p0 = _EqProvider(
            "p0",
            [
                ToolSpec(
                    name="first_only",
                    description=None,
                    parameters={},
                    concurrency="shared",
                )
            ],
        )
        p1 = _EqProvider(
            "p1",
            [
                ToolSpec(name="pause_tool", description=None, parameters={}),
                ToolSpec(
                    name="second_tool",
                    description=None,
                    parameters={},
                    concurrency="exclusive",
                ),
            ],
        )
        h_eq = Harness(
            ScriptedModel(
                [
                    ModelReply(
                        tool_calls=[
                            call("q1", "pause_tool"),
                            call("r1", "second_tool"),
                            call("r2", "second_tool"),
                        ],
                        finish_reason=FinishReason.TOOL_CALLS,
                        usage=Usage(prompt_tokens=1, completion_tokens=1),
                    ),
                    ModelReply(content="eq-done", usage=Usage()),
                ]
            ),
            [p0, p1],
            BudgetedContextStrategy(),
        )
        w_eq = await h_eq.run(
            RunRequest(
                run_id="eq-route",
                messages=[user("go")],
                limits=RunLimits(max_iterations=3),
            )
        )
        self.assertEqual(w_eq.status, RunStatus.WAITING)
        assert w_eq.checkpoint is not None
        self.assertEqual(w_eq.checkpoint.tool_routes["second_tool"], 1)
        # Move second_tool onto p0 as SHARED on fresh discovery; resumed suffix
        # must still route to p1 AND must NOT inherit p0's SHARED concurrency!
        p0.specs = [
            ToolSpec(
                name="first_only",
                description=None,
                parameters={},
                concurrency="shared",
            ),
            ToolSpec(
                name="second_tool",
                description=None,
                parameters={},
                concurrency="shared",
            ),
        ]
        p1.specs = [ToolSpec(name="pause_tool", description=None, parameters={})]
        r_eq = await h_eq.run(
            RunRequest(
                run_id="eq-route",
                messages=[],
                limits=RunLimits(max_iterations=3),
            ),
            resume=ResumeInput(
                tool_call_id="q1",
                result=ToolResult("ok"),
                checkpoint=w_eq.checkpoint,
            ),
        )
        self.assertEqual(r_eq.status, RunStatus.COMPLETED)
        self.assertEqual(p1.calls, [("p1", "q1"), ("p1", "r1"), ("p1", "r2")])
        self.assertEqual(p0.calls, [])
        self.assertEqual(p1.max_in_flight, 1)

    async def test_pause_rejects_duplicate_call_id_in_prior_or_suffix_and_per_tool_deadline(
        self,
    ) -> None:
        from clouisle_harness.context import estimate_tokens
        from clouisle_harness.engine import _Engine, _ObserverSink
        from clouisle_harness.types import ToolSpec

        # 1. Duplicate call_id with an earlier call in the same batch is rejected.
        tools_same = RecordingTools(
            ["ok_tool", "ask_tool"],
            lambda tc, _ctx: (
                ToolPause(kind=PauseKind.QUESTION, input={})
                if tc.name == "ask_tool"
                else ToolResult("ok")
            ),
        )
        with self.assertRaises(CheckpointError):
            await Harness(
                ScriptedModel(
                    [
                        ModelReply(
                            tool_calls=[
                                call("same", "ok_tool"),
                                call("same", "ask_tool"),
                            ],
                            finish_reason=FinishReason.TOOL_CALLS,
                            usage=Usage(prompt_tokens=1, completion_tokens=1),
                        )
                    ]
                ),
                [tools_same],
                BudgetedContextStrategy(),
            ).run(
                RunRequest(
                    run_id="same-batch-dup",
                    messages=[user("hi")],
                    limits=RunLimits(max_iterations=2),
                )
            )

        # 2. Duplicate call_id in the unexecuted suffix is rejected before publishing the first wait.
        with self.assertRaises(CheckpointError):
            await Harness(
                ScriptedModel(
                    [
                        ModelReply(
                            tool_calls=[
                                call("dup-q", "ask_tool"),
                                call("dup-q", "ask_tool"),
                            ],
                            finish_reason=FinishReason.TOOL_CALLS,
                            usage=Usage(prompt_tokens=1, completion_tokens=1),
                        )
                    ]
                ),
                [tools_same],
                BudgetedContextStrategy(),
            ).run(
                RunRequest(
                    run_id="suffix-dup",
                    messages=[user("hi")],
                    limits=RunLimits(max_iterations=2),
                )
            )

        # 3. per_tool=True persists completed shared sibling before deadline cancellation.
        persisted_per_tool: list[str] = []

        class _PerToolHost:
            async def consume_inputs(self):
                return []

            async def stop_requested(self):
                return False

            async def is_disconnected(self):
                return False

            async def tools_for_turn(self, _iteration=None):
                return [
                    ToolSpec(
                        name="fast",
                        description=None,
                        parameters={},
                        concurrency="shared",
                    ),
                    ToolSpec(
                        name="pause_s",
                        description=None,
                        parameters={},
                        concurrency="shared",
                    ),
                    ToolSpec(
                        name="slow",
                        description=None,
                        parameters={},
                        concurrency="shared",
                    ),
                ]

            def tool_concurrency(self, _name):
                return "shared"

            def persist_step_per_tool(self):
                return True

            async def persist_assistant_step(self, *_a, **_kw):
                pass

            async def persist_tool_result(self, call_id, **_kw):
                persisted_per_tool.append(call_id)

            async def pause(self, _cp):
                pass

            def calculate_usage(self, **_kw):
                return (1, 1, 0, 0, 1)

        class _SharedPerToolProvider:
            async def tools(self):
                return []

            def declared_names(self):
                return ("fast", "pause_s", "slow")

            async def execute(self, tc, _ctx):
                if tc.name == "fast":
                    return ToolResult("fast")
                if tc.name == "pause_s":
                    return ToolPause(kind=PauseKind.QUESTION, input={})
                await asyncio.sleep(5.0)
                return ToolResult("slow")

        eng = _Engine(
            run_id="pt-shared",
            limits=RunLimits(deadline_seconds=0.12),
            streaming=False,
            plugin_ids=(),
            history=[user("hi")],
            resume_calls=None,
            resume_visible_names=None,
            iteration=0,
            model=ScriptedModel(
                [
                    ModelReply(
                        tool_calls=[
                            call("f1", "fast"),
                            call("p1", "pause_s"),
                            call("sl1", "slow"),
                        ],
                        finish_reason=FinishReason.TOOL_CALLS,
                        usage=Usage(prompt_tokens=1, completion_tokens=1),
                    )
                ]
            ),
            tool_providers=[_SharedPerToolProvider()],
            context_strategy=BudgetedContextStrategy(),
            host=_PerToolHost(),
            sink=_ObserverSink(()),
            checkpoint_store=None,
            estimate_tokens=estimate_tokens,
            save_checkpoint=False,
        )
        res_pt_shared = await eng.execute()
        self.assertEqual(res_pt_shared.status, RunStatus.DEADLINE_EXCEEDED)
        self.assertEqual(persisted_per_tool, ["f1"])

    async def test_overflow_retry_accounts_usage_against_reduced_request(self) -> None:
        from clouisle_harness.context import estimate_tokens
        from clouisle_harness.engine import _Engine, _ObserverSink
        from clouisle_harness.errors import ContextOverflowError
        from clouisle_harness.types import ToolSpec

        accounted_messages: list[list[Message]] = []
        accounted_tools: list[list[ToolSpec]] = []

        class _UsageHost:
            async def consume_inputs(self):
                return []

            async def stop_requested(self):
                return False

            async def is_disconnected(self):
                return False

            async def tools_for_turn(self, _iteration=None):
                return [
                    ToolSpec(name="optional_a", description="a" * 500, parameters={}),
                    ToolSpec(name="optional_b", description="b" * 500, parameters={}),
                ]

            def calculate_usage(self, *, tools, messages, **_kw):
                accounted_messages.append(list(messages))
                accounted_tools.append(list(tools))
                return (10, 5, 0, 0, 10)

        class _OverflowOnceModel:
            def __init__(self) -> None:
                self.requests: list[tuple[int, int]] = []

            async def stream(self, _request):
                raise AssertionError

            async def complete(self, request):
                self.requests.append((len(request.messages), len(request.tools)))
                if len(self.requests) == 1:
                    raise ContextOverflowError("too large", retryable=True)
                return ModelReply(
                    content="ok", finish_reason=FinishReason.STOP, usage=None
                )

        model = _OverflowOnceModel()
        eng = _Engine(
            run_id="overflow-usage",
            limits=RunLimits(max_iterations=2),
            streaming=False,
            plugin_ids=(),
            history=[
                Message(role="system", content="sys"),
                Message(role="assistant", content="old " * 2000),
                user("hi"),
            ],
            resume_calls=None,
            resume_visible_names=None,
            iteration=0,
            model=model,
            tool_providers=[
                RecordingTools(
                    ["optional_a", "optional_b"], lambda tc, _ctx: ToolResult("ok")
                )
            ],
            context_strategy=BudgetedContextStrategy(),
            host=_UsageHost(),
            sink=_ObserverSink(()),
            checkpoint_store=None,
            estimate_tokens=estimate_tokens,
            save_checkpoint=False,
        )
        res = await eng.execute()
        self.assertEqual(res.status, RunStatus.COMPLETED)
        self.assertEqual(len(model.requests), 2)
        self.assertEqual(len(accounted_messages), 1)
        # Usage accounting must see the reduced retry request, not the original 8k-char history.
        total_chars = sum(len(m.content or "") for m in accounted_messages[0])
        self.assertLess(total_chars, 500)

    async def test_output_truncated_survives_durable_pause_and_resume(self) -> None:
        tools = RecordingTools(
            ["ask_user"],
            _pause_tool_fn("ask_user"),
        )
        replies = [
            ModelReply(
                content="truncated first",
                finish_reason=FinishReason.LENGTH,
                stop_details=StopDetails(reason=StopReason.PAUSE_TURN),
                usage=Usage(prompt_tokens=1, completion_tokens=1),
            ),
            ModelReply(
                content="",
                tool_calls=[call("q1", "ask_user", {"q": "ok?"})],
                finish_reason=FinishReason.TOOL_CALLS,
                usage=Usage(prompt_tokens=1, completion_tokens=1),
            ),
            ModelReply(
                content="final answer",
                finish_reason=FinishReason.STOP,
                usage=Usage(prompt_tokens=1, completion_tokens=1),
            ),
        ]
        harness = Harness(
            ScriptedModel(replies),
            [tools],
            BudgetedContextStrategy(),
        )
        paused = await harness.run(
            RunRequest(
                run_id="truncate-pause-resume",
                messages=[user("go")],
                limits=RunLimits(max_iterations=5),
                streaming=False,
            )
        )
        self.assertEqual(paused.status, RunStatus.WAITING)
        self.assertTrue(paused.output_truncated)
        self.assertIsNotNone(paused.checkpoint)
        assert paused.checkpoint is not None
        self.assertTrue(paused.checkpoint.output_truncated)

        resumed = await harness.run(
            RunRequest(
                run_id="truncate-pause-resume",
                messages=[user("go")],
                limits=RunLimits(max_iterations=5),
                streaming=False,
            ),
            resume=ResumeInput(
                tool_call_id="q1",
                result=ToolResult("yes"),
                checkpoint=paused.checkpoint,
            ),
        )
        self.assertEqual(resumed.status, RunStatus.COMPLETED)
        self.assertEqual(resumed.content, "final answer")
        self.assertTrue(resumed.output_truncated)

    async def test_begin_input_round_hook_between_tools_and_after_final_turn(
        self,
    ) -> None:
        from clouisle_harness.context import BudgetedContextStrategy, estimate_tokens
        from clouisle_harness.engine import _Engine, _ObserverSink
        from clouisle_harness.types import ToolSpec

        hook_calls: list[tuple[list[object], str, str, int]] = []
        fallback_consumed: list[object] = []

        class _InputRoundHost:
            def __init__(self, *, use_round_hook: bool) -> None:
                self.use_round_hook = use_round_hook
                self.turn_num = 0
                if use_round_hook:
                    self.begin_input_round = self._begin_input_round

            async def _begin_input_round(
                self,
                items,
                *,
                content: str,
                reasoning: str,
                iteration: int,
            ) -> None:
                hook_calls.append((list(items), content, reasoning, iteration))

            async def consume_inputs(self):
                self.turn_num += 1
                if self.turn_num == 2:
                    return ["mid-steer"]
                if self.turn_num == 3:
                    return ["follow-up"]
                return []

            async def input_consumed(self, item) -> None:
                fallback_consumed.append(item)

            async def stop_requested(self) -> bool:
                return False

            async def is_disconnected(self) -> bool:
                return False

            async def tools_for_turn(self, _iteration=None):
                return [ToolSpec(name="ping", description=None, parameters={})]

            def tool_concurrency(self, _name):
                return "shared"

            def persist_step_per_tool(self):
                return False

            async def persist_assistant_step(self, *_a, **_kw):
                pass

            async def persist_tool_result(self, *_a, **_kw):
                pass

            async def pause(self, _cp):
                pass

            def calculate_usage(self, **_kw):
                return (1, 1, 0, 0, 1)

        class _PingProvider:
            async def tools(self):
                return []

            def declared_names(self):
                return ("ping",)

            async def execute(self, _tc, _ctx):
                return ToolResult("pong")

        # 1. Host with begin_input_round gets called both between tools and after final turn
        eng = _Engine(
            run_id="input-round-hook",
            limits=RunLimits(max_iterations=5),
            streaming=False,
            plugin_ids=(),
            history=[user("hi")],
            resume_calls=None,
            resume_visible_names=None,
            iteration=0,
            model=ScriptedModel(
                [
                    ModelReply(
                        tool_calls=[call("c1", "ping")],
                        finish_reason=FinishReason.TOOL_CALLS,
                    ),
                    ModelReply(
                        content="first final",
                        reasoning_content="first think",
                        finish_reason=FinishReason.STOP,
                    ),
                    ModelReply(
                        content="second final",
                        finish_reason=FinishReason.STOP,
                    ),
                ]
            ),
            tool_providers=[_PingProvider()],
            context_strategy=BudgetedContextStrategy(),
            host=_InputRoundHost(use_round_hook=True),
            sink=_ObserverSink(()),
            checkpoint_store=None,
            estimate_tokens=estimate_tokens,
            save_checkpoint=False,
        )
        res = await eng.execute()
        self.assertEqual(res.status, RunStatus.COMPLETED)
        self.assertEqual(res.content, "second final")
        self.assertEqual(len(hook_calls), 2)
        self.assertEqual(hook_calls[0][0], ["mid-steer"])
        self.assertEqual(hook_calls[0][1], "")
        self.assertEqual(hook_calls[1][0], ["follow-up"])
        self.assertEqual(hook_calls[1][1], "first final")
        self.assertEqual(hook_calls[1][2], "first think")
        self.assertEqual(fallback_consumed, [])

        # 2. Host without begin_input_round preserves input_consumed fallback
        hook_calls.clear()
        eng_fallback = _Engine(
            run_id="input-round-fallback",
            limits=RunLimits(max_iterations=5),
            streaming=False,
            plugin_ids=(),
            history=[user("hi")],
            resume_calls=None,
            resume_visible_names=None,
            iteration=0,
            model=ScriptedModel(
                [
                    ModelReply(
                        tool_calls=[call("c1", "ping")],
                        finish_reason=FinishReason.TOOL_CALLS,
                    ),
                    ModelReply(
                        content="first final",
                        finish_reason=FinishReason.STOP,
                    ),
                    ModelReply(
                        content="second final",
                        finish_reason=FinishReason.STOP,
                    ),
                ]
            ),
            tool_providers=[_PingProvider()],
            context_strategy=BudgetedContextStrategy(),
            host=_InputRoundHost(use_round_hook=False),
            sink=_ObserverSink(()),
            checkpoint_store=None,
            estimate_tokens=estimate_tokens,
            save_checkpoint=False,
        )
        res_fb = await eng_fallback.execute()
        self.assertEqual(res_fb.status, RunStatus.COMPLETED)
        self.assertEqual(fallback_consumed, ["mid-steer", "follow-up"])


def _pause_tool_fn(name: str):
    def handler(tc, _ctx):
        if tc.name == name:
            return ToolPause(kind=PauseKind.QUESTION, input={})
        return ToolResult("ok")

    return handler


if __name__ == "__main__":
    unittest.main()
