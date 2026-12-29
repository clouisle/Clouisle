from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch
from uuid import uuid4

import pytest
from tortoise import Tortoise

from app.api.v1.endpoints import chat_tools as chat_tools_api
from app.models.agent import (
    Agent,
    AgentStatus,
    AgentVisibility,
    Conversation,
    Message,
    MessageRole,
)
from app.models.agent_run import (
    AgentRun,
    AgentRunInputKind,
    AgentRunMode,
    AgentRunStatus,
)
from app.models.audit_log import AuditLog
from app.models.user import Permission, Role, Team, TeamMember, User
from app.models.workflow import (
    RunStatus,
    TriggerType,
    Workflow,
    WorkflowRun,
    WorkflowStatus,
    WorkflowVisibility,
)
from app.services.colsland_bot import ensure_colsland_bot
from app.services.colsland_bot_orchestration_tools import (
    _clamp_int,
    _compute_wall_time_ms,
    _extract_pause_decision,
    _extract_workflow_inputs_schema,
    _localize_run_error,
    _parse_uuid,
    _truncate_text,
)
from app.services.colsland_bot_platform_tools import (
    build_colsland_bot_platform_tools,
    get_colsland_bot_clearable_platform_tools,
    get_colsland_bot_platform_display_names,
    get_colsland_bot_platform_tool_group,
)
from app.services.tool_context import RuntimeToolIdentity, tool_identity_scope


async def _init_db() -> None:
    await Tortoise.init(
        db_url="sqlite://:memory:",
        modules={"models": ["app.models"]},
    )
    await Tortoise.generate_schemas()


async def _create_user(
    username: str,
    *,
    is_superuser: bool = False,
    permissions: tuple[str, ...] = (),
) -> User:
    user = await User.create(
        id=uuid4(),
        username=username,
        email=f"{username}@example.com",
        hashed_password="x",
        is_active=True,
        is_superuser=is_superuser,
        locale="en",
    )
    if permissions:
        role = await Role.create(
            id=uuid4(),
            name=f"role_{username}_{uuid4().hex[:6]}",
            description="test role",
        )
        for code in permissions:
            perm, _ = await Permission.get_or_create(
                code=code,
                defaults={
                    "id": uuid4(),
                    "scope": code.split(":", 1)[0],
                    "description": code,
                },
            )
            await role.permissions.add(perm)
        await user.roles.add(role)
    return user


def test_orchestration_helpers():
    assert _clamp_int(True, default=5, minimum=1, maximum=10) == 5
    assert _clamp_int("bad", default=5, minimum=1, maximum=10) == 5
    assert _clamp_int(99, default=5, minimum=1, maximum=10) == 10
    assert _truncate_text(None) is None
    assert _compute_wall_time_ms(None, None, None) is None
    assert _compute_wall_time_ms(None, None, object()) is None
    assert (
        _extract_pause_decision(
            SimpleNamespace(mode="variables", values=None, approvals=None)
        )
        is None
    )
    assert (
        _extract_pause_decision(
            SimpleNamespace(
                mode="approval", values={}, approvals=[{"decision": "rejected"}]
            )
        )
        == "rejected"
    )
    assert (
        _extract_pause_decision(
            SimpleNamespace(
                mode="approval", values={}, approvals=[{"decision": "approved"}]
            )
        )
        == "approved"
    )
    assert (
        _extract_pause_decision(
            SimpleNamespace(mode="approval", values={}, approvals=[])
        )
        is None
    )
    assert _localize_run_error(None, lang="zh") is None
    assert _localize_run_error("Approval was rejected", lang="zh") == "审批未通过"
    assert _localize_run_error("Other error", lang="zh") == "Other error"
    assert _truncate_text("short") == "short"
    assert _truncate_text("x" * 300, 10).endswith("…")
    assert _extract_workflow_inputs_schema(None) == []
    assert _extract_workflow_inputs_schema({"nodes": "bad"}) == []
    inputs = _extract_workflow_inputs_schema(
        {
            "nodes": [
                "not-a-dict",
                {"type": "llm", "data": {}},
                {"type": "start", "data": {"parameters": "bad"}},
                {
                    "type": "start",
                    "data": {
                        "parameters": [
                            "bad",
                            {"label": "no name"},
                            {
                                "name": "query",
                                "type": "string",
                                "required": True,
                                "description": "Search query",
                            },
                        ]
                    },
                },
            ]
        }
    )
    assert len(inputs) == 1
    assert inputs[0]["name"] == "query"
    assert inputs[0]["required"] is True

    with pytest.raises(Exception):
        _parse_uuid("not-a-uuid", field_name="workflow_id")
    with pytest.raises(Exception):
        _parse_uuid("", field_name="workflow_id")


