"""Behavioral branch coverage for Colsland asset folders, assets and document bindings."""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from tortoise import Tortoise
from tortoise.exceptions import IntegrityError

from app.api.v1.colsland.endpoints import assets as assets_endpoint
from app.models.agent import (
    Agent,
    AgentStatus,
    AgentVisibility,
    Conversation,
    Message,
    MessageRole,
)
from app.models.asset import (
    Asset,
    AssetScopeRef,
    AssetScopeType,
    AssetSource,
    AssetStatus,
    MessageAsset,
)
from app.models.colsland import (
    Project,
    ProjectAgent,
    ProjectAsset,
    ProjectAssetFolder,
    ProjectDocument,
    ProjectDocumentAgentAsset,
    ProjectDocumentAgentTask,
    ProjectDocumentMedia,
)
from app.models.user import Team, User
from app.schemas.response import BusinessError, ResponseCode
from app.services import document_agent_assets as doc_assets
from app.services.asset import asset_service
from app.services.document_agent import build_snapshot
from app.services.tool_context import run_identity_scope

pytestmark = pytest.mark.anyio


# ---------------------------------------------------------------------------
# Shared fixtures
# ---------------------------------------------------------------------------


async def _start_db() -> None:
    await Tortoise.init(db_url="sqlite://:memory:", modules={"models": ["app.models"]})
    await Tortoise.generate_schemas()


async def _project_fixture() -> SimpleNamespace:
    team = await Team.create(name=f"asset-branches-{uuid4().hex[:8]}")
    user = await User.create(
        username=f"asset_{uuid4().hex[:8]}",
        email=f"asset_{uuid4().hex[:8]}@example.com",
        hashed_password="x",
        is_superuser=True,
    )
    project = await Project.create(
        team_id=team.id, name="Project", created_by_id=user.id
    )
    return SimpleNamespace(team=team, user=user, project=project)


async def _folder(
    project: Project,
    name: str,
    *,
    parent_id=None,
    deleted_at=None,
) -> ProjectAssetFolder:
    return await ProjectAssetFolder.create(
        project_id=project.id,
        name=name,
        parent_id=parent_id,
        deleted_at=deleted_at,
    )


async def _asset_link(
    project: Project,
    *,
    name: str = "diagram.png",
    content_type: str = "image/png",
    folder_id=None,
    added_by_id=None,
    status: AssetStatus = AssetStatus.AVAILABLE,
    source: AssetSource = AssetSource.UPLOAD,
    team_id=None,
    expires_at=None,
    deleted_at=None,
    storage_key: str | None = None,
) -> ProjectAsset:
    asset = await Asset.create(
        storage_key=storage_key or f"projects/{uuid4().hex}/{name}",
        original_filename=name,
        display_filename=name,
        content_type=content_type,
        size=4,
        checksum=uuid4().hex,
        source=source,
        status=status,
        team_id=team_id if team_id is not None else project.team_id,
        expires_at=expires_at,
    )
    link = await ProjectAsset.create(
        project_id=project.id,
        folder_id=folder_id,
        asset_id=asset.id,
        added_by_id=added_by_id,
        deleted_at=deleted_at,
    )
    return await ProjectAsset.filter(id=link.id).prefetch_related("asset").first()


def _patch_endpoint(monkeypatch, project: Project) -> dict[str, str]:
    state = {"role": "owner"}

    async def _allow(*_args, **_kwargs):
        return SimpleNamespace(
            project=project,
            effective_role=state["role"],
            team_role="owner",
            project_role=state["role"],
        )

    async def _allow_trash(*_args, **_kwargs):
        return None

    monkeypatch.setattr(assets_endpoint, "check_project_access", _allow)
    monkeypatch.setattr(assets_endpoint, "require_trash_manager", _allow_trash)
    monkeypatch.setattr(assets_endpoint.AuditLogService, "log", AsyncMock())
    return state


# ---------------------------------------------------------------------------
# Folder helpers
# ---------------------------------------------------------------------------


async def test_folder_helpers_cover_lookup_depth_and_name_matrix():
    await _start_db()
    try:
        ctx = await _project_fixture()

        with pytest.raises(BusinessError) as missing:
            assets_endpoint._folder_or_404(None)
        assert missing.value.code == ResponseCode.PROJECT_FOLDER_NOT_FOUND
        assert missing.value.status_code == 404

        assert assets_endpoint._clean_folder_name("  Docs  ") == "Docs"
        for invalid in ("", "  ", "a/b", "bad\x01name"):
            with pytest.raises(BusinessError) as cleaned:
                assets_endpoint._clean_folder_name(invalid)
            assert cleaned.value.code == ResponseCode.VALIDATION_ERROR

        root = await _folder(ctx.project, "Root")
        middle = await _folder(ctx.project, "Middle", parent_id=root.id)
        leaf = await _folder(ctx.project, "Leaf", parent_id=middle.id)
        assert await assets_endpoint._folder_depth(leaf) == 3
        assert await assets_endpoint._subtree_height(root.id) == 3
        assert await assets_endpoint._subtree_height(leaf.id) == 1

        # A parent id that no longer resolves stops the walk instead of looping.
        orphan = ProjectAssetFolder(
            id=uuid4(), project_id=ctx.project.id, name="Orphan", parent_id=uuid4()
        )
        assert await assets_endpoint._folder_depth(orphan) == 1

        await assets_endpoint._ensure_folder_name_available(
            ctx.project.id, None, "Fresh"
        )
        with pytest.raises(BusinessError) as duplicate:
            await assets_endpoint._ensure_folder_name_available(
                ctx.project.id, None, "Root"
            )
        assert duplicate.value.code == ResponseCode.PROJECT_FOLDER_NAME_EXISTS
        with pytest.raises(BusinessError):
            await assets_endpoint._ensure_folder_name_available(
                ctx.project.id, root.id, "Middle"
            )
        # Renaming a folder to its own name excludes itself from the check.
        await assets_endpoint._ensure_folder_name_available(
            ctx.project.id, root.id, "Middle", exclude_id=middle.id
        )
    finally:
        await Tortoise.close_connections()


async def test_get_file_tree_groups_folders_documents_and_root_items(monkeypatch):
    await _start_db()
    try:
        ctx = await _project_fixture()
        _patch_endpoint(monkeypatch, ctx.project)
        root = await _folder(ctx.project, "Root")
        child = await _folder(ctx.project, "Child", parent_id=root.id)
        root_asset = await _asset_link(ctx.project, name="root.png")
        child_asset = await _asset_link(
            ctx.project, name="child.png", folder_id=child.id
        )
        child_document = await ProjectDocument.create(
            project_id=ctx.project.id, folder_id=child.id, title="Child doc"
        )
        root_document = await ProjectDocument.create(
            project_id=ctx.project.id, title="Root doc"
        )

        result = await assets_endpoint.get_file_tree(
            project_id=ctx.project.id, current_user=SimpleNamespace(id=ctx.user.id)
        )
        data = result["data"]
        assert data["total_assets"] == 2
        assert data["total_documents"] == 2
        assert [item["original_name"] for item in data["root"]["assets"]] == [
            root_asset.asset.display_filename
        ]
        assert [item["title"] for item in data["root"]["documents"]] == ["Root doc"]
        assert [node["name"] for node in data["folders"]] == ["Root"]
        root_node = data["folders"][0]
        assert root_node["asset_count"] == 0
        assert root_node["document_count"] == 0
        assert [node["name"] for node in root_node["children"]] == ["Child"]
        child_node = root_node["children"][0]
        assert child_node["asset_count"] == 1
        assert [item["original_name"] for item in child_node["assets"]] == [
            child_asset.asset.display_filename
        ]
        assert [item["title"] for item in child_node["documents"]] == [
            child_document.title
        ]
        assert root_document.id
    finally:
        await Tortoise.close_connections()


async def test_list_trash_reports_paths_and_skips_covered_children(monkeypatch):
    await _start_db()
    try:
        ctx = await _project_fixture()
        _patch_endpoint(monkeypatch, ctx.project)
        other_project = await Project.create(team_id=ctx.team.id, name="Other project")
        foreign_parent = await _folder(other_project, "Foreign")
        active_parent = await _folder(ctx.project, "Active")
        deleted_child = await _folder(
            ctx.project,
            "Deleted child",
            parent_id=active_parent.id,
            deleted_at=datetime.now(UTC),
        )
        await _folder(
            ctx.project,
            "Covered grandchild",
            parent_id=deleted_child.id,
            deleted_at=datetime.now(UTC),
        )
        await _folder(ctx.project, "Deleted root", deleted_at=datetime.now(UTC))
        await _folder(
            ctx.project,
            "Broken parent",
            parent_id=foreign_parent.id,
            deleted_at=datetime.now(UTC),
        )
        deleted_asset = await _asset_link(
            ctx.project, name="trashed.png", deleted_at=datetime.now(UTC)
        )
        await _asset_link(
            ctx.project,
            name="covered.png",
            folder_id=deleted_child.id,
            deleted_at=datetime.now(UTC),
        )
        await _asset_link(
            ctx.project, name="active-in-trash.png", folder_id=deleted_child.id
        )
        deleted_document = await ProjectDocument.create(
            project_id=ctx.project.id,
            title="Trashed doc",
            deleted_at=datetime.now(UTC),
        )
        await ProjectDocument.create(
            project_id=ctx.project.id, folder_id=deleted_child.id, title="Active doc"
        )

        result = await assets_endpoint.list_trash(
            project_id=ctx.project.id, current_user=SimpleNamespace(id=ctx.user.id)
        )
        data = result["data"]
        by_name = {item["name"]: item for item in data["folders"]}
        assert set(by_name) == {"Deleted child", "Deleted root", "Broken parent"}
        assert by_name["Deleted child"]["path"] == "Active / Deleted child"
        assert by_name["Deleted child"]["folder_count"] == 2
        assert by_name["Deleted child"]["asset_count"] == 1
        assert by_name["Deleted child"]["document_count"] == 1
        assert by_name["Deleted root"]["path"] == "Deleted root"
        # The parent row belongs to another project; the path walk stops safely.
        assert by_name["Broken parent"]["path"] == "Broken parent"
        assert [item["original_name"] for item in data["assets"]] == [
            deleted_asset.asset.display_filename
        ]
        assert [item["title"] for item in data["documents"]] == [deleted_document.title]
    finally:
        await Tortoise.close_connections()


