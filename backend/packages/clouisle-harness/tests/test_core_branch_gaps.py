"""Remaining branch coverage for the package's non-product modules.

These tests target the inverse side of narrow conditions: conversation shapes
without optional fields, tool deltas without ids, malformed checkpoint
payloads, alternate file kinds and direct CLI result rendering.
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent))

from clouisle_harness import (
    Checkpoint,
    ContentPart,
    ContextPreparation,
    FinishReason,
    Message,
    ModelChunk,
    ModelReply,
    PauseKind,
    PreparedContext,
    RunStatus,
    StaticContextStrategy,
    StopDetails,
    StopReason,
    ToolCall,
    ToolPause,
)
from clouisle_harness.cli import (
    _builtin_identity,
    _parse_result_file,
    _print_result,
    load_config,
)
from clouisle_harness.context import estimate_tokens
from clouisle_harness.engine import _close_stream
from clouisle_harness.runtime import (
    FileCheckpointStore,
    checkpoint_from_dict,
    checkpoint_to_dict,
)
from clouisle_harness.tools.local import LocalWorkspaceProvider
from clouisle_harness.types import ToolContext


class RuntimeCodecGapTests(unittest.IsolatedAsyncioTestCase):
    def test_full_codec_round_trip(self) -> None:
        checkpoint = Checkpoint(
            schema_version=1,
            run_id="r",
            iteration=3,
            messages=[
                Message(
                    role="user",
                    content=[ContentPart(type="text", text="hi")],
                ),
                Message(role="tool", content="x", tool_call_id="c", name="n"),
                Message(role="assistant", reasoning_content="r", content=None),
            ],
            pending_tool_call=ToolCall(id="p", name="ask", arguments={"a": 1}),
            pending_pause=ToolPause(kind=PauseKind.QUESTION, input={"q": "x"}),
            remaining_tool_calls=[ToolCall(id="q", name="n", arguments="{}")],
            visible_tool_names=["ask"],
            plugin_ids=["identity"],
            output_truncated=True,
        )
        data = checkpoint_to_dict(checkpoint)
        restored = checkpoint_from_dict(data)
        self.assertEqual(restored.iteration, 3)
        self.assertEqual(restored.pending_tool_call.arguments, '{"a": 1}')
        self.assertEqual(restored.plugin_ids, ("identity",))
        self.assertTrue(restored.output_truncated)

        legacy_data = dict(data)
        legacy_data.pop("output_truncated", None)
        self.assertFalse(checkpoint_from_dict(legacy_data).output_truncated)

        from clouisle_harness.errors import CheckpointError

        bad_truncated = dict(data, output_truncated="yes")
        with self.assertRaises(CheckpointError):
            checkpoint_from_dict(bad_truncated)

    def test_invalid_tool_call_shapes(self) -> None:
        base = {
            "schema_version": 1,
            "run_id": "r",
            "iteration": 1,
            "messages": [],
            "pending_pause": {"kind": "question", "input": {}},
        }
        cases = [
            {"id": "x", "name": "n", "arguments": 3},
            {"id": "x", "name": "n", "arguments": ["a"]},
            {"id": None, "name": "n"},
            "not-a-mapping",
        ]
        from clouisle_harness.errors import CheckpointError

        for call in cases:
            payload = dict(base, pending_tool_call=call)
            with self.subTest(call=call):
                with self.assertRaises(CheckpointError):
                    checkpoint_from_dict(payload)

    def test_invalid_content_parts(self) -> None:
        from clouisle_harness.errors import CheckpointError

        for message in (
            {"role": "user", "content": ["not-a-part"]},
            {"role": "user", "content": [{"type": "robot", "text": "x"}]},
        ):
            payload = {
                "schema_version": 1,
                "run_id": "r",
                "iteration": 1,
                "messages": [message],
                "pending_tool_call": {"id": "x", "name": "n"},
                "pending_pause": {"kind": "question", "input": {}},
            }
            with self.subTest(message=message):
                with self.assertRaises(CheckpointError):
                    checkpoint_from_dict(payload)

        video_payload = {
            "schema_version": 1,
            "run_id": "r",
            "iteration": 1,
            "messages": [
                {"role": "user", "content": [{"type": "video", "video": {"url": "u"}}]}
            ],
            "pending_tool_call": {"id": "x", "name": "n"},
            "pending_pause": {"kind": "question", "input": {}},
        }
        restored = checkpoint_from_dict(video_payload)
        self.assertEqual(restored.messages[0].content[0].type, "video")
        self.assertEqual(restored.messages[0].content[0].video, {"url": "u"})

    async def test_consume_mismatch_and_absent(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            store = FileCheckpointStore(directory)
            checkpoint = Checkpoint(
                schema_version=1,
                run_id="r",
                iteration=1,
                messages=[],
                pending_tool_call=ToolCall(id="p", name="n"),
                pending_pause=ToolPause(kind=PauseKind.QUESTION, input={}),
            )
            await store.save(checkpoint)
            self.assertFalse(await store.consume("r", "other"))
            self.assertTrue(await store.consume("r", "p"))
            self.assertFalse(await store.consume("r", "p"))

            from unittest import mock
            from clouisle_harness.errors import CheckpointError

            # Non-regular state file and non-UTF-8 state file raise CheckpointError.
            (Path(directory) / "dir_state.json").mkdir()
            with self.assertRaises(CheckpointError):
                await store.load("dir_state")
            (Path(directory) / "bad_bytes.json").write_bytes(b"\xff\xfe")
            with self.assertRaises(CheckpointError):
                await store.load("bad_bytes")

            # Closed store rejects further operations.
            store.close()
            store.close()
            with self.assertRaises(CheckpointError):
                await store.load("r")

            with mock.patch(
                "clouisle_harness.runtime._supports_dir_fd", return_value=False
            ):
                with self.assertRaises(CheckpointError):
                    FileCheckpointStore(directory)


class LocalGapTests(unittest.IsolatedAsyncioTestCase):
    async def test_list_reports_file_directory_symlink_and_other_entries(self) -> None:
        with (
            tempfile.TemporaryDirectory() as directory,
            tempfile.TemporaryDirectory() as outside,
        ):
            root = Path(directory)
            (root / "file.txt").write_text("x")
            (root / "sub").mkdir()
            (root / "link").symlink_to(Path(outside))
            os.mkfifo(root / "pipe")
            provider = LocalWorkspaceProvider(root)
            result = await provider.execute(
                ToolCall(id="l", name="list_files", arguments='{"path": "."}'),
                ToolContext(run_id="r", call_index=1),
            )
            payload = json.loads(result.model_content)
            kinds = {entry["name"]: entry["kind"] for entry in payload["entries"]}
            self.assertEqual(kinds["file.txt"], "file")
            self.assertEqual(kinds["sub"], "dir")
            self.assertEqual(kinds["link"], "symlink")
            self.assertEqual(kinds["pipe"], "other")

    async def test_write_over_regular_file_and_refuse_special_file(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "a.txt").write_text("old")
            provider = LocalWorkspaceProvider(root)
            result = await provider.execute(
                ToolCall(
                    id="w",
                    name="write_file",
                    arguments='{"path": "a.txt", "text": "new"}',
                ),
                ToolContext(run_id="r", call_index=1),
            )
            self.assertFalse(result.is_error)
            self.assertEqual((root / "a.txt").read_text(), "new")
            os.mkfifo(root / "pipe")
            refused = await provider.execute(
                ToolCall(
                    id="w2",
                    name="write_file",
                    arguments='{"path": "pipe", "text": "x"}',
                ),
                ToolContext(run_id="r", call_index=1),
            )
            self.assertTrue(refused.is_error)


class CliGapTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def test_print_result_statuses(self) -> None:
        def render(result):
            stdout, stderr = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                code = _print_result(result)
            return code, stdout.getvalue(), stderr.getvalue()

        completed = render(
            SimpleNamespace(status=RunStatus.COMPLETED, content="done\n")
        )
        self.assertEqual(completed[0], 0)
        self.assertEqual(completed[1], "done\n")
        newline = render(SimpleNamespace(status=RunStatus.COMPLETED, content="done"))
        self.assertTrue(newline[1].endswith("done\n"))
        empty = render(SimpleNamespace(status=RunStatus.COMPLETED, content=""))
        self.assertEqual(empty[1], "")
        waiting = render(
            SimpleNamespace(
                status=RunStatus.WAITING,
                checkpoint=Checkpoint(
                    schema_version=1,
                    run_id="r",
                    iteration=1,
                    messages=[],
                    pending_tool_call=ToolCall(id="c", name="n"),
                    pending_pause=ToolPause(kind=PauseKind.QUESTION, input={}),
                ),
            )
        )
        self.assertEqual(waiting[0], 3)
        missing = render(SimpleNamespace(status=RunStatus.WAITING, checkpoint=None))
        self.assertEqual(missing[0], 1)
        failed = render(SimpleNamespace(status=RunStatus.STOPPED, content="partial"))
        self.assertEqual(failed[0], 1)
        self.assertIn("partial", failed[2])
        failed_empty = render(SimpleNamespace(status=RunStatus.STOPPED, content=""))
        self.assertEqual(failed_empty[2].count("run ended"), 1)

    def test_result_file_parsing(self) -> None:
        good = self.root / "good.json"
        good.write_text('{"model_content": "ok", "is_error": true}')
        result = _parse_result_file(good)
        self.assertTrue(result.is_error)
        for payload in (
            "not json",
            "[]",
            '{"model_content": "x", "unknown": 1}',
            '{"model_content": 1}',
            '{"model_content": "x", "is_error": "no"}',
        ):
            path = self.root / "bad.json"
            path.write_text(payload)
            with self.subTest(payload=payload):
                with self.assertRaises(Exception):
                    _parse_result_file(path)
        with self.assertRaises(Exception):
            _parse_result_file(self.root / "absent.json")

    def test_config_accepts_every_documented_table(self) -> None:
        path = self.root / "full.toml"
        path.write_text(
            """
