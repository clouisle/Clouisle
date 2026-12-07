from types import SimpleNamespace
from uuid import uuid4

import pytest
from tortoise import Tortoise

from app.api.v1.colsland.endpoints import assets as assets_endpoint
from app.api.v1.colsland.endpoints import documents as documents_endpoint
from app.models.asset import Asset, AssetSource, AssetStatus
from app.models.colsland import (
    Project,
    ProjectAsset,
    ProjectDocument,
    ProjectDocumentMedia,
)
from app.models.user import Team
from app.schemas.response import BusinessError, ResponseCode
from app.services.asset_url_import import ExternalDocument
from app.services.media_signing import (
    sign_media_url,
    storage_key_from_media_url,
    verify_media_signature,
)


async def _setup():
    await Tortoise.init(db_url="sqlite://:memory:", modules={"models": ["app.models"]})
    await Tortoise.generate_schemas()
    team = await Team.create(id=uuid4(), name=f"media_{uuid4().hex[:8]}")
    project = await Project.create(team_id=team.id, name="Launch")
    document = await ProjectDocument.create(project_id=project.id, title="Draft")
    return project, document


async def _asset(project: Project, storage_key: str) -> Asset:
    asset = await Asset.create(
        id=uuid4(),
        storage_key=storage_key,
        original_filename="image.png",
        display_filename="image.png",
        content_type="image/png",
        size=4,
        checksum="x",
        source=AssetSource.UPLOAD,
        status=AssetStatus.AVAILABLE,
        team_id=project.team_id,
    )
    await ProjectAsset.create(id=uuid4(), project_id=project.id, asset_id=asset.id)
    return asset


def test_media_signature_roundtrip_rejects_tampering():
    url, expires_at = sign_media_url("projects/2026/11/a.png", ttl_seconds=60)
    assert f"exp={expires_at}" in url
    assert verify_media_signature(
        "projects/2026/11/a.png", expires_at, url.split("sig=")[1]
    )
    assert not verify_media_signature(
        "projects/2026/11/b.png", expires_at, url.split("sig=")[1]
    )
    assert not verify_media_signature(
        "projects/2026/11/a.png", expires_at - 10_000, url.split("sig=")[1]
    )


def test_storage_key_is_extracted_only_for_internal_media_urls():
    assert (
        storage_key_from_media_url(
            "/api/v1/upload/files/projects/2026/11/a.png?exp=1&sig=2"
        )
        == "projects/2026/11/a.png"
    )
    assert (
        storage_key_from_media_url(
            "https://host/api/v1/upload/files/projects/2026/11/a.png"
        )
        == "projects/2026/11/a.png"
    )
    assert storage_key_from_media_url("https://example.com/a.png") is None
    assert storage_key_from_media_url("/api/v1/upload/files/../../etc/passwd") is None