async def test_list_folders_scopes_roots_children_and_empty_projects(monkeypatch):
    await _start_db()
    try:
        ctx = await _project_fixture()
        _patch_endpoint(monkeypatch, ctx.project)
        empty = await assets_endpoint.list_folders(
            project_id=ctx.project.id,
            parent_id=None,
            current_user=SimpleNamespace(id=ctx.user.id),
        )
        assert empty["data"] == []

        first = await _folder(ctx.project, "First")
        second = await _folder(ctx.project, "Second")
        child = await _folder(ctx.project, "Child", parent_id=first.id)
        await _asset_link(ctx.project, name="one.png", folder_id=first.id)
        await _asset_link(ctx.project, name="two.png", folder_id=first.id)
        await _asset_link(ctx.project, name="child.png", folder_id=child.id)

        roots = await assets_endpoint.list_folders(
            project_id=ctx.project.id,
            parent_id=None,
            current_user=SimpleNamespace(id=ctx.user.id),
        )
        counts = {item["name"]: item["asset_count"] for item in roots["data"]}
        assert counts == {"First": 2, "Second": 0}
        assert {item["name"] for item in roots["data"]} == {"First", "Second"}

        children = await assets_endpoint.list_folders(
            project_id=ctx.project.id,
            parent_id=first.id,
            current_user=SimpleNamespace(id=ctx.user.id),
        )
        assert [item["name"] for item in children["data"]] == ["Child"]
        assert children["data"][0]["asset_count"] == 1

        absent = await assets_endpoint.list_folders(
            project_id=ctx.project.id,
            parent_id=uuid4(),
            current_user=SimpleNamespace(id=ctx.user.id),
        )
        assert absent["data"] == []
        assert second.id
    finally:
        await Tortoise.close_connections()


async def test_create_folder_depth_and_duplicate_guards(monkeypatch):
    await _start_db()
    try:
        ctx = await _project_fixture()
        _patch_endpoint(monkeypatch, ctx.project)
        user = SimpleNamespace(id=ctx.user.id)

        root = await assets_endpoint.create_folder(
            request=None,
            project_id=ctx.project.id,
            folder_in=assets_endpoint.ProjectFolderCreate(name="Root"),
            current_user=user,
        )
        assert root["data"]["name"] == "Root"
        assert root["data"]["parent_id"] is None

        child = await assets_endpoint.create_folder(
            request=None,
            project_id=ctx.project.id,
            folder_in=assets_endpoint.ProjectFolderCreate(
                name="Child", parent_id=root["data"]["id"]
            ),
            current_user=user,
        )
        assert child["data"]["parent_id"] == root["data"]["id"]

        with pytest.raises(BusinessError) as duplicate:
            await assets_endpoint.create_folder(
                request=None,
                project_id=ctx.project.id,
                folder_in=assets_endpoint.ProjectFolderCreate(name="Root"),
                current_user=user,
            )
        assert duplicate.value.code == ResponseCode.PROJECT_FOLDER_NAME_EXISTS

        with pytest.raises(BusinessError) as invalid:
            await assets_endpoint.create_folder(
                request=None,
                project_id=ctx.project.id,
                folder_in=assets_endpoint.ProjectFolderCreate(name="bad/name"),
                current_user=user,
            )
        assert invalid.value.code == ResponseCode.VALIDATION_ERROR

        parent_id = None
        for level in range(1, 9):
            folder = await _folder(ctx.project, f"Level {level}", parent_id=parent_id)
            parent_id = folder.id
        with pytest.raises(BusinessError) as too_deep:
            await assets_endpoint.create_folder(
                request=None,
                project_id=ctx.project.id,
                folder_in=assets_endpoint.ProjectFolderCreate(
                    name="Too deep", parent_id=parent_id
                ),
                current_user=user,
            )
        assert too_deep.value.code == ResponseCode.PROJECT_FOLDER_DEPTH_EXCEEDED

        with pytest.raises(BusinessError) as absent_parent:
            await assets_endpoint.create_folder(
                request=None,
                project_id=ctx.project.id,
                folder_in=assets_endpoint.ProjectFolderCreate(
                    name="Orphan", parent_id=uuid4()
                ),
                current_user=user,
            )
        assert absent_parent.value.code == ResponseCode.PROJECT_FOLDER_NOT_FOUND
    finally:
        await Tortoise.close_connections()


async def test_update_folder_rename_move_and_invalid_parent_guards(monkeypatch):
    await _start_db()
    try:
        ctx = await _project_fixture()
        _patch_endpoint(monkeypatch, ctx.project)
        user = SimpleNamespace(id=ctx.user.id)
        root = await _folder(ctx.project, "Root")
        child = await _folder(ctx.project, "Child", parent_id=root.id)
        grandchild = await _folder(ctx.project, "Grandchild", parent_id=child.id)
        sibling = await _folder(ctx.project, "Sibling", parent_id=root.id)

        renamed = await assets_endpoint.update_folder(
            request=None,
            project_id=ctx.project.id,
            folder_id=child.id,
            folder_in=assets_endpoint.ProjectFolderUpdate(name="Renamed"),
            current_user=user,
        )
        assert renamed["data"]["name"] == "Renamed"

        await assets_endpoint.update_folder(
            request=None,
            project_id=ctx.project.id,
            folder_id=child.id,
            folder_in=assets_endpoint.ProjectFolderUpdate(name="Child"),
            current_user=user,
        )

        noop = await assets_endpoint.update_folder(
            request=None,
            project_id=ctx.project.id,
            folder_id=child.id,
            folder_in=assets_endpoint.ProjectFolderUpdate(),
            current_user=user,
        )
        assert noop["data"]["name"] == "Child"

        with pytest.raises(BusinessError) as blank:
            await assets_endpoint.update_folder(
                request=None,
                project_id=ctx.project.id,
                folder_id=child.id,
                folder_in=assets_endpoint.ProjectFolderUpdate(name="   "),
                current_user=user,
            )
        assert blank.value.code == ResponseCode.VALIDATION_ERROR

        with pytest.raises(BusinessError) as collision:
            await assets_endpoint.update_folder(
                request=None,
                project_id=ctx.project.id,
                folder_id=child.id,
                folder_in=assets_endpoint.ProjectFolderUpdate(name="Sibling"),
                current_user=user,
            )
        assert collision.value.code == ResponseCode.PROJECT_FOLDER_NAME_EXISTS

        with pytest.raises(BusinessError) as self_move:
            await assets_endpoint.update_folder(
                request=None,
                project_id=ctx.project.id,
                folder_id=child.id,
                folder_in=assets_endpoint.ProjectFolderUpdate(parent_id=child.id),
                current_user=user,
            )
        assert self_move.value.code == ResponseCode.PROJECT_FOLDER_MOVE_INVALID

        with pytest.raises(BusinessError) as descendant_move:
            await assets_endpoint.update_folder(
                request=None,
                project_id=ctx.project.id,
                folder_id=root.id,
                folder_in=assets_endpoint.ProjectFolderUpdate(parent_id=grandchild.id),
                current_user=user,
            )
        assert descendant_move.value.code == ResponseCode.PROJECT_FOLDER_MOVE_INVALID

        moved_to_root = await assets_endpoint.update_folder(
            request=None,
            project_id=ctx.project.id,
            folder_id=grandchild.id,
            folder_in=assets_endpoint.ProjectFolderUpdate(parent_id=None),
            current_user=user,
        )
        assert moved_to_root["data"]["parent_id"] is None

        moved = await assets_endpoint.update_folder(
            request=None,
            project_id=ctx.project.id,
            folder_id=sibling.id,
            folder_in=assets_endpoint.ProjectFolderUpdate(parent_id=None),
            current_user=user,
        )
        assert moved["data"]["parent_id"] is None

        # A tall subtree cannot be moved under an already deep parent.
        deep_parent_id = None
        for level in range(1, 9):
            deep = await _folder(ctx.project, f"Deep {level}", parent_id=deep_parent_id)
            deep_parent_id = deep.id
        tall = await _folder(ctx.project, "Tall")
        await _folder(ctx.project, "Tall child", parent_id=tall.id)
        with pytest.raises(BusinessError) as depth:
            await assets_endpoint.update_folder(
                request=None,
                project_id=ctx.project.id,
                folder_id=tall.id,
                folder_in=assets_endpoint.ProjectFolderUpdate(parent_id=deep_parent_id),
                current_user=user,
            )
        assert depth.value.code == ResponseCode.PROJECT_FOLDER_DEPTH_EXCEEDED
    finally:
        await Tortoise.close_connections()


