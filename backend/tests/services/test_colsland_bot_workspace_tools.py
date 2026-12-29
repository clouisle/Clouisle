from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import pytest
from tortoise import Tortoise

from app.api.v1.endpoints import chat as chat_api
from app.api.v1.endpoints import chat_tools as chat_tools_api
from app.llm.tools.interaction import ToolInteractionRequest
from app.models.asset import Asset, AssetSource
from app.models.audit_log import AuditLog
from app.models.colsland import (
    Project,
    ProjectAsset,
    ProjectAssetFolder,
    ProjectDocument,
    ProjectMember,
    Todo,
    TodoStatusEvent,
)
from app.models.tool_approval import ToolApprovalRequest, ToolExecution
from app.models.user import Permission, Role, Team, TeamMember, User
from app.schemas.response import BusinessError, ResponseCode
from app.schemas.tool_approval import (
    ApprovalRequestStatus,
    ApprovalVote,
    ToolExecutionStatus,
)
from app.services import tool_approvals
from app.services.colsland_bot import ensure_colsland_bot
from app.services.colsland_bot_platform_tools import (
    BotPlatformToolSpec,
    build_colsland_bot_platform_tools,
    execute_colsland_bot_platform_tool,
    get_colsland_bot_clearable_platform_tools,
    get_colsland_bot_platform_display_names,
    get_colsland_bot_platform_tool_group,
    get_registered_platform_tools,
    is_colsland_bot_platform_tool,
)
from app.services.tool_context import RuntimeToolIdentity, tool_identity_scope
from app.services.tool_discovery import build_tool_discovery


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


def _make_doc_blocks(texts: list[str]) -> list[dict]:
    return [
        {
            "id": str(uuid4()),
            "type": "paragraph",
            "props": {},
            "content": [{"type": "text", "text": text, "styles": {}}],
            "children": [],
        }
        for text in texts
    ]


