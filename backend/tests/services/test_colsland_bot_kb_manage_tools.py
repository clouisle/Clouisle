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
            ) as mock_dispatch_add,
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
            assert (
                mock_dispatch_add.call_args.kwargs["status"]
                == DocumentStatus.PROCESSING.value
            )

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
        ) as mock_dispatch_reindex:
            reindexed_pending = json.loads(
                await execute_colsland_bot_platform_tool(
                    "platform_reindex_kb_document",
                    {"kb_id": kb_id, "doc_id": md_doc["id"]},
                    agent=owner_bot,
                    user=owner,
                )
            )
            assert reindexed_pending["success"] is True
            assert (
                mock_dispatch_reindex.call_args.kwargs["status"]
                == DocumentStatus.PROCESSING.value
            )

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
                "app.services.colsland_bot_kb_manage_tools.VectorStore.delete_kb_vectors",
                new=AsyncMock(return_value=0),
            ),
            patch(
                "app.services.colsland_bot_kb_manage_tools.delete_lexical_document",
                new=AsyncMock(return_value=None),
            ),
            patch(
                "app.services.colsland_bot_kb_manage_tools.document_processor.delete_media_assets",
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


@pytest.mark.anyio
async def test_group_c1_kb_manage_regressions():
    await _init_db()
    try:
        from app.models.feishu_knowledge import FeishuKnowledgeSource

        admin = await _create_user(
            "kb_c1_admin",
            permissions=("team:read", "kb:read", "kb:delete"),
        )
        member_owner = await _create_user(
            "kb_c1_member_owner",
            permissions=("team:read", "kb:read", "kb:delete"),
        )
        consumer = await _create_user(
            "kb_c1_consumer",
            permissions=("team:read", "kb:read"),
        )
        _, admin_bot = await ensure_colsland_bot(admin)
        _, mo_bot = await ensure_colsland_bot(member_owner)
        _, consumer_bot = await ensure_colsland_bot(consumer)

        owner_team = await Team.create(
            id=uuid4(), name="KB Owner Team", description="", owner=admin
        )
        consumer_team = await Team.create(
            id=uuid4(), name="KB Consumer Team", description="", owner=consumer
        )
        await TeamMember.create(id=uuid4(), team=owner_team, user=admin, role="owner")
        await TeamMember.create(
            id=uuid4(), team=owner_team, user=member_owner, role="member"
        )
        await TeamMember.create(
            id=uuid4(), team=consumer_team, user=consumer, role="owner"
        )

        kb = await KnowledgeBase.create(
            id=uuid4(),
            team=owner_team,
            created_by=member_owner,
            name="Shared C1 KB",
            visibility=KnowledgeBaseVisibility.TEAM,
            document_count=1,
            total_chunks=2,
            total_tokens=20,
        )
        await KnowledgeBaseShare.create(
            id=uuid4(),
            knowledge_base=kb,
            shared_with_team=consumer_team,
            permission="read_only",
            shared_by=admin,
        )

        # Shared-consumer team can read the KB but cannot see owner-team share topology.
        shared_detail = json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_get_kb",
                {"kb_id": str(kb.id)},
                agent=consumer_bot,
                user=consumer,
            )
        )
        assert "error" not in shared_detail
        assert "shares" not in shared_detail

        # Owner team member still sees the KB's shares list.
        owner_detail = json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_get_kb",
                {"kb_id": str(kb.id)},
                agent=admin_bot,
                user=admin,
            )
        )
        assert len(owner_detail["shares"]) == 1
        assert owner_detail["shares"][0]["team_id"] == str(consumer_team.id)

        # Finding 11: non-admin creator cannot delete KB (allow_owner_write=False)
        del_denied = json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_delete_kb",
                {"kb_id": str(kb.id)},
                agent=mo_bot,
                user=member_owner,
            )
        )
        assert "error" in del_denied

        # Finding 11: KB with Feishu sync source cannot be deleted
        await FeishuKnowledgeSource.create(
            id=uuid4(),
            knowledge_base=kb,
            space_id="space_1",
            name="Wiki",
        )
        feishu_denied = json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_delete_kb",
                {"kb_id": str(kb.id)},
                agent=admin_bot,
                user=admin,
            )
        )
        assert "error" in feishu_denied
        await FeishuKnowledgeSource.filter(knowledge_base_id=kb.id).delete()

        # Finding 13: delete_kb_document revokes Celery task, cleans pointer media & wechat
        pointer_id = uuid4()
        doc = await Document.create(
            id=uuid4(),
            knowledge_base=kb,
            name="pending.md",
            doc_type=DocumentType.MD.value,
            status=DocumentStatus.PENDING.value,
            chunk_count=2,
            token_count=20,
            metadata={
                "task_id": "task-123",
                "media_storage_document_id": str(pointer_id),
                "source": "wechat",
            },
        )
        with (
            patch("app.core.celery.celery_app.control.revoke") as mock_revoke,
            patch(
                "app.services.colsland_bot_kb_manage_tools.VectorStore.delete_document_vectors",
                new=AsyncMock(return_value=None),
            ),
            patch(
                "app.services.colsland_bot_kb_manage_tools.document_processor.delete_media_assets",
                new=AsyncMock(return_value=None),
            ) as mock_del_media,
            patch(
                "app.services.wechat_cleanup.delete_collection_originals",
                new=AsyncMock(return_value=None),
            ) as mock_del_wechat,
        ):
            res = await _approve_and_resume(
                "platform_delete_kb_document",
                {"kb_id": str(kb.id), "doc_id": str(doc.id)},
                agent=admin_bot,
                user=admin,
                call_id="c1-del-doc-full",
            )
            assert res["success"] is True
            mock_revoke.assert_called_once_with("task-123", terminate=True)
            assert mock_del_media.await_count == 2
            mock_del_wechat.assert_awaited_once()
        refreshed_kb = await KnowledgeBase.get(id=kb.id)
        assert refreshed_kb.document_count == 0
        assert refreshed_kb.total_chunks == 0
        assert refreshed_kb.total_tokens == 0
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_kb_manage_error_cleanup_and_edge_branches():
    await _init_db()
    try:
        from app.api.v1.endpoints import knowledge_bases as kb_api
        from app.models.feishu_knowledge import FeishuKnowledgeSource
        from app.models.wechat_knowledge import (
            WeChatKnowledgeBinding,
            WeChatKnowledgeItem,
            WeChatKnowledgeReceipt,
        )
        from app.schemas.response import BusinessError, ResponseCode
        from app.services import colsland_bot_kb_manage_tools as kb_tools
        from app.services.colsland_bot_platform_tools import BotPlatformToolContext

        admin = await _create_user(
            "kb_err_admin",
            permissions=("team:read", "kb:read", "kb:create", "kb:update", "kb:delete"),
        )
        _, admin_bot = await ensure_colsland_bot(admin)

        team_a = await Team.create(
            id=uuid4(), name="KB Err A", description="", owner=admin
        )
        team_b = await Team.create(
            id=uuid4(), name="KB Err B", description="", owner=admin
        )
        await TeamMember.create(id=uuid4(), team=team_a, user=admin, role="owner")
        await TeamMember.create(id=uuid4(), team=team_b, user=admin, role="owner")

        admin_ctx = BotPlatformToolContext(user=admin, agent=admin_bot)

        # Invalid non-empty optional UUID in create_kb.
        bad_emb = json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_create_kb",
                {
                    "team_id": str(team_a.id),
                    "name": "Bad Emb KB",
                    "embedding_model_id": "not-a-uuid",
                },
                agent=admin_bot,
                user=admin,
            )
        )
        assert "error" in bad_emb

        # Missing KB returns 404 from platform_get_kb.
        missing_kb = json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_get_kb",
                {"kb_id": str(uuid4())},
                agent=admin_bot,
                user=admin,
            )
        )
        assert "error" in missing_kb

        kb = await KnowledgeBase.create(
            id=uuid4(),
            team=team_a,
            created_by=admin,
            name="Cleanup KB",
            visibility=KnowledgeBaseVisibility.TEAM,
            document_count=3,
            total_chunks=0,
            total_tokens=0,
        )
        pointer_id = uuid4()
        doc_wechat = await Document.create(
            id=uuid4(),
            knowledge_base=kb,
            name="wechat.md",
            doc_type=DocumentType.MD.value,
            status=DocumentStatus.COMPLETED.value,
            file_path="uploads/wechat.md",
            metadata={"media_storage_document_id": str(pointer_id)},
        )
        doc_bad_ptr = await Document.create(
            id=uuid4(),
            knowledge_base=kb,
            name="bad_ptr.md",
            doc_type=DocumentType.MD.value,
            status=DocumentStatus.COMPLETED.value,
            file_path="uploads/bad_ptr.md",
            metadata={"media_storage_document_id": "not-a-uuid"},
        )
        doc_fail_media = await Document.create(
            id=uuid4(),
            knowledge_base=kb,
            name="fail_media.md",
            doc_type=DocumentType.MD.value,
            status=DocumentStatus.ERROR.value,
            file_path="uploads/fail_media.md",
        )
        raw_error = "Traceback (most recent call last): pg_secret=1"
        await Document.filter(id=doc_fail_media.id).update(error_message=raw_error)
        staging_doc = await Document.create(
            id=uuid4(),
            knowledge_base=kb,
            name="staging.md",
            doc_type=DocumentType.MD.value,
            status="rechunk_staging",
        )

        # platform_get_kb tallies document status counts across visible docs only.
        kb_detail = json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_get_kb",
                {"kb_id": str(kb.id)},
                agent=admin_bot,
                user=admin,
            )
        )
        assert kb_detail["document_status_counts"][DocumentStatus.COMPLETED.value] == 2
        assert kb_detail["document_status_counts"][DocumentStatus.ERROR.value] == 1
        assert "rechunk_staging" not in kb_detail["document_status_counts"]
        assert sum(kb_detail["document_status_counts"].values()) == 3

        # platform_list_kb_documents clamps integer limit/offset and hides staging rows.
        listed_docs = json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_list_kb_documents",
                {"kb_id": str(kb.id), "limit": 2, "offset": 0},
                agent=admin_bot,
                user=admin,
            )
        )
        assert listed_docs["total"] == 3
        assert listed_docs["limit"] == 2
        assert len(listed_docs["items"]) == 2
        assert listed_docs["has_more"] is True

        staging_filtered = json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_list_kb_documents",
                {"kb_id": str(kb.id), "status": "rechunk_staging"},
                agent=admin_bot,
                user=admin,
            )
        )
        assert staging_filtered["total"] == 0
        assert staging_filtered["items"] == []

        # Raw persisted error messages are sanitized in document briefs.
        serialized_error_list = json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_list_kb_documents",
                {"kb_id": str(kb.id), "search": "fail_media"},
                agent=admin_bot,
                user=admin,
            )
        )
        assert serialized_error_list["total"] == 1
        serialized_error = serialized_error_list["items"][0]["error_message"]
        assert serialized_error == kb_api.serialize_document_error(raw_error)
        assert serialized_error != raw_error
        await staging_doc.delete()

        # _exec_share_kb TOCTOU guards: duplicate share & missing unshare.
        with pytest.raises(BusinessError) as exc_unshare:
            await kb_tools._exec_share_kb(
                {
                    "kb_id": str(kb.id),
                    "target_team_id": str(team_b.id),
                    "action": "unshare",
                },
                admin_ctx,
            )
        assert exc_unshare.value.code == ResponseCode.NOT_FOUND

        await KnowledgeBaseShare.create(
            id=uuid4(),
            knowledge_base=kb,
            shared_with_team=team_b,
            permission="read_only",
            shared_by=admin,
        )
        with pytest.raises(BusinessError) as exc_dup_share:
            await kb_tools._exec_share_kb(
                {
                    "kb_id": str(kb.id),
                    "target_team_id": str(team_b.id),
                    "action": "share",
                },
                admin_ctx,
            )
        assert exc_dup_share.value.code == ResponseCode.DUPLICATE_NAME

        # _exec_delete_kb_document tolerates Celery revoke errors & invalid media pointer.
        pending_doc = await Document.create(
            id=uuid4(),
            knowledge_base=kb,
            name="revoke_fail.md",
            doc_type=DocumentType.MD.value,
            status=DocumentStatus.PENDING.value,
            metadata={
                "task_id": "task-revoke-err",
                "media_storage_document_id": "not-a-uuid",
            },
        )
        with (
            patch(
                "app.core.celery.celery_app.control.revoke",
                side_effect=RuntimeError("broker unreachable"),
            ) as mock_revoke,
            patch(
                "app.services.colsland_bot_kb_manage_tools.VectorStore.delete_document_vectors",
                new=AsyncMock(return_value=None),
            ),
            patch(
                "app.services.colsland_bot_kb_manage_tools.document_processor.delete_media_assets",
                new=AsyncMock(return_value=None),
            ) as mock_del_doc_media,
        ):
            del_pending = json.loads(
                await kb_tools._exec_delete_kb_document(
                    {"kb_id": str(kb.id), "doc_id": str(pending_doc.id)},
                    admin_ctx,
                )
            )
            assert del_pending["success"] is True
            mock_revoke.assert_called_once_with("task-revoke-err", terminate=True)
            mock_del_doc_media.assert_awaited_once_with(kb.id, pending_doc.id)

        # _exec_delete_kb TOCTOU guard: rejects when Feishu sync source exists.
        await FeishuKnowledgeSource.create(
            id=uuid4(),
            knowledge_base=kb,
            space_id="space_exec_guard",
            name="Wiki Guard",
        )
        with pytest.raises(BusinessError) as exc_feishu:
            await kb_tools._exec_delete_kb({"kb_id": str(kb.id)}, admin_ctx)
        assert exc_feishu.value.code == ResponseCode.BAD_REQUEST
        await FeishuKnowledgeSource.filter(knowledge_base_id=kb.id).delete()

        # _exec_delete_kb cleans WeChat originals, pointer media, files, and survives errors.
        binding = await WeChatKnowledgeBinding.create(
            id=uuid4(),
            user=admin,
            wechat_user_id="wx-user-1",
            bot_id="wx-bot-1",
            token="tok",
            base_url="https://ilinkai.weixin.qq.com",
        )
        receipt = await WeChatKnowledgeReceipt.create(
            id=uuid4(),
            binding=binding,
            user=admin,
            knowledge_base=kb,
            message_id="msg-1",
            payload="{}",
        )
        await WeChatKnowledgeItem.create(
            id=uuid4(),
            receipt=receipt,
            item_index=0,
            document=doc_wechat,
            status="completed",
        )

        async def _delete_media_side_effect(_kb_id, target_doc_id):
            if target_doc_id == doc_fail_media.id:
                raise RuntimeError("media delete failed")

        with (
            patch(
                "app.services.wechat_cleanup.delete_collection_originals",
                new=AsyncMock(return_value=None),
            ) as mock_del_orig,
            patch(
                "app.services.colsland_bot_kb_manage_tools.VectorStore.delete_kb_vectors",
                new=AsyncMock(side_effect=RuntimeError("qdrant down")),
            ),
            patch(
                "app.services.colsland_bot_kb_manage_tools.delete_lexical_document",
                new=AsyncMock(side_effect=RuntimeError("lexical down")),
            ),
            patch(
                "app.services.colsland_bot_kb_manage_tools.document_processor.delete_media_assets",
                new=AsyncMock(side_effect=_delete_media_side_effect),
            ) as mock_del_media,
            patch(
                "app.services.colsland_bot_kb_manage_tools.document_processor.delete_file",
                new=AsyncMock(return_value=None),
            ) as mock_del_file,
        ):
            deleted_kb = json.loads(
                await kb_tools._exec_delete_kb({"kb_id": str(kb.id)}, admin_ctx)
            )
            assert deleted_kb["success"] is True
            assert deleted_kb["deleted_documents"] == 3
            mock_del_orig.assert_awaited_once()
            # Media cleanup called for doc_wechat + its pointer_id + doc_bad_ptr + doc_fail_media.
            called_ids = [call.args[1] for call in mock_del_media.await_args_list]
            assert doc_wechat.id in called_ids
            assert pointer_id in called_ids
            assert doc_bad_ptr.id in called_ids
            assert doc_fail_media.id in called_ids
            deleted_paths = [call.args[0] for call in mock_del_file.await_args_list]
            assert "uploads/wechat.md" in deleted_paths
            assert "uploads/bad_ptr.md" in deleted_paths
        assert await KnowledgeBase.get_or_none(id=kb.id) is None
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_kb_reindex_rejects_processing_and_revokes_pending_task():
    await _init_db()
    try:
        from app.schemas.response import BusinessError, ResponseCode
        from app.services import colsland_bot_kb_manage_tools as kb_tools
        from app.services.colsland_bot_platform_tools import BotPlatformToolContext

        owner = await _create_user(
            "kb_reindex_owner",
            permissions=("team:read", "kb:read", "kb:create", "kb:update"),
        )
        _, owner_bot = await ensure_colsland_bot(owner)
        team = await Team.create(
            id=uuid4(), name="Reindex Team", description="", owner=owner
        )
        await TeamMember.create(id=uuid4(), team=team, user=owner, role="owner")
        kb = await KnowledgeBase.create(
            id=uuid4(),
            team=team,
            created_by=owner,
            name="Reindex KB",
            visibility=KnowledgeBaseVisibility.TEAM,
            embedding_model_id=uuid4(),
        )
        ctx = BotPlatformToolContext(user=owner, agent=owner_bot)

        pending = await Document.create(
            id=uuid4(),
            knowledge_base=kb,
            name="pending.md",
            doc_type=DocumentType.MD.value,
            status=DocumentStatus.PENDING.value,
            metadata={"task_id": "pending-old-task"},
        )
        completed = await Document.create(
            id=uuid4(),
            knowledge_base=kb,
            name="completed.md",
            doc_type=DocumentType.MD.value,
            status=DocumentStatus.COMPLETED.value,
            metadata={"task_id": "completed-old-task"},
        )
        processing = await Document.create(
            id=uuid4(),
            knowledge_base=kb,
            name="processing.md",
            doc_type=DocumentType.MD.value,
            status=DocumentStatus.PROCESSING.value,
            metadata={"task_id": "processing-task"},
        )
        staging = await Document.create(
            id=uuid4(),
            knowledge_base=kb,
            name="staging.md",
            doc_type=DocumentType.MD.value,
            status="rechunk_staging",
        )

        with patch(
            "app.services.colsland_bot_kb_manage_tools.kb_api._dispatch_document_task",
            new=AsyncMock(return_value=None),
        ) as mock_dispatch:
            # Pending doc: revoke prior task before dispatching replacement.
            with patch("app.core.celery.celery_app.control.revoke") as mock_revoke:
                pending_res = json.loads(
                    await execute_colsland_bot_platform_tool(
                        "platform_reindex_kb_document",
                        {"kb_id": str(kb.id), "doc_id": str(pending.id)},
                        agent=owner_bot,
                        user=owner,
                    )
                )
            assert pending_res["success"] is True
            mock_revoke.assert_called_once_with("pending-old-task", terminate=True)
            assert mock_dispatch.await_count == 1
            assert (
                mock_dispatch.call_args.kwargs["status"]
                == DocumentStatus.PROCESSING.value
            )

            # Completed doc: staged rechunk leaves published status untouched.
            with patch("app.core.celery.celery_app.control.revoke") as mock_revoke:
                completed_res = json.loads(
                    await execute_colsland_bot_platform_tool(
                        "platform_reindex_kb_document",
                        {"kb_id": str(kb.id), "doc_id": str(completed.id)},
                        agent=owner_bot,
                        user=owner,
                    )
                )
            assert completed_res["success"] is True
            mock_revoke.assert_not_called()
            assert mock_dispatch.await_count == 2
            assert (
                mock_dispatch.call_args.kwargs["status"]
                == DocumentStatus.COMPLETED.value
            )
            assert (
                mock_dispatch.call_args.kwargs["metadata_updates"]["rechunk_settings"][
                    "chunk_size"
                ]
                == 1000
            )

            # Processing doc rejected without dispatching or revoking.
            with patch("app.core.celery.celery_app.control.revoke") as mock_revoke:
                with pytest.raises(BusinessError) as exc_processing:
                    await kb_tools._exec_reindex_kb_document(
                        {"kb_id": str(kb.id), "doc_id": str(processing.id)}, ctx
                    )
                assert exc_processing.value.code == ResponseCode.DOCUMENT_PROCESSING
                mock_revoke.assert_not_called()
            assert mock_dispatch.await_count == 2

            # Staging rows are treated as non-existent.
            with pytest.raises(BusinessError) as exc_staging:
                await kb_tools._exec_reindex_kb_document(
                    {"kb_id": str(kb.id), "doc_id": str(staging.id)}, ctx
                )
            assert exc_staging.value.code == ResponseCode.DOCUMENT_NOT_FOUND

            # Revoke failures are tolerated before dispatching.
            pending_two = await Document.create(
                id=uuid4(),
                knowledge_base=kb,
                name="pending-two.md",
                doc_type=DocumentType.MD.value,
                status=DocumentStatus.PENDING.value,
                metadata={"task_id": "pending-task-2"},
            )
            with patch(
                "app.core.celery.celery_app.control.revoke",
                side_effect=RuntimeError("broker unreachable"),
            ) as mock_revoke:
                retry_res = json.loads(
                    await execute_colsland_bot_platform_tool(
                        "platform_reindex_kb_document",
                        {"kb_id": str(kb.id), "doc_id": str(pending_two.id)},
                        agent=owner_bot,
                        user=owner,
                    )
                )
            assert retry_res["success"] is True
            mock_revoke.assert_called_once_with("pending-task-2", terminate=True)
            assert mock_dispatch.await_count == 3
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_kb_read_visibility_private_creator_without_membership():
    await _init_db()
    try:
        from app.services.knowledge_base_access import build_kb_read_visibility_filter

        creator = await _create_user("kb_private_creator")
        other = await _create_user("kb_private_other")
        member = await _create_user("kb_private_member")
        team = await Team.create(
            id=uuid4(), name="Visibility Team", description="", owner=other
        )
        # creator has created a private KB but is no longer (or never was) a member.
        await TeamMember.create(id=uuid4(), team=team, user=member, role="member")

        creator_private = await KnowledgeBase.create(
            id=uuid4(),
            team=team,
            created_by=creator,
            name="Creator Private",
            visibility=KnowledgeBaseVisibility.PRIVATE,
        )
        legacy_private = await KnowledgeBase.create(
            id=uuid4(),
            team=team,
            created_by=None,
            name="Legacy Private",
            visibility=KnowledgeBaseVisibility.PRIVATE,
        )
        other_private = await KnowledgeBase.create(
            id=uuid4(),
            team=team,
            created_by=other,
            name="Other Private",
            visibility=KnowledgeBaseVisibility.PRIVATE,
        )

        creator_filter = await build_kb_read_visibility_filter(creator)
        creator_ids = set(
            await KnowledgeBase.filter(creator_filter).values_list("id", flat=True)
        )
        assert creator_ids == {creator_private.id}

        # Legacy creator-less private KBs still require current team membership.
        member_filter = await build_kb_read_visibility_filter(member)
        member_ids = set(
            await KnowledgeBase.filter(member_filter).values_list("id", flat=True)
        )
        assert member_ids == {legacy_private.id}
        assert other_private.id not in member_ids

        # Team-scoped visibility filters keep private KBs constrained to that team.
        scoped_filter = await build_kb_read_visibility_filter(
            creator, team_id=team.id
        )
        scoped_ids = set(
            await KnowledgeBase.filter(scoped_filter).values_list("id", flat=True)
        )
        assert scoped_ids == {creator_private.id, legacy_private.id}
    finally:
        await Tortoise.close_connections()
