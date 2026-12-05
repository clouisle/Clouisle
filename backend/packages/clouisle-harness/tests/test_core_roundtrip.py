"""Bare-wheel core contract: no product imports, one real tool round trip."""

from __future__ import annotations

import importlib.metadata
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from clouisle_harness import (
    BudgetedContextStrategy,
    ConfigurationError,
    FinishReason,
    Harness,
    ModelReply,
    RunLimits,
    RunRequest,
    RunStatus,
    ToolCall,
    ToolResult,
)
from support import RecordingTools, ScriptedModel, call, usage, user


class WheelContractTests(unittest.TestCase):
    def test_bare_wheel_has_no_unconditional_dependencies(self) -> None:
        requirements = importlib.metadata.requires("clouisle-harness") or []
        for requirement in requirements:
            self.assertIn(
                "extra ==",
                requirement,
                f"unexpected unconditional dependency: {requirement}",
            )

    def test_core_does_not_import_product_or_heavy_modules(self) -> None:
        # A fresh interpreter proves the import graph itself; the surrounding
        # test process may already have loaded other packages.
        import subprocess

        code = (
            "import sys, clouisle_harness; "
            "print(','.join(sorted(m for m in "
            "('app', 'langchain', 'pydantic', 'harbor') if m in sys.modules)))"
        )
        result = subprocess.run(
            [sys.executable, "-c", code],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "")