@pytest.mark.anyio
async def test_platform_tool_registry_rbac_discovery_and_error_handling():
    await _init_db()
    try:
        plain_user = await _create_user("plain")
        reader = await _create_user("reader", permissions=("project:read",))
        admin = await _create_user("admin", is_superuser=True)
        _, plain_bot = await ensure_colsland_bot(plain_user)
        _, reader_bot = await ensure_colsland_bot(reader)
        _, admin_bot = await ensure_colsland_bot(admin)

        registered = get_registered_platform_tools()
        assert len(registered) == 152
        assert is_colsland_bot_platform_tool("colsland_list_todos") is True
        assert is_colsland_bot_platform_tool("unknown_tool") is False
        assert get_colsland_bot_platform_tool_group("colsland_list_todos") == "Colsland"
        assert get_colsland_bot_platform_tool_group("unknown_tool") is None
        clearable = get_colsland_bot_clearable_platform_tools()
        assert "colsland_list_todos" in clearable
        assert "colsland_read_document" in clearable
        assert "colsland_list_document_history" in clearable
        assert "colsland_list_trash" in clearable
        assert "colsland_create_todo" not in clearable
        assert "colsland_delete_todo" not in clearable

        # Missing user / unknown user returns empty schemas.
        assert (
            await build_colsland_bot_platform_tools(
                SimpleNamespace(created_by_id=None)  # type: ignore[arg-type]
            )
            == []
        )
        assert (
            await build_colsland_bot_platform_tools(
                SimpleNamespace(created_by_id=uuid4())  # type: ignore[arg-type]
            )
            == []
        )

        # RBAC gating on tool schemas.
        plain_names = {
            s["function"]["name"]
            for s in await build_colsland_bot_platform_tools(plain_bot, plain_user.id)
        }
        assert plain_names == {
            "colsland_list_todos",
            "colsland_create_todo",
            "colsland_update_todo",
            "colsland_batch_update_todos",
            "colsland_delete_todo",
            "colsland_list_todo_assignees",
            "colsland_get_todo",
            "platform_list_teams",
            "platform_list_team_models",
            "platform_list_pending_approvals",
            "platform_list_tools_and_skills",
            "platform_share_tool",
            "platform_list_memories",
            "platform_delete_memory",
            "platform_list_memory_relations",
            "platform_delete_memory_relation",
            "platform_get_me",
            "platform_update_me",
            "platform_get_guide",
        }

        reader_names = {
            s["function"]["name"]
            for s in await build_colsland_bot_platform_tools(reader_bot, reader.id)
        }
        assert "colsland_list_projects" in reader_names
        assert "colsland_read_document" in reader_names
        assert "colsland_list_document_history" in reader_names
        assert "colsland_list_trash" in reader_names
        assert "colsland_create_document" not in reader_names
        assert "colsland_edit_document" not in reader_names
        assert "colsland_delete_document" not in reader_names
        assert "colsland_restore_from_trash" not in reader_names

        admin_names = {
            s["function"]["name"]
            for s in await build_colsland_bot_platform_tools(admin_bot, admin.id)
        }
        assert admin_names == set(registered.keys())

        # Localized EN/ZH display names.
        en_names = await chat_api.get_tool_display_names(admin_bot, "en")
        zh_names = get_colsland_bot_platform_display_names("zh")
        assert en_names["colsland_list_todos"] == "List Colsland Todos"
        assert zh_names["colsland_list_todos"] == "查看协屿待办"
        assert zh_names["colsland_create_document"] == "创建协屿文档"
        assert zh_names["colsland_delete_todo"] == "删除协屿待办"
        assert zh_names["colsland_edit_document"] == "编辑协屿文档"
        assert zh_names["colsland_list_trash"] == "查看项目回收站"
        assert zh_names["colsland_restore_from_trash"] == "从回收站恢复"

        # Progressive disclosure hides all colsland_* tools until discovered & loaded.
        tools = await chat_api.get_agent_tools(
            admin_bot, user_id=admin.id, is_internal_worker=True
        )
        state = await build_tool_discovery(tools, agent=admin_bot, user_id=admin.id)
        assert state is not None
        visible = {t["function"]["name"] for t in state.tools_for_turn()}
        assert "discover_tools" in visible
        assert "colsland_list_todos" not in visible
        assert "colsland_read_document" not in visible

        found_zh = json.loads(await state.execute("discover_tools", {"query": "待办"}))
        assert found_zh["tools"]
        assert all(item["group"] == "Colsland" for item in found_zh["tools"])
        found_doc = json.loads(
            await state.execute("discover_tools", {"query": "文档", "limit": 20})
        )
        assert any(
            item["name"] == "colsland_read_document" for item in found_doc["tools"]
        )
        assert "currently_loaded" in found_doc

        # load_tools / unload_tools / loaded_only inspection.
        loaded_resp = json.loads(
            await state.execute("load_tools", {"names": ["colsland_read_document"]})
        )
        assert "colsland_read_document" in loaded_resp["currently_loaded"]
        already_resp = json.loads(
            await state.execute("load_tools", {"names": ["colsland_read_document"]})
        )
        assert "already visible" in already_resp["note"]
        loaded_only = json.loads(
            await state.execute("discover_tools", {"loaded_only": True})
        )
        assert [item["name"] for item in loaded_only["tools"]] == [
            "colsland_read_document"
        ]
        unloaded_resp = json.loads(
            await state.execute("unload_tools", {"names": ["colsland_read_document"]})
        )
        assert unloaded_resp["currently_loaded"] == []

        # Direct RBAC / owner / unknown / exception checks on execute_colsland_bot_platform_tool.
        missing = json.loads(
            await execute_colsland_bot_platform_tool(
                "colsland_nonexistent", {}, agent=admin_bot, user=admin
            )
        )
        assert "error" in missing

        wrong_owner = json.loads(
            await chat_tools_api.execute_tool_call(
                "colsland_list_todos", {}, agent=plain_bot, user=reader
            )
        )
        assert "error" in wrong_owner

        forbidden_read = json.loads(
            await chat_tools_api.execute_tool_call(
                "colsland_list_projects", {}, agent=plain_bot, user=plain_user
            )
        )
        assert "error" in forbidden_read

        forbidden_create = json.loads(
            await chat_tools_api.execute_tool_call(
                "colsland_create_document", {}, agent=reader_bot, user=reader
            )
        )
        assert "error" in forbidden_create

        # Registry is_available predicate & generic exception handling.
        from app.services import colsland_bot_platform_tools as registry_mod

        async def _unavailable(_user: User) -> bool:
            return False

        async def _boom(_args: dict, _ctx) -> str:
            raise RuntimeError("unexpected boom")

        test_spec_unavail = BotPlatformToolSpec(
            name="colsland_test_unavail",
            group="Colsland",
            display_name_key="tool_colsland_list_todos",
            build_schema=lambda _u: {
                "type": "function",
                "function": {"name": "colsland_test_unavail"},
            },
            execute=_boom,
            is_available=_unavailable,
        )
        test_spec_boom = BotPlatformToolSpec(
            name="colsland_test_boom",
            group="Colsland",
            display_name_key="tool_colsland_list_todos",
            build_schema=lambda _u: {
                "type": "function",
                "function": {"name": "colsland_test_boom"},
            },
            execute=_boom,
        )
        registry_mod.register_bot_platform_tool(test_spec_unavail)
        registry_mod.register_bot_platform_tool(test_spec_boom)
        try:
            avail_names = {
                s["function"]["name"]
                for s in await build_colsland_bot_platform_tools(admin_bot, admin.id)
            }
            assert "colsland_test_unavail" not in avail_names
            boom_res = json.loads(
                await execute_colsland_bot_platform_tool(
                    "colsland_test_boom", {}, agent=admin_bot, user=admin
                )
            )
            assert "error" in boom_res
        finally:
            registry_mod._REGISTRY.pop("colsland_test_unavail", None)
            registry_mod._REGISTRY.pop("colsland_test_boom", None)
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_colsland_bot_todo_tools_end_to_end():
    await _init_db()
    try:
        alice = await _create_user(
            "alice", permissions=("project:read", "project:update")
        )
        bob = await _create_user("bob", permissions=("project:read",))
        admin = await _create_user("admin", is_superuser=True)
        team_a = await Team.create(id=uuid4(), name="Team Alpha")
        await TeamMember.create(id=uuid4(), team=team_a, user=alice, role="admin")
        await TeamMember.create(id=uuid4(), team=team_a, user=bob, role="member")
        project = await Project.create(
            id=uuid4(), team=team_a, name="Launch", created_by=alice
        )
        await ProjectMember.create(
            id=uuid4(), project=project, user=alice, role="owner"
        )
        await ProjectMember.create(id=uuid4(), project=project, user=bob, role="viewer")

        _, alice_bot = await ensure_colsland_bot(alice)
        _, bob_bot = await ensure_colsland_bot(bob)
        _, admin_bot = await ensure_colsland_bot(admin)

        # Create personal todo & project todo & subtask.
        personal = json.loads(
            await chat_tools_api.execute_tool_call(
                "colsland_create_todo",
                {
                    "title": "Buy coffee",
                    "description": "single origin " * 30,
                    "priority": "high",
                    "due_date": "2026-12-30",
                },
                agent=alice_bot,
                user=alice,
            )
        )
        assert personal["title"] == "Buy coffee"
        assert personal["due_date"] == "2026-12-30"
        assert personal["description"].endswith("…")

        proj_todo = json.loads(
            await chat_tools_api.execute_tool_call(
                "colsland_create_todo",
                {
                    "title": "Ship release",
                    "project_id": str(project.id),
                    "assignee_id": str(bob.id),
                },
                agent=alice_bot,
                user=alice,
            )
        )
        assert proj_todo["project_id"] == str(project.id)
        assert proj_todo["assignee_id"] == str(bob.id)

        subtask = json.loads(
            await chat_tools_api.execute_tool_call(
                "colsland_create_todo",
                {"title": "Tag commit", "parent_id": proj_todo["id"]},
                agent=alice_bot,
                user=alice,
            )
        )
        assert subtask["parent_id"] == proj_todo["id"]

        # Validation error from Pydantic returns sanitized error JSON.
        bad_todo = json.loads(
            await chat_tools_api.execute_tool_call(
                "colsland_create_todo",
                {"title": ""},
                agent=alice_bot,
                user=alice,
            )
        )
        assert "error" in bad_todo

        # List mine with filters.
        listed_mine = json.loads(
            await chat_tools_api.execute_tool_call(
                "colsland_list_todos",
                {
                    "keyword": "coffee",
                    "status": ["todo"],
                    "priority": ["high"],
                    "limit": "bad",
                },
                agent=alice_bot,
                user=alice,
            )
        )
        assert listed_mine["total"] == 1
        assert listed_mine["todos"][0]["id"] == personal["id"]

        # List team scope: allowed for team admin, denied for regular member.
        team_list = json.loads(
            await chat_tools_api.execute_tool_call(
                "colsland_list_todos",
                {
                    "scope": "team",
                    "team_id": str(team_a.id),
                    "project_id": str(project.id),
                },
                agent=alice_bot,
                user=alice,
            )
        )
        assert team_list["can_view_team"] is True
        assert team_list["total"] >= 1

        bob_team_denied = json.loads(
            await chat_tools_api.execute_tool_call(
                "colsland_list_todos",
                {"scope": "team", "team_id": str(team_a.id)},
                agent=bob_bot,
                user=bob,
            )
        )
        assert "error" in bob_team_denied

        # System scope: superuser only.
        sys_list = json.loads(
            await chat_tools_api.execute_tool_call(
                "colsland_list_todos",
                {"scope": "system", "limit": True},
                agent=admin_bot,
                user=admin,
            )
        )
        assert sys_list["can_view_system"] is True
        assert sys_list["total"] >= 3

        # Partial update preserves title and clears due_date on explicit null; records audit & status event.
        updated = json.loads(
            await chat_tools_api.execute_tool_call(
                "colsland_update_todo",
                {"todo_id": personal["id"], "status": "done", "due_date": None},
                agent=alice_bot,
                user=alice,
            )
        )
        assert updated["title"] == "Buy coffee"
        assert updated["status"] == "done"
        assert updated["due_date"] is None
        assert await TodoStatusEvent.filter(
            todo_id=personal["id"], status="done"
        ).exists()
        update_log = await AuditLog.filter(
            action="update_todo", resource_id=personal["id"]
        ).first()
        assert update_log is not None
        assert update_log.changes["after"]["status"] == "done"

        # Invalid UUID returns validation error.
        bad_id = json.loads(
            await chat_tools_api.execute_tool_call(
                "colsland_update_todo",
                {"todo_id": "not-a-uuid", "status": "done"},
                agent=alice_bot,
                user=alice,
            )
        )
        assert "error" in bad_id
        assert await Todo.filter(id=personal["id"]).count() == 1
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_colsland_bot_project_and_document_tools_end_to_end():
    await _init_db()
    try:
        alice = await _create_user(
            "alice", permissions=("project:read", "project:update")
        )
        bob = await _create_user("bob", permissions=("project:read", "project:update"))
        team_a = await Team.create(id=uuid4(), name="Team Alpha")
        team_b = await Team.create(id=uuid4(), name="Team Beta")
        await TeamMember.create(id=uuid4(), team=team_a, user=alice, role="owner")
        await TeamMember.create(id=uuid4(), team=team_a, user=bob, role="viewer")
        await TeamMember.create(id=uuid4(), team=team_b, user=bob, role="owner")

        proj_a = await Project.create(
            id=uuid4(),
            team=team_a,
            name="Alpha Docs",
            description="Main workspace",
            created_by=alice,
        )
        proj_b = await Project.create(
            id=uuid4(), team=team_b, name="Beta Private", created_by=bob
        )
        await ProjectMember.create(id=uuid4(), project=proj_a, user=alice, role="owner")
        await ProjectMember.create(id=uuid4(), project=proj_a, user=bob, role="viewer")
        await ProjectMember.create(id=uuid4(), project=proj_b, user=bob, role="owner")

        folder = await ProjectAssetFolder.create(
            id=uuid4(), project=proj_a, name="Specs", created_by=alice
        )
        asset = await Asset.create(
            id=uuid4(),
            storage_key="projects/2026/12/spec.pdf",
            original_filename="spec.pdf",
            display_filename="spec.pdf",
            content_type="application/pdf",
            size=123,
            checksum="a" * 64,
            source=AssetSource.UPLOAD,
            team_id=team_a.id,
            created_by_id=alice.id,
        )
        await ProjectAsset.create(
            id=uuid4(), project=proj_a, folder=folder, asset=asset, added_by=alice
        )

        _, alice_bot = await ensure_colsland_bot(alice)
        _, bob_bot = await ensure_colsland_bot(bob)

        # List projects respects access boundaries.
        listed_projs = json.loads(
            await chat_tools_api.execute_tool_call(
                "colsland_list_projects",
                {"keyword": "Alpha"},
                agent=alice_bot,
                user=alice,
            )
        )
        assert [p["id"] for p in listed_projs["projects"]] == [str(proj_a.id)]
        assert listed_projs["projects"][0]["team_id"] == str(team_a.id)
        assert listed_projs["projects"][0]["team_name"] == "Team Alpha"

        # Create document with paragraphs + AuditLog.
        created_doc = json.loads(
            await chat_tools_api.execute_tool_call(
                "colsland_create_document",
                {
                    "project_id": str(proj_a.id),
                    "folder_id": str(folder.id),
                    "title": "Architecture Plan",
                    "paragraphs": [
                        "First paragraph about caching.",
                        "Second paragraph about RAG.",
                    ],
                },
                agent=alice_bot,
                user=alice,
            )
        )
        assert created_doc["title"] == "Architecture Plan"
        assert created_doc["block_count"] == 2
        assert await AuditLog.filter(
            action="create_project_document", resource_id=created_doc["id"]
        ).exists()

        # Blank title rejected; viewer rejected with 403.
        bad_title = json.loads(
            await chat_tools_api.execute_tool_call(
                "colsland_create_document",
                {"project_id": str(proj_a.id), "title": "   "},
                agent=alice_bot,
                user=alice,
            )
        )
        assert "error" in bad_title

        viewer_denied = json.loads(
            await chat_tools_api.execute_tool_call(
                "colsland_create_document",
                {"project_id": str(proj_a.id), "title": "Nope"},
                agent=bob_bot,
                user=bob,
            )
        )
        assert "error" in viewer_denied

        # Browse project tree (all & folder-filtered).
        tree = json.loads(
            await chat_tools_api.execute_tool_call(
                "colsland_list_project_tree",
                {"project_id": str(proj_a.id)},
                agent=alice_bot,
                user=alice,
            )
        )
        assert len(tree["folders"]) == 1
        assert len(tree["documents"]) == 1
        assert len(tree["assets"]) == 1

        tree_filtered = json.loads(
            await chat_tools_api.execute_tool_call(
                "colsland_list_project_tree",
                {"project_id": str(proj_a.id), "folder_id": str(folder.id)},
                agent=alice_bot,
                user=alice,
            )
        )
        assert len(tree_filtered["documents"]) == 1

        # Read document with pagination and char budget.
        read_page = json.loads(
            await chat_tools_api.execute_tool_call(
                "colsland_read_document",
                {
                    "project_id": str(proj_a.id),
                    "document_id": created_doc["id"],
                    "offset_blocks": 0,
                    "max_blocks": 1,
                },
                agent=alice_bot,
                user=alice,
            )
        )
        assert read_page["total_blocks"] == 2
        assert read_page["returned_blocks"] == 1
        assert read_page["truncated"] is True
        assert read_page["next_offset_blocks"] == 1
        assert "caching" in read_page["blocks"][0]["text"]

        # Read single oversized block enforces max_chars truncation.
        big_doc = await ProjectDocument.create(
            id=uuid4(),
            project_id=proj_a.id,
            title="Long Doc",
            content=_make_doc_blocks(["x" * 700, "second"]),
            created_by_id=alice.id,
            updated_by_id=alice.id,
        )
        big_read = json.loads(
            await chat_tools_api.execute_tool_call(
                "colsland_read_document",
                {
                    "project_id": str(proj_a.id),
                    "document_id": str(big_doc.id),
                    "max_chars": 500,
                },
                agent=alice_bot,
                user=alice,
            )
        )
        assert big_read["truncated"] is True
        assert len(big_read["blocks"][0]["text"]) == 500
        assert big_read["next_offset_blocks"] == 0
        assert big_read["next_offset_chars"] == 500

        # The character cursor continues inside the same oversized block so the
        # truncated tail can be paged fully instead of being skipped.
        big_read_tail = json.loads(
            await chat_tools_api.execute_tool_call(
                "colsland_read_document",
                {
                    "project_id": str(proj_a.id),
                    "document_id": str(big_doc.id),
                    "offset_blocks": big_read["next_offset_blocks"],
                    "offset_chars": big_read["next_offset_chars"],
                    "max_chars": 500,
                },
                agent=alice_bot,
                user=alice,
            )
        )
        assert big_read_tail["truncated"] is False
        assert big_read_tail["returned_blocks"] == 2
        assert big_read_tail["blocks"][0]["text"] == "x" * 200
        assert big_read_tail["blocks"][1]["text"] == "second"

        # Multi-block char budget truncation stops before adding exceeding block.
        two_doc = await ProjectDocument.create(
            id=uuid4(),
            project_id=proj_a.id,
            title="Two Blocks",
            content=_make_doc_blocks(["a" * 300, "b" * 300]),
            created_by_id=alice.id,
            updated_by_id=alice.id,
        )
        two_read = json.loads(
            await chat_tools_api.execute_tool_call(
                "colsland_read_document",
                {
                    "project_id": str(proj_a.id),
                    "document_id": str(two_doc.id),
                    "max_chars": 500,
                },
                agent=alice_bot,
                user=alice,
            )
        )
        assert two_read["truncated"] is True
        assert two_read["returned_blocks"] == 1

        # Yjs authoritative document read & unready 409 handling.
        with (
            patch(
                "app.api.v1.colsland.endpoints.documents._document_has_authoritative_state",
                new=AsyncMock(return_value=True),
            ),
            patch(
                "app.services.colsland_bot_workspace_tools.build_state",
                new=AsyncMock(return_value=(None, None)),
            ),
        ):
            unready = json.loads(
                await chat_tools_api.execute_tool_call(
                    "colsland_read_document",
                    {"project_id": str(proj_a.id), "document_id": created_doc["id"]},
                    agent=alice_bot,
                    user=alice,
                )
            )
            assert "error" in unready

        # Search documents by title and body across accessible projects (skip unready doc cleanly).
        empty_q = json.loads(
            await chat_tools_api.execute_tool_call(
                "colsland_search_documents",
                {"query": "   "},
                agent=alice_bot,
                user=alice,
            )
        )
        assert "error" in empty_q

        title_hit = json.loads(
            await chat_tools_api.execute_tool_call(
                "colsland_search_documents",
                {"query": "Architecture"},
                agent=alice_bot,
                user=alice,
            )
        )
        assert len(title_hit["matches"]) == 1
        assert title_hit["matches"][0]["block_id"] is None

        body_hit = json.loads(
            await chat_tools_api.execute_tool_call(
                "colsland_search_documents",
                {"query": "RAG", "project_id": str(proj_a.id)},
                agent=alice_bot,
                user=alice,
            )
        )
        assert len(body_hit["matches"]) == 1
        assert body_hit["matches"][0]["document_id"] == created_doc["id"]

        # Unready doc is skipped during search without failing other matches.
        async def _fake_load(doc, _proj_id):
            if doc.id == big_doc.id:
                raise BusinessError(
                    code=ResponseCode.PROJECT_DOCUMENT_NOT_READY,
                    msg_key="project_document_not_ready",
                    status_code=409,
                )
            return [{"id": "b1", "text": "needle keyword inside snippet " * 10}]

        with patch(
            "app.services.colsland_bot_workspace_tools._load_document_blocks",
            side_effect=_fake_load,
        ):
            snippet_hit = json.loads(
                await chat_tools_api.execute_tool_call(
                    "colsland_search_documents",
                    {"query": "needle", "limit": 1},
                    agent=alice_bot,
                    user=alice,
                )
            )
            assert len(snippet_hit["matches"]) == 1
            assert snippet_hit["matches"][0]["snippet"].endswith("…")

        # User with no accessible projects gets empty search result.
        loner = await _create_user("loner", permissions=("project:read",))
        _, loner_bot = await ensure_colsland_bot(loner)
        loner_search = json.loads(
            await chat_tools_api.execute_tool_call(
                "colsland_search_documents",
                {"query": "anything"},
                agent=loner_bot,
                user=loner,
            )
        )
        assert loner_search == {
            "query": "anything",
            "matches": [],
            "searched_documents": 0,
        }
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_colsland_bot_doc_edit_folders_history_and_trash():
    await _init_db()
    try:
        alice = await _create_user(
            "alice", permissions=("project:read", "project:update")
        )
        editor = await _create_user(
            "editor", permissions=("project:read", "project:update")
        )
        admin = await _create_user("admin", is_superuser=True)
        team = await Team.create(id=uuid4(), name="Team Doc")
        await TeamMember.create(id=uuid4(), team=team, user=alice, role="admin")
        await TeamMember.create(id=uuid4(), team=team, user=editor, role="member")
        project = await Project.create(
            id=uuid4(), team=team, name="Docs Proj", created_by=alice
        )
        await ProjectMember.create(
            id=uuid4(), project=project, user=alice, role="owner"
        )
        await ProjectMember.create(
            id=uuid4(), project=project, user=editor, role="editor"
        )
        _, alice_bot = await ensure_colsland_bot(alice)
        _, editor_bot = await ensure_colsland_bot(editor)
        _, admin_bot = await ensure_colsland_bot(admin)

        # Create folder & nested folder, update (rename/move/root), validation errors.
        root_folder = json.loads(
            await chat_tools_api.execute_tool_call(
                "colsland_create_folder",
                {"project_id": str(project.id), "name": "Specs"},
                agent=alice_bot,
                user=alice,
            )
        )
        sub_folder = json.loads(
            await chat_tools_api.execute_tool_call(
                "colsland_create_folder",
                {
                    "project_id": str(project.id),
                    "name": "Drafts",
                    "parent_id": root_folder["id"],
                },
                agent=alice_bot,
                user=alice,
            )
        )
        assert sub_folder["parent_id"] == root_folder["id"]

        bad_folder_update = json.loads(
            await chat_tools_api.execute_tool_call(
                "colsland_update_folder",
                {"project_id": str(project.id), "folder_id": sub_folder["id"]},
                agent=alice_bot,
                user=alice,
            )
        )
        assert "error" in bad_folder_update

        renamed = json.loads(
            await chat_tools_api.execute_tool_call(
                "colsland_update_folder",
                {
                    "project_id": str(project.id),
                    "folder_id": sub_folder["id"],
                    "name": "Archives",
                },
                agent=alice_bot,
                user=alice,
            )
        )
        assert renamed["name"] == "Archives"
        assert renamed["parent_id"] == root_folder["id"]

        moved_root = json.loads(
            await chat_tools_api.execute_tool_call(
                "colsland_update_folder",
                {
                    "project_id": str(project.id),
                    "folder_id": sub_folder["id"],
                    "parent_id": None,
                },
                agent=alice_bot,
                user=alice,
            )
        )
        assert moved_root["parent_id"] is None

        # Create document with rich blocks.
        rich_doc = json.loads(
            await chat_tools_api.execute_tool_call(
                "colsland_create_document",
                {
                    "project_id": str(project.id),
                    "title": "Design Spec",
                    "folder_id": root_folder["id"],
                    "blocks": [
                        {"type": "heading", "level": 1, "text": "Overview"},
                        {"type": "paragraph", "text": "Initial content"},
                        {"type": "checkListItem", "checked": False, "text": "Review"},
                        {"type": "codeBlock", "language": "python", "text": "pass"},
                    ],
                },
                agent=alice_bot,
                user=alice,
            )
        )
        assert rich_doc["block_count"] == 4

        # JSON-only edit: validation error when neither title nor operations supplied.
        no_change = json.loads(
            await chat_tools_api.execute_tool_call(
                "colsland_edit_document",
                {"project_id": str(project.id), "document_id": rich_doc["id"]},
                agent=alice_bot,
                user=alice,
            )
        )
        assert "error" in no_change

        empty_ops = json.loads(
            await chat_tools_api.execute_tool_call(
                "colsland_edit_document",
                {
                    "project_id": str(project.id),
                    "document_id": rich_doc["id"],
                    "operations": [],
                },
                agent=alice_bot,
                user=alice,
            )
        )
        assert "error" in empty_ops

        # Title-only edit.
        title_edit = json.loads(
            await chat_tools_api.execute_tool_call(
                "colsland_edit_document",
                {
                    "project_id": str(project.id),
                    "document_id": rich_doc["id"],
                    "title": "Design Spec v2",
                },
                agent=alice_bot,
                user=alice,
            )
        )
        assert title_edit["mode"] == "title_only"
        assert title_edit["title"] == "Design Spec v2"

        # JSON block edit.
        json_edit = json.loads(
            await chat_tools_api.execute_tool_call(
                "colsland_edit_document",
                {
                    "project_id": str(project.id),
                    "document_id": rich_doc["id"],
                    "operations": [{"op": "append", "paragraphs": ["Added paragraph"]}],
                },
                agent=alice_bot,
                user=alice,
            )
        )
        assert json_edit["mode"] == "json"
        assert json_edit["total_blocks"] == 5

        audit_edit = (
            await AuditLog.filter(
                action="update_project_document",
                resource_id=rich_doc["id"],
            )
            .order_by("-created_at")
            .first()
        )
        assert audit_edit is not None

        # Live Yjs collaborative document edit + Redis broadcast + unready 409.
        from app.collab.protocol import YUpdateSource
        from app.collab.store import append_update
        from app.services.colsland_bot_doc_edit import apply_operations_to_yjs

        init_delta, _, _ = apply_operations_to_yjs(
            b"", [{"op": "append", "paragraphs": ["Live Yjs v1"]}]
        )
        await append_update(
            rich_doc["id"],
            init_delta,
            source=YUpdateSource.LOCAL_TRANSACTION,
            author_id=alice.id,
        )

        with patch(
            "app.services.colsland_bot_workspace_tools.build_state",
            new=AsyncMock(return_value=(None, None)),
        ):
            yjs_unready = json.loads(
                await chat_tools_api.execute_tool_call(
                    "colsland_edit_document",
                    {
                        "project_id": str(project.id),
                        "document_id": rich_doc["id"],
                        "operations": [{"op": "append", "paragraphs": ["Fail"]}],
                    },
                    agent=alice_bot,
                    user=alice,
                )
            )
            assert "error" in yjs_unready

        with patch(
            "app.services.colsland_bot_workspace_tools.broadcast_yjs_update",
            new=AsyncMock(return_value=True),
        ) as mock_broadcast:
            yjs_edit = json.loads(
                await chat_tools_api.execute_tool_call(
                    "colsland_edit_document",
                    {
                        "project_id": str(project.id),
                        "document_id": rich_doc["id"],
                        "operations": [{"op": "append", "paragraphs": ["Live Yjs v2"]}],
                    },
                    agent=alice_bot,
                    user=alice,
                )
            )
            assert yjs_edit["mode"] == "yjs"
            assert yjs_edit["total_blocks"] == 2
            assert yjs_edit["broadcasted"] is True
            mock_broadcast.assert_awaited_once()

        # Verify read reflects live Yjs content.
        read_live = json.loads(
            await chat_tools_api.execute_tool_call(
                "colsland_read_document",
                {"project_id": str(project.id), "document_id": rich_doc["id"]},
                agent=alice_bot,
                user=alice,
            )
        )
        assert [b["text"] for b in read_live["blocks"]] == [
            "Live Yjs v1",
            "Live Yjs v2",
        ]

        # Move document to root.
        moved_doc = json.loads(
            await chat_tools_api.execute_tool_call(
                "colsland_move_document",
                {
                    "project_id": str(project.id),
                    "document_id": rich_doc["id"],
                    "folder_id": None,
                },
                agent=alice_bot,
                user=alice,
            )
        )
        assert moved_doc["folder_id"] is None

        # Create document version marker and list history.
        bad_ver = json.loads(
            await chat_tools_api.execute_tool_call(
                "colsland_create_document_version",
                {
                    "project_id": str(project.id),
                    "document_id": rich_doc["id"],
                    "name": "bad",
                    "through_update_id": True,
                },
                agent=alice_bot,
                user=alice,
            )
        )
        assert "error" in bad_ver

        ver = json.loads(
            await chat_tools_api.execute_tool_call(
                "colsland_create_document_version",
                {
                    "project_id": str(project.id),
                    "document_id": rich_doc["id"],
                    "name": "Release 1.0",
                },
                agent=alice_bot,
                user=alice,
            )
        )
        assert ver["name"] == "Release 1.0"

        hist = json.loads(
            await chat_tools_api.execute_tool_call(
                "colsland_list_document_history",
                {"project_id": str(project.id), "document_id": rich_doc["id"]},
                agent=alice_bot,
                user=alice,
            )
        )
        assert any(m["name"] == "Release 1.0" for m in hist["version_markers"])
        assert hist["total_sessions"] >= 1

        # Trash awareness & restore for document, folder, and asset.
        from app.core.timezone import now_utc

        asset_obj = await Asset.create(
            id=uuid4(),
            storage_key="projects/trashed.txt",
            original_filename="trashed.txt",
            display_filename="trashed.txt",
            content_type="text/plain",
            size=10,
            checksum="abc123",
            source=AssetSource.UPLOAD,
            team_id=team.id,
            created_by_id=alice.id,
        )
        proj_asset = await ProjectAsset.create(
            id=uuid4(),
            project_id=project.id,
            asset_id=asset_obj.id,
            added_by_id=alice.id,
            deleted_at=now_utc(),
            deleted_by_id=alice.id,
        )
        await ProjectDocument.filter(id=rich_doc["id"]).update(
            deleted_at=now_utc(), deleted_by_id=alice.id
        )
        await ProjectAssetFolder.filter(id=sub_folder["id"]).update(
            deleted_at=now_utc(), deleted_by_id=alice.id
        )

        # Regular editor (not trash manager) cannot inspect or restore trash.
        editor_trash = json.loads(
            await chat_tools_api.execute_tool_call(
                "colsland_list_trash",
                {"project_id": str(project.id)},
                agent=editor_bot,
                user=editor,
            )
        )
        assert "error" in editor_trash

        trash = json.loads(
            await chat_tools_api.execute_tool_call(
                "colsland_list_trash",
                {"project_id": str(project.id)},
                agent=alice_bot,
                user=alice,
            )
        )
        assert trash["total_items"] == 3
        assert trash["documents"][0]["id"] == rich_doc["id"]
        assert trash["folders"][0]["id"] == sub_folder["id"]
        assert trash["assets"][0]["id"] == str(proj_asset.id)

        # Invalid item_type rejected.
        bad_restore = json.loads(
            await chat_tools_api.execute_tool_call(
                "colsland_restore_from_trash",
                {
                    "project_id": str(project.id),
                    "item_type": "invalid",
                    "item_id": str(uuid4()),
                },
                agent=alice_bot,
                user=alice,
            )
        )
        assert "error" in bad_restore

        for item_type, item_id in (
            ("document", rich_doc["id"]),
            ("folder", sub_folder["id"]),
            ("asset", str(proj_asset.id)),
        ):
            restored = json.loads(
                await chat_tools_api.execute_tool_call(
                    "colsland_restore_from_trash",
                    {
                        "project_id": str(project.id),
                        "item_type": item_type,
                        "item_id": item_id,
                    },
                    agent=admin_bot,
                    user=admin,
                )
            )
            assert restored["restored"] is True
            assert restored["item_type"] == item_type

        trash_after = json.loads(
            await chat_tools_api.execute_tool_call(
                "colsland_list_trash",
                {"project_id": str(project.id)},
                agent=alice_bot,
                user=alice,
            )
        )
        assert trash_after["total_items"] == 0
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_colsland_bot_high_risk_deletions_require_approval():
    await _init_db()
    try:
        alice = await _create_user(
            "alice", permissions=("project:read", "project:update")
        )
        bob = await _create_user("bob", permissions=("project:read",))
        loner = await _create_user("loner")
        team = await Team.create(id=uuid4(), name="Approval Team")
        await TeamMember.create(id=uuid4(), team=team, user=alice, role="admin")
        await TeamMember.create(id=uuid4(), team=team, user=bob, role="member")
        project = await Project.create(
            id=uuid4(), team=team, name="Guarded Proj", created_by=alice
        )
        await ProjectMember.create(
            id=uuid4(), project=project, user=alice, role="owner"
        )
        await ProjectMember.create(id=uuid4(), project=project, user=bob, role="viewer")

        _, alice_bot = await ensure_colsland_bot(alice)
        _, bob_bot = await ensure_colsland_bot(bob)
        _, loner_bot = await ensure_colsland_bot(loner)

        # Create todo + subtask, document, empty folder, non-empty folder.
        parent_todo = await Todo.create(
            id=uuid4(),
            title="Parent task",
            created_by_id=alice.id,
            assignee_id=bob.id,
            project_id=project.id,
            team_id=team.id,
        )
        sub_todo = await Todo.create(
            id=uuid4(),
            title="Sub task",
            created_by_id=alice.id,
            parent_id=parent_todo.id,
            project_id=project.id,
            team_id=team.id,
        )
        doc = await ProjectDocument.create(
            id=uuid4(),
            project_id=project.id,
            title="To Delete",
            content=_make_doc_blocks(["bye"]),
            created_by_id=alice.id,
            updated_by_id=alice.id,
        )
        non_empty_folder = await ProjectAssetFolder.create(
            id=uuid4(),
            project_id=project.id,
            name="NonEmpty",
            created_by_id=alice.id,
        )
        await ProjectDocument.create(
            id=uuid4(),
            project_id=project.id,
            folder_id=non_empty_folder.id,
            title="Inside Folder",
            content=[],
            created_by_id=alice.id,
            updated_by_id=alice.id,
        )
        empty_folder = await ProjectAssetFolder.create(
            id=uuid4(),
            project_id=project.id,
            name="Empty",
            created_by_id=alice.id,
        )

        # Pre-validation failures create ZERO ToolExecution rows.
        run_id = uuid4()
        with tool_identity_scope(
            RuntimeToolIdentity(
                run_id=run_id,
                run_kind="agent",
                tool_call_id="precheck-1",
                entrypoint="chat",
                interactive=True,
            )
        ):
            bob_del = json.loads(
                await chat_tools_api.execute_tool_call(
                    "colsland_delete_todo",
                    {"todo_id": str(parent_todo.id)},
                    agent=bob_bot,
                    user=bob,
                )
            )
            assert "error" in bob_del

            missing_todo = json.loads(
                await chat_tools_api.execute_tool_call(
                    "colsland_delete_todo",
                    {"todo_id": str(uuid4())},
                    agent=alice_bot,
                    user=alice,
                )
            )
            assert "error" in missing_todo

            non_empty_err = json.loads(
                await chat_tools_api.execute_tool_call(
                    "colsland_delete_folder",
                    {
                        "project_id": str(project.id),
                        "folder_id": str(non_empty_folder.id),
                        "recursive": False,
                    },
                    agent=alice_bot,
                    user=alice,
                )
            )
            assert "error" in non_empty_err

            missing_folder = json.loads(
                await chat_tools_api.execute_tool_call(
                    "colsland_delete_folder",
                    {"project_id": str(project.id), "folder_id": str(uuid4())},
                    agent=alice_bot,
                    user=alice,
                )
            )
            assert "error" in missing_folder

        assert await ToolExecution.all().count() == 0

        # Non-interactive call fails closed without deleting.
        non_interactive = json.loads(
            await chat_tools_api.execute_tool_call(
                "colsland_delete_todo",
                {"todo_id": str(parent_todo.id)},
                agent=alice_bot,
                user=alice,
            )
        )
        assert "error" in non_interactive
        assert await Todo.get_or_none(id=parent_todo.id) is not None

        # User with no teams fails closed for personal todo deletion.
        loner_todo = await Todo.create(
            id=uuid4(), title="Loner task", created_by_id=loner.id
        )
        with tool_identity_scope(
            RuntimeToolIdentity(
                run_id=run_id,
                run_kind="agent",
                tool_call_id="loner-del",
                entrypoint="chat",
                interactive=True,
            )
        ):
            no_team_res = json.loads(
                await chat_tools_api.execute_tool_call(
                    "colsland_delete_todo",
                    {"todo_id": str(loner_todo.id)},
                    agent=loner_bot,
                    user=loner,
                )
            )
            assert "error" in no_team_res
        assert await Todo.get_or_none(id=loner_todo.id) is not None

        # Workflow tool_call_prefix cancels pending execution and fails closed.
        with tool_identity_scope(
            RuntimeToolIdentity(
                run_id=run_id,
                run_kind="agent",
                tool_call_id="wf-del",
                entrypoint="chat",
                interactive=True,
                tool_call_prefix="wf_",
            )
        ):
            wf_res = json.loads(
                await chat_tools_api.execute_tool_call(
                    "colsland_delete_folder",
                    {
                        "project_id": str(project.id),
                        "folder_id": str(empty_folder.id),
                    },
                    agent=alice_bot,
                    user=alice,
                )
            )
            assert wf_res["success"] is False
        assert await ProjectAssetFolder.filter(
            id=empty_folder.id, deleted_at__isnull=True
        ).exists()

        # Full interactive approval -> resume with empty {} -> execute -> audit.
        for call_id, tool_name, args in (
            ("del-todo-1", "colsland_delete_todo", {"todo_id": str(parent_todo.id)}),
            (
                "del-doc-1",
                "colsland_delete_document",
                {"project_id": str(project.id), "document_id": str(doc.id)},
            ),
            (
                "del-folder-1",
                "colsland_delete_folder",
                {
                    "project_id": str(project.id),
                    "folder_id": str(non_empty_folder.id),
                    "recursive": True,
                },
            ),
        ):
            identity = RuntimeToolIdentity(
                run_id=run_id,
                run_kind="agent",
                tool_call_id=call_id,
                entrypoint="chat",
                interactive=True,
            )
            with tool_identity_scope(identity):
                pending = await chat_tools_api.execute_tool_call(
                    tool_name, args, agent=alice_bot, user=alice
                )
            assert isinstance(pending, ToolInteractionRequest)
            assert pending.arguments["interaction_kind"] == "tool_approval"
            execution_id = pending.arguments["execution_id"]
            execution = await ToolExecution.get(id=execution_id)
            assert execution.status == ToolExecutionStatus.AWAITING_APPROVAL
            assert execution.parameters_preview

            req = await ToolApprovalRequest.filter(
                execution_id=execution_id, status=ApprovalRequestStatus.PENDING
            ).first()
            assert req is not None
            await tool_approvals.decide_approval(
                req.id,
                alice,
                decision=ApprovalVote.APPROVE,
                idempotency_key=f"approve-{call_id}",
            )

            # Resume with empty {} matching agent_run_worker.py behavior.
            with tool_identity_scope(identity):
                resumed_raw = await chat_tools_api.execute_tool_call(
                    tool_name, {}, agent=alice_bot, user=alice
                )
            resumed = json.loads(resumed_raw)
            assert resumed.get("deleted") is True or resumed.get("trashed") is True
            done_exec = await ToolExecution.get(id=execution_id)
            assert done_exec.status == ToolExecutionStatus.SUCCEEDED

        assert await Todo.get_or_none(id=parent_todo.id) is None
        assert await Todo.get_or_none(id=sub_todo.id) is None
        assert await AuditLog.filter(
            action="delete_todo", resource_id=parent_todo.id
        ).exists()
        assert (await ProjectDocument.get(id=doc.id)).deleted_at is not None
        assert (
            await ProjectAssetFolder.get(id=non_empty_folder.id)
        ).deleted_at is not None

        # Reject path keeps target intact.
        keep_folder = await ProjectAssetFolder.create(
            id=uuid4(),
            project_id=project.id,
            name="KeepMe",
            created_by_id=alice.id,
        )
        rej_identity = RuntimeToolIdentity(
            run_id=run_id,
            run_kind="agent",
            tool_call_id="del-reject",
            entrypoint="chat",
            interactive=True,
        )
        with tool_identity_scope(rej_identity):
            rej_pending = await chat_tools_api.execute_tool_call(
                "colsland_delete_folder",
                {"project_id": str(project.id), "folder_id": str(keep_folder.id)},
                agent=alice_bot,
                user=alice,
            )
        assert isinstance(rej_pending, ToolInteractionRequest)
        rej_req = await ToolApprovalRequest.filter(
            execution_id=rej_pending.arguments["execution_id"],
            status=ApprovalRequestStatus.PENDING,
        ).first()
        assert rej_req is not None
        await tool_approvals.decide_approval(
            rej_req.id,
            alice,
            decision=ApprovalVote.REJECT,
            idempotency_key="reject-folder",
        )
        assert (await ProjectAssetFolder.get(id=keep_folder.id)).deleted_at is None

        # Post-approval runtime failure marks execution FAILED cleanly.
        vanish_doc = await ProjectDocument.create(
            id=uuid4(),
            project_id=project.id,
            title="Vanish",
            content=[],
            created_by_id=alice.id,
            updated_by_id=alice.id,
        )
        fail_identity = RuntimeToolIdentity(
            run_id=run_id,
            run_kind="agent",
            tool_call_id="del-vanish",
            entrypoint="chat",
            interactive=True,
        )
        with tool_identity_scope(fail_identity):
            fail_pending = await chat_tools_api.execute_tool_call(
                "colsland_delete_document",
                {"project_id": str(project.id), "document_id": str(vanish_doc.id)},
                agent=alice_bot,
                user=alice,
            )
        assert isinstance(fail_pending, ToolInteractionRequest)
        fail_req = await ToolApprovalRequest.filter(
            execution_id=fail_pending.arguments["execution_id"],
            status=ApprovalRequestStatus.PENDING,
        ).first()
        assert fail_req is not None
        await tool_approvals.decide_approval(
            fail_req.id,
            alice,
            decision=ApprovalVote.APPROVE,
            idempotency_key="approve-vanish",
        )
        await vanish_doc.delete()
        with tool_identity_scope(fail_identity):
            fail_res = json.loads(
                await chat_tools_api.execute_tool_call(
                    "colsland_delete_document", {}, agent=alice_bot, user=alice
                )
            )
        assert fail_res["success"] is False
        assert (
            await ToolExecution.get(id=fail_pending.arguments["execution_id"])
        ).status == ToolExecutionStatus.FAILED
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_colsland_bot_platform_approval_edge_branches():
    import asyncio
    from app.models.tool import Tool
    from app.services import colsland_bot_platform_tools as registry_mod

    await _init_db()
    try:
        alice = await _create_user(
            "alice", permissions=("project:read", "project:update")
        )
        admin = await _create_user("admin", is_superuser=True)
        team = await Team.create(id=uuid4(), name="Edge Team")
        await TeamMember.create(id=uuid4(), team=team, user=alice, role="member")
        _, alice_bot = await ensure_colsland_bot(alice)
        _, admin_bot = await ensure_colsland_bot(admin)

        # Team anchor fallback: regular member & superuser.
        assert await registry_mod._resolve_user_approval_team_id(alice) == team.id
        assert await registry_mod._resolve_user_approval_team_id(admin) == team.id

        # Mismatched operation / tool_id / non-READY status / BaseException -> OUTCOME_UNKNOWN.
        run_id = uuid4()
        todo = await Todo.create(id=uuid4(), title="Personal", created_by_id=alice.id)
        personal_identity = RuntimeToolIdentity(
            run_id=run_id,
            run_kind="agent",
            tool_call_id="edge-personal",
            entrypoint="chat",
            interactive=True,
        )
        with tool_identity_scope(personal_identity):
            pending = await chat_tools_api.execute_tool_call(
                "colsland_delete_todo",
                {"todo_id": str(todo.id)},
                agent=alice_bot,
                user=alice,
            )
        assert isinstance(pending, ToolInteractionRequest)
        exec_id = pending.arguments["execution_id"]

        # Calling a different approval tool with the same run/tool_call_id is denied.
        with tool_identity_scope(personal_identity):
            mismatch = json.loads(
                await chat_tools_api.execute_tool_call(
                    "colsland_delete_document", {}, agent=alice_bot, user=alice
                )
            )
        assert "error" in mismatch

        # Resume after rejecting (status=CANCELLED) fails with tool_execution_not_ready.
        req = await ToolApprovalRequest.filter(
            execution_id=exec_id, status=ApprovalRequestStatus.PENDING
        ).first()
        assert req is not None
        await tool_approvals.decide_approval(
            req.id, alice, decision=ApprovalVote.REJECT, idempotency_key="edge-rej"
        )
        with tool_identity_scope(personal_identity):
            not_ready = json.loads(
                await chat_tools_api.execute_tool_call(
                    "colsland_delete_todo", {}, agent=alice_bot, user=alice
                )
            )
        assert "error" in not_ready

        # Mismatched tool_id on existing execution is denied.
        from app.models.tool import ToolType

        other_tool = await Tool.create(
            id=uuid4(),
            team_id=team.id,
            name="other_edge_tool",
            display_name="Other",
            description="Other",
            type=ToolType.BUILTIN,
        )
        await ToolExecution.filter(id=exec_id).update(tool_id=other_tool.id)
        with tool_identity_scope(personal_identity):
            tool_mismatch = json.loads(
                await chat_tools_api.execute_tool_call(
                    "colsland_delete_todo", {}, agent=alice_bot, user=alice
                )
            )
        assert "error" in tool_mismatch

        # cancel_execution failure under tool_call_prefix still returns unavailable cleanly.
        prefix_identity = RuntimeToolIdentity(
            run_id=run_id,
            run_kind="agent",
            tool_call_id="edge-cancel-fail",
            entrypoint="chat",
            interactive=True,
            tool_call_prefix="wf_",
        )
        with (
            tool_identity_scope(prefix_identity),
            patch(
                "app.services.colsland_bot_platform_tools.tool_approvals.cancel_execution",
                new=AsyncMock(side_effect=RuntimeError("cancel boom")),
            ),
        ):
            cancel_err = json.loads(
                await chat_tools_api.execute_tool_call(
                    "colsland_delete_todo",
                    {"todo_id": str(todo.id)},
                    agent=alice_bot,
                    user=alice,
                )
            )
        assert cancel_err["success"] is False

        # Authorize callback failure when tool is disabled between approve & resume.
        auth_identity = RuntimeToolIdentity(
            run_id=run_id,
            run_kind="agent",
            tool_call_id="edge-auth-fail",
            entrypoint="chat",
            interactive=True,
        )
        with tool_identity_scope(auth_identity):
            p_auth = await chat_tools_api.execute_tool_call(
                "colsland_delete_todo",
                {"todo_id": str(todo.id)},
                agent=alice_bot,
                user=alice,
            )
        assert isinstance(p_auth, ToolInteractionRequest)
        e_auth_id = p_auth.arguments["execution_id"]
        r_auth = await ToolApprovalRequest.filter(
            execution_id=e_auth_id, status=ApprovalRequestStatus.PENDING
        ).first()
        assert r_auth is not None
        await tool_approvals.decide_approval(
            r_auth.id, alice, decision=ApprovalVote.APPROVE, idempotency_key="edge-auth"
        )
        await Tool.filter(name="colsland_delete_todo", team_id=team.id).update(
            is_enabled=False
        )
        with tool_identity_scope(auth_identity):
            disabled_res = json.loads(
                await chat_tools_api.execute_tool_call(
                    "colsland_delete_todo", {}, agent=alice_bot, user=alice
                )
            )
        assert "error" in disabled_res
        await Tool.filter(name="colsland_delete_todo", team_id=team.id).update(
            is_enabled=True
        )

        # BaseException (CancelledError) during approved execution marks OUTCOME_UNKNOWN.
        async def _cancel(_args: dict, _ctx) -> str:
            raise asyncio.CancelledError()

        cancel_spec = BotPlatformToolSpec(
            name="colsland_test_cancel_exec",
            group="Colsland",
            display_name_key="tool_colsland_delete_todo",
            build_schema=lambda _u: {
                "type": "function",
                "function": {
                    "name": "colsland_test_cancel_exec",
                    "description": "test",
                },
            },
            execute=_cancel,
            requires_approval=True,
        )
        registry_mod.register_bot_platform_tool(cancel_spec)
        try:
            c_identity = RuntimeToolIdentity(
                run_id=run_id,
                run_kind="agent",
                tool_call_id="edge-base-exc",
                entrypoint="chat",
                interactive=True,
            )
            with tool_identity_scope(c_identity):
                p_cancel = await execute_colsland_bot_platform_tool(
                    "colsland_test_cancel_exec", {}, agent=admin_bot, user=admin
                )
            assert isinstance(p_cancel, ToolInteractionRequest)
            ec_id = p_cancel.arguments["execution_id"]
            rc = await ToolApprovalRequest.filter(
                execution_id=ec_id, status=ApprovalRequestStatus.PENDING
            ).first()
            assert rc is not None
            await tool_approvals.decide_approval(
                rc.id,
                admin,
                decision=ApprovalVote.APPROVE,
                idempotency_key="edge-cancel",
            )
            with (
                tool_identity_scope(c_identity),
                pytest.raises(asyncio.CancelledError),
            ):
                await execute_colsland_bot_platform_tool(
                    "colsland_test_cancel_exec", {}, agent=admin_bot, user=admin
                )
            assert (
                await ToolExecution.get(id=ec_id)
            ).status == ToolExecutionStatus.OUTCOME_UNKNOWN
        finally:
            registry_mod._REGISTRY.pop("colsland_test_cancel_exec", None)
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_colsland_bot_dogfooding_improvements():
    from app.collab.protocol import YUpdateSource
    from app.collab.store import append_update
    from app.services.colsland_bot_doc_edit import apply_operations_to_yjs

    await _init_db()
    try:
        alice = await _create_user(
            "alice", permissions=("project:read", "project:update")
        )
        team = await Team.create(id=uuid4(), name="Dogfood Team")
        await TeamMember.create(id=uuid4(), team=team, user=alice, role="admin")
        project = await Project.create(
            id=uuid4(), team=team, name="Dogfood Proj", created_by=alice
        )
        await ProjectMember.create(
            id=uuid4(), project=project, user=alice, role="owner"
        )
        _, alice_bot = await ensure_colsland_bot(alice)

        # 1. Detailed validation errors on invalid todo status (shows enum hint).
        t1 = await Todo.create(id=uuid4(), title="T1", created_by_id=alice.id)
        t2 = await Todo.create(id=uuid4(), title="T2", created_by_id=alice.id)
        bad_status = json.loads(
            await chat_tools_api.execute_tool_call(
                "colsland_update_todo",
                {"todo_id": str(t1.id), "status": "archived"},
                agent=alice_bot,
                user=alice,
            )
        )
        assert "status" in bad_status["fields"]
        assert "cancelled" in bad_status["details"][0]["message"]

        # 2. Batch update todos (partial success + validation error).
        bad_batch = json.loads(
            await chat_tools_api.execute_tool_call(
                "colsland_batch_update_todos",
                {"items": []},
                agent=alice_bot,
                user=alice,
            )
        )
        assert "error" in bad_batch

        batch_res = json.loads(
            await chat_tools_api.execute_tool_call(
                "colsland_batch_update_todos",
                {
                    "items": [
                        {"todo_id": str(t1.id), "status": "done"},
                        {"todo_id": str(t2.id), "status": "cancelled"},
                        {"todo_id": str(uuid4()), "status": "done"},
                        "not-a-dict",
                    ]
                },
                agent=alice_bot,
                user=alice,
            )
        )
        assert batch_res["succeeded_count"] == 2
        assert batch_res["failed_count"] == 2
        assert (await Todo.get(id=t1.id)).status == "done"
        assert (await Todo.get(id=t2.id)).status == "cancelled"

        # 3. Unknown field error surfaces exact unknown_fields & allowed_fields.
        doc = await ProjectDocument.create(
            id=uuid4(),
            project_id=project.id,
            title="Live Doc",
            content=[],
            created_by_id=alice.id,
            updated_by_id=alice.id,
        )
        init_delta, _, _ = apply_operations_to_yjs(
            b"", [{"op": "append", "paragraphs": ["First"]}]
        )
        await append_update(
            doc.id,
            init_delta,
            source=YUpdateSource.LOCAL_TRANSACTION,
            author_id=alice.id,
        )
        read_1 = json.loads(
            await chat_tools_api.execute_tool_call(
                "colsland_read_document",
                {"project_id": str(project.id), "document_id": str(doc.id)},
                agent=alice_bot,
                user=alice,
            )
        )
        stale_version = read_1["latest_update_id"]
        assert stale_version is not None

        unknown_field_err = json.loads(
            await chat_tools_api.execute_tool_call(
                "colsland_edit_document",
                {
                    "project_id": str(project.id),
                    "document_id": str(doc.id),
                    "operations": [
                        {"op": "append", "after_block_id": "x", "paragraphs": ["y"]}
                    ],
                },
                agent=alice_bot,
                user=alice,
            )
        )
        assert unknown_field_err["unknown_fields"] == ["after_block_id"]
        assert "allowed_fields" in unknown_field_err

        # 4. Concurrent collaborator edit detection (warn mode & strict_version 409).
        peer_delta, _, _ = apply_operations_to_yjs(
            init_delta, [{"op": "append", "paragraphs": ["Collaborator note"]}]
        )
        await append_update(
            doc.id,
            peer_delta,
            source=YUpdateSource.LOCAL_TRANSACTION,
            author_id=alice.id,
        )

        strict_conflict = json.loads(
            await chat_tools_api.execute_tool_call(
                "colsland_edit_document",
                {
                    "project_id": str(project.id),
                    "document_id": str(doc.id),
                    "expected_update_id": stale_version,
                    "strict_version": True,
                    "operations": [{"op": "append", "paragraphs": ["Bot note"]}],
                },
                agent=alice_bot,
                user=alice,
            )
        )
        assert strict_conflict["expected_update_id"] == stale_version
        assert strict_conflict["current_update_id"] > stale_version
        assert "agent task" not in strict_conflict["error"].lower()
        assert "concurrently" in strict_conflict["error"].lower()

        warn_edit = json.loads(
            await chat_tools_api.execute_tool_call(
                "colsland_edit_document",
                {
                    "project_id": str(project.id),
                    "document_id": str(doc.id),
                    "expected_update_id": stale_version,
                    "operations": [{"op": "append", "paragraphs": ["Bot note"]}],
                },
                agent=alice_bot,
                user=alice,
            )
        )
        assert warn_edit["concurrent_changes"]["detected"] is True
        assert warn_edit["total_blocks_before"] == 2
        assert warn_edit["total_blocks"] == 3
        assert warn_edit["blocks_delta"] == 1
        assert warn_edit["latest_update_id"] > warn_edit["previous_update_id"]

        # Invalid expected_update_id rejected cleanly.
        bad_ver = json.loads(
            await chat_tools_api.execute_tool_call(
                "colsland_edit_document",
                {
                    "project_id": str(project.id),
                    "document_id": str(doc.id),
                    "expected_update_id": True,
                    "title": "Nope",
                },
                agent=alice_bot,
                user=alice,
            )
        )
        assert bad_ver["field"] == "expected_update_id"
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_colsland_bot_project_asset_upload_and_media_blocks():
    from app.models.asset import AssetScopeRef, AssetScopeType
    from app.models.colsland import ProjectDocumentMedia
    from app.services.colsland_bot_workspace_tools import _media_block_type_for_mime

    assert _media_block_type_for_mime("image/png") == "image"
    assert _media_block_type_for_mime("video/mp4") == "video"
    assert _media_block_type_for_mime("audio/mpeg") == "audio"
    assert _media_block_type_for_mime("application/pdf") == "file"

    await _init_db()
    try:
        alice = await _create_user(
            "alice", permissions=("project:read", "project:update")
        )
        team = await Team.create(id=uuid4(), name="Media Team")
        await TeamMember.create(id=uuid4(), team=team, user=alice, role="admin")
        project = await Project.create(
            id=uuid4(), team=team, name="Media Proj", created_by=alice
        )
        other_project = await Project.create(
            id=uuid4(), team=team, name="Other Proj", created_by=alice
        )
        await ProjectMember.create(
            id=uuid4(), project=project, user=alice, role="owner"
        )
        await ProjectMember.create(
            id=uuid4(), project=other_project, user=alice, role="owner"
        )
        _, alice_bot = await ensure_colsland_bot(alice)
        conv_id = uuid4()

        # Source exclusivity validation.
        no_src = json.loads(
            await chat_tools_api.execute_tool_call(
                "colsland_add_project_asset",
                {"project_id": str(project.id)},
                agent=alice_bot,
                user=alice,
                conversation_id=conv_id,
            )
        )
        assert "error" in no_src

        # Upload via external URL (mock fetch + _create_project_asset).
        fake_asset_url = await Asset.create(
            id=uuid4(),
            storage_key="projects/from_url.png",
            original_filename="from_url.png",
            display_filename="from_url.png",
            content_type="image/png",
            size=12,
            checksum="sum-url",
            source=AssetSource.UPLOAD,
            team_id=team.id,
            created_by_id=alice.id,
        )
        fake_link_url = await ProjectAsset.create(
            id=uuid4(),
            project_id=project.id,
            asset_id=fake_asset_url.id,
            added_by_id=alice.id,
        )
        fake_link_url.asset = fake_asset_url

        fetched_obj = SimpleNamespace(
            content=b"\x89PNG\r\n\x1a\n1234",
            content_type="image/png",
            filename="from_url.png",
            final_url="https://example.com/pic.png",
        )
        with (
            patch(
                "app.services.colsland_bot_workspace_tools.fetch_external_url",
                new=AsyncMock(return_value=fetched_obj),
            ),
            patch(
                "app.services.colsland_bot_workspace_tools.assets_api._create_project_asset",
                new=AsyncMock(return_value=fake_link_url),
            ),
        ):
            uploaded = json.loads(
                await chat_tools_api.execute_tool_call(
                    "colsland_add_project_asset",
                    {
                        "project_id": str(project.id),
                        "url": "https://example.com/pic.png",
                    },
                    agent=alice_bot,
                    user=alice,
                    conversation_id=conv_id,
                )
            )
        assert uploaded["asset_id"] == str(fake_asset_url.id)
        assert uploaded["block_type"] == "image"
        assert uploaded["url"]

        # Upload via conversation asset_ref.
        await AssetScopeRef.create(
            scope_type=AssetScopeType.CONVERSATION,
            scope_id=conv_id,
            asset_id=fake_asset_url.id,
            ref="ab12",
        )
        fake_storage = AsyncMock()
        fake_storage.read_limited = AsyncMock(return_value=b"hello pdf")
        with (
            patch(
                "app.services.upload_storage.get_upload_storage_backend",
                new=AsyncMock(return_value=fake_storage),
            ),
            patch(
                "app.services.colsland_bot_workspace_tools.assets_api._create_project_asset",
                new=AsyncMock(return_value=fake_link_url),
            ),
            patch(
                "app.services.asset_access.resolve_authorized_asset_ref",
                new=AsyncMock(return_value=fake_asset_url),
            ),
        ):
            ref_uploaded = json.loads(
                await chat_tools_api.execute_tool_call(
                    "colsland_add_project_asset",
                    {"project_id": str(project.id), "asset_ref": "ab12"},
                    agent=alice_bot,
                    user=alice,
                    conversation_id=conv_id,
                )
            )
        assert ref_uploaded["asset_id"] == str(fake_asset_url.id)

        # Sandbox export missing session fails cleanly.
        no_sess = json.loads(
            await chat_tools_api.execute_tool_call(
                "colsland_add_project_asset",
                {"project_id": str(project.id), "sandbox_path": "/workspace/a.png"},
                agent=alice_bot,
                user=alice,
                conversation_id=conv_id,
            )
        )
        assert "error" in no_sess

        # Missing conversation scope fails cleanly for asset_ref.
        no_scope = json.loads(
            await chat_tools_api.execute_tool_call(
                "colsland_add_project_asset",
                {"project_id": str(project.id), "asset_ref": "ab12"},
                agent=alice_bot,
                user=alice,
            )
        )
        assert "error" in no_scope

        # Missing document_id fails cleanly with 404.
        missing_doc = json.loads(
            await chat_tools_api.execute_tool_call(
                "colsland_add_project_asset",
                {
                    "project_id": str(project.id),
                    "document_id": str(uuid4()),
                    "url": "https://example.com/pic.png",
                },
                agent=alice_bot,
                user=alice,
            )
        )
        assert "error" in missing_doc

        # Sandbox export happy path.
        fake_export = SimpleNamespace(
            success=True,
            error=None,
            artifacts=[SimpleNamespace(asset_ref="cd34")],
        )
        with (
            patch(
                "app.services.sandbox.gateway.sandbox_gateway.submit_and_wait",
                new=AsyncMock(return_value=fake_export),
            ),
            patch(
                "app.services.asset_access.resolve_authorized_asset_ref",
                new=AsyncMock(return_value=fake_asset_url),
            ),
            patch(
                "app.services.upload_storage.get_upload_storage_backend",
                new=AsyncMock(return_value=fake_storage),
            ),
            patch(
                "app.services.colsland_bot_workspace_tools.assets_api._create_project_asset",
                new=AsyncMock(return_value=fake_link_url),
            ),
        ):
            sb_uploaded = json.loads(
                await chat_tools_api.execute_tool_call(
                    "colsland_add_project_asset",
                    {"project_id": str(project.id), "sandbox_path": "/workspace/a.png"},
                    agent=alice_bot,
                    user=alice,
                    conversation_id=conv_id,
                    session_id="sess-1",
                )
            )
        assert sb_uploaded["asset_id"] == str(fake_asset_url.id)

        # Create document with image + table blocks -> syncs ProjectDocumentMedia!
        doc_res = json.loads(
            await chat_tools_api.execute_tool_call(
                "colsland_create_document",
                {
                    "project_id": str(project.id),
                    "title": "Media & Table Doc",
                    "blocks": [
                        {
                            "type": "image",
                            "asset_id": str(fake_asset_url.id),
                            "caption": "Fig 1",
                        },
                        {"type": "table", "rows": [["Col1", "Col2"], ["v1", "v2"]]},
                    ],
                },
                agent=alice_bot,
                user=alice,
            )
        )
        assert doc_res["block_count"] == 2
        assert await ProjectDocumentMedia.filter(
            document_id=doc_res["id"], asset_id=fake_asset_url.id
        ).exists()

        # Cross-project asset IDOR blocked!
        idor = json.loads(
            await chat_tools_api.execute_tool_call(
                "colsland_create_document",
                {
                    "project_id": str(other_project.id),
                    "title": "IDOR",
                    "blocks": [{"type": "image", "asset_id": str(fake_asset_url.id)}],
                },
                agent=alice_bot,
                user=alice,
            )
        )
        assert "error" in idor

        # Yjs edit with media block records ProjectDocumentMedia.
        from app.collab.protocol import YUpdateSource
        from app.collab.store import append_update
        from app.services.colsland_bot_doc_edit import apply_operations_to_yjs

        init_delta, _, _ = apply_operations_to_yjs(
            b"", [{"op": "append", "paragraphs": ["Seed"]}]
        )
        await append_update(
            doc_res["id"],
            init_delta,
            source=YUpdateSource.LOCAL_TRANSACTION,
            author_id=alice.id,
        )
        await ProjectDocumentMedia.filter(document_id=doc_res["id"]).delete()
        with patch(
            "app.services.colsland_bot_workspace_tools.broadcast_yjs_update",
            new=AsyncMock(return_value=True),
        ):
            yjs_media = json.loads(
                await chat_tools_api.execute_tool_call(
                    "colsland_edit_document",
                    {
                        "project_id": str(project.id),
                        "document_id": doc_res["id"],
                        "operations": [
                            {
                                "op": "append",
                                "blocks": [
                                    {
                                        "type": "image",
                                        "asset_id": str(fake_asset_url.id),
                                        "caption": "Yjs Img",
                                    },
                                    {
                                        "type": "table",
                                        "rows": [["H1", "H2"], ["a", "b"]],
                                    },
                                ],
                            }
                        ],
                    },
                    agent=alice_bot,
                    user=alice,
                )
            )
        assert yjs_media["mode"] == "yjs"
        assert yjs_media["total_blocks"] == 3
        assert await ProjectDocumentMedia.filter(
            document_id=doc_res["id"], asset_id=fake_asset_url.id
        ).exists()

        # read_document exposes media/table metadata (caption, name, url, asset_id, mime, header_row).
        read_after_yjs = json.loads(
            await chat_tools_api.execute_tool_call(
                "colsland_read_document",
                {"project_id": str(project.id), "document_id": doc_res["id"]},
                agent=alice_bot,
                user=alice,
            )
        )
        img_block = read_after_yjs["blocks"][1]
        tbl_block = read_after_yjs["blocks"][2]
        assert img_block["type"] == "image"
        assert img_block["caption"] == "Yjs Img"
        assert img_block["asset_id"] == str(fake_asset_url.id)
        assert img_block["name"] == "from_url.png"
        assert img_block["url"]
        assert img_block["mime"] == "image/png"
        assert tbl_block["type"] == "table"
        assert tbl_block["header_row"] is True

        # Yjs media reconciliation deletes rows for assets removed by an edit.
        with patch(
            "app.services.colsland_bot_workspace_tools.broadcast_yjs_update",
            new=AsyncMock(return_value=True),
        ):
            removed_media = json.loads(
                await chat_tools_api.execute_tool_call(
                    "colsland_edit_document",
                    {
                        "project_id": str(project.id),
                        "document_id": doc_res["id"],
                        "operations": [
                            {
                                "op": "delete_blocks",
                                "block_ids": [img_block["id"]],
                            }
                        ],
                    },
                    agent=alice_bot,
                    user=alice,
                )
            )
        assert removed_media["mode"] == "yjs"
        assert not await ProjectDocumentMedia.filter(
            document_id=doc_res["id"], asset_id=fake_asset_url.id
        ).exists()
    finally:
        await Tortoise.close_connections()


