"""Durable pending-video completion for document agent runs."""

from __future__ import annotations

import contextlib
import hashlib
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import pytest
from tortoise import Tortoise

from app.core.i18n import t
from app.core.timezone import now_utc
from app.llm.types import TaskStatus, VideoContent, VideoGenerationResponse
from app.models.agent import Agent, Conversation
from app.models.agent_run import AgentRun, AgentRunMode, AgentRunStatus
from app.models.asset import Asset, AssetScopeRef, AssetScopeType
from app.models.colsland import (
    Project,
    ProjectAsset,
    ProjectDocument,
    ProjectDocumentAgentArtifact,
    ProjectDocumentAgentPendingVideo,
    ProjectDocumentAgentTask,
)
from app.models.model import Model, ModelType
from app.models.user import Team, User
from app.services import document_agent_outputs, document_pending_videos
from app.services.document_pending_videos import (
    FAILED_VIDEO_STATUS,
    PENDING_VIDEO_STATUS,
    _deterministic_storage_key,
    claim_pending_video,
    persist_pending_video,
    recover_pending_videos,
)
from app.services.tool_context import run_identity_scope
from app.services.upload_storage import LocalUploadStorage


@contextlib.asynccontextmanager
async def _database():
    await Tortoise.init(db_url="sqlite://:memory:", modules={"models": ["app.models"]})
    await Tortoise.generate_schemas()
    try:
        yield
    finally:
        await Tortoise.close_connections()


@contextlib.asynccontextmanager
async def _storage(monkeypatch: pytest.MonkeyPatch, root):
    storage = LocalUploadStorage(root)

    async def _get_storage(_root):
        return storage

    monkeypatch.setattr(
        document_pending_videos, "get_upload_storage_backend", _get_storage
    )
    monkeypatch.setattr(
        document_agent_outputs, "get_upload_storage_backend", _get_storage
    )
    yield storage


async def _world(
    *,
    run_status: AgentRunStatus = AgentRunStatus.COMPLETED,
    initiator_superuser: bool = True,
):
    team = await Team.create(name=f"t-{uuid4().hex[:8]}")
    user = await User.create(
        username=f"u_{uuid4().hex[:8]}",
        email=f"u_{uuid4().hex[:8]}@example.com",
        hashed_password="x",
        is_active=True,
        is_superuser=initiator_superuser,
    )
    project = await Project.create(team_id=team.id, name="P", created_by_id=user.id)
    document = await ProjectDocument.create(
        project_id=project.id,
        title="Doc",
        content=[],
        created_by_id=user.id,
    )
    agent = await Agent.create(
        team_id=team.id,
        name="Writer",
        status="published",
        visibility="team",
        created_by=user,
    )
    conversation = await Conversation.create(agent=agent, user=user)
    run = await AgentRun.create(
        agent_id=agent.id,
        conversation_id=conversation.id,
        user_id=user.id,
        mode=AgentRunMode.SEND,
        status=run_status,
    )
    task = await ProjectDocumentAgentTask.create(
        document_id=document.id,
        project_id=project.id,
        team_id=team.id,
        operation_id=uuid4(),
        mention_id=uuid4(),
        block_id="result-1",
        agent_id=agent.id,
        initiator_id=user.id,
        conversation_id=conversation.id,
        run_id=run.id,
        instruction="Make a video",
        state="submitted",
        snapshot_title="Doc",
        snapshot_hash="h",
        snapshot_blocks=[],
    )
    model = await Model.create(
        id=uuid4(),
        name="Video Model",
        provider="openai",
        model_id="provider-video-v1",
        model_type=ModelType.TEXT_TO_VIDEO.value,
        is_enabled=True,
        is_default=True,
    )
    return SimpleNamespace(
        team=team,
        user=user,
        project=project,
        document=document,
        agent=agent,
        conversation=conversation,
        run=run,
        task=task,
        model=model,
    )


async def _pending(world, *, provider_task_id: str = "provider-task-1"):
    return await persist_pending_video(
        task=world.task,
        run_id=world.run.id,
        provider_task_id=provider_task_id,
        model_id=world.model.id,
        response_model="provider-video-v1",
        conversation_id=world.conversation.id,
    )