@pytest.mark.anyio
async def test_orchestration_rbac_and_workflow_tools():
    await _init_db()
    try:
        alice = await _create_user(
            "alice",
            permissions=("team:read", "workflow:read", "workflow:run"),
        )
        bob = await _create_user(
            "bob",
            permissions=("team:read", "workflow:read", "workflow:run"),
        )
        plain = await _create_user("plain")
        team = await Team.create(id=uuid4(), name="Orch Team")
        await TeamMember.create(id=uuid4(), team=team, user=alice, role="admin")
        await TeamMember.create(id=uuid4(), team=team, user=bob, role="member")

        _, alice_bot = await ensure_colsland_bot(alice)
        _, bob_bot = await ensure_colsland_bot(bob)
        _, plain_bot = await ensure_colsland_bot(plain)

        # RBAC gating & metadata.
        assert (
            get_colsland_bot_platform_tool_group("platform_run_workflow")
            == "Orchestration"
        )
        clearable = get_colsland_bot_clearable_platform_tools()
        assert "platform_list_workflows" in clearable
        assert "platform_get_workflow_run" in clearable
        assert "platform_run_workflow" not in clearable

        en_names = get_colsland_bot_platform_display_names("en")
        zh_names = get_colsland_bot_platform_display_names("zh")
        assert en_names["platform_cancel_agent_run"] == "Cancel Agent Run"
        assert zh_names["platform_cancel_workflow_run"] == "取消工作流运行"

        plain_names = {
            s["function"]["name"]
            for s in await build_colsland_bot_platform_tools(plain_bot, plain.id)
        }
        assert "platform_list_workflows" not in plain_names
        assert "platform_call_agent" not in plain_names

        alice_names = {
            s["function"]["name"]
            for s in await build_colsland_bot_platform_tools(alice_bot, alice.id)
        }
        assert "platform_list_workflows" in alice_names
        assert "platform_run_workflow" in alice_names
        assert "platform_cancel_workflow_run" in alice_names
        assert "platform_call_agent" not in alice_names

        wf_pub = await Workflow.create(
            id=uuid4(),
            team=team,
            name="Daily Digest",
            description="Summarizes updates",
            status=WorkflowStatus.PUBLISHED,
            trigger_type=TriggerType.MANUAL,
            visibility=WorkflowVisibility.TEAM,
            definition={
                "nodes": [
                    {
                        "type": "start",
                        "data": {
                            "variables": [
                                {"name": "topic", "type": "string", "required": True}
                            ]
                        },
                    }
                ]
            },
            created_by=alice,
        )
        wf_draft = await Workflow.create(
            id=uuid4(),
            team=team,
            name="WIP Flow",
            status=WorkflowStatus.DRAFT,
            trigger_type=TriggerType.MANUAL,
            visibility=WorkflowVisibility.TEAM,
            definition={},
            created_by=alice,
        )

        # List workflows (and invalid status error).
        bad_status = json.loads(
            await chat_tools_api.execute_tool_call(
                "platform_list_workflows",
                {"status": "bogus"},
                agent=alice_bot,
                user=alice,
            )
        )
        assert bad_status["field"] == "status"
        assert "allowed_values" in bad_status

        wf_list = json.loads(
            await chat_tools_api.execute_tool_call(
                "platform_list_workflows",
                {"status": "published"},
                agent=alice_bot,
                user=alice,
            )
        )
        assert wf_list["total"] == 1
        assert wf_list["workflows"][0]["id"] == str(wf_pub.id)
        assert wf_list["workflows"][0]["team_id"] == str(team.id)

        # Get workflow details including extracted inputs.
        wf_detail = json.loads(
            await chat_tools_api.execute_tool_call(
                "platform_get_workflow",
                {"workflow_id": str(wf_pub.id)},
                agent=alice_bot,
                user=alice,
            )
        )
        assert wf_detail["inputs"][0]["name"] == "topic"

        # Running a draft workflow is rejected.
        draft_err = json.loads(
            await chat_tools_api.execute_tool_call(
                "platform_run_workflow",
                {"workflow_id": str(wf_draft.id)},
                agent=alice_bot,
                user=alice,
            )
        )
        assert "error" in draft_err

        # Invalid inputs type rejected.
        bad_inputs = json.loads(
            await chat_tools_api.execute_tool_call(
                "platform_run_workflow",
                {"workflow_id": str(wf_pub.id), "inputs": "nope"},
                agent=alice_bot,
                user=alice,
            )
        )
        assert bad_inputs["field"] == "inputs"

        # Running a workflow missing required inputs rejects BEFORE creating a run row.
        missing_req = json.loads(
            await chat_tools_api.execute_tool_call(
                "platform_run_workflow",
                {"workflow_id": str(wf_pub.id), "inputs": {}},
                agent=alice_bot,
                user=alice,
            )
        )
        assert missing_req["missing_fields"] == ["topic"]
        assert await WorkflowRun.filter(workflow_id=wf_pub.id).count() == 0

        # File/image inputs reject plain text strings before creating a run row.
        wf_files = await Workflow.create(
            id=uuid4(),
            team=team,
            name="File Flow",
            status=WorkflowStatus.PUBLISHED,
            trigger_type=TriggerType.MANUAL,
            visibility=WorkflowVisibility.TEAM,
            definition={
                "nodes": [
                    {
                        "type": "start",
                        "data": {
                            "variables": [
                                {"name": "docs", "type": "files", "required": True}
                            ]
                        },
                    }
                ]
            },
            created_by=alice,
        )
        bad_file_str = json.loads(
            await chat_tools_api.execute_tool_call(
                "platform_run_workflow",
                {
                    "workflow_id": str(wf_files.id),
                    "inputs": {"docs": "这是一个文本不是文件"},
                },
                agent=alice_bot,
                user=alice,
            )
        )
        assert bad_file_str["expected_type"] == "files"
        bad_file_elem = json.loads(
            await chat_tools_api.execute_tool_call(
                "platform_run_workflow",
                {"workflow_id": str(wf_files.id), "inputs": {"docs": ["纯文本"]}},
                agent=alice_bot,
                user=alice,
            )
        )
        assert bad_file_elem["expected_type"] == "files"
        assert await WorkflowRun.filter(workflow_id=wf_files.id).count() == 0

        # Valid file list passes pre-validation cleanly.
        with patch("app.tasks.workflow.run_workflow_task.delay"):
            ok_file = json.loads(
                await chat_tools_api.execute_tool_call(
                    "platform_run_workflow",
                    {
                        "workflow_id": str(wf_files.id),
                        "inputs": {"docs": [{"url": "https://example.com/a.png"}]},
                    },
                    agent=alice_bot,
                    user=alice,
                )
            )
        assert ok_file["status"] == "pending"

        # Run published workflow asynchronously + wait_seconds polling completed run.
        with patch("app.tasks.workflow.run_workflow_task.delay") as mock_delay:
            run_resp = json.loads(
                await chat_tools_api.execute_tool_call(
                    "platform_run_workflow",
                    {
                        "workflow_id": str(wf_pub.id),
                        "inputs": {"topic": "AI"},
                        "wait_seconds": 0,
                    },
                    agent=alice_bot,
                    user=alice,
                )
            )
            mock_delay.assert_called_once()
        wf_run_id = run_resp["run_id"]
        assert run_resp["status"] == "pending"

        # wait_seconds returns immediately when terminal.
        async def _fake_delay(**kwargs):
            await WorkflowRun.filter(id=kwargs["run_id"]).update(
                status=RunStatus.SUCCESS, outputs={"summary": "ok"}
            )

        with patch(
            "app.tasks.workflow.run_workflow_task.delay",
            side_effect=lambda **_kw: None,
        ):
            with patch(
                "app.services.colsland_bot_orchestration_tools.asyncio.sleep",
                new=AsyncMock(),
            ):
                done_run = json.loads(
                    await chat_tools_api.execute_tool_call(
                        "platform_run_workflow",
                        {
                            "workflow_id": str(wf_pub.id),
                            "inputs": {"topic": "AI"},
                            "wait_seconds": 1,
                        },
                        agent=alice_bot,
                        user=alice,
                    )
                )
        await WorkflowRun.filter(id=done_run["run_id"]).update(
            status=RunStatus.SUCCESS, outputs={"summary": "done"}
        )

        # Polling hits terminal status cleanly when workflow completes mid-wait.
        pending_wf_run = await WorkflowRun.create(
            id=uuid4(),
            workflow_id=wf_pub.id,
            trigger_type=TriggerType.MANUAL,
            triggered_by_id=alice.id,
            status=RunStatus.PENDING,
        )

        async def _finish_wf_on_sleep(_s):
            await WorkflowRun.filter(id=pending_wf_run.id).update(
                status=RunStatus.SUCCESS, outputs={"summary": "polled"}
            )

        with (
            patch(
                "app.services.colsland_bot_orchestration_tools.workflows_api.run_workflow",
                new=AsyncMock(
                    return_value={"data": {"run_id": str(pending_wf_run.id)}}
                ),
            ),
            patch(
                "app.services.colsland_bot_orchestration_tools.asyncio.sleep",
                side_effect=_finish_wf_on_sleep,
            ),
        ):
            polled_wf = json.loads(
                await chat_tools_api.execute_tool_call(
                    "platform_run_workflow",
                    {
                        "workflow_id": str(wf_pub.id),
                        "inputs": {"topic": "AI"},
                        "wait_seconds": 5,
                    },
                    agent=alice_bot,
                    user=alice,
                )
            )
        assert polled_wf["outputs"] == {"summary": "polled"}

        # Fallback response when run row not yet readable.
        ghost_id = uuid4()
        with patch(
            "app.services.colsland_bot_orchestration_tools.workflows_api.run_workflow",
            new=AsyncMock(return_value={"data": {"run_id": str(ghost_id)}}),
        ):
            ghost_wf = json.loads(
                await chat_tools_api.execute_tool_call(
                    "platform_run_workflow",
                    {
                        "workflow_id": str(wf_pub.id),
                        "inputs": {"topic": "AI"},
                        "wait_seconds": 0,
                    },
                    agent=alice_bot,
                    user=alice,
                )
            )
        assert ghost_wf["run_id"] == str(ghost_id)
        assert ghost_wf["status"] == "pending"

        # Get workflow run by run_id & list recent runs by workflow_id & error cases.
        no_arg = json.loads(
            await chat_tools_api.execute_tool_call(
                "platform_get_workflow_run", {}, agent=alice_bot, user=alice
            )
        )
        assert "error" in no_arg

        missing_run = json.loads(
            await chat_tools_api.execute_tool_call(
                "platform_get_workflow_run",
                {"run_id": str(uuid4())},
                agent=alice_bot,
                user=alice,
            )
        )
        assert "error" in missing_run

        got_run = json.loads(
            await chat_tools_api.execute_tool_call(
                "platform_get_workflow_run",
                {"run_id": done_run["run_id"]},
                agent=alice_bot,
                user=alice,
            )
        )
        assert got_run["outputs"] == {"summary": "done"}

        listed_runs = json.loads(
            await chat_tools_api.execute_tool_call(
                "platform_get_workflow_run",
                {"workflow_id": str(wf_pub.id)},
                agent=alice_bot,
                user=alice,
            )
        )
        assert len(listed_runs["runs"]) == 3

        # Orphaned workflow run (workflow deleted) visible only to initiator/superuser.
        orphan_run = await WorkflowRun.create(
            id=uuid4(),
            workflow_id=None,
            trigger_type=TriggerType.MANUAL,
            triggered_by_id=alice.id,
            status=RunStatus.SUCCESS,
            outputs={"blob": "z" * 9000},
        )
        bob_orphan = json.loads(
            await chat_tools_api.execute_tool_call(
                "platform_get_workflow_run",
                {"run_id": str(orphan_run.id)},
                agent=bob_bot,
                user=bob,
            )
        )
        assert "error" in bob_orphan

        # Shared workflow run belonging to alice is ALSO blocked for bob.
        bob_other_wf = json.loads(
            await chat_tools_api.execute_tool_call(
                "platform_get_workflow_run",
                {"run_id": done_run["run_id"]},
                agent=bob_bot,
                user=bob,
            )
        )
        assert "error" in bob_other_wf

        # Oversized workflow outputs are truncated cleanly.
        trunc_out = json.loads(
            await chat_tools_api.execute_tool_call(
                "platform_get_workflow_run",
                {"run_id": str(orphan_run.id)},
                agent=alice_bot,
                user=alice,
            )
        )
        assert trunc_out["outputs_truncated"] is True
        assert trunc_out["outputs"].endswith("…")

        # Waiting workflow run surfaces pending WorkflowPauseRequest details.
        from app.models.workflow import PauseRequestStatus, WorkflowPauseRequest

        waiting_wf_run = await WorkflowRun.create(
            id=uuid4(),
            workflow_id=wf_pub.id,
            trigger_type=TriggerType.MANUAL,
            triggered_by_id=alice.id,
            status=RunStatus.WAITING,
        )
        pause = await WorkflowPauseRequest.create(
            id=uuid4(),
            run_id=waiting_wf_run.id,
            workflow_id=wf_pub.id,
            node_id="pause-1",
            node_name="Manager Approval",
            mode="approval",
            description="Please approve deployment",
            status=PauseRequestStatus.PENDING,
        )
        waiting_wf_resp = json.loads(
            await chat_tools_api.execute_tool_call(
                "platform_get_workflow_run",
                {"run_id": str(waiting_wf_run.id)},
                agent=alice_bot,
                user=alice,
            )
        )
        assert waiting_wf_resp["waiting_detail"]["pause_request_id"] == str(pause.id)
        assert waiting_wf_resp["waiting_detail"]["mode"] == "approval"
        assert waiting_wf_resp["waiting_detail"]["requires_human_action"] is True

        # Resolved pause request populates pause_history, wall_time_ms, and max_output_chars truncation.
        from datetime import datetime, timedelta, timezone

        t0 = datetime(2026, 12, 27, 9, 0, 0, tzinfo=timezone.utc)
        await WorkflowRun.filter(id=waiting_wf_run.id).update(
            started_at=t0,
            finished_at=t0 + timedelta(seconds=68),
            total_duration_ms=256,
            status=RunStatus.SUCCESS,
            outputs={"text": "x" * 2500},
        )
        await WorkflowPauseRequest.filter(id=pause.id).update(
            status=PauseRequestStatus.SUBMITTED,
            values={"decision": "rejected"},
            comment="LGTM",
            submitted_by_id=alice.id,
            submitted_at=t0 + timedelta(seconds=60),
            approvals=[],
        )
        await WorkflowRun.filter(id=waiting_wf_run.id).update(
            error_message="Approval was rejected",
        )
        alice.locale = "zh"
        detail_with_pause = json.loads(
            await chat_tools_api.execute_tool_call(
                "platform_get_workflow_run",
                {"run_id": str(waiting_wf_run.id), "max_output_chars": 1000},
                agent=alice_bot,
                user=alice,
            )
        )
        alice.locale = "en"
        assert detail_with_pause["outputs_truncated"] is True
        assert detail_with_pause["wall_time_ms"] == 68000
        assert detail_with_pause["total_duration_ms"] == 256
        assert detail_with_pause["pause_history"][0]["comment"] == "LGTM"
        assert detail_with_pause["pause_history"][0]["decision"] == "rejected"
        assert detail_with_pause["pause_history"][0]["submitted_by"] == "alice"
        assert detail_with_pause["error_message"] == "审批未通过"
        assert detail_with_pause["run_url"].endswith(str(waiting_wf_run.id))

        # Wait path with no WorkflowPauseRequest still returns generic waiting_detail.
        bare_waiting = await WorkflowRun.create(
            id=uuid4(),
            workflow_id=wf_pub.id,
            trigger_type=TriggerType.MANUAL,
            triggered_by_id=alice.id,
            status=RunStatus.WAITING,
        )
        bare_waiting_resp = json.loads(
            await chat_tools_api.execute_tool_call(
                "platform_get_workflow_run",
                {"run_id": str(bare_waiting.id)},
                agent=alice_bot,
                user=alice,
            )
        )
        assert bare_waiting_resp["waiting_detail"]["requires_human_action"] is True

        # Cancel already-completed workflow run reports clear reason.
        with patch(
            "app.services.colsland_bot_orchestration_tools.WorkflowOrchestrator.cancel",
            new=AsyncMock(return_value=False),
        ):
            already_done = json.loads(
                await chat_tools_api.execute_tool_call(
                    "platform_cancel_workflow_run",
                    {"run_id": done_run["run_id"]},
                    agent=alice_bot,
                    user=alice,
                )
            )
        assert already_done["cancelled"] is False
        assert already_done["reason"] == "run_already_success"

        # Cancel workflow run: bob CANNOT cancel alice's run; alice CAN cancel her own!
        missing_cancel = json.loads(
            await chat_tools_api.execute_tool_call(
                "platform_cancel_workflow_run",
                {"run_id": str(uuid4())},
                agent=alice_bot,
                user=alice,
            )
        )
        assert "error" in missing_cancel

        bob_cancel = json.loads(
            await chat_tools_api.execute_tool_call(
                "platform_cancel_workflow_run",
                {"run_id": wf_run_id},
                agent=bob_bot,
                user=bob,
            )
        )
        assert "error" in bob_cancel

        with patch(
            "app.services.colsland_bot_orchestration_tools.WorkflowOrchestrator.cancel",
            new=AsyncMock(return_value=True),
        ) as mock_cancel:
            alice_cancel = json.loads(
                await chat_tools_api.execute_tool_call(
                    "platform_cancel_workflow_run",
                    {"run_id": wf_run_id},
                    agent=alice_bot,
                    user=alice,
                )
            )
            mock_cancel.assert_awaited_once_with(wf_run_id)
        assert alice_cancel["cancelled"] is True
        assert await AuditLog.filter(
            action="cancel_workflow_run", resource_id=wf_run_id
        ).exists()
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_orchestration_agent_tools_and_self_cancel_only():
    await _init_db()
    try:
        alice = await _create_user(
            "alice",
            permissions=("team:read", "agent:read", "agent:chat"),
        )
        bob = await _create_user(
            "bob",
            permissions=("team:read", "agent:read", "agent:chat"),
        )
        team = await Team.create(id=uuid4(), name="Agent Team")
        await TeamMember.create(id=uuid4(), team=team, user=alice, role="admin")
        await TeamMember.create(id=uuid4(), team=team, user=bob, role="member")

        _, alice_bot = await ensure_colsland_bot(alice)
        _, bob_bot = await ensure_colsland_bot(bob)

        helper_agent = await Agent.create(
            id=uuid4(),
            team=team,
            name="Analyst",
            description="Data analyst agent",
            status=AgentStatus.PUBLISHED,
            visibility=AgentVisibility.TEAM,
            created_by=alice,
        )
        draft_agent = await Agent.create(
            id=uuid4(),
            team=team,
            name="Draft Helper",
            status=AgentStatus.DRAFT,
            visibility=AgentVisibility.TEAM,
            created_by=alice,
        )

        # List agents excludes Colsland Bots.
        agent_list = json.loads(
            await chat_tools_api.execute_tool_call(
                "platform_list_agents",
                {"status": "published"},
                agent=alice_bot,
                user=alice,
            )
        )
        assert [a["id"] for a in agent_list["agents"]] == [str(helper_agent.id)]
        assert agent_list["agents"][0]["team_id"] == str(team.id)

        # Blank message rejected; recursive Colsland Bot call rejected; draft agent rejected.
        blank_msg = json.loads(
            await chat_tools_api.execute_tool_call(
                "platform_call_agent",
                {"agent_id": str(helper_agent.id), "message": "   "},
                agent=alice_bot,
                user=alice,
            )
        )
        assert blank_msg["field"] == "message"

        rec_call = json.loads(
            await chat_tools_api.execute_tool_call(
                "platform_call_agent",
                {"agent_id": str(alice_bot.id), "message": "hi"},
                agent=alice_bot,
                user=alice,
            )
        )
        assert "error" in rec_call

        draft_call = json.loads(
            await chat_tools_api.execute_tool_call(
                "platform_call_agent",
                {"agent_id": str(draft_agent.id), "message": "hi"},
                agent=alice_bot,
                user=alice,
            )
        )
        assert "error" in draft_call

        # Call published agent (returns completed reply directly when wait_seconds > 0).
        conv = await Conversation.create(
            id=uuid4(),
            agent=helper_agent,
            user=alice,
            title="Subtask",
        )
        reply_msg = await Message.create(
            id=uuid4(),
            conversation=conv,
            role=MessageRole.ASSISTANT,
            content="Analysis complete: revenue up 12%.",
        )
        completed_run = await AgentRun.create(
            id=uuid4(),
            agent=helper_agent,
            conversation=conv,
            user=alice,
            mode=AgentRunMode.SEND,
            status=AgentRunStatus.COMPLETED,
            canonical_message_id=reply_msg.id,
        )
        fake_sub = SimpleNamespace(run_id=completed_run.id, conversation_id=conv.id)
        with patch(
            "app.services.colsland_bot_orchestration_tools.submit_chat_run",
            new=AsyncMock(return_value=fake_sub),
        ):
            call_res = json.loads(
                await chat_tools_api.execute_tool_call(
                    "platform_call_agent",
                    {
                        "agent_id": str(helper_agent.id),
                        "message": "Analyze Q4",
                        "wait_seconds": 5,
                    },
                    agent=alice_bot,
                    user=alice,
                )
            )
        assert call_res["status"] == "completed"
        assert call_res["reply"] == "Analysis complete: revenue up 12%."

        # Polling agent run transitions queued -> completed; timeout returns queued; missing row fallback.
        polling_run = await AgentRun.create(
            id=uuid4(),
            agent=helper_agent,
            conversation=conv,
            user=alice,
            mode=AgentRunMode.SEND,
            status=AgentRunStatus.QUEUED,
        )

        async def _finish_agent_on_sleep(_s):
            await AgentRun.filter(id=polling_run.id).update(
                status=AgentRunStatus.COMPLETED,
                canonical_message_id=reply_msg.id,
            )

        with (
            patch(
                "app.services.colsland_bot_orchestration_tools.submit_chat_run",
                new=AsyncMock(
                    return_value=SimpleNamespace(
                        run_id=polling_run.id, conversation_id=conv.id
                    )
                ),
            ),
            patch(
                "app.services.colsland_bot_orchestration_tools.asyncio.sleep",
                side_effect=_finish_agent_on_sleep,
            ),
        ):
            polled_agent = json.loads(
                await chat_tools_api.execute_tool_call(
                    "platform_call_agent",
                    {
                        "agent_id": str(helper_agent.id),
                        "message": "Poll me",
                        "wait_seconds": 5,
                    },
                    agent=alice_bot,
                    user=alice,
                )
            )
        assert polled_agent["status"] == "completed"

        ghost_agent_id = uuid4()
        with patch(
            "app.services.colsland_bot_orchestration_tools.submit_chat_run",
            new=AsyncMock(
                return_value=SimpleNamespace(
                    run_id=ghost_agent_id, conversation_id=conv.id
                )
            ),
        ):
            ghost_agent = json.loads(
                await chat_tools_api.execute_tool_call(
                    "platform_call_agent",
                    {"agent_id": str(helper_agent.id), "message": "Ghost"},
                    agent=alice_bot,
                    user=alice,
                )
            )
        assert ghost_agent["status"] == "queued"
        assert ghost_agent["run_id"] == str(ghost_agent_id)

        # Get agent run: owner succeeds; bob denied; missing 404; Colsland Bot run denied.
        got = json.loads(
            await chat_tools_api.execute_tool_call(
                "platform_get_agent_run",
                {"run_id": str(completed_run.id)},
                agent=alice_bot,
                user=alice,
            )
        )
        assert got["reply"] == "Analysis complete: revenue up 12%."

        bob_get = json.loads(
            await chat_tools_api.execute_tool_call(
                "platform_get_agent_run",
                {"run_id": str(completed_run.id)},
                agent=bob_bot,
                user=bob,
            )
        )
        assert "error" in bob_get

        missing_get = json.loads(
            await chat_tools_api.execute_tool_call(
                "platform_get_agent_run",
                {"run_id": str(uuid4())},
                agent=alice_bot,
                user=alice,
            )
        )
        assert missing_get["error"] == "Agent run not found"

        bot_conv = await Conversation.create(
            id=uuid4(), agent=alice_bot, user=alice, title="Bot conv"
        )
        bot_run = await AgentRun.create(
            id=uuid4(),
            agent=alice_bot,
            conversation=bot_conv,
            user=alice,
            mode=AgentRunMode.SEND,
            status=AgentRunStatus.RUNNING,
        )
        bot_get = json.loads(
            await chat_tools_api.execute_tool_call(
                "platform_get_agent_run",
                {"run_id": str(bot_run.id)},
                agent=alice_bot,
                user=alice,
            )
        )
        assert "error" in bot_get

        # Cancel agent run: self-active denied, bot run denied, bob denied, missing 404.
        with tool_identity_scope(
            RuntimeToolIdentity(run_id=bot_run.id, tool_call_id="self-cancel")
        ):
            self_err = json.loads(
                await chat_tools_api.execute_tool_call(
                    "platform_cancel_agent_run",
                    {"run_id": str(bot_run.id)},
                    agent=alice_bot,
                    user=alice,
                )
            )
        assert "error" in self_err

        bot_cancel_err = json.loads(
            await chat_tools_api.execute_tool_call(
                "platform_cancel_agent_run",
                {"run_id": str(bot_run.id)},
                agent=alice_bot,
                user=alice,
            )
        )
        assert "error" in bot_cancel_err

        missing_cancel = json.loads(
            await chat_tools_api.execute_tool_call(
                "platform_cancel_agent_run",
                {"run_id": str(uuid4())},
                agent=alice_bot,
                user=alice,
            )
        )
        assert "error" in missing_cancel

        # Cancel QUEUED, WAITING, and RUNNING runs started by alice.
        for status_val, patch_target in (
            (AgentRunStatus.QUEUED, "stop_queued_run"),
            (AgentRunStatus.WAITING, "stop_waiting_run"),
            (AgentRunStatus.RUNNING, "transition_run_if_status"),
        ):
            r = await AgentRun.create(
                id=uuid4(),
                agent=helper_agent,
                conversation=conv,
                user=alice,
                mode=AgentRunMode.SEND,
                status=status_val,
                celery_task_id="task-q"
                if status_val == AgentRunStatus.QUEUED
                else None,
            )
            bob_c = json.loads(
                await chat_tools_api.execute_tool_call(
                    "platform_cancel_agent_run",
                    {"run_id": str(r.id)},
                    agent=bob_bot,
                    user=bob,
                )
            )
            assert "error" in bob_c

            revoke = Mock()
            with (
                patch(
                    f"app.services.colsland_bot_orchestration_tools.{patch_target}",
                    new=AsyncMock(return_value=r),
                ) as mock_stop,
                patch(
                    "app.services.colsland_bot_orchestration_tools.enqueue_input",
                    new=AsyncMock(),
                ) as enqueue_mock,
                patch(
                    "app.core.celery.celery_app",
                    new=SimpleNamespace(control=SimpleNamespace(revoke=revoke)),
                ),
            ):
                c_res = json.loads(
                    await chat_tools_api.execute_tool_call(
                        "platform_cancel_agent_run",
                        {"run_id": str(r.id)},
                        agent=alice_bot,
                        user=alice,
                    )
                )
                mock_stop.assert_awaited_once()
                if status_val == AgentRunStatus.RUNNING:
                    enqueue_mock.assert_awaited_once_with(
                        run_id=r.id, kind=AgentRunInputKind.STOP
                    )
                else:
                    enqueue_mock.assert_not_awaited()
                if status_val == AgentRunStatus.QUEUED:
                    revoke.assert_called_once_with("task-q", terminate=True)
                else:
                    revoke.assert_not_called()
            assert c_res["cancelled"] is True
        assert await AuditLog.filter(action="cancel_agent_run").count() == 3

        # stop_* returning None means the run raced to another state: not cancelled.
        for status_val, patch_target, reason in (
            (AgentRunStatus.QUEUED, "stop_queued_run", "run_already_queued"),
            (AgentRunStatus.WAITING, "stop_waiting_run", "run_already_waiting"),
        ):
            raced = await AgentRun.create(
                id=uuid4(),
                agent=helper_agent,
                conversation=conv,
                user=alice,
                mode=AgentRunMode.SEND,
                status=status_val,
            )
            with (
                patch(
                    f"app.services.colsland_bot_orchestration_tools.{patch_target}",
                    new=AsyncMock(return_value=None),
                ),
                patch(
                    "app.services.colsland_bot_orchestration_tools.enqueue_input",
                    new=AsyncMock(),
                ) as enqueue_mock,
            ):
                raced_res = json.loads(
                    await chat_tools_api.execute_tool_call(
                        "platform_cancel_agent_run",
                        {"run_id": str(raced.id)},
                        agent=alice_bot,
                        user=alice,
                    )
                )
                enqueue_mock.assert_not_awaited()
            assert raced_res["cancelled"] is False
            assert raced_res["reason"] == reason

        # RUNNING transition losing the race is not cancelled and enqueues no STOP.
        raced_running = await AgentRun.create(
            id=uuid4(),
            agent=helper_agent,
            conversation=conv,
            user=alice,
            mode=AgentRunMode.SEND,
            status=AgentRunStatus.RUNNING,
        )
        with (
            patch(
                "app.services.colsland_bot_orchestration_tools.transition_run_if_status",
                new=AsyncMock(return_value=None),
            ),
            patch(
                "app.services.colsland_bot_orchestration_tools.enqueue_input",
                new=AsyncMock(),
            ) as enqueue_mock,
        ):
            raced_running_res = json.loads(
                await chat_tools_api.execute_tool_call(
                    "platform_cancel_agent_run",
                    {"run_id": str(raced_running.id)},
                    agent=alice_bot,
                    user=alice,
                )
            )
            enqueue_mock.assert_not_awaited()
        assert raced_running_res["cancelled"] is False
        assert raced_running_res["reason"] == "run_already_running"

        # A run already in STOPPING still receives the STOP input.
        already_stopping = await AgentRun.create(
            id=uuid4(),
            agent=helper_agent,
            conversation=conv,
            user=alice,
            mode=AgentRunMode.SEND,
            status=AgentRunStatus.STOPPING,
        )
        with patch(
            "app.services.colsland_bot_orchestration_tools.enqueue_input",
            new=AsyncMock(),
        ) as enqueue_mock:
            stopping_res = json.loads(
                await chat_tools_api.execute_tool_call(
                    "platform_cancel_agent_run",
                    {"run_id": str(already_stopping.id)},
                    agent=alice_bot,
                    user=alice,
                )
            )
            enqueue_mock.assert_awaited_once_with(
                run_id=already_stopping.id, kind=AgentRunInputKind.STOP
            )
        assert stopping_res["cancelled"] is True

        # Queued revoke failures do not undo the cancelled state.
        queued_revoke_fail = await AgentRun.create(
            id=uuid4(),
            agent=helper_agent,
            conversation=conv,
            user=alice,
            mode=AgentRunMode.SEND,
            status=AgentRunStatus.QUEUED,
            celery_task_id="task-unreachable",
        )
        with (
            patch(
                "app.services.colsland_bot_orchestration_tools.stop_queued_run",
                new=AsyncMock(return_value=queued_revoke_fail),
            ),
            patch(
                "app.core.celery.celery_app",
                new=SimpleNamespace(
                    control=SimpleNamespace(
                        revoke=Mock(side_effect=RuntimeError("broker down"))
                    )
                ),
            ),
        ):
            revoke_fail_res = json.loads(
                await chat_tools_api.execute_tool_call(
                    "platform_cancel_agent_run",
                    {"run_id": str(queued_revoke_fail.id)},
                    agent=alice_bot,
                    user=alice,
                )
            )
        assert revoke_fail_res["cancelled"] is True

        # Stopped AgentRun separates partial_reply from reply.
        stopped_msg = await Message.create(
            id=uuid4(),
            conversation=conv,
            role=MessageRole.ASSISTANT,
            content="Partial draft before stop",
        )
        stopped_run = await AgentRun.create(
            id=uuid4(),
            agent=helper_agent,
            conversation=conv,
            user=alice,
            mode=AgentRunMode.SEND,
            status=AgentRunStatus.STOPPED,
            canonical_message_id=stopped_msg.id,
        )
        stopped_resp = json.loads(
            await chat_tools_api.execute_tool_call(
                "platform_get_agent_run",
                {"run_id": str(stopped_run.id)},
                agent=alice_bot,
                user=alice,
            )
        )
        assert stopped_resp["reply"] is None
        assert stopped_resp["partial_reply"] == "Partial draft before stop"

        # Waiting AgentRun surfaces structured waiting_detail.
        waiting_agent_run = await AgentRun.create(
            id=uuid4(),
            agent=helper_agent,
            conversation=conv,
            user=alice,
            mode=AgentRunMode.SEND,
            status=AgentRunStatus.WAITING,
            pending_tool_name="colsland_delete_document",
            pending_tool_input={
                "interaction_kind": "tool_approval",
                "execution_id": str(uuid4()),
            },
        )
        waiting_agent_resp = json.loads(
            await chat_tools_api.execute_tool_call(
                "platform_get_agent_run",
                {"run_id": str(waiting_agent_run.id)},
                agent=alice_bot,
                user=alice,
            )
        )
        assert (
            waiting_agent_resp["waiting_detail"]["interaction_kind"] == "tool_approval"
        )
        assert waiting_agent_resp["waiting_detail"]["requires_human_action"] is True

        # Cancel already-completed AgentRun reports explicit reason.
        cancel_done_agent = json.loads(
            await chat_tools_api.execute_tool_call(
                "platform_cancel_agent_run",
                {"run_id": str(completed_run.id)},
                agent=alice_bot,
                user=alice,
            )
        )
        assert cancel_done_agent["cancelled"] is False
        assert cancel_done_agent["reason"] == "run_already_completed"
    finally:
        await Tortoise.close_connections()
