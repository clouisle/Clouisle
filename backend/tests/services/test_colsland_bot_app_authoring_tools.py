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
                "agent:create",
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
                "workflow:create",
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


@pytest.mark.anyio
async def test_authoring_round3_security_and_atomic_validation():
    from app.models.agent import AgentKnowledgeBase
    from app.models.knowledge_base import KnowledgeBase
    from app.models.model import Model, ModelProvider, ModelType, TeamModel
    from app.models.workflow import WorkflowVisibility
    from app.schemas.response import BusinessError, ResponseCode
    from app.services.colsland_bot_platform_tools import get_registered_platform_tools

    await _init_db()
    try:
        registry = get_registered_platform_tools()
        assert registry["platform_create_agent"].required_permission == "agent:create"
        assert (
            registry["platform_duplicate_agent"].required_permission == "agent:create"
        )
        assert registry["platform_update_agent"].required_permission == "agent:update"
        assert (
            registry["platform_create_workflow"].required_permission
            == "workflow:create"
        )
        assert (
            registry["platform_update_workflow_meta"].required_permission
            == "workflow:update"
        )
        assert (
            registry["platform_update_workflow_node"].required_permission
            == "workflow:update"
        )

        owner = await _create_user(
            "sec_owner",
            permissions=(
                "team:read",
                "agent:read",
                "agent:create",
                "agent:update",
                "workflow:read",
                "workflow:create",
                "workflow:update",
            ),
        )
        reader = await _create_user(
            "sec_reader",
            permissions=("team:read", "agent:read", "workflow:read"),
        )
        _, owner_bot = await ensure_colsland_bot(owner)
        _, reader_bot = await ensure_colsland_bot(reader)
        team_a = await Team.create(
            id=uuid4(), name="Team A", description="", owner=owner
        )
        team_b = await Team.create(
            id=uuid4(), name="Team B", description="", owner=owner
        )
        await TeamMember.create(id=uuid4(), team=team_a, user=owner, role="owner")
        await TeamMember.create(id=uuid4(), team=team_a, user=reader, role="member")
        await TeamMember.create(id=uuid4(), team=team_b, user=owner, role="owner")

        # Read-only member does not see create/update tools and is denied at runtime.
        reader_schemas = {
            s["function"]["name"]
            for s in await build_colsland_bot_platform_tools(reader_bot, reader.id)
        }
        assert "platform_create_agent" not in reader_schemas
        assert "platform_duplicate_agent" not in reader_schemas
        assert "platform_update_agent" not in reader_schemas
        assert "platform_create_workflow" not in reader_schemas

        base_model = await Model.create(
            id=uuid4(),
            name="Chat Model",
            provider=ModelProvider.OPENAI,
            model_id="gpt-4o-mini",
            model_type=ModelType.CHAT,
            is_enabled=True,
            api_key="sk-test",
            base_url="https://api.openai.com/v1",
        )
        tm_a = await TeamModel.create(
            id=uuid4(), team=team_a, model=base_model, is_enabled=True
        )
        tm_b = await TeamModel.create(
            id=uuid4(), team=team_b, model=base_model, is_enabled=True
        )
        kb_a = await KnowledgeBase.create(
            id=uuid4(), team=team_a, name="KB A", created_by=owner
        )
        kb_b = await KnowledgeBase.create(
            id=uuid4(), team=team_b, name="KB B", created_by=owner
        )

        # Agent create & duplicate validation.
        created = json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_create_agent",
                {
                    "team_id": str(team_a.id),
                    "name": "Alpha Agent",
                    "model_id": str(tm_a.id),
                },
                agent=owner_bot,
                user=owner,
            )
        )
        assert created["success"] is True
        agent_id = created["id"]

        # Read-only member cannot create or duplicate agents.
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_create_agent",
                {"team_id": str(team_a.id), "name": "Unauthorized"},
                agent=reader_bot,
                user=reader,
            )
        )
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_duplicate_agent",
                {"agent_id": agent_id, "name": "Unauthorized Copy"},
                agent=reader_bot,
                user=reader,
            )
        )

        # Duplicate name and cross-team model_id rejected on create.
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_create_agent",
                {"team_id": str(team_a.id), "name": "Alpha Agent"},
                agent=owner_bot,
                user=owner,
            )
        )
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_create_agent",
                {
                    "team_id": str(team_a.id),
                    "name": "Wrong Model Agent",
                    "model_id": str(tm_b.id),
                },
                agent=owner_bot,
                user=owner,
            )
        )

        # Disallowed tools_config binding rejected on create and duplicate.
        with patch(
            "app.services.colsland_bot_app_authoring_tools.ToolConnectionService.assert_tools_config_bindings_allowed",
            new=AsyncMock(
                side_effect=BusinessError(
                    code=ResponseCode.TOOL_CONNECTION_ACCESS_DENIED,
                    msg_key="tool_connection_access_denied",
                    status_code=403,
                )
            ),
        ):
            assert "error" in json.loads(
                await execute_colsland_bot_platform_tool(
                    "platform_create_agent",
                    {
                        "team_id": str(team_a.id),
                        "name": "Bad Conn Agent",
                        "tools_config": [
                            {"type": "custom", "connection_id": str(uuid4())}
                        ],
                    },
                    agent=owner_bot,
                    user=owner,
                )
            )
            assert "error" in json.loads(
                await execute_colsland_bot_platform_tool(
                    "platform_duplicate_agent",
                    {"agent_id": agent_id, "name": "Bad Conn Copy"},
                    agent=owner_bot,
                    user=owner,
                )
            )

        # Duplicate name rejected on duplicate.
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_duplicate_agent",
                {"agent_id": agent_id, "name": "Alpha Agent"},
                agent=owner_bot,
                user=owner,
            )
        )

        # Update agent: seed valid KB link, then verify invalid updates preserve it.
        await AgentKnowledgeBase.create(agent_id=agent_id, knowledge_base_id=kb_a.id)
        # Cross-team KB rejected without deleting existing kb_a link or updating name.
        bad_kb_res = json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_update_agent",
                {
                    "agent_id": agent_id,
                    "name": "Should Not Persist",
                    "knowledge_base_ids": [str(kb_b.id)],
                },
                agent=owner_bot,
                user=owner,
            )
        )
        assert "error" in bad_kb_res
        # Cross-team model rejected without deleting existing kb_a link.
        bad_model_res = json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_update_agent",
                {
                    "agent_id": agent_id,
                    "model_id": str(tm_b.id),
                    "knowledge_base_ids": [],
                },
                agent=owner_bot,
                user=owner,
            )
        )
        assert "error" in bad_model_res
        # Disallowed tools_config rejected without deleting existing kb_a link.
        with patch(
            "app.services.colsland_bot_app_authoring_tools.ToolConnectionService.assert_tools_config_bindings_allowed",
            new=AsyncMock(
                side_effect=BusinessError(
                    code=ResponseCode.TOOL_CONNECTION_ACCESS_DENIED,
                    msg_key="tool_connection_access_denied",
                    status_code=403,
                )
            ),
        ):
            bad_tools_res = json.loads(
                await execute_colsland_bot_platform_tool(
                    "platform_update_agent",
                    {
                        "agent_id": agent_id,
                        "tools_config": [
                            {"type": "custom", "connection_id": str(uuid4())}
                        ],
                        "knowledge_base_ids": [],
                    },
                    agent=owner_bot,
                    user=owner,
                )
            )
            assert "error" in bad_tools_res

        reloaded = await Agent.get(id=agent_id)
        assert reloaded.name == "Alpha Agent"
        assert reloaded.model_id == tm_a.id
        remaining_kbs = await AgentKnowledgeBase.filter(agent_id=agent_id).values_list(
            "knowledge_base_id", flat=True
        )
        assert remaining_kbs == [kb_a.id]

        # Valid KB update replaces atomically.
        ok_kb_res = json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_update_agent",
                {"agent_id": agent_id, "knowledge_base_ids": [str(kb_a.id)]},
                agent=owner_bot,
                user=owner,
            )
        )
        assert ok_kb_res["success"] is True
        assert await AgentKnowledgeBase.filter(agent_id=agent_id).count() == 1

        # Workflow create & clone security checks.
        source_wf = await Workflow.create(
            id=uuid4(),
            team=team_a,
            name="Source WF",
            visibility=WorkflowVisibility.TEAM,
            status=WorkflowStatus.DRAFT,
            created_by=owner,
            definition={"nodes": [], "edges": []},
        )
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_create_workflow",
                {"team_id": str(team_a.id), "name": "Reader WF"},
                agent=reader_bot,
                user=reader,
            )
        )
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_create_workflow",
                {"team_id": str(team_a.id), "name": "Source WF"},
                agent=owner_bot,
                user=owner,
            )
        )
        with patch(
            "app.services.colsland_bot_app_authoring_tools.workflows_api.reject_container_approval_nodes",
            new=AsyncMock(
                side_effect=BusinessError(
                    code=ResponseCode.VALIDATION_ERROR,
                    msg_key="workflow_pause_inside_container",
                    status_code=400,
                )
            ),
        ):
            assert "error" in json.loads(
                await execute_colsland_bot_platform_tool(
                    "platform_create_workflow",
                    {
                        "team_id": str(team_a.id),
                        "name": "Bad Container Clone",
                        "source_workflow_id": str(source_wf.id),
                    },
                    agent=owner_bot,
                    user=owner,
                )
            )
        with patch(
            "app.services.colsland_bot_app_authoring_tools.ToolConnectionService.assert_definition_bindings_allowed",
            new=AsyncMock(
                side_effect=BusinessError(
                    code=ResponseCode.TOOL_CONNECTION_ACCESS_DENIED,
                    msg_key="tool_connection_access_denied",
                    status_code=403,
                )
            ),
        ):
            assert "error" in json.loads(
                await execute_colsland_bot_platform_tool(
                    "platform_create_workflow",
                    {
                        "team_id": str(team_a.id),
                        "name": "Bad Conn Clone",
                        "source_workflow_id": str(source_wf.id),
                    },
                    agent=owner_bot,
                    user=owner,
                )
            )
        assert (
            await Workflow.filter(team_id=team_a.id, name="Bad Container Clone").count()
            == 0
        )
        assert (
            await Workflow.filter(team_id=team_a.id, name="Bad Conn Clone").count() == 0
        )
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_round4_app_authoring_hardening():
    from app.models.agent import AgentKnowledgeBase, AgentVisibility
    from app.models.knowledge_base import KnowledgeBase
    from app.schemas.response import BusinessError, ResponseCode

    await _init_db()
    try:
        owner = await _create_user(
            "r4_app_owner",
            permissions=(
                "team:read",
                "agent:read",
                "agent:create",
                "agent:update",
                "workflow:read",
                "workflow:create",
                "workflow:update",
            ),
        )
        _, owner_bot = await ensure_colsland_bot(owner)
        team = await Team.create(
            id=uuid4(), name="R4 App Team", description="", owner=owner
        )
        await TeamMember.create(id=uuid4(), team=team, user=owner, role="owner")

        # Invalid tools_config item is rejected by Pydantic before creation.
        bad_create = json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_create_agent",
                {
                    "team_id": str(team.id),
                    "name": "Bad Tools Agent",
                    "tools_config": [{"name": "missing_type"}],
                },
                agent=owner_bot,
                user=owner,
            )
        )
        assert "error" in bad_create
        assert (
            await Agent.filter(team_id=team.id, name="Bad Tools Agent").count() == 0
        )

        created = json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_create_agent",
                {
                    "team_id": str(team.id),
                    "name": "Copy Source",
                    "tools_config": [{"type": "builtin", "name": "web_search"}],
                },
                agent=owner_bot,
                user=owner,
            )
        )
        assert created["success"] is True
        source_id = created["id"]
        source_agent = await Agent.get(id=source_id)
        stored_config = source_agent.tools_config[0]
        assert stored_config["type"] == "builtin"
        assert stored_config["name"] == "web_search"
        assert stored_config["require_approval"] is False
        assert stored_config["config"] == {"engine": "auto"}

        # Invalid tools_config update is rejected and leaves stored config intact.
        bad_update = json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_update_agent",
                {
                    "agent_id": source_id,
                    "tools_config": [
                        {
                            "type": "builtin",
                            "name": "web_search",
                            "config": {"engine": "bogus"},
                        }
                    ],
                },
                agent=owner_bot,
                user=owner,
            )
        )
        assert "error" in bad_update
        source_agent = await Agent.get(id=source_id)
        assert source_agent.tools_config == [stored_config]

        kb = await KnowledgeBase.create(
            id=uuid4(), team=team, name="Copy KB", created_by=owner
        )
        await AgentKnowledgeBase.create(
            agent_id=source_id,
            knowledge_base_id=kb.id,
            retrieval_top_k=9,
            score_threshold=0.7,
            search_mode="vector",
        )
        dup = json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_duplicate_agent",
                {"agent_id": source_id, "name": "Copy Target"},
                agent=owner_bot,
                user=owner,
            )
        )
        assert dup["success"] is True
        clone_id = dup["id"]
        clone_kb = await AgentKnowledgeBase.filter(agent_id=clone_id).first()
        assert clone_kb is not None
        assert clone_kb.knowledge_base_id == kb.id
        assert clone_kb.retrieval_top_k == 9
        assert clone_kb.score_threshold == 0.7
        assert clone_kb.search_mode == "vector"
        clone_agent = await Agent.get(id=clone_id)
        assert clone_agent.tools_config == source_agent.tools_config

        # Duplicating an agent with invalid stored tools_config is rejected.
        bad_source = await Agent.create(
            id=uuid4(),
            team=team,
            name="Bad Source",
            created_by=owner,
            status=AgentStatus.DRAFT,
            visibility=AgentVisibility.TEAM,
            tools_config=[{"name": "missing_type"}],
            is_colsland_bot=False,
        )
        bad_dup = json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_duplicate_agent",
                {"agent_id": str(bad_source.id)},
                agent=owner_bot,
                user=owner,
            )
        )
        assert "error" in bad_dup
        assert (
            await Agent.filter(team_id=team.id, name="Bad Source (Copy)").count() == 0
        )

        # Workflow node updates merge into toolConfig for tool nodes.
        wf_created = json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_create_workflow",
                {"team_id": str(team.id), "name": "Node WF"},
                agent=owner_bot,
                user=owner,
            )
        )
        wf_id = wf_created["id"]
        tool_node_id = "tool-1"
        tool_def = {
            "nodes": [
                {
                    "id": tool_node_id,
                    "type": "tool",
                    "data": {
                        "label": "Tool Node",
                        "toolConfig": {"toolId": str(uuid4()), "keep": "yes"},
                    },
                }
            ],
            "edges": [],
        }
        await Workflow.filter(id=wf_id).update(definition=tool_def)
        with patch(
            "app.services.colsland_bot_app_authoring_tools._validate_workflow_definition",
            new=AsyncMock(return_value=[]),
        ):
            upd = json.loads(
                await execute_colsland_bot_platform_tool(
                    "platform_update_workflow_node",
                    {
                        "workflow_id": wf_id,
                        "node_id": tool_node_id,
                        "label": "Tool Node v2",
                        "config_patch": {"timeout": 30},
                    },
                    agent=owner_bot,
                    user=owner,
                )
            )
        assert upd["success"] is True
        wf_after = await Workflow.get(id=wf_id)
        node_after = wf_after.definition["nodes"][0]
        assert node_after["data"]["toolConfig"]["keep"] == "yes"
        assert node_after["data"]["toolConfig"]["timeout"] == 30
        assert "config" not in node_after["data"]

        # Legacy tool-node config is preserved when migrating the patch to toolConfig.
        legacy_def = {
            "nodes": [
                {
                    "id": tool_node_id,
                    "type": "tool",
                    "data": {
                        "toolConfig": "not-a-dict",
                        "config": {"toolId": "legacy", "keep": True},
                    },
                }
            ],
            "edges": [],
        }
        await Workflow.filter(id=wf_id).update(definition=legacy_def)
        with patch(
            "app.services.colsland_bot_app_authoring_tools._validate_workflow_definition",
            new=AsyncMock(return_value=[]),
        ):
            legacy_upd = json.loads(
                await execute_colsland_bot_platform_tool(
                    "platform_update_workflow_node",
                    {
                        "workflow_id": wf_id,
                        "node_id": tool_node_id,
                        "config_patch": {"timeout": 45},
                    },
                    agent=owner_bot,
                    user=owner,
                )
            )
        assert legacy_upd["success"] is True
        wf_legacy = await Workflow.get(id=wf_id)
        legacy_node = wf_legacy.definition["nodes"][0]
        assert legacy_node["data"]["toolConfig"] == {
            "toolId": "legacy",
            "keep": True,
            "timeout": 45,
        }

        # Binding validation failure does not persist the node edit.
        before_binding = await Workflow.get(id=wf_id)
        with (
            patch(
                "app.services.colsland_bot_app_authoring_tools._validate_workflow_definition",
                new=AsyncMock(return_value=[]),
            ),
            patch(
                "app.services.colsland_bot_app_authoring_tools.ToolConnectionService.assert_definition_bindings_allowed",
                new=AsyncMock(
                    side_effect=BusinessError(
                        code=ResponseCode.TOOL_CONNECTION_ACCESS_DENIED,
                        msg_key="tool_connection_access_denied",
                        status_code=403,
                    )
                ),
            ),
        ):
            denied_node = json.loads(
                await execute_colsland_bot_platform_tool(
                    "platform_update_workflow_node",
                    {
                        "workflow_id": wf_id,
                        "node_id": tool_node_id,
                        "label": "Should Not Persist",
                    },
                    agent=owner_bot,
                    user=owner,
                )
            )
        assert "error" in denied_node
        after_binding = await Workflow.get(id=wf_id)
        assert after_binding.definition == before_binding.definition
        assert after_binding.version == before_binding.version

        # Static validation failure also does not persist.
        with patch(
            "app.services.colsland_bot_app_authoring_tools._validate_workflow_definition",
            new=AsyncMock(return_value=["bad graph"]),
        ):
            invalid_node = json.loads(
                await execute_colsland_bot_platform_tool(
                    "platform_update_workflow_node",
                    {
                        "workflow_id": wf_id,
                        "node_id": tool_node_id,
                        "label": "Also Should Not Persist",
                    },
                    agent=owner_bot,
                    user=owner,
                )
            )
        assert invalid_node["success"] is False
        after_invalid = await Workflow.get(id=wf_id)
        assert after_invalid.definition == before_binding.definition
        assert after_invalid.version == before_binding.version

        # Workflow meta rename rejects a duplicate name in the same team.
        wf2_created = json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_create_workflow",
                {"team_id": str(team.id), "name": "Other WF"},
                agent=owner_bot,
                user=owner,
            )
        )
        wf2_id = wf2_created["id"]
        dup_rename = json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_update_workflow_meta",
                {"workflow_id": wf2_id, "name": "Node WF"},
                agent=owner_bot,
                user=owner,
            )
        )
        assert "error" in dup_rename
        wf2_after = await Workflow.get(id=wf2_id)
        assert wf2_after.name == "Other WF"
    finally:
        await Tortoise.close_connections()