def _completed_response(task_id: str = "provider-task-1", video=None):
    return VideoGenerationResponse(
        task_id=task_id,
        status=TaskStatus.COMPLETED,
        video=(
            video
            or VideoContent(url="https://provider.example/video.mp4", format="mp4")
        ),
        model="provider-video-v1",
    )


@pytest.mark.anyio
async def test_generate_video_persists_then_recovery_projects_artifact(
    tmp_path, monkeypatch: pytest.MonkeyPatch
):
    async with _database(), _storage(monkeypatch, tmp_path) as storage:
        world = await _world()
        from app.api.v1.colsland.endpoints.documents import _task_out
        from app.llm.tools.builtin import media

        pending = VideoGenerationResponse(
            task_id="provider-task-1",
            status=TaskStatus.PENDING,
            model="provider-video-v1",
        )
        status_call = AsyncMock()
        agent = SimpleNamespace(
            team_id=world.team.id,
            enable_video_generation=True,
            video_generation_config={
                "default_model_ref": str(world.model.id),
                "poll_interval_ms": 0,
                "poll_timeout_s": 1,
            },
        )

        with (
            run_identity_scope(world.run.id),
            patch(
                "app.llm.tools.builtin.media.model_manager.resolve_video_model_id",
                AsyncMock(return_value=str(world.model.id)),
            ),
            patch(
                "app.llm.tools.builtin.media.model_manager.generate_video",
                AsyncMock(return_value=pending),
            ) as generate_call,
            patch(
                "app.llm.tools.builtin.media.model_manager.get_video_status",
                status_call,
            ),
            patch(
                "app.llm.tools.builtin.media.media_asset_service.normalize_video",
                AsyncMock(return_value=None),
            ),
        ):
            result = await media.generate_video(
                prompt="A wave",
                agent=agent,
                user=world.user,
                conversation_id=str(world.conversation.id),
            )

        # The pinned model UUID is used for the initial request, and inline
        # polling is skipped because the durable row owns the task.
        assert generate_call.await_args.kwargs["model_id"] == str(world.model.id)
        assert status_call.await_count == 0
        assert result.display_result["requires_polling"] is True

        row = await ProjectDocumentAgentPendingVideo.get(task_id=world.task.id)
        assert row.run_id == world.run.id
        assert row.document_id == world.document.id
        assert row.project_id == world.project.id
        assert row.conversation_id == world.conversation.id
        assert row.model_id == world.model.id
        assert row.provider_task_id == "provider-task-1"
        assert row.status == PENDING_VIDEO_STATUS

        projected = await _task_out(
            task=world.task,
            run=world.run,
            current_user=world.user,
            effective_role="owner",
        )
        assert projected["result"]["pending_videos"] == [
            {"id": str(row.id), "status": "pending", "error": None}
        ]

        with (
            patch(
                "app.services.document_pending_videos.model_manager.get_video_status",
                AsyncMock(return_value=_completed_response()),
            ),
            patch(
                "app.services.document_pending_videos._download_remote_video",
                AsyncMock(return_value=(b"video-bytes", "video/mp4")),
            ),
        ):
            counts = await recover_pending_videos(now=now_utc())

        assert counts["promoted"] == 1
        assert not await ProjectDocumentAgentPendingVideo.filter(id=row.id).exists()
        artifact = await ProjectDocumentAgentArtifact.get(task_id=world.task.id)
        assert await ProjectAsset.filter(
            project_id=world.project.id, asset_id=artifact.asset_id
        ).exists()
        assert await AssetScopeRef.filter(
            scope_type=AssetScopeType.CONVERSATION,
            scope_id=world.conversation.id,
            asset_id=artifact.origin_asset_id,
        ).exists()
        origin = await Asset.get(id=artifact.origin_asset_id)
        assert origin.provenance["run_id"] == str(world.run.id)
        assert await storage.exists(_deterministic_storage_key(row))

        after = await _task_out(
            task=world.task,
            run=world.run,
            current_user=world.user,
            effective_role="owner",
        )
        assert after["result"]["pending_videos"] == []
        assert after["result"]["artifacts"]


