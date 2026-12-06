"""CLI + plugin contract: explicit configuration, offline run, atomic resume."""

from __future__ import annotations

import contextlib
import importlib.metadata
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

TESTS = Path(__file__).resolve().parent
FIXTURE_SRC = TESTS / "fixtures" / "example_plugins" / "src"
sys.path.insert(0, str(TESTS))
sys.path.insert(0, str(FIXTURE_SRC))

from clouisle_harness.cli import (  # noqa: E402
    EXIT_COMPLETED,
    EXIT_USAGE,
    EXIT_WAITING,
    main,
)
from clouisle_harness.errors import PluginError  # noqa: E402
from clouisle_harness.plugins import (  # noqa: E402
    GROUP_MODELS,
    GROUP_TOOLS,
    config_fingerprint,
    discover_entry_points,
    load_plugin,
)


def _write_dist(
    root: Path,
    name: str,
    version: str,
    groups: dict[str, dict[str, str]],
) -> None:
    dist = root / f"{name}-{version}.dist-info"
    dist.mkdir(parents=True)
    (dist / "METADATA").write_text(
        f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n"
    )
    lines: list[str] = []
    for group, entries in groups.items():
        lines.append(f"[{group}]")
        for entry_name, target in entries.items():
            lines.append(f"{entry_name} = {target}")
    (dist / "entry_points.txt").write_text("\n".join(lines) + "\n")


class _TempPath:
    """Temporarily prepend directories to ``sys.path``."""

    def __init__(self, *paths: Path) -> None:
        self.paths = [str(path) for path in paths]

    def __enter__(self) -> None:
        for path in reversed(self.paths):
            sys.path.insert(0, path)

    def __exit__(self, *_exc: object) -> None:
        for path in self.paths:
            with contextlib.suppress(ValueError):
                sys.path.remove(path)


class PluginTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def test_discovery_does_not_import_an_unconfigured_plugin(self) -> None:
        (self.root / "explode_plugin.py").write_text(
            "raise RuntimeError('import boom')\n"
        )
        _write_dist(
            self.root,
            "explode-dist",
            "1.0.0",
            {GROUP_TOOLS: {"explode": "explode_plugin:plugin"}},
        )
        with _TempPath(self.root):
            names = [item.name for item in discover_entry_points(GROUP_TOOLS)]
            self.assertIn("explode", names)
            self.assertNotIn("explode_plugin", sys.modules)
            with self.assertRaises(PluginError):
                load_plugin(GROUP_TOOLS, "explode")

    def test_duplicate_distributions_with_one_name_block(self) -> None:
        _write_dist(
            self.root,
            "first-dist",
            "1.0.0",
            {GROUP_TOOLS: {"dup": "example_plugins.tools:plugin_entry"}},
        )
        _write_dist(
            self.root,
            "second-dist",
            "1.0.0",
            {GROUP_TOOLS: {"dup": "example_plugins.tools:plugin_entry"}},
        )
        with _TempPath(self.root, FIXTURE_SRC):
            with self.assertRaises(PluginError) as caught:
                load_plugin(GROUP_TOOLS, "dup")
            self.assertIn("several distributions", str(caught.exception))

    def test_factory_output_is_validated_per_group(self) -> None:
        (self.root / "bad_plugin.py").write_text(
            "from clouisle_harness.plugins import Plugin\n"
            "def factory(config):\n"
            "    return object()\n"
            "plugin = Plugin(api_version=1, factory=factory)\n"
        )
        _write_dist(
            self.root,
            "bad-dist",
            "1.0.0",
            {GROUP_TOOLS: {"bad": "bad_plugin:plugin"}},
        )
        with _TempPath(self.root):
            with self.assertRaises(PluginError):
                load_plugin(GROUP_TOOLS, "bad")

    def test_api_version_mismatch_and_missing_name_block(self) -> None:
        (self.root / "versioned.py").write_text(
            "from clouisle_harness.plugins import Plugin\n"
            "plugin = Plugin(api_version=2, factory=lambda config: None)\n"
        )
        _write_dist(
            self.root,
            "versioned-dist",
            "1.0.0",
            {GROUP_TOOLS: {"versioned": "versioned:plugin"}},
        )
        with _TempPath(self.root):
            with self.assertRaises(PluginError):
                load_plugin(GROUP_TOOLS, "versioned")
            with self.assertRaises(PluginError):
                load_plugin(GROUP_TOOLS, "absent")

    def test_identity_excludes_secret_config(self) -> None:
        first = config_fingerprint({"model": "m", "api_key": "secret-one"})
        second = config_fingerprint({"model": "m", "api_key": "secret-two"})
        different = config_fingerprint({"model": "other", "api_key": "secret-one"})
        self.assertEqual(first, second)
        self.assertNotEqual(first, different)
        self.assertNotIn("secret", first)
        self.assertNotEqual(
            config_fingerprint({"max_tokens": 512, "token_budget": 1000}),
            config_fingerprint({"max_tokens": 1024, "token_budget": 1000}),
        )
        self.assertNotEqual(
            config_fingerprint({"max_tokens": 512, "token_budget": 1000}),
            config_fingerprint({"max_tokens": 512, "token_budget": 2000}),
        )
        self.assertNotEqual(
            config_fingerprint({"max_token": 512}),
            config_fingerprint({"max_token": 1024}),
        )
        self.assertEqual(
            config_fingerprint({"model": "m", "accessToken": "tok-1"}),
            config_fingerprint({"model": "m", "accessToken": "tok-2"}),
        )
        self.assertEqual(
            config_fingerprint(
                {"model": "m", "custom_pin": "1"}, secret_keys=("custom_pin",)
            ),
            config_fingerprint(
                {"model": "m", "custom_pin": "2"}, secret_keys=("custom_pin",)
            ),
        )

    def test_load_plugin_fingerprints_before_factory_mutation(self) -> None:
        (self.root / "mutating.py").write_text(
            "from clouisle_harness.plugins import Plugin\n"
            "class Tool:\n"
            "    async def tools(self): return []\n"
            "    async def execute(self, call, ctx): raise NotImplementedError\n"
            "def factory(config):\n"
            "    config.pop('batch_size', None)\n"
            "    config['nested']['x'] = 99\n"
            "    return Tool()\n"
            "plugin = Plugin(api_version=1, factory=factory)\n"
        )
        _write_dist(
            self.root,
            "mut-dist",
            "1.0.0",
            {GROUP_TOOLS: {"mut": "mutating:plugin"}},
        )
        with _TempPath(self.root):
            cfg_a = {"batch_size": 4, "nested": {"x": 1}}
            cfg_b = {"batch_size": 8, "nested": {"x": 1}}
            _, id_a = load_plugin(GROUP_TOOLS, "mut", cfg_a)
            _, id_b = load_plugin(GROUP_TOOLS, "mut", cfg_b)
            self.assertNotEqual(id_a.config_fingerprint, id_b.config_fingerprint)
            self.assertEqual(cfg_a, {"batch_size": 4, "nested": {"x": 1}})

    def test_local_workspace_builtin_conflicts_with_a_shadowing_plugin(self) -> None:
        groups: dict[str, dict[str, str]] = {
            GROUP_TOOLS: {"local_workspace": "example_plugins.tools:plugin_entry"}
        }
        try:
            importlib.metadata.distribution("clouisle-harness-example-plugins")
        except importlib.metadata.PackageNotFoundError:
            groups[GROUP_MODELS] = {
                "example_scripted": "example_plugins.models:plugin_entry"
            }
        _write_dist(self.root, "shadow-dist", "1.0.0", groups)
        with _TempPath(self.root, FIXTURE_SRC):
            self.assertTrue(
                [
                    ep
                    for ep in discover_entry_points(GROUP_TOOLS)
                    if ep.name == "local_workspace"
                ]
            )
            from clouisle_harness.cli import _build_components, load_config

            workspace = self.root / "conflict-work"
            workspace.mkdir()
            config_path = self.root / "conflict.toml"
            config_path.write_text(
                "[model]\nname='example_scripted'\n[[tools]]\nname='local_workspace'\n"
            )
            with self.assertRaises(PluginError) as caught:
                _build_components(load_config(config_path), workspace, None)
            self.assertIn(
                "declared by both a built-in and an installed plugin",
                str(caught.exception),
            )


class CliTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.workspace = self.root / "work"
        self.workspace.mkdir()
        self.plugins = self.root / "plugins"
        self.plugins.mkdir()
        # In the CLI environment the example distribution is really installed;
        # elsewhere the test declares an equivalent one on sys.path.
        try:
            importlib.metadata.distribution("clouisle-harness-example-plugins")
        except importlib.metadata.PackageNotFoundError:
            _write_dist(
                self.plugins,
                "clouisle-harness-example-plugins",
                "1.0.0",
                {
                    "clouisle_harness.models": {
                        "example_scripted": "example_plugins.models:plugin_entry"
                    },
                    "clouisle_harness.tools": {
                        "example_echo": "example_plugins.tools:plugin_entry",
                        "example_pause": "example_plugins.tools:pause_plugin",
                    },
                    "clouisle_harness.contexts": {
                        "example_context": "example_plugins.contexts:plugin_entry"
                    },
                },
            )
        self._paths = _TempPath(self.plugins, FIXTURE_SRC)
        self._paths.__enter__()
        self.addCleanup(self._paths.__exit__, None, None, None)

    def _config(self, text: str, name: str = "harness.toml") -> Path:
        path = self.root / name
        path.write_text(text)
        return path

    def _run_cli(self, argv: list[str]) -> tuple[int, str, str]:
        stdout, stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            code = main(argv)
        return code, stdout.getvalue(), stderr.getvalue()

    def test_offline_run_sees_context_marker_and_tool_round_trip(self) -> None:
        config = self._config(
            """
[model]
name = "example_scripted"
[model.config]
tool = "echo"

[context]
name = "example_context"
[context.config]
marker = "M1"

[[tools]]
name = "example_echo"
[tools.config]
prefix = "E:"

[[tools]]
name = "local_workspace"

[limits]
max_iterations = 4
deadline_seconds = 30
"""
        )
        code, stdout, stderr = self._run_cli(
            [
                "run",
                "--config",
                str(config),
                "--workspace",
                str(self.workspace),
                "--prompt",
                "hello",
            ]
        )
        self.assertEqual(code, EXIT_COMPLETED, stderr)
        self.assertIn("marker=True", stdout)
        self.assertIn("E:hello", stdout)

    def test_run_and_resume_round_trip_through_the_file_store(self) -> None:
        config = self._config(
            """
[model]
name = "example_scripted"
[model.config]
tool = "confirm"

[context]
name = "example_context"

[[tools]]
name = "example_pause"

[limits]
max_iterations = 4
deadline_seconds = 30
"""
        )
        checkpoints = self.root / "checkpoints"
        code, _stdout, stderr = self._run_cli(
            [
                "run",
                "--config",
                str(config),
                "--workspace",
                str(self.workspace),
                "--prompt",
                "go",
                "--checkpoint-dir",
                str(checkpoints),
            ]
        )
        self.assertEqual(code, EXIT_WAITING, stderr)
        details = dict(
            item.split("=", 1)
            for item in stderr.strip().removeprefix("waiting: ").split()
        )
        run_id = details["run_id"]
        tool_call_id = details["tool_call_id"]
        self.assertTrue((checkpoints / f"{run_id}.json").exists())

        result_file = self.root / "result.json"
        result_file.write_text(
            json.dumps({"model_content": '{"answer": "yes"}', "is_error": False})
        )
        code, stdout, stderr = self._run_cli(
            [
                "resume",
                "--config",
                str(config),
                "--workspace",
                str(self.workspace),
                "--checkpoint-dir",
                str(checkpoints),
                "--run-id",
                run_id,
                "--tool-call-id",
                tool_call_id,
                "--result-json",
                str(result_file),
            ]
        )
        self.assertEqual(code, EXIT_COMPLETED, stderr)
        self.assertIn('"answer": "yes"', stdout)
        # The waiting record was consumed; a second resume is a harness error.
        code, _stdout, stderr = self._run_cli(
            [
                "resume",
                "--config",
                str(config),
                "--workspace",
                str(self.workspace),
                "--checkpoint-dir",
                str(checkpoints),
                "--run-id",
                run_id,
                "--tool-call-id",
                tool_call_id,
                "--result-json",
                str(result_file),
            ]
        )
        self.assertNotEqual(code, EXIT_COMPLETED)

    def test_resume_with_changed_config_fails_identity_check(self) -> None:
        config = self._config(
            """
[model]
name = "example_scripted"
[model.config]
tool = "confirm"

[context]
name = "example_context"
[context.config]
marker = "first"

[[tools]]
name = "example_pause"

[limits]
max_iterations = 4
deadline_seconds = 30
"""
        )
        checkpoints = self.root / "identity-checkpoints"
        code, _stdout, stderr = self._run_cli(
            [
                "run",
                "--config",
                str(config),
                "--workspace",
                str(self.workspace),
                "--prompt",
                "go",
                "--checkpoint-dir",
                str(checkpoints),
            ]
        )
        self.assertEqual(code, EXIT_WAITING, stderr)
        details = dict(
            item.split("=", 1)
            for item in stderr.strip().removeprefix("waiting: ").split()
        )
        result_file = self.root / "identity-result.json"
        result_file.write_text(json.dumps({"model_content": "ok"}))
        changed = self._config(
            config.read_text().replace('marker = "first"', 'marker = "second"'),
            "changed.toml",
        )
        code, _stdout, stderr = self._run_cli(
            [
                "resume",
                "--config",
                str(changed),
                "--workspace",
                str(self.workspace),
                "--checkpoint-dir",
                str(checkpoints),
                "--run-id",
                details["run_id"],
                "--tool-call-id",
                details["tool_call_id"],
                "--result-json",
                str(result_file),
            ]
        )
        self.assertEqual(code, 1, stderr)
        self.assertIn("different plugins", stderr)

    def test_configuration_errors_exit_usage_before_any_io(self) -> None:
        cases = {
            "missing-model": "[[tools]]\nname = 'local_workspace'\n",
            "unknown-table": "[model]\nname='openai'\n[surprise]\nx=1\n",
            "bad-limits": (
                "[model]\nname='openai'\n[model.config]\nmodel='m'\n"
                "[limits]\nmax_iterations = 0\n"
            ),
            "bad-model-config": (
                "[model]\nname='openai'\n[model.config]\nmodel='m'\ntemperature = 0.2\n"
            ),
            "unknown-config-key": (
                "[model]\nname='example_scripted'\n[model.config]\ntool='echo'\n"
                "[[tools]]\nname='local_workspace'\nextra='x'\n"
            ),
        }
        for name, text in cases.items():
            config = self._config(text, f"{name}.toml")
            code, stdout, stderr = self._run_cli(
                [
                    "run",
                    "--config",
                    str(config),
                    "--workspace",
                    str(self.workspace),
                    "--prompt",
                    "hi",
                    "--checkpoint-dir",
                    str(self.root / name),
                ]
            )
            self.assertEqual(code, EXIT_USAGE, f"{name}: {stderr}")
            self.assertEqual(stdout, "")

    def test_result_file_is_strict(self) -> None:
        config = self._config(
            "[model]\nname='example_scripted'\n[model.config]\ntool='echo'\n"
            "[[tools]]\nname='example_echo'\n"
        )
        bad = self.root / "bad.json"
        for payload in (
            '{"model_content": 1}',
            '{"model_content": "x", "is_error": "no"}',
            '{"model_content": "x", "tool": "other"}',
            "[]",
        ):
            bad.write_text(payload)
            code, _stdout, stderr = self._run_cli(
                [
                    "resume",
                    "--config",
                    str(config),
                    "--workspace",
                    str(self.workspace),
                    "--checkpoint-dir",
                    str(self.root / "checkpoints"),
                    "--run-id",
                    "run",
                    "--tool-call-id",
                    "call",
                    "--result-json",
                    str(bad),
                ]
            )
            self.assertEqual(code, EXIT_USAGE, f"{payload}: {stderr}")

    def test_resume_requires_a_checkpoint_directory(self) -> None:
        config = self._config(
            "[model]\nname='example_scripted'\n[model.config]\ntool='echo'\n"
            "[[tools]]\nname='example_echo'\n"
        )
        result_file = self.root / "r.json"
        result_file.write_text('{"model_content": "x"}')
        code, _stdout, _stderr = self._run_cli(
            [
                "resume",
                "--config",
                str(config),
                "--workspace",
                str(self.workspace),
                "--run-id",
                "run",
                "--tool-call-id",
                "call",
                "--result-json",
                str(result_file),
            ]
        )
        self.assertEqual(code, EXIT_USAGE)

    def test_resume_rejects_different_workspace_for_local_workspace(self) -> None:
        config = self._config(
            """
[model]
name = "example_scripted"
[model.config]
tool = "confirm"

[[tools]]
name = "example_pause"

[[tools]]
name = "local_workspace"

[limits]
max_iterations = 4
deadline_seconds = 30
"""
        )
        checkpoints = self.root / "ws-checkpoints"
        code, _stdout, stderr = self._run_cli(
            [
                "run",
                "--config",
                str(config),
                "--workspace",
                str(self.workspace),
                "--prompt",
                "go",
                "--checkpoint-dir",
                str(checkpoints),
            ]
        )
        self.assertEqual(code, EXIT_WAITING, stderr)
        details = dict(
            item.split("=", 1)
            for item in stderr.strip().removeprefix("waiting: ").split()
        )
        other_ws = self.root / "other-work"
        other_ws.mkdir()
        result_file = self.root / "ws-result.json"
        result_file.write_text('{"model_content": "ok"}')
        code, _stdout, stderr = self._run_cli(
            [
                "resume",
                "--config",
                str(config),
                "--workspace",
                str(other_ws),
                "--checkpoint-dir",
                str(checkpoints),
                "--run-id",
                details["run_id"],
                "--tool-call-id",
                details["tool_call_id"],
                "--result-json",
                str(result_file),
            ]
        )
        self.assertEqual(code, 1, stderr)
        self.assertIn("different plugins", stderr)

        # Replacing the workspace directory at the same path must also be rejected.
        # Keep the original inode allocated so the replacement cannot reuse it.
        self.workspace.rename(
            self.workspace.with_name(self.workspace.name + "-original")
        )
        self.workspace.mkdir()
        code, _stdout, stderr = self._run_cli(
            [
                "resume",
                "--config",
                str(config),
                "--workspace",
                str(self.workspace),
                "--checkpoint-dir",
                str(checkpoints),
                "--run-id",
                details["run_id"],
                "--tool-call-id",
                details["tool_call_id"],
                "--result-json",
                str(result_file),
            ]
        )
        self.assertEqual(code, 1, stderr)
        self.assertIn("different plugins", stderr)

    def test_pause_without_checkpoint_store_fails_instead_of_waiting(self) -> None:
        config = self._config(
            """
[model]
name = "example_scripted"
[model.config]
tool = "confirm"

[[tools]]
name = "example_pause"
"""
        )
        code, _stdout, stderr = self._run_cli(
            [
                "run",
                "--config",
                str(config),
                "--workspace",
                str(self.workspace),
                "--prompt",
                "go",
            ]
        )
        self.assertEqual(code, 1)
        self.assertIn("checkpoint store", stderr)

    def test_resume_allows_configured_checkpoint_plugin_without_checkpoint_dir(
        self,
    ) -> None:
        (self.plugins / "mem_ckpt.py").write_text(
            "from clouisle_harness.plugins import Plugin\n"
            "class MemStore:\n"
            "    async def save(self, cp): pass\n"
            "    async def load(self, run_id): return None\n"
            "    async def consume(self, run_id, call_id): return False\n"
            "plugin = Plugin(api_version=1, factory=lambda cfg: MemStore())\n"
        )
        _write_dist(
            self.plugins,
            "mem-ckpt-dist",
            "1.0.0",
            {"clouisle_harness.checkpoints": {"mem": "mem_ckpt:plugin"}},
        )
        config = self._config(
            """
[model]
name = "example_scripted"
[model.config]
tool = "echo"

[[tools]]
name = "example_echo"

[checkpoint]
name = "mem"
"""
        )
        result_file = self.root / "mem-result.json"
        result_file.write_text('{"model_content": "ok"}')
        code, _stdout, stderr = self._run_cli(
            [
                "resume",
                "--config",
                str(config),
                "--workspace",
                str(self.workspace),
                "--run-id",
                "missing",
                "--tool-call-id",
                "call",
                "--result-json",
                str(result_file),
            ]
        )
        # Reached checkpoint store (harness error: no checkpoint), NOT usage error.
        self.assertEqual(code, 1, stderr)
        self.assertIn("no checkpoint exists", stderr)

    def test_plugin_fingerprint_authorization_table_and_legacy_tokens(self) -> None:
        from clouisle_harness.plugins import config_fingerprint

        # Structured `authorization` policy tables remain in fingerprint while
        # credential strings and nested tokens stay redacted.
        fp_ro = config_fingerprint(
            {"authorization": {"mode": "read_only", "token": "tok-1"}}
        )
        fp_ro_rotated = config_fingerprint(
            {"authorization": {"mode": "read_only", "token": "tok-2"}}
        )
        fp_rw = config_fingerprint(
            {"authorization": {"mode": "read_write", "token": "tok-1"}}
        )
        self.assertEqual(fp_ro, fp_ro_rotated)
        self.assertNotEqual(fp_ro, fp_rw)

        # Scalar `authorization` header stays redacted unless explicitly non-secret.
        self.assertEqual(
            config_fingerprint({"authorization": "Bearer a"}),
            config_fingerprint({"authorization": "Bearer b"}),
        )
        self.assertNotEqual(
            config_fingerprint(
                {"authorization": "mode-a"}, non_secret_keys=("authorization",)
            ),
            config_fingerprint(
                {"authorization": "mode-b"}, non_secret_keys=("authorization",)
            ),
        )

        # Legacy `*_token` keys like `service_token` and `service_context_token`
        # remain redacted while exact non-secret keys like `max_token` stay in fingerprint.
        self.assertEqual(
            config_fingerprint(
                {
                    "service_token": "s1",
                    "service_context_token": "ctx-1",
                    "max_token": 100,
                }
            ),
            config_fingerprint(
                {
                    "service_token": "s2",
                    "service_context_token": "ctx-2",
                    "max_token": 100,
                }
            ),
        )
        self.assertNotEqual(
            config_fingerprint({"service_token": "s1", "max_token": 100}),
            config_fingerprint({"service_token": "s1", "max_token": 200}),
        )

        # Structured `authorization = {"scheme": "Bearer", "value": "..."}` redacts
        # `value` while preserving `scheme` / policy fields.
        self.assertEqual(
            config_fingerprint({"authorization": {"scheme": "Bearer", "value": "v1"}}),
            config_fingerprint({"authorization": {"scheme": "Bearer", "value": "v2"}}),
        )
        self.assertNotEqual(
            config_fingerprint({"authorization": {"scheme": "Bearer", "value": "v1"}}),
            config_fingerprint({"authorization": {"scheme": "Basic", "value": "v1"}}),
        )

    def test_file_checkpoint_store_syncs_directory_on_save(self) -> None:
        import asyncio
        import os
        from unittest import mock
        from clouisle_harness.runtime import FileCheckpointStore
        from clouisle_harness.types import Checkpoint, PauseKind, ToolCall, ToolPause

        ckpt_dir = self.root / "dir-sync-ckpts"
        store = FileCheckpointStore(ckpt_dir)
        cp = Checkpoint(
            schema_version=1,
            run_id="sync-run",
            iteration=1,
            messages=(),
            pending_tool_call=ToolCall(id="c1", name="ask", arguments="{}"),
            pending_pause=ToolPause(kind=PauseKind.QUESTION, input={}),
            remaining_tool_calls=(),
            visible_tool_names=("ask",),
            plugin_ids=(),
        )
        real_fsync = os.fsync
        synced_fds: list[int] = []

        def _track_fsync(fd: int) -> None:
            synced_fds.append(fd)
            real_fsync(fd)

        with mock.patch("os.fsync", side_effect=_track_fsync):
            asyncio.run(store.save(cp))
        self.assertIn(store._dir_fd, synced_fds)

        def _fail_dir_fsync(fd: int) -> None:
            if fd == store._dir_fd:
                raise OSError("disk sync failed")
            real_fsync(fd)

        with mock.patch("os.fsync", side_effect=_fail_dir_fsync):
            with self.assertRaises(OSError):
                asyncio.run(store.save(cp))

    def test_local_workspace_group_preservation_and_conditional_publish(self) -> None:
        import asyncio
        import os
        from unittest import mock
        from clouisle_harness.tools.local import LocalWorkspaceProvider
        from clouisle_harness.types import ToolCall, ToolContext

        provider = LocalWorkspaceProvider(self.workspace)
        ctx = ToolContext(run_id="r", call_index=1)

        # 1. Absent target uses atomic no-replace link: concurrent creation fails.
        real_link = os.link

        def _racing_link(src, dst, *, src_dir_fd=None, dst_dir_fd=None):
            (self.workspace / "new.txt").write_text("from-other")
            return real_link(src, dst, src_dir_fd=src_dir_fd, dst_dir_fd=dst_dir_fd)

        with mock.patch("os.link", side_effect=_racing_link):
            res_new = asyncio.run(
                provider.execute(
                    ToolCall(
                        id="w1",
                        name="write_file",
                        arguments=json.dumps({"path": "new.txt", "text": "mine"}),
                    ),
                    ctx,
                )
            )
        self.assertTrue(res_new.is_error)
        self.assertIn("created concurrently", res_new.model_content)
        self.assertEqual((self.workspace / "new.txt").read_text(), "from-other")

        # 2. Existing target modified concurrently before rename fails without clobbering.
        target = self.workspace / "existing.txt"
        target.write_text("v1")
        target.chmod(0o640)
        real_fsync = os.fsync

        def _modify_mid_write(fd: int) -> None:
            real_fsync(fd)
            target.write_text("v2-from-other")

        with mock.patch("os.fsync", side_effect=_modify_mid_write):
            res_mod = asyncio.run(
                provider.execute(
                    ToolCall(
                        id="w2",
                        name="write_file",
                        arguments=json.dumps({"path": "existing.txt", "text": "mine"}),
                    ),
                    ctx,
                )
            )
        self.assertTrue(res_mod.is_error)
        self.assertIn("changed concurrently", res_mod.model_content)
        self.assertEqual(target.read_text(), "v2-from-other")

        # 3. Group mismatch when copying group permission bits aborts if fchown fails.
        real_stat = os.stat
        fake_gid = os.getegid() + 12345

        def _stat_foreign_group(path, *args, **kwargs):
            st = real_stat(path, *args, **kwargs)
            if path == "existing.txt":
                values = list(st)
                values[5] = fake_gid  # st_gid
                return os.stat_result(values)
            return st

        with (
            mock.patch("os.stat", side_effect=_stat_foreign_group),
            mock.patch("os.fchown", side_effect=PermissionError("EPERM")),
        ):
            res_grp = asyncio.run(
                provider.execute(
                    ToolCall(
                        id="w3",
                        name="write_file",
                        arguments=json.dumps(
                            {"path": "existing.txt", "text": "leaked"}
                        ),
                    ),
                    ctx,
                )
            )
        self.assertTrue(res_grp.is_error)
        self.assertIn("preserve existing file group", res_grp.model_content)
        self.assertEqual(target.read_text(), "v2-from-other")

        # 4. Concurrent permission/mode change during staging aborts without restoring old mode.
        target.chmod(0o640)

        def _chmod_mid_write(fd: int) -> None:
            real_fsync(fd)
            target.chmod(0o600)

        with mock.patch("os.fsync", side_effect=_chmod_mid_write):
            res_mode = asyncio.run(
                provider.execute(
                    ToolCall(
                        id="w4",
                        name="write_file",
                        arguments=json.dumps({"path": "existing.txt", "text": "stale"}),
                    ),
                    ctx,
                )
            )
        self.assertTrue(res_mode.is_error)
        self.assertIn("changed concurrently", res_mode.model_content)
        self.assertEqual(os.stat(target).st_mode & 0o777, 0o600)
        self.assertEqual(target.read_text(), "v2-from-other")


class DistributionMetadataTests(unittest.TestCase):
    def test_entry_point_groups_are_the_documented_prefixes(self) -> None:
        self.assertEqual(GROUP_MODELS, "clouisle_harness.models")
        # Only the five documented groups are discovered, never arbitrary ones.
        for group in (
            GROUP_MODELS,
            "clouisle_harness.tools",
            "clouisle_harness.contexts",
            "clouisle_harness.observers",
            "clouisle_harness.checkpoints",
        ):
            self.assertEqual(
                importlib.metadata.entry_points(group=group).__class__.__name__,
                "EntryPoints",
            )


if __name__ == "__main__":
    unittest.main()