async def test_delete_folder_requires_empty_unless_recursive(monkeypatch):
    await _start_db()
    try:
        ctx = await _project_fixture()
        _patch_endpoint(monkeypatch, ctx.project)
        user = SimpleNamespace(id=ctx.user.id)

        empty = await _folder(ctx.project, "Empty")
        result = await assets_endpoint.delete_folder(
            request=None,
            project_id=ctx.project.id,
            folder_id=empty.id,
            recursive=False,
            current_user=user,
        )
        assert result["data"]["folder_id"] == str(empty.id)

        with_children = await _folder(ctx.project, "With children")
        await _folder(ctx.project, "Nested", parent_id=with_children.id)
        with pytest.raises(BusinessError) as children_error:
            await assets_endpoint.delete_folder(
                request=None,
                project_id=ctx.project.id,
                folder_id=with_children.id,
                recursive=False,
                current_user=user,
            )
        assert children_error.value.code == ResponseCode.PROJECT_FOLDER_NOT_EMPTY

        with_assets = await _folder(ctx.project, "With assets")
        await _asset_link(ctx.project, name="held.png", folder_id=with_assets.id)
        with pytest.raises(BusinessError) as assets_error:
            await assets_endpoint.delete_folder(
                request=None,
                project_id=ctx.project.id,
                folder_id=with_assets.id,
                recursive=False,
                current_user=user,
            )
        assert assets_error.value.code == ResponseCode.PROJECT_FOLDER_NOT_EMPTY

        with_documents = await _folder(ctx.project, "With documents")
        await ProjectDocument.create(
            project_id=ctx.project.id, folder_id=with_documents.id, title="Doc"
        )
        with pytest.raises(BusinessError) as documents_error:
            await assets_endpoint.delete_folder(
                request=None,
                project_id=ctx.project.id,
                folder_id=with_documents.id,
                recursive=False,
                current_user=user,
            )
        assert documents_error.value.code == ResponseCode.PROJECT_FOLDER_NOT_EMPTY

        recursive = await _folder(ctx.project, "Recursive")
        await _folder(ctx.project, "Recursive child", parent_id=recursive.id)
        deleted = await assets_endpoint.delete_folder(
            request=None,
            project_id=ctx.project.id,
            folder_id=recursive.id,
            recursive=True,
            current_user=user,
        )
        assert deleted["data"]["folder_id"] == str(recursive.id)
        assert await ProjectAssetFolder.filter(id=recursive.id).first() is not None

        with pytest.raises(BusinessError) as absent:
            await assets_endpoint.delete_folder(
                request=None,
                project_id=ctx.project.id,
                folder_id=uuid4(),
                recursive=False,
                current_user=user,
            )
        assert absent.value.code == ResponseCode.PROJECT_FOLDER_NOT_FOUND
    finally:
        await Tortoise.close_connections()


# ---------------------------------------------------------------------------
# Asset listing, refs and uploads
# ---------------------------------------------------------------------------


async def test_list_assets_filters_by_folder_and_keyword(monkeypatch):
    await _start_db()
    try:
        ctx = await _project_fixture()
        _patch_endpoint(monkeypatch, ctx.project)
        user = SimpleNamespace(id=ctx.user.id)
        folder = await _folder(ctx.project, "Reports")
        root_link = await _asset_link(ctx.project, name="root.png")
        folder_link = await _asset_link(
            ctx.project,
            name="Report Final.pdf",
            content_type="application/pdf",
            folder_id=folder.id,
        )
        await _asset_link(ctx.project, name="hidden.png", deleted_at=datetime.now(UTC))

        root_page = await assets_endpoint.list_assets(
            project_id=ctx.project.id,
            folder_id=None,
            keyword=None,
            page=1,
            page_size=30,
            current_user=user,
        )
        assert root_page["data"].total == 1
        assert root_page["data"].items[0]["id"] == root_link.id

        folder_page = await assets_endpoint.list_assets(
            project_id=ctx.project.id,
            folder_id=folder.id,
            keyword=None,
            page=1,
            page_size=30,
            current_user=user,
        )
        assert [item["id"] for item in folder_page["data"].items] == [folder_link.id]

        keyword_page = await assets_endpoint.list_assets(
            project_id=ctx.project.id,
            folder_id=folder.id,
            keyword="Report",
            page=1,
            page_size=30,
            current_user=user,
        )
        assert keyword_page["data"].total == 1
        missing_keyword = await assets_endpoint.list_assets(
            project_id=ctx.project.id,
            folder_id=folder.id,
            keyword="NoSuchName",
            page=1,
            page_size=30,
            current_user=user,
        )
        assert missing_keyword["data"].total == 0

        with pytest.raises(BusinessError) as absent:
            await assets_endpoint.list_assets(
                project_id=ctx.project.id,
                folder_id=uuid4(),
                keyword=None,
                page=1,
                page_size=30,
                current_user=user,
            )
        assert absent.value.code == ResponseCode.PROJECT_FOLDER_NOT_FOUND
    finally:
        await Tortoise.close_connections()


async def test_next_asset_ref_retries_collisions_and_exhausts(monkeypatch):
    await _start_db()
    try:
        ctx = await _project_fixture()
        link = await _asset_link(ctx.project, name="ref.png")
        await AssetScopeRef.create(
            scope_type=AssetScopeType.PROJECT,
            scope_id=ctx.project.id,
            asset_id=link.asset_id,
            ref="aaaa",
        )

        values = iter(["aaaa", "bbbb"])
        monkeypatch.setattr(
            assets_endpoint.secrets, "token_hex", lambda _n: next(values)
        )
        assert await assets_endpoint._next_asset_ref(ctx.project.id) == "bbbb"

        monkeypatch.setattr(assets_endpoint.secrets, "token_hex", lambda _n: "aaaa")
        with pytest.raises(BusinessError) as exhausted:
            await assets_endpoint._next_asset_ref(ctx.project.id)
        assert exhausted.value.code == ResponseCode.INTERNAL_ERROR
    finally:
        await Tortoise.close_connections()


class _FakeUpload:
    def __init__(self, content: bytes, filename: str = "diagram.png"):
        self._content = content
        self.filename = filename
        self.content_type = "image/png"

    async def read(self) -> bytes:
        return self._content


async def _install_upload_stubs(monkeypatch) -> None:
    async def _save(**kwargs):
        return {
            "storage_key": f"projects/2026/11/{uuid4().hex}.png",
            "filename": f"{uuid4().hex}.png",
        }

    async def _register(**kwargs):
        return await Asset.create(
            id=uuid4(),
            storage_key=kwargs["storage_key"],
            original_filename=kwargs["original_filename"],
            display_filename=kwargs["original_filename"],
            content_type=kwargs["content_type"],
            size=len(kwargs["content"]),
            checksum=hashlib.sha256(kwargs["content"]).hexdigest(),
            source=kwargs["source"],
            team_id=kwargs["team_id"],
            created_by_id=kwargs["created_by_id"],
            provenance=kwargs.get("provenance") or {},
        )

    monkeypatch.setattr(assets_endpoint, "save_generated_upload", _save)
    monkeypatch.setattr(
        assets_endpoint.asset_service,
        "register_bytes",
        AsyncMock(side_effect=_register),
    )


async def test_upload_asset_with_and_without_folder(monkeypatch):
    await _start_db()
    try:
        ctx = await _project_fixture()
        _patch_endpoint(monkeypatch, ctx.project)
        await _install_upload_stubs(monkeypatch)
        user = SimpleNamespace(id=ctx.user.id)
        folder = await _folder(ctx.project, "Uploads")

        uploaded = await assets_endpoint.upload_asset(
            request=None,
            project_id=ctx.project.id,
            file=_FakeUpload(b"image-bytes"),
            folder_id=folder.id,
            document_id=None,
            current_user=user,
        )
        assert uploaded["data"]["folder_id"] == folder.id
        scope_ref = await AssetScopeRef.filter(
            scope_type=AssetScopeType.PROJECT, scope_id=ctx.project.id
        ).first()
        assert scope_ref is not None

        root_upload = await assets_endpoint.upload_asset(
            request=None,
            project_id=ctx.project.id,
            file=_FakeUpload(b"image-bytes", filename="root.png"),
            folder_id=None,
            document_id=None,
            current_user=user,
        )
        assert root_upload["data"]["folder_id"] is None
        assert await ProjectAsset.filter(project_id=ctx.project.id).count() == 2
    finally:
        await Tortoise.close_connections()


async def test_upload_asset_rejects_missing_folder_and_oversize(monkeypatch):
    await _start_db()
    try:
        ctx = await _project_fixture()
        _patch_endpoint(monkeypatch, ctx.project)
        await _install_upload_stubs(monkeypatch)
        user = SimpleNamespace(id=ctx.user.id)

        with pytest.raises(BusinessError) as missing_folder:
            await assets_endpoint.upload_asset(
                request=None,
                project_id=ctx.project.id,
                file=_FakeUpload(b"x"),
                folder_id=uuid4(),
                document_id=None,
                current_user=user,
            )
        assert missing_folder.value.code == ResponseCode.PROJECT_FOLDER_NOT_FOUND

        with pytest.raises(BusinessError) as oversize:
            await assets_endpoint.upload_asset(
                request=None,
                project_id=ctx.project.id,
                file=_FakeUpload(b"x" * (assets_endpoint.MAX_PROJECT_ASSET_SIZE + 1)),
                folder_id=None,
                document_id=None,
                current_user=user,
            )
        assert oversize.value.code == ResponseCode.VALIDATION_ERROR
    finally:
        await Tortoise.close_connections()


# ---------------------------------------------------------------------------
# Asset mutation endpoints
# ---------------------------------------------------------------------------


async def test_move_asset_updates_folder_and_rejects_missing(monkeypatch):
    await _start_db()
    try:
        ctx = await _project_fixture()
        _patch_endpoint(monkeypatch, ctx.project)
        user = SimpleNamespace(id=ctx.user.id)
        folder = await _folder(ctx.project, "Target")
        link = await _asset_link(ctx.project, name="move.png")

        moved = await assets_endpoint.move_asset(
            request=None,
            project_id=ctx.project.id,
            asset_id=link.id,
            asset_in=assets_endpoint.ProjectAssetMove(folder_id=folder.id),
            current_user=user,
        )
        assert moved["data"]["folder_id"] == folder.id

        back = await assets_endpoint.move_asset(
            request=None,
            project_id=ctx.project.id,
            asset_id=link.id,
            asset_in=assets_endpoint.ProjectAssetMove(folder_id=None),
            current_user=user,
        )
        assert back["data"]["folder_id"] is None

        with pytest.raises(BusinessError) as absent_asset:
            await assets_endpoint.move_asset(
                request=None,
                project_id=ctx.project.id,
                asset_id=uuid4(),
                asset_in=assets_endpoint.ProjectAssetMove(folder_id=None),
                current_user=user,
            )
        assert absent_asset.value.code == ResponseCode.PROJECT_ASSET_NOT_FOUND

        with pytest.raises(BusinessError) as absent_folder:
            await assets_endpoint.move_asset(
                request=None,
                project_id=ctx.project.id,
                asset_id=link.id,
                asset_in=assets_endpoint.ProjectAssetMove(folder_id=uuid4()),
                current_user=user,
            )
        assert absent_folder.value.code == ResponseCode.PROJECT_FOLDER_NOT_FOUND
    finally:
        await Tortoise.close_connections()


