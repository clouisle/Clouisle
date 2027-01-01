"""Tests for sandboxed Python/JavaScript Colsland Bot script triggers."""

from __future__ import annotations

import json
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import pytest
from tortoise import Tortoise

from app.models.agent import Agent, AgentStatus, Conversation
from app.models.bot_trigger import BotTrigger, BotTriggerKind, BotTriggerStatus
from app.models.site_setting import SiteSetting
from app.models.user import User
from app.schemas.response import BusinessError
from app.services import bot_trigger_script as script_svc
from app.services import bot_triggers as svc
from app.services.sandbox.models import SandboxJob, SandboxJobSource, SandboxResult


async def _init_db() -> None:
    await Tortoise.init(
        db_url="sqlite://:memory:",
        modules={"models": ["app.models"]},
    )
    await Tortoise.generate_schemas()


async def _create_fixture() -> tuple[User, Agent, Conversation]:
    tag = uuid4().hex[:8]
    user = await User.create(
        id=uuid4(),
        username=f"script_u_{tag}",
        email=f"script_{tag}@example.com",
        hashed_password="x",
        locale="zh",
        is_active=True,
    )
    agent = await Agent.create(
        id=uuid4(),
        name=f"Bot_{tag}",
        description="test bot",
        status=AgentStatus.PUBLISHED,
        is_colsland_bot=True,
    )
    conv = await Conversation.create(
        id=uuid4(),
        agent=agent,
        user=user,
        title="Assistant",
        is_internal_worker=False,
    )
    return user, agent, conv


def _python_script_cfg(
    *,
    with_source: bool = True,
    network_mode: str = "none",
    allowed_hosts: list[str] | None = None,
) -> dict:
    cfg: dict = {
        "script": {
            "language": "python",
            "code": (
                "return {'should_emit': False, 'next_state': {'v': 1}, "
                "'summary_title': 'Test', 'summary_body': 'ok'}"
            ),
            "network_mode": network_mode,
        },
        "delivery": {"mode": "bot"},
    }
    if allowed_hosts is not None:
        cfg["script"]["allowed_hosts"] = allowed_hosts
    if with_source:
        cfg["source"] = {
            "url": "https://example.com/item",
            "headers": {"Authorization": "Bearer secret-token"},
        }
    return cfg


def test_validate_script_config_normalization_and_errors():
    # Valid Python & JS aliases without source
    py_cfg = script_svc.validate_script_config(
        {"script": {"language": "py", "code": "return {'should_emit': False}"}},
        default_timeout_seconds=15,
    )
    assert py_cfg["script"]["language"] == "python"
    assert py_cfg["script"]["network_mode"] == "none"
    assert py_cfg["script"]["timeout_seconds"] == 15
    assert "source" not in py_cfg

    # Bot can set a larger per-script timeout (up to 600s) above the system default
    long_cfg = script_svc.validate_script_config(
        {
            "script": {
                "language": "python",
                "code": "return {'should_emit': False}",
                "timeout_seconds": 180,
            }
        },
        default_timeout_seconds=10,
    )
    assert long_cfg["script"]["timeout_seconds"] == 180

    js_cfg = script_svc.validate_script_config(
        {
            "script": {
                "language": "js",
                "code": "return { should_emit: false };",
                "network_mode": "allowlist",
                "allowed_hosts": ["Example.COM"],
                "timeout_seconds": 5,
            },
            "delivery": {"mode": "agent", "instruction": "Analyze HTML diff"},
            "guard": {"fail_threshold": 5},
        },
        allow_network=True,
    )
    assert js_cfg["script"]["language"] == "javascript"
    assert js_cfg["script"]["allowed_hosts"] == ["example.com"]
    assert js_cfg["script"]["timeout_seconds"] == 5
    assert js_cfg["delivery"]["mode"] == "agent"
    assert js_cfg["guard"]["fail_threshold"] == 5

    # Multi-byte CJK characters count as 1 character each, not 3 UTF-8 bytes
    cjk_cfg = script_svc.validate_script_config(
        {"script": {"language": "python", "code": "# " + "中" * 198}},
        max_code_chars=200,
    )
    assert len(cjk_cfg["script"]["code"]) == 200

    # Rejections
    bad_cases: list[tuple[object, dict]] = [
        ("not-a-dict", {}),
        ({"script": {"code": "x"}, "extra": 1}, {}),
        ({"script": "bad"}, {}),
        ({"script": {"language": "ruby", "code": "x"}}, {}),
        ({"script": {"language": "python", "code": "   "}}, {}),
        (
            {"script": {"language": "python", "code": "a" * 201}},
            {"max_code_chars": 200},
        ),
        ({"script": {"code": "x", "network_mode": "full"}}, {}),
        (
            {"script": {"code": "x", "network_mode": "allowlist"}},
            {"allow_network": False},
        ),
        (
            {"script": {"code": "x", "network_mode": "allowlist"}},
            {"allow_network": True},
        ),
        (
            {
                "script": {
                    "code": "x",
                    "network_mode": "allowlist",
                    "allowed_hosts": ["127.0.0.1"],
                }
            },
            {"allow_network": True},
        ),
        ({"script": {"code": "x", "allowed_hosts": ["example.com"]}}, {}),
        ({"script": {"code": "x"}, "delivery": "bad"}, {}),
        ({"script": {"code": "x"}, "delivery": {"mode": "sms"}}, {}),
        ({"script": {"code": "x"}, "delivery": {"mode": "agent"}}, {}),
        ({"script": {"code": "x"}, "guard": "bad"}, {}),
        ({"script": {"code": "x", "timeout_seconds": 601}}, {}),
    ]
    for raw, kwargs in bad_cases:
        with pytest.raises(BusinessError):
            script_svc.validate_script_config(raw, **kwargs)  # type: ignore[arg-type]


