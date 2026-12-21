"""Offline verification for the pinned Terminal-Bench subset adapters."""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

import httpx2

sys_path_root = Path(__file__).resolve().parents[1]
if str(sys_path_root) not in sys.path:
    sys.path.insert(0, str(sys_path_root))

from tb2.bridge import TrialBridge, _BearerAuth, build_app
from tb2.common import Selection, task_checksum
from tb2.prepare import prepare
from tb2.report import build_report
from tb2.workspace import (
    MAX_FILE_BYTES,
    ShellRemoteOps,
    ToolError,
    TrialWorkspaceProvider,
    validate_relative,
)

SAMPLE_TASK_TOML = """[environment]
build_timeout_sec = 600.0
docker_image = "example/image"

[verifier]
timeout_sec = 120.0
"""


class InMemoryOps:
    def __init__(self) -> None:
        self.files: dict[str, bytes] = {}
        self.calls: list[tuple[str, str]] = []

    async def list(self, relative: str, *, timeout: int) -> str:
        self.calls.append(("list", relative))
        lines = []
        for path, data in sorted(self.files.items()):
            if "/" in path:
                continue
            lines.append(f"f\t{len(data)}\t{path}")
        return "\n".join(lines)

    async def read(self, relative: str, *, max_bytes: int, timeout: int) -> bytes:
        self.calls.append(("read", relative))
        if relative not in self.files:
            raise ToolError("not a regular file")
        data = self.files[relative]
        if len(data) > max_bytes:
            raise ToolError("above the limit")
        return data

    async def write(self, relative: str, data: bytes, *, timeout: int) -> None:
        self.calls.append(("write", relative))
        self.files[relative] = data

    async def run(self, command: str, *, timeout: int) -> object:
        self.calls.append(("run", command))
        return SimpleNamespace(stdout="ran", stderr="", return_code=0)


class RecordedEnvironment:
    """Fake BaseEnvironment capturing exec/upload calls."""

    def __init__(self) -> None:
        self.commands: list[str] = []
        self.uploads: list[tuple[str, str]] = []

    async def exec(self, command, cwd=None, env=None, timeout_sec=None, user=None):
        self.commands.append(command)
        return SimpleNamespace(stdout="", stderr="", return_code=0)

    async def upload_file(self, source_path, target_path):
        self.uploads.append((str(source_path), target_path))