async def test_delete_asset_enforces_ownership_matrix(monkeypatch):
    await _start_db()
    try:
        ctx = await _project_fixture()
        state = _patch_endpoint(monkeypatch, ctx.project)
        other_user = await User.create(
            username=f"other_{uuid4().hex[:8]}",
            email=f"other_{uuid4().hex[:8]}@example.com",
            hashed_password="x",
        )
        user = SimpleNamespace(id=ctx.user.id)

        with pytest.raises(BusinessError) as absent:
            await assets_endpoint.delete_asset(
                request=None,
                project_id=ctx.project.id,
                asset_id=uuid4(),
                current_user=user,
            )
        assert absent.value.code == ResponseCode.PROJECT_ASSET_NOT_FOUND

        foreign = await _asset_link(
            ctx.project, name="foreign.png", added_by_id=other_user.id
        )
        state["role"] = "editor"
        with pytest.raises(BusinessError) as denied:
            await assets_endpoint.delete_asset(
                request=None,
                project_id=ctx.project.id,
                asset_id=foreign.id,
                current_user=user,
            )
        assert denied.value.code == ResponseCode.PROJECT_ACCESS_DENIED

        own = await _asset_link(ctx.project, name="own.png", added_by_id=ctx.user.id)
        deleted = await assets_endpoint.delete_asset(
            request=None,
            project_id=ctx.project.id,
            asset_id=own.id,
            current_user=user,
        )
        assert deleted["data"]["asset_id"] == str(own.asset_id)

        state["role"] = "owner"
        owner_deleted = await assets_endpoint.delete_asset(
            request=None,
            project_id=ctx.project.id,
            asset_id=foreign.id,
            current_user=user,
        )
        assert owner_deleted["data"]["asset_id"] == str(foreign.asset_id)
    finally:
        await Tortoise.close_connections()


async def test_restore_and_purge_asset_require_trashed_rows(monkeypatch):
    await _start_db()
    try:
        ctx = await _project_fixture()
        _patch_endpoint(monkeypatch, ctx.project)
        user = SimpleNamespace(id=ctx.user.id)
        link = await _asset_link(ctx.project, name="restore.png")

        with pytest.raises(BusinessError) as not_trashed:
            await assets_endpoint.restore_asset(
                request=None,
                project_id=ctx.project.id,
                asset_id=link.id,
                current_user=user,
            )
        assert not_trashed.value.code == ResponseCode.PROJECT_ASSET_NOT_FOUND

        await ProjectAsset.filter(id=link.id).update(deleted_at=datetime.now(UTC))
        restored = await assets_endpoint.restore_asset(
            request=None,
            project_id=ctx.project.id,
            asset_id=link.id,
            current_user=user,
        )
        assert restored["data"]["id"] == link.id
        assert (await ProjectAsset.filter(id=link.id).first()).deleted_at is None

        with pytest.raises(BusinessError) as purge_missing:
            await assets_endpoint.purge_trashed_asset(
                request=None,
                project_id=ctx.project.id,
                asset_id=link.id,
                current_user=user,
            )
        assert purge_missing.value.code == ResponseCode.PROJECT_ASSET_NOT_FOUND

        await ProjectAsset.filter(id=link.id).update(deleted_at=datetime.now(UTC))
        delete_mock = AsyncMock(return_value=1)
        monkeypatch.setattr(assets_endpoint, "delete_assets_by_ids", delete_mock)
        purged = await assets_endpoint.purge_trashed_asset(
            request=None,
            project_id=ctx.project.id,
            asset_id=link.id,
            current_user=user,
        )
        assert purged["data"]["asset_id"] == str(link.asset_id)
        delete_mock.assert_awaited_once_with([link.asset_id])
    finally:
        await Tortoise.close_connections()


async def test_media_url_rejects_unavailable_asset(monkeypatch):
    await _start_db()
    try:
        ctx = await _project_fixture()
        _patch_endpoint(monkeypatch, ctx.project)
        link = await _asset_link(ctx.project, name="gone.png")
        available = await assets_endpoint.project_asset_media_url(
            project_id=ctx.project.id,
            asset_id=link.id,
            current_user=SimpleNamespace(id=ctx.user.id),
        )
        assert "sig=" in available["data"]["url"]
        await Asset.filter(id=link.asset_id).update(status=AssetStatus.DELETED)
        with pytest.raises(BusinessError) as unavailable:
            await assets_endpoint.project_asset_media_url(
                project_id=ctx.project.id,
                asset_id=link.id,
                current_user=SimpleNamespace(id=ctx.user.id),
            )
        assert unavailable.value.code == ResponseCode.PROJECT_ASSET_NOT_FOUND
    finally:
        await Tortoise.close_connections()


# ---------------------------------------------------------------------------
# document_agent_assets: pure helpers
# ---------------------------------------------------------------------------


def test_pure_media_helpers_and_expiry_matrix():
    now = datetime.now(UTC)
    assert doc_assets._expired(SimpleNamespace(expires_at=None)) is False
    assert doc_assets._expired(SimpleNamespace(expires_at=now - timedelta(minutes=1)))
    assert not doc_assets._expired(
        SimpleNamespace(expires_at=now + timedelta(minutes=1))
    )
    naive_now = now.replace(tzinfo=None)
    assert doc_assets._expired(
        SimpleNamespace(expires_at=naive_now - timedelta(minutes=1))
    )
    assert not doc_assets._expired(
        SimpleNamespace(expires_at=naive_now + timedelta(minutes=1))
    )

    assert doc_assets._as_uuid("not-a-uuid") is None
    assert doc_assets._as_uuid(None) is None
    assert doc_assets._block_media("not-a-map") == []
    assert doc_assets._block_media({"media": "nope"}) == []
    assert doc_assets._block_media({"media": [{"index": 0}, "junk", None]}) == [
        {"index": 0}
    ]
    assert doc_assets._block_by_id(None, "x") is None
    assert doc_assets._block_by_id(["junk", {"id": 7}], "7") == {"id": 7}
    assert doc_assets._media_index({"index": True}) is None
    assert doc_assets._media_index({"index": 2}) == 2


async def test_media_summary_kind_fallback_matrix():
    image = SimpleNamespace(display_filename="a.png", content_type="image/png", size=1)
    document = SimpleNamespace(
        display_filename="a.pdf", content_type="application/pdf", size=1
    )
    assert (
        doc_assets._media_summary(
            entry={"kind": "weird", "index": 0},
            asset=image,
            ref="abcd",
            capabilities=["inspect"],
            already_attached=False,
        )["kind"]
        == "image"
    )
    assert (
        doc_assets._media_summary(
            entry={"kind": "weird", "index": 1},
            asset=document,
            ref="efgh",
            capabilities=["inspect"],
            already_attached=True,
        )["kind"]
        == "file"
    )
    assert (
        doc_assets._media_summary(
            entry={"kind": "video", "index": 2},
            asset=document,
            ref="ijkl",
            capabilities=[],
            already_attached=False,
        )["kind"]
        == "video"
    )


async def test_independently_attached_requires_asset_ids():
    await _start_db()
    try:
        assert (
            await doc_assets._independently_attached(set(), scope_id=uuid4()) is False
        )
    finally:
        await Tortoise.close_connections()


# ---------------------------------------------------------------------------
# document_agent_assets: project asset resolution
# ---------------------------------------------------------------------------


async def test_resolve_project_asset_accepts_link_storage_key_and_rejects_visibility():
    await _start_db()
    try:
        ctx = await _project_fixture()
        link = await _asset_link(ctx.project, name="resolved.png")

        by_link = await doc_assets._resolve_project_asset(
            ctx.project, {"asset_id": str(link.id)}
        )
        assert by_link is not None and by_link.id == link.asset_id

        by_asset = await doc_assets._resolve_project_asset(
            ctx.project, {"asset_id": str(link.asset_id)}
        )
        assert by_asset is not None and by_asset.id == link.asset_id

        by_storage = await doc_assets._resolve_project_asset(
            ctx.project, {"storage_key": f"  {link.asset.storage_key}  "}
        )
        assert by_storage is not None and by_storage.id == link.asset_id

        unlinked = await Asset.create(
            storage_key=f"projects/{uuid4().hex}/unlinked.png",
            original_filename="unlinked.png",
            display_filename="unlinked.png",
            content_type="image/png",
            size=1,
            checksum="u" * 64,
            source=AssetSource.UPLOAD,
            status=AssetStatus.AVAILABLE,
            team_id=ctx.team.id,
        )
        assert (
            await doc_assets._resolve_project_asset(
                ctx.project, {"storage_key": unlinked.storage_key}
            )
            is None
        )
        assert (
            await doc_assets._resolve_project_asset(
                ctx.project, {"asset_id": "bad-uuid", "storage_key": "missing"}
            )
            is None
        )

        failed = await _asset_link(
            ctx.project, name="failed.png", status=AssetStatus.FAILED
        )
        assert (
            await doc_assets._resolve_project_asset(
                ctx.project, {"asset_id": str(failed.id)}
            )
            is None
        )
        derived = await _asset_link(
            ctx.project, name="derived.txt", source=AssetSource.DERIVED_TEXT
        )
        assert (
            await doc_assets._resolve_project_asset(
                ctx.project, {"asset_id": str(derived.id)}
            )
            is None
        )
        other_team = await Team.create(name=f"other-{uuid4().hex[:8]}")
        foreign_team = await _asset_link(
            ctx.project, name="foreign.png", team_id=other_team.id
        )
        assert (
            await doc_assets._resolve_project_asset(
                ctx.project, {"asset_id": str(foreign_team.id)}
            )
            is None
        )
        expired = await _asset_link(
            ctx.project,
            name="expired.png",
            expires_at=datetime.now(UTC) - timedelta(minutes=1),
        )
        assert (
            await doc_assets._resolve_project_asset(
                ctx.project, {"asset_id": str(expired.id)}
            )
            is None
        )
        removed = await _asset_link(
            ctx.project, name="removed.png", deleted_at=datetime.now(UTC)
        )
        assert (
            await doc_assets._resolve_project_asset(
                ctx.project, {"asset_id": str(removed.id)}
            )
            is None
        )
    finally:
        await Tortoise.close_connections()


