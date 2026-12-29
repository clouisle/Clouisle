from __future__ import annotations

import json
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import pytest
from tortoise import Tortoise

from app.llm.tools.interaction import ToolInteractionRequest
from app.models.agent import Agent, AgentStatus, Conversation
from app.models.api_key import APIKey
from app.models.colsland import Project, ProjectMember
from app.models.knowledge_base import (
    Document,
    DocumentChunk,
    KnowledgeBase,
    KnowledgeBaseVisibility,
)
from app.models.memory import MemoryEntity
from app.models.notification import AutoNotificationType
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
                "conversation:read",
                "conversation:delete",
                "team:read",
                "team:manage",
                "tool:create",
                "tool:update",
                "tool:delete",
                "kb:read",
                "kb:update",
                "kb:delete",
                "workflow:read",
                "workflow:update",
            ),
        )
        member = await _create_user(
            "member", permissions=("team:read", "team:manage")
        )
        limited = await _create_user("limited", permissions=("team:read",))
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
        await TeamMember.create(id=uuid4(), team=team_a, user=limited, role="member")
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
            conversation_count=1,
            message_count=2,
        )
        conv = await Conversation.create(
            id=uuid4(),
            agent=ag,
            user=owner,
            title="Old Chat",
            message_count=2,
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
        ag_after_conv_delete = await Agent.get(id=ag.id)
        assert ag_after_conv_delete.conversation_count == 0
        assert ag_after_conv_delete.message_count == 0

        # Memories list/delete.
        mem = await MemoryEntity.create(
            id=uuid4(),
            user=owner,
            name="FavLang",
            description="Python",
            embedding_id="mem-embed-1",
            embedding_dimension=1536,
        )
        listed_mem = json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_list_memories", {"search": "Fav"}, agent=owner_bot, user=owner
            )
        )
        assert listed_mem["total"] == 1
        with patch(
            "app.services.memory.MemoryService._delete_entity_embedding",
            new=AsyncMock(return_value=None),
        ) as mock_del_mem_embedding:
            del_mem = await _approve_and_resume(
                "platform_delete_memory",
                {"entity_id": str(mem.id)},
                agent=owner_bot,
                user=owner,
                call_id="dm-1",
            )
        assert del_mem["success"] is True
        mock_del_mem_embedding.assert_awaited_once()
        assert mock_del_mem_embedding.await_args.args[0] == "mem-embed-1"
        assert await MemoryEntity.get_or_none(id=mem.id) is None

        # Team transfer ownership & leave team.
        # Self-promotion and insufficient-permission targets are rejected.
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_transfer_team_ownership",
                {"team_id": str(team_a.id), "new_owner_id": str(owner.id)},
                agent=owner_bot,
                user=owner,
            )
        )
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_transfer_team_ownership",
                {"team_id": str(team_a.id), "new_owner_id": str(limited.id)},
                agent=owner_bot,
                user=owner,
            )
        )
        with patch(
            "app.services.colsland_bot_extended_tools.AutoNotificationService.send_to_user",
            new=AsyncMock(return_value=None),
        ) as mock_ownership_notify:
            transferred = await _approve_and_resume(
                "platform_transfer_team_ownership",
                {"team_id": str(team_a.id), "new_owner_id": str(member.id)},
                agent=owner_bot,
                user=owner,
                call_id="to-1",
            )
        assert transferred["new_owner_id"] == str(member.id)
        ownership_notifications = [
            call
            for call in mock_ownership_notify.await_args_list
            if call.kwargs.get("notification_type")
            == AutoNotificationType.TEAM_OWNERSHIP_TRANSFERRED
        ]
        assert len(ownership_notifications) == 2
        assert {call.kwargs["user_id"] for call in ownership_notifications} == {
            member.id,
            owner.id,
        }

        project = await Project.create(
            id=uuid4(), team=team_a, name="Ext Project", created_by=owner
        )
        await ProjectMember.create(
            id=uuid4(), project=project, user=owner, role="editor"
        )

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
        assert (
            await ProjectMember.filter(project_id=project.id, user_id=owner.id).count()
            == 0
        )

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
        upd_doc_meta = json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_update_kb_document",
                {
                    "kb_id": str(kb.id),
                    "doc_id": str(doc.id),
                    "metadata": {
                        "tag": "v2",
                        "notes": "safe",
                        "feishu_source_id": "fs-1",
                        "feishu_read_only": True,
                        "task_id": "task-1",
                        "rechunk_state": "pending",
                        "media_storage_document_id": "media-1",
                    },
                },
                agent=owner_bot,
                user=owner,
            )
        )
        assert upd_doc_meta["changed"] == ["metadata"]
        reloaded_doc = await Document.get(id=doc.id)
        assert reloaded_doc.metadata == {"tag": "v2", "notes": "safe"}

        staging_doc = await Document.create(
            id=uuid4(),
            knowledge_base=kb,
            name="staging.txt",
            doc_type="txt",
            status="rechunk_staging",
        )
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_update_kb_document",
                {"kb_id": str(kb.id), "doc_id": str(staging_doc.id), "name": "no"},
                agent=owner_bot,
                user=owner,
            )
        )
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_list_kb_chunks",
                {"kb_id": str(kb.id), "doc_id": str(staging_doc.id)},
                agent=owner_bot,
                user=owner,
            )
        )
        feishu_doc = await Document.create(
            id=uuid4(),
            knowledge_base=kb,
            name="feishu.txt",
            doc_type="txt",
            status="completed",
            metadata={"feishu_source_id": "feishu-1"},
        )
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_update_kb_document",
                {"kb_id": str(kb.id), "doc_id": str(feishu_doc.id), "name": "no"},
                agent=owner_bot,
                user=owner,
            )
        )

        with (
            patch(
                "app.services.colsland_bot_extended_tools.VectorStore.add_chunk_vector",
                new=AsyncMock(return_value=True),
            ) as mock_add_vec,
            patch(
                "app.services.colsland_bot_extended_tools.VectorStore.update_chunk_vector",
                new=AsyncMock(return_value=True),
            ) as mock_upd_vec,
            patch(
                "app.services.colsland_bot_extended_tools.VectorStore.delete_chunk_vector",
                new=AsyncMock(return_value=True),
            ) as mock_del_vec,
            patch(
                "app.services.colsland_bot_extended_tools.index_lexical_chunk",
                new=AsyncMock(return_value=None),
            ) as mock_lex_chunk,
            patch(
                "app.services.colsland_bot_extended_tools.kb_api._retry_lexical_document",
            ) as mock_lex_retry,
        ):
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
            mock_add_vec.assert_awaited_once()
            mock_lex_chunk.assert_awaited_once()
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
            mock_upd_vec.assert_awaited_once()
            del_c = await _approve_and_resume(
                "platform_delete_kb_chunk",
                {"kb_id": str(kb.id), "doc_id": str(doc.id), "chunk_id": chunk_id},
                agent=owner_bot,
                user=owner,
                call_id="dchunk-1",
            )
            assert del_c["success"] is True
            mock_del_vec.assert_awaited_once()
            mock_lex_retry.assert_called_once_with(doc.id)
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
        assert (await Workflow.get(id=wf.id)).version == 2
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
        assert (await Workflow.get(id=wf.id)).version == 3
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
        assert (await Workflow.get(id=wf.id)).version == 4
        del_n = json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_delete_workflow_node",
                {"workflow_id": str(wf.id), "node_id": "answer-1"},
                agent=owner_bot,
                user=owner,
            )
        )
        assert del_n["removed_edges"] == 1
        assert (await Workflow.get(id=wf.id)).version == 5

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
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_update_api_key",
                {"api_key_id": str(key.id), "name": "Nope"},
                agent=member_bot,
                user=member,
            )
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


