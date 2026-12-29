from __future__ import annotations

import json
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import pytest
from tortoise import Tortoise

from app.llm.tools.interaction import ToolInteractionRequest
from app.models.agent import Agent, AgentStatus, Conversation, Message, MessageRole
from app.models.knowledge_base import (
    Document,
    KnowledgeBase,
    KnowledgeBaseShare,
    KnowledgeBaseSharePermission,
    KnowledgeBaseVisibility,
)
from app.models.memory import EntityType, MemoryEntity, MemoryRelation, RelationType
from app.models.tool import (
    Tool,
    ToolShare,
    ToolSharePermission,
    ToolType,
    ToolVisibility,
)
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
    get_registered_platform_tools,
)
from app.services.tool_context import RuntimeToolIdentity, tool_identity_scope
from app.utils.tool_output import render_tool_output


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
async def test_completion_tools_full_lifecycle():
    await _init_db()
    try:
        all_tools = get_registered_platform_tools()
        assert len(all_tools) == 152

        admin = await _create_user(
            "admin",
            is_superuser=True,
            permissions=(
                "admin:role:read",
                "workflow:publish",
                "workflow:create",
                "tool:read",
                "tool:update",
                "tool:create",
                "kb:read",
                "kb:delete",
                "agent:read",
            ),
        )
        other = await _create_user("other")
        team_a = await Team.create(id=uuid4(), name="Team A", owner=admin)
        team_b = await Team.create(id=uuid4(), name="Team B", owner=other)
        await TeamMember.create(team=team_a, user=admin, role=TeamMemberRole.ADMIN)
        await TeamMember.create(team=team_b, user=other, role=TeamMemberRole.OWNER)

        _, bot = await ensure_colsland_bot(admin)
        schemas = await build_colsland_bot_platform_tools(bot, admin.id)
        schema_names = {s["function"]["name"] for s in schemas}
        expected = {
            "admin_list_permissions",
            "platform_unpublish_workflow",
            "platform_duplicate_workflow",
            "platform_list_tool_shares",
            "platform_unshare_tool",
            "platform_duplicate_tool",
            "platform_list_kb_shares",
            "platform_unshare_kb",
            "platform_get_kb_document",
            "platform_get_kb_stats",
            "platform_get_conversation",
            "platform_get_me",
            "platform_update_me",
            "platform_list_memory_relations",
            "platform_delete_memory_relation",
            "platform_get_agent_stats",
        }
        assert expected.issubset(schema_names)

        # 1. admin_list_permissions with filter & pagination
        p1 = json.loads(
            await execute_colsland_bot_platform_tool(
                "admin_list_permissions",
                {"limit": 2, "offset": 0, "scope": None, "search": None},
                agent=bot,
                user=admin,
            )
        )
        assert p1["total"] >= 3
        assert p1["has_more"] is True
        assert p1["next_offset"] == 2
        p_filtered = json.loads(
            await execute_colsland_bot_platform_tool(
                "admin_list_permissions",
                {"scope": "kb", "search": "kb:read", "limit": "bad"},
                agent=bot,
                user=admin,
            )
        )
        assert p_filtered["total"] == 1
        assert p_filtered["items"][0]["code"] == "kb:read"

        # 2-3. workflow unpublish (approval) & duplicate
        wf = await Workflow.create(
            id=uuid4(),
            team=team_a,
            created_by=admin,
            name="WF One",
            status=WorkflowStatus.PUBLISHED,
            definition={"nodes": [], "edges": []},
        )
        unpub = await _approve_and_resume(
            "platform_unpublish_workflow",
            {"workflow_id": str(wf.id)},
            agent=bot,
            user=admin,
            call_id="wf-unpub-1",
        )
        assert unpub["status"] == "draft"
        wf_copy = json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_duplicate_workflow",
                {"workflow_id": str(wf.id)},
                agent=bot,
                user=admin,
            )
        )
        assert wf_copy["source_workflow_id"] == str(wf.id)
        assert wf_copy["status"] == "draft"

        # 4-6. tool shares list, unshare (approval), duplicate, and not-found guards
        custom_tool = await Tool.create(
            id=uuid4(),
            team=team_a,
            name="echo_tool",
            display_name="Echo",
            description="Echo text",
            type=ToolType.CUSTOM,
            visibility=ToolVisibility.TEAM,
            parameters=[],
            is_enabled=True,
            created_by=admin,
        )
        await ToolShare.create(
            id=uuid4(),
            tool=custom_tool,
            shared_with_team=team_b,
            permission=ToolSharePermission.READ_ONLY,
            shared_by=admin,
        )
        tshares = json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_list_tool_shares",
                {"tool_id": str(custom_tool.id), "limit": 10, "offset": 0},
                agent=bot,
                user=admin,
            )
        )
        assert tshares["total"] == 1
        assert tshares["items"][0]["team_id"] == str(team_b.id)
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_list_tool_shares",
                {"tool_id": str(uuid4())},
                agent=bot,
                user=admin,
            )
        )
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_unshare_tool",
                {"tool_id": str(uuid4()), "team_id": str(team_b.id)},
                agent=bot,
                user=admin,
            )
        )
        tunshare = await _approve_and_resume(
            "platform_unshare_tool",
            {"tool_id": str(custom_tool.id), "team_id": str(team_b.id)},
            agent=bot,
            user=admin,
            call_id="tool-unshare-1",
        )
        assert tunshare["success"] is True
        tdup = json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_duplicate_tool",
                {"tool_id": str(custom_tool.id)},
                agent=bot,
                user=admin,
            )
        )
        assert tdup["source_tool_id"] == str(custom_tool.id)

        # 7-10. KB shares list, unshare (approval), doc detail, stats
        kb = await KnowledgeBase.create(
            id=uuid4(),
            team=team_a,
            created_by=admin,
            name="KB One",
            visibility=KnowledgeBaseVisibility.TEAM,
        )
        await KnowledgeBaseShare.create(
            id=uuid4(),
            knowledge_base=kb,
            shared_with_team=team_b,
            permission=KnowledgeBaseSharePermission.READ_ONLY,
            shared_by=admin,
        )
        kb_shares = json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_list_kb_shares",
                {"kb_id": str(kb.id), "limit": 10, "offset": 0},
                agent=bot,
                user=admin,
            )
        )
        assert kb_shares["total"] == 1
        # Finding 10: shared-consumer team member cannot enumerate KB shares.
        consumer = await _create_user("kb_consumer", permissions=("kb:read",))
        _, consumer_bot = await ensure_colsland_bot(consumer)
        await TeamMember.create(id=uuid4(), team=team_b, user=consumer, role="member")
        denied_shares = json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_list_kb_shares",
                {"kb_id": str(kb.id)},
                agent=consumer_bot,
                user=consumer,
            )
        )
        assert "error" in denied_shares
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_unshare_kb",
                {"kb_id": str(uuid4()), "team_id": str(team_b.id)},
                agent=bot,
                user=admin,
            )
        )
        kb_unshare = await _approve_and_resume(
            "platform_unshare_kb",
            {"kb_id": str(kb.id), "team_id": str(team_b.id)},
            agent=bot,
            user=admin,
            call_id="kb-unshare-1",
        )
        assert kb_unshare["success"] is True

        doc = await Document.create(
            id=uuid4(),
            knowledge_base=kb,
            name="guide.md",
            doc_type="markdown",
            status="completed",
            chunk_count=3,
            token_count=120,
        )
        doc_detail = json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_get_kb_document",
                {"kb_id": str(kb.id), "doc_id": str(doc.id)},
                agent=bot,
                user=admin,
            )
        )
        assert doc_detail["name"] == "guide.md"
        assert doc_detail["chunk_count"] == 3
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_get_kb_document",
                {"kb_id": str(kb.id), "doc_id": str(uuid4())},
                agent=bot,
                user=admin,
            )
        )

        with patch(
            "app.api.v1.endpoints.knowledge_bases.VectorStore.get_embedding_stats",
            new=AsyncMock(return_value={"total_vectors": 3}),
        ):
            kb_stats = json.loads(
                await execute_colsland_bot_platform_tool(
                    "platform_get_kb_stats",
                    {"kb_id": str(kb.id)},
                    agent=bot,
                    user=admin,
                )
            )
        assert kb_stats["document_count"] == 1
        assert kb_stats["total_chunks"] == 3

        staging_doc = await Document.create(
            id=uuid4(),
            knowledge_base=kb,
            name="staging.md",
            doc_type="markdown",
            status="rechunk_staging",
        )
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_get_kb_document",
                {"kb_id": str(kb.id), "doc_id": str(staging_doc.id)},
                agent=bot,
                user=admin,
            )
        )

        # 11. conversation read + IDOR + not-found + pagination
        target_agent = await Agent.create(
            id=uuid4(),
            team=team_a,
            created_by=admin,
            name="Helper Agent",
            status=AgentStatus.PUBLISHED,
        )
        conv = await Conversation.create(
            id=uuid4(), agent=target_agent, user=admin, title="QA Thread"
        )
        await Message.create(
            id=uuid4(),
            conversation=conv,
            role=MessageRole.USER,
            content="hello " * 300,
        )
        await Message.create(
            id=uuid4(),
            conversation=conv,
            role=MessageRole.ASSISTANT,
            content="hi there",
        )
        conv_page = json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_get_conversation",
                {
                    "conversation_id": str(conv.id),
                    "limit": 1,
                    "offset": 0,
                    "max_content_chars": 200,
                },
                agent=bot,
                user=admin,
            )
        )
        assert conv_page["total"] == 2
        assert conv_page["has_more"] is True
        assert conv_page["next_offset"] == 1
        assert conv_page["messages"][0]["content"].endswith("...")
        assert conv_page["messages"][0]["truncated"] is True
        assert len(conv_page["messages"][0]["content"]) == 203
        compact_conv = render_tool_output("platform_get_conversation", conv_page)
        assert "Not finished; next_offset=1" in compact_conv

        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_get_conversation",
                {"conversation_id": str(uuid4())},
                agent=bot,
                user=admin,
            )
        )
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_get_conversation",
                {"conversation_id": "not-a-uuid"},
                agent=bot,
                user=admin,
            )
        )

        # Non-superuser cannot read another user's conversation.
        _, other_bot = await ensure_colsland_bot(other)
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_get_conversation",
                {"conversation_id": str(conv.id)},
                agent=other_bot,
                user=other,
            )
        )

        # 12-13. profile get / update & validation guards
        me = json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_get_me", {}, agent=bot, user=admin
            )
        )
        assert me["username"] == "admin"
        assert "hashed_password" not in me

        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_update_me", {}, agent=bot, user=admin
            )
        )
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_update_me", {"username": "   "}, agent=bot, user=admin
            )
        )
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_update_me", {"username": "other"}, agent=bot, user=admin
            )
        )
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_update_me", {"locale": "fr"}, agent=bot, user=admin
            )
        )
        updated_me = json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_update_me",
                {
                    "username": "admin_renamed",
                    "avatar_url": "https://example.com/a.png",
                    "locale": "zh",
                },
                agent=bot,
                user=admin,
            )
        )
        assert updated_me["username"] == "admin_renamed"
        assert updated_me["locale"] == "zh"

        # 14-15. memory relations list, ownership guard, delete (approval)
        e1 = await MemoryEntity.create(
            id=uuid4(), user=admin, name="Alice", entity_type=EntityType.PERSON
        )
        e2 = await MemoryEntity.create(
            id=uuid4(), user=admin, name="Clouisle", entity_type=EntityType.PROJECT
        )
        rel = await MemoryRelation.create(
            id=uuid4(),
            user=admin,
            source_entity=e1,
            target_entity=e2,
            relation_type=RelationType.WORKS_ON,
            description="maintains",
        )
        rels = json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_list_memory_relations",
                {"relation_type": "works_on", "limit": 10, "offset": 0},
                agent=bot,
                user=admin,
            )
        )
        assert rels["total"] == 1
        assert rels["relations"][0]["source_name"] == "Alice"
        assert rels["relations"][0]["created_at"] is not None
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_delete_memory_relation",
                {"relation_id": str(uuid4())},
                agent=bot,
                user=admin,
            )
        )
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_delete_memory_relation",
                {"relation_id": str(rel.id)},
                agent=other_bot,
                user=other,
            )
        )
        deleted_rel = await _approve_and_resume(
            "platform_delete_memory_relation",
            {"relation_id": str(rel.id)},
            agent=bot,
            user=admin,
            call_id="mem-rel-del-1",
        )
        assert deleted_rel["success"] is True

        # 16. agent stats + invalid period guard
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_get_agent_stats",
                {"agent_id": str(target_agent.id), "period": "999d"},
                agent=bot,
                user=admin,
            )
        )
        with patch(
            "app.api.v1.endpoints.agent_stats.get_agent_stats",
            new=AsyncMock(
                return_value={
                    "data": {
                        "overview": {"total_conversations": 1, "total_messages": 2},
                        "tokens": {"total_tokens": 50},
                        "health": {
                            "success_rate": 0.5714285714285714,
                            "rates": [0.33333333],
                        },
                    }
                }
            ),
        ):
            stats = json.loads(
                await execute_colsland_bot_platform_tool(
                    "platform_get_agent_stats",
                    {"agent_id": str(target_agent.id), "period": "7d"},
                    agent=bot,
                    user=admin,
                )
            )
        assert stats["agent_id"] == str(target_agent.id)
        assert stats["overview"]["total_conversations"] == 1
        assert stats["health"]["success_rate"] == 0.5714
        assert stats["health"]["rates"] == [0.3333]
    finally:
        await Tortoise.close_connections()