class RoundTripTests(unittest.IsolatedAsyncioTestCase):
    async def test_two_tools_write_read_and_pair_ids_in_model_view(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)

            def handler(call: ToolCall, _context):
                if call.name == "write_file":
                    payload = json.loads(call.arguments)
                    (root / payload["path"]).write_text(payload["text"])
                    return ToolResult(model_content=json.dumps({"written": True}))
                payload = json.loads(call.arguments)
                return ToolResult(model_content=(root / payload["path"]).read_text())

            tools = RecordingTools(["write_file", "read_file"], handler)
            model = ScriptedModel(
                [
                    ModelReply(
                        tool_calls=[
                            call(
                                "c1", "write_file", {"path": "a.txt", "text": "hello"}
                            ),
                            call("c2", "read_file", {"path": "a.txt"}),
                        ],
                        finish_reason=FinishReason.TOOL_CALLS,
                        usage=usage(),
                    ),
                    ModelReply(content="done", usage=usage()),
                ]
            )
            harness = Harness(model, [tools], BudgetedContextStrategy())
            result = await harness.run(
                RunRequest(
                    run_id="roundtrip",
                    messages=[user("write then read")],
                    limits=RunLimits(max_iterations=4),
                )
            )
            self.assertEqual(result.status, RunStatus.COMPLETED)
            self.assertEqual(result.content, "done")
            self.assertEqual((root / "a.txt").read_text(), "hello")
            self.assertEqual([c.id for c in tools.calls], ["c1", "c2"])
            self.assertEqual(result.usage.prompt_tokens, 20)

            second = model.requests[1].messages
            assistant = [m for m in second if m.role == "assistant" and m.tool_calls]
            tool_messages = [m for m in second if m.role == "tool"]
            self.assertEqual([m.id for m in assistant[0].tool_calls], ["c1", "c2"])
            self.assertEqual([m.tool_call_id for m in tool_messages], ["c1", "c2"])
            self.assertEqual(tool_messages[1].content, "hello")

    async def test_empty_tool_directory_executes_nothing(self) -> None:
        tools = RecordingTools([], lambda *_: ToolResult(model_content="unused"))
        model = ScriptedModel([ModelReply(content="plain", usage=usage())])
        harness = Harness(model, [tools], BudgetedContextStrategy())
        result = await harness.run(
            RunRequest(
                run_id="empty-tools",
                messages=[user("hi")],
                limits=RunLimits(max_iterations=2),
            )
        )
        self.assertEqual(result.status, RunStatus.COMPLETED)
        self.assertEqual(tools.calls, [])

    async def test_duplicate_tool_names_are_configuration_errors(self) -> None:
        first = RecordingTools(["dup"], lambda *_: ToolResult(model_content="a"))
        second = RecordingTools(["dup"], lambda *_: ToolResult(model_content="b"))
        harness = Harness(
            ScriptedModel([ModelReply(content="never")]),
            [first, second],
            BudgetedContextStrategy(),
        )
        with self.assertRaises(ConfigurationError):
            await harness.run(
                RunRequest(
                    run_id="duplicate",
                    messages=[user("hi")],
                    limits=RunLimits(max_iterations=2),
                )
            )

    async def test_undeclared_call_is_rejected_without_execution(self) -> None:
        tools = RecordingTools(["known"], lambda *_: ToolResult(model_content="ok"))
        model = ScriptedModel(
            [
                ModelReply(
                    tool_calls=[call("x", "unknown_tool")],
                    finish_reason=FinishReason.TOOL_CALLS,
                    usage=usage(),
                ),
                ModelReply(content="after", usage=usage()),
            ]
        )
        harness = Harness(model, [tools], BudgetedContextStrategy())
        result = await harness.run(
            RunRequest(
                run_id="undeclared",
                messages=[user("go")],
                limits=RunLimits(max_iterations=3),
            )
        )
        self.assertEqual(result.content, "after")
        self.assertEqual(tools.calls, [])
        error_tool = [m for m in model.requests[1].messages if m.role == "tool"]
        self.assertIn("undeclared_tool", error_tool[0].content)

    async def test_failed_tool_becomes_an_error_result_and_model_continues(
        self,
    ) -> None:
        def handler(*_args):
            raise RuntimeError("boom")

        tools = RecordingTools(["broken"], handler)
        model = ScriptedModel(
            [
                ModelReply(
                    tool_calls=[call("b1", "broken")],
                    finish_reason=FinishReason.TOOL_CALLS,
                    usage=usage(),
                ),
                ModelReply(content="recovered", usage=usage()),
            ]
        )
        harness = Harness(model, [tools], BudgetedContextStrategy())
        result = await harness.run(
            RunRequest(
                run_id="tool-error",
                messages=[user("go")],
                limits=RunLimits(max_iterations=3),
            )
        )
        self.assertEqual(result.content, "recovered")
        error_tool = [m for m in model.requests[1].messages if m.role == "tool"]
        self.assertIn("boom", error_tool[0].content)

    async def test_deadline_stops_before_another_tool_call(self) -> None:
        executed: list[str] = []

        def handler(call: ToolCall, _context):
            executed.append(call.name)
            return ToolResult(model_content="ok")

        tools = RecordingTools(["work"], handler)
        model = ScriptedModel(
            [
                ModelReply(
                    tool_calls=[call("w1", "work")],
                    finish_reason=FinishReason.TOOL_CALLS,
                    usage=usage(),
                ),
                ModelReply(content="late", usage=usage()),
            ],
            delay=0.06,
        )
        harness = Harness(model, [tools], BudgetedContextStrategy())
        result = await harness.run(
            RunRequest(
                run_id="deadline",
                messages=[user("go")],
                limits=RunLimits(deadline_seconds=0.05),
            )
        )
        self.assertEqual(result.status, RunStatus.DEADLINE_EXCEEDED)
        self.assertEqual(executed, [])

    async def test_iteration_limit_reports_the_cap(self) -> None:
        tools = RecordingTools(["loop"], lambda *_: ToolResult(model_content="ok"))
        model = ScriptedModel(
            [
                ModelReply(
                    tool_calls=[call("l1", "loop")],
                    finish_reason=FinishReason.TOOL_CALLS,
                    usage=usage(),
                )
            ]
        )
        harness = Harness(model, [tools], BudgetedContextStrategy())
        result = await harness.run(
            RunRequest(
                run_id="cap",
                messages=[user("go")],
                limits=RunLimits(max_iterations=1),
            )
        )
        self.assertEqual(result.status, RunStatus.ITERATION_LIMIT)
        self.assertEqual(len(model.requests), 1)

    def test_run_limits_require_a_positive_bound(self) -> None:
        with self.assertRaises(ValueError):
            RunLimits()
        with self.assertRaises(ValueError):
            RunLimits(max_iterations=0)
        with self.assertRaises(ValueError):
            RunLimits(deadline_seconds=-1)


if __name__ == "__main__":
    unittest.main()
