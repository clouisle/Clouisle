from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from tortoise import Tortoise

from app.api.v1.colsland.endpoints import assets
from app.api.v1.colsland import services
from app.models.asset import Asset, AssetSource, AssetStatus
from app.models.colsland import (
    Project,
    ProjectAsset,
    ProjectAssetFolder,
    ProjectDocument,
)
from app.models.user import Team, User


@pytest.mark.anyio
async def test_trashing_and_restoring_folders_and_assets():
    await Tortoise.init(db_url="sqlite://:memory:", modules={"models": ["app.models"]})
    try:
        await Tortoise.generate_schemas()
        user = await User.create(
            username="trash-user", email="trash@example.com", hashed_password="x"
        )
        team = await Team.create(name="Trash team")
        project = await Project.create(
            team_id=team.id, name="Trash project", created_by_id=user.id
        )
        folder = await ProjectAssetFolder.create(project_id=project.id, name="Design")
        child = await ProjectAssetFolder.create(
            project_id=project.id, name="Assets", parent_id=folder.id
        )
        await ProjectDocument.create(
            project_id=project.id, folder_id=folder.id, title="Nested doc"
        )
        nested_asset = await Asset.create(
            storage_key="projects/nested.pdf",
            original_filename="nested.pdf",
            display_filename="nested.pdf",
            content_type="application/pdf",
            size=1,
            checksum="n",
            source=AssetSource.UPLOAD,
            status=AssetStatus.AVAILABLE,
        )
        root_asset = await Asset.create(
            storage_key="projects/root.pdf",
            original_filename="root.pdf",
            display_filename="root.pdf",
            content_type="application/pdf",
            size=1,
            checksum="r",
            source=AssetSource.UPLOAD,
            status=AssetStatus.AVAILABLE,
        )
        await ProjectAsset.create(
            project_id=project.id,
            folder_id=folder.id,
            asset_id=nested_asset.id,
        )
        root_link = await ProjectAsset.create(
            project_id=project.id, asset_id=root_asset.id
        )

        current_user = SimpleNamespace(id=user.id, is_superuser=False)
        access = SimpleNamespace(
            project=project,
            effective_role="owner",
            team_role="member",
            project_role="owner",
        )
        with (
            patch.object(
                assets, "check_project_access", AsyncMock(return_value=access)
            ),
            patch.object(assets.AuditLogService, "log", AsyncMock()),
        ):
            await assets.delete_folder(
                request=None,
                project_id=project.id,
                folder_id=folder.id,
                recursive=True,
                current_user=current_user,
            )
            await assets.delete_asset(
                request=None,
                project_id=project.id,
                asset_id=root_link.id,
                current_user=current_user,
            )
            trash = await assets.list_trash(
                project_id=project.id, current_user=current_user
            )
            trashed = trash["data"]
            assert [item["name"] for item in trashed["folders"]] == ["Design"]
            assert trashed["folders"][0]["folder_count"] == 2
            assert [item["original_name"] for item in trashed["assets"]] == ["root.pdf"]
            assert trashed["documents"] == []

            await assets.restore_folder(
                request=None,
                project_id=project.id,
                folder_id=folder.id,
                current_user=current_user,
            )
            await assets.restore_asset(
                request=None,
                project_id=project.id,
                asset_id=root_link.id,
                current_user=current_user,
            )
            restored = await assets.list_trash(
                project_id=project.id, current_user=current_user
            )
            assert restored["data"] == {
                "folders": [],
                "assets": [],
                "documents": [],
            }
            assert await ProjectAssetFolder.filter(id=child.id).first() is not None

            # Trash is not exposed to ordinary project editors.
            outsider = await User.create(
                username="editor",
                email="editor@example.com",
                hashed_password="x",
            )
            with pytest.raises(assets.BusinessError) as denied:
                await assets.list_trash(
                    project_id=project.id,
                    current_user=SimpleNamespace(id=outsider.id, is_superuser=False),
                )
            assert denied.value.status_code == 403
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_permanent_asset_delete_removes_the_stored_file():
    await Tortoise.init(db_url="sqlite://:memory:", modules={"models": ["app.models"]})
    try:
        await Tortoise.generate_schemas()
        user = await User.create(
            username="purge-user", email="purge@example.com", hashed_password="x"
        )
        team = await Team.create(name="Purge team")
        project = await Project.create(
            team_id=team.id, name="Purge project", created_by_id=user.id
        )
        asset = await Asset.create(
            storage_key="projects/2026/11/purge.pdf",
            original_filename="purge.pdf",
            display_filename="purge.pdf",
            content_type="application/pdf",
            size=1,
            checksum="p",
            source=AssetSource.UPLOAD,
            status=AssetStatus.AVAILABLE,
        )
        link = await ProjectAsset.create(project_id=project.id, asset_id=asset.id)

        with patch.object(services, "delete_storage_keys", AsyncMock()) as delete_files:
            await services.delete_assets_by_ids([asset.id])

        delete_files.assert_awaited_once_with(["projects/2026/11/purge.pdf"])
        assert await ProjectAsset.filter(id=link.id).first() is None
    finally:
        await Tortoise.close_connections()
