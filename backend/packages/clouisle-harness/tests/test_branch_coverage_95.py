"""Targeted branch-coverage tests for clouisle-harness (>= 95% line & branch)."""

from __future__ import annotations

import errno
import json
import os
import stat
import tempfile
import unittest
from pathlib import Path
from types import MappingProxyType, SimpleNamespace
from unittest import mock

from clouisle_harness import cli
from clouisle_harness.adapters.openai import (
    OpenAIModelAdapter,
    _close_async_stream,
    _to_openai_messages,
    _to_openai_tools,
)
from clouisle_harness.context import BudgetedContextStrategy
from clouisle_harness.engine import (
    Harness,
    _Engine,
    _ObserverSink,
    _Record,
    reduce_history_messages,
    safe_arguments,
)
from clouisle_harness.errors import (
    CheckpointError,
    ConfigurationError,
    ContextBudgetExceeded,
    PluginError,
)
from clouisle_harness.plugins import (
    GROUP_MODELS,
    _distribution_of,
    load_plugin,
)
from clouisle_harness.runtime import FileCheckpointStore, _FileLock
from clouisle_harness.tools.local import LocalWorkspaceProvider, _normalize_relative
from clouisle_harness.types import (
    Checkpoint,
    ContextRequest,
    FinishReason,
    Message,
    ModelReply,
    ModelRequest,
    PauseKind,
    ResumeInput,
    RunLimits,
    RunRequest,
    ToolCall,
    ToolContext,
    ToolPause,
    ToolResult,
    ToolSpec,
)


def _user(text: str) -> Message:
    return Message(role="user", content=text)


def _call(cid: str, name: str, arguments: str = "{}") -> ToolCall:
    return ToolCall(id=cid, name=name, arguments=arguments)


class _DummyModel:
    async def stream(self, _request):
        yield  # pragma: no cover

    async def complete(self, _request):
        return ModelReply(content="ok", finish_reason=FinishReason.STOP)


class OpenAIAdapterBranchTests(unittest.IsolatedAsyncioTestCase):
    async def test_openai_adapter_branches(self) -> None:
        # ContentPart sequence vs string content hits both branches
        from clouisle_harness.types import ContentPart

        msgs = _to_openai_messages(
            [
                Message(role="user", content=(ContentPart(type="text", text="hi"),)),
                Message(role="tool", content="res", tool_call_id="t1"),
            ]
        )
        self.assertEqual(msgs[1]["content"], "res")

        # _to_openai_tools with empty tools vs non-empty tools
        req_empty = ModelRequest(messages=[_user("hi")], tools=[])
        self.assertIsNone(_to_openai_tools(req_empty))

        spec = ToolSpec(name="ping", description="p", parameters={"type": "object"})
        req_with_tools = ModelRequest(messages=[_user("hi")], tools=[spec])
        fake_client = SimpleNamespace(
            chat=SimpleNamespace(
                completions=SimpleNamespace(
                    create=mock.AsyncMock(
                        return_value=SimpleNamespace(choices=[], usage=None)
                    )
                )
            )
        )
        adapter = OpenAIModelAdapter(model="gpt-test", api_key="test-key")
        adapter.client = fake_client
        kwargs = adapter._request_kwargs(req_with_tools, stream=False)
        self.assertIn("tools", kwargs)

        # Streaming chunk with no choices and no usage, plus chunk with empty tool_calls delta
        class _FakeStream:
            def __init__(self) -> None:
                self._items = iter(
                    [
                        SimpleNamespace(choices=[], usage=None),
                        SimpleNamespace(
                            choices=[
                                SimpleNamespace(
                                    delta=SimpleNamespace(
                                        content=None,
                                        reasoning_content=None,
                                        tool_calls=[
                                            SimpleNamespace(
                                                index=0,
                                                id=None,
                                                function=SimpleNamespace(
                                                    name=None, arguments=None
                                                ),
                                            )
                                        ],
                                    ),
                                    finish_reason="stop",
                                )
                            ],
                            usage=None,
                        ),
                    ]
                )
                self.closed = False

            def __aiter__(self):
                return self

            async def __anext__(self):
                try:
                    return next(self._items)
                except StopIteration as exc:
                    raise StopAsyncIteration from exc

            async def close(self):
                self.closed = True

        stream_obj = _FakeStream()
        fake_client.chat.completions.create = mock.AsyncMock(return_value=stream_obj)
        chunks = [c async for c in adapter.stream(req_empty)]
        self.assertEqual(len(chunks), 1)
        self.assertTrue(stream_obj.closed)

        # _close_async_stream with object having neither close nor aclose
        await _close_async_stream(object())


class CliAndPluginBranchTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _write(self, name: str, content: str) -> Path:
        path = self.root / name
        path.write_text(content, encoding="utf-8")
        return path

    def test_cli_config_and_component_validation_branches(self) -> None:
        # _parse_component: non-mapping value & non-mapping config
        with self.assertRaises(ConfigurationError):
            cli._parse_component("not-a-table", "[model]")
        with self.assertRaises(ConfigurationError):
            cli._parse_component({"name": "x", "config": "bad"}, "[model]")

        # _positive_number: non-positive / bool / NaN
        with self.assertRaises(ConfigurationError):
            cli._positive_number(0, "limits.deadline_seconds")
        with self.assertRaises(ConfigurationError):
            cli._positive_number(True, "limits.deadline_seconds")

        # load_config: non-mapping data (mocked) and non-mapping [limits]
        cfg_file = self._write(
            "bad_limits.toml", 'limits = 123\n[model]\nname = "openai"\n'
        )
        with self.assertRaises(ConfigurationError):
            cli.load_config(cfg_file)
        with mock.patch("tomllib.load", return_value=["not-a-mapping"]):
            with self.assertRaises(ConfigurationError):
                cli.load_config(cfg_file)

        # _build_components branches: missing openai model, budgeted with config,
        # local_workspace with config, observer plugin, file checkpoint with config
        workspace = self.root / "ws"
        workspace.mkdir()
        with self.assertRaises(ConfigurationError):
            cli._build_components(
                cli.HarnessConfig(
                    model=cli.ComponentConfig(name="openai", config={}),
                    context=cli.ComponentConfig(name="budgeted"),
                    tools=[],
                    observers=[],
                    checkpoint=None,
                    limits=RunLimits(max_iterations=1),
                ),
                workspace,
                None,
            )

        fake_model = (_DummyModel(), SimpleNamespace(as_plugin_id=lambda: "m"))
        with mock.patch.object(cli, "load_plugin", return_value=fake_model):
            with self.assertRaises(ConfigurationError):
                cli._build_components(
                    cli.HarnessConfig(
                        model=cli.ComponentConfig(name="custom"),
                        context=cli.ComponentConfig(name="budgeted", config={"x": 1}),
                        tools=[],
                        observers=[],
                        checkpoint=None,
                        limits=RunLimits(max_iterations=1),
                    ),
                    workspace,
                    None,
                )
            with self.assertRaises(ConfigurationError):
                cli._build_components(
                    cli.HarnessConfig(
                        model=cli.ComponentConfig(name="custom"),
                        context=cli.ComponentConfig(name="budgeted"),
                        tools=[
                            cli.ComponentConfig(name="local_workspace", config={"a": 1})
                        ],
                        observers=[],
                        checkpoint=None,
                        limits=RunLimits(max_iterations=1),
                    ),
                    workspace,
                    None,
                )
            with self.assertRaises(ConfigurationError):
                cli._build_components(
                    cli.HarnessConfig(
                        model=cli.ComponentConfig(name="custom"),
                        context=cli.ComponentConfig(name="budgeted"),
                        tools=[],
                        observers=[cli.ComponentConfig(name="obs_plugin")],
                        checkpoint=cli.ComponentConfig(name="file", config={"k": 1}),
                        limits=RunLimits(max_iterations=1),
                    ),
                    workspace,
                    str(self.root / "ckpts"),
                )

    def test_plugins_distribution_none_and_invalid_type(self) -> None:
        ep = SimpleNamespace(
            name="bad", value="bad:obj", dist=None, load=lambda: object()
        )
        self.assertEqual(_distribution_of(ep), ("unknown", "0"))
        with mock.patch(
            "clouisle_harness.plugins.discover_entry_points", return_value=[ep]
        ):
            with self.assertRaises(PluginError):
                load_plugin(GROUP_MODELS, "bad")


class RuntimeAndLocalToolBranchTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    async def test_runtime_lock_and_store_error_branches(self) -> None:
        # _FileLock.__exit__ when _fd is None
        lock = _FileLock(0, "x.lock")
        lock.__exit__(None, None, None)

        # _FileLock rejects non-regular lock file
        ckpt_dir = self.root / "ckpts"
        store = FileCheckpointStore(ckpt_dir)
        real_fstat = os.fstat
        with mock.patch(
            "os.fstat",
            side_effect=lambda fd: SimpleNamespace(st_mode=stat.S_IFIFO | 0o600),
        ):
            with self.assertRaises(CheckpointError):
                with _FileLock(store._require_dir_fd(), "fifo.lock"):
                    pass  # pragma: no cover

        # FileCheckpointStore rejects non-directory path
        with mock.patch(
            "os.fstat",
            side_effect=lambda fd: SimpleNamespace(
                st_mode=stat.S_IFREG | 0o700, st_uid=os.geteuid()
            ),
        ):
            with self.assertRaises(CheckpointError):
                FileCheckpointStore(self.root / "not-a-dir")

        # FileCheckpointStore.save closes raw fd if fchmod raises before fdopen
        cp = Checkpoint(
            schema_version=1,
            run_id="r-err",
            iteration=1,
            messages=(),
            pending_tool_call=_call("c1", "ask"),
            pending_pause=ToolPause(kind=PauseKind.QUESTION, input={}),
            remaining_tool_calls=(),
            visible_tool_names=("ask",),
            plugin_ids=(),
        )
        with mock.patch("os.fchmod", side_effect=OSError("fchmod failed")):
            with self.assertRaises(OSError):
                await store.save(cp)
        _ = real_fstat

    async def test_local_workspace_error_and_edge_branches(self) -> None:
        ws = self.root / "ws"
        ws.mkdir()
        provider = LocalWorkspaceProvider(ws)
        ctx = ToolContext(run_id="r", call_index=1)

        # _normalize_relative invalid path & empty root without allow_root
        res_blank = await provider.execute(
            _call("1", "read_file", json.dumps({"path": "   "})), ctx
        )
        self.assertTrue(res_blank.is_error)
        res_dot = await provider.execute(
            _call("2", "read_file", json.dumps({"path": "."})), ctx
        )
        self.assertTrue(res_dot.is_error)
        self.assertEqual(_normalize_relative(".", allow_root=True), [])

        # Closed provider returns a diagnosable tool error via execute().
        provider.close()
        res_closed = await provider.execute(
            _call("2b", "read_file", json.dumps({"path": "grow.txt"})), ctx
        )
        self.assertTrue(res_closed.is_error)
        self.assertIn("workspace provider is closed", res_closed.model_content)
        provider = LocalWorkspaceProvider(ws)

        # _resolve_target non-ELOOP OSError on directory open
        real_open = os.open

        def _eacces_dir(path, flags, *args, **kwargs):
            if path == "sub":
                raise OSError(errno.EACCES, "denied")
            return real_open(path, flags, *args, **kwargs)

        with mock.patch("os.open", side_effect=_eacces_dir):
            res_acc = await provider.execute(
                _call("3", "read_file", json.dumps({"path": "sub/file.txt"})), ctx
            )
            self.assertTrue(res_acc.is_error)

        # _read_file: fstat reports symlink; and file grows past max_file_bytes during read
        f = ws / "grow.txt"
        f.write_text("hello")
        real_fstat = os.fstat
        with mock.patch(
            "os.fstat",
            side_effect=lambda fd: SimpleNamespace(
                st_mode=stat.S_IFLNK | 0o777, st_size=5
            ),
        ):
            res_lnk = await provider.execute(
                _call("4", "read_file", json.dumps({"path": "grow.txt"})), ctx
            )
            self.assertTrue(res_lnk.is_error)

        small_provider = LocalWorkspaceProvider(ws, max_file_bytes=4)
        f.write_text("12")

        def _grow_after_stat(path, flags, *args, **kwargs):
            fd = real_open(path, flags, *args, **kwargs)
            if path == "grow.txt":
                f.write_text("123456")
            return fd

        with mock.patch("os.open", side_effect=_grow_after_stat):
            res_grow = await small_provider.execute(
                _call("5", "read_file", json.dumps({"path": "grow.txt"})), ctx
            )
            self.assertTrue(res_grow.is_error)
            self.assertIn("file grew above", res_grow.model_content)
        _ = real_fstat

        # _write_file: stage dir open failure (stage_fd < 0), stage not dir, stage wrong uid
        def _fail_stage_open(path, flags, *args, **kwargs):
            if isinstance(path, str) and path.startswith(".harness-stage-"):
                raise OSError(errno.EACCES, "stage open failed")
            return real_open(path, flags, *args, **kwargs)

        with mock.patch("os.open", side_effect=_fail_stage_open):
            res_so = await provider.execute(
                _call("6", "write_file", json.dumps({"path": "a.txt", "text": "x"})),
                ctx,
            )
            self.assertTrue(res_so.is_error)

        with mock.patch(
            "os.fstat",
            side_effect=lambda fd: SimpleNamespace(
                st_mode=stat.S_IFREG | 0o700, st_uid=os.geteuid()
            ),
        ):
            res_nd = await provider.execute(
                _call("7", "write_file", json.dumps({"path": "a.txt", "text": "x"})),
                ctx,
            )
            self.assertTrue(res_nd.is_error)

        with mock.patch(
            "os.fstat",
            side_effect=lambda fd: SimpleNamespace(
                st_mode=stat.S_IFDIR | 0o700, st_uid=os.geteuid() + 999
            ),
        ):
            res_uid = await provider.execute(
                _call("8", "write_file", json.dumps({"path": "a.txt", "text": "x"})),
                ctx,
            )
            self.assertTrue(res_uid.is_error)

        # _write_file: fchown succeeds (gid verified) vs fchown doesn't change gid
        existing_f = ws / "grp.txt"
        existing_f.write_text("old")
        existing_f.chmod(0o640)
        fake_gid = os.getegid() + 555
        real_stat = os.stat

        def _stat_grp(path, *args, **kwargs):
            st = real_stat(path, *args, **kwargs)
            if path == "grp.txt":
                vals = list(st)
                vals[5] = fake_gid
                return os.stat_result(vals)
            return st

        # fchown no-ops so post-fchown fstat still disagrees -> error
        with (
            mock.patch("os.stat", side_effect=_stat_grp),
            mock.patch("os.fchown", return_value=None),
        ):
            res_gv = await provider.execute(
                _call(
                    "9", "write_file", json.dumps({"path": "grp.txt", "text": "new"})
                ),
                ctx,
            )
            self.assertTrue(res_gv.is_error)

        # fchown succeeds AND post-fchown fstat reports matching gid -> proceeds
        fchown_called = {"done": False}

        def _fake_fchown(_fd, _uid, _gid):
            fchown_called["done"] = True

        def _fstat_after_fchown(fd):
            st = real_fstat(fd)
            if fchown_called["done"] and stat.S_ISREG(st.st_mode):
                vals = list(st)
                vals[5] = fake_gid
                return os.stat_result(vals)
            return st

        with (
            mock.patch("os.stat", side_effect=_stat_grp),
            mock.patch("os.fchown", side_effect=_fake_fchown),
            mock.patch("os.fstat", side_effect=_fstat_after_fchown),
        ):
            res_ok = await provider.execute(
                _call(
                    "10", "write_file", json.dumps({"path": "grp.txt", "text": "new"})
                ),
                ctx,
            )
            self.assertFalse(res_ok.is_error)

        # Existing target: non-ELOOP OSError on open, fcntl=None, and latest is symlink
        def _eacces_existing(path, flags, *args, **kwargs):
            if path == "grp.txt":
                raise OSError(errno.EACCES, "open denied")
            return real_open(path, flags, *args, **kwargs)

        with mock.patch("os.open", side_effect=_eacces_existing):
            res_eo = await provider.execute(
                _call("11", "write_file", json.dumps({"path": "grp.txt", "text": "x"})),
                ctx,
            )
            self.assertTrue(res_eo.is_error)

        with mock.patch("clouisle_harness.tools.local.fcntl", None):
            res_nf = await provider.execute(
                _call(
                    "12", "write_file", json.dumps({"path": "grp.txt", "text": "nf"})
                ),
                ctx,
            )
            self.assertFalse(res_nf.is_error)

        stat_calls = {"n": 0}

        def _stat_becomes_symlink(path, *args, **kwargs):
            if path == "grp.txt":
                stat_calls["n"] += 1
                if stat_calls["n"] >= 2:
                    return SimpleNamespace(st_mode=stat.S_IFLNK | 0o777)
            return real_stat(path, *args, **kwargs)

        with mock.patch("os.stat", side_effect=_stat_becomes_symlink):
            res_sl = await provider.execute(
                _call("13", "write_file", json.dumps({"path": "grp.txt", "text": "x"})),
                ctx,
            )
            self.assertTrue(res_sl.is_error)


