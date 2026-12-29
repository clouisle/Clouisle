from __future__ import annotations

import json
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import pytest
from tortoise import Tortoise

from app.llm.tools.interaction import ToolInteractionRequest
from app.models.audit_log import AuditLog
from app.models.knowledge_base import (
    Document,
    DocumentStatus,
    DocumentType,
    KnowledgeBase,
    KnowledgeBaseShare,
    KnowledgeBaseVisibility,
)
from app.models.tool_approval import ToolApprovalRequest, ToolExecution
from app.models.user import Permission, Role, Team, TeamMember, User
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
async def test_kb_lifecycle_share_documents_and_approvals():
    await _init_db()
    try:
        owner = await _create_user(
            "owner",
            permissions=("team:read", "kb:read", "kb:create", "kb:update", "kb:delete"),
        )
        _, owner_bot = await ensure_colsland_bot(owner)

        team_a = await Team.create(
            id=uuid4(), name="Team A", description="", owner=owner
        )
        team_b = await Team.create(
            id=uuid4(), name="Team B", description="", owner=owner
        )
        await TeamMember.create(id=uuid4(), team=team_a, user=owner, role="owner")
        await TeamMember.create(id=uuid4(), team=team_b, user=owner, role="owner")

        assert is_colsland_bot_platform_tool("platform_create_kb") is True
        assert (
            get_colsland_bot_platform_tool_group("platform_create_kb")
            == "KnowledgeBase"
        )
        schemas = await build_colsland_bot_platform_tools(owner_bot, owner.id)
        schema_names = {s["function"]["name"] for s in schemas}
        assert "platform_create_kb" in schema_names
        assert "platform_delete_kb_document" in schema_names
        clearable = get_colsland_bot_clearable_platform_tools()
        assert "platform_get_kb" in clearable
        assert "platform_list_kb_documents" in clearable

        # Create KB validation errors.
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_create_kb",
                {"team_id": "bad", "name": "KB1"},
                agent=owner_bot,
                user=owner,
            )
        )
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_create_kb",
                {"team_id": str(team_a.id), "name": "   "},
                agent=owner_bot,
                user=owner,
            )
        )
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_create_kb",
                {"team_id": str(team_a.id), "name": "KB1", "visibility": "bad"},
                agent=owner_bot,
                user=owner,
            )
        )

        # Create KB (private by default).
        created = json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_create_kb",
                {
                    "team_id": str(team_a.id),
                    "name": "Docs KB",
                    "description": "init",
                    "icon": "📚",
                    "settings": {"chunk_size": 800, "chunk_overlap": 100},
                },
                agent=owner_bot,
                user=owner,
            )
        )
        assert created["success"] is True
        assert created["warnings"]
        kb_id = created["id"]

        # Duplicate name rejected.
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_create_kb",
                {"team_id": str(team_a.id), "name": "Docs KB"},
                agent=owner_bot,
                user=owner,
            )
        )

        # Private KB cannot be shared.
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_share_kb",
                {"kb_id": kb_id, "target_team_id": str(team_b.id), "action": "share"},
                agent=owner_bot,
                user=owner,
            )
        )

        # Update KB to team visibility + metadata.
        updated = json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_update_kb",
                {
                    "kb_id": kb_id,
                    "name": "Docs KB v2",
                    "description": "updated",
                    "icon": "📖",
                    "visibility": KnowledgeBaseVisibility.TEAM.value,
                    "settings": {"chunk_size": 600, "chunk_overlap": 80},
                },
                agent=owner_bot,
                user=owner,
            )
        )
        assert updated["success"] is True
        assert set(updated["changed"]) == {
            "name",
            "description",
            "icon",
            "visibility",
            "settings",
        }

        # Invalid update edges.
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_update_kb",
                {"kb_id": kb_id, "name": "   "},
                agent=owner_bot,
                user=owner,
            )
        )
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_update_kb",
                {"kb_id": kb_id, "visibility": "bad"},
                agent=owner_bot,
                user=owner,
            )
        )
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_update_kb",
                {"kb_id": kb_id, "settings": "not-an-object"},
                agent=owner_bot,
                user=owner,
            )
        )
        assert (
            json.loads(
                await execute_colsland_bot_platform_tool(
                    "platform_update_kb", {"kb_id": kb_id}, agent=owner_bot, user=owner
                )
            )["changed"]
            == []
        )

        # Share & unshare validation edges + approval flow.
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_share_kb",
                {"kb_id": kb_id, "target_team_id": str(team_a.id), "action": "share"},
                agent=owner_bot,
                user=owner,
            )
        )
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_share_kb",
                {"kb_id": kb_id, "target_team_id": str(team_b.id), "action": "bad"},
                agent=owner_bot,
                user=owner,
            )
        )
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_share_kb",
                {"kb_id": kb_id, "target_team_id": str(team_b.id), "permission": "bad"},
                agent=owner_bot,
                user=owner,
            )
        )
        shared = await _approve_and_resume(
            "platform_share_kb",
            {
                "kb_id": kb_id,
                "target_team_id": str(team_b.id),
                "action": "share",
                "permission": "read_only",
            },
            agent=owner_bot,
            user=owner,
            call_id="share-kb-1",
        )
        assert shared["success"] is True
        assert await KnowledgeBaseShare.filter(
            knowledge_base_id=kb_id, shared_with_team_id=team_b.id
        ).exists()

        # Get KB shows share info.
        detail = json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_get_kb", {"kb_id": kb_id}, agent=owner_bot, user=owner
            )
        )
        assert len(detail["shares"]) == 1
        assert "document_status_counts" in detail

        # Unshare via approval.
        unshared = await _approve_and_resume(
            "platform_share_kb",
            {
                "kb_id": kb_id,
                "target_team_id": str(team_b.id),
                "action": "unshare",
            },
            agent=owner_bot,
            user=owner,
            call_id="unshare-kb-1",
        )
        assert unshared["success"] is True

        # Add documents (markdown, text, url) + validation errors.
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_add_kb_document",
                {"kb_id": kb_id, "mode": "bad", "name": "x"},
                agent=owner_bot,
                user=owner,
            )
        )
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_add_kb_document",
                {"kb_id": kb_id, "mode": "text", "name": "empty", "content": "   "},
                agent=owner_bot,
                user=owner,
            )
        )
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_add_kb_document",
                {"kb_id": kb_id, "mode": "url", "name": "missing"},
                agent=owner_bot,
                user=owner,
            )
        )

        with (
            patch(
                "app.services.colsland_bot_kb_manage_tools.document_processor.save_file",
                new=AsyncMock(return_value=None),
            ),
            patch(
                "app.services.colsland_bot_kb_manage_tools.kb_api._dispatch_document_task",
                new=AsyncMock(return_value=None),
            ),
            patch(
                "app.services.colsland_bot_kb_manage_tools.validate_external_http_url",
                return_value="https://example.com/doc",
            ),
        ):
            md_doc = json.loads(
                await execute_colsland_bot_platform_tool(
                    "platform_add_kb_document",
                    {
                        "kb_id": kb_id,
                        "mode": "markdown",
                        "name": "guide",
                        "content": "# Hello\nWorld",
                        "auto_process": True,
                    },
                    agent=owner_bot,
                    user=owner,
                )
            )
            assert md_doc["success"] is True
            assert md_doc["task_dispatched"] is True
            assert md_doc["doc_type"] == DocumentType.MD.value

            url_doc = json.loads(
                await execute_colsland_bot_platform_tool(
                    "platform_add_kb_document",
                    {
                        "kb_id": kb_id,
                        "mode": "url",
                        "name": "Example Page",
                        "source_url": "https://example.com/doc",
                    },
                    agent=owner_bot,
                    user=owner,
                )
            )
            assert url_doc["success"] is True
            assert url_doc["task_dispatched"] is False
            assert "platform_reindex_kb_document" in url_doc["next_action_hint"]
            assert md_doc["original_name"] == "guide"

        # List docs with & without filters.
        listed = json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_list_kb_documents",
                {"kb_id": kb_id, "status": "pending", "search": "guide"},
                agent=owner_bot,
                user=owner,
            )
        )
        assert listed["total"] == 1
        assert listed["has_more"] is False

        # Reindex fails clearly when KB has no embedding model configured.
        missing_emb = json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_reindex_kb_document",
                {"kb_id": kb_id, "doc_id": md_doc["id"]},
                agent=owner_bot,
                user=owner,
            )
        )
        assert "error" in missing_emb
        assert missing_emb["field"] == "embedding_model_id"

        # Configure embedding_model_id, then reindex pending & completed docs + missing doc 404.
        await KnowledgeBase.filter(id=kb_id).update(embedding_model_id=uuid4())
        with patch(
            "app.services.colsland_bot_kb_manage_tools.kb_api._dispatch_document_task",
            new=AsyncMock(return_value=None),
        ):
            reindexed_pending = json.loads(
                await execute_colsland_bot_platform_tool(
                    "platform_reindex_kb_document",
                    {"kb_id": kb_id, "doc_id": md_doc["id"]},
                    agent=owner_bot,
                    user=owner,
                )
            )
            assert reindexed_pending["success"] is True

            await Document.filter(id=url_doc["id"]).update(
                status=DocumentStatus.COMPLETED.value
            )
            reindexed_done = json.loads(
                await execute_colsland_bot_platform_tool(
                    "platform_reindex_kb_document",
                    {"kb_id": kb_id, "doc_id": url_doc["id"]},
                    agent=owner_bot,
                    user=owner,
                )
            )
            assert reindexed_done["success"] is True

        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_reindex_kb_document",
                {"kb_id": kb_id, "doc_id": str(uuid4())},
                agent=owner_bot,
                user=owner,
            )
        )

        # Delete document via approval.
        with (
            patch(
                "app.services.colsland_bot_kb_manage_tools.VectorStore.delete_document_vectors",
                new=AsyncMock(return_value=None),
            ),
            patch(
                "app.services.colsland_bot_kb_manage_tools.document_processor.delete_file",
                new=AsyncMock(return_value=None),
            ),
        ):
            del_doc = await _approve_and_resume(
                "platform_delete_kb_document",
                {"kb_id": kb_id, "doc_id": md_doc["id"]},
                agent=owner_bot,
                user=owner,
                call_id="del-doc-1",
            )
            assert del_doc["success"] is True
            assert await Document.get_or_none(id=md_doc["id"]) is None

            # Delete entire KB via approval.
            del_kb = await _approve_and_resume(
                "platform_delete_kb",
                {"kb_id": kb_id},
                agent=owner_bot,
                user=owner,
                call_id="del-kb-1",
            )
            assert del_kb["success"] is True
            assert del_kb["deleted_documents"] == 1
            assert "deleted_chunks" in del_kb
            assert await KnowledgeBase.get_or_none(id=kb_id) is None

        assert await AuditLog.filter(
            action="delete_knowledge_base", resource_id=kb_id
        ).exists()

        # Edge branches: missing KB/team/share, duplicate share/name, file_too_large, unfiltered list.
        kb2 = json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_create_kb",
                {"team_id": str(team_a.id), "name": "KB Two", "visibility": "team"},
                agent=owner_bot,
                user=owner,
            )
        )
        kb3 = json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_create_kb",
                {"team_id": str(team_a.id), "name": "KB Three", "visibility": "team"},
                agent=owner_bot,
                user=owner,
            )
        )
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_update_kb",
                {"kb_id": kb2["id"], "name": "KB Three"},
                agent=owner_bot,
                user=owner,
            )
        )
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_share_kb",
                {"kb_id": str(uuid4()), "target_team_id": str(team_b.id)},
                agent=owner_bot,
                user=owner,
            )
        )
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_share_kb",
                {"kb_id": kb2["id"], "target_team_id": str(uuid4())},
                agent=owner_bot,
                user=owner,
            )
        )
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_share_kb",
                {
                    "kb_id": kb2["id"],
                    "target_team_id": str(team_b.id),
                    "action": "unshare",
                },
                agent=owner_bot,
                user=owner,
            )
        )
        await KnowledgeBaseShare.create(
            knowledge_base_id=kb2["id"],
            shared_with_team_id=team_b.id,
            permission="read_only",
            shared_by_id=owner.id,
        )
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_share_kb",
                {
                    "kb_id": kb2["id"],
                    "target_team_id": str(team_b.id),
                    "action": "share",
                },
                agent=owner_bot,
                user=owner,
            )
        )
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_add_kb_document",
                {"kb_id": kb2["id"], "mode": "text", "name": "   ", "content": "hi"},
                agent=owner_bot,
                user=owner,
            )
        )
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_add_kb_document",
                {
                    "kb_id": kb2["id"],
                    "mode": "text",
                    "name": "huge",
                    "content": "x" * (2 * 1024 * 1024 + 10),
                },
                agent=owner_bot,
                user=owner,
            )
        )
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_delete_kb_document",
                {"kb_id": kb2["id"], "doc_id": str(uuid4())},
                agent=owner_bot,
                user=owner,
            )
        )
        assert (
            json.loads(
                await execute_colsland_bot_platform_tool(
                    "platform_list_kb_documents",
                    {"kb_id": kb3["id"], "limit": True},
                    agent=owner_bot,
                    user=owner,
                )
            )["total"]
            == 0
        )
    finally:
        await Tortoise.close_connections()
