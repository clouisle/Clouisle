"""Invalid-input branches for the file store, plugins, tools and CLI."""

from __future__ import annotations

import contextlib
import io
import json
import os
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
            "bad-version": {
                "schema_version": "x",
                "run_id": "bad-version",
                "iteration": 1,
            },
            "bad-messages": {
                "schema_version": 1,
                "run_id": "bad-messages",
                "iteration": 1,
                "messages": "none",
                "pending_tool_call": {"id": "x", "name": "n"},
                "pending_pause": {"kind": "question", "input": {}},
            },
            "bad-pause": {
                "schema_version": 1,
                "run_id": "bad-pause",
                "iteration": 1,
                "messages": [],
                "pending_tool_call": {"id": "x", "name": "n"},
                "pending_pause": "none",
            },
            "bad-kind": {
                "schema_version": 1,
                "run_id": "bad-kind",
                "iteration": 1,
                "messages": [],
                "pending_tool_call": {"id": "x", "name": "n"},
                "pending_pause": {"kind": "other", "input": {}},
            },
            "bad-pause-input": {
                "schema_version": 1,
                "run_id": "bad-pause-input",
                "iteration": 1,
                "messages": [],
                "pending_tool_call": {"id": "x", "name": "n"},
                "pending_pause": {"kind": "question", "input": "no"},
            },
            "bad-tool-call": {
                "schema_version": 1,
                "run_id": "bad-tool-call",
                "iteration": 1,
                "messages": [],
                "pending_tool_call": {"name": "n"},
                "pending_pause": {"kind": "question", "input": {}},
            },
            "bad-message": {
                "schema_version": 1,
                "run_id": "bad-message",
                "iteration": 1,
                "messages": ["no"],
                "pending_tool_call": {"id": "x", "name": "n"},
                "pending_pause": {"kind": "question", "input": {}},
            },
            "bad-role": {
                "schema_version": 1,
                "run_id": "bad-role",
                "iteration": 1,
                "messages": [{"role": "robot", "content": "x"}],
                "pending_tool_call": {"id": "x", "name": "n"},
                "pending_pause": {"kind": "question", "input": {}},
            },
            "bad-content": {
                "schema_version": 1,
                "run_id": "bad-content",
                "iteration": 1,
                "messages": [{"role": "user", "content": 4}],
                "pending_tool_call": {"id": "x", "name": "n"},
                "pending_pause": {"kind": "question", "input": {}},
            },
            "bad-part": {
                "schema_version": 1,
                "run_id": "bad-part",
                "iteration": 1,
                "messages": [
                    {"role": "user", "content": [{"type": "robot", "text": "x"}]}
                ],
                "pending_tool_call": {"id": "x", "name": "n"},
                "pending_pause": {"kind": "question", "input": {}},
            },
            "bad-identities": {
                "schema_version": 1,
                "run_id": "bad-identities",
                "iteration": 1,
                "messages": [],
                "pending_tool_call": {"id": "x", "name": "n"},
                "pending_pause": {"kind": "question", "input": {}},
                "visible_tool_names": [1],
            },
            "bad-remaining-entry": {
                "schema_version": 1,
                "run_id": "bad-remaining-entry",
                "iteration": 1,
                "messages": [],
                "pending_tool_call": {"id": "x", "name": "n"},
                "pending_pause": {"kind": "question", "input": {}},
                "remaining_tool_calls": [None],
            },
            "bad-remaining-type": {
                "schema_version": 1,
                "run_id": "bad-remaining-type",
                "iteration": 1,
                "messages": [],
                "pending_tool_call": {"id": "x", "name": "n"},
                "pending_pause": {"kind": "question", "input": {}},
                "remaining_tool_calls": "bad",
            },
            "bad-visible-type": {
                "schema_version": 1,
                "run_id": "bad-visible-type",
                "iteration": 1,
                "messages": [],
                "pending_tool_call": {"id": "x", "name": "n"},
                "pending_pause": {"kind": "question", "input": {}},
                "visible_tool_names": "bad",
            },
            "bad-plugin-type": {
                "schema_version": 1,
                "run_id": "bad-plugin-type",
                "iteration": 1,
                "messages": [],
                "pending_tool_call": {"id": "x", "name": "n"},
                "pending_pause": {"kind": "question", "input": {}},
                "plugin_ids": "bad",
            },
            "bad-routes-type": {
                "schema_version": 1,
                "run_id": "bad-routes-type",
                "iteration": 1,
                "messages": [],
                "pending_tool_call": {"id": "x", "name": "n"},
                "pending_pause": {"kind": "question", "input": {}},
                "tool_routes": "bad",
            },
            "bad-routes-val": {
                "schema_version": 1,
                "run_id": "bad-routes-val",
                "iteration": 1,
                "messages": [],
                "pending_tool_call": {"id": "x", "name": "n"},
                "pending_pause": {"kind": "question", "input": {}},
                "tool_routes": {"t": -1},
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

    async def test_checkpoint_dir_validation_rejects_non_private_dirs(self) -> None:
        base = Path(self.tmp.name)
        file_path = base / "not-a-dir"
        file_path.write_text("x")
        with self.assertRaises(CheckpointError):
            FileCheckpointStore(file_path)

        real_dir = base / "real"
        real_dir.mkdir()
        link_dir = base / "link"
        link_dir.symlink_to(real_dir)
        with self.assertRaises(CheckpointError):
            FileCheckpointStore(link_dir)

        with mock.patch("os.geteuid", return_value=999999):
            with self.assertRaises(CheckpointError):
                FileCheckpointStore(real_dir)

        with mock.patch("os.fchmod", side_effect=OSError("nope")):
            with self.assertRaises(CheckpointError):
                FileCheckpointStore(real_dir)

        fake_stat = mock.MagicMock(st_mode=0o040777, st_uid=os.geteuid())
        with mock.patch("os.fstat", return_value=fake_stat):
            with self.assertRaises(CheckpointError):
                FileCheckpointStore(real_dir)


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

        # Exercise individual _platform_is_safe branches.
        with mock.patch.object(local_tools.os, "supports_dir_fd", set()):
            self.assertFalse(local_tools._platform_is_safe())
        with mock.patch.object(local_tools.os, "supports_fd", set()):
            self.assertFalse(local_tools._platform_is_safe())
        with mock.patch.object(local_tools.os, "supports_follow_symlinks", set()):
            self.assertFalse(local_tools._platform_is_safe())

    async def test_directory_symlink_and_write_directory_errors(self) -> None:
        outside = tempfile.TemporaryDirectory()
        self.addCleanup(outside.cleanup)
        (self.root / "sublink").symlink_to(Path(outside.name))
        res_list = await self._execute("list_files", '{"path": "sublink"}')
        self.assertTrue(res_list.is_error)
        res_write = await self._execute(
            "write_file", '{"path": "sublink/file.txt", "text": "x"}'
        )
        self.assertTrue(res_write.is_error)
        (self.root / "regular").write_text("hi")
        res_not_dir = await self._execute(
            "write_file", '{"path": "regular/child.txt", "text": "x"}'
        )
        self.assertTrue(res_not_dir.is_error)

    async def test_hard_linked_file_and_close_lifecycle(self) -> None:
        target = self.root / "linked.txt"
        outside_dir = tempfile.TemporaryDirectory()
        self.addCleanup(outside_dir.cleanup)
        outside = Path(outside_dir.name) / "outside.txt"
        outside.write_text("original")
        os.link(outside, target)

        with local_tools.LocalWorkspaceProvider(self.root) as provider:
            res = await provider.execute(
                ToolCall(
                    id="w",
                    name="write_file",
                    arguments='{"path": "linked.txt", "text": "updated"}',
                ),
                self.context,
            )
            self.assertFalse(res.is_error)
            self.assertEqual(target.read_text(), "updated")
            self.assertEqual(outside.read_text(), "original")
        # Idempotent close; calls after close return a diagnosable error.
        provider.close()
        closed_res = await provider.execute(
            ToolCall(id="r", name="read_file", arguments='{"path": "linked.txt"}'),
            self.context,
        )
        self.assertTrue(closed_res.is_error)

    async def test_short_write_and_racing_symlink_clean_up_temp_file(self) -> None:
        provider = local_tools.LocalWorkspaceProvider(self.root)
        self.addCleanup(provider.close)
        with mock.patch("os.write", return_value=0):
            res = await provider.execute(
                ToolCall(
                    id="w",
                    name="write_file",
                    arguments='{"path": "short.txt", "text": "abc"}',
                ),
                self.context,
            )
            self.assertTrue(res.is_error)
            self.assertIn("incomplete write", res.model_content)
        self.assertEqual([p.name for p in self.root.iterdir()], [])

        # Replace an existing target with a symlink right before final rename check.
        outside = self.root / "outside_target.txt"
        outside.write_text("x")
        race_file = self.root / "race.txt"
        race_file.write_text("initial")
        real_fsync = os.fsync

        def swap_to_symlink(fd: int) -> None:
            real_fsync(fd)
            if race_file.exists() and not race_file.is_symlink():
                race_file.unlink()
                race_file.symlink_to(outside)

        with mock.patch("os.fsync", side_effect=swap_to_symlink):
            res2 = await provider.execute(
                ToolCall(
                    id="w2",
                    name="write_file",
                    arguments='{"path": "race.txt", "text": "abc"}',
                ),
                self.context,
            )
            self.assertTrue(res2.is_error)
            self.assertIn("symlink", res2.model_content)
        self.assertEqual(outside.read_text(), "x")
        race_file.unlink()
        self.assertEqual([p.name for p in self.root.iterdir()], ["outside_target.txt"])

        # Replacing an existing executable file preserves its ordinary permission bits,
        # while creating a new file uses 0600.
        script = self.root / "run.sh"
        script.write_text("#!/bin/sh\necho old\n")
        os.chmod(script, 0o755)
        ok = await provider.execute(
            ToolCall(
                id="w3",
                name="write_file",
                arguments='{"path": "run.sh", "text": "#!/bin/sh\\necho new\\n"}',
            ),
            self.context,
        )
        self.assertFalse(ok.is_error)
        self.assertEqual(os.stat(script).st_mode & 0o777, 0o755)

        ok_new = await provider.execute(
            ToolCall(
                id="w4",
                name="write_file",
                arguments='{"path": "fresh.txt", "text": "hello"}',
            ),
            self.context,
        )
        self.assertFalse(ok_new.is_error)
        self.assertEqual(os.stat(self.root / "fresh.txt").st_mode & 0o777, 0o600)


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