def test_validate_script_output_contract_and_limits():
    res = script_svc.validate_script_output(
        {
            "should_emit": True,
            "next_state": {"price": 99},
            "summary_title": "T" * 250,
            "summary_body": "B" * 4500,
            "diff": None,
            "is_baseline": True,
        },
        title="Fallback Title",
    )
    assert res.should_emit is True
    assert res.is_baseline is True
    assert len(res.summary_title) == 200
    assert len(res.summary_body) == 4000
    assert res.diff == {}

    # Optional fields default cleanly
    res_min = script_svc.validate_script_output(
        {"should_emit": False, "summary_title": None, "summary_body": None},
        title="Default",
    )
    assert res_min.summary_title == "Default"
    assert res_min.summary_body == ""
    assert res_min.next_state == {}

    # Invalid outputs
    bad_outputs = [
        "not-a-dict",
        {"should_emit": "yes"},
        {"should_emit": False, "next_state": []},
        {"should_emit": False, "next_state": {"bad": float("nan")}},
        {"should_emit": False, "next_state": {"big": "x" * 70_000}},
        {"should_emit": False, "diff": []},
        {"should_emit": False, "diff": {"big": "x" * 40_000}},
        {"should_emit": False, "summary_title": 123},
        {"should_emit": False, "summary_body": 123},
        {"should_emit": False, "next_state": {"bad": "nul\x00"}},
        {"should_emit": False, "diff": {"bad": "nul\x00"}},
        {"should_emit": False, "summary_title": "bad\x00"},
        {"should_emit": False, "summary_body": "bad\x00"},
        {"should_emit": False, "next_state": {"bad": chr(0xD800)}},
        {"should_emit": False, "summary_body": chr(0xD800)},
    ]
    for bad in bad_outputs:
        with pytest.raises(ValueError):
            script_svc.validate_script_output(bad, title="T")


