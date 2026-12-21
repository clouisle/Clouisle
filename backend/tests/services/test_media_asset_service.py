import base64
import importlib
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import httpx2
import pytest

from app.llm.errors import InvalidRequestError, ProviderError
from app.llm.types import ImageContent, VideoContent
from app.models.asset import AssetScopeType
from app.services.media_asset_service import MediaAssetService


media_module = importlib.import_module("app.services.media_asset_service")


@pytest.mark.asyncio
async def test_normalize_none_and_format_boundaries() -> None:
    service = MediaAssetService()

    assert await service.normalize_image(None) is None
    assert await service.normalize_video(None) is None
    assert service._split_data_url("aW1hZ2U=") == (None, "aW1hZ2U=")
    assert service._get_image_mime_type(ImageContent(format="jpg")) == "image/jpeg"


@pytest.mark.asyncio
async def test_normalize_image_saves_inline_data_uri_with_detected_mime_type(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    save_upload = AsyncMock(return_value={"url": "/api/v1/upload/files/image.png"})
    monkeypatch.setattr(media_module, "save_generated_upload", save_upload)
    service = MediaAssetService()

    content = ImageContent(
        base64="data:image/jpeg;base64," + base64.b64encode(b"image").decode()
    )
    normalized = await service.normalize_image(content)

    assert normalized == ImageContent(url="/api/v1/upload/files/image.png")
    save_upload.assert_awaited_once_with(
        content=b"image",
        category="generated-images",
        content_type="image/jpeg",
        extension=".jpg",
    )


@pytest.mark.asyncio
async def test_normalize_video_saves_local_file_and_rejects_missing_file(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    save_upload = AsyncMock(return_value={"url": "/api/v1/upload/files/video.mov"})
    monkeypatch.setattr(media_module, "save_generated_upload", save_upload)
    media_file = tmp_path / "clip.mov"
    media_file.write_bytes(b"video")
    service = MediaAssetService()

    normalized = await service.normalize_video(VideoContent(file_path=str(media_file)))

    assert normalized == VideoContent(url="/api/v1/upload/files/video.mov")
    save_upload.assert_awaited_once_with(
        content=b"video",
        category="generated-videos",
        content_type="video/quicktime",
        filename="clip.mov",
    )
    with pytest.raises(InvalidRequestError, match="Media file not found"):
        await service.normalize_video(
            VideoContent(file_path=str(tmp_path / "missing.mp4"))
        )


@pytest.mark.asyncio
async def test_normalize_remote_media_mirrors_http_only_and_maps_download_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    save_upload = AsyncMock(return_value={"url": "/api/v1/upload/files/image.webp"})
    monkeypatch.setattr(media_module, "save_generated_upload", save_upload)
    response = SimpleNamespace(
        headers={"content-type": "image/webp; charset=utf-8"},
        content=b"remote-image",
        raise_for_status=lambda: None,
    )

    class Client:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        async def get(self, _url):
            return response

    monkeypatch.setattr(media_module.httpx2, "AsyncClient", lambda **_kwargs: Client())
    service = MediaAssetService()

    mirrored = await service.normalize_image(
        ImageContent(url="https://cdn.example.test/images/photo.webp")
    )
    retained = await service.normalize_image(
        ImageContent(url="/api/v1/upload/files/kept.png")
    )

    assert mirrored == ImageContent(url="/api/v1/upload/files/image.webp")
    assert retained == ImageContent(url="/api/v1/upload/files/kept.png")
    save_upload.assert_awaited_once_with(
        content=b"remote-image",
        category="generated-images",
        content_type="image/webp",
        filename="photo.webp",
    )

    class FailingClient(Client):
        async def get(self, _url):
            raise httpx2.ConnectError("offline")

    monkeypatch.setattr(
        media_module.httpx2, "AsyncClient", lambda **_kwargs: FailingClient()
    )
    with pytest.raises(ProviderError, match="Failed to download generated media"):
        await service.normalize_image(
            ImageContent(url="https://cdn.example.test/image.png")
        )


@pytest.mark.asyncio
async def test_normalize_image_registers_generated_asset_and_scoped_ref(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    conversation_id = uuid4()
    team_id = uuid4()
    user_id = uuid4()
    save_upload = AsyncMock(
        return_value={
            "url": "/api/v1/upload/files/generated-images/2026/08/image.png",
            "storage_key": "generated-images/2026/08/image.png",
            "filename": "image.png",
        }
    )
    asset = SimpleNamespace(id=uuid4())
    binding = SimpleNamespace(ref="a1b2")
    asset_service = SimpleNamespace(
        register_bytes=AsyncMock(return_value=asset),
        get_or_create_ref=AsyncMock(return_value=binding),
    )
    monkeypatch.setattr(media_module, "save_generated_upload", save_upload)
    monkeypatch.setattr("app.services.asset.asset_service", asset_service)

    normalized = await MediaAssetService().normalize_image(
        ImageContent(base64=base64.b64encode(b"image").decode()),
        team_id=team_id,
        created_by_id=user_id,
        conversation_id=conversation_id,
    )

    assert normalized is not None
    assert normalized.asset_ref == "a1b2"
    asset_service.register_bytes.assert_awaited_once()
    register_kwargs = asset_service.register_bytes.await_args.kwargs
    assert register_kwargs["content"] == b"image"
    assert register_kwargs["team_id"] == team_id
    assert register_kwargs["created_by_id"] == user_id
    asset_service.get_or_create_ref.assert_awaited_once()


@pytest.mark.asyncio
async def test_normalize_video_registers_workflow_scoped_asset(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workflow_run_id = uuid4()
    conversation_id = uuid4()
    save_upload = AsyncMock(
        return_value={
            "url": "/api/v1/upload/files/generated-videos/2026/09/video.mp4",
            "storage_key": "generated-videos/2026/09/video.mp4",
            "filename": "video.mp4",
        }
    )
    asset = SimpleNamespace(id=uuid4())
    asset_service = SimpleNamespace(
        register_bytes=AsyncMock(return_value=asset),
        get_or_create_ref=AsyncMock(return_value=SimpleNamespace(ref="b2c3")),
    )
    monkeypatch.setattr(media_module, "save_generated_upload", save_upload)
    monkeypatch.setattr("app.services.asset.asset_service", asset_service)

    normalized = await MediaAssetService().normalize_video(
        VideoContent(base64=base64.b64encode(b"video").decode(), format="mp4"),
        conversation_id=conversation_id,
        workflow_run_id=workflow_run_id,
    )

    assert normalized is not None
    assert normalized.asset_ref == "b2c3"
    asset_service.get_or_create_ref.assert_awaited_once_with(
        scope_type=AssetScopeType.WORKFLOW_RUN,
        scope_id=workflow_run_id,
        asset=asset,
    )


@pytest.mark.asyncio
async def test_generated_image_asset_ref_can_be_materialized_in_sandbox(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.api.v1.endpoints.chat_tools import _execute_asset_tool

    asset_id = uuid4()
    team_id = uuid4()
    user_id = uuid4()
    conversation_id = uuid4()
    asset = SimpleNamespace(
        id=asset_id,
        size=5,
        checksum="a" * 64,
        content_type="image/png",
        display_filename="generated.png",
        original_filename="generated.png",
    )
    asset_service = SimpleNamespace(
        register_bytes=AsyncMock(return_value=asset),
        get_or_create_ref=AsyncMock(return_value=SimpleNamespace(ref="a1b2")),
        resolve_ref=AsyncMock(return_value=asset),
    )
    save_upload = AsyncMock(
        return_value={
            "url": "/api/v1/upload/files/generated-images/2026/09/generated.png",
            "storage_key": "generated-images/2026/09/generated.png",
            "filename": "generated.png",
        }
    )
    monkeypatch.setattr(media_module, "save_generated_upload", save_upload)
    monkeypatch.setattr("app.services.asset.asset_service", asset_service)

    generated = await MediaAssetService().normalize_image(
        ImageContent(base64=base64.b64encode(b"image").decode(), format="png"),
        team_id=team_id,
        created_by_id=user_id,
        conversation_id=conversation_id,
    )
    assert generated is not None
    assert generated.asset_ref == "a1b2"

    submit = AsyncMock(return_value=SimpleNamespace(success=True, error=None))
    from app.services.asset import AssetScopeType

    resolve_authorized = AsyncMock(return_value=asset)
    monkeypatch.setattr(
        "app.services.asset_access.resolve_authorized_asset_ref", resolve_authorized
    )
    monkeypatch.setattr(
        "app.services.sandbox.gateway.sandbox_gateway.submit_and_wait", submit
    )
    result = await _execute_asset_tool(
        "materialize_asset",
        {"ref": generated.asset_ref, "path": "inputs/generated.png"},
        agent=SimpleNamespace(id=uuid4(), team_id=team_id),
        user=SimpleNamespace(id=user_id),
        conversation_id=conversation_id,
        session_id="session-1",
    )

    assert json.loads(result) == {
        "ref": "a1b2",
        "path": "/workspace/inputs/generated.png",
        "filename": "generated.png",
        "size": 5,
    }
    resolve_authorized.assert_awaited_once_with(
        "a1b2",
        scope_type=AssetScopeType.CONVERSATION,
        scope_id=conversation_id,
        user=SimpleNamespace(id=user_id),
        expected_team_id=team_id,
    )
    job = submit.await_args.args[0]
    assert job.input_files[0].asset_id == asset_id
    assert job.input_files[0].expected_checksum == "a" * 64
    assert job.input_files[0].expected_size == 5
    assert job.input_files[0].asset_ref == "a1b2"
    assert job.input_files[0].scope_type == AssetScopeType.CONVERSATION.value
    assert job.input_files[0].scope_id == conversation_id