class WorkspaceTests(unittest.IsolatedAsyncioTestCase):
    def _provider(self) -> tuple[TrialWorkspaceProvider, InMemoryOps]:
        ops = InMemoryOps()
        provider = TrialWorkspaceProvider(object(), ops=ops)
        return provider, ops

    async def test_run_command_is_opt_in_and_reports_output(self) -> None:
        provider, ops = self._provider()
        tools = await provider.tools()
        self.assertEqual(
            [tool.name for tool in tools],
            ["list_files", "read_file", "write_file"],
        )
        enabled = TrialWorkspaceProvider(object(), ops=ops, enable_command=True)
        self.assertIn("run_command", [tool.name for tool in await enabled.tools()])
        from clouisle_harness.types import ToolCall, ToolContext

        result = await enabled.execute(
            ToolCall(
                id="c",
                name="run_command",
                arguments=json.dumps({"command": "python x.py"}),
            ),
            ToolContext(run_id="r", call_index=1),
        )
        self.assertFalse(result.is_error)
        self.assertEqual(
            json.loads(result.model_content),
            {"exit_code": 0, "stdout": "ran", "stderr": ""},
        )
        self.assertEqual(ops.calls[-1], ("run", "python x.py"))

    async def test_roundtrip_and_path_validation(self) -> None:
        provider, ops = self._provider()
        from clouisle_harness.types import ToolCall, ToolContext

        context = ToolContext(run_id="r", call_index=1)
        write = await provider.execute(
            ToolCall(
                id="w",
                name="write_file",
                arguments=json.dumps({"path": "dir/a.txt", "text": "hello"}),
            ),
            context,
        )
        self.assertFalse(write.is_error)
        self.assertEqual(ops.files["dir/a.txt"], b"hello")
        read = await provider.execute(
            ToolCall(
                id="r", name="read_file", arguments=json.dumps({"path": "dir/a.txt"})
            ),
            context,
        )
        self.assertEqual(read.model_content, "hello")
        for bad in ("/etc/passwd", "../outside", "a/../../b", "-rf", "a b"):
            result = await provider.execute(
                ToolCall(id="x", name="read_file", arguments=json.dumps({"path": bad})),
                context,
            )
            self.assertTrue(result.is_error, bad)
        for bad in (".", "", "./"):
            with self.assertRaises(ToolError):
                validate_relative(bad)

    async def test_write_cap_is_checked_before_any_remote_write(self) -> None:
        provider, ops = self._provider()
        from clouisle_harness.types import ToolCall, ToolContext

        result = await provider.execute(
            ToolCall(
                id="w",
                name="write_file",
                arguments=json.dumps(
                    {"path": "big.txt", "text": "x" * (MAX_FILE_BYTES + 1)}
                ),
            ),
            ToolContext(run_id="r", call_index=1),
        )
        self.assertTrue(result.is_error)
        self.assertEqual([call for call in ops.calls if call[0] == "write"], [])

    async def test_calls_are_serialized(self) -> None:
        provider, _ops = self._provider()
        from clouisle_harness.types import ToolCall, ToolContext

        active = 0
        overlaps = 0

        async def slow_execute(call, _context):
            nonlocal active, overlaps
            active += 1
            if active > 1:
                overlaps += 1
            await asyncio.sleep(0.01)
            active -= 1
            from clouisle_harness.types import ToolResult

            return ToolResult(model_content="ok")

        provider.provider_execute = slow_execute  # not used by provider
        provider.ops = InMemoryOps()
        # Patch at the ops layer where the serialized section spends its time.
        original = provider.ops.write

        async def slow_write(relative, data, *, timeout):
            nonlocal active, overlaps
            active += 1
            if active > 1:
                overlaps += 1
            await asyncio.sleep(0.01)
            await original(relative, data, timeout=timeout)
            active -= 1

        provider.ops.write = slow_write  # type: ignore[method-assign]
        call = ToolCall(
            id="w",
            name="write_file",
            arguments=json.dumps({"path": "x.txt", "text": "1"}),
        )
        await asyncio.gather(
            *[
                provider.execute(call, ToolContext(run_id="r", call_index=i))
                for i in range(3)
            ]
        )
        self.assertEqual(overlaps, 0)

    async def test_deadline_already_passed_returns_error(self) -> None:
        provider, _ops = self._provider()
        from clouisle_harness.types import ToolCall, ToolContext

        result = await provider.execute(
            ToolCall(id="r", name="read_file", arguments='{"path": "a"}'),
            ToolContext(run_id="r", call_index=1, deadline_at=0.0),
        )
        self.assertTrue(result.is_error)
        self.assertIn("deadline", result.model_content)

    async def test_shell_ops_never_puts_model_text_in_a_command(self) -> None:
        environment = RecordedEnvironment()
        ops = ShellRemoteOps(environment)
        payload = b"$(touch /tmp/pwned) && echo hello"
        await ops.write("nested/file.txt", payload, timeout=30)
        joined = "\n".join(environment.commands)
        self.assertNotIn("touch /tmp/pwned", joined)
        self.assertTrue(environment.uploads)
        remote_targets = [target for _source, target in environment.uploads]
        self.assertTrue(
            all(target.startswith("/tmp/tb2-") for target in remote_targets)
        )
        # The write command only references the validated path and upload file.
        self.assertIn("nested/file.txt", joined)
        self.assertIn("-L", joined)

    async def test_clip_enforces_utf8_byte_limit_and_valid_boundaries(self) -> None:
        from tb2.workspace import MAX_COMMAND_OUTPUT, _clip

        text = "界" * 100_000  # 300,000 UTF-8 bytes
        clipped = _clip(text, half=True)
        self.assertLessEqual(len(clipped.encode("utf-8")), MAX_COMMAND_OUTPUT // 2)
        self.assertIn("[output truncated by harness]", clipped)
        # Valid UTF-8 round-trip.
        clipped.encode("utf-8").decode("utf-8")

    async def test_shell_read_preserves_invalid_utf8_bytes(self) -> None:
        import base64

        class BinaryEnv:
            async def exec(
                self, command, cwd=None, env=None, timeout_sec=None, user=None
            ):
                return SimpleNamespace(
                    stdout=base64.b64encode(b"\xff\xfe\x00").decode("ascii"),
                    stderr="",
                    return_code=0,
                )

        provider = TrialWorkspaceProvider(BinaryEnv())
        from clouisle_harness.types import ToolCall, ToolContext

        res = await provider.execute(
            ToolCall(id="r", name="read_file", arguments='{"path": "bin.dat"}'),
            ToolContext(run_id="r", call_index=1),
        )
        self.assertTrue(res.is_error)
        self.assertIn("not valid UTF-8", res.model_content)

    async def test_shell_run_bounds_output_and_kills_timed_out_commands(self) -> None:
        class LocalSubprocessEnv:
            def __init__(self, root: Path) -> None:
                self.root = root

            async def exec(
                self, command, cwd=None, env=None, timeout_sec=None, user=None
            ):
                proc = await asyncio.create_subprocess_shell(
                    command,
                    cwd=str(self.root),
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                )
                stdout, stderr = await asyncio.wait_for(
                    proc.communicate(), timeout=timeout_sec
                )
                return SimpleNamespace(
                    stdout=stdout.decode("utf-8", errors="replace"),
                    stderr=stderr.decode("utf-8", errors="replace"),
                    return_code=proc.returncode,
                )

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            ops = ShellRemoteOps(LocalSubprocessEnv(root), root=str(root))
            provider = TrialWorkspaceProvider(object(), ops=ops, enable_command=True)
            from clouisle_harness.types import ToolCall, ToolContext

            # Preserves non-zero exit code and stderr under the limit.
            err_res = await provider.execute(
                ToolCall(
                    id="c1",
                    name="run_command",
                    arguments=json.dumps({"command": "echo oops >&2; exit 7"}),
                ),
                ToolContext(run_id="r", call_index=1),
            )
            parsed = json.loads(err_res.model_content)
            self.assertEqual(parsed["exit_code"], 7)
            self.assertEqual(parsed["stderr"].strip(), "oops")

            # Finite command exceeding 128 KiB finishes cleanly, writes its
            # output file, and bounds captured stdout.
            big = await provider.execute(
                ToolCall(
                    id="c2",
                    name="run_command",
                    arguments=json.dumps(
                        {
                            "command": (
                                "python3 -c \"import sys; sys.stdout.write('x' * 300000); "
                                "sys.stdout.flush(); open('saved.txt', 'w').write('ok')\""
                            )
                        }
                    ),
                ),
                ToolContext(run_id="r", call_index=2),
            )
            big_parsed = json.loads(big.model_content)
            self.assertEqual(big_parsed["exit_code"], 0)
            self.assertIn("[output truncated by harness]", big_parsed["stdout"])
            self.assertEqual((root / "saved.txt").read_text(), "ok")

            # Command exiting 124 or 137 preserves its exit code and output.
            for code_num in (124, 137):
                normal_code = await provider.execute(
                    ToolCall(
                        id=f"rc-{code_num}",
                        name="run_command",
                        arguments=json.dumps(
                            {"command": f"echo diag-{code_num}; exit {code_num}"}
                        ),
                    ),
                    ToolContext(run_id="r", call_index=3),
                )
                self.assertFalse(normal_code.is_error)
                rc_parsed = json.loads(normal_code.model_content)
                self.assertEqual(rc_parsed["exit_code"], code_num)
                self.assertEqual(rc_parsed["stdout"].strip(), f"diag-{code_num}")

            # Timed-out command cannot write late files after return, even under
            # the no-`timeout` fallback with a SIGTERM-ignoring background child.
            late_file = root / "late.txt"
            child_pid_file = root / "child.pid"
            held_pid_file = root / "held.pid"
            no_timeout_bin = root / "no_timeout_bin"
            no_timeout_bin.mkdir()
            import shutil

            for tool_name in (
                "sh",
                "mktemp",
                "mkfifo",
                "head",
                "cat",
                "rm",
                "sleep",
                "kill",
                "printf",
            ):
                resolved = shutil.which(tool_name)
                if resolved:
                    (no_timeout_bin / tool_name).symlink_to(resolved)

            class _FallbackEnv(LocalSubprocessEnv):
                async def exec(
                    self, command, cwd=None, env=None, timeout_sec=None, user=None
                ):
                    clean_env = dict(os.environ)
                    clean_env["PATH"] = str(no_timeout_bin)
                    proc = await asyncio.create_subprocess_shell(
                        command,
                        cwd=str(self.root),
                        stdout=asyncio.subprocess.PIPE,
                        stderr=asyncio.subprocess.PIPE,
                        env=clean_env,
                    )
                    stdout, stderr = await asyncio.wait_for(
                        proc.communicate(), timeout=timeout_sec
                    )
                    return SimpleNamespace(
                        stdout=stdout.decode("utf-8", errors="replace"),
                        stderr=stderr.decode("utf-8", errors="replace"),
                        return_code=proc.returncode,
                    )

            async def _assert_pid_exited(pid_path: Path) -> None:
                self.assertTrue(pid_path.exists())
                pid = int(pid_path.read_text().strip())
                for _ in range(20):
                    try:
                        os.kill(pid, 0)
                    except ProcessLookupError:
                        return
                    except PermissionError:
                        return
                    await asyncio.sleep(0.05)
                self.fail(f"descendant pid {pid} still alive after timeout return")

            # Normal path (with system PATH / `timeout` if present) also kills
            # SIGTERM-ignoring redirected descendants before returning.
            normal_late = root / "normal_late.txt"
            normal_pid = root / "normal_child.pid"
            normal_timed = await provider.execute(
                ToolCall(
                    id="c3-normal",
                    name="run_command",
                    arguments=json.dumps(
                        {
                            "command": (
                                f"(trap '' TERM; /bin/sleep 4; printf late > {normal_late}) "
                                f">/dev/null 2>&1 & echo $! > {normal_pid}; wait"
                            )
                        }
                    ),
                ),
                ToolContext(
                    run_id="r",
                    call_index=4,
                    deadline_at=__import__("time").time() + 1.0,
                ),
            )
            self.assertTrue(normal_timed.is_error)
            await _assert_pid_exited(normal_pid)
            self.assertFalse(normal_late.exists())

            fb_ops = ShellRemoteOps(_FallbackEnv(root), root=str(root))
            fb_provider = TrialWorkspaceProvider(
                object(), ops=fb_ops, enable_command=True
            )
            timed = await fb_provider.execute(
                ToolCall(
                    id="c3",
                    name="run_command",
                    arguments=json.dumps(
                        {
                            "command": (
                                f"(trap '' TERM; /bin/sleep 4; printf late > {late_file}) "
                                f">/dev/null 2>&1 & echo $! > {child_pid_file}; wait"
                            )
                        }
                    ),
                ),
                ToolContext(
                    run_id="r",
                    call_index=4,
                    deadline_at=__import__("time").time() + 1.0,
                ),
            )
            self.assertTrue(timed.is_error)
            await _assert_pid_exited(child_pid_file)
            await asyncio.sleep(1.5)
            self.assertFalse(late_file.exists())

            # Fallback watchdog stays active while a child holds stdout open,
            # and terminates that descendant before returning (child sleeps well
            # past the outer timeout so it cannot exit naturally).
            try:
                held_open = await fb_provider.execute(
                    ToolCall(
                        id="c4",
                        name="run_command",
                        arguments=json.dumps(
                            {
                                "command": (
                                    f"/bin/sleep 30 & echo $! > {held_pid_file}; exit 0"
                                )
                            }
                        ),
                    ),
                    ToolContext(
                        run_id="r",
                        call_index=5,
                        deadline_at=__import__("time").time() + 1.0,
                    ),
                )
                self.assertTrue(held_open.is_error)
                await _assert_pid_exited(held_pid_file)
            finally:
                if held_pid_file.exists():
                    try:
                        os.kill(int(held_pid_file.read_text().strip()), 9)
                    except (ProcessLookupError, ValueError, OSError):
                        pass


class _GitRepo:
    def __init__(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.repo = self.root / "source"
        self.repo.mkdir()
        (self.repo / ".gitignore").write_text("")
        for task in ("alpha", "beta", "gamma"):
            directory = self.repo / task
            (directory / "tests").mkdir(parents=True)
            (directory / "instruction.md").write_text(f"do {task}\n")
            (directory / "task.toml").write_text(SAMPLE_TASK_TOML)
            (directory / "tests" / "test.sh").write_text("#!/bin/sh\nexit 0\n")
        self._git("init")
        self._git("config", "user.email", "bench@example.test")
        self._git("config", "user.name", "bench")
        self._git("add", ".")
        self._git("commit", "-m", "tasks")
        self.revision = self._git("rev-parse", "HEAD").strip()

    def _git(self, *args: str) -> str:
        return subprocess.run(
            ["git", "-C", str(self.repo), *args],
            capture_output=True,
            text=True,
            check=True,
        ).stdout

    def cleanup(self) -> None:
        self.tmp.cleanup()


class PrepareTests(unittest.TestCase):
    def setUp(self) -> None:
        self.repo = _GitRepo()
        self.addCleanup(self.repo.cleanup)
        self.selection = Selection(
            source="https://example.test/tb2",
            revision=self.repo.revision,
            tasks=("alpha", "beta", "gamma"),
        )
        self._patch_selection()
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.out = Path(self.tmp.name) / "out"

    def _patch_selection(self):
        import tb2.prepare as prepare_module

        original = prepare_module.load_selection
        prepare_module.load_selection = lambda *a, **k: self.selection
        self.addCleanup(setattr, prepare_module, "load_selection", original)

    def test_standalone_stage_only_changes_network_config(self) -> None:
        prepare(self.repo.repo, self.out, profile="standalone")
        staged = self.out / "alpha"
        original_toml = (self.repo.repo / "alpha" / "task.toml").read_text()
        staged_toml = (staged / "task.toml").read_text()
        self.assertIn('[agent]\nnetwork_mode = "no-network"', staged_toml)
        self.assertEqual(
            staged_toml.replace('[agent]\nnetwork_mode = "no-network"\n', ""),
            original_toml,
        )
        self.assertEqual(
            (staged / "instruction.md").read_text(),
            (self.repo.repo / "alpha" / "instruction.md").read_text(),
        )
        self.assertEqual(
            staged / "tests" / "test.sh" and (staged / "tests" / "test.sh").read_text(),
            "#!/bin/sh\nexit 0\n",
        )
        manifest = json.loads((self.out / "selection.json").read_text())
        self.assertEqual(manifest["revision"], self.repo.revision)
        self.assertEqual(
            [item["task"] for item in manifest["tasks"]], ["alpha", "beta", "gamma"]
        )
        self.assertEqual(
            manifest["tasks"][0]["staged_checksum"],
            task_checksum(staged),
        )

    def test_control_profile_allowlists_only_its_model_host(self) -> None:
        prepare(self.repo.repo, self.out, profile="codex")
        staged = (self.out / "alpha" / "task.toml").read_text()
        self.assertIn('network_mode = "allowlist"', staged)
        self.assertIn('allowed_hosts = ["api.openai.com"]', staged)
        self.assertNotIn("api.anthropic.com", staged)

    def test_rejects_dirty_task_and_existing_output_and_wrong_revision(self) -> None:
        (self.repo.repo / "alpha" / "extra.txt").write_text("dirty")
        with self.assertRaises(ValueError):
            prepare(self.repo.repo, self.out, profile="standalone")
        (self.repo.repo / "alpha" / "extra.txt").unlink()
        (self.repo.repo / ".gitignore").write_text("*.ignored\n")
        self.repo._git("add", ".gitignore")
        self.repo._git("commit", "-m", "gitignore")
        self.selection = Selection(
            source="x",
            revision=self.repo._git("rev-parse", "HEAD").strip(),
            tasks=self.selection.tasks,
        )
        (self.repo.repo / "alpha" / "secret.ignored").write_text("hidden")
        with self.assertRaises(ValueError):
            prepare(self.repo.repo, self.out, profile="standalone")
        (self.repo.repo / "alpha" / "secret.ignored").unlink()

        # Ignored files must still be rejected when status.showUntrackedFiles=no.
        self.repo._git("config", "status.showUntrackedFiles", "no")
        (self.repo.repo / "alpha" / "hidden.ignored").write_text("hidden")
        with self.assertRaises(ValueError):
            prepare(self.repo.repo, self.out, profile="standalone")
        (self.repo.repo / "alpha" / "hidden.ignored").unlink()
        self.repo._git("config", "--unset", "status.showUntrackedFiles")

        self.out.mkdir()
        with self.assertRaises(FileExistsError):
            prepare(self.repo.repo, self.out, profile="standalone")
        self.out.rmdir()
        self.selection = Selection(
            source="x", revision="0" * 40, tasks=self.selection.tasks
        )
        with self.assertRaises(ValueError):
            prepare(self.repo.repo, self.out, profile="standalone")

    def test_rejects_existing_network_override_and_unknown_task(self) -> None:
        toml = self.repo.repo / "alpha" / "task.toml"
        toml.write_text(toml.read_text() + '\n[agent]\nnetwork_mode = "open"\n')
        self.repo._git("add", ".")
        self.repo._git("commit", "-m", "override")
        self.selection = Selection(
            source="x", revision=self.repo.revision, tasks=self.selection.tasks
        )
        with self.assertRaises(ValueError):
            prepare(self.repo.repo, self.out, profile="standalone")
        self.repo._git("reset", "--hard", "HEAD~1")
        from tb2.prepare import stage_task

        narrowed = Selection(
            source="x",
            revision=self.repo._git("rev-parse", "HEAD").strip(),
            tasks=("beta",),
        )
        with self.assertRaises(ValueError):
            stage_task(
                self.repo.repo,
                Path(self.tmp.name) / "narrow",
                "alpha",
                profile="standalone",
                selection=narrowed,
            )


class BridgeTests(unittest.IsolatedAsyncioTestCase):
    def _bridge(self, ops: InMemoryOps, token: str = "t0") -> TrialBridge:
        provider = TrialWorkspaceProvider(object(), ops=ops)
        return TrialBridge(provider, token=token, nonce="n0", max_call_seconds=0.1)

    async def test_token_is_required_and_revoked_before_the_next_trial(self) -> None:
        bridge = self._bridge(InMemoryOps())
        arguments = {"path": "a.txt", "text": "x"}
        with self.assertRaises(PermissionError):
            await bridge.call_tool(
                "write_file", arguments, authorization="Bearer wrong"
            )
        self.assertTrue(
            await bridge.call_tool("write_file", arguments, authorization="Bearer t0")
        )
        bridge.revoke()
        with self.assertRaises(PermissionError):
            await bridge.call_tool("write_file", arguments, authorization="Bearer t0")
        second = self._bridge(InMemoryOps(), token="t1")
        with self.assertRaises(PermissionError):
            await second.call_tool("write_file", arguments, authorization="Bearer t0")

    async def test_quiesce_waits_for_inflight_and_reports_unknown_on_timeout(
        self,
    ) -> None:
        release = asyncio.Event()
        ops = InMemoryOps()

        async def blocked_write(relative, data, *, timeout):
            await release.wait()
            ops.files[relative] = data

        ops.write = blocked_write  # type: ignore[method-assign]
        bridge = self._bridge(ops, token="t")
        task = asyncio.create_task(
            bridge.call_tool(
                "write_file",
                {"path": "a.txt", "text": "x"},
                authorization="Bearer t",
            )
        )
        await asyncio.sleep(0.01)
        self.assertFalse(await bridge.quiesce(timeout=0.01))
        release.set()
        await task
        self.assertTrue(await bridge.quiesce(timeout=1.0))

    async def test_quiesce_stays_false_while_timed_out_write_is_still_running(
        self,
    ) -> None:
        finish = asyncio.Event()
        ops = InMemoryOps()

        async def uncancellable_write(relative, data, *, timeout):
            try:
                await finish.wait()
            except asyncio.CancelledError:
                await finish.wait()
            ops.files[relative] = data

        ops.write = uncancellable_write  # type: ignore[method-assign]
        bridge = self._bridge(ops, token="t")
        bridge.max_call_seconds = 0.02
        with self.assertRaises(TimeoutError):
            await bridge.call_tool(
                "write_file",
                {"path": "a.txt", "text": "x"},
                authorization="Bearer t",
            )
        self.assertFalse(await bridge.quiesce(timeout=0.02))
        finish.set()
        self.assertTrue(await bridge.quiesce(timeout=1.0))

    async def test_quiesce_waits_for_slow_cancellable_write_after_timeout(
        self,
    ) -> None:
        release = asyncio.Event()
        completed = False
        ops = InMemoryOps()

        async def slow_write(relative, data, *, timeout):
            nonlocal completed
            await release.wait()
            ops.files[relative] = data
            completed = True

        ops.write = slow_write  # type: ignore[method-assign]
        bridge = self._bridge(ops, token="t")
        bridge.max_call_seconds = 0.02
        with self.assertRaises(TimeoutError):
            await bridge.call_tool(
                "write_file",
                {"path": "slow.txt", "text": "x"},
                authorization="Bearer t",
            )
        self.assertFalse(completed)
        self.assertFalse(await bridge.quiesce(timeout=0.02))
        release.set()
        self.assertTrue(await bridge.quiesce(timeout=1.0))
        self.assertTrue(completed)

    async def test_allowed_hosts_accepts_portless_default_port_host(self) -> None:
        from tb2.bridge import _allowed_hosts

        hosts = _allowed_hosts(host="runner.internal", port=80, extra=["alt.internal"])
        self.assertIn("runner.internal:80", hosts)
        self.assertIn("runner.internal", hosts)
        self.assertIn("alt.internal:80", hosts)
        self.assertIn("alt.internal", hosts)

    async def test_build_app_allows_private_host_and_rejects_untrusted_host(
        self,
    ) -> None:
        bridge = self._bridge(InMemoryOps(), token="secret")
        app = build_app(bridge, allowed_hosts=["runner.internal:8765"])
        transport = httpx2.ASGITransport(app=app)
        async with (
            app.app.router.lifespan_context(app.app),
            httpx2.AsyncClient(
                transport=transport, base_url="http://runner.internal:8765"
            ) as client,
        ):
            rejected = await client.post(
                bridge.path,
                headers={
                    "host": "evil.example",
                    "authorization": "Bearer secret",
                    "accept": "application/json, text/event-stream",
                },
                json={"jsonrpc": "2.0", "id": 1, "method": "initialize"},
            )
            self.assertEqual(rejected.status_code, 421)
            allowed = await client.post(
                bridge.path,
                headers={
                    "host": "runner.internal:8765",
                    "authorization": "Bearer secret",
                    "accept": "application/json, text/event-stream",
                },
                json={
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "initialize",
                    "params": {
                        "protocolVersion": "2025-03-26",
                        "capabilities": {},
                        "clientInfo": {"name": "test", "version": "1"},
                    },
                },
            )
            self.assertEqual(allowed.status_code, 200)
            self.assertIn('"result"', allowed.text)

    async def test_asgi_boundary_rejects_requests_without_the_token(self) -> None:
        bridge = self._bridge(InMemoryOps(), token="secret")
        # The MCP app itself needs its lifespan; auth is the middleware's job.
        self.assertTrue(callable(build_app(bridge)))

        async def inner(scope, receive, send):
            await send(
                {
                    "type": "http.response.start",
                    "status": 204,
                    "headers": [(b"content-type", b"text/plain")],
                }
            )
            await send({"type": "http.response.body", "body": b""})

        app = _BearerAuth(inner, bridge)
        transport = httpx2.ASGITransport(app=app)
        async with httpx2.AsyncClient(
            transport=transport, base_url="http://bridge"
        ) as client:
            denied = await client.post(
                bridge.path,
                headers={"accept": "application/json"},
                json={"jsonrpc": "2.0", "id": 1, "method": "initialize"},
            )
            self.assertEqual(denied.status_code, 401)
            allowed = await client.post(
                bridge.path,
                headers={
                    "authorization": "Bearer secret",
                    "accept": "application/json, text/event-stream",
                },
                json={"jsonrpc": "2.0", "id": 1, "method": "initialize"},
            )
            self.assertEqual(allowed.status_code, 204)
            bridge.revoke()
            revoked = await client.post(
                bridge.path,
                headers={"authorization": "Bearer secret"},
                json={"jsonrpc": "2.0", "id": 1, "method": "initialize"},
            )
            self.assertEqual(revoked.status_code, 401)


class ProductTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        for key, value in {
            "CLOUISLE_BENCH_URL": "http://product.test",
            "CLOUISLE_BENCH_AGENT_ID": "agent-1",
            "CLOUISLE_BENCH_API_KEY": "api-key",
            "CLOUISLE_BENCH_BRIDGE_NONCE": "n",
            "CLOUISLE_BENCH_BRIDGE_TOKEN": "t",
            "TB2_AGENT_TIMEOUT_SECONDS": "120",
        }.items():
            os.environ[key] = value

    async def _agent(self):
        from tb2.product import ClouisleAgent

        agent = ClouisleAgent(
            logs_dir=Path(self.tmp.name), agent_timeout_seconds=120, poll_interval=0.01
        )
        await agent.setup(object())
        return agent

    async def test_setup_requires_margin_for_two_request_timeouts_and_drain(
        self,
    ) -> None:
        from clouisle_harness.errors import ConfigurationError
        from tb2.product import ClouisleAgent

        # With default request_timeout=30 and DRAIN_TIMEOUT_SECONDS=10, margin is 85s.
        too_small = ClouisleAgent(
            logs_dir=Path(self.tmp.name), agent_timeout_seconds=85, poll_interval=0.01
        )
        with self.assertRaises(ConfigurationError):
            await too_small.setup(object())

    async def test_late_waiting_stop_failure_respects_cleanup_budget(self) -> None:
        from tb2.product import ClouisleAgent

        stop_timeouts: list[float] = []

        class _FakeClient:
            async def get(self, _url, *, headers, timeout):
                del headers, timeout
                return httpx2.Response(200, json={"data": {"status": "waiting"}})

            async def post(self, _url, *, headers, timeout):
                del headers
                stop_timeouts.append(float(timeout))
                await asyncio.sleep(0.06)
                return httpx2.Response(503, json={})

        agent = ClouisleAgent(
            logs_dir=Path(self.tmp.name),
            agent_timeout_seconds=120,
            poll_interval=0.01,
            request_timeout=0.05,
        )
        agent.agent_id = "agent-1"
        metadata: dict[str, object] = {}
        deadline = __import__("time").monotonic() + 0.01
        await agent._poll(_FakeClient(), {}, "run-budget", deadline, metadata, "t-1")
        # Once the first stop consumes the cleanup budget, no second stop runs.
        self.assertEqual(len(stop_timeouts), 1)
        self.assertLessEqual(stop_timeouts[0], 0.1)

    async def test_waiting_run_is_stopped_once_and_completes(self) -> None:
        calls: list[tuple[str, str]] = []
        statuses = iter(["waiting", "waiting", "completed"])

        def handler(request: httpx2.Request) -> httpx2.Response:
            calls.append((request.method, request.url.path))
            if request.method == "POST" and request.url.path.endswith("/chat/runs"):
                return httpx2.Response(
                    200,
                    json={
                        "data": {
                            "run_id": "run-1",
                            "conversation_id": "conv-1",
                            "stream_url": "/stream",
                        }
                    },
                )
            if request.url.path.endswith("/stop"):
                return httpx2.Response(200, json={"data": {"status": "waiting"}})
            return httpx2.Response(
                200, json={"data": {"status": next(statuses, "completed")}}
            )

        agent = await self._agent()
        context = SimpleNamespace(metadata=None, trial_id="trial-1")

        original_client = httpx2.AsyncClient

        def client_factory(*args, **kwargs):
            kwargs["transport"] = httpx2.MockTransport(handler)
            return original_client(*args, **kwargs)

        import tb2.product as product_module

        product_module.httpx2.AsyncClient = client_factory  # type: ignore[assignment]
        self.addCleanup(setattr, product_module.httpx2, "AsyncClient", original_client)

        async def _bridge(environment):
            return _NoopBridge(True)

        agent._start_bridge = _bridge
        await agent.run("instruction", object(), context)
        self.assertEqual(context.metadata["run_status"], "completed")
        self.assertTrue(context.metadata["waiting_stop_requested"])
        self.assertTrue(context.metadata["workspace_quiesced"])
        stops = [call for call in calls if call[1].endswith("/stop")]
        self.assertEqual(len(stops), 1)

    async def test_submission_failure_is_not_retried(self) -> None:
        calls: list[str] = []

        def handler(request: httpx2.Request) -> httpx2.Response:
            calls.append(request.url.path)
            raise httpx2.ConnectError("network down", request=request)

        agent = await self._agent()
        context = SimpleNamespace(metadata=None, trial_id="trial-2")
        original_client = httpx2.AsyncClient

        def client_factory(*args, **kwargs):
            kwargs["transport"] = httpx2.MockTransport(handler)
            return original_client(*args, **kwargs)

        import tb2.product as product_module

        product_module.httpx2.AsyncClient = client_factory  # type: ignore[assignment]
        self.addCleanup(setattr, product_module.httpx2, "AsyncClient", original_client)

        async def _bridge(environment):
            return _NoopBridge(False)

        agent._start_bridge = _bridge
        await agent.run("instruction", object(), context)
        self.assertTrue(context.metadata["submission_unknown"])
        self.assertEqual(len(calls), 1)
        self.assertTrue(context.metadata["workspace_quiescence_unknown"])

    async def test_poll_deadline_sends_stop_and_clears_prior_stop_failure_on_retry(
        self,
    ) -> None:
        from tb2.common import AGENT_LIMIT_MARGIN_SECONDS

        stop_attempts = {"n": 0}

        def handler(request: httpx2.Request) -> httpx2.Response:
            if request.method == "POST" and request.url.path.endswith("/chat/runs"):
                return httpx2.Response(200, json={"data": {"run_id": "run-retry"}})
            if request.url.path.endswith("/stop"):
                stop_attempts["n"] += 1
                if stop_attempts["n"] == 1:
                    return httpx2.Response(503, json={})
                return httpx2.Response(200, json={"data": {"status": "stopped"}})
            return httpx2.Response(200, json={"data": {"status": "running"}})

        agent = await self._agent()
        agent.request_timeout = 1.0
        agent.timeout_seconds = AGENT_LIMIT_MARGIN_SECONDS + 0.05
        context = SimpleNamespace(metadata=None, trial_id="trial-3")
        original_client = httpx2.AsyncClient

        def client_factory(*args, **kwargs):
            kwargs["transport"] = httpx2.MockTransport(handler)
            return original_client(*args, **kwargs)

        import tb2.product as product_module

        product_module.httpx2.AsyncClient = client_factory  # type: ignore[assignment]
        self.addCleanup(setattr, product_module.httpx2, "AsyncClient", original_client)

        async def _bridge(environment):
            return _NoopBridge(True)

        agent._start_bridge = _bridge
        await agent.run("instruction", object(), context)
        self.assertTrue(context.metadata["poll_deadline_exceeded"])
        self.assertTrue(context.metadata["waiting_stop_requested"])
        self.assertEqual(stop_attempts["n"], 1)

        # Retry recovery through the polling loop: first stop fails on `waiting`,
        # second poll retries stop and clears `waiting_stop_unconfirmed`.
        poll_statuses = iter(["waiting", "waiting", "completed"])
        retry_stops = {"n": 0}

        def retry_handler(request: httpx2.Request) -> httpx2.Response:
            if request.method == "POST" and request.url.path.endswith("/chat/runs"):
                return httpx2.Response(200, json={"data": {"run_id": "run-poll-retry"}})
            if request.url.path.endswith("/stop"):
                retry_stops["n"] += 1
                if retry_stops["n"] == 1:
                    return httpx2.Response(503, json={})
                return httpx2.Response(200, json={"data": {"status": "stopped"}})
            return httpx2.Response(
                200, json={"data": {"status": next(poll_statuses, "completed")}}
            )

        def retry_client_factory(*args, **kwargs):
            kwargs["transport"] = httpx2.MockTransport(retry_handler)
            return original_client(*args, **kwargs)

        product_module.httpx2.AsyncClient = retry_client_factory  # type: ignore[assignment]
        agent2 = await self._agent()
        agent2._start_bridge = _bridge
        ctx2 = SimpleNamespace(metadata=None, trial_id="trial-retry")
        await agent2.run("instruction", object(), ctx2)
        self.assertEqual(ctx2.metadata["run_status"], "completed")
        self.assertEqual(retry_stops["n"], 2)
        self.assertNotIn("waiting_stop_unconfirmed", ctx2.metadata)


class _NoopBridge:
    def __init__(self, quiescent: bool) -> None:
        self.quiescent = quiescent

    async def close(self) -> bool:
        return self.quiescent


def _trial_result(task: str, *, reward=None, exception=None, metadata=None) -> dict:
    return {
        "task_name": task,
        "trial_name": f"{task}-trial",
        "trial_uri": f"file:///tmp/{task}",
        "task_id": {"path": "/tmp/task"},
        "task_checksum": "abc",
        "config": {"task": {"path": "/tmp/task"}, "trials_dir": "/tmp/trials"},
        "agent_info": {"name": "clouisle-harness-standalone", "version": "0.1.0"},
        "agent_result": ({"metadata": metadata} if metadata is not None else None),
        "verifier_result": (
            {"rewards": {"reward": reward}} if reward is not None else None
        ),
        "exception_info": (
            {
                "exception_type": exception,
                "exception_message": "boom",
                "exception_traceback": "trace",
                "occurred_at": "2026-01-01T00:00:00Z",
            }
            if exception
            else None
        ),
    }


class ReportTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.manifest = self.root / "manifest.csv"
        self.output = self.root / "report"

    def _write_trial(self, name: str, payload: dict) -> Path:
        directory = self.root / name
        directory.mkdir()
        (directory / "result.json").write_text(json.dumps(payload))
        return directory

    def test_mixed_outcomes_follow_the_fixed_classification_order(self) -> None:
        rows = [
            ("passed", _trial_result("alpha", reward=1), "standalone", "alpha"),
            ("failed", _trial_result("beta", reward=0), "standalone", "beta"),
            (
                "timeout",
                _trial_result("gamma", exception="AgentTimeoutError"),
                "standalone",
                "gamma",
            ),
            (
                "bridge",
                _trial_result(
                    "alpha", reward=1, metadata={"workspace_quiescence_unknown": True}
                ),
                "product",
                "alpha",
            ),
            (
                "missing-reward",
                _trial_result("beta"),
                "product",
                "beta",
            ),
        ]
        lines = ["profile,task,repeat,trial_dir"]
        for name, payload, profile, task in rows:
            directory = self._write_trial(name, payload)
            lines.append(f"{profile},{task},0,{directory}")
        missing_dir = self.root / "absent"
        lines.append(f"product,gamma,1,{missing_dir}")
        self.manifest.write_text("\n".join(lines) + "\n")
        build_report(self.manifest, self.output)

        rows_out = [
            json.loads(line)
            for line in (self.output / "results.jsonl").read_text().splitlines()
        ]
        self.assertEqual(len(rows_out), 6)
        by_task = {
            (row["profile"], row["task"], row["repeat"]): row for row in rows_out
        }
        self.assertTrue(by_task[("standalone", "alpha", 0)]["passed"])
        self.assertTrue(by_task[("standalone", "beta", 0)]["valid"])
        self.assertFalse(by_task[("standalone", "beta", 0)]["passed"])
        timeout = by_task[("standalone", "gamma", 0)]
        self.assertTrue(timeout["task_timeout"])
        self.assertTrue(timeout["valid"])
        self.assertFalse(timeout["passed"])
        bridge = by_task[("product", "alpha", 0)]
        self.assertTrue(bridge["infrastructure_error"])
        self.assertFalse(bridge["valid"])
        self.assertEqual(
            by_task[("product", "beta", 0)]["invalid_reason"],
            "missing_or_non_binary_reward",
        )
        self.assertEqual(
            by_task[("product", "gamma", 1)]["invalid_reason"], "missing_result"
        )
        summary = json.loads((self.output / "summary.json").read_text())
        self.assertEqual(summary["expected"], 6)
        self.assertFalse(summary["complete"])
        self.assertEqual(summary["aggregates"]["all"]["valid"], 3)
        self.assertEqual(summary["aggregates"]["all"]["passed"], 1)
        self.assertIn(
            "n/a (incomplete denominator)", (self.output / "report.md").read_text()
        )

    def test_non_binary_or_multi_key_rewards_are_invalid(self) -> None:
        payload = _trial_result("alpha", reward=1)
        payload["verifier_result"] = {"rewards": {"a": 1, "b": 1}}
        directory = self._write_trial("multi", payload)
        self.manifest.write_text(
            "profile,task,repeat,trial_dir\nstandalone,alpha,0," + str(directory) + "\n"
        )
        build_report(self.manifest, self.output)
        row = json.loads((self.output / "results.jsonl").read_text().strip())
        self.assertFalse(row["valid"])
        self.assertEqual(row["invalid_reason"], "missing_or_non_binary_reward")

    def test_manifest_rejects_unknown_profile_and_duplicates(self) -> None:
        self.manifest.write_text("profile,task,repeat,trial_dir\nnope,alpha,0,/tmp\n")
        with self.assertRaises(ValueError):
            build_report(self.manifest, self.output)
        self.manifest.write_text(
            "profile,task,repeat,trial_dir\n"
            "standalone,alpha,0,/tmp/a\nstandalone,alpha,0,/tmp/b\n"
        )
        with self.assertRaises(ValueError):
            build_report(self.manifest, self.output)
        # Reused trial_dir across distinct repeats must also be rejected.
        self.manifest.write_text(
            "profile,task,repeat,trial_dir\n"
            "standalone,alpha,0,/tmp/same\nstandalone,alpha,1,/tmp/same\n"
        )
        with self.assertRaises(ValueError):
            build_report(self.manifest, self.output)

        # Symlinked duplicate trial_dir must also be rejected.
        real_trial = self.root / "real_trial"
        real_trial.mkdir()
        link_trial = self.root / "link_trial"
        link_trial.symlink_to(real_trial)
        self.manifest.write_text(
            "profile,task,repeat,trial_dir\n"
            f"standalone,alpha,0,{real_trial}\nstandalone,alpha,1,{link_trial}\n"
        )
        with self.assertRaises(ValueError):
            build_report(self.manifest, self.output)

        # Harness deadline metadata must not mask recorded verifier errors.
        dl_err = _trial_result(
            "alpha",
            exception="RewardFileNotFoundError",
            metadata={"harness_deadline_exceeded": True},
        )
        dl_err_dir = self._write_trial("dl-err", dl_err)
        self.manifest.write_text(
            f"profile,task,repeat,trial_dir\nstandalone,alpha,0,{dl_err_dir}\n"
        )
        build_report(self.manifest, self.output)
        err_row = json.loads((self.output / "results.jsonl").read_text().strip())
        self.assertTrue(err_row["infrastructure_error"])
        self.assertFalse(err_row["valid"])
        self.assertFalse(err_row["task_timeout"])

    def test_selection_checksum_non_finite_cost_and_harness_deadline(self) -> None:
        from harbor.models.task.task import Task

        task_dir = self.root / "staged_alpha"
        (task_dir / "tests").mkdir(parents=True)
        (task_dir / "instruction.md").write_text("do alpha\n")
        (task_dir / "task.toml").write_text('[environment]\ndocker_image = "x"\n')
        (task_dir / "tests" / "test.sh").write_text("#!/bin/sh\nexit 0\n")
        harbor_checksum = task_checksum(task_dir)
        with __import__("warnings").catch_warnings():
            __import__("warnings").simplefilter("ignore", DeprecationWarning)
            self.assertEqual(harbor_checksum, Task(task_dir).checksum)

        sel_path = self.root / "selection.json"
        sel_path.write_text(
            json.dumps(
                {"tasks": [{"task": "alpha", "staged_checksum": harbor_checksum}]}
            )
        )
        ok_payload = _trial_result("alpha", reward=1)
        ok_payload["task_checksum"] = harbor_checksum
        ok_payload["agent_result"] = {
            "metadata": {},
            "n_input_tokens": 10,
            "cost_usd": float("nan"),
        }
        ok_dir = self._write_trial("ok", ok_payload)

        dl_payload = _trial_result(
            "alpha",
            reward=1,
            metadata={"harness_deadline_exceeded": True},
        )
        dl_payload["task_checksum"] = harbor_checksum
        dl_dir = self._write_trial("dl", dl_payload)

        self.manifest.write_text(
            "profile,task,repeat,trial_dir\n"
            f"standalone,alpha,0,{ok_dir}\n"
            f"standalone,alpha,1,{dl_dir}\n"
        )
        build_report(self.manifest, self.output, selection_path=sel_path)
        raw_lines = (self.output / "results.jsonl").read_text().splitlines()
        rows_out = [
            json.loads(line, parse_constant=self._reject_non_finite)
            for line in raw_lines
        ]
        self.assertTrue(rows_out[0]["passed"])
        self.assertIsNone(rows_out[0]["cost_usd"])
        self.assertTrue(rows_out[1]["task_timeout"])
        self.assertTrue(rows_out[1]["valid"])
        self.assertFalse(rows_out[1]["passed"])

    @staticmethod
    def _reject_non_finite(token: str):
        raise ValueError(f"non-finite JSON constant: {token}")


if __name__ == "__main__":
    unittest.main()
