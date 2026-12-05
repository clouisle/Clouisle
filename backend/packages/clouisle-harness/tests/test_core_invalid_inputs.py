"""Invalid-input branches for the file store, plugins, tools and CLI."""

from __future__ import annotations

import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

from clouisle_harness import (
    CheckpointError,
    FileCheckpointStore,
    PluginError,
    ToolCall,
    ToolContext,
)
from clouisle_harness.cli import EXIT_USAGE, load_config, main
from clouisle_harness.plugins import (
    GROUP_TOOLS,
    config_fingerprint,
    discover_entry_points,
    load_plugin,
)
from clouisle_harness.tools import local as local_tools


def _run_cli(argv: list[str]) -> tuple[int, str, str]:
    stdout, stderr = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
        code = main(argv)
    return code, stdout.getvalue(), stderr.getvalue()


class FileStoreInvalidTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = FileCheckpointStore(self.tmp.name)

    async def test_absent_checkpoint_and_consumption(self) -> None:
        self.assertIsNone(await self.store.load("absent"))
        self.assertFalse(await self.store.consume("absent", "call"))

    async def test_malformed_content_is_an_error(self) -> None:
        cases = {
            "not-object": [],
            "missing-header": {"messages": []},
            "bad-version": {"schema_version": "x", "run_id": "r", "iteration": 1},
            "bad-messages": {
                "schema_version": 1,
                "run_id": "r",
                "iteration": 1,
                "messages": "none",
                "pending_tool_call": {"id": "x", "name": "n"},
                "pending_pause": {"kind": "question", "input": {}},
            },
            "bad-pause": {
                "schema_version": 1,
                "run_id": "r",
                "iteration": 1,
                "messages": [],
                "pending_tool_call": {"id": "x", "name": "n"},
                "pending_pause": "none",
            },
            "bad-kind": {
                "schema_version": 1,
                "run_id": "r",
                "iteration": 1,
                "messages": [],
                "pending_tool_call": {"id": "x", "name": "n"},
                "pending_pause": {"kind": "other", "input": {}},
            },
            "bad-pause-input": {
                "schema_version": 1,
                "run_id": "r",
                "iteration": 1,
                "messages": [],
                "pending_tool_call": {"id": "x", "name": "n"},
                "pending_pause": {"kind": "question", "input": "no"},
            },
            "bad-tool-call": {
                "schema_version": 1,
                "run_id": "r",
                "iteration": 1,
                "messages": [],
                "pending_tool_call": {"name": "n"},
                "pending_pause": {"kind": "question", "input": {}},
            },
            "bad-message": {
                "schema_version": 1,
                "run_id": "r",
                "iteration": 1,
                "messages": ["no"],
                "pending_tool_call": {"id": "x", "name": "n"},
                "pending_pause": {"kind": "question", "input": {}},
            },
            "bad-role": {
                "schema_version": 1,
                "run_id": "r",
                "iteration": 1,
                "messages": [{"role": "robot", "content": "x"}],
                "pending_tool_call": {"id": "x", "name": "n"},
                "pending_pause": {"kind": "question", "input": {}},
            },
            "bad-content": {
                "schema_version": 1,
                "run_id": "r",
                "iteration": 1,
                "messages": [{"role": "user", "content": 4}],
                "pending_tool_call": {"id": "x", "name": "n"},
                "pending_pause": {"kind": "question", "input": {}},
            },
            "bad-part": {
                "schema_version": 1,
                "run_id": "r",
                "iteration": 1,
                "messages": [
                    {"role": "user", "content": [{"type": "text", "text": "x"}]}
                ],
                "pending_tool_call": {"id": "x", "name": "n"},
                "pending_pause": {"kind": "question", "input": {}},
            },
            "bad-identities": {
                "schema_version": 1,
                "run_id": "r",
                "iteration": 1,
                "messages": [],
                "pending_tool_call": {"id": "x", "name": "n"},
                "pending_pause": {"kind": "question", "input": {}},
                "visible_tool_names": [1],
            },
        }
        for name, payload in cases.items():
            (Path(self.tmp.name) / f"{name}.json").write_text(json.dumps(payload))
            with self.subTest(name=name):
                with self.assertRaises(CheckpointError):
                    await self.store.load(name)

    async def test_run_id_mismatch_in_file_is_an_error(self) -> None:
        payload = {
            "schema_version": 1,
            "run_id": "other",
            "iteration": 1,
            "messages": [],
            "pending_tool_call": {"id": "x", "name": "n"},
            "pending_pause": {"kind": "question", "input": {}},
        }
        (Path(self.tmp.name) / "asked.json").write_text(json.dumps(payload))
        with self.assertRaises(CheckpointError):
            await self.store.load("asked")