async def test_freeze_snapshot_media_dedupes_truncates_and_drops_unresolvable():
    await _start_db()
    try:
        ctx = await _project_fixture()
        link = await _asset_link(ctx.project, name="frozen.png")
        entry = {
            "index": 0,
            "kind": "image",
            "asset_id": str(link.id),
            "storage_key": link.asset.storage_key,
        }
        entry_with_url = {
            "index": 1,
            "kind": "image",
            "asset_id": str(link.id),
            "url": "https://example.com/remote.png",
        }
        truncated_media = [
            {"index": index, "asset_id": str(link.id)} for index in range(33)
        ]
        blocks = [
            "junk",
            {"id": "plain", "text": "Body"},
            {"id": "bad-media", "media": "not-a-list"},
            {"id": "unresolved", "media": [{"index": 0, "asset_id": str(uuid4())}]},
            {"id": "dedupe", "media": [entry, dict(entry)]},
            {"id": "with-url", "media": [entry_with_url]},
            {
                "id": "oversized",
                "media_truncated": True,
                "media": truncated_media,
            },
            {"id": "small", "media_truncated": True, "media": [entry]},
        ]

        frozen = await doc_assets.freeze_snapshot_media_blocks(
            blocks, project_id=ctx.project.id
        )
        assert frozen[0] == "junk"
        assert "media" not in frozen[1]
        assert "media" not in frozen[2]
        assert "media" not in frozen[3]
        assert len(frozen[4]["media"]) == 1
        assert frozen[4]["media"][0]["asset_id"] == str(link.asset_id)
        assert frozen[4]["media"][0]["checksum"] == link.asset.checksum
        assert frozen[4]["media"][0]["name"] == link.asset.display_filename
        assert "url" not in frozen[5]["media"][0]
        assert frozen[6]["media_truncated"] is True
        assert len(frozen[6]["media"]) == doc_assets.MAX_MEDIA_PER_BLOCK
        assert "media_truncated" not in frozen[7]

        missing_project = await doc_assets.freeze_snapshot_media_blocks(
            [
                {"id": "keep", "text": "Body"},
                {"id": "drop", "media": [entry]},
                "untouched",
            ],
            project_id=uuid4(),
        )
        assert missing_project[0] == {"id": "keep", "text": "Body"}
        assert "media" not in missing_project[1]
        assert missing_project[2] == "untouched"
    finally:
        await Tortoise.close_connections()


# ---------------------------------------------------------------------------
# document_agent_assets: task authorization and binding validation
# ---------------------------------------------------------------------------


async def _doc_context() -> dict:
    await _start_db()
    team = await Team.create(name=f"doc-assets-{uuid4().hex[:8]}")
    user = await User.create(
        username=f"doc_assets_{uuid4().hex[:8]}",
        email=f"doc_assets_{uuid4().hex[:8]}@example.com",
        hashed_password="x",
        is_superuser=True,
    )
    project = await Project.create(team_id=team.id, name="Project")
    agent = await Agent.create(
        team_id=team.id,
        name="Doc agent",
        created_by_id=user.id,
        status=AgentStatus.PUBLISHED,
        visibility=AgentVisibility.TEAM,
    )
    await ProjectAgent.create(project_id=project.id, agent_id=agent.id)
    conversation = await Conversation.create(agent_id=agent.id, user_id=user.id)
    document = await ProjectDocument.create(
        project_id=project.id, title="Design", created_by_id=user.id
    )
    link = await _asset_link(project, name="diagram.png")
    await ProjectDocumentMedia.create(
        document_id=document.id, project_id=project.id, asset_id=link.asset_id
    )
    media = [
        {
            "index": 0,
            "kind": "image",
            "asset_id": str(link.id),
            "storage_key": link.asset.storage_key,
            "checksum": link.asset.checksum,
        }
    ]
    blocks = [
        {"id": "img-1", "type": "image", "text": "", "depth": 0, "media": media},
        {"id": "p-1", "type": "paragraph", "text": "Body", "depth": 0},
    ]
    blocks, snapshot_hash = build_snapshot(
        title=document.title, content=[], state=None, update_id=None, blocks=blocks
    )
    run_id = uuid4()
    task = await ProjectDocumentAgentTask.create(
        document_id=document.id,
        project_id=project.id,
        team_id=team.id,
        operation_id=uuid4(),
        mention_id=uuid4(),
        block_id="result-block",
        anchor_block_id="anchor",
        agent_id=agent.id,
        initiator_id=user.id,
        conversation_id=conversation.id,
        run_id=run_id,
        instruction="Describe the image",
        state="submitted",
        snapshot_title=document.title,
        snapshot_update_id=1,
        snapshot_hash=snapshot_hash,
        snapshot_blocks=blocks,
    )
    return {
        "team": team,
        "project": project,
        "user": user,
        "agent": agent,
        "conversation": conversation,
        "document": document,
        "link": link,
        "asset": link.asset,
        "task": task,
        "run_id": run_id,
    }


async def _make_binding(
    ctx: dict, *, asset=None, block_id: str = "img-1", **overrides
) -> ProjectDocumentAgentAsset:
    asset = asset or ctx["asset"]
    ref = await asset_service.get_or_create_ref(
        scope_type=AssetScopeType.CONVERSATION,
        scope_id=ctx["conversation"].id,
        asset=asset,
    )
    values = {
        "task_id": ctx["task"].id,
        "run_id": ctx["run_id"],
        "document_id": ctx["document"].id,
        "project_id": ctx["project"].id,
        "block_id": block_id,
        "scope_ref_id": ref.id,
        "scope_type": AssetScopeType.CONVERSATION,
        "scope_id": ctx["conversation"].id,
        "ref": ref.ref,
        "asset_id": asset.id,
        "asset_checksum": asset.checksum,
        "snapshot_hash": ctx["task"].snapshot_hash,
    }
    values.update(overrides)
    return await ProjectDocumentAgentAsset.create(**values)


async def test_authorize_task_rejects_each_invariant(monkeypatch):
    ctx = await _doc_context()
    try:
        task, user, run_id = ctx["task"], ctx["user"], ctx["run_id"]
        assert (
            await doc_assets._authorize_task(task, run_id=run_id, user_id=user.id)
        ) is not None

        assert (
            await doc_assets._authorize_task(task, run_id=uuid4(), user_id=user.id)
        ) is None

        task.state = "cancelled"
        assert (
            await doc_assets._authorize_task(task, run_id=run_id, user_id=user.id)
        ) is None
        task.state = "submitted"

        original_initiator = task.initiator_id
        task.initiator_id = None
        assert (
            await doc_assets._authorize_task(task, run_id=run_id, user_id=user.id)
        ) is None
        task.initiator_id = original_initiator

        original_conversation = task.conversation_id
        task.conversation_id = None
        assert (
            await doc_assets._authorize_task(task, run_id=run_id, user_id=user.id)
        ) is None
        task.conversation_id = original_conversation

        assert (
            await doc_assets._authorize_task(task, run_id=run_id, user_id=uuid4())
        ) is None

        original_team = task.team_id
        task.team_id = uuid4()
        assert (
            await doc_assets._authorize_task(task, run_id=run_id, user_id=user.id)
        ) is None
        task.team_id = original_team

        await ProjectDocument.filter(id=ctx["document"].id).update(
            deleted_at=datetime.now(UTC)
        )
        assert (
            await doc_assets._authorize_task(task, run_id=run_id, user_id=user.id)
        ) is None
        await ProjectDocument.filter(id=ctx["document"].id).update(deleted_at=None)

        task.conversation_id = uuid4()
        assert (
            await doc_assets._authorize_task(task, run_id=run_id, user_id=user.id)
        ) is None
        task.conversation_id = original_conversation

        other_user = await User.create(
            username=f"other_{uuid4().hex[:8]}",
            email=f"other_{uuid4().hex[:8]}@example.com",
            hashed_password="x",
        )
        await Conversation.filter(id=ctx["conversation"].id).update(
            user_id=other_user.id
        )
        assert (
            await doc_assets._authorize_task(task, run_id=run_id, user_id=user.id)
        ) is None
        await Conversation.filter(id=ctx["conversation"].id).update(user_id=user.id)

        original_initiator = task.initiator_id
        task.initiator_id = uuid4()
        assert (
            await doc_assets._authorize_task(task, run_id=run_id, user_id=None)
        ) is None
        task.initiator_id = original_initiator

        await User.filter(id=user.id).update(is_active=False)
        assert (
            await doc_assets._authorize_task(task, run_id=run_id, user_id=user.id)
        ) is None
        await User.filter(id=user.id).update(is_active=True)

        async def _deny(*_args, **_kwargs):
            raise BusinessError(
                code=ResponseCode.PROJECT_ACCESS_DENIED,
                msg_key="project_access_denied",
                status_code=403,
            )

        monkeypatch.setattr("app.api.v1.colsland.access.check_project_access", _deny)
        assert (
            await doc_assets._authorize_task(task, run_id=run_id, user_id=user.id)
        ) is None
        monkeypatch.undo()

        await ProjectAgent.filter(
            project_id=ctx["project"].id, agent_id=ctx["agent"].id
        ).delete()
        assert (
            await doc_assets._authorize_task(task, run_id=run_id, user_id=user.id)
        ) is None
        await ProjectAgent.create(
            project_id=ctx["project"].id, agent_id=ctx["agent"].id
        )

        await Agent.filter(id=ctx["agent"].id).update(status=AgentStatus.DRAFT)
        assert (
            await doc_assets._authorize_task(task, run_id=run_id, user_id=user.id)
        ) is None
        await Agent.filter(id=ctx["agent"].id).update(
            status=AgentStatus.PUBLISHED, visibility=AgentVisibility.PRIVATE
        )
        assert (
            await doc_assets._authorize_task(task, run_id=run_id, user_id=user.id)
        ) is None
        await Agent.filter(id=ctx["agent"].id).update(visibility=AgentVisibility.TEAM)

        authorized = await doc_assets._authorize_task(
            task, run_id=run_id, user_id=user.id
        )
        assert authorized is not None
        assert authorized[0].id == ctx["project"].id
    finally:
        await Tortoise.close_connections()