def test_list_todos_due_enum_matches_backend():
    from app.api.v1.colsland.endpoints.todos import DUE_FILTERS
    from app.services.colsland_bot_workspace_tools import _list_todos_schema

    schema = _list_todos_schema(SimpleNamespace())  # type: ignore[arg-type]
    due_schema = schema["function"]["parameters"]["properties"]["due"]
    assert set(due_schema["enum"]) == set(DUE_FILTERS)
    assert "upcoming" not in due_schema["enum"]


@pytest.mark.anyio
async def test_project_lifecycle_create_update_and_delete_approval():
    await _init_db()
    try:
        from app.models.agent import Agent, AgentStatus, AgentVisibility
        from app.models.colsland import ProjectAgent

        alice = await _create_user(
            "alice",
            permissions=(
                "project:create",
                "project:read",
                "project:update",
                "project:delete",
            ),
        )
        bob = await _create_user("bob", permissions=("project:read",))
        outsider = await _create_user("outsider")
        _, alice_bot = await ensure_colsland_bot(alice)

        team = await Team.create(
            id=uuid4(), name="Proj Team", description="", owner=alice
        )
        await TeamMember.create(id=uuid4(), team=team, user=alice, role="owner")
        await TeamMember.create(id=uuid4(), team=team, user=bob, role="member")

        team_agent = await Agent.create(
            id=uuid4(),
            team=team,
            name="Team Agent",
            status=AgentStatus.PUBLISHED,
            visibility=AgentVisibility.TEAM,
            created_by=alice,
            is_colsland_bot=False,
        )

        # Invalid member not in team raises validation/business error.
        bad_member = json.loads(
            await execute_colsland_bot_platform_tool(
                "colsland_create_project",
                {
                    "team_id": str(team.id),
                    "name": "Bad Member Proj",
                    "member_ids": [str(outsider.id)],
                },
                agent=alice_bot,
                user=alice,
            )
        )
        assert "error" in bad_member

        # Unavailable agent id fails closed.
        bad_agent = json.loads(
            await execute_colsland_bot_platform_tool(
                "colsland_create_project",
                {
                    "team_id": str(team.id),
                    "name": "Bad Agent Proj",
                    "agent_ids": [str(uuid4())],
                },
                agent=alice_bot,
                user=alice,
            )
        )
        assert "error" in bad_agent

        # Create project with explicit member & auto-attached team agents.
        created = json.loads(
            await execute_colsland_bot_platform_tool(
                "colsland_create_project",
                {
                    "team_id": str(team.id),
                    "name": "Launch Alpha",
                    "description": "Initial desc",
                    "icon": "🚀",
                    "member_ids": [str(bob.id), str(alice.id)],
                },
                agent=alice_bot,
                user=alice,
            )
        )
        assert created["success"] is True
        project_id = created["project"]["id"]
        assert await ProjectAgent.filter(
            project_id=project_id, agent_id=team_agent.id
        ).exists()
        assert await ProjectMember.filter(project_id=project_id).count() == 2

        # Create project with explicit agent_ids=[team_agent.id].
        created_explicit = json.loads(
            await execute_colsland_bot_platform_tool(
                "colsland_create_project",
                {
                    "team_id": str(team.id),
                    "name": "Explicit Agents",
                    "agent_ids": [str(team_agent.id)],
                },
                agent=alice_bot,
                user=alice,
            )
        )
        assert created_explicit["success"] is True

        # Project members & agents lifecycle.
        added_m = json.loads(
            await execute_colsland_bot_platform_tool(
                "colsland_add_project_members",
                {"project_id": project_id, "user_ids": [str(bob.id)], "role": "viewer"},
                agent=alice_bot,
                user=alice,
            )
        )
        assert added_m["success"] is True
        upd_m = json.loads(
            await execute_colsland_bot_platform_tool(
                "colsland_update_project_member_role",
                {"project_id": project_id, "user_id": str(bob.id), "role": "editor"},
                agent=alice_bot,
                user=alice,
            )
        )
        assert upd_m["role"] == "editor"

        # Project member/agent error branches.
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "colsland_add_project_members",
                {"project_id": project_id, "user_ids": []},
                agent=alice_bot,
                user=alice,
            )
        )
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "colsland_add_project_members",
                {"project_id": project_id, "user_ids": [str(outsider.id)]},
                agent=alice_bot,
                user=alice,
            )
        )
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "colsland_update_project_member_role",
                {
                    "project_id": project_id,
                    "user_id": str(outsider.id),
                    "role": "viewer",
                },
                agent=alice_bot,
                user=alice,
            )
        )
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "colsland_update_project_member_role",
                {"project_id": project_id, "user_id": str(alice.id), "role": "editor"},
                agent=alice_bot,
                user=alice,
            )
        )
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "colsland_remove_project_member",
                {"project_id": project_id, "user_id": str(outsider.id)},
                agent=alice_bot,
                user=alice,
            )
        )
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "colsland_remove_project_member",
                {"project_id": project_id, "user_id": str(alice.id)},
                agent=alice_bot,
                user=alice,
            )
        )
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "colsland_add_project_agents",
                {"project_id": project_id, "agent_ids": []},
                agent=alice_bot,
                user=alice,
            )
        )
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "colsland_add_project_agents",
                {"project_id": project_id, "agent_ids": [str(uuid4())]},
                agent=alice_bot,
                user=alice,
            )
        )
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "colsland_remove_project_agent",
                {"project_id": project_id, "agent_id": str(uuid4())},
                agent=alice_bot,
                user=alice,
            )
        )

        exp_proj_id = created_explicit["project"]["id"]
        det_a_id = RuntimeToolIdentity(
            run_kind="agent",
            run_id=uuid4(),
            tool_call_id="rem-proj-ag-1",
            entrypoint="agent_chat",
            interactive=True,
        )
        with tool_identity_scope(det_a_id):
            paused_a = await execute_colsland_bot_platform_tool(
                "colsland_remove_project_agent",
                {"project_id": exp_proj_id, "agent_id": str(team_agent.id)},
                agent=alice_bot,
                user=alice,
            )
        assert isinstance(paused_a, ToolInteractionRequest)
        req_a = await ToolApprovalRequest.filter(
            execution_id=paused_a.arguments["execution_id"],
            status=ApprovalRequestStatus.PENDING,
        ).first()
        assert req_a is not None
        await tool_approvals.decide_approval(
            req_a.id,
            alice,
            decision=ApprovalVote.APPROVE,
            reason="ok",
            idempotency_key="approve-rem-pa-1",
        )
        with tool_identity_scope(det_a_id):
            rem_a = json.loads(
                await execute_colsland_bot_platform_tool(
                    "colsland_remove_project_agent", {}, agent=alice_bot, user=alice
                )
            )
        assert rem_a["success"] is True

        add_a = json.loads(
            await execute_colsland_bot_platform_tool(
                "colsland_add_project_agents",
                {"project_id": exp_proj_id, "agent_ids": [str(team_agent.id)]},
                agent=alice_bot,
                user=alice,
            )
        )
        assert add_a["success"] is True

        rem_m_id = RuntimeToolIdentity(
            run_kind="agent",
            run_id=uuid4(),
            tool_call_id="rem-proj-mem-1",
            entrypoint="agent_chat",
            interactive=True,
        )
        with tool_identity_scope(rem_m_id):
            paused_m = await execute_colsland_bot_platform_tool(
                "colsland_remove_project_member",
                {"project_id": project_id, "user_id": str(bob.id)},
                agent=alice_bot,
                user=alice,
            )
        assert isinstance(paused_m, ToolInteractionRequest)
        req_m = await ToolApprovalRequest.filter(
            execution_id=paused_m.arguments["execution_id"],
            status=ApprovalRequestStatus.PENDING,
        ).first()
        assert req_m is not None
        await tool_approvals.decide_approval(
            req_m.id,
            alice,
            decision=ApprovalVote.APPROVE,
            reason="ok",
            idempotency_key="approve-rem-pm-1",
        )
        with tool_identity_scope(rem_m_id):
            rem_m = json.loads(
                await execute_colsland_bot_platform_tool(
                    "colsland_remove_project_member", {}, agent=alice_bot, user=alice
                )
            )
        assert rem_m["success"] is True

        # Update project metadata and custom properties.
        project_row = await Project.get(id=project_id)
        updated = json.loads(
            await execute_colsland_bot_platform_tool(
                "colsland_update_project",
                {
                    "project_id": project_id,
                    "name": "Launch Beta",
                    "description": "Updated desc",
                    "icon": "✨",
                    "custom_properties": [
                        {
                            "id": "p1",
                            "key": "Stage",
                            "type": "tags",
                            "value": ["alpha", "beta"],
                        }
                    ],
                    "expected_updated_at": project_row.updated_at.isoformat(),
                },
                agent=alice_bot,
                user=alice,
            )
        )
        assert updated["success"] is True
        assert set(updated["changed"]) == {
            "name",
            "description",
            "icon",
            "custom_properties",
        }
        assert updated["project"]["name"] == "Launch Beta"

        # Stale expected_updated_at raises conflict (409).
        conflict = json.loads(
            await execute_colsland_bot_platform_tool(
                "colsland_update_project",
                {
                    "project_id": project_id,
                    "name": "Stale Write",
                    "expected_updated_at": project_row.updated_at.isoformat(),
                },
                agent=alice_bot,
                user=alice,
            )
        )
        assert "error" in conflict

        # No-op update succeeds cleanly.
        noop = json.loads(
            await execute_colsland_bot_platform_tool(
                "colsland_update_project",
                {"project_id": project_id},
                agent=alice_bot,
                user=alice,
            )
        )
        assert noop["success"] is True
        assert noop["changed"] == []

        # Delete project pauses for native approval, then soft-deletes on resume.
        identity = RuntimeToolIdentity(
            run_kind="agent",
            run_id=uuid4(),
            tool_call_id="call_del_proj_1",
            entrypoint="agent_chat",
            interactive=True,
        )
        with tool_identity_scope(identity):
            paused = await execute_colsland_bot_platform_tool(
                "colsland_delete_project",
                {"project_id": project_id},
                agent=alice_bot,
                user=alice,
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
            alice,
            decision=ApprovalVote.APPROVE,
            reason="delete ok",
            idempotency_key="approve-del-proj-1",
        )
        with tool_identity_scope(identity):
            deleted = json.loads(
                await execute_colsland_bot_platform_tool(
                    "colsland_delete_project",
                    {},
                    agent=alice_bot,
                    user=alice,
                )
            )
        assert deleted["success"] is True
        assert deleted["project_id"] == project_id
        assert await Project.get_or_none(id=project_id) is None

        audit = await AuditLog.filter(
            action="delete_project", resource_id=project_id
        ).first()
        assert audit is not None
        assert "before" in (audit.changes or {})
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_colsland_bot_history_cursor_json_concurrency_and_yjs_atomicity():
    await _init_db()
    try:
        alice = await _create_user(
            "alice_c2", permissions=("project:read", "project:update")
        )
        team = await Team.create(id=uuid4(), name="Team C2")
        await TeamMember.create(id=uuid4(), team=team, user=alice, role="admin")
        project = await Project.create(
            id=uuid4(), team=team, name="C2 Proj", created_by=alice
        )
        await ProjectMember.create(
            id=uuid4(), project=project, user=alice, role="owner"
        )
        _, alice_bot = await ensure_colsland_bot(alice)

        # 1. History pagination returns sessions_data["next_before_id"] (not start_update_id).
        doc = await ProjectDocument.create(
            id=uuid4(),
            project=project,
            title="Doc C2",
            content=[
                {
                    "id": "b1",
                    "type": "paragraph",
                    "props": {},
                    "content": [{"type": "text", "text": "v0", "styles": {}}],
                    "children": [],
                }
            ],
            revision=0,
            created_by=alice,
            updated_by=alice,
        )
        fake_sessions_resp = {
            "data": {
                "items": [
                    {
                        "id": "s1",
                        "author": {"username": "alice_c2"},
                        "start_update_id": 10,
                        "end_update_id": 25,
                        "update_count": 3,
                        "started_at": None,
                        "ended_at": None,
                        "status": "ended",
                    }
                ],
                "has_more": True,
                "next_before_id": 25,
                "total_sessions": 2,
                "latest_update_id": 30,
            }
        }
        with (
            patch(
                "app.services.colsland_bot_workspace_tools.history_api.list_document_history_sessions",
                new=AsyncMock(return_value=fake_sessions_resp),
            ),
            patch(
                "app.services.colsland_bot_workspace_tools.history_api.list_version_markers",
                new=AsyncMock(return_value={"data": []}),
            ),
        ):
            hist = json.loads(
                await chat_tools_api.execute_tool_call(
                    "colsland_list_document_history",
                    {"project_id": str(project.id), "document_id": str(doc.id)},
                    agent=alice_bot,
                    user=alice,
                )
            )
        assert hist["has_more"] is True
        assert hist["next_before_id"] == 25

        # Fallback when next_before_id is absent uses end_update_id (not start_update_id).
        fallback_resp = {
            "data": {
                "items": [
                    {
                        "id": "s1",
                        "author": {"username": "alice_c2"},
                        "start_update_id": 10,
                        "end_update_id": 25,
                        "update_count": 3,
                        "started_at": None,
                        "ended_at": None,
                        "status": "ended",
                    }
                ],
                "has_more": True,
                "total_sessions": 2,
                "latest_update_id": 30,
            }
        }
        with (
            patch(
                "app.services.colsland_bot_workspace_tools.history_api.list_document_history_sessions",
                new=AsyncMock(return_value=fallback_resp),
            ),
            patch(
                "app.services.colsland_bot_workspace_tools.history_api.list_version_markers",
                new=AsyncMock(return_value={"data": []}),
            ),
        ):
            hist_fb = json.loads(
                await chat_tools_api.execute_tool_call(
                    "colsland_list_document_history",
                    {"project_id": str(project.id), "document_id": str(doc.id)},
                    agent=alice_bot,
                    user=alice,
                )
            )
        assert hist_fb["next_before_id"] == 25

        # 2. JSON-mode read exposes revision as expected_update_id; edit enforces it.
        initial_read = json.loads(
            await chat_tools_api.execute_tool_call(
                "colsland_read_document",
                {"project_id": str(project.id), "document_id": str(doc.id)},
                agent=alice_bot,
                user=alice,
            )
        )
        assert initial_read["latest_update_id"] == 0
        edit_1 = json.loads(
            await chat_tools_api.execute_tool_call(
                "colsland_edit_document",
                {
                    "project_id": str(project.id),
                    "document_id": str(doc.id),
                    "expected_update_id": initial_read["latest_update_id"],
                    "strict_version": True,
                    "operations": [{"op": "append", "paragraphs": ["v1"]}],
                },
                agent=alice_bot,
                user=alice,
            )
        )
        assert edit_1["mode"] == "json"
        assert edit_1["previous_update_id"] == 0
        assert edit_1["latest_update_id"] == 1
        assert (await ProjectDocument.get(id=doc.id)).revision == 1
        after_edit_read = json.loads(
            await chat_tools_api.execute_tool_call(
                "colsland_read_document",
                {"project_id": str(project.id), "document_id": str(doc.id)},
                agent=alice_bot,
                user=alice,
            )
        )
        assert after_edit_read["latest_update_id"] == 1

        stale_strict = json.loads(
            await chat_tools_api.execute_tool_call(
                "colsland_edit_document",
                {
                    "project_id": str(project.id),
                    "document_id": str(doc.id),
                    "expected_update_id": 0,
                    "strict_version": True,
                    "operations": [{"op": "append", "paragraphs": ["stale"]}],
                },
                agent=alice_bot,
                user=alice,
            )
        )
        assert "error" in stale_strict
        assert stale_strict["expected_update_id"] == 0
        assert stale_strict["current_update_id"] == 1
        assert stale_strict["current_revision"] == 1
        assert (await ProjectDocument.get(id=doc.id)).revision == 1

        stale_warn = json.loads(
            await chat_tools_api.execute_tool_call(
                "colsland_edit_document",
                {
                    "project_id": str(project.id),
                    "document_id": str(doc.id),
                    "expected_update_id": 0,
                    "strict_version": False,
                    "operations": [{"op": "append", "paragraphs": ["merged"]}],
                },
                agent=alice_bot,
                user=alice,
            )
        )
        assert stale_warn["concurrent_changes"]["detected"] is True
        assert stale_warn["latest_update_id"] == 2
        assert (await ProjectDocument.get(id=doc.id)).revision == 2

        # 3. Yjs edit rolls back append_update if media recording fails in the same transaction.
        from app.collab.protocol import YUpdateSource
        from app.collab.store import append_update
        from app.models.colsland import ProjectDocumentYUpdate
        from app.services.colsland_bot_doc_edit import apply_operations_to_yjs

        init_delta, _, _ = apply_operations_to_yjs(
            b"", [{"op": "append", "paragraphs": ["Live 0"]}]
        )
        await append_update(
            doc.id,
            init_delta,
            source=YUpdateSource.LOCAL_TRANSACTION,
            author_id=alice.id,
        )
        updates_before = await ProjectDocumentYUpdate.filter(document_id=doc.id).count()
        asset = await Asset.create(
            id=uuid4(),
            storage_key="projects/c2.png",
            original_filename="c2.png",
            display_filename="c2.png",
            content_type="image/png",
            size=10,
            checksum="deadbeef",
            source=AssetSource.UPLOAD,
            team_id=team.id,
            created_by_id=alice.id,
        )
        await ProjectAsset.create(
            id=uuid4(),
            project_id=project.id,
            asset_id=asset.id,
            added_by_id=alice.id,
        )

        with (
            patch(
                "app.services.colsland_bot_workspace_tools._record_yjs_document_media",
                new=AsyncMock(side_effect=RuntimeError("media db error")),
            ),
            patch(
                "app.services.colsland_bot_workspace_tools.broadcast_yjs_update",
                new=AsyncMock(return_value=True),
            ) as mock_bcast,
        ):
            failed_edit = json.loads(
                await chat_tools_api.execute_tool_call(
                    "colsland_edit_document",
                    {
                        "project_id": str(project.id),
                        "document_id": str(doc.id),
                        "title": "Should Rollback",
                        "operations": [
                            {
                                "op": "append",
                                "blocks": [
                                    {"type": "image", "asset_id": str(asset.id)}
                                ],
                            }
                        ],
                    },
                    agent=alice_bot,
                    user=alice,
                )
            )
            assert "error" in failed_edit
            mock_bcast.assert_not_awaited()

        assert (
            await ProjectDocumentYUpdate.filter(document_id=doc.id).count()
            == updates_before
        )
        assert (await ProjectDocument.get(id=doc.id)).title == "Doc C2"

        # 4. Audit log failure after commit does NOT report the committed Yjs edit as failed.
        with (
            patch(
                "app.services.colsland_bot_workspace_tools.AuditLogService.log",
                new=AsyncMock(side_effect=RuntimeError("audit down")),
            ),
            patch(
                "app.services.colsland_bot_workspace_tools.broadcast_yjs_update",
                new=AsyncMock(return_value=True),
            ) as mock_bcast_ok,
        ):
            ok_edit = json.loads(
                await chat_tools_api.execute_tool_call(
                    "colsland_edit_document",
                    {
                        "project_id": str(project.id),
                        "document_id": str(doc.id),
                        "title": "Committed Despite Audit",
                        "operations": [{"op": "append", "paragraphs": ["Live 1"]}],
                    },
                    agent=alice_bot,
                    user=alice,
                )
            )
        assert "error" not in ok_edit
        assert ok_edit["mode"] == "yjs"
        assert ok_edit["title"] == "Committed Despite Audit"
        assert ok_edit["broadcasted"] is True
        mock_bcast_ok.assert_awaited_once()
        assert (await ProjectDocument.get(id=doc.id)).title == "Committed Despite Audit"
        assert (
            await ProjectDocumentYUpdate.filter(document_id=doc.id).count()
            == updates_before + 1
        )

        # 5. Yjs content size limit is enforced before append_update commits.
        with (
            patch(
                "app.api.v1.colsland.endpoints.documents.MAX_DOCUMENT_CONTENT_BYTES",
                1,
            ),
            patch(
                "app.services.colsland_bot_workspace_tools.broadcast_yjs_update",
                new=AsyncMock(return_value=True),
            ) as mock_bcast_oversize,
        ):
            oversized_edit = json.loads(
                await chat_tools_api.execute_tool_call(
                    "colsland_edit_document",
                    {
                        "project_id": str(project.id),
                        "document_id": str(doc.id),
                        "title": "Too Large",
                        "operations": [{"op": "append", "paragraphs": ["x" * 200]}],
                    },
                    agent=alice_bot,
                    user=alice,
                )
            )
            assert "error" in oversized_edit
            mock_bcast_oversize.assert_not_awaited()
        assert (
            await ProjectDocumentYUpdate.filter(document_id=doc.id).count()
            == updates_before + 1
        )
        assert (await ProjectDocument.get(id=doc.id)).title == "Committed Despite Audit"
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_workspace_tools_missing_edge_branches():
    from datetime import timedelta

    from app.core.timezone import now_utc
    from app.models.asset import AssetScopeType
    from app.models.colsland import (
        ProjectAgent,
        ProjectDocumentMedia,
    )
    from app.services.colsland_bot_platform_tools import BotPlatformToolContext
    from app.services.colsland_bot_workspace_tools import (
        _exec_edit_document,
        _exec_remove_project_agent,
        _exec_remove_project_member,
        _prepare_delete_todo_approval,
        _prepare_remove_project_member_approval,
        _record_yjs_document_media,
    )

    await _init_db()
    try:
        owner = await _create_user(
            "edge_owner", permissions=("project:read", "project:update")
        )
        member = await _create_user("edge_member", permissions=("project:read",))
        outsider = await _create_user("edge_outsider", permissions=("project:read",))
        _, owner_bot = await ensure_colsland_bot(owner)
        _, member_bot = await ensure_colsland_bot(member)

        team = await Team.create(
            id=uuid4(),
            name="Edge Team",
            slug="edge-team",
            owner_id=owner.id,
        )
        await TeamMember.create(
            id=uuid4(), team_id=team.id, user_id=owner.id, role="owner"
        )
        await TeamMember.create(
            id=uuid4(), team_id=team.id, user_id=member.id, role="member"
        )
        project = await Project.create(
            id=uuid4(),
            name="Edge Project",
            team_id=team.id,
            created_by_id=owner.id,
        )
        await ProjectMember.create(
            id=uuid4(),
            project_id=project.id,
            user_id=owner.id,
            role="owner",
            added_by_id=owner.id,
        )

        # 1. _record_yjs_document_media skips invalid UUIDs and deduplicates repeated asset_ids.
        asset = await Asset.create(
            id=uuid4(),
            storage_key="projects/edge.png",
            original_filename="edge.png",
            display_filename="edge.png",
            content_type="image/png",
            size=10,
            checksum="abc123",
            source=AssetSource.UPLOAD,
            team_id=team.id,
            created_by_id=owner.id,
        )
        doc_live = await ProjectDocument.create(
            id=uuid4(),
            project_id=project.id,
            title="Live Edge Doc",
            content=[],
            revision=0,
            created_by_id=owner.id,
        )
        await _record_yjs_document_media(
            doc_live.id,
            project.id,
            {
                "bad": {"asset_id": "not-a-uuid"},
                "first": {"asset_id": str(asset.id)},
                "dup": {"asset_id": str(asset.id)},
            },
        )
        assert (
            await ProjectDocumentMedia.filter(
                document_id=doc_live.id, asset_id=asset.id
            ).count()
            == 1
        )

        # 2. _prepare_delete_todo_approval:
        #    - assignee (not creator) can read project todo but is denied delete
        #    - when todo.team_id is None, team_id falls back to project.team_id
        await ProjectMember.create(
            id=uuid4(),
            project_id=project.id,
            user_id=outsider.id,
            role="viewer",
            added_by_id=owner.id,
        )
        proj_todo = await Todo.create(
            id=uuid4(),
            title="Assigned Task",
            status="todo",
            project_id=project.id,
            team_id=None,
            created_by_id=owner.id,
            assignee_id=outsider.id,
        )
        owner_ctx = BotPlatformToolContext(user=owner, agent=owner_bot)
        outsider_ctx = BotPlatformToolContext(user=outsider, agent=member_bot)
        unassigned_ctx = BotPlatformToolContext(user=member, agent=member_bot)
        with pytest.raises(BusinessError) as unreadable_exc:
            await _prepare_delete_todo_approval(
                {"todo_id": str(proj_todo.id)}, unassigned_ctx
            )
        assert unreadable_exc.value.status_code == 403

        with pytest.raises(BusinessError) as exc_info:
            await _prepare_delete_todo_approval(
                {"todo_id": str(proj_todo.id)}, outsider_ctx
            )
        assert exc_info.value.status_code == 403

        plan = await _prepare_delete_todo_approval(
            {"todo_id": str(proj_todo.id)}, owner_ctx
        )
        assert plan.team_id == team.id

        # 3. colsland_search_documents: early break at offset+limit+1 and re-raising non-NOT_READY errors.
        for i in range(4):
            await ProjectDocument.create(
                id=uuid4(),
                project_id=project.id,
                title=f"Needle Doc {i}",
                content=_make_doc_blocks([f"needle {i}"]),
                revision=1,
                created_by_id=owner.id,
            )
        search_res = json.loads(
            await chat_tools_api.execute_tool_call(
                "colsland_search_documents",
                {
                    "project_id": str(project.id),
                    "query": "Needle Doc",
                    "limit": 1,
                    "offset": 0,
                },
                agent=owner_bot,
                user=owner,
            )
        )
        assert len(search_res["matches"]) == 1
        assert search_res["has_more"] is True

        no_title_doc = await ProjectDocument.create(
            id=uuid4(),
            project_id=project.id,
            title="Unrelated Heading",
            content=_make_doc_blocks(["body"]),
            revision=1,
            created_by_id=owner.id,
        )
        await ProjectDocument.filter(id__not=no_title_doc.id).delete()
        with patch(
            "app.services.colsland_bot_workspace_tools._load_document_blocks",
            new=AsyncMock(
                side_effect=BusinessError(
                    code=ResponseCode.INTERNAL_ERROR,
                    msg_key="internal_error",
                    status_code=500,
                )
            ),
        ):
            err_search = json.loads(
                await chat_tools_api.execute_tool_call(
                    "colsland_search_documents",
                    {"project_id": str(project.id), "query": "missing-in-title"},
                    agent=owner_bot,
                    user=owner,
                )
            )
            assert "error" in err_search

        # 4. colsland_edit_document: soft-deleted folder -> 404, Yjs update 0 rows -> 404,
        #    JSON update 0 rows -> 409, title-only update 0 rows -> 404.
        deleted_folder = await ProjectAssetFolder.create(
            id=uuid4(),
            project_id=project.id,
            name="Deleted Folder",
            deleted_at=now_utc(),
            created_by_id=owner.id,
        )
        orphaned_doc = await ProjectDocument.create(
            id=uuid4(),
            project_id=project.id,
            folder_id=deleted_folder.id,
            title="Orphaned",
            content=_make_doc_blocks(["hi"]),
            revision=1,
            created_by_id=owner.id,
        )
        with pytest.raises(BusinessError) as orphan_exc:
            await _exec_edit_document(
                {
                    "project_id": str(project.id),
                    "document_id": str(orphaned_doc.id),
                    "title": "New Title",
                },
                owner_ctx,
            )
        assert orphan_exc.value.code == ResponseCode.PROJECT_DOCUMENT_NOT_FOUND

        # Folder deleted between initial lookup and select_for_update lock -> 404 inside tx.
        live_folder = await ProjectAssetFolder.create(
            id=uuid4(),
            project_id=project.id,
            name="Racing Folder",
            created_by_id=owner.id,
        )
        racing_doc = await ProjectDocument.create(
            id=uuid4(),
            project_id=project.id,
            folder_id=live_folder.id,
            title="Racing",
            content=_make_doc_blocks(["hi"]),
            revision=1,
            created_by_id=owner.id,
        )

        class _FalseExistsQuery:
            def using_db(self, _conn):
                return self

            async def exists(self):
                return False

        orig_folder_filter = ProjectAssetFolder.filter
        with patch.object(ProjectAssetFolder, "filter") as mock_folder_filter:
            mock_folder_filter.side_effect = lambda *a, **kw: (
                _FalseExistsQuery()
                if kw.get("id") == live_folder.id
                else orig_folder_filter(*a, **kw)
            )
            with pytest.raises(BusinessError) as race_exc:
                await _exec_edit_document(
                    {
                        "project_id": str(project.id),
                        "document_id": str(racing_doc.id),
                        "title": "New Title",
                    },
                    owner_ctx,
                )
            assert race_exc.value.code == ResponseCode.PROJECT_DOCUMENT_NOT_FOUND

        # Yjs doc update returns 0 rows -> 404.
        yjs_doc = await ProjectDocument.create(
            id=uuid4(),
            project_id=project.id,
            title="Yjs Doc",
            content=[],
            revision=0,
            created_by_id=owner.id,
        )
        from pycrdt import Doc, XmlElement, XmlFragment

        ydoc = Doc()
        with ydoc.transaction():
            root = ydoc.get("document", type=XmlFragment)
            root.children.append(XmlElement("blockGroup"))

        class _ZeroUpdateQuery:
            def using_db(self, _conn):
                return self

            async def update(self, **_kwargs):
                return 0

        orig_filter = ProjectDocument.filter
        with (
            patch(
                "app.services.colsland_bot_workspace_tools.documents_api._document_has_authoritative_state",
                new=AsyncMock(return_value=True),
            ),
            patch(
                "app.services.colsland_bot_workspace_tools.build_state",
                new=AsyncMock(return_value=(ydoc.get_update(), 1)),
            ),
            patch(
                "app.services.colsland_bot_workspace_tools.append_update",
                new=AsyncMock(return_value=None),
            ),
            patch.object(ProjectDocument, "filter") as mock_filter,
        ):

            def _yjs_filter(*args, **kwargs):
                if list(kwargs.keys()) == ["id"] and kwargs["id"] == yjs_doc.id:
                    return _ZeroUpdateQuery()
                return orig_filter(*args, **kwargs)

            mock_filter.side_effect = _yjs_filter
            with pytest.raises(BusinessError) as yjs_zero_exc:
                await _exec_edit_document(
                    {
                        "project_id": str(project.id),
                        "document_id": str(yjs_doc.id),
                        "operations": [{"op": "append", "paragraphs": ["p1"]}],
                    },
                    owner_ctx,
                )
            assert yjs_zero_exc.value.code == ResponseCode.PROJECT_DOCUMENT_NOT_FOUND

            # Title-only update returns 0 rows -> 404.
            with pytest.raises(BusinessError) as title_zero_exc:
                await _exec_edit_document(
                    {
                        "project_id": str(project.id),
                        "document_id": str(yjs_doc.id),
                        "title": "Renamed",
                    },
                    owner_ctx,
                )
            assert title_zero_exc.value.code == ResponseCode.PROJECT_DOCUMENT_NOT_FOUND

        # JSON optimistic-lock update returns 0 rows -> 409 conflict.
        json_doc = await ProjectDocument.create(
            id=uuid4(),
            project_id=project.id,
            title="Json Doc",
            content=_make_doc_blocks(["one"]),
            revision=1,
            created_by_id=owner.id,
        )
        with (
            patch(
                "app.services.colsland_bot_workspace_tools.documents_api._document_has_authoritative_state",
                new=AsyncMock(return_value=False),
            ),
            patch.object(
                ProjectDocument,
                "filter",
                wraps=ProjectDocument.filter,
            ) as mock_jfilter,
        ):

            def _json_filter(*args, **kwargs):
                if set(kwargs.keys()) == {"id", "revision"}:
                    return _ZeroUpdateQuery()
                return orig_filter(*args, **kwargs)

            mock_jfilter.side_effect = _json_filter
            with pytest.raises(BusinessError) as json_conflict_exc:
                await _exec_edit_document(
                    {
                        "project_id": str(project.id),
                        "document_id": str(json_doc.id),
                        "operations": [{"op": "append", "paragraphs": ["two"]}],
                    },
                    owner_ctx,
                )
            assert (
                json_conflict_exc.value.code == ResponseCode.PROJECT_DOCUMENT_CONFLICT
            )

        # 5. colsland_create_document_version accepts explicit through_update_id.
        fake_marker = {
            "id": uuid4(),
            "document_id": json_doc.id,
            "name": "v1",
            "through_update_id": 2,
            "checkpoint_id": None,
            "created_at": now_utc(),
        }
        with patch(
            "app.services.colsland_bot_workspace_tools.history_api.create_version_marker",
            new=AsyncMock(return_value={"data": fake_marker}),
        ) as mock_marker:
            ver_res = json.loads(
                await chat_tools_api.execute_tool_call(
                    "colsland_create_document_version",
                    {
                        "project_id": str(project.id),
                        "document_id": str(json_doc.id),
                        "name": "v1",
                        "through_update_id": 2,
                    },
                    agent=owner_bot,
                    user=owner,
                )
            )
        assert ver_res["through_update_id"] == 2
        assert mock_marker.await_args.kwargs["body"].through_update_id == 2

        # 6. colsland_add_project_asset: workflow_run scope + sandbox export errors.
        run_id = uuid4()
        wf_ctx = BotPlatformToolContext(
            user=owner,
            agent=owner_bot,
            workflow_run_id=str(run_id),
            session_id="sess-edge",
        )
        from app.services.colsland_bot_workspace_tools import _exec_add_project_asset

        # Invalid sandbox_path -> VALIDATION_ERROR.
        with pytest.raises(BusinessError) as bad_path_exc:
            await _exec_add_project_asset(
                {"project_id": str(project.id), "sandbox_path": "../secret.png"},
                wf_ctx,
            )
        assert bad_path_exc.value.code == ResponseCode.VALIDATION_ERROR

        # Sandbox export failure -> 404.
        with patch(
            "app.services.sandbox.gateway.sandbox_gateway.submit_and_wait",
            new=AsyncMock(
                return_value=SimpleNamespace(success=False, error="boom", artifacts=[])
            ),
        ):
            with pytest.raises(BusinessError) as fail_exp_exc:
                await _exec_add_project_asset(
                    {"project_id": str(project.id), "sandbox_path": "/workspace/a.png"},
                    wf_ctx,
                )
            assert fail_exp_exc.value.status_code == 404

        # Sandbox export success without asset_ref -> 404.
        with patch(
            "app.services.sandbox.gateway.sandbox_gateway.submit_and_wait",
            new=AsyncMock(
                return_value=SimpleNamespace(
                    success=True,
                    error=None,
                    artifacts=[SimpleNamespace(asset_ref=None)],
                )
            ),
        ):
            with pytest.raises(BusinessError) as no_ref_exc:
                await _exec_add_project_asset(
                    {"project_id": str(project.id), "sandbox_path": "/workspace/b.png"},
                    wf_ctx,
                )
            assert no_ref_exc.value.status_code == 404

        # Workflow run scope passes AssetScopeType.WORKFLOW_RUN to asset resolver.
        with (
            patch(
                "app.services.asset_access.resolve_authorized_asset_ref",
                new=AsyncMock(
                    side_effect=BusinessError(
                        code=ResponseCode.NOT_FOUND,
                        msg_key="not_found",
                        status_code=404,
                    )
                ),
            ) as mock_resolve,
        ):
            with pytest.raises(BusinessError):
                await _exec_add_project_asset(
                    {"project_id": str(project.id), "asset_ref": "abcd"},
                    wf_ctx,
                )
            assert (
                mock_resolve.await_args.kwargs["scope_type"]
                == AssetScopeType.WORKFLOW_RUN
            )
            assert mock_resolve.await_args.kwargs["scope_id"] == run_id

        # 7. colsland_update_project: future updated_at bumped + no expected_updated_at.
        future_ts = now_utc() + timedelta(days=2)
        await Project.filter(id=project.id).update(updated_at=future_ts)
        upd_proj = json.loads(
            await chat_tools_api.execute_tool_call(
                "colsland_update_project",
                {
                    "project_id": str(project.id),
                    "description": "Updated without lock",
                },
                agent=owner_bot,
                user=owner,
            )
        )
        assert upd_proj["success"] is True
        assert upd_proj["changed"] == ["description"]
        reloaded = await Project.get(id=project.id)
        assert reloaded.updated_at > future_ts

        # 8. Project member & agent lifecycle branches:
        #    add_project_members (new member + audit), update_project_member_role (change + audit),
        #    _prepare_remove_project_member_approval (404 + last owner guard),
        #    _exec_remove_project_agent (404).
        add_m = json.loads(
            await chat_tools_api.execute_tool_call(
                "colsland_add_project_members",
                {
                    "project_id": str(project.id),
                    "user_ids": [str(member.id)],
                    "role": "viewer",
                },
                agent=owner_bot,
                user=owner,
            )
        )
        assert add_m["added_user_ids"] == [str(member.id)]
        assert await AuditLog.filter(action="add_project_members").count() == 1

        upd_m = json.loads(
            await chat_tools_api.execute_tool_call(
                "colsland_update_project_member_role",
                {
                    "project_id": str(project.id),
                    "user_id": str(member.id),
                    "role": "editor",
                },
                agent=owner_bot,
                user=owner,
            )
        )
        assert upd_m["old_role"] == "viewer"
        assert upd_m["role"] == "editor"
        assert await AuditLog.filter(action="update_project_member").count() == 1

        with pytest.raises(BusinessError) as missing_mem_exc:
            await _prepare_remove_project_member_approval(
                {"project_id": str(project.id), "user_id": str(uuid4())}, owner_ctx
            )
        assert missing_mem_exc.value.status_code == 404

        with pytest.raises(BusinessError) as last_owner_exc:
            await _prepare_remove_project_member_approval(
                {"project_id": str(project.id), "user_id": str(owner.id)}, owner_ctx
            )
        assert last_owner_exc.value.code == ResponseCode.PROJECT_LAST_OWNER

        with pytest.raises(BusinessError) as exec_missing_mem_exc:
            await _exec_remove_project_member(
                {"project_id": str(project.id), "user_id": str(uuid4())}, owner_ctx
            )
        assert exec_missing_mem_exc.value.status_code == 404

        with pytest.raises(BusinessError) as exec_last_owner_exc:
            await _exec_remove_project_member(
                {"project_id": str(project.id), "user_id": str(owner.id)}, owner_ctx
            )
        assert exec_last_owner_exc.value.code == ResponseCode.PROJECT_LAST_OWNER

        with pytest.raises(BusinessError) as missing_agent_exc:
            await _exec_remove_project_agent(
                {"project_id": str(project.id), "agent_id": str(uuid4())}, owner_ctx
            )
        assert missing_agent_exc.value.status_code == 404
        assert await ProjectAgent.filter(project_id=project.id).count() == 0
    finally:
        await Tortoise.close_connections()
