"""Checkpoint contract: validation before I/O, single import, ordered suffix."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from clouisle_harness import (
    BudgetedContextStrategy,
    Checkpoint,
    CheckpointError,
    FileCheckpointStore,
    FinishReason,
    Harness,
    ModelReply,
    PauseKind,
    ResumeInput,
    RunLimits,
    RunRequest,
    RunStatus,
    ToolPause,
    ToolResult,
    Usage,
)
from support import RecordingTools, ScriptedModel, call, user


def _pause_tool(name: str, pause: ToolPause):
    def handler(_call, _context):
        if _call.name == name:
            return pause
        return ToolResult(model_content=json.dumps({"ran": _call.name}))

    return handler


async def _wait(harness: Harness, store: FileCheckpointStore, model: ScriptedModel):
    return await harness.run(
        RunRequest(
            run_id="run-1",
            messages=[user("go")],
            limits=RunLimits(max_iterations=4),
            plugin_ids=("test:1",),
        )
    )


class CheckpointTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = FileCheckpointStore(self.tmp.name)

    def _harness(self, model: ScriptedModel, tools: RecordingTools) -> Harness:
        return Harness(
            model,
            [tools],
            BudgetedContextStrategy(),
            checkpoint_store=self.store,
        )

    async def test_wait_then_resume_imports_once_and_runs_suffix_in_order(self) -> None:
        pause = ToolPause(
            kind=PauseKind.APPROVAL, input={"interaction_kind": "tool_approval"}
        )
        tools = RecordingTools(
            ["approve", "follow_a", "follow_b"], _pause_tool("approve", pause)
        )
        model = ScriptedModel(
            [
                ModelReply(
                    tool_calls=[
                        call("a1", "approve"),
                        call("b2", "follow_a"),
                        call("c3", "follow_b"),
                    ],
                    finish_reason=FinishReason.TOOL_CALLS,
                    usage=Usage(prompt_tokens=1, completion_tokens=1, total_tokens=2),
                ),
                ModelReply(
                    content="finished",
                    usage=Usage(prompt_tokens=1, completion_tokens=1, total_tokens=2),
                ),
            ]
        )
        harness = self._harness(model, tools)
        result = await _wait(harness, self.store, model)
        self.assertEqual(result.status, RunStatus.WAITING)
        self.assertIsNotNone(result.checkpoint)
        assert result.checkpoint is not None
        self.assertEqual(result.checkpoint.pending_tool_call.id, "a1")
        self.assertEqual(
            [item.id for item in result.checkpoint.remaining_tool_calls], ["b2", "c3"]
        )
        self.assertEqual([c.id for c in tools.calls], ["a1"])
        self.assertTrue((Path(self.tmp.name) / "run-1.json").exists())

        tools.calls.clear()
        model.requests.clear()
        resumed = await harness.run(
            RunRequest(
                run_id="run-1",
                messages=[],
                limits=RunLimits(max_iterations=4),
                plugin_ids=("test:1",),
            ),
            resume=ResumeInput(
                tool_call_id="a1", result=ToolResult(model_content='{"approved":true}')
            ),
        )
        self.assertEqual(resumed.status, RunStatus.COMPLETED)
        self.assertEqual(resumed.content, "finished")
        # The paused call is never re-executed; the suffix runs once, in order.
        self.assertEqual([c.name for c in tools.calls], ["follow_a", "follow_b"])
        self.assertEqual(len(model.requests), 1)
        tool_messages = [m for m in model.requests[0].messages if m.role == "tool"]
        self.assertEqual([m.tool_call_id for m in tool_messages], ["a1", "b2", "c3"])
        self.assertEqual(tool_messages[0].content, '{"approved":true}')
        # Consumed: a second resume cannot replay the same waiting record.
        with self.assertRaises(CheckpointError):
            await harness.run(
                RunRequest(
                    run_id="run-1",
                    messages=[],
                    limits=RunLimits(max_iterations=2),
                    plugin_ids=("test:1",),
                ),
                resume=ResumeInput(
                    tool_call_id="a1", result=ToolResult(model_content="again")
                ),
            )

    async def test_wrong_id_schema_and_identity_fail_before_any_io(self) -> None:
        pause = ToolPause(kind=PauseKind.QUESTION, input={"questions": []})
        tools = RecordingTools(["ask"], _pause_tool("ask", pause))
        model = ScriptedModel(
            [
                ModelReply(
                    tool_calls=[call("q1", "ask")],
                    finish_reason=FinishReason.TOOL_CALLS,
                    usage=Usage(prompt_tokens=1, completion_tokens=1, total_tokens=2),
                )
            ]
        )
        harness = self._harness(model, tools)
        first = await _wait(harness, self.store, model)
        self.assertEqual(first.status, RunStatus.WAITING)

        model.requests.clear()
        tools.calls.clear()
        with self.assertRaises(CheckpointError):
            await harness.run(
                RunRequest(
                    run_id="run-1",
                    messages=[],
                    limits=RunLimits(max_iterations=2),
                    plugin_ids=("test:1",),
                ),
                resume=ResumeInput(tool_call_id="wrong", result=ToolResult("x")),
            )
        with self.assertRaises(CheckpointError):
            await harness.run(
                RunRequest(
                    run_id="run-1",
                    messages=[],
                    limits=RunLimits(max_iterations=2),
                    plugin_ids=("other:1",),
                ),
                resume=ResumeInput(tool_call_id="q1", result=ToolResult("x")),
            )
        self.assertEqual(model.requests, [])
        self.assertEqual(tools.calls, [])

    async def test_unknown_schema_version_fails_before_io(self) -> None:
        from support import call as make_call

        checkpoint = Checkpoint(
            schema_version=99,
            run_id="run-2",
            iteration=1,
            messages=[user("go")],
            pending_tool_call=make_call("q", "ask"),
            pending_pause=ToolPause(kind=PauseKind.QUESTION, input={}),
            visible_tool_names=("ask",),
            plugin_ids=(),
        )
        await self.store.save(checkpoint)
        tools = RecordingTools(["ask"], lambda *_: ToolResult("never"))
        model = ScriptedModel([ModelReply(content="never")])
        harness = self._harness(model, tools)
        with self.assertRaises(CheckpointError):
            await harness.run(
                RunRequest(
                    run_id="run-2",
                    messages=[],
                    limits=RunLimits(max_iterations=2),
                ),
                resume=ResumeInput(tool_call_id="q", result=ToolResult("x")),
            )
        self.assertEqual(model.requests, [])
        self.assertEqual(tools.calls, [])

    async def test_cross_process_resume_requires_plugin_identity(self) -> None:
        from clouisle_harness import RunRequest as Request
        from support import ScriptedModel

        pause = ToolPause(kind=PauseKind.QUESTION, input={})
        tools = RecordingTools(["ask"], _pause_tool("ask", pause))
        model = ScriptedModel(
            [
                ModelReply(
                    tool_calls=[call("q1", "ask")],
                    finish_reason=FinishReason.TOOL_CALLS,
                    usage=Usage(prompt_tokens=1, completion_tokens=1, total_tokens=2),
                )
            ]
        )
        harness = self._harness(model, tools)
        result = await _wait(harness, self.store, model)
        self.assertEqual(result.status, RunStatus.WAITING)
        model.requests.clear()
        tools.calls.clear()
        # No plugin ids: a stored wait state is not a cross-process contract.
        with self.assertRaises(CheckpointError):
            await harness.run(
                Request(
                    run_id="run-1",
                    messages=[],
                    limits=RunLimits(max_iterations=2),
                ),
                resume=ResumeInput(tool_call_id="q1", result=ToolResult("x")),
            )
        self.assertEqual(model.requests, [])
        self.assertEqual(tools.calls, [])

    async def test_no_checkpoint_and_missing_store_are_errors(self) -> None:
        model = ScriptedModel([ModelReply(content="never")])
        tools = RecordingTools(["noop"], lambda *_: ToolResult("ok"))
        harness = Harness(model, [tools], BudgetedContextStrategy())
        with self.assertRaises(CheckpointError):
            await harness.run(
                RunRequest(
                    run_id="absent",
                    messages=[],
                    limits=RunLimits(max_iterations=2),
                ),
                resume=ResumeInput(tool_call_id="x", result=ToolResult("y")),
            )
        self.assertEqual(model.requests, [])

    async def test_explicit_checkpoint_is_only_the_same_instance_wait(self) -> None:
        from clouisle_harness import RunRequest as Request
        from support import ScriptedModel

        checkpoint = Checkpoint(
            schema_version=1,
            run_id="explicit",
            iteration=1,
            messages=[user("go")],
            pending_tool_call=call("p", "ask"),
            pending_pause=ToolPause(kind=PauseKind.QUESTION, input={}),
            visible_tool_names=("ask",),
        )
        model = ScriptedModel([ModelReply(content="never")])
        tools = RecordingTools(["ask"], lambda *_: ToolResult("never"))
        harness = self._harness(model, tools)
        with self.assertRaises(CheckpointError):
            await harness.run(
                Request(
                    run_id="explicit",
                    messages=[],
                    limits=RunLimits(max_iterations=2),
                ),
                resume=ResumeInput(
                    tool_call_id="p",
                    result=ToolResult("x"),
                    checkpoint=checkpoint,
                ),
            )
        self.assertEqual(model.requests, [])
        self.assertEqual(tools.calls, [])

    async def test_store_rejects_unsafe_run_ids_and_corrupt_content(self) -> None:
        with self.assertRaises(CheckpointError):
            await self.store.save(
                Checkpoint(
                    schema_version=1,
                    run_id="../escape",
                    iteration=1,
                    messages=[],
                    pending_tool_call=call("x", "ask"),
                    pending_pause=ToolPause(kind=PauseKind.QUESTION, input={}),
                )
            )
        (Path(self.tmp.name) / "broken.json").write_text("{not json")
        with self.assertRaises(CheckpointError):
            await self.store.load("broken")

    async def test_pause_roundtrip_codec_preserves_content_parts(self) -> None:
        from clouisle_harness import (
            ContentPart,
            Message,
            ToolCall,
        )

        checkpoint = Checkpoint(
            schema_version=1,
            run_id="codec",
            iteration=2,
            messages=[
                Message(
                    role="user",
                    content=[ContentPart(type="text", text="hi")],
                ),
                Message(
                    role="assistant",
                    content="call",
                    tool_calls=[ToolCall(id="t", name="ask", arguments="{}")],
                ),
            ],
            pending_tool_call=ToolCall(id="t", name="ask", arguments="{}"),
            pending_pause=ToolPause(kind=PauseKind.QUESTION, input={"q": "why"}),
            remaining_tool_calls=[ToolCall(id="u", name="follow", arguments="{}")],
            visible_tool_names=["ask", "follow"],
            plugin_ids=["x"],
        )
        await self.store.save(checkpoint)
        loaded = await self.store.load("codec")
        assert loaded is not None
        self.assertEqual(loaded.iteration, 2)
        self.assertEqual(loaded.messages[0].content[0].text, "hi")
        self.assertEqual(loaded.pending_pause.input, {"q": "why"})
        self.assertEqual(loaded.remaining_tool_calls[0].id, "u")
        self.assertTrue(await self.store.consume("codec", "t"))
        self.assertFalse(await self.store.consume("codec", "t"))


if __name__ == "__main__":
    unittest.main()