async def test_snapshot_media_has_asset_matches_each_identity():
    ctx = await _doc_context()
    try:
        asset = ctx["asset"]
        project = ctx["project"]
        assert (
            await doc_assets._snapshot_media_has_asset(
                {"media": []}, project=project, asset=asset
            )
            is False
        )
        assert (
            await doc_assets._snapshot_media_has_asset(
                {"media": [{"checksum": "f" * 64}]}, project=project, asset=asset
            )
            is False
        )
        assert await doc_assets._snapshot_media_has_asset(
            {"media": [{"asset_id": str(asset.id)}]}, project=project, asset=asset
        )
        assert await doc_assets._snapshot_media_has_asset(
            {"media": [{"storage_key": asset.storage_key}]},
            project=project,
            asset=asset,
        )
        assert await doc_assets._snapshot_media_has_asset(
            {"media": [{"asset_id": str(ctx["link"].id)}]},
            project=project,
            asset=asset,
        )
        assert (
            await doc_assets._snapshot_media_has_asset(
                {"media": [{"asset_id": str(uuid4())}]}, project=project, asset=asset
            )
            is False
        )
    finally:
        await Tortoise.close_connections()


async def test_binding_is_valid_rejections():
    ctx = await _doc_context()
    try:
        binding = await _make_binding(ctx)
        run_id, user_id = ctx["run_id"], ctx["user"].id
        assert (
            await doc_assets._binding_is_valid(binding, run_id=run_id, user_id=user_id)
            is True
        )
        assert (
            await doc_assets._binding_is_valid(binding, run_id=uuid4(), user_id=user_id)
            is False
        )

        binding.scope_type = AssetScopeType.PROJECT
        assert (
            await doc_assets._binding_is_valid(binding, run_id=run_id, user_id=user_id)
            is False
        )
        binding = await ProjectDocumentAgentAsset.get(id=binding.id)

        binding.task_id = uuid4()
        assert (
            await doc_assets._binding_is_valid(binding, run_id=run_id, user_id=user_id)
            is False
        )
        binding = await ProjectDocumentAgentAsset.get(id=binding.id)

        mismatched_task = SimpleNamespace(
            document_id=uuid4(),
            project_id=binding.project_id,
            conversation_id=binding.scope_id,
            snapshot_hash=binding.snapshot_hash,
        )
        assert (
            await doc_assets._binding_is_valid(
                binding, run_id=run_id, user_id=user_id, task=mismatched_task
            )
            is False
        )

        binding.block_id = "missing-block"
        assert (
            await doc_assets._binding_is_valid(binding, run_id=run_id, user_id=user_id)
            is False
        )
        binding = await ProjectDocumentAgentAsset.get(id=binding.id)

        binding.ref = "zzzz"
        assert (
            await doc_assets._binding_is_valid(binding, run_id=run_id, user_id=user_id)
            is False
        )
        binding = await ProjectDocumentAgentAsset.get(id=binding.id)

        binding.asset_id = uuid4()
        assert (
            await doc_assets._binding_is_valid(binding, run_id=run_id, user_id=user_id)
            is False
        )
        binding = await ProjectDocumentAgentAsset.get(id=binding.id)

        await Asset.filter(id=binding.asset_id).update(status=AssetStatus.FAILED)
        assert (
            await doc_assets._binding_is_valid(binding, run_id=run_id, user_id=user_id)
            is False
        )
        await Asset.filter(id=binding.asset_id).update(status=AssetStatus.AVAILABLE)

        await Asset.filter(id=binding.asset_id).update(
            expires_at=datetime.now(UTC) - timedelta(minutes=1)
        )
        assert (
            await doc_assets._binding_is_valid(binding, run_id=run_id, user_id=user_id)
            is False
        )
        await Asset.filter(id=binding.asset_id).update(expires_at=None)

        await ProjectAsset.filter(id=ctx["link"].id).update(
            deleted_at=datetime.now(UTC)
        )
        assert (
            await doc_assets._binding_is_valid(binding, run_id=run_id, user_id=user_id)
            is False
        )
        await ProjectAsset.filter(id=ctx["link"].id).update(deleted_at=None)

        assert (
            await doc_assets._binding_is_valid(binding, run_id=run_id, user_id=user_id)
            is True
        )
    finally:
        await Tortoise.close_connections()


async def test_get_or_create_binding_recovers_from_integrity_error(monkeypatch):
    ctx = await _doc_context()
    try:
        binding = await _make_binding(ctx)
        existing = SimpleNamespace(id=binding.id)
        monkeypatch.setattr(
            ProjectDocumentAgentAsset,
            "get_or_create",
            AsyncMock(side_effect=IntegrityError("duplicate")),
        )
        monkeypatch.setattr(
            ProjectDocumentAgentAsset,
            "get_or_none",
            AsyncMock(return_value=existing),
        )
        recovered, created = await doc_assets._get_or_create_binding(
            task=ctx["task"],
            block_id="img-1",
            asset=ctx["asset"],
            scope_ref=SimpleNamespace(
                id=binding.scope_ref_id,
                scope_type=binding.scope_type,
                scope_id=binding.scope_id,
                ref=binding.ref,
            ),
        )
        assert recovered is existing
        assert created is False

        monkeypatch.setattr(
            ProjectDocumentAgentAsset,
            "get_or_none",
            AsyncMock(return_value=None),
        )
        with pytest.raises(IntegrityError):
            await doc_assets._get_or_create_binding(
                task=ctx["task"],
                block_id="img-1",
                asset=ctx["asset"],
                scope_ref=SimpleNamespace(
                    id=binding.scope_ref_id,
                    scope_type=binding.scope_type,
                    scope_id=binding.scope_id,
                    ref=binding.ref,
                ),
            )
    finally:
        await Tortoise.close_connections()


# ---------------------------------------------------------------------------
# document_agent_assets: denial wrappers and hidden refs
# ---------------------------------------------------------------------------


async def test_document_bound_wrappers_reject_other_scopes_and_missing_bindings(
    monkeypatch,
):
    ctx = await _doc_context()
    try:
        scope_id = ctx["conversation"].id
        assert not await doc_assets.is_document_bound_ref(
            scope_type=AssetScopeType.PROJECT, scope_id=scope_id, ref="abcd"
        )
        assert not await doc_assets.document_bound_asset_denied(
            asset_id=ctx["asset"].id,
            scope_type=AssetScopeType.PROJECT,
            scope_id=scope_id,
            user_id=ctx["user"].id,
        )
        assert not await doc_assets.document_bound_ref_denied(
            scope_type=AssetScopeType.PROJECT,
            scope_id=scope_id,
            ref="abcd",
            user_id=ctx["user"].id,
        )
        assert (
            await doc_assets.hidden_document_scope_refs(
                scope_type=AssetScopeType.PROJECT,
                scope_id=scope_id,
                user_id=ctx["user"].id,
            )
            == set()
        )

        binding = await _make_binding(ctx)
        assert await doc_assets.is_document_bound_ref(
            scope_type=AssetScopeType.CONVERSATION,
            scope_id=scope_id,
            ref=binding.ref,
        )
        assert not await doc_assets.is_document_bound_ref(
            scope_type=AssetScopeType.CONVERSATION,
            scope_id=scope_id,
            ref="nope",
        )

        assert not await doc_assets.document_bound_asset_denied(
            asset_id=uuid4(),
            scope_type=AssetScopeType.CONVERSATION,
            scope_id=scope_id,
            user_id=ctx["user"].id,
        )
        assert not await doc_assets.document_bound_ref_denied(
            scope_type=AssetScopeType.CONVERSATION,
            scope_id=scope_id,
            ref="zkzk",
            user_id=ctx["user"].id,
        )
        assert (
            await doc_assets.hidden_document_scope_refs(
                scope_type=AssetScopeType.CONVERSATION,
                scope_id=uuid4(),
                user_id=ctx["user"].id,
            )
            == set()
        )

        # A binding recorded in another conversation is skipped, and the loop
        # still falls through to the deny verdict.
        with run_identity_scope(ctx["run_id"]):
            assert await doc_assets.document_bound_asset_denied(
                asset_id=ctx["asset"].id,
                scope_type=AssetScopeType.CONVERSATION,
                scope_id=uuid4(),
                user_id=ctx["user"].id,
            )

        # A cancelled task makes the matching binding invalid, so the loop
        # must exhaust instead of returning an allow.
        await ProjectDocumentAgentTask.filter(id=ctx["task"].id).update(
            state="cancelled"
        )
        with run_identity_scope(ctx["run_id"]):
            assert await doc_assets.document_bound_asset_denied(
                asset_id=ctx["asset"].id,
                scope_type=AssetScopeType.CONVERSATION,
                scope_id=scope_id,
                user_id=ctx["user"].id,
            )
            assert await doc_assets.document_bound_ref_denied(
                scope_type=AssetScopeType.CONVERSATION,
                scope_id=scope_id,
                ref=binding.ref,
                user_id=ctx["user"].id,
            )
        await ProjectDocumentAgentTask.filter(id=ctx["task"].id).update(
            state="submitted"
        )

        def _explode(*_args, **_kwargs):
            raise RuntimeError("no ORM session")

        with monkeypatch.context() as scoped:
            scoped.setattr(ProjectDocumentAgentAsset, "filter", _explode)
            assert not await doc_assets.is_document_bound_ref(
                scope_type=AssetScopeType.CONVERSATION,
                scope_id=scope_id,
                ref=binding.ref,
            )

        monkeypatch.setattr(Tortoise, "is_inited", staticmethod(lambda: False))
        assert not await doc_assets.is_document_bound_ref(
            scope_type=AssetScopeType.CONVERSATION,
            scope_id=scope_id,
            ref=binding.ref,
        )
        assert not await doc_assets.document_bound_asset_denied(
            asset_id=ctx["asset"].id,
            scope_type=AssetScopeType.CONVERSATION,
            scope_id=scope_id,
            user_id=ctx["user"].id,
        )
        assert not await doc_assets.document_bound_ref_denied(
            scope_type=AssetScopeType.CONVERSATION,
            scope_id=scope_id,
            ref=binding.ref,
            user_id=ctx["user"].id,
        )
        assert (
            await doc_assets.hidden_document_scope_refs(
                scope_type=AssetScopeType.CONVERSATION,
                scope_id=scope_id,
                user_id=ctx["user"].id,
            )
            == set()
        )
    finally:
        await Tortoise.close_connections()