class PluginInvalidTests(unittest.TestCase):
    def test_unknown_groups_and_missing_names(self) -> None:
        with self.assertRaises(PluginError):
            discover_entry_points("clouisle_harness.unknown")
        with self.assertRaises(PluginError):
            load_plugin("clouisle_harness.unknown", "x")
        with self.assertRaises(PluginError):
            load_plugin(GROUP_TOOLS, "definitely-not-installed")

    def test_config_fingerprint_ignores_secrets_and_handles_lists(self) -> None:
        first = config_fingerprint(
            {"model": "m", "nested": {"api_token": "a"}, "list": [1, {"secret": 2}]}
        )
        second = config_fingerprint(
            {"model": "m", "nested": {"api_token": "b"}, "list": [1, {"secret": 3}]}
        )
        self.assertEqual(first, second)
        self.assertNotEqual(first, config_fingerprint({"model": "other"}))

    def test_factory_failure_and_non_callable_factory_are_plugin_errors(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        (root / "broken_plugin.py").write_text(
            "from clouisle_harness.plugins import Plugin\n"
            "def factory(config):\n"
            "    raise RuntimeError('factory boom')\n"
            "plugin = Plugin(api_version=1, factory=factory)\n"
            "bad = Plugin(api_version=1, factory=42)\n"
        )
        dist = root / "broken-1.0.dist-info"
        dist.mkdir()
        (dist / "METADATA").write_text("Name: broken\nVersion: 1.0\n")
        (dist / "entry_points.txt").write_text(
            "[clouisle_harness.tools]\nboom = broken_plugin:plugin\nbad = broken_plugin:bad\n"
        )
        sys.path.insert(0, str(root))
        try:
            with self.assertRaises(PluginError):
                load_plugin(GROUP_TOOLS, "boom")
            with self.assertRaises(PluginError):
                load_plugin(GROUP_TOOLS, "bad")
        finally:
            sys.path.remove(str(root))


class LocalToolInvalidTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.provider = local_tools.LocalWorkspaceProvider(self.root)
        self.context = ToolContext(run_id="r", call_index=1)

    async def _execute(self, name: str, arguments: str):
        return await self.provider.execute(
            ToolCall(id="c", name=name, arguments=arguments), self.context
        )

    async def test_unknown_tool_and_bad_text_type(self) -> None:
        self.assertTrue((await self._execute("unknown", "{}")).is_error)
        self.assertTrue(
            (await self._execute("write_file", '{"path": "a", "text": 3}')).is_error
        )

    async def test_invalid_path_shapes(self) -> None:
        for path in ("/abs", "-flag", "~home", "a/" * 20 + "f", "x" * 2000):
            result = await self._execute("read_file", json.dumps({"path": path}))
            self.assertTrue(result.is_error, path)
        long_component = "a" * 300
        result = await self._execute(
            "read_file", json.dumps({"path": "/".join([long_component] * 20)})
        )
        self.assertTrue(result.is_error)

    async def test_non_utf8_file_and_directory_targets(self) -> None:
        (self.root / "bin.dat").write_bytes(b"\xff\xfe\x00")
        self.assertTrue(
            (await self._execute("read_file", '{"path": "bin.dat"}')).is_error
        )
        (self.root / "dir").mkdir()
        self.assertTrue((await self._execute("read_file", '{"path": "dir"}')).is_error)
        self.assertTrue(
            (await self._execute("list_files", '{"path": "missing"}')).is_error
        )

    async def test_unsafe_platform_disables_the_provider(self) -> None:
        with mock.patch.object(local_tools, "_platform_is_safe", return_value=False):
            from clouisle_harness.errors import ConfigurationError

            with self.assertRaises(ConfigurationError):
                local_tools.LocalWorkspaceProvider(self.root)


class CliConfigInvalidTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def _load(self, text: str):
        path = self.root / "c.toml"
        path.write_text(text)
        return load_config(path)

    def test_invalid_configurations_raise(self) -> None:
        cases = (
            "not toml [",
            "[model]\nname = 1\n",
            "[model]\nname='x'\nunknown='y'\n",
            "[model]\nname='x'\n[tools]\nname='y'\n",
            "[model]\nname='x'\n[limits]\nmax_iterations='many'\n",
            "[model]\nname='x'\n[limits]\nunknown=1\n",
        )
        for text in cases:
            with self.subTest(text=text):
                with self.assertRaises((ValueError, OSError)):
                    self._load(text)

    def test_unreadable_config_exits_usage(self) -> None:
        code, _stdout, stderr = _run_cli(
            [
                "run",
                "--config",
                str(self.root / "missing.toml"),
                "--workspace",
                str(self.root),
                "--prompt",
                "x",
            ]
        )
        self.assertEqual(code, EXIT_USAGE)
        self.assertIn("cannot read config", stderr)

    def test_checkpoint_component_requires_a_directory(self) -> None:
        from clouisle_harness.cli import _build_components
        from clouisle_harness.errors import ConfigurationError

        config = self.root / "c.toml"
        config.write_text(
            "[model]\nname='openai'\n[model.config]\nmodel='m'\n"
            "[checkpoint]\nname='file'\n"
        )
        with mock.patch(
            "clouisle_harness.cli.OpenAIModelAdapter", lambda **kwargs: object()
        ):
            with self.assertRaises(ConfigurationError) as caught:
                _build_components(load_config(config), self.root, None)
        self.assertIn("--checkpoint-dir", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
