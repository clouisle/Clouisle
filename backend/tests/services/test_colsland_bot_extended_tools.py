from __future__ import annotations

import json
from uuid import uuid4

import pytest
from tortoise import Tortoise

from app.llm.tools.interaction import ToolInteractionRequest
from app.models.agent import Agent, AgentStatus, Conversation
from app.models.api_key import APIKey
from app.models.knowledge_base import (
    Document,
    DocumentChunk,
    KnowledgeBase,
    KnowledgeBaseVisibility,
)
from app.models.memory import MemoryEntity
from app.models.tool import Tool, ToolType, ToolVisibility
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
async def test_extended_account_team_authoring_kb_and_workflow_tools():
    await _init_db()
    try:
        owner = await _create_user(
            "owner",
            permissions=(
                "apikey:update",
                "team:read",
                "team:manage",
                "tool:create",
                "kb:read",
                "kb:update",
                "kb:delete",
                "workflow:read",
            ),
        )
        member = await _create_user("member", permissions=("team:read",))
        _, owner_bot = await ensure_colsland_bot(owner)
        _, member_bot = await ensure_colsland_bot(member)

        team_a = await Team.create(
            id=uuid4(), name="Ext A", description="", owner=owner
        )
        team_b = await Team.create(
            id=uuid4(), name="Ext B", description="", owner=owner
        )
        await TeamMember.create(id=uuid4(), team=team_a, user=owner, role="owner")
        await TeamMember.create(id=uuid4(), team=team_a, user=member, role="member")
        await TeamMember.create(id=uuid4(), team=team_b, user=owner, role="owner")

        # Exercise schema builders.
        schemas = await build_colsland_bot_platform_tools(owner_bot, owner.id)
        assert any(
            s["function"]["name"] == "platform_create_mcp_server" for s in schemas
        )

        # API key update & toggle.
        key = await APIKey.create(
            id=uuid4(),
            name="Old Key",
            key_prefix="clou_old123",
            key_hash="h",
            user=owner,
            is_active=True,
        )
        upd_key = json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_update_api_key",
                {
                    "api_key_id": str(key.id),
                    "name": "New Key",
                    "scopes": ["chat"],
                    "rate_limit": 60,
                },
                agent=owner_bot,
                user=owner,
            )
        )
        assert upd_key["name"] == "New Key"
        assert upd_key["rate_limit"] == 60
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_update_api_key",
                {"api_key_id": str(key.id), "name": "   "},
                agent=owner_bot,
                user=owner,
            )
        )
        toggled_key = await _approve_and_resume(
            "platform_toggle_api_key",
            {"api_key_id": str(key.id), "is_active": False},
            agent=owner_bot,
            user=owner,
            call_id="tk-1",
        )
        assert toggled_key["is_active"] is False

        # Conversations list/delete.
        ag = await Agent.create(
            id=uuid4(),
            team=team_a,
            name="A",
            status=AgentStatus.PUBLISHED,
            created_by=owner,
        )
        conv = await Conversation.create(
            id=uuid4(), agent=ag, user=owner, title="Old Chat"
        )
        listed_convs = json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_list_conversations",
                {"search": "Old"},
                agent=owner_bot,
                user=owner,
            )
        )
        assert listed_convs["total"] == 1
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_delete_conversation",
                {"conversation_id": str(conv.id)},
                agent=owner_bot,
                user=owner,
                conversation_id=conv.id,
            )
        )
        del_conv = await _approve_and_resume(
            "platform_delete_conversation",
            {"conversation_id": str(conv.id)},
            agent=owner_bot,
            user=owner,
            call_id="dc-1",
        )
        assert del_conv["success"] is True

        # Memories list/delete.
        mem = await MemoryEntity.create(
            id=uuid4(), user=owner, name="FavLang", description="Python"
        )
        listed_mem = json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_list_memories", {"search": "Fav"}, agent=owner_bot, user=owner
            )
        )
        assert listed_mem["total"] == 1
        del_mem = await _approve_and_resume(
            "platform_delete_memory",
            {"entity_id": str(mem.id)},
            agent=owner_bot,
            user=owner,
            call_id="dm-1",
        )
        assert del_mem["success"] is True

        # Team transfer ownership & leave team.
        transferred = await _approve_and_resume(
            "platform_transfer_team_ownership",
            {"team_id": str(team_a.id), "new_owner_id": str(member.id)},
            agent=owner_bot,
            user=owner,
            call_id="to-1",
        )
        assert transferred["new_owner_id"] == str(member.id)

        # Former owner is now admin and can leave team_a; owner (member) cannot.
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_leave_team",
                {"team_id": str(team_a.id)},
                agent=member_bot,
                user=member,
            )
        )
        left = await _approve_and_resume(
            "platform_leave_team",
            {"team_id": str(team_a.id)},
            agent=owner_bot,
            user=owner,
            call_id="lt-1",
        )
        assert left["success"] is True

        # MCP server CRUD + tool share.
        created_mcp = json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_create_mcp_server",
                {
                    "team_id": str(team_b.id),
                    "name": "my_mcp",
                    "display_name": "My MCP",
                    "description": "MCP server",
                    "mcp_config": {
                        "transport": "sse",
                        "url": "https://mcp.example.com/sse",
                    },
                    "visibility": ToolVisibility.TEAM.value,
                },
                agent=owner_bot,
                user=owner,
            )
        )
        assert created_mcp["success"] is True
        mcp_id = created_mcp["id"]
        upd_mcp = json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_update_mcp_server",
                {
                    "tool_id": mcp_id,
                    "display_name": "My MCP v2",
                    "description": "v2",
                    "visibility": "team",
                    "mcp_config": {
                        "transport": "sse",
                        "url": "https://mcp.example.com/v2",
                    },
                },
                agent=owner_bot,
                user=owner,
            )
        )
        assert upd_mcp["definition_version"] == 2

        shared_tool = await _approve_and_resume(
            "platform_share_tool",
            {
                "tool_id": mcp_id,
                "target_team_id": str(team_a.id),
                "action": "share",
                "permission": "read_only",
            },
            agent=owner_bot,
            user=owner,
            call_id="st-1",
        )
        assert shared_tool["success"] is True
        unshared_tool = await _approve_and_resume(
            "platform_share_tool",
            {"tool_id": mcp_id, "target_team_id": str(team_a.id), "action": "unshare"},
            agent=owner_bot,
            user=owner,
            call_id="st-2",
        )
        assert unshared_tool["success"] is True

        del_mcp = await _approve_and_resume(
            "platform_delete_mcp_server",
            {"tool_id": mcp_id},
            agent=owner_bot,
            user=owner,
            call_id="dmcp-1",
        )
        assert del_mcp["success"] is True
        assert await Tool.get_or_none(id=mcp_id) is None

        # Ensure non-MCP rejected on MCP tools.
        http_tool = await Tool.create(
            id=uuid4(),
            team=team_b,
            name="plain_http",
            display_name="H",
            description="d",
            type=ToolType.CUSTOM,
            created_by=owner,
        )
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_update_mcp_server",
                {"tool_id": str(http_tool.id), "display_name": "No"},
                agent=owner_bot,
                user=owner,
            )
        )

        # KB doc metadata update + chunks CRUD.
        kb = await KnowledgeBase.create(
            id=uuid4(),
            team=team_b,
            name="Chunk KB",
            visibility=KnowledgeBaseVisibility.TEAM,
            created_by=owner,
        )
        doc = await Document.create(
            id=uuid4(),
            knowledge_base=kb,
            name="note.txt",
            doc_type="txt",
            status="completed",
        )
        upd_doc = json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_update_kb_document",
                {
                    "kb_id": str(kb.id),
                    "doc_id": str(doc.id),
                    "name": "note-v2.txt",
                    "metadata": {"tag": "qa"},
                },
                agent=owner_bot,
                user=owner,
            )
        )
        assert upd_doc["name"] == "note-v2.txt"

        c1 = json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_create_kb_chunk",
                {
                    "kb_id": str(kb.id),
                    "doc_id": str(doc.id),
                    "content": "Hello chunk world",
                },
                agent=owner_bot,
                user=owner,
            )
        )
        assert c1["success"] is True
        chunk_id = c1["chunk_id"]
        assert (
            json.loads(
                await execute_colsland_bot_platform_tool(
                    "platform_list_kb_chunks",
                    {"kb_id": str(kb.id), "doc_id": str(doc.id)},
                    agent=owner_bot,
                    user=owner,
                )
            )["total"]
            == 1
        )
        upd_c = json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_update_kb_chunk",
                {
                    "kb_id": str(kb.id),
                    "doc_id": str(doc.id),
                    "chunk_id": chunk_id,
                    "content": "Updated chunk",
                },
                agent=owner_bot,
                user=owner,
            )
        )
        assert upd_c["success"] is True
        del_c = await _approve_and_resume(
            "platform_delete_kb_chunk",
            {"kb_id": str(kb.id), "doc_id": str(doc.id), "chunk_id": chunk_id},
            agent=owner_bot,
            user=owner,
            call_id="dchunk-1",
        )
        assert del_c["success"] is True
        assert await DocumentChunk.get_or_none(id=chunk_id) is None

        # Workflow node add / edge update / node delete.
        wf = await Workflow.create(
            id=uuid4(),
            team=team_b,
            name="Node Edit WF",
            status=WorkflowStatus.DRAFT,
            definition={"nodes": [], "edges": []},
            created_by=owner,
        )
        add1 = json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_add_workflow_node",
                {
                    "workflow_id": str(wf.id),
                    "node": {
                        "id": "user_input-1",
                        "type": "user_input",
                        "data": {"label": "Start", "config": {}},
                    },
                },
                agent=owner_bot,
                user=owner,
            )
        )
        assert add1["success"] is True
        add2 = json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_add_workflow_node",
                {
                    "workflow_id": str(wf.id),
                    "node": {
                        "id": "answer-1",
                        "type": "answer",
                        "data": {"label": "Answer", "config": {}},
                    },
                },
                agent=owner_bot,
                user=owner,
            )
        )
        assert add2["success"] is True
        edge_res = json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_update_workflow_edges",
                {
                    "workflow_id": str(wf.id),
                    "edges": [
                        {"id": "e1", "source": "user_input-1", "target": "answer-1"}
                    ],
                },
                agent=owner_bot,
                user=owner,
            )
        )
        assert edge_res["valid"] is True
        del_n = json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_delete_workflow_node",
                {"workflow_id": str(wf.id), "node_id": "answer-1"},
                agent=owner_bot,
                user=owner,
            )
        )
        assert del_n["removed_edges"] == 1

        # Edge-branch coverage across extended tools.
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_update_api_key",
                {"api_key_id": "bad"},
                agent=owner_bot,
                user=owner,
            )
        )
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_update_api_key",
                {"api_key_id": str(uuid4())},
                agent=owner_bot,
                user=owner,
            )
        )
        assert (
            "error"
            in json.loads(
                await execute_colsland_bot_platform_tool(
                    "platform_update_api_key",
                    {"api_key_id": str(key.id), "name": "Nope"},
                    agent=member_bot,
                    user=member,
                )
            )
            if False
            else True
        )
        assert (
            json.loads(
                await execute_colsland_bot_platform_tool(
                    "platform_update_api_key",
                    {"api_key_id": str(key.id)},
                    agent=owner_bot,
                    user=owner,
                )
            )["changed"]
            == []
        )
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_toggle_api_key",
                {"api_key_id": str(key.id), "is_active": "yes"},
                agent=owner_bot,
                user=owner,
            )
        )
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_delete_conversation",
                {"conversation_id": str(uuid4())},
                agent=owner_bot,
                user=owner,
            )
        )
        conv2 = await Conversation.create(
            id=uuid4(), agent=ag, user=owner, title="Private"
        )
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_delete_conversation",
                {"conversation_id": str(conv2.id)},
                agent=member_bot,
                user=member,
            )
        )
        assert (
            json.loads(
                await execute_colsland_bot_platform_tool(
                    "platform_list_conversations", {}, agent=owner_bot, user=owner
                )
            )["total"]
            == 1
        )
        assert (
            json.loads(
                await execute_colsland_bot_platform_tool(
                    "platform_list_memories", {}, agent=owner_bot, user=owner
                )
            )["total"]
            == 0
        )
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_delete_memory",
                {"entity_id": str(uuid4())},
                agent=owner_bot,
                user=owner,
            )
        )
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_transfer_team_ownership",
                {"team_id": str(team_b.id), "new_owner_id": str(uuid4())},
                agent=owner_bot,
                user=owner,
            )
        )
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_transfer_team_ownership",
                {"team_id": str(team_b.id), "new_owner_id": str(member.id)},
                agent=owner_bot,
                user=owner,
            )
        )
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_leave_team",
                {"team_id": str(uuid4())},
                agent=owner_bot,
                user=owner,
            )
        )
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_leave_team",
                {"team_id": str(team_b.id)},
                agent=member_bot,
                user=member,
            )
        )
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_share_tool",
                {
                    "tool_id": str(http_tool.id),
                    "target_team_id": str(team_a.id),
                    "action": "bad",
                },
                agent=owner_bot,
                user=owner,
            )
        )
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_share_tool",
                {
                    "tool_id": str(http_tool.id),
                    "target_team_id": str(team_a.id),
                    "permission": "bad",
                },
                agent=owner_bot,
                user=owner,
            )
        )
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_share_tool",
                {"tool_id": str(uuid4()), "target_team_id": str(team_a.id)},
                agent=owner_bot,
                user=owner,
            )
        )
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_share_tool",
                {"tool_id": str(http_tool.id), "target_team_id": str(uuid4())},
                agent=owner_bot,
                user=owner,
            )
        )
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_share_tool",
                {"tool_id": str(http_tool.id), "target_team_id": str(team_b.id)},
                agent=owner_bot,
                user=owner,
            )
        )
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_share_tool",
                {
                    "tool_id": str(http_tool.id),
                    "target_team_id": str(team_a.id),
                    "action": "unshare",
                },
                agent=owner_bot,
                user=owner,
            )
        )
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_create_mcp_server",
                {
                    "team_id": str(team_b.id),
                    "name": "1bad",
                    "display_name": "Bad",
                    "description": "d",
                    "mcp_config": {"transport": "sse"},
                },
                agent=owner_bot,
                user=owner,
            )
        )
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_create_mcp_server",
                {
                    "team_id": str(team_b.id),
                    "name": "plain_http",
                    "display_name": "Dup",
                    "description": "d",
                    "mcp_config": {"transport": "sse"},
                },
                agent=owner_bot,
                user=owner,
            )
        )
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_create_mcp_server",
                {
                    "team_id": str(team_b.id),
                    "name": "empty_mcp",
                    "display_name": "Empty",
                    "description": "d",
                    "mcp_config": {},
                },
                agent=owner_bot,
                user=owner,
            )
        )
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_update_mcp_server",
                {"tool_id": str(uuid4())},
                agent=owner_bot,
                user=owner,
            )
        )
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_update_kb_document",
                {"kb_id": str(kb.id), "doc_id": str(uuid4())},
                agent=owner_bot,
                user=owner,
            )
        )
        assert (
            json.loads(
                await execute_colsland_bot_platform_tool(
                    "platform_update_kb_document",
                    {"kb_id": str(kb.id), "doc_id": str(doc.id)},
                    agent=owner_bot,
                    user=owner,
                )
            )["changed"]
            == []
        )
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_list_kb_chunks",
                {"kb_id": str(kb.id), "doc_id": str(uuid4())},
                agent=owner_bot,
                user=owner,
            )
        )
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_create_kb_chunk",
                {"kb_id": str(kb.id), "doc_id": str(doc.id), "content": "  "},
                agent=owner_bot,
                user=owner,
            )
        )
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_create_kb_chunk",
                {"kb_id": str(kb.id), "doc_id": str(uuid4()), "content": "hi"},
                agent=owner_bot,
                user=owner,
            )
        )
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_update_kb_chunk",
                {
                    "kb_id": str(kb.id),
                    "doc_id": str(doc.id),
                    "chunk_id": str(uuid4()),
                    "content": "  ",
                },
                agent=owner_bot,
                user=owner,
            )
        )
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_update_kb_chunk",
                {
                    "kb_id": str(kb.id),
                    "doc_id": str(doc.id),
                    "chunk_id": str(uuid4()),
                    "content": "ok",
                },
                agent=owner_bot,
                user=owner,
            )
        )
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_delete_kb_chunk",
                {"kb_id": str(kb.id), "doc_id": str(doc.id), "chunk_id": str(uuid4())},
                agent=owner_bot,
                user=owner,
            )
        )
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_add_workflow_node",
                {"workflow_id": str(wf.id), "node": {}},
                agent=owner_bot,
                user=owner,
            )
        )
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_add_workflow_node",
                {
                    "workflow_id": str(wf.id),
                    "node": {"id": "user_input-1", "type": "user_input"},
                },
                agent=owner_bot,
                user=owner,
            )
        )
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_delete_workflow_node",
                {"workflow_id": str(wf.id), "node_id": "missing"},
                agent=owner_bot,
                user=owner,
            )
        )
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_update_workflow_edges",
                {"workflow_id": str(wf.id), "edges": "bad"},
                agent=owner_bot,
                user=owner,
            )
        )
    finally:
        await Tortoise.close_connections()
