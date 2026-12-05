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

import httpx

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
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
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
            "TB2_AGENT_TIMEOUT_SECONDS": "60",
        }.items():
            os.environ[key] = value

    async def _agent(self):
        from tb2.product import ClouisleAgent

        agent = ClouisleAgent(
            logs_dir=Path(self.tmp.name), agent_timeout_seconds=60, poll_interval=0.01
        )
        await agent.setup(object())
        return agent

    async def test_waiting_run_is_stopped_once_and_completes(self) -> None:
        calls: list[tuple[str, str]] = []
        statuses = iter(["waiting", "waiting", "completed"])

        def handler(request: httpx.Request) -> httpx.Response:
            calls.append((request.method, request.url.path))
            if request.method == "POST" and request.url.path.endswith("/chat/runs"):
                return httpx.Response(
                    200,
                    json={
                        "data": {
                            "run_id": "run-1",
                            "conversation_id": "conv-1",
                            "stream_url": "/stream",
                        }
                    },
                )
            if request.url.path.endswith("/inputs"):
                body = json.loads(request.content)
                self.assertEqual(body["delivery"], "stop")
                self.assertEqual(body["request_id"], "trial-1")
                return httpx.Response(200, json={"data": {"status": "waiting"}})
            return httpx.Response(
                200, json={"data": {"status": next(statuses, "completed")}}
            )

        agent = await self._agent()
        context = SimpleNamespace(metadata=None, trial_id="trial-1")

        original_client = httpx.AsyncClient

        def client_factory(*args, **kwargs):
            kwargs["transport"] = httpx.MockTransport(handler)
            return original_client(*args, **kwargs)

        import tb2.product as product_module

        product_module.httpx.AsyncClient = client_factory  # type: ignore[assignment]
        self.addCleanup(setattr, product_module.httpx, "AsyncClient", original_client)

        async def _bridge(environment):
            return _NoopBridge(True)

        agent._start_bridge = _bridge
        await agent.run("instruction", object(), context)
        self.assertEqual(context.metadata["run_status"], "completed")
        self.assertTrue(context.metadata["waiting_stop_requested"])
        self.assertTrue(context.metadata["workspace_quiesced"])
        inputs = [call for call in calls if call[1].endswith("/inputs")]
        self.assertEqual(len(inputs), 1)

    async def test_submission_failure_is_not_retried(self) -> None:
        calls: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            calls.append(request.url.path)
            raise httpx.ConnectError("network down", request=request)

        agent = await self._agent()
        context = SimpleNamespace(metadata=None, trial_id="trial-2")
        original_client = httpx.AsyncClient

        def client_factory(*args, **kwargs):
            kwargs["transport"] = httpx.MockTransport(handler)
            return original_client(*args, **kwargs)

        import tb2.product as product_module

        product_module.httpx.AsyncClient = client_factory  # type: ignore[assignment]
        self.addCleanup(setattr, product_module.httpx, "AsyncClient", original_client)

        async def _bridge(environment):
            return _NoopBridge(False)

        agent._start_bridge = _bridge
        await agent.run("instruction", object(), context)
        self.assertTrue(context.metadata["submission_unknown"])
        self.assertEqual(len(calls), 1)
        self.assertTrue(context.metadata["workspace_quiescence_unknown"])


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


if __name__ == "__main__":
    unittest.main()