@pytest.mark.anyio
async def test_recovery_hides_provider_error_and_projects_failed_item(
    tmp_path, monkeypatch: pytest.MonkeyPatch
):
    async with _database(), _storage(monkeypatch, tmp_path):
        world = await _world()
        row = await _pending(world)
        from app.api.v1.colsland.endpoints.documents import _task_out

        failed = VideoGenerationResponse(
            task_id="provider-task-1",
            status=TaskStatus.FAILED,
            error="secret provider endpoint https://internal.example",
            model="provider-video-v1",
        )
        with patch(
            "app.services.document_pending_videos.model_manager.get_video_status",
            AsyncMock(return_value=failed),
        ):
            await recover_pending_videos(now=now_utc())

        await row.refresh_from_db()
        assert row.status == FAILED_VIDEO_STATUS
        assert row.error == t("video_generation_failed_safe")
        assert "secret" not in (row.error or "")

        projected = await _task_out(
            task=world.task,
            run=world.run,
            current_user=world.user,
            effective_role="owner",
        )
        assert projected["result"]["pending_videos"] == [
            {
                "id": str(row.id),
                "status": "failed",
                "error": t("video_generation_failed_safe"),
            }
        ]


@pytest.mark.anyio
async def test_terminal_noncompleted_run_cancels_without_project_copy(
    tmp_path, monkeypatch: pytest.MonkeyPatch
):
    async with _database(), _storage(monkeypatch, tmp_path):
        world = await _world(run_status=AgentRunStatus.INTERRUPTED)
        row = await _pending(world)
        status_call = AsyncMock()
        with patch(
            "app.services.document_pending_videos.model_manager.get_video_status",
            status_call,
        ):
            counts = await recover_pending_videos(now=now_utc())

        assert counts["cancelled"] == 1
        assert not await ProjectDocumentAgentPendingVideo.filter(id=row.id).exists()
        assert not await ProjectDocumentAgentArtifact.filter(
            task_id=world.task.id
        ).exists()
        assert not await ProjectAsset.filter(project_id=world.project.id).exists()
        status_call.assert_not_awaited()


@pytest.mark.anyio
async def test_revoked_project_access_fails_before_provider_poll(
    tmp_path, monkeypatch: pytest.MonkeyPatch
):
    async with _database(), _storage(monkeypatch, tmp_path):
        world = await _world(initiator_superuser=False)
        row = await _pending(world)
        status_call = AsyncMock()
        with patch(
            "app.services.document_pending_videos.model_manager.get_video_status",
            status_call,
        ):
            await recover_pending_videos(now=now_utc())

        await row.refresh_from_db()
        assert row.status == FAILED_VIDEO_STATUS
        assert row.error == t("video_generation_output_unavailable")
        status_call.assert_not_awaited()
        assert not await ProjectDocumentAgentArtifact.filter(
            task_id=world.task.id
        ).exists()


@pytest.mark.anyio
async def test_lease_claim_is_cas_and_reclaims_after_expiry(
    tmp_path, monkeypatch: pytest.MonkeyPatch
):
    async with _database(), _storage(monkeypatch, tmp_path):
        world = await _world()
        row = await _pending(world)
        start = now_utc()

        first = await claim_pending_video(row.id, now=start)
        second = await claim_pending_video(row.id, now=start)
        assert first is not None
        assert second is None

        reclaimed = await claim_pending_video(
            row.id, now=start + timedelta(seconds=601)
        )
        assert reclaimed is not None
        assert reclaimed != first

        # The stale token can no longer finalize the row.
        assert (
            await document_pending_videos._fail_claimed(row, first, message="stale")
            is False
        )
        await row.refresh_from_db()
        assert row.status == PENDING_VIDEO_STATUS