async def test_document_bound_refs_allow_only_own_run_or_independent_attachment():
    ctx = await _doc_context()
    try:
        binding = await _make_binding(ctx)
        scope_id = ctx["conversation"].id
        asset_id = ctx["asset"].id

        # Outside the run the ref must be denied.
        assert await doc_assets.document_bound_ref_denied(
            scope_type=AssetScopeType.CONVERSATION,
            scope_id=scope_id,
            ref=binding.ref,
            user_id=ctx["user"].id,
        )
        assert await doc_assets.document_bound_asset_denied(
            asset_id=asset_id,
            scope_type=AssetScopeType.CONVERSATION,
            scope_id=scope_id,
            user_id=ctx["user"].id,
        )

        with run_identity_scope(ctx["run_id"]):
            assert not await doc_assets.document_bound_ref_denied(
                scope_type=AssetScopeType.CONVERSATION,
                scope_id=scope_id,
                ref=binding.ref,
                user_id=ctx["user"].id,
            )
            assert not await doc_assets.document_bound_asset_denied(
                asset_id=asset_id,
                scope_type=AssetScopeType.CONVERSATION,
                scope_id=scope_id,
                user_id=ctx["user"].id,
            )
            assert (
                await doc_assets.hidden_document_scope_refs(
                    scope_type=AssetScopeType.CONVERSATION,
                    scope_id=scope_id,
                    user_id=ctx["user"].id,
                )
                == set()
            )

        # The same asset independently attached to an active message keeps access.
        message = await Message.create(
            conversation_id=scope_id,
            role=MessageRole.USER,
            content="attached",
            is_active=True,
        )
        await MessageAsset.create(
            message_id=message.id, asset_id=asset_id, role="attachment"
        )
        assert not await doc_assets.document_bound_ref_denied(
            scope_type=AssetScopeType.CONVERSATION,
            scope_id=scope_id,
            ref=binding.ref,
            user_id=ctx["user"].id,
        )
        assert not await doc_assets.document_bound_asset_denied(
            asset_id=asset_id,
            scope_type=AssetScopeType.CONVERSATION,
            scope_id=scope_id,
            user_id=ctx["user"].id,
        )
        assert (
            await doc_assets.hidden_document_scope_refs(
                scope_type=AssetScopeType.CONVERSATION,
                scope_id=scope_id,
                user_id=ctx["user"].id,
            )
            == set()
        )
    finally:
        await Tortoise.close_connections()


async def test_hidden_document_scope_refs_skips_valid_bindings():
    ctx = await _doc_context()
    try:
        binding = await _make_binding(ctx)
        scope_id = ctx["conversation"].id
        hidden = await doc_assets.hidden_document_scope_refs(
            scope_type=AssetScopeType.CONVERSATION,
            scope_id=scope_id,
            user_id=ctx["user"].id,
        )
        assert hidden == {binding.ref}

        # A task that disappeared leaves the ref hidden rather than open.
        await ProjectDocumentAgentTask.filter(id=ctx["task"].id).update(
            state="cancelled"
        )
        with run_identity_scope(ctx["run_id"]):
            assert await doc_assets.hidden_document_scope_refs(
                scope_type=AssetScopeType.CONVERSATION,
                scope_id=scope_id,
                user_id=ctx["user"].id,
            ) == {binding.ref}
        await ProjectDocumentAgentTask.filter(id=ctx["task"].id).update(
            state="submitted"
        )

        second_link = await _asset_link(ctx["project"], name="second.png")
        second_binding = await _make_binding(
            ctx, asset=second_link.asset, block_id="img-2"
        )
        with run_identity_scope(ctx["run_id"]):
            # The second binding reuses the cached task and has no matching
            # snapshot block, so only its ref stays hidden.
            assert await doc_assets.hidden_document_scope_refs(
                scope_type=AssetScopeType.CONVERSATION,
                scope_id=scope_id,
                user_id=ctx["user"].id,
            ) == {second_binding.ref}
        await ProjectDocumentAgentTask.filter(id=ctx["task"].id).update(
            state="cancelled"
        )
        with run_identity_scope(ctx["run_id"]):
            assert await doc_assets.hidden_document_scope_refs(
                scope_type=AssetScopeType.CONVERSATION,
                scope_id=scope_id,
                user_id=ctx["user"].id,
            ) == {binding.ref, second_binding.ref}
        await ProjectDocumentAgentTask.filter(id=ctx["task"].id).update(
            state="submitted"
        )
    finally:
        await Tortoise.close_connections()


# ---------------------------------------------------------------------------
# document_agent_assets: attach_snapshot_block_assets branches
# ---------------------------------------------------------------------------


async def test_attach_rejects_missing_task_run_and_revoked_document():
    ctx = await _doc_context()
    try:
        missing = await doc_assets.attach_snapshot_block_assets(
            task_id=uuid4(), block_id="img-1"
        )
        assert missing["error"] == "document_task_not_found"

        no_run = await doc_assets.attach_snapshot_block_assets(
            task_id=ctx["task"].id, block_id="img-1"
        )
        assert no_run["error"] == "run_scope_unavailable"

        with run_identity_scope(uuid4()):
            mismatch = await doc_assets.attach_snapshot_block_assets(
                task_id=ctx["task"].id, block_id="img-1"
            )
        assert mismatch["error"] == "run_scope_mismatch"

        with run_identity_scope(ctx["run_id"]):
            unknown_block = await doc_assets.attach_snapshot_block_assets(
                task_id=ctx["task"].id, block_id="missing"
            )
            bad_index = await doc_assets.attach_snapshot_block_assets(
                task_id=ctx["task"].id, block_id="img-1", index=99
            )
            no_media = await doc_assets.attach_snapshot_block_assets(
                task_id=ctx["task"].id, block_id="p-1"
            )
        assert unknown_block["error"] == "block_not_found"
        assert bad_index["error"] == "media_index_not_found"
        assert no_media["error"] == "no_media"

        await ProjectDocument.filter(id=ctx["document"].id).update(
            deleted_at=datetime.now(UTC)
        )
        with run_identity_scope(ctx["run_id"]):
            revoked = await doc_assets.attach_snapshot_block_assets(
                task_id=ctx["task"].id, block_id="img-1"
            )
        assert revoked["error"] == "document_access_revoked"
    finally:
        await Tortoise.close_connections()


async def test_attach_requires_conversation_and_matching_frozen_checksum(monkeypatch):
    ctx = await _doc_context()
    try:

        async def _authorized(*_args, **_kwargs):
            return ctx["project"], ctx["user"]

        monkeypatch.setattr(doc_assets, "_authorize_task", _authorized)
        await ProjectDocumentAgentTask.filter(id=ctx["task"].id).update(
            conversation_id=None
        )
        with run_identity_scope(ctx["run_id"]):
            unavailable = await doc_assets.attach_snapshot_block_assets(
                task_id=ctx["task"].id, block_id="img-1"
            )
        assert unavailable["error"] == "conversation_unavailable"
        await ProjectDocumentAgentTask.filter(id=ctx["task"].id).update(
            conversation_id=ctx["conversation"].id
        )
        monkeypatch.undo()

        blocks = [
            {
                "id": "img-1",
                "type": "image",
                "text": "",
                "depth": 0,
                "media": [
                    {
                        "index": 0,
                        "kind": "image",
                        "asset_id": str(ctx["link"].id),
                        "checksum": "f" * 64,
                    }
                ],
            }
        ]
        blocks, snapshot_hash = build_snapshot(
            title="Design", content=[], state=None, update_id=None, blocks=blocks
        )
        await ProjectDocumentAgentTask.filter(id=ctx["task"].id).update(
            snapshot_blocks=blocks, snapshot_hash=snapshot_hash
        )
        with run_identity_scope(ctx["run_id"]):
            mismatched = await doc_assets.attach_snapshot_block_assets(
                task_id=ctx["task"].id, block_id="img-1"
            )
        assert mismatched["error"] == "no_resolvable_asset"

        unresolved_blocks = [
            {
                "id": "img-1",
                "type": "image",
                "text": "",
                "depth": 0,
                "media": [{"index": 0, "asset_id": str(uuid4())}],
            }
        ]
        unresolved_blocks, unresolved_hash = build_snapshot(
            title="Design",
            content=[],
            state=None,
            update_id=None,
            blocks=unresolved_blocks,
        )
        await ProjectDocumentAgentTask.filter(id=ctx["task"].id).update(
            snapshot_blocks=unresolved_blocks, snapshot_hash=unresolved_hash
        )
        with run_identity_scope(ctx["run_id"]):
            unresolved = await doc_assets.attach_snapshot_block_assets(
                task_id=ctx["task"].id, block_id="img-1"
            )
        assert unresolved["error"] == "no_resolvable_asset"
    finally:
        await Tortoise.close_connections()


async def test_attach_reports_binding_conflict(monkeypatch):
    ctx = await _doc_context()
    try:

        async def _conflict(**_kwargs):
            return (
                SimpleNamespace(
                    snapshot_hash="mismatch",
                    scope_ref_id=uuid4(),
                    asset_checksum="other",
                ),
                True,
            )

        monkeypatch.setattr(doc_assets, "_get_or_create_binding", _conflict)
        with run_identity_scope(ctx["run_id"]):
            result = await doc_assets.attach_snapshot_block_assets(
                task_id=ctx["task"].id, block_id="img-1"
            )
        assert result["error"] == "binding_conflict"
        assert result["block_id"] == "img-1"
    finally:
        await Tortoise.close_connections()