@pytest.mark.anyio
async def test_execute_script_trigger_isolation_and_error_paths():
    captured_jobs: list[SandboxJob] = []

    class _FakeGateway:
        def __init__(self, result: SandboxResult):
            self._result = result

        async def submit(self, job: SandboxJob) -> str:
            captured_jobs.append(job)
            return job.job_id

        async def await_result(self, _job_id: str, timeout_seconds: float = 30.0):
            return self._result

    ok_result = SandboxResult(
        job_id="j1",
        success=True,
        result={
            "should_emit": True,
            "next_state": {"price": 80},
            "summary_title": "Dropped",
            "summary_body": "100 -> 80",
            "diff": {"old": 100, "new": 80},
        },
    )

    script_cfg = _python_script_cfg(with_source=True)
    trigger_id = uuid4()
    with patch(
        "app.services.bot_trigger_script.fetch_rule_source",
        new=AsyncMock(return_value=(None, "<html><span>80</span></html>")),
    ) as mock_fetch:
        ev = await script_svc.execute_script_trigger(
            script_cfg,
            {"price": 100},
            title="HTML Watch",
            trigger_id=trigger_id,
            run_count=2,
            gateway=_FakeGateway(ok_result),
        )
    mock_fetch.assert_awaited_once()
    assert ev.should_emit is True
    assert ev.next_state == {"price": 80}
    job = captured_jobs[0]
    assert job.source == SandboxJobSource.TRIGGER
    assert job.language == "python"
    assert job.command == ["python"]
    assert job.code == script_cfg["script"]["code"]
    assert job.metadata["network_mode"] == "none"
    params = job.metadata["params"]
    assert params["state"] == {"price": 100}
    assert params["meta"]["trigger_id"] == str(trigger_id)
    assert params["meta"]["title"] == "HTML Watch"
    assert params["meta"]["run_count"] == 2
    assert params["meta"]["now_utc"]
    assert params["response"]["json"] is None
    assert params["response"]["text"] == "<html><span>80</span></html>"
    # Credentials/headers must never leak into sandbox params
    assert "headers" not in job.metadata["params"]["response"]
    assert "secret-token" not in json.dumps(job.metadata["params"])

    # Without source -> params.response is None; per-script timeout overrides default
    long_script_cfg = _python_script_cfg(with_source=False)
    long_script_cfg["script"]["timeout_seconds"] = 180
    ev_no_src = await script_svc.execute_script_trigger(
        long_script_cfg,
        {},
        title="No Source",
        default_timeout_seconds=10,
        gateway=_FakeGateway(ok_result),
    )
    assert ev_no_src.should_emit is True
    assert captured_jobs[1].metadata["params"]["response"] is None
    assert captured_jobs[1].limits.timeout_seconds == 180.0

    # JavaScript allowlist trigger passes language, command, and egress metadata
    js_cfg = _python_script_cfg(
        with_source=False,
        network_mode="allowlist",
        allowed_hosts=["example.com"],
    )
    js_cfg["script"]["language"] = "javascript"
    js_cfg["script"]["code"] = "return { should_emit: false, next_state: {} };"
    await script_svc.execute_script_trigger(
        js_cfg,
        {},
        title="JS",
        allow_network=True,
        gateway=_FakeGateway(ok_result),
    )
    js_job = captured_jobs[2]
    assert js_job.language == "javascript"
    assert js_job.command == ["javascript"]
    assert js_job.metadata["network_mode"] == "allowlist"
    assert js_job.metadata["allowed_hosts"] == ["example.com"]

    # Oversized parsed JSON is omitted instead of bloating sandbox params
    big_json = {"data": "x" * (script_svc.MAX_SCRIPT_RESPONSE_TEXT_CHARS + 100)}
    with patch(
        "app.services.bot_trigger_script.fetch_rule_source",
        new=AsyncMock(return_value=(big_json, "x" * 600_000)),
    ):
        await script_svc.execute_script_trigger(
            script_cfg,
            {},
            title="Big",
            gateway=_FakeGateway(ok_result),
        )
    big_params = captured_jobs[3].metadata["params"]
    assert big_params["response"]["json"] is None
    assert (
        len(big_params["response"]["text"]) == script_svc.MAX_SCRIPT_RESPONSE_TEXT_CHARS
    )

    # Missing script config
    with pytest.raises(ValueError):
        await script_svc.execute_script_trigger({}, {}, title="Missing")

    # Fetch failure and invalid sandbox success payload propagate clearly
    with (
        patch(
            "app.services.bot_trigger_script.fetch_rule_source",
            new=AsyncMock(side_effect=RuntimeError("HTTP 404")),
        ),
        pytest.raises(RuntimeError, match="HTTP 404"),
    ):
        await script_svc.execute_script_trigger(
            script_cfg, {}, title="Fetch Fail", gateway=_FakeGateway(ok_result)
        )
    bad_gw = _FakeGateway(
        SandboxResult(job_id="j-bad", success=True, result={"should_emit": "yes"})
    )
    with pytest.raises(ValueError, match="should_emit"):
        await script_svc.execute_script_trigger(
            _python_script_cfg(with_source=False),
            {},
            title="Bad Output",
            gateway=bad_gw,
        )

    # Revoked network permission fails closed with a clear message
    with pytest.raises(RuntimeError, match="disabled by administrator policy"):
        await script_svc.execute_script_trigger(
            _python_script_cfg(network_mode="allowlist", allowed_hosts=["example.com"]),
            {},
            title="Denied",
            allow_network=False,
        )

    # Failed sandbox job raises RuntimeError
    fail_gw = _FakeGateway(SandboxResult(job_id="j2", success=False, error="boom"))
    with pytest.raises(RuntimeError, match="boom"):
        await script_svc.execute_script_trigger(
            _python_script_cfg(with_source=False),
            {},
            title="Fail",
            gateway=fail_gw,
        )