[model]
name = "openai"
[model.config]
model = "gpt"

[context]
name = "budgeted"
[context.config]

[[tools]]
name = "local_workspace"

[[observers]]
name = "missing-observer"

[checkpoint]
name = "file"

[limits]
max_iterations = 3
deadline_seconds = 4
context_limit = 5
max_output_tokens = 6
"""
        )
        config = load_config(path)
        self.assertEqual(config.limits.max_iterations, 3)
        self.assertEqual(config.checkpoint.name, "file")
        self.assertEqual(config.observers[0].name, "missing-observer")

    def test_builtin_identity_records_a_non_secret_fingerprint(self) -> None:
        identity = _builtin_identity(
            "clouisle_harness.models", "openai", {"model": "m", "api_key": "secret"}
        )
        self.assertEqual(identity.distribution, "clouisle-harness")
        self.assertNotIn("secret", identity.as_plugin_id())


class ContextGapTests(unittest.IsolatedAsyncioTestCase):
    async def test_message_json_and_estimate_cover_optional_fields(self) -> None:
        messages = [
            Message(role="system", content="rules"),
            Message(
                role="assistant",
                content="",
                reasoning_content="r",
                name="n",
                tool_calls=[ToolCall(id="c", name="t", arguments="{}")],
            ),
            Message(role="tool", content="result", tool_call_id="c"),
            Message(
                role="user",
                content=[
                    # Text-only part is enough to exercise the part encoder.
                    SimpleNamespace(
                        type="text",
                        text="hello",
                        image=None,
                        video=None,
                        audio=None,
                        file=None,
                    )  # type: ignore[list-item]
                ],
            ),
        ]
        self.assertGreater(estimate_tokens(messages, []), 0)


class PreparationGapTests(unittest.IsolatedAsyncioTestCase):
    async def test_finalize_requires_prepared_context(self) -> None:
        preparation = ContextPreparation(False, lambda: _not_prepared())
        with self.assertRaises(TypeError):
            await preparation.finalize()
        self.assertFalse(preparation.staged)
        summarizing = ContextPreparation(True, lambda: _not_prepared())
        self.assertTrue(summarizing.staged)
        opted_out = ContextPreparation(True, lambda: _not_prepared(), staged=False)
        self.assertFalse(opted_out.staged)

    async def test_static_strategy_returns_the_request_view(self) -> None:
        strategy = StaticContextStrategy()
        preparation = await strategy.prepare(
            SimpleNamespace(
                messages=[Message(role="user", content="hi")],
                input_budget=10,
            )
        )
        prepared = await preparation.finalize()
        self.assertIsInstance(prepared, PreparedContext)


async def _not_prepared() -> object:
    return object()


class EngineHelperGapTests(unittest.IsolatedAsyncioTestCase):
    async def test_close_stream_variants(self) -> None:
        await _close_stream(object())

        class Raising:
            async def aclose(self):
                raise RuntimeError("no")

        await _close_stream(Raising())

    async def test_pause_turn_stop_details_remain_typed(self) -> None:
        details = StopDetails(reason=StopReason.PAUSE_TURN)
        self.assertEqual(details.reason, StopReason.PAUSE_TURN)
        self.assertEqual(
            ModelChunk(finish_reason=FinishReason.STOP).finish_reason, FinishReason.STOP
        )
        self.assertEqual(ModelReply().content, None)


if __name__ == "__main__":
    unittest.main()