async def test_attach_summarizes_unknown_media_kinds_by_content_type():
    ctx = await _doc_context()
    try:
        image_entry = {
            "index": 0,
            "kind": "unexpected",
            "asset_id": str(ctx["link"].id),
            "checksum": ctx["asset"].checksum,
        }
        document_link = await _asset_link(
            ctx["project"], name="brief.pdf", content_type="application/pdf"
        )
        document_entry = {
            "index": 1,
            "kind": "unexpected",
            "asset_id": str(document_link.id),
            "checksum": document_link.asset.checksum,
        }
        blocks = [
            {
                "id": "img-1",
                "type": "image",
                "text": "",
                "depth": 0,
                "media": [image_entry, document_entry],
            }
        ]
        blocks, snapshot_hash = build_snapshot(
            title="Design", content=[], state=None, update_id=None, blocks=blocks
        )
        await ProjectDocumentAgentTask.filter(id=ctx["task"].id).update(
            snapshot_blocks=blocks, snapshot_hash=snapshot_hash
        )
        with run_identity_scope(ctx["run_id"]):
            image_result = await doc_assets.attach_snapshot_block_assets(
                task_id=ctx["task"].id, block_id="img-1", index=0
            )
            document_result = await doc_assets.attach_snapshot_block_assets(
                task_id=ctx["task"].id, block_id="img-1", index=1
            )
        assert image_result["media"][0]["kind"] == "image"
        assert document_result["media"][0]["kind"] == "file"
    finally:
        await Tortoise.close_connections()


async def test_restore_folder_requires_trashed_row(monkeypatch):
    await _start_db()
    try:
        ctx = await _project_fixture()
        _patch_endpoint(monkeypatch, ctx.project)
        user = SimpleNamespace(id=ctx.user.id)
        folder = await _folder(ctx.project, "Restore me")
        with pytest.raises(BusinessError) as missing:
            await assets_endpoint.restore_folder(
                request=None,
                project_id=ctx.project.id,
                folder_id=folder.id,
                current_user=user,
            )
        assert missing.value.code == ResponseCode.PROJECT_FOLDER_NOT_FOUND

        await ProjectAssetFolder.filter(id=folder.id).update(
            deleted_at=datetime.now(UTC)
        )
        restored = await assets_endpoint.restore_folder(
            request=None,
            project_id=ctx.project.id,
            folder_id=folder.id,
            current_user=user,
        )
        assert restored["data"]["name"] == "Restore me"
        row = await ProjectAssetFolder.filter(id=folder.id).first()
        assert row.deleted_at is None
    finally:
        await Tortoise.close_connections()


async def test_usage_endpoint_resolves_link_and_bare_asset_ids(monkeypatch):
    await _start_db()
    try:
        ctx = await _project_fixture()
        _patch_endpoint(monkeypatch, ctx.project)
        user = SimpleNamespace(id=ctx.user.id)
        link = await _asset_link(ctx.project, name="used.png")
        document = await ProjectDocument.create(
            project_id=ctx.project.id, title="Uses asset"
        )
        await ProjectDocumentMedia.create(
            document_id=document.id,
            project_id=ctx.project.id,
            asset_id=link.asset_id,
        )

        by_link = await assets_endpoint.project_asset_usage(
            project_id=ctx.project.id, asset_id=link.id, current_user=user
        )
        assert by_link["data"]["document_count"] == 1
        assert by_link["data"]["documents"] == [
            {"id": str(document.id), "title": "Uses asset"}
        ]

        by_asset = await assets_endpoint.project_asset_usage(
            project_id=ctx.project.id, asset_id=link.asset_id, current_user=user
        )
        assert by_asset["data"]["document_count"] == 1

        unknown = await assets_endpoint.project_asset_usage(
            project_id=ctx.project.id, asset_id=uuid4(), current_user=user
        )
        assert unknown["data"] == {"document_count": 0, "documents": []}
    finally:
        await Tortoise.close_connections()


async def test_import_project_asset_from_url_registers_asset(monkeypatch):
    from app.services.asset_url_import import ExternalDocument

    await _start_db()
    try:
        ctx = await _project_fixture()
        _patch_endpoint(monkeypatch, ctx.project)
        await _install_upload_stubs(monkeypatch)
        user = SimpleNamespace(id=ctx.user.id)

        async def _fetch(url, **_kwargs):
            return ExternalDocument(
                content=b"remote-bytes",
                content_type="image/png",
                filename="remote.png",
                url=url,
                final_url=f"{url}/final",
            )

        monkeypatch.setattr(assets_endpoint, "fetch_external_url", _fetch)
        imported = await assets_endpoint.import_project_asset_from_url(
            request=None,
            project_id=ctx.project.id,
            payload=assets_endpoint.ProjectAssetImportUrl(
                url="https://example.com/remote.png"
            ),
            current_user=user,
        )
        assert imported["data"]["original_name"] == "remote.png"
        assert imported["data"]["folder_id"] is None
        asset = await Asset.get(id=imported["data"]["asset_id"])
        assert (
            asset.provenance["imported_from"] == "https://example.com/remote.png/final"
        )

        async def _reject(url, **_kwargs):
            raise BusinessError(
                code=ResponseCode.VALIDATION_ERROR,
                msg_key="invalid_file_type",
            )

        monkeypatch.setattr(assets_endpoint, "fetch_external_url", _reject)
        with pytest.raises(BusinessError):
            await assets_endpoint.import_project_asset_from_url(
                request=None,
                project_id=ctx.project.id,
                payload=assets_endpoint.ProjectAssetImportUrl(
                    url="https://example.com/bad.png"
                ),
                current_user=user,
            )
    finally:
        await Tortoise.close_connections()


async def test_purge_trashed_folder_deletes_whole_tree(monkeypatch):
    await _start_db()
    try:
        ctx = await _project_fixture()
        _patch_endpoint(monkeypatch, ctx.project)
        user = SimpleNamespace(id=ctx.user.id)
        parent = await _folder(ctx.project, "Purge", deleted_at=datetime.now(UTC))
        child = await _folder(
            ctx.project,
            "Purge child",
            parent_id=parent.id,
            deleted_at=datetime.now(UTC),
        )
        await _asset_link(
            ctx.project,
            name="purged.png",
            folder_id=child.id,
            deleted_at=datetime.now(UTC),
        )
        await ProjectDocument.create(
            project_id=ctx.project.id,
            folder_id=child.id,
            title="Purged doc",
            deleted_at=datetime.now(UTC),
        )
        delete_mock = AsyncMock(return_value=1)
        monkeypatch.setattr(assets_endpoint, "delete_assets_by_ids", delete_mock)

        result = await assets_endpoint.purge_trashed_folder(
            request=None,
            project_id=ctx.project.id,
            folder_id=parent.id,
            current_user=user,
        )
        assert result["data"] == {
            "folders_deleted": 2,
            "assets_deleted": 1,
            "documents_deleted": 1,
        }
        assert delete_mock.await_count == 1
        assert (
            await ProjectAssetFolder.filter(
                project_id=ctx.project.id, name__startswith="Purge"
            ).count()
            == 0
        )
        assert (
            await ProjectDocument.filter(
                project_id=ctx.project.id, title="Purged doc"
            ).count()
            == 0
        )

        with pytest.raises(BusinessError) as missing:
            await assets_endpoint.purge_trashed_folder(
                request=None,
                project_id=ctx.project.id,
                folder_id=uuid4(),
                current_user=user,
            )
        assert missing.value.code == ResponseCode.PROJECT_FOLDER_NOT_FOUND
    finally:
        await Tortoise.close_connections()


async def test_upload_asset_with_document_id_nests_under_document_in_tree(monkeypatch):
    await _start_db()
    try:
        ctx = await _project_fixture()
        _patch_endpoint(monkeypatch, ctx.project)
        await _install_upload_stubs(monkeypatch)
        user = SimpleNamespace(id=ctx.user.id)
        doc = await ProjectDocument.create(
            project_id=ctx.project.id,
            title="Owning doc",
        )

        with pytest.raises(BusinessError) as missing_doc:
            await assets_endpoint.upload_asset(
                request=None,
                project_id=ctx.project.id,
                file=_FakeUpload(b"img"),
                folder_id=None,
                document_id=uuid4(),
                current_user=user,
            )
        assert missing_doc.value.code == ResponseCode.NOT_FOUND

        uploaded = await assets_endpoint.upload_asset(
            request=None,
            project_id=ctx.project.id,
            file=_FakeUpload(b"doc-img", filename="inline.png"),
            folder_id=None,
            document_id=doc.id,
            current_user=user,
        )
        assert uploaded["data"]["source"] == "document"
        assert uploaded["data"]["source_document_id"] == doc.id

        tree = await assets_endpoint.get_file_tree(
            project_id=ctx.project.id,
            current_user=user,
        )
        assert tree["data"]["root"]["assets"] == []
        doc_entry = next(
            d for d in tree["data"]["root"]["documents"] if d["id"] == doc.id
        )
        assert doc_entry["asset_count"] == 1
        assert doc_entry["assets"][0]["id"] == uploaded["data"]["id"]

        # Moving an attached asset explicitly into a folder clears document ownership
        folder = await _folder(ctx.project, "Promoted")
        moved = await assets_endpoint.move_asset(
            request=None,
            project_id=ctx.project.id,
            asset_id=uploaded["data"]["id"],
            asset_in=assets_endpoint.ProjectAssetMove(folder_id=folder.id),
            current_user=user,
        )
        assert moved["data"]["folder_id"] == folder.id
        assert moved["data"]["source"] == "project"
        assert moved["data"]["source_document_id"] is None

        tree_after_move = await assets_endpoint.get_file_tree(
            project_id=ctx.project.id,
            current_user=user,
        )
        doc_after_move = next(
            d for d in tree_after_move["data"]["root"]["documents"] if d["id"] == doc.id
        )
        assert doc_after_move["asset_count"] == 0
        folder_node = next(
            f for f in tree_after_move["data"]["folders"] if f["id"] == folder.id
        )
        assert [a["id"] for a in folder_node["assets"]] == [uploaded["data"]["id"]]

        # Deleting by underlying asset_id (as stored by editor media blocks) succeeds
        deleted = await assets_endpoint.delete_asset(
            request=None,
            project_id=ctx.project.id,
            asset_id=uploaded["data"]["asset_id"],
            current_user=user,
        )
        assert deleted["data"]["asset_id"] == str(uploaded["data"]["asset_id"])
    finally:
        await Tortoise.close_connections()
