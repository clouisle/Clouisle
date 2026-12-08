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

    async def test_resumed_suffix_extends_the_parts_step_once(self) -> None:
        pause = ToolPause(
            kind=PauseKind.APPROVAL, input={"interaction_kind": "tool_approval"}
        )
        tools = RecordingTools(["approve", "follow"], _pause_tool("approve", pause))
        parts = [
            {"type": "text", "text": "plan"},
            {"type": "tool_use", "id": "a1", "name": "approve", "input": {}},
            {"type": "tool_use", "id": "b2", "name": "follow", "input": {}},
        ]
        model = ScriptedModel(
            [
                ModelReply(
                    provider_parts=parts,
                    tool_calls=[call("a1", "approve"), call("b2", "follow")],
                    finish_reason=FinishReason.TOOL_CALLS,
                ),
                ModelReply(content="finished", finish_reason=FinishReason.STOP),
            ]
        )
        harness = self._harness(model, tools)
        result = await _wait(harness, self.store, model)
        self.assertEqual(result.status, RunStatus.WAITING)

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
        messages = list(model.requests[0].messages)
        assistants = [message for message in messages if message.role == "assistant"]
        # The provider-parts step is replayed verbatim, so the resumed suffix
        # must extend it instead of declaring its calls a second time.
        self.assertEqual(len(assistants), 1)
        self.assertEqual(
            [item.id for item in assistants[0].tool_calls or ()], ["a1", "b2"]
        )
        self.assertEqual(assistants[0].provider_parts, parts)
        tool_ids = [
            message.tool_call_id for message in messages if message.role == "tool"
        ]
        self.assertEqual(tool_ids, ["a1", "b2"])

    async def test_double_pause_keeps_one_declaration_across_resumes(self) -> None:
        def handler(tool_call, _context):
            if tool_call.name in {"approve", "ask"}:
                return ToolPause(kind=PauseKind.QUESTION, input={})
            return ToolResult(model_content="ok")

        tools = RecordingTools(["approve", "ask", "follow"], handler)
        parts = [
            {"type": "tool_use", "id": "a1", "name": "approve", "input": {}},
            {"type": "tool_use", "id": "b2", "name": "ask", "input": {}},
            {"type": "tool_use", "id": "c3", "name": "follow", "input": {}},
        ]
        model = ScriptedModel(
            [
                ModelReply(
                    provider_parts=parts,
                    tool_calls=[
                        call("a1", "approve"),
                        call("b2", "ask"),
                        call("c3", "follow"),
                    ],
                    finish_reason=FinishReason.TOOL_CALLS,
                ),
                ModelReply(content="finished", finish_reason=FinishReason.STOP),
            ]
        )
        harness = self._harness(model, tools)
        first = await _wait(harness, self.store, model)
        self.assertEqual(first.status, RunStatus.WAITING)
        second = await harness.run(
            RunRequest(
                run_id="run-1",
                messages=[],
                limits=RunLimits(max_iterations=5),
                plugin_ids=("test:1",),
            ),
            resume=ResumeInput(
                tool_call_id="a1", result=ToolResult(model_content="approved")
            ),
        )
        self.assertEqual(second.status, RunStatus.WAITING)
        assert second.checkpoint is not None
        self.assertEqual(second.checkpoint.pending_tool_call.id, "b2")

        model.requests.clear()
        third = await harness.run(
            RunRequest(
                run_id="run-1",
                messages=[],
                limits=RunLimits(max_iterations=5),
                plugin_ids=("test:1",),
            ),
            resume=ResumeInput(
                tool_call_id="b2", result=ToolResult(model_content="answered")
            ),
        )
        self.assertEqual(third.status, RunStatus.COMPLETED)
        messages = list(model.requests[0].messages)
        assistants = [message for message in messages if message.role == "assistant"]
        self.assertEqual(len(assistants), 1)
        self.assertEqual(
            [item.id for item in assistants[0].tool_calls or ()], ["a1", "b2", "c3"]
        )
        self.assertEqual(assistants[0].provider_parts, parts)
        tool_ids = [
            message.tool_call_id for message in messages if message.role == "tool"
        ]
        self.assertEqual(tool_ids, ["a1", "b2", "c3"])

    async def test_resume_without_parts_declares_suffix_exactly_once(self) -> None:
        pause = ToolPause(
            kind=PauseKind.APPROVAL, input={"interaction_kind": "tool_approval"}
        )
        tools = RecordingTools(["approve", "follow"], _pause_tool("approve", pause))
        model = ScriptedModel(
            [
                ModelReply(
                    tool_calls=[call("a1", "approve"), call("b2", "follow")],
                    finish_reason=FinishReason.TOOL_CALLS,
                ),
                ModelReply(content="finished", finish_reason=FinishReason.STOP),
            ]
        )
        harness = self._harness(model, tools)
        wait = await _wait(harness, self.store, model)
        self.assertEqual(wait.status, RunStatus.WAITING)
        stored = await self.store.load("run-1")
        assert stored is not None
        # This paused turn has no native provider parts, so the suffix cannot
        # be folded into it; it must still be declared once, in order.
        self.assertIsNone(stored.messages[-1].provider_parts)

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
        messages = list(model.requests[0].messages)
        assistants = [message for message in messages if message.role == "assistant"]
        declared = [
            tool_call.id
            for message in assistants
            for tool_call in message.tool_calls or ()
        ]
        self.assertEqual(declared, ["a1", "b2"])
        self.assertTrue(all(message.provider_parts is None for message in assistants))
        tool_ids = [
            message.tool_call_id for message in messages if message.role == "tool"
        ]
        self.assertEqual(tool_ids, ["a1", "b2"])

    async def test_resume_matches_only_the_pending_declaration(self) -> None:
        from clouisle_harness import Message, ToolCall

        native_parts = [{"type": "text", "text": "native"}]
        pending_parts = [{"type": "text", "text": "paused"}]
        later_parts = [{"type": "text", "text": "later"}]
        checkpoint = Checkpoint(
            schema_version=1,
            run_id="run-native",
            iteration=1,
            messages=[
                user("go"),
                Message(
                    role="assistant",
                    content="native",
                    tool_calls=[ToolCall(id="n1", name="native_one", arguments="{}")],
                    provider_parts=native_parts,
                ),
                Message(
                    role="tool",
                    content="{}",
                    name="native_one",
                    tool_call_id="n1",
                ),
                Message(
                    role="assistant",
                    content="pause",
                    tool_calls=[ToolCall(id="a1", name="approve", arguments="{}")],
                    provider_parts=pending_parts,
                ),
                # A different native turn after the pending step: scanning
                # backwards must skip it because it does not declare `a1`.
                Message(
                    role="assistant",
                    content="later",
                    tool_calls=[ToolCall(id="n2", name="native_two", arguments="{}")],
                    provider_parts=later_parts,
                ),
                Message(
                    role="tool",
                    content="{}",
                    name="native_two",
                    tool_call_id="n2",
                ),
            ],
            pending_tool_call=ToolCall(id="a1", name="approve", arguments="{}"),
            pending_pause=ToolPause(kind=PauseKind.APPROVAL, input={"approved": False}),
            remaining_tool_calls=[ToolCall(id="b2", name="follow", arguments="{}")],
            visible_tool_names=("approve", "follow", "native_one", "native_two"),
            plugin_ids=("test:1",),
        )
        await self.store.save(checkpoint)
        tools = RecordingTools(
            ["approve", "follow", "native_one", "native_two"],
            lambda tool_call, _context: ToolResult(
                model_content=json.dumps({"ran": tool_call.name})
            ),
        )
        model = ScriptedModel(
            [ModelReply(content="finished", finish_reason=FinishReason.STOP)]
        )
        resumed = await self._harness(model, tools).run(
            RunRequest(
                run_id="run-native",
                messages=[],
                limits=RunLimits(max_iterations=4),
                plugin_ids=("test:1",),
            ),
            resume=ResumeInput(
                tool_call_id="a1",
                result=ToolResult(model_content='{"approved":true}'),
            ),
        )
        self.assertEqual(resumed.status, RunStatus.COMPLETED)
        self.assertEqual(resumed.content, "finished")
        self.assertEqual([tool_call.name for tool_call in tools.calls], ["follow"])
        messages = list(model.requests[0].messages)
        assistants = [message for message in messages if message.role == "assistant"]
        self.assertEqual(len(assistants), 3)
        self.assertEqual(
            [tool_call.id for tool_call in assistants[0].tool_calls or ()], ["n1"]
        )
        self.assertEqual(assistants[0].provider_parts, native_parts)
        self.assertEqual(
            [tool_call.id for tool_call in assistants[1].tool_calls or ()],
            ["a1", "b2"],
        )
        self.assertEqual(assistants[1].provider_parts, pending_parts)
        self.assertEqual(
            [tool_call.id for tool_call in assistants[2].tool_calls or ()], ["n2"]
        )
        self.assertEqual(assistants[2].provider_parts, later_parts)
        tool_ids = [
            message.tool_call_id for message in messages if message.role == "tool"
        ]
        self.assertEqual(tool_ids, ["n1", "n2", "a1", "b2"])

    async def test_resumed_call_already_declared_is_not_duplicated(self) -> None:
        from clouisle_harness import Message, ToolCall

        parts = [{"type": "text", "text": "plan"}]
        checkpoint = Checkpoint(
            schema_version=1,
            run_id="run-deduped",
            iteration=1,
            messages=[
                user("go"),
                Message(
                    role="assistant",
                    content="plan",
                    tool_calls=[
                        ToolCall(id="a1", name="approve", arguments="{}"),
                        ToolCall(id="b2", name="follow", arguments="{}"),
                    ],
                    provider_parts=parts,
                ),
            ],
            pending_tool_call=ToolCall(id="a1", name="approve", arguments="{}"),
            pending_pause=ToolPause(kind=PauseKind.APPROVAL, input={"approved": False}),
            remaining_tool_calls=[
                ToolCall(id="b2", name="follow", arguments="{}"),
                ToolCall(id="c3", name="follow", arguments="{}"),
            ],
            visible_tool_names=("approve", "follow"),
            plugin_ids=("test:1",),
        )
        await self.store.save(checkpoint)
        tools = RecordingTools(
            ["approve", "follow"],
            lambda tool_call, _context: ToolResult(
                model_content=json.dumps({"ran": tool_call.name})
            ),
        )
        model = ScriptedModel(
            [ModelReply(content="finished", finish_reason=FinishReason.STOP)]
        )
        resumed = await self._harness(model, tools).run(
            RunRequest(
                run_id="run-deduped",
                messages=[],
                limits=RunLimits(max_iterations=4),
                plugin_ids=("test:1",),
            ),
            resume=ResumeInput(
                tool_call_id="a1",
                result=ToolResult(model_content='{"approved":true}'),
            ),
        )
        self.assertEqual(resumed.status, RunStatus.COMPLETED)
        messages = list(model.requests[0].messages)
        assistants = [message for message in messages if message.role == "assistant"]
        self.assertEqual(len(assistants), 1)
        self.assertEqual(
            [tool_call.id for tool_call in assistants[0].tool_calls or ()],
            ["a1", "b2", "c3"],
        )
        self.assertEqual(assistants[0].provider_parts, parts)
        tool_ids = [
            message.tool_call_id for message in messages if message.role == "tool"
        ]
        self.assertEqual(tool_ids, ["a1", "b2", "c3"])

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

    async def test_pause_checkpoint_preserves_tool_call_provider_metadata(
        self,
    ) -> None:
        from clouisle_harness import ToolCall

        pause = ToolPause(
            kind=PauseKind.APPROVAL, input={"interaction_kind": "tool_approval"}
        )
        tools = RecordingTools(["approve", "follow"], _pause_tool("approve", pause))
        model = ScriptedModel(
            [
                ModelReply(
                    provider_parts=[
                        {"text": "plan", "thought_signature": "c2ln"},
                        {"function_call": {"name": "approve", "args": {}}},
                    ],
                    tool_calls=[
                        ToolCall(
                            id="a1",
                            name="approve",
                            arguments="{}",
                            provider_id="gemini-call-0",
                            thought_signature="c2lnbmF0dXJl",
                        ),
                        ToolCall(
                            id="b2",
                            name="follow",
                            arguments='{"x": 1}',
                            provider_id="gemini-call-1",
                            thought_signature="c2lnbmF0dXJlLTI=",
                        ),
                    ],
                    finish_reason=FinishReason.TOOL_CALLS,
                )
            ]
        )
        result = await self._harness(model, tools).run(
            RunRequest(
                run_id="run-metadata",
                messages=[user("go")],
                limits=RunLimits(max_iterations=2),
            )
        )
        self.assertEqual(result.status, RunStatus.WAITING)

        loaded = await self.store.load("run-metadata")
        assert loaded is not None
        self.assertEqual(loaded.pending_tool_call.provider_id, "gemini-call-0")
        self.assertEqual(loaded.pending_tool_call.thought_signature, "c2lnbmF0dXJl")
        self.assertEqual(len(loaded.messages), 2)
        history_call = loaded.messages[-1].tool_calls[0]
        self.assertEqual(history_call.id, "a1")
        self.assertEqual(history_call.provider_id, "gemini-call-0")
        self.assertEqual(history_call.thought_signature, "c2lnbmF0dXJl")
        self.assertEqual(
            loaded.messages[-1].provider_parts,
            [
                {"text": "plan", "thought_signature": "c2ln"},
                {"function_call": {"name": "approve", "args": {}}},
            ],
        )
        self.assertEqual(len(loaded.remaining_tool_calls), 1)
        self.assertEqual(loaded.remaining_tool_calls[0].id, "b2")
        self.assertEqual(loaded.remaining_tool_calls[0].provider_id, "gemini-call-1")
        self.assertEqual(
            loaded.remaining_tool_calls[0].thought_signature,
            "c2lnbmF0dXJlLTI=",
        )

    def test_checkpoint_codec_reads_legacy_calls_without_metadata(self) -> None:
        from clouisle_harness import Message, ToolCall
        from clouisle_harness.runtime import checkpoint_from_dict, checkpoint_to_dict

        checkpoint = Checkpoint(
            schema_version=1,
            run_id="legacy",
            iteration=1,
            messages=[
                Message(
                    role="assistant",
                    content="call",
                    tool_calls=[ToolCall(id="t", name="ask", arguments="{}")],
                )
            ],
            pending_tool_call=ToolCall(id="t", name="ask", arguments="{}"),
            pending_pause=ToolPause(kind=PauseKind.QUESTION, input={}),
            remaining_tool_calls=[ToolCall(id="u", name="follow", arguments="{}")],
        )
        data = checkpoint_to_dict(checkpoint)
        # Simulate records written before provider metadata existed.
        for raw in (
            data["pending_tool_call"],
            data["messages"][0]["tool_calls"][0],
            data["remaining_tool_calls"][0],
        ):
            raw.pop("provider_id", None)
            raw.pop("thought_signature", None)
        loaded = checkpoint_from_dict(data)
        self.assertIsNone(loaded.pending_tool_call.provider_id)
        self.assertIsNone(loaded.messages[0].tool_calls[0].thought_signature)
        self.assertIsNone(loaded.remaining_tool_calls[0].provider_id)
        self.assertIsNone(loaded.messages[0].provider_parts)

    async def test_concurrent_waits_by_run_id_and_stale_consume_protection(
        self,
    ) -> None:
        def usage():
            return Usage(prompt_tokens=1, completion_tokens=1, total_tokens=2)

        pause = ToolPause(kind=PauseKind.QUESTION, input={"q": "1"})
        other = RecordingTools(["other"], lambda _tc, _ctx: ToolResult("other"))
        tools = RecordingTools(["ask", "removed"], _pause_tool("ask", pause))
        model = ScriptedModel(
            [
                ModelReply(
                    tool_calls=[call("q1", "ask"), call("r1", "removed")],
                    finish_reason=FinishReason.TOOL_CALLS,
                    usage=usage(),
                ),
                ModelReply(
                    tool_calls=[call("q2", "ask")],
                    finish_reason=FinishReason.TOOL_CALLS,
                    usage=usage(),
                ),
                ModelReply(content="done-a", usage=usage()),
                ModelReply(content="done-b", usage=usage()),
            ]
        )

        harness = Harness(model, [other, tools], BudgetedContextStrategy())
        wait_a = await harness.run(
            RunRequest(
                run_id="run-a",
                messages=[user("a")],
                limits=RunLimits(max_iterations=4),
            )
        )
        wait_b = await harness.run(
            RunRequest(
                run_id="run-b",
                messages=[user("b")],
                limits=RunLimits(max_iterations=4),
            )
        )
        self.assertEqual(wait_a.status, RunStatus.WAITING)
        self.assertEqual(wait_b.status, RunStatus.WAITING)

        # Even if `removed` is dropped from fresh discovery, run-a's suffix
        # retains its original dispatch route to `tools` (and not `other`).
        tools.names = ["ask"]
        res_a = await harness.run(
            RunRequest(
                run_id="run-a",
                messages=[],
                limits=RunLimits(max_iterations=4),
            ),
            resume=ResumeInput(
                tool_call_id="q1",
                result=ToolResult(model_content="ok"),
                checkpoint=wait_a.checkpoint,
            ),
        )
        self.assertEqual(res_a.status, RunStatus.COMPLETED)
        self.assertIn("r1", [c.id for c in tools.calls])
        self.assertEqual(other.calls, [])

        res_b = await harness.run(
            RunRequest(
                run_id="run-b",
                messages=[],
                limits=RunLimits(max_iterations=4),
            ),
            resume=ResumeInput(
                tool_call_id="q2",
                result=ToolResult(model_content="ok"),
                checkpoint=wait_b.checkpoint,
            ),
        )
        self.assertEqual(res_b.status, RunStatus.COMPLETED)

    async def test_mismatched_local_wait_and_stale_reuse_of_call_id_rejected(
        self,
    ) -> None:
        pause = ToolPause(kind=PauseKind.QUESTION, input={})
        tools = RecordingTools(["ask"], _pause_tool("ask", pause))
        # Another harness wrote run-foreign without plugin_ids; a second
        # harness that only has run-local pending must reject loading run-foreign.
        foreign = Harness(
            ScriptedModel(
                [
                    ModelReply(
                        tool_calls=[call("q1", "ask")],
                        finish_reason=FinishReason.TOOL_CALLS,
                        usage=Usage(prompt_tokens=1, completion_tokens=1),
                    )
                ]
            ),
            [tools],
            BudgetedContextStrategy(),
            checkpoint_store=self.store,
        )
        await foreign.run(
            RunRequest(
                run_id="run-foreign",
                messages=[user("f")],
                limits=RunLimits(max_iterations=2),
            )
        )
        local = Harness(
            ScriptedModel(
                [
                    ModelReply(
                        tool_calls=[call("q2", "ask")],
                        finish_reason=FinishReason.TOOL_CALLS,
                        usage=Usage(prompt_tokens=1, completion_tokens=1),
                    )
                ]
            ),
            [tools],
            BudgetedContextStrategy(),
            checkpoint_store=self.store,
        )
        await local.run(
            RunRequest(
                run_id="run-local",
                messages=[user("l")],
                limits=RunLimits(max_iterations=2),
            )
        )
        with self.assertRaises(CheckpointError):
            await local.run(
                RunRequest(
                    run_id="run-foreign",
                    messages=[],
                    limits=RunLimits(max_iterations=2),
                ),
                resume=ResumeInput(tool_call_id="q1", result=ToolResult("x")),
            )

        # Overwriting the same run_id locally triggers the post-load mismatch guard.
        local_stored = await self.store.load("run-local")
        assert local_stored is not None
        tampered_local = Checkpoint(
            schema_version=1,
            run_id="run-local",
            iteration=local_stored.iteration,
            messages=local_stored.messages,
            pending_tool_call=local_stored.pending_tool_call,
            pending_pause=ToolPause(kind=PauseKind.QUESTION, input={"tampered": True}),
            visible_tool_names=local_stored.visible_tool_names,
            plugin_ids=local_stored.plugin_ids,
        )
        await self.store.save(tampered_local)
        with self.assertRaises(CheckpointError) as mismatch:
            await local.run(
                RunRequest(
                    run_id="run-local",
                    messages=[],
                    limits=RunLimits(max_iterations=2),
                ),
                resume=ResumeInput(tool_call_id="q2", result=ToolResult("x")),
            )
        self.assertIn("pending wait state", str(mismatch.exception))

        # Stale checkpoint cannot consume a newer wait reusing the same call_id
        # (including JSON type changes such as True vs 1).
        older = await self.store.load("run-foreign")
        assert older is not None
        bool_wait = Checkpoint(
            schema_version=1,
            run_id="run-foreign",
            iteration=2,
            messages=[user("newer")],
            pending_tool_call=older.pending_tool_call,
            pending_pause=ToolPause(kind=PauseKind.APPROVAL, input={"approved": True}),
            visible_tool_names=older.visible_tool_names,
            plugin_ids=older.plugin_ids,
        )
        int_wait = Checkpoint(
            schema_version=1,
            run_id="run-foreign",
            iteration=2,
            messages=[user("newer")],
            pending_tool_call=older.pending_tool_call,
            pending_pause=ToolPause(kind=PauseKind.APPROVAL, input={"approved": 1}),
            visible_tool_names=older.visible_tool_names,
            plugin_ids=older.plugin_ids,
        )
        await self.store.save(int_wait)
        self.assertFalse(
            await self.store.consume("run-foreign", "q1", expected_checkpoint=bool_wait)
        )
        self.assertTrue(
            await self.store.consume("run-foreign", "q1", expected_checkpoint=int_wait)
        )

        # Reusing a pending tool call ID across waits in the same run is rejected.
        dup_wait = Harness(
            ScriptedModel(
                [
                    ModelReply(
                        tool_calls=[call("q_dup", "ask")],
                        finish_reason=FinishReason.TOOL_CALLS,
                        usage=Usage(prompt_tokens=1, completion_tokens=1),
                    ),
                    ModelReply(
                        tool_calls=[call("q_dup", "ask")],
                        finish_reason=FinishReason.TOOL_CALLS,
                        usage=Usage(prompt_tokens=1, completion_tokens=1),
                    ),
                ]
            ),
            [tools],
            BudgetedContextStrategy(),
            checkpoint_store=self.store,
        )
        w1 = await dup_wait.run(
            RunRequest(
                run_id="run-dup-id",
                messages=[user("first")],
                limits=RunLimits(max_iterations=3),
            )
        )
        self.assertEqual(w1.status, RunStatus.WAITING)
        with self.assertRaises(CheckpointError):
            await dup_wait.run(
                RunRequest(
                    run_id="run-dup-id",
                    messages=[],
                    limits=RunLimits(max_iterations=3),
                ),
                resume=ResumeInput(tool_call_id="q_dup", result=ToolResult("ok")),
            )

    async def test_empty_resumed_suffix_reports_iteration_limit(self) -> None:
        pause = ToolPause(kind=PauseKind.QUESTION, input={})
        tools = RecordingTools(["ask"], _pause_tool("ask", pause))
        model = ScriptedModel(
            [
                ModelReply(
                    tool_calls=[call("q1", "ask")],
                    finish_reason=FinishReason.TOOL_CALLS,
                    usage=Usage(prompt_tokens=1, completion_tokens=1),
                )
            ]
        )
        harness = self._harness(model, tools)
        wait = await harness.run(
            RunRequest(
                run_id="cap-resume",
                messages=[user("go")],
                limits=RunLimits(max_iterations=1),
                plugin_ids=("p:1",),
            )
        )
        self.assertEqual(wait.status, RunStatus.WAITING)
        resumed = await harness.run(
            RunRequest(
                run_id="cap-resume",
                messages=[],
                limits=RunLimits(max_iterations=1),
                plugin_ids=("p:1",),
            ),
            resume=ResumeInput(tool_call_id="q1", result=ToolResult("ok")),
        )
        self.assertEqual(resumed.status, RunStatus.ITERATION_LIMIT)


if __name__ == "__main__":
    unittest.main()
