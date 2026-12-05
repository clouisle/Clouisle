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
    ModelChunk,
    ModelReply,
    ModelRequest,
    PauseKind,
    ResumeInput,
    RunLimits,
    RunRequest,
    RunStatus,
    StaticContextStrategy,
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
            {"deadline_seconds": "soon"},
            {"deadline_seconds": 0},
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
            Harness(ScriptedModel([]), [NoProvider()], NoStrategy())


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


if __name__ == "__main__":
    unittest.main()
