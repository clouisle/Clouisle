from __future__ import annotations

import json
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import pytest
from tortoise import Tortoise

from app.llm.tools.interaction import ToolInteractionRequest
from app.models.asset import Asset, AssetSource
from app.models.colsland import Project, ProjectAsset, ProjectAssetFolder, Todo
from app.models.knowledge_base import KnowledgeBase, KnowledgeBaseVisibility
from app.models.observability import ObservabilityAlertEvent
from app.models.tool_approval import ToolApprovalRequest, ToolExecution
from app.models.user import Permission, Role, Team, TeamMember, User
from app.models.workflow import Workflow, WorkflowStatus
from app.schemas.team import TeamMemberRole
from app.schemas.tool_approval import (
    ApprovalRequestStatus,
    ApprovalVote,
    ToolExecutionStatus,
)
from app.services import tool_approvals
from app.services.colsland_bot import ensure_colsland_bot
from app.services.colsland_bot_platform_tools import (
    build_colsland_bot_platform_tools,
    execute_colsland_bot_platform_tool,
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


async def _approve_and_resume(
    tool_name: str, args: dict, *, agent, user, call_id: str
) -> dict:
    identity = RuntimeToolIdentity(
        run_kind="agent",
        run_id=uuid4(),
        tool_call_id=call_id,
        entrypoint="agent_chat",
        interactive=True,
    )
    with tool_identity_scope(identity):
        paused = await execute_colsland_bot_platform_tool(
            tool_name, args, agent=agent, user=user
        )
    assert isinstance(paused, ToolInteractionRequest)
    execution_id = paused.arguments["execution_id"]
    req_row = await ToolApprovalRequest.filter(
        execution_id=execution_id, status=ApprovalRequestStatus.PENDING
    ).first()
    assert req_row is not None
    await tool_approvals.decide_approval(
        req_row.id,
        user,
        decision=ApprovalVote.APPROVE,
        reason="ok",
        idempotency_key=f"approve-{call_id}",
    )
    with tool_identity_scope(identity):
        resumed = json.loads(
            await execute_colsland_bot_platform_tool(
                tool_name, {}, agent=agent, user=user
            )
        )
    execution = await ToolExecution.get(id=execution_id)
    assert execution.status == ToolExecutionStatus.SUCCEEDED
    return resumed


@pytest.mark.anyio
async def test_ops_tools_full_lifecycle():
    await _init_db()
    try:
        admin = await _create_user(
            "admin_ops",
            is_superuser=True,
            permissions=(
                "admin:dashboard:access",
                "admin:observability:manage",
                "workflow:read",
                "workflow:update",
                "project:update",
                "project:read",
                "kb:update",
            ),
        )
        team = await Team.create(id=uuid4(), name="Ops Team", owner=admin)
        await TeamMember.create(team=team, user=admin, role=TeamMemberRole.ADMIN)
        _, bot = await ensure_colsland_bot(admin)

        schemas = await build_colsland_bot_platform_tools(bot, admin.id)
        names = {s["function"]["name"] for s in schemas}
        expected = {
            "admin_get_observability_summary",
            "admin_list_observability_runs",
            "admin_list_alerts",
            "admin_acknowledge_alert",
            "platform_list_workflow_versions",
            "platform_diff_workflow_versions",
            "platform_rollback_workflow_version",
            "colsland_move_project_asset",
            "colsland_delete_project_asset",
            "colsland_list_todo_assignees",
            "colsland_get_todo",
            "platform_add_kb_url_document",
        }
        assert expected.issubset(names)

        # 1-4. Observability summary, runs, alerts, acknowledge (approval)
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "admin_get_observability_summary",
                {"period": "bad"},
                agent=bot,
                user=admin,
            )
        )
        with patch(
            "app.services.colsland_bot_ops_tools.obs_service.summary",
            new=AsyncMock(return_value={"error_rate": 0.1234567, "runs": 10}),
        ):
            summary = json.loads(
                await execute_colsland_bot_platform_tool(
                    "admin_get_observability_summary",
                    {"period": "1h", "team_id": str(team.id)},
                    agent=bot,
                    user=admin,
                )
            )
        assert summary["error_rate"] == 0.1235

        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "admin_list_observability_runs",
                {"period": "bad"},
                agent=bot,
                user=admin,
            )
        )
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "admin_list_observability_runs",
                {"source": "bad"},
                agent=bot,
                user=admin,
            )
        )
        with patch(
            "app.services.colsland_bot_ops_tools.obs_service.list_runs",
            new=AsyncMock(return_value={"items": [{"run_id": "r1"}], "next_cursor": "c2"}),
        ):
            runs = json.loads(
                await execute_colsland_bot_platform_tool(
                    "admin_list_observability_runs",
                    {"period": "24h", "source": "agent", "limit": "bad"},
                    agent=bot,
                    user=admin,
                )
            )
        assert runs["next_cursor"] == "c2"

        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "admin_list_alerts",
                {"status": "bad"},
                agent=bot,
                user=admin,
            )
        )
        with patch(
            "app.services.colsland_bot_ops_tools.obs_service.list_alerts",
            new=AsyncMock(return_value={"items": [], "next_cursor": None}),
        ):
            alerts = json.loads(
                await execute_colsland_bot_platform_tool(
                    "admin_list_alerts",
                    {"status": "active", "limit": 5},
                    agent=bot,
                    user=admin,
                )
            )
        assert alerts["items"] == []

        alert = await ObservabilityAlertEvent.create(
            id=uuid4(),
            rule_id="high_error_rate",
            kind="error_rate",
            severity="warning",
            status="active",
            title="Error spike",
            detail="Spike detected",
            opened_at=datetime.now(timezone.utc),
        )
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "admin_acknowledge_alert",
                {"alert_id": str(uuid4())},
                agent=bot,
                user=admin,
            )
        )
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "admin_acknowledge_alert",
                {"alert_id": "bad"},
                agent=bot,
                user=admin,
            )
        )
        acked = await _approve_and_resume(
            "admin_acknowledge_alert",
            {"alert_id": str(alert.id)},
            agent=bot,
            user=admin,
            call_id="ack-alert-1",
        )
        assert acked["id"] == str(alert.id)

        # Cover race when alert is resolved between approval and execution
        with patch(
            "app.services.colsland_bot_ops_tools.obs_service.acknowledge_alert",
            new=AsyncMock(return_value=None),
        ):
            assert "error" in json.loads(
                await execute_colsland_bot_platform_tool(
                    "admin_acknowledge_alert",
                    {"alert_id": str(alert.id)},
                    agent=bot,
                    user=admin,
                )
            )

        # 5-7. Workflow versions list, diff, rollback (approval)
        wf = await Workflow.create(
            id=uuid4(),
            team=team,
            created_by=admin,
            name="Versioned WF",
            status=WorkflowStatus.DRAFT,
            definition={"nodes": [], "edges": []},
        )
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_list_workflow_versions",
                {"workflow_id": str(wf.id), "status": "nope"},
                agent=bot,
                user=admin,
            )
        )
        fake_v1 = SimpleNamespace(to_dict=lambda: {"version_id": "v1"})
        fake_v2 = SimpleNamespace(to_dict=lambda: {"version_id": "v2"})
        fake_mgr = MagicMock()
        fake_mgr.get_history = AsyncMock(return_value=[fake_v1, fake_v2])
        with patch(
            "app.services.colsland_bot_ops_tools.get_version_manager",
            return_value=fake_mgr,
        ):
            vers = json.loads(
                await execute_colsland_bot_platform_tool(
                    "platform_list_workflow_versions",
                    {"workflow_id": str(wf.id), "limit": 1, "offset": 0, "status": "draft"},
                    agent=bot,
                    user=admin,
                )
            )
        assert vers["has_more"] is True
        assert vers["next_offset"] == 1
        assert vers["versions"][0]["version_id"] == "v1"

        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_diff_workflow_versions",
                {"workflow_id": str(wf.id), "from_version": "", "to_version": "v2"},
                agent=bot,
                user=admin,
            )
        )
        with patch(
            "app.services.colsland_bot_ops_tools.wf_versions_api.get_version_diff",
            new=AsyncMock(return_value={"from_version": "v1", "to_version": "v2", "diff": {"added": []}}),
        ):
            diff = json.loads(
                await execute_colsland_bot_platform_tool(
                    "platform_diff_workflow_versions",
                    {"workflow_id": str(wf.id), "from_version": "v1", "to_version": "v2"},
                    agent=bot,
                    user=admin,
                )
            )
        assert diff["from_version"] == "v1"

        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_rollback_workflow_version",
                {"workflow_id": str(wf.id), "version_id": "   "},
                agent=bot,
                user=admin,
            )
        )
        with patch(
            "app.services.colsland_bot_ops_tools.wf_versions_api.rollback_version",
            new=AsyncMock(return_value=SimpleNamespace(model_dump=lambda: {"success": True, "new_version_id": "v3"})),
        ):
            rb = await _approve_and_resume(
                "platform_rollback_workflow_version",
                {"workflow_id": str(wf.id), "version_id": "v1", "create_backup": True},
                agent=bot,
                user=admin,
                call_id="wf-rb-1",
            )
        assert rb["new_version_id"] == "v3"

        # 8-11. Colsland project asset move/delete (approval) + todo assignees/get
        project = await Project.create(
            id=uuid4(), name="Ops Proj", owner=admin, team=team
        )
        folder = await ProjectAssetFolder.create(
            id=uuid4(), project=project, name="Docs", created_by=admin
        )
        raw_asset = await Asset.create(
            id=uuid4(),
            team=team,
            created_by=admin,
            storage_key=f"ops/{uuid4().hex}.txt",
            original_filename="note.txt",
            display_filename="note.txt",
            content_type="text/plain",
            size=10,
            checksum="abc123",
            source=AssetSource.UPLOAD,
        )
        link = await ProjectAsset.create(
            id=uuid4(), project=project, asset=raw_asset, added_by=admin
        )
        moved = json.loads(
            await execute_colsland_bot_platform_tool(
                "colsland_move_project_asset",
                {
                    "project_id": str(project.id),
                    "asset_id": str(link.id),
                    "folder_id": str(folder.id),
                },
                agent=bot,
                user=admin,
            )
        )
        assert moved["folder_id"] == str(folder.id)

        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "colsland_delete_project_asset",
                {"project_id": str(project.id), "asset_id": str(uuid4())},
                agent=bot,
                user=admin,
            )
        )
        deleted = await _approve_and_resume(
            "colsland_delete_project_asset",
            {"project_id": str(project.id), "asset_id": str(link.id)},
            agent=bot,
            user=admin,
            call_id="del-asset-1",
        )
        assert deleted["success"] is True

        assignees = json.loads(
            await execute_colsland_bot_platform_tool(
                "colsland_list_todo_assignees", {}, agent=bot, user=admin
            )
        )
        assert assignees["total"] >= 1

        todo = await Todo.create(
            id=uuid4(), title="Check alerts", creator=admin, assignee=admin
        )
        todo_detail = json.loads(
            await execute_colsland_bot_platform_tool(
                "colsland_get_todo", {"todo_id": str(todo.id)}, agent=bot, user=admin
            )
        )
        assert todo_detail["title"] == "Check alerts"

        # 12. KB URL document ingestion
        kb = await KnowledgeBase.create(
            id=uuid4(),
            team=team,
            created_by=admin,
            name="Ops KB",
            visibility=KnowledgeBaseVisibility.TEAM,
        )
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_add_kb_url_document",
                {"kb_id": str(kb.id), "name": "", "source_url": "https://example.com"},
                agent=bot,
                user=admin,
            )
        )
        with patch(
            "app.api.v1.endpoints.knowledge_bases.add_url_document",
            new=AsyncMock(
                return_value={
                    "data": {"id": str(uuid4()), "name": "Example", "doc_type": "url", "status": "pending"}
                }
            ),
        ):
            url_doc = json.loads(
                await execute_colsland_bot_platform_tool(
                    "platform_add_kb_url_document",
                    {
                        "kb_id": str(kb.id),
                        "name": "Example",
                        "source_url": "https://example.com/guide",
                    },
                    agent=bot,
                    user=admin,
                )
            )
        assert url_doc["doc_type"] == "url"
    finally:
        await Tortoise.close_connections()