@pytest.mark.anyio
async def test_slow_pending_rows_do_not_starve_batches(
    tmp_path, monkeypatch: pytest.MonkeyPatch
):
    async with _database(), _storage(monkeypatch, tmp_path):
        world = await _world()
        rows = [
            await _pending(world, provider_task_id=f"provider-task-{index}")
            for index in range(3)
        ]
        start = now_utc() + timedelta(seconds=1)
        pending = VideoGenerationResponse(
            task_id="provider-task-0",
            status=TaskStatus.PENDING,
            model="provider-video-v1",
        )
        with patch(
            "app.services.document_pending_videos.model_manager.get_video_status",
            AsyncMock(return_value=pending),
        ):
            first = await recover_pending_videos(batch_size=2, now=start)
            second = await recover_pending_videos(
                batch_size=2, now=start + timedelta(seconds=1)
            )

        assert first["scanned"] == 2
        assert second["scanned"] == 1
        # The first two are scheduled into the future; the third is due.
        for row in rows[:2]:
            await row.refresh_from_db()
            assert row.next_poll_at is not None


@pytest.mark.anyio
async def test_untrusted_local_path_fails_closed(
    tmp_path, monkeypatch: pytest.MonkeyPatch
):
    async with _database(), _storage(monkeypatch, tmp_path):
        world = await _world()
        row = await _pending(world)
        completed = _completed_response(
            video=VideoContent(file_path="/etc/passwd", format="mp4")
        )
        with (
            patch(
                "app.services.document_pending_videos.model_manager.get_video_status",
                AsyncMock(return_value=completed),
            ),
            patch(
                "app.services.document_pending_videos._download_remote_video",
                AsyncMock(return_value=(b"unexpected", "video/mp4")),
            ) as download,
        ):
            await recover_pending_videos(now=now_utc())

        download.assert_not_awaited()
        await row.refresh_from_db()
        assert row.status == FAILED_VIDEO_STATUS
        assert row.error == t("video_generation_output_unavailable")
        assert not await ProjectDocumentAgentArtifact.filter(
            task_id=world.task.id
        ).exists()


@pytest.mark.anyio
async def test_repeated_completion_without_video_reuses_saved_bytes(
    tmp_path, monkeypatch: pytest.MonkeyPatch
):
    async with _database(), _storage(monkeypatch, tmp_path) as storage:
        world = await _world()
        row = await _pending(world)
        content = b"already-downloaded-video"
        storage_key = _deterministic_storage_key(row)
        await storage.save(storage_key, content, content_type="video/mp4")

        completed_without_video = VideoGenerationResponse(
            task_id="provider-task-1",
            status=TaskStatus.COMPLETED,
            video=None,
            model="provider-video-v1",
        )
        with (
            patch(
                "app.services.document_pending_videos.model_manager.get_video_status",
                AsyncMock(return_value=completed_without_video),
            ),
            patch(
                "app.services.document_pending_videos._download_remote_video",
                AsyncMock(),
            ) as download,
        ):
            counts = await recover_pending_videos(now=now_utc())

        assert counts["promoted"] == 1
        download.assert_not_awaited()
        artifact = await ProjectDocumentAgentArtifact.get(task_id=world.task.id)
        origin = await Asset.get(id=artifact.origin_asset_id)
        assert origin.size == len(content)
        assert origin.checksum == hashlib.sha256(content).hexdigest()


@pytest.mark.anyio
async def test_base64_completed_video_is_promoted(
    tmp_path, monkeypatch: pytest.MonkeyPatch
):
    async with _database(), _storage(monkeypatch, tmp_path):
        world = await _world()
        await _pending(world)
        completed = _completed_response(
            video=VideoContent(
                base64="data:video/mp4;base64,dmlkZW8tYnl0ZXM=",
                format="mp4",
            )
        )
        with patch(
            "app.services.document_pending_videos.model_manager.get_video_status",
            AsyncMock(return_value=completed),
        ):
            counts = await recover_pending_videos(now=now_utc())

        assert counts["promoted"] == 1
        assert await ProjectDocumentAgentArtifact.filter(task_id=world.task.id).exists()


def test_celery_registers_pending_video_recovery():
    from app.core.celery import celery_app

    assert "app.tasks.document_videos" in celery_app.conf.include
    entry = celery_app.conf.beat_schedule["recover-pending-document-videos"]
    assert entry["task"] == "tasks.recover_pending_document_videos"
    assert entry["options"] == {"queue": "default"}
    assert celery_app.conf.task_routes["tasks.recover_pending_document_videos"] == {
        "queue": "default"
    }