@pytest.mark.anyio
async def test_script_trigger_lifecycle_sweep_api_and_tools():
    from app.api.v1.colsland.endpoints import bot as bot_ep
    from app.schemas.colsland import BotTriggerCreateIn, BotTriggerDryRunIn
    from app.services.bot_trigger_rules import EvaluationResult
    from app.services.colsland_bot_coordinator_tools import (
        COORDINATOR_CREATE_TRIGGER_TOOL,
        execute_coordinator_tool,
    )

    await _init_db()
    try:
        user, _agent, conv = await _create_fixture()
        now = datetime.now(UTC)

        # Invalid kind rejected
        with pytest.raises(BusinessError):
            await svc.create_bot_trigger(
                user=user,
                bot_conversation_id=conv.id,
                title="Bad",
                kind="unknown",
                rule_config=_python_script_cfg(with_source=False),
            )

        # dry-run & create with kind="script"
        base_eval = EvaluationResult(
            should_emit=False,
            is_baseline=True,
            next_state={"price": 100},
            summary_title="HTML",
            summary_body="baseline",
            diff={},
        )
        with patch(
            "app.services.bot_triggers.execute_script_trigger",
            new=AsyncMock(return_value=base_eval),
        ):
            preview = await bot_ep.dry_run_my_bot_trigger(
                body=BotTriggerDryRunIn(
                    title="Script Preview",
                    kind="script",
                    rule_config=_python_script_cfg(with_source=False),
                ),
                current_user=user,
            )
            assert preview["data"].ok is True
            assert preview["data"].next_state == {"price": 100}

            created_resp = await bot_ep.create_my_bot_trigger(
                body=BotTriggerCreateIn(
                    conversation_id=conv.id,
                    title="HTML Price Script",
                    kind="script",
                    rule_config=_python_script_cfg(with_source=True),
                    dry_run=True,
                ),
                current_user=user,
            )
            tid = created_resp["data"].id
            assert created_resp["data"].kind == "script"
            assert (
                created_resp["data"].rule_config["source"]["headers"]["Authorization"]
                == "***"
            )

        # update_bot_trigger preserves script validation & masked headers
        updated = await svc.update_bot_trigger(
            trigger_id=tid,
            user=user,
            rule_config=_python_script_cfg(with_source=True)
            | {
                "source": {
                    "url": "https://example.com/item-v2",
                    "headers": {"Authorization": "***"},
                }
            },
        )
        assert updated.kind == BotTriggerKind.SCRIPT

        # Sweep executes script trigger via script semaphore and emits event
        match_eval = EvaluationResult(
            should_emit=True,
            is_baseline=False,
            next_state={"price": 80},
            summary_title="Dropped",
            summary_body="100 -> 80",
            diff={"old": 100, "new": 80},
        )
        await BotTrigger.filter(id=tid).update(next_run_at=now)
        with (
            patch(
                "app.services.bot_triggers.execute_script_trigger",
                new=AsyncMock(return_value=match_eval),
            ),
            patch(
                "app.services.bot_triggers.emit_bot_event",
                new=AsyncMock(),
            ) as mock_emit,
        ):
            assert await svc.sweep_due_bot_triggers(now=now) == 1
        mock_emit.assert_awaited_once()

        # Coordinator tool supports kind="script"
        tool_out = json.loads(
            await execute_coordinator_tool(
                tool_name=COORDINATOR_CREATE_TRIGGER_TOOL,
                arguments={
                    "title": "Coord Script",
                    "kind": "script",
                    "rule_config": _python_script_cfg(with_source=False),
                    "dry_run": False,
                },
                user=user,
                bot_conversation_id=conv.id,
            )
        )
        assert tool_out["kind"] == "script"

        # Disabling scripts blocks creation and fails sweep gracefully
        await SiteSetting.set_value(
            "bot_trigger_scripts_enabled", False, value_type="bool", category="bot"
        )
        with pytest.raises(BusinessError) as exc_off:
            await svc.create_bot_trigger(
                user=user,
                bot_conversation_id=conv.id,
                title="Disabled",
                kind="script",
                rule_config=_python_script_cfg(with_source=False),
                dry_run=False,
            )
        assert exc_off.value.status_code == 403

        await BotTrigger.filter(id=tid).update(
            next_run_at=now + timedelta(seconds=1),
            consecutive_failures=0,
        )
        assert await svc.sweep_due_bot_triggers(now=now + timedelta(seconds=2)) == 0
        row_after = await BotTrigger.get(id=tid)
        assert row_after.last_status == "error"
        assert row_after.status == BotTriggerStatus.ACTIVE
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_sandbox_manager_trigger_network_isolation():
    from app.services.sandbox.manager import SandboxManager

    mgr = SandboxManager()
    captured: list[tuple[list[str] | None, bool]] = []

    @asynccontextmanager
    async def _fake_proxy(*, job_id: str, allowed_hosts: list[str]):
        captured.append((list(allowed_hosts), False))
        yield MagicMock()

    async def _fake_run(_job, _ws, _meta, proxy, network_unrestricted=False):
        if proxy is None:
            captured.append((None, network_unrestricted))
        return MagicMock()

    with (
        patch("app.services.sandbox.manager.SandboxEgressProxy", _fake_proxy),
        patch.object(mgr, "_run_job_with_proxy", side_effect=_fake_run),
    ):
        # Offline trigger stays fail-closed even when global allowlist is disabled (None)
        with patch(
            "app.services.sandbox.manager.get_sandbox_network_allowlist",
            new=AsyncMock(return_value=None),
        ):
            offline_job = SandboxJob(
                source=SandboxJobSource.TRIGGER,
                language="python",
                code="return {'should_emit': False}",
                metadata={"network_mode": "none"},
            )
            await mgr._run_job(offline_job, MagicMock(), MagicMock())
        assert captured[-1] == ([], False)

        # Allowlist trigger intersects with global allowlist
        with patch(
            "app.services.sandbox.manager.get_sandbox_network_allowlist",
            new=AsyncMock(return_value=["allowed.example", "other.example"]),
        ):
            allow_job = SandboxJob(
                source=SandboxJobSource.TRIGGER,
                language="python",
                code="return {'should_emit': False}",
                metadata={
                    "network_mode": "allowlist",
                    "allowed_hosts": ["allowed.example", "blocked.example"],
                },
            )
            await mgr._run_job(allow_job, MagicMock(), MagicMock())
        assert captured[-1] == (["allowed.example"], False)

        # Allowlist trigger uses requested hosts when global allowlist is None
        with patch(
            "app.services.sandbox.manager.get_sandbox_network_allowlist",
            new=AsyncMock(return_value=None),
        ):
            await mgr._run_job(allow_job, MagicMock(), MagicMock())
        assert captured[-1] == (["allowed.example", "blocked.example"], False)

        # Missing or unexpected network_mode on TRIGGER job also fails closed
        with patch(
            "app.services.sandbox.manager.get_sandbox_network_allowlist",
            new=AsyncMock(return_value=None),
        ):
            unknown_mode_job = SandboxJob(
                source=SandboxJobSource.TRIGGER,
                language="python",
                code="return {'should_emit': False}",
                metadata={"network_mode": "unrestricted"},
            )
            await mgr._run_job(unknown_mode_job, MagicMock(), MagicMock())
        assert captured[-1] == ([], False)