@pytest.mark.anyio
async def test_media_url_endpoint_signs_linked_assets(monkeypatch):
    project, _document = await _setup()
    try:
        asset = await _asset(project, "projects/2026/11/a.png")

        async def _allow(*_args, **_kwargs):
            return SimpleNamespace(project=project, effective_role="editor")

        monkeypatch.setattr(assets_endpoint, "check_project_access", _allow)
        result = await assets_endpoint.project_asset_media_url(
            project_id=project.id,
            asset_id=asset.id,
            current_user=SimpleNamespace(id=uuid4()),
        )
        assert result["data"]["url"].startswith("/api/v1/upload/files/")
        assert "sig=" in result["data"]["url"]

        # Older blocks stored the project-asset link id; it must still work.
        link = await ProjectAsset.filter(asset_id=asset.id).first()
        by_link = await assets_endpoint.project_asset_media_url(
            project_id=project.id,
            asset_id=link.id,
            current_user=SimpleNamespace(id=uuid4()),
        )
        assert "sig=" in by_link["data"]["url"]

        with pytest.raises(BusinessError) as error:
            await assets_endpoint.project_asset_media_url(
                project_id=project.id,
                asset_id=uuid4(),
                current_user=SimpleNamespace(id=uuid4()),
            )
        assert error.value.code == ResponseCode.PROJECT_ASSET_NOT_FOUND
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_usage_endpoint_accepts_link_or_asset_id(monkeypatch):
    project, document = await _setup()
    try:
        asset = await _asset(project, "projects/2026/11/a.png")
        link = await ProjectAsset.filter(asset_id=asset.id).first()
        await ProjectDocumentMedia.create(
            id=uuid4(),
            document_id=document.id,
            project_id=project.id,
            asset_id=asset.id,
        )

        async def _allow(*_args, **_kwargs):
            return SimpleNamespace(project=project, effective_role="viewer")

        monkeypatch.setattr(assets_endpoint, "check_project_access", _allow)
        by_asset = await assets_endpoint.project_asset_usage(
            project_id=project.id,
            asset_id=asset.id,
            current_user=SimpleNamespace(id=uuid4()),
        )
        by_link = await assets_endpoint.project_asset_usage(
            project_id=project.id,
            asset_id=link.id,
            current_user=SimpleNamespace(id=uuid4()),
        )
        assert by_asset["data"]["document_count"] == 1
        assert by_link["data"]["document_count"] == 1
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_document_media_sync_tracks_asset_ids_and_urls():
    project, document = await _setup()
    try:
        asset = await _asset(project, "projects/2026/11/a.png")
        content = [
            {
                "type": "image",
                "props": {
                    "assetId": str(asset.id),
                    "url": "/api/v1/upload/files/projects/2026/11/a.png",
                },
            },
            {
                "type": "toggleListItem",
                "children": [
                    {
                        "type": "file",
                        "props": {"url": "/api/v1/upload/files/projects/2026/11/a.png"},
                    }
                ],
            },
            {
                "type": "mediaRow",
                "props": {
                    "items": (
                        '[{"url": "/api/v1/upload/files/projects/2026/11/a.png",'
                        ' "assetId": "' + str(asset.id) + '"}]'
                    )
                },
            },
        ]
        await documents_endpoint._sync_document_media(document, content)
        rows = await ProjectDocumentMedia.filter(document_id=document.id)
        assert [row.asset_id for row in rows] == [asset.id]

        await documents_endpoint._sync_document_media(document, [])
        assert await ProjectDocumentMedia.filter(document_id=document.id).count() == 0
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_import_url_endpoint_validates_and_persists(monkeypatch):
    project, _document = await _setup()
    try:
        asset = await _asset(project, "projects/2026/11/a.png")
        link = (
            await ProjectAsset.filter(asset_id=asset.id)
            .prefetch_related("asset", "added_by")
            .first()
        )

        async def _allow(*_args, **_kwargs):
            return SimpleNamespace(project=project, effective_role="editor")

        async def _fetch(*_args, **_kwargs):
            return ExternalDocument(
                content=b"png",
                content_type="image/png",
                filename="a.png",
                url="https://example.com/a.png",
                final_url="https://example.com/a.png",
            )

        async def _create(**_kwargs):
            return link

        monkeypatch.setattr(assets_endpoint, "check_project_access", _allow)
        monkeypatch.setattr(assets_endpoint, "fetch_external_url", _fetch)
        monkeypatch.setattr(assets_endpoint, "_create_project_asset", _create)
        monkeypatch.setattr(assets_endpoint.AuditLogService, "log", _noop_async)

        result = await assets_endpoint.import_project_asset_from_url(
            request=None,
            project_id=project.id,
            payload=assets_endpoint.ProjectAssetImportUrl(
                url="https://example.com/a.png"
            ),
            current_user=SimpleNamespace(id=uuid4()),
        )
        assert result["data"]["id"] == link.id
    finally:
        await Tortoise.close_connections()


async def _noop_async(*_args, **_kwargs):
    return None