@pytest.mark.anyio
async def test_group_c1_extended_tools_regressions():
    await _init_db()
    try:
        from app.models.tool import ToolShare, ToolSharePermission

        owner = await _create_user(
            "c1_ext_owner",
            permissions=(
                "team:read",
                "tool:create",
                "tool:update",
                "tool:delete",
                "kb:read",
                "kb:update",
                "kb:delete",
                "workflow:read",
                "workflow:update",
            ),
        )
        reader = await _create_user(
            "c1_ext_reader",
            permissions=("team:read", "tool:create", "workflow:read"),
        )
        _, owner_bot = await ensure_colsland_bot(owner)
        _, reader_bot = await ensure_colsland_bot(reader)

        team_a = await Team.create(
            id=uuid4(), name="C1 Ext A", description="", owner=owner
        )
        team_b = await Team.create(
            id=uuid4(), name="C1 Ext B", description="", owner=owner
        )
        await TeamMember.create(id=uuid4(), team=team_a, user=owner, role="owner")
        await TeamMember.create(id=uuid4(), team=team_a, user=reader, role="member")
        await TeamMember.create(id=uuid4(), team=team_b, user=owner, role="owner")

        # Finding 15: PRIVATE tool cannot be shared
        priv_tool = await Tool.create(
            id=uuid4(),
            team=team_a,
            name="priv_share_test",
            display_name="Priv",
            description="d",
            type=ToolType.CUSTOM,
            visibility=ToolVisibility.PRIVATE,
            created_by=owner,
        )
        share_priv = json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_share_tool",
                {
                    "tool_id": str(priv_tool.id),
                    "target_team_id": str(team_b.id),
                    "action": "share",
                },
                agent=owner_bot,
                user=owner,
            )
        )
        assert "error" in share_priv

        # Finding 6b: MCP config validated with McpConfigSchema
        bad_mcp = json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_create_mcp_server",
                {
                    "team_id": str(team_a.id),
                    "name": "bad_mcp_cfg",
                    "display_name": "Bad MCP",
                    "description": "d",
                    "mcp_config": {
                        "transport": "sse",
                        "callback_timeout_seconds": 1,
                    },
                },
                agent=owner_bot,
                user=owner,
            )
        )
        assert "error" in bad_mcp

        # Finding 7b: updating MCP server visibility TEAM -> PRIVATE deletes ToolShare
        mcp_tool = await Tool.create(
            id=uuid4(),
            team=team_a,
            name="shared_mcp",
            display_name="Shared MCP",
            description="d",
            type=ToolType.MCP,
            visibility=ToolVisibility.TEAM,
            mcp_config={"transport": "sse", "url": "https://example.com/sse"},
            created_by=owner,
        )
        await ToolShare.create(
            id=uuid4(),
            tool=mcp_tool,
            shared_with_team=team_b,
            permission=ToolSharePermission.READ_ONLY,
            shared_by=owner,
        )
        upd_mcp_priv = json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_update_mcp_server",
                {"tool_id": str(mcp_tool.id), "visibility": "private"},
                agent=owner_bot,
                user=owner,
            )
        )
        assert upd_mcp_priv["success"] is True
        assert await ToolShare.filter(tool_id=mcp_tool.id).count() == 0

        # Finding 9b: reader lacks tool:update / tool:delete & workflow:update schemas
        reader_names = {
            s["function"]["name"]
            for s in await build_colsland_bot_platform_tools(reader_bot, reader.id)
        }
        assert "platform_update_mcp_server" not in reader_names
        assert "platform_delete_mcp_server" not in reader_names
        assert "platform_add_workflow_node" not in reader_names
        assert "platform_delete_workflow_node" not in reader_names
        assert "platform_update_workflow_edges" not in reader_names
        assert "platform_list_conversations" not in reader_names
        assert "platform_get_conversation" not in reader_names
        assert "platform_delete_conversation" not in reader_names

        # Viewer membership cannot bypass tool:create on MCP server creation.
        viewer = await _create_user(
            "c1_ext_viewer", permissions=("team:read", "tool:create")
        )
        _, viewer_bot = await ensure_colsland_bot(viewer)
        await TeamMember.create(id=uuid4(), team=team_a, user=viewer, role="viewer")
        viewer_mcp = json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_create_mcp_server",
                {
                    "team_id": str(team_a.id),
                    "name": "viewer_mcp",
                    "display_name": "Viewer MCP",
                    "description": "d",
                    "mcp_config": {
                        "transport": "sse",
                        "url": "https://mcp.example.com/sse",
                    },
                },
                agent=viewer_bot,
                user=viewer,
            )
        )
        assert "error" in viewer_mcp

        # Finding 14: workflow mutation checks require_write & validates before saving
        wf = await Workflow.create(
            id=uuid4(),
            team=team_a,
            name="C1 WF",
            status=WorkflowStatus.DRAFT,
            definition={"nodes": [], "edges": []},
            created_by=owner,
        )
        with patch(
            "app.services.colsland_bot_extended_tools.validate_pause_approvers",
            new=AsyncMock(return_value=["ghost_user"]),
        ):
            bad_wf = json.loads(
                await execute_colsland_bot_platform_tool(
                    "platform_add_workflow_node",
                    {
                        "workflow_id": str(wf.id),
                        "node": {"id": "p-1", "type": "pause", "data": {}},
                    },
                    agent=owner_bot,
                    user=owner,
                )
            )
            assert "error" in bad_wf
        wf_reloaded = await Workflow.get(id=wf.id)
        assert wf_reloaded.definition == {"nodes": [], "edges": []}

        # Finding 16: chunk index compaction on delete & token_count updates
        kb = await KnowledgeBase.create(
            id=uuid4(),
            team=team_a,
            name="C1 Chunk KB",
            visibility=KnowledgeBaseVisibility.TEAM,
            created_by=owner,
        )
        doc = await Document.create(
            id=uuid4(),
            knowledge_base=kb,
            name="c1.txt",
            doc_type="txt",
            status="completed",
        )
        with (
            patch(
                "app.services.colsland_bot_extended_tools.VectorStore.add_chunk_vector",
                new=AsyncMock(return_value=True),
            ),
            patch(
                "app.services.colsland_bot_extended_tools.VectorStore.delete_chunk_vector",
                new=AsyncMock(return_value=True),
            ),
            patch(
                "app.services.colsland_bot_extended_tools.index_lexical_chunk",
                new=AsyncMock(return_value=None),
            ),
            patch(
                "app.services.colsland_bot_extended_tools.kb_api._retry_lexical_document"
            ),
        ):
            c0 = json.loads(
                await execute_colsland_bot_platform_tool(
                    "platform_create_kb_chunk",
                    {
                        "kb_id": str(kb.id),
                        "doc_id": str(doc.id),
                        "content": "First chunk content here",
                    },
                    agent=owner_bot,
                    user=owner,
                )
            )
            c1 = json.loads(
                await execute_colsland_bot_platform_tool(
                    "platform_create_kb_chunk",
                    {
                        "kb_id": str(kb.id),
                        "doc_id": str(doc.id),
                        "content": "Second chunk content here",
                    },
                    agent=owner_bot,
                    user=owner,
                )
            )
            assert c0["chunk_index"] == 0
            assert c1["chunk_index"] == 1
            await _approve_and_resume(
                "platform_delete_kb_chunk",
                {
                    "kb_id": str(kb.id),
                    "doc_id": str(doc.id),
                    "chunk_id": c0["chunk_id"],
                },
                agent=owner_bot,
                user=owner,
                call_id="c1-compact-del",
            )
            remaining = await DocumentChunk.get(id=c1["chunk_id"])
            assert remaining.chunk_index == 0
            refreshed_doc = await Document.get(id=doc.id)
            assert refreshed_doc.chunk_count == 1
            assert refreshed_doc.token_count == remaining.token_count
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_extended_tools_error_and_rollback_branches():
    await _init_db()
    try:
        from app.models.tool import ToolCategory, ToolShare, ToolSharePermission
        from app.schemas.response import BusinessError, ResponseCode
        from app.services import colsland_bot_extended_tools as ext_tools
        from app.services.colsland_bot_platform_tools import BotPlatformToolContext
        from app.services.vector_store import DimensionMismatchError

        owner = await _create_user(
            "ext_err_owner",
            permissions=(
                "apikey:update",
                "team:read",
                "team:manage",
                "tool:create",
                "tool:update",
                "tool:delete",
                "kb:read",
                "kb:update",
                "kb:delete",
                "workflow:read",
                "workflow:update",
            ),
        )
        team_admin = await _create_user(
            "ext_err_admin",
            permissions=("team:read", "team:manage"),
        )
        _, owner_bot = await ensure_colsland_bot(owner)
        _, admin_bot = await ensure_colsland_bot(team_admin)

        team_a = await Team.create(
            id=uuid4(), name="Err A", description="", owner=owner
        )
        team_b = await Team.create(
            id=uuid4(), name="Err B", description="", owner=owner
        )
        await TeamMember.create(id=uuid4(), team=team_a, user=owner, role="owner")
        await TeamMember.create(id=uuid4(), team=team_a, user=team_admin, role="admin")
        await TeamMember.create(id=uuid4(), team=team_b, user=owner, role="owner")

        owner_ctx = BotPlatformToolContext(user=owner, agent=owner_bot)

        # _exec_toggle_api_key rejects non-bool is_active directly (post-approval guard).
        key = await APIKey.create(
            id=uuid4(),
            name="Guard Key",
            key_prefix="clou_grd1",
            key_hash="h",
            user=owner,
            is_active=True,
        )
        with pytest.raises(BusinessError) as exc_toggle:
            await ext_tools._exec_toggle_api_key(
                {"api_key_id": str(key.id), "is_active": "yes"},
                owner_ctx,
            )
        assert exc_toggle.value.code == ResponseCode.VALIDATION_ERROR

        # Non-owner team admin cannot transfer team ownership.
        transfer_denied = json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_transfer_team_ownership",
                {"team_id": str(team_a.id), "new_owner_id": str(team_admin.id)},
                agent=admin_bot,
                user=team_admin,
            )
        )
        assert "error" in transfer_denied

        # Tool share validation & TOCTOU guards on a team-visible tool.
        shared_tool = await Tool.create(
            id=uuid4(),
            team=team_a,
            name="team_share_tool",
            display_name="Team Share Tool",
            description="d",
            type=ToolType.CUSTOM,
            visibility=ToolVisibility.TEAM,
            created_by=owner,
        )
        missing_target = json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_share_tool",
                {
                    "tool_id": str(shared_tool.id),
                    "target_team_id": str(uuid4()),
                    "action": "share",
                },
                agent=owner_bot,
                user=owner,
            )
        )
        assert "error" in missing_target

        same_team = json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_share_tool",
                {
                    "tool_id": str(shared_tool.id),
                    "target_team_id": str(team_a.id),
                    "action": "share",
                },
                agent=owner_bot,
                user=owner,
            )
        )
        assert "error" in same_team

        with pytest.raises(BusinessError) as exc_unshare:
            await ext_tools._exec_share_tool(
                {
                    "tool_id": str(shared_tool.id),
                    "target_team_id": str(team_b.id),
                    "action": "unshare",
                },
                owner_ctx,
            )
        assert exc_unshare.value.code == ResponseCode.NOT_FOUND

        await ToolShare.create(
            id=uuid4(),
            tool=shared_tool,
            shared_with_team=team_b,
            permission=ToolSharePermission.READ_ONLY,
            shared_by=owner,
        )
        with pytest.raises(BusinessError) as exc_dup_share:
            await ext_tools._exec_share_tool(
                {
                    "tool_id": str(shared_tool.id),
                    "target_team_id": str(team_b.id),
                    "action": "share",
                },
                owner_ctx,
            )
        assert exc_dup_share.value.code == ResponseCode.DUPLICATE_NAME

        # MCP create falls back to PRIVATE/OTHER for unknown visibility/category.
        created_mcp = json.loads(
            await ext_tools._exec_create_mcp_server(
                {
                    "team_id": str(team_a.id),
                    "name": "fallback_mcp",
                    "display_name": "Fallback MCP",
                    "description": "d",
                    "mcp_config": {
                        "transport": "sse",
                        "url": "https://mcp.example.com/sse",
                    },
                    "visibility": "invalid_vis",
                    "category": "invalid_cat",
                },
                owner_ctx,
            )
        )
        assert created_mcp["success"] is True
        mcp_row = await Tool.get(id=created_mcp["id"])
        assert mcp_row.visibility == ToolVisibility.PRIVATE
        assert mcp_row.category == ToolCategory.OTHER

        # MCP update validation errors: non-dict config, invalid schema, bad visibility.
        for bad_args in (
            {"tool_id": str(mcp_row.id), "mcp_config": "not-a-dict"},
            {
                "tool_id": str(mcp_row.id),
                "mcp_config": {
                    "transport": "sse",
                    "callback_timeout_seconds": 1,
                },
            },
            {"tool_id": str(mcp_row.id), "visibility": "invalid_vis"},
        ):
            res = json.loads(
                await execute_colsland_bot_platform_tool(
                    "platform_update_mcp_server",
                    bad_args,
                    agent=owner_bot,
                    user=owner,
                )
            )
            assert "error" in res

        # KB chunk validation, rollback, cleanup error, and lexical retry branches.
        kb = await KnowledgeBase.create(
            id=uuid4(),
            team=team_a,
            name="Err Chunk KB",
            visibility=KnowledgeBaseVisibility.TEAM,
            created_by=owner,
        )
        doc = await Document.create(
            id=uuid4(),
            knowledge_base=kb,
            name="err.txt",
            doc_type="txt",
            status="completed",
        )
        existing_chunk = await DocumentChunk.create(
            id=uuid4(),
            document=doc,
            content="original chunk content",
            chunk_index=0,
            token_count=5,
        )

        # Sanitized-empty content rejected on create and update.
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_create_kb_chunk",
                {
                    "kb_id": str(kb.id),
                    "doc_id": str(doc.id),
                    "content": "<div></div>",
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
                    "chunk_id": str(existing_chunk.id),
                    "content": "<div></div>",
                },
                agent=owner_bot,
                user=owner,
            )
        )
        # Missing document rejected on update & delete prepare/exec.
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_update_kb_chunk",
                {
                    "kb_id": str(kb.id),
                    "doc_id": str(uuid4()),
                    "chunk_id": str(existing_chunk.id),
                    "content": "ok",
                },
                agent=owner_bot,
                user=owner,
            )
        )
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_delete_kb_chunk",
                {
                    "kb_id": str(kb.id),
                    "doc_id": str(uuid4()),
                    "chunk_id": str(existing_chunk.id),
                },
                agent=owner_bot,
                user=owner,
            )
        )
        with pytest.raises(BusinessError) as exc_del_doc:
            await ext_tools._exec_delete_kb_chunk(
                {
                    "kb_id": str(kb.id),
                    "doc_id": str(uuid4()),
                    "chunk_id": str(existing_chunk.id),
                },
                owner_ctx,
            )
        assert exc_del_doc.value.code == ResponseCode.DOCUMENT_NOT_FOUND

        with pytest.raises(BusinessError) as exc_del_chunk:
            await ext_tools._exec_delete_kb_chunk(
                {
                    "kb_id": str(kb.id),
                    "doc_id": str(doc.id),
                    "chunk_id": str(uuid4()),
                },
                owner_ctx,
            )
        assert exc_del_chunk.value.code == ResponseCode.NOT_FOUND

        # Create chunk: DB failure after vector creation triggers vector cleanup (even if cleanup fails).
        with (
            patch(
                "app.services.colsland_bot_extended_tools.VectorStore.add_chunk_vector",
                new=AsyncMock(return_value=True),
            ),
            patch(
                "app.services.colsland_bot_extended_tools.F",
                side_effect=RuntimeError("db counter fail"),
            ),
            patch(
                "app.services.colsland_bot_extended_tools.VectorStore.delete_chunk_vector",
                new=AsyncMock(side_effect=RuntimeError("cleanup fail")),
            ) as mock_del_vec_rollback,
        ):
            with pytest.raises(BusinessError) as exc_create_fail:
                await ext_tools._exec_create_kb_chunk(
                    {
                        "kb_id": str(kb.id),
                        "doc_id": str(doc.id),
                        "content": "rollback me",
                    },
                    owner_ctx,
                )
            assert exc_create_fail.value.code == ResponseCode.UNKNOWN_ERROR
            mock_del_vec_rollback.assert_awaited_once()
        assert await DocumentChunk.filter(document_id=doc.id).count() == 1

        # Create chunk: lexical indexing failure schedules retry instead of failing request.
        with (
            patch(
                "app.services.colsland_bot_extended_tools.VectorStore.add_chunk_vector",
                new=AsyncMock(return_value=True),
            ),
            patch(
                "app.services.colsland_bot_extended_tools.index_lexical_chunk",
                new=AsyncMock(side_effect=RuntimeError("lex down")),
            ),
            patch(
                "app.services.colsland_bot_extended_tools.kb_api._retry_lexical_document"
            ) as mock_retry_create,
        ):
            res_created = json.loads(
                await ext_tools._exec_create_kb_chunk(
                    {
                        "kb_id": str(kb.id),
                        "doc_id": str(doc.id),
                        "content": "lexical retry chunk",
                    },
                    owner_ctx,
                )
            )
            assert res_created["success"] is True
            mock_retry_create.assert_called_once_with(doc.id)

        # Update chunk: vector update returning False aborts update.
        with patch(
            "app.services.colsland_bot_extended_tools.VectorStore.update_chunk_vector",
            new=AsyncMock(return_value=False),
        ):
            with pytest.raises(BusinessError) as exc_upd_false:
                await ext_tools._exec_update_kb_chunk(
                    {
                        "kb_id": str(kb.id),
                        "doc_id": str(doc.id),
                        "chunk_id": str(existing_chunk.id),
                        "content": "should not persist",
                    },
                    owner_ctx,
                )
            assert exc_upd_false.value.code == ResponseCode.UNKNOWN_ERROR

        # Update chunk: DimensionMismatchError maps to VALIDATION_ERROR.
        with patch(
            "app.services.colsland_bot_extended_tools.VectorStore.update_chunk_vector",
            new=AsyncMock(side_effect=DimensionMismatchError("expected 1536, got 768")),
        ):
            with pytest.raises(BusinessError) as exc_dim:
                await ext_tools._exec_update_kb_chunk(
                    {
                        "kb_id": str(kb.id),
                        "doc_id": str(doc.id),
                        "chunk_id": str(existing_chunk.id),
                        "content": "wrong dims",
                    },
                    owner_ctx,
                )
            assert exc_dim.value.code == ResponseCode.VALIDATION_ERROR

        # Update chunk: DB failure after vector update attempts restore (even if restore fails).
        with (
            patch(
                "app.services.colsland_bot_extended_tools.VectorStore.update_chunk_vector",
                new=AsyncMock(return_value=True),
            ),
            patch(
                "app.services.colsland_bot_extended_tools.F",
                side_effect=RuntimeError("db counter fail"),
            ),
            patch(
                "app.services.colsland_bot_extended_tools.VectorStore.restore_chunk_vector",
                new=AsyncMock(side_effect=RuntimeError("restore fail")),
            ) as mock_restore,
        ):
            with pytest.raises(BusinessError) as exc_upd_rollback:
                await ext_tools._exec_update_kb_chunk(
                    {
                        "kb_id": str(kb.id),
                        "doc_id": str(doc.id),
                        "chunk_id": str(existing_chunk.id),
                        "content": "rollback update",
                    },
                    owner_ctx,
                )
            assert exc_upd_rollback.value.code == ResponseCode.UNKNOWN_ERROR
            mock_restore.assert_awaited_once()
        assert (await DocumentChunk.get(id=existing_chunk.id)).content == (
            "original chunk content"
        )

        # Update chunk: lexical indexing failure schedules retry.
        with (
            patch(
                "app.services.colsland_bot_extended_tools.VectorStore.update_chunk_vector",
                new=AsyncMock(return_value=True),
            ),
            patch(
                "app.services.colsland_bot_extended_tools.index_lexical_chunk",
                new=AsyncMock(side_effect=RuntimeError("lex down")),
            ),
            patch(
                "app.services.colsland_bot_extended_tools.kb_api._retry_lexical_document"
            ) as mock_retry_upd,
        ):
            res_upd = json.loads(
                await ext_tools._exec_update_kb_chunk(
                    {
                        "kb_id": str(kb.id),
                        "doc_id": str(doc.id),
                        "chunk_id": str(existing_chunk.id),
                        "content": "updated with lex retry",
                    },
                    owner_ctx,
                )
            )
            assert res_upd["success"] is True
            mock_retry_upd.assert_called_once_with(doc.id)

        # Delete chunk: vector deletion failure is logged and does not block deletion.
        with (
            patch(
                "app.services.colsland_bot_extended_tools.VectorStore.delete_chunk_vector",
                new=AsyncMock(side_effect=RuntimeError("qdrant down")),
            ),
            patch(
                "app.services.colsland_bot_extended_tools.kb_api._retry_lexical_document"
            ),
        ):
            res_del = json.loads(
                await ext_tools._exec_delete_kb_chunk(
                    {
                        "kb_id": str(kb.id),
                        "doc_id": str(doc.id),
                        "chunk_id": str(existing_chunk.id),
                    },
                    owner_ctx,
                )
            )
            assert res_del["success"] is True
        assert await DocumentChunk.get_or_none(id=existing_chunk.id) is None

        # Workflow delete node & update edges reject invalid pause approvers without saving.
        wf = await Workflow.create(
            id=uuid4(),
            team=team_a,
            name="Invalid Approver WF",
            status=WorkflowStatus.DRAFT,
            definition={
                "nodes": [
                    {"id": "user_input-1", "type": "user_input", "data": {}},
                    {"id": "answer-1", "type": "answer", "data": {}},
                ],
                "edges": [],
            },
            created_by=owner,
        )
        original_def = wf.definition
        with patch(
            "app.services.colsland_bot_extended_tools.validate_pause_approvers",
            new=AsyncMock(return_value=["ghost_user"]),
        ):
            del_node_err = json.loads(
                await execute_colsland_bot_platform_tool(
                    "platform_delete_workflow_node",
                    {"workflow_id": str(wf.id), "node_id": "answer-1"},
                    agent=owner_bot,
                    user=owner,
                )
            )
            assert "error" in del_node_err

            upd_edges_err = json.loads(
                await execute_colsland_bot_platform_tool(
                    "platform_update_workflow_edges",
                    {
                        "workflow_id": str(wf.id),
                        "edges": [
                            {
                                "id": "e1",
                                "source": "user_input-1",
                                "target": "answer-1",
                            }
                        ],
                    },
                    agent=owner_bot,
                    user=owner,
                )
            )
            assert "error" in upd_edges_err
        assert (await Workflow.get(id=wf.id)).definition == original_def
        with patch(
            "app.services.colsland_bot_extended_tools.ToolConnectionService.assert_definition_bindings_allowed",
            new=AsyncMock(
                side_effect=BusinessError(
                    code=ResponseCode.TOOL_CONNECTION_INVALID,
                    msg_key="tool_connection_invalid",
                    status_code=400,
                )
            ),
        ) as mock_binding_check:
            bind_err = json.loads(
                await execute_colsland_bot_platform_tool(
                    "platform_update_workflow_edges",
                    {
                        "workflow_id": str(wf.id),
                        "edges": [
                            {
                                "id": "e1",
                                "source": "user_input-1",
                                "target": "answer-1",
                            }
                        ],
                    },
                    agent=owner_bot,
                    user=owner,
                )
            )
            assert "error" in bind_err
            mock_binding_check.assert_awaited_once()
        wf_after_bind_reject = await Workflow.get(id=wf.id)
        assert wf_after_bind_reject.definition == original_def
        assert wf_after_bind_reject.version == 1
    finally:
        await Tortoise.close_connections()