class ContextAndEngineBranchTests(unittest.IsolatedAsyncioTestCase):
    async def test_context_strategy_edge_branches(self) -> None:
        strategy = BudgetedContextStrategy(
            context_limit=100, model_max_output_tokens=20
        )
        # Non-truncatable oversized single user message -> ContextBudgetExceeded
        req = ContextRequest(
            messages=[_user("x" * 500)],
            tools=[],
            input_budget=40,
            retry=0,
            estimate_tokens=lambda msgs, _t: sum(len(m.content or "") for m in msgs),
            model=_DummyModel(),
        )
        with self.assertRaises(ContextBudgetExceeded):
            await (await strategy.prepare(req)).finalize()

        # Tool result shorter than truncation placeholder -> cannot shrink further
        short_tool_req = ContextRequest(
            messages=[
                _user("go"),
                Message(role="assistant", content="", tool_calls=(_call("t1", "fn"),)),
                Message(role="tool", content="tiny", tool_call_id="t1", name="fn"),
            ],
            tools=[],
            input_budget=5,
            retry=0,
            estimate_tokens=lambda msgs, _t: (
                sum(len(m.content or "") for m in msgs) + 10
            ),
            model=_DummyModel(),
        )
        with self.assertRaises(ContextBudgetExceeded):
            await (await strategy.prepare(short_tool_req)).finalize()

        # Compaction drops an older assistant+tool exchange unit and fits without truncation
        fit_req = ContextRequest(
            messages=[
                Message(role="system", content="s"),
                Message(
                    role="assistant", content="a" * 100, tool_calls=(_call("t0", "fn"),)
                ),
                Message(role="tool", content="r" * 100, tool_call_id="t0", name="fn"),
                _user("final"),
            ],
            tools=[],
            input_budget=115,
            retry=0,
            estimate_tokens=lambda msgs, _t: sum(len(m.content or "") for m in msgs),
            model=_DummyModel(),
        )
        prepared = await (await strategy.prepare(fit_req)).finalize()
        self.assertEqual(prepared.messages[-1].content, "final")
        self.assertTrue(
            any("omitted" in (m.content or "").lower() for m in prepared.messages)
        )
        self.assertFalse(any(m.tool_call_id == "t0" for m in prepared.messages))
        self.assertFalse(any(m.tool_calls for m in prepared.messages))

    async def test_engine_helper_and_edge_branches(self) -> None:
        # safe_arguments empty and MappingProxyType
        self.assertEqual(safe_arguments(""), {})
        self.assertEqual(safe_arguments(MappingProxyType({"a": 1})), {"a": 1})

        # reduce_history_messages with no user message & with no droppable units
        msgs_no_user = [
            Message(role="system", content="s"),
            Message(role="assistant", content="a"),
        ]
        reduced, dropped, _, _ = reduce_history_messages(
            msgs_no_user, drop_all=False, protected_indexes={0}
        )
        self.assertEqual(dropped, 1)
        reduced2, dropped2, _, _ = reduce_history_messages(
            [_user("only")], drop_all=False, protected_indexes={0}
        )
        self.assertEqual(dropped2, 0)
        self.assertEqual(len(reduced2), 1)

        # _Engine helper branches: _deadline_at None, _persist_tool_result None,
        # _consume_inputs / _apply_inputs without callable consume, _concurrency_of with host=None
        class _MinimalHost:
            async def tools_for_turn(self, _iteration=None):
                return [ToolSpec(name="t", description=None, parameters={})]

            async def persist_assistant_step(
                self, call_ids, *, iteration, content, reasoning
            ):
                del call_ids, iteration, content, reasoning

            async def persist_tool_result(
                self, call_id, *, iteration, name="", model_content=""
            ):
                del call_id, iteration, name, model_content

            def calculate_usage(self, **_kw):
                return (1, 1, 0, 0, 1)

        class _SingleProvider:
            async def tools(self):
                return [ToolSpec(name="t", description=None, parameters={})]

            def declared_names(self):
                return ("t", "resumed_only")

            async def execute(self, tc, _ctx):
                return ToolResult(f"ok-{tc.name}")

        from clouisle_harness.context import estimate_tokens

        eng = _Engine(
            run_id="edge-1",
            limits=RunLimits(max_iterations=2),
            streaming=False,
            plugin_ids=(),
            history=[_user("hi")],
            resume_calls=None,
            resume_visible_names=("resumed_only",),
            resume_tool_routes={"bad_idx": 99},
            iteration=0,
            model=_DummyModel(),
            tool_providers=[_SingleProvider()],
            context_strategy=BudgetedContextStrategy(),
            host=_MinimalHost(),
            sink=_ObserverSink(()),
            checkpoint_store=None,
            estimate_tokens=estimate_tokens,
            save_checkpoint=False,
        )
        self.assertIsNone(eng._deadline_at)
        self.assertIsNone(eng._remaining_deadline_seconds())
        await eng._persist_tool_result(
            _Record(call=_call("c1", "t"), result=None), iteration=1
        )
        await eng._consume_inputs()
        self.assertFalse(await eng._apply_inputs())
        await eng._persist_assistant_step(
            [_call("c1", "t")], iteration=1, content="", reasoning=""
        )
        # Additional _Engine helper branches
        self.assertEqual(eng._concurrency_of("t"), "exclusive")
        from clouisle_harness.errors import ContextOverflowError

        self.assertIsNone(
            await eng._retry_view(
                exc=ContextOverflowError("no", retryable=False),
                attempt=0,
                messages=[_user("hi")],
                tools=[],
                protected={0},
                notice_index=None,
                input_budget=100,
                iteration=1,
            )
        )
        await eng._finish_trajectory(object(), eng._turn, "completed")
        self.assertEqual(eng._partition_tool_batch([]), [])
        eng._emit_call(_call("c-empty", ""), iteration=1)
        c_dup = _call("c-dup", "t", "{}")
        eng._streamed_calls["c-dup"] = c_dup
        eng._emit_call(c_dup, iteration=1, dedupe=True)
        trunc_rec = await eng._execute_one(_call("c-empty", ""), iteration=1)
        self.assertTrue(trunc_rec.result is not None and trunc_rec.result.is_error)
        await eng._emit_result(_Record(call=_call("c1", "t"), result=None), iteration=1)
        await eng._recover_deadline_records(
            (),
            emitted_ids=set(),
            step_persisted_ids=set(),
            result_persisted_ids=set(),
            per_tool=False,
            records=[],
            batch_records=[],
            iteration=1,
        )
        # Host tool without any provider raises ConfigurationError
        eng_no_prov = _Engine(
            run_id="edge-noprov",
            limits=RunLimits(max_iterations=1),
            streaming=False,
            plugin_ids=(),
            history=[_user("hi")],
            resume_calls=None,
            resume_visible_names=None,
            iteration=0,
            model=_DummyModel(),
            tool_providers=[],
            context_strategy=BudgetedContextStrategy(),
            host=_MinimalHost(),
            sink=_ObserverSink(()),
            checkpoint_store=None,
            estimate_tokens=estimate_tokens,
            save_checkpoint=False,
        )
        with self.assertRaises(ConfigurationError):
            await eng_no_prov._collect_tools(1)

        # _prepare_resumed_directory with host=None covers out-of-range route & declared_names fallback
        eng_no_host = _Engine(
            run_id="edge-2",
            limits=RunLimits(max_iterations=2),
            streaming=False,
            plugin_ids=(),
            history=[_user("hi")],
            resume_calls=None,
            resume_visible_names=("resumed_only", "fallback_single"),
            resume_tool_routes={"bad_idx": 99},
            iteration=0,
            model=_DummyModel(),
            tool_providers=[_SingleProvider()],
            context_strategy=BudgetedContextStrategy(),
            host=None,
            sink=_ObserverSink(()),
            checkpoint_store=None,
            estimate_tokens=estimate_tokens,
            save_checkpoint=False,
        )
        await eng_no_host._prepare_resumed_directory(1)
        self.assertIn("resumed_only", eng_no_host._owners)
        self.assertIn("fallback_single", eng_no_host._owners)
        # _concurrency_of when owner is not in self.providers falls back to _specs / EXCLUSIVE
        eng_no_host._owners["t"] = object()  # type: ignore[assignment]
        self.assertEqual(eng_no_host._concurrency_of("t"), "exclusive")

        # Harness._resume_checkpoint branches: legacy consume() without expected_checkpoint,
        # consume() returning False, and no checkpoint_store with resume.checkpoint=None
        cp = Checkpoint(
            schema_version=1,
            run_id="r-cp",
            iteration=1,
            messages=(_user("hi"),),
            pending_tool_call=_call("q1", "t"),
            pending_pause=ToolPause(kind=PauseKind.QUESTION, input={}),
            remaining_tool_calls=(),
            visible_tool_names=("t",),
            plugin_ids=(),
        )

        class _LegacyStore:
            def __init__(self, consume_ok: bool) -> None:
                self.consume_ok = consume_ok

            async def save(self, _cp):
                pass

            async def load(self, _run_id):
                return cp

            async def consume(self, _run_id, _tool_call_id):
                return self.consume_ok

        h_fail = Harness(
            _DummyModel(),
            [_SingleProvider()],
            BudgetedContextStrategy(),
            checkpoint_store=_LegacyStore(False),
        )
        h_fail._pending_checkpoints["r-cp"] = cp
        with self.assertRaises(CheckpointError):
            await h_fail.run(
                RunRequest(
                    run_id="r-cp", messages=[], limits=RunLimits(max_iterations=2)
                ),
                resume=ResumeInput(tool_call_id="q1", result=ToolResult("ok")),
            )

        h_nostore = Harness(
            _DummyModel(),
            [_SingleProvider()],
            BudgetedContextStrategy(),
            checkpoint_store=None,
        )
        with self.assertRaises(CheckpointError):
            await h_nostore.run(
                RunRequest(
                    run_id="r-cp", messages=[], limits=RunLimits(max_iterations=2)
                ),
                resume=ResumeInput(tool_call_id="q1", result=ToolResult("ok")),
            )


if __name__ == "__main__":
    unittest.main()
