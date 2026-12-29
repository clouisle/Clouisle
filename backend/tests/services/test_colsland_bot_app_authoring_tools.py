from __future__ import annotations

import json
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import pytest
from tortoise import Tortoise

from app.llm.tools.interaction import ToolInteractionRequest
from app.models.agent import Agent, AgentStatus
from app.models.tool_approval import ToolApprovalRequest, ToolExecution
from app.models.user import Permission, Role, Team, TeamMember, User
from app.models.workflow import Workflow, WorkflowStatus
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
    get_colsland_bot_clearable_platform_tools,
    get_colsland_bot_platform_tool_group,
    is_colsland_bot_platform_tool,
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
    tool_name: str,
    args: dict,
    *,
    agent,
    user,
    call_id: str,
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
        execution_id=execution_id,
        status=ApprovalRequestStatus.PENDING,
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
async def test_agent_authoring_lifecycle_and_bot_protection():
    await _init_db()
    try:
        owner = await _create_user(
            "owner",
            permissions=(
                "team:read",
                "agent:read",
                "agent:update",
                "agent:publish",
                "agent:delete",
            ),
        )
        _, owner_bot = await ensure_colsland_bot(owner)
        team = await Team.create(
            id=uuid4(), name="App Team", description="", owner=owner
        )
        await TeamMember.create(id=uuid4(), team=team, user=owner, role="owner")

        assert is_colsland_bot_platform_tool("platform_create_agent") is True
        assert (
            get_colsland_bot_platform_tool_group("platform_create_agent")
            == "AppAuthoring"
        )
        clearable = get_colsland_bot_clearable_platform_tools()
        assert "platform_get_agent" in clearable
        assert "platform_inspect_workflow_nodes" in clearable
        schemas = await build_colsland_bot_platform_tools(owner_bot, owner.id)
        schema_names = {s["function"]["name"] for s in schemas}
        assert "platform_create_agent" in schema_names
        assert "platform_delete_workflow" not in schema_names

        # Personal Colsland Bot is strictly protected from authoring tools.
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_get_agent",
                {"agent_id": str(owner_bot.id)},
                agent=owner_bot,
                user=owner,
            )
        )
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_update_agent",
                {"agent_id": str(owner_bot.id), "name": "Hacked"},
                agent=owner_bot,
                user=owner,
            )
        )

        # Validation edges on create.
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_create_agent",
                {"team_id": "bad", "name": "A"},
                agent=owner_bot,
                user=owner,
            )
        )
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_create_agent",
                {"team_id": str(team.id), "name": "   "},
                agent=owner_bot,
                user=owner,
            )
        )
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_create_agent",
                {"team_id": str(team.id), "name": "A", "visibility": "bad"},
                agent=owner_bot,
                user=owner,
            )
        )
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_create_agent",
                {"team_id": str(team.id), "name": "A", "rag_mode": "bad"},
                agent=owner_bot,
                user=owner,
            )
        )

        # Create draft agent.
        created = json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_create_agent",
                {
                    "team_id": str(team.id),
                    "name": "QA Agent",
                    "description": "d",
                    "system_prompt": "Be helpful",
                    "max_iterations": True,
                    "enable_memory": True,
                    "enable_attachments": True,
                    "enable_user_input_request": True,
                    "tools_config": [{"type": "builtin", "name": "web_search"}],
                },
                agent=owner_bot,
                user=owner,
            )
        )
        assert created["success"] is True
        assert created["status"] == AgentStatus.DRAFT.value
        assert created["agent_id"] == created["id"]
        assert "next_action_hint" in created
        agent_id = created["id"]

        # Get & update agent.
        assert (
            json.loads(
                await execute_colsland_bot_platform_tool(
                    "platform_get_agent",
                    {"agent_id": agent_id},
                    agent=owner_bot,
                    user=owner,
                )
            )["name"]
            == "QA Agent"
        )

        updated = json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_update_agent",
                {
                    "agent_id": agent_id,
                    "name": "QA Agent v2",
                    "description": "updated",
                    "icon": "🤖",
                    "system_prompt": "Updated prompt",
                    "max_iterations": 10,
                    "visibility": "team",
                    "rag_mode": "auto",
                    "enable_memory": False,
                    "tools_config": [],
                    "model_id": None,
                    "knowledge_base_ids": [],
                },
                agent=owner_bot,
                user=owner,
            )
        )
        assert updated["success"] is True
        assert updated["name"] == "QA Agent v2"
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_update_agent",
                {"agent_id": agent_id, "name": "   "},
                agent=owner_bot,
                user=owner,
            )
        )
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_update_agent",
                {"agent_id": agent_id, "visibility": "bad"},
                agent=owner_bot,
                user=owner,
            )
        )
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_update_agent",
                {"agent_id": agent_id, "rag_mode": "bad"},
                agent=owner_bot,
                user=owner,
            )
        )
        assert (
            json.loads(
                await execute_colsland_bot_platform_tool(
                    "platform_update_agent",
                    {"agent_id": agent_id},
                    agent=owner_bot,
                    user=owner,
                )
            )["changed"]
            == []
        )

        # Duplicate agent.
        dup = json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_duplicate_agent",
                {"agent_id": agent_id},
                agent=owner_bot,
                user=owner,
            )
        )
        assert dup["success"] is True
        assert dup["status"] == AgentStatus.DRAFT.value

        # Publish / unpublish / delete via approval.
        pub = await _approve_and_resume(
            "platform_publish_agent",
            {"agent_id": agent_id},
            agent=owner_bot,
            user=owner,
            call_id="pub-ag-1",
        )
        assert pub["status"] == AgentStatus.PUBLISHED.value

        unpub = await _approve_and_resume(
            "platform_unpublish_agent",
            {"agent_id": agent_id},
            agent=owner_bot,
            user=owner,
            call_id="unpub-ag-1",
        )
        assert unpub["status"] == AgentStatus.DRAFT.value

        deleted = await _approve_and_resume(
            "platform_delete_agent",
            {"agent_id": agent_id},
            agent=owner_bot,
            user=owner,
            call_id="del-ag-1",
        )
        assert deleted["success"] is True
        assert await Agent.get_or_none(id=agent_id) is None
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_workflow_authoring_lifecycle_and_validation():
    await _init_db()
    try:
        owner = await _create_user(
            "owner",
            permissions=(
                "team:read",
                "workflow:read",
                "workflow:update",
                "workflow:publish",
                "workflow:delete",
            ),
        )
        _, owner_bot = await ensure_colsland_bot(owner)
        team = await Team.create(
            id=uuid4(), name="WF Team", description="", owner=owner
        )
        await TeamMember.create(id=uuid4(), team=team, user=owner, role="owner")

        # Validation edges on create.
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_create_workflow",
                {"team_id": str(team.id), "name": "   "},
                agent=owner_bot,
                user=owner,
            )
        )
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_create_workflow",
                {"team_id": str(team.id), "name": "WF", "visibility": "bad"},
                agent=owner_bot,
                user=owner,
            )
        )

        # Create blank workflow.
        created = json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_create_workflow",
                {"team_id": str(team.id), "name": "Blank WF", "description": "d"},
                agent=owner_bot,
                user=owner,
            )
        )
        assert created["success"] is True
        assert created["workflow_id"] == created["id"]
        wf_id = created["id"]

        # Empty workflow fails static validation & cannot be published.
        inspected = json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_inspect_workflow_nodes",
                {"workflow_id": wf_id},
                agent=owner_bot,
                user=owner,
            )
        )
        assert inspected["valid"] is False
        assert inspected["validation_errors"]
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_publish_workflow",
                {"workflow_id": wf_id},
                agent=owner_bot,
                user=owner,
            )
        )

        # Update metadata.
        updated_meta = json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_update_workflow_meta",
                {
                    "workflow_id": wf_id,
                    "name": "Blank WF v2",
                    "description": "new desc",
                    "visibility": "team",
                    "trigger_type": "manual",
                    "variables": [{"name": "query", "type": "string"}],
                },
                agent=owner_bot,
                user=owner,
            )
        )
        assert updated_meta["success"] is True
        assert updated_meta["name"] == "Blank WF v2"
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_update_workflow_meta",
                {"workflow_id": wf_id, "name": "   "},
                agent=owner_bot,
                user=owner,
            )
        )
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_update_workflow_meta",
                {"workflow_id": wf_id, "visibility": "bad"},
                agent=owner_bot,
                user=owner,
            )
        )
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_update_workflow_meta",
                {"workflow_id": wf_id, "trigger_type": "bad"},
                agent=owner_bot,
                user=owner,
            )
        )
        assert (
            json.loads(
                await execute_colsland_bot_platform_tool(
                    "platform_update_workflow_meta",
                    {"workflow_id": wf_id},
                    agent=owner_bot,
                    user=owner,
                )
            )["changed"]
            == []
        )

        # Real (unmocked) ExecutionPlan.from_workflow validates user_input -> answer graphs.
        real_graph_def = {
            "nodes": [
                {
                    "id": "user_input-1",
                    "type": "user_input",
                    "data": {"label": "Start", "config": {}},
                },
                {
                    "id": "answer-1",
                    "type": "answer",
                    "data": {"label": "Answer", "config": {}},
                },
            ],
            "edges": [{"id": "e1", "source": "user_input-1", "target": "answer-1"}],
        }
        await Workflow.filter(id=wf_id).update(definition=real_graph_def)
        real_inspected = json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_inspect_workflow_nodes",
                {"workflow_id": wf_id},
                agent=owner_bot,
                user=owner,
            )
        )
        assert real_inspected["valid"] is True
        assert real_inspected["validation_errors"] == []

        # Seed a valid start->end graph and test node inspection, clone, node update, publish, delete.
        valid_def = {
            "nodes": [
                {
                    "id": "n_start",
                    "type": "start",
                    "data": {"label": "Start", "config": {}},
                },
                {
                    "id": "n_end",
                    "type": "answer",
                    "data": {"label": "Answer", "config": {}},
                },
            ],
            "edges": [{"id": "e1", "source": "n_start", "target": "n_end"}],
        }
        await Workflow.filter(id=wf_id).update(definition=valid_def)

        cloned = json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_create_workflow",
                {
                    "team_id": str(team.id),
                    "name": "Cloned WF",
                    "source_workflow_id": wf_id,
                },
                agent=owner_bot,
                user=owner,
            )
        )
        assert cloned["node_count"] == 2

        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_update_workflow_node",
                {"workflow_id": wf_id, "node_id": "   "},
                agent=owner_bot,
                user=owner,
            )
        )
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_update_workflow_node",
                {"workflow_id": wf_id, "node_id": "missing"},
                agent=owner_bot,
                user=owner,
            )
        )

        with patch(
            "app.services.colsland_bot_app_authoring_tools._validate_workflow_definition",
            new=AsyncMock(return_value=[]),
        ):
            upd_node = json.loads(
                await execute_colsland_bot_platform_tool(
                    "platform_update_workflow_node",
                    {
                        "workflow_id": wf_id,
                        "node_id": "n_end",
                        "label": "Final Answer",
                        "config_patch": {"answer": "done"},
                    },
                    agent=owner_bot,
                    user=owner,
                )
            )
            assert upd_node["success"] is True
            assert upd_node["label"] == "Final Answer"

            pub = await _approve_and_resume(
                "platform_publish_workflow",
                {"workflow_id": wf_id},
                agent=owner_bot,
                user=owner,
                call_id="pub-wf-1",
            )
            assert pub["status"] == WorkflowStatus.PUBLISHED.value
            from app.models.workflow import WorkflowVersion

            wf_after_pub = await Workflow.get(id=wf_id)
            snap = await WorkflowVersion.filter(
                workflow_id=wf_id, version=wf_after_pub.version
            ).first()
            assert snap is not None
            assert snap.definition == wf_after_pub.definition

        with patch(
            "app.services.colsland_bot_app_authoring_tools._validate_workflow_definition",
            new=AsyncMock(return_value=["bad graph"]),
        ):
            bad_upd = json.loads(
                await execute_colsland_bot_platform_tool(
                    "platform_update_workflow_node",
                    {"workflow_id": wf_id, "node_id": "n_end", "label": "Broken"},
                    agent=owner_bot,
                    user=owner,
                )
            )
            assert bad_upd["success"] is False
            assert bad_upd["validation_errors"] == ["bad graph"]

        deleted = await _approve_and_resume(
            "platform_delete_workflow",
            {"workflow_id": wf_id},
            agent=owner_bot,
            user=owner,
            call_id="del-wf-1",
        )
        assert deleted["success"] is True
        assert await Workflow.get_or_none(id=wf_id) is None
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_authoring_write_permission_boundaries_and_version_snapshots():
    from app.models.agent import AgentVisibility
    from app.models.workflow import WorkflowVersion, WorkflowVisibility

    await _init_db()
    try:
        owner = await _create_user(
            "app_owner",
            permissions=(
                "team:read",
                "agent:read",
                "agent:update",
                "agent:publish",
                "agent:delete",
                "workflow:read",
                "workflow:update",
                "workflow:publish",
                "workflow:delete",
            ),
        )
        member = await _create_user(
            "team_member",
            permissions=(
                "team:read",
                "agent:read",
                "agent:update",
                "agent:publish",
                "agent:delete",
                "workflow:read",
                "workflow:update",
                "workflow:publish",
                "workflow:delete",
            ),
        )
        _, owner_bot = await ensure_colsland_bot(owner)
        _, member_bot = await ensure_colsland_bot(member)
        team = await Team.create(
            id=uuid4(), name="Boundary Team", description="", owner=owner
        )
        await TeamMember.create(id=uuid4(), team=team, user=owner, role="owner")
        await TeamMember.create(id=uuid4(), team=team, user=member, role="member")

        team_agent = await Agent.create(
            id=uuid4(),
            team=team,
            name="Owner Team Agent",
            created_by=owner,
            status=AgentStatus.DRAFT,
            visibility=AgentVisibility.TEAM,
            is_colsland_bot=False,
        )
        team_wf = await Workflow.create(
            id=uuid4(),
            team=team,
            name="Owner Team WF",
            created_by=owner,
            status=WorkflowStatus.DRAFT,
            visibility=WorkflowVisibility.TEAM,
            version=1,
            definition={
                "nodes": [
                    {
                        "id": "n_end",
                        "type": "answer",
                        "data": {"label": "V1", "config": {}},
                    }
                ],
                "edges": [],
            },
        )

        # Ordinary team member cannot update/publish/unpublish/delete owner's TEAM agent.
        for tool_name, payload in (
            ("platform_update_agent", {"agent_id": str(team_agent.id), "name": "X"}),
            ("platform_publish_agent", {"agent_id": str(team_agent.id)}),
            ("platform_unpublish_agent", {"agent_id": str(team_agent.id)}),
            ("platform_delete_agent", {"agent_id": str(team_agent.id)}),
        ):
            res = json.loads(
                await execute_colsland_bot_platform_tool(
                    tool_name, payload, agent=member_bot, user=member
                )
            )
            assert "error" in res

        # Ordinary team member cannot update/node-edit/publish/delete owner's TEAM workflow.
        for tool_name, payload in (
            (
                "platform_update_workflow_meta",
                {"workflow_id": str(team_wf.id), "name": "X"},
            ),
            (
                "platform_update_workflow_node",
                {
                    "workflow_id": str(team_wf.id),
                    "node_id": "n_end",
                    "label": "Tampered",
                },
            ),
            ("platform_publish_workflow", {"workflow_id": str(team_wf.id)}),
            ("platform_delete_workflow", {"workflow_id": str(team_wf.id)}),
        ):
            res = json.loads(
                await execute_colsland_bot_platform_tool(
                    tool_name, payload, agent=member_bot, user=member
                )
            )
            assert "error" in res

        # Owner publishes v1, edits node (bumps to v2), publishes v2 -> both snapshots saved.
        with patch(
            "app.services.colsland_bot_app_authoring_tools._validate_workflow_definition",
            new=AsyncMock(return_value=[]),
        ):
            pub1 = await _approve_and_resume(
                "platform_publish_workflow",
                {"workflow_id": str(team_wf.id)},
                agent=owner_bot,
                user=owner,
                call_id="pub-v1",
            )
            assert pub1["version"] == 1
            snap1 = await WorkflowVersion.filter(
                workflow_id=team_wf.id, version=1
            ).first()
            assert snap1 is not None
            assert snap1.definition["nodes"][0]["data"]["label"] == "V1"

            # Publishing unchanged v1 does not duplicate snapshot.
            pub1_again = await _approve_and_resume(
                "platform_publish_workflow",
                {"workflow_id": str(team_wf.id)},
                agent=owner_bot,
                user=owner,
                call_id="pub-v1-again",
            )
            assert pub1_again["version"] == 1
            assert (
                await WorkflowVersion.filter(workflow_id=team_wf.id, version=1).count()
                == 1
            )

            upd = json.loads(
                await execute_colsland_bot_platform_tool(
                    "platform_update_workflow_node",
                    {
                        "workflow_id": str(team_wf.id),
                        "node_id": "n_end",
                        "label": "V2",
                    },
                    agent=owner_bot,
                    user=owner,
                )
            )
            assert upd["success"] is True

            pub2 = await _approve_and_resume(
                "platform_publish_workflow",
                {"workflow_id": str(team_wf.id)},
                agent=owner_bot,
                user=owner,
                call_id="pub-v2",
            )
            assert pub2["version"] == 2
            snap2 = await WorkflowVersion.filter(
                workflow_id=team_wf.id, version=2
            ).first()
            assert snap2 is not None
            assert snap2.definition["nodes"][0]["data"]["label"] == "V2"
    finally:
        await Tortoise.close_connections()
