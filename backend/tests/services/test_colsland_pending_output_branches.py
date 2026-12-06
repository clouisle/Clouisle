"""Branch matrices for document pending videos and agent output promotion.

Deterministic behavior tests only: every case builds its own in-memory SQLite
world and asserts the observable branch outcome (return value, persisted state,
or raised error).
"""

from __future__ import annotations

import base64
import contextlib
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest
from tortoise import Tortoise
from tortoise.exceptions import IntegrityError

from app.core.timezone import now_utc
from app.llm.errors import TaskNotFoundError
from app.llm.types import TaskStatus, VideoContent, VideoGenerationResponse
from app.models.agent import Agent, Conversation
from app.models.agent_run import AgentRun, AgentRunMode, AgentRunStatus
from app.models.asset import Asset, AssetSource, AssetStatus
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
from app.services.document_agent_outputs import (
    DocumentOutputPromotionError,
    _ensure_project_copy,
    _expired,
    _project_copy_key,
    is_document_task_run,
    promote_document_run_asset,
    task_output_artifacts,
)
from app.services.document_pending_videos import (
    FAILED_VIDEO_STATUS,
    PENDING_VIDEO_STATUS,
    UPLOAD_FILE_PREFIX,
    _completion_access,
    _content_type_for,
    _deterministic_storage_key,
    _materialize_video,
    _origin_asset_for,
    _process_pending_video,
    _promote_completed_video,
    _cleanup_hidden_failures,
    claim_pending_video,
    document_task_for_run,
    persist_pending_video,
    recover_pending_videos,
    task_pending_videos,
)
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
async def _storage(monkeypatch: pytest.MonkeyPatch, root: Path):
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


async def _origin_asset(
    world,
    *,
    storage_key: str = "generated-images/2026/11/cat.png",
    run_id=None,
    conversation_id=None,
    job_id: str | None = None,
) -> Asset:
    content = b"generated-image-bytes"
    return await Asset.create(
        storage_key=storage_key,
        original_filename="cat.png",
        display_filename="cat.png",
        content_type="image/png",
        size=len(content),
        checksum="c" * 64,
        source=AssetSource.GENERATED_MEDIA,
        status=AssetStatus.AVAILABLE,
        team_id=world.team.id,
        created_by_id=world.user.id,
        provenance={
            "run_id": str(run_id or world.run.id),
            "conversation_id": str(
                conversation_id
                if conversation_id is not None
                else world.conversation.id
            ),
            **({"job_id": job_id} if job_id else {}),
        },
    )


async def _pending(world, *, provider_task_id: str | None = None):
    return await persist_pending_video(
        task=world.task,
        run_id=world.run.id,
        provider_task_id=provider_task_id or f"provider-task-{uuid4().hex[:8]}",
        model_id=world.model.id,
        response_model="provider-video-v1",
        conversation_id=world.conversation.id,
    )


def _counters() -> dict[str, int]:
    return {
        "scanned": 0,
        "promoted": 0,
        "failed": 0,
        "cancelled": 0,
        "pending": 0,
        "errors": 0,
        "skipped": 0,
        "cleaned": 0,
    }


async def _failed_row(world, *, task_id=None, run_id=None):
    return await ProjectDocumentAgentPendingVideo.create(
        task_id=task_id or world.task.id,
        run_id=run_id or world.run.id,
        document_id=world.document.id,
        project_id=world.project.id,
        team_id=world.team.id,
        conversation_id=world.conversation.id,
        provider_task_id=f"provider-{uuid4().hex[:8]}",
        model_id=world.model.id,
        model_provider="openai",
        file_extension=".mp4",
        status=FAILED_VIDEO_STATUS,
        deadline_at=now_utc() + timedelta(hours=1),
        next_poll_at=now_utc(),
    )


class _FirstQuery:
    def __init__(self, value):
        self.value = value

    def order_by(self, *_args):
        return self

    async def first(self):
        return self.value


class _RowsQuery:
    def __init__(self, rows):
        self.rows = rows

    def prefetch_related(self, *_args):
        return self

    async def order_by(self, *_args):
        return self.rows


# ---------------------------------------------------------------------------
# document_agent_outputs
# ---------------------------------------------------------------------------


def test_expired_and_copy_key_branches():
    now = datetime.now(UTC)
    assert _expired(SimpleNamespace(expires_at=None)) is False
    assert _expired(SimpleNamespace(expires_at=now - timedelta(seconds=1))) is True
    naive_past = (now - timedelta(seconds=1)).replace(tzinfo=None)
    assert _expired(SimpleNamespace(expires_at=naive_past)) is True
    assert _expired(SimpleNamespace(expires_at=now + timedelta(seconds=1))) is False

    task = SimpleNamespace(id=uuid4())
    no_suffix = SimpleNamespace(id=uuid4(), storage_key="objects/plainfile")
    too_long = SimpleNamespace(
        id=uuid4(), storage_key="objects/file.verylongsuffixname"
    )
    non_alnum = SimpleNamespace(id=uuid4(), storage_key="objects/file.bad-suffix")
    valid = SimpleNamespace(id=uuid4(), storage_key="objects/file.PNG")

    assert _project_copy_key(no_suffix, task).endswith(str(no_suffix.id))
    assert _project_copy_key(too_long, task).endswith(str(too_long.id))
    assert _project_copy_key(non_alnum, task).endswith(str(non_alnum.id))
    assert _project_copy_key(valid, task).endswith(f"{valid.id}.PNG")


@pytest.mark.anyio
async def test_ensure_project_copy_reuses_and_skips_existing_object(
    tmp_path, monkeypatch: pytest.MonkeyPatch
):
    async with _database(), _storage(monkeypatch, tmp_path) as storage:
        world = await _world()
        origin = await _origin_asset(world)
        await storage.save(origin.storage_key, b"generated-image-bytes")
        key = _project_copy_key(origin, world.task)

        # Bytes exist without an Asset row: the deterministic object is reused.
        await storage.save(key, b"copy-bytes")
        copy_spy = AsyncMock()
        monkeypatch.setattr(storage, "copy", copy_spy)
        first = await _ensure_project_copy(
            origin, task=world.task, project=world.project
        )
        assert first is not None
        assert first.storage_key == key
        copy_spy.assert_not_awaited()

        second = await _ensure_project_copy(
            origin, task=world.task, project=world.project
        )
        assert second is not None
        assert second.id == first.id

        await Asset.filter(id=first.id).update(status=AssetStatus.DELETED)
        assert (
            await _ensure_project_copy(origin, task=world.task, project=world.project)
            is None
        )


@pytest.mark.anyio
async def test_is_document_task_run_resolution_branches():
    async with _database():
        world = await _world()
        assert await is_document_task_run(None) is False
        assert await is_document_task_run(world.run.id) is True
        assert await is_document_task_run(uuid4()) is False


@pytest.mark.anyio
async def test_promotion_returns_none_without_run_or_document_task():
    async with _database():
        world = await _world()
        origin = await _origin_asset(world)
        assert await promote_document_run_asset(origin) is None
        assert await promote_document_run_asset(origin, run_id=uuid4()) is None


@pytest.mark.anyio
async def test_promotion_rejects_a_task_whose_run_id_disagrees(monkeypatch):
    async with _database():
        world = await _world()
        origin = await _origin_asset(world)
        other_run = uuid4()
        monkeypatch.setattr(
            document_agent_outputs.ProjectDocumentAgentTask,
            "filter",
            MagicMock(
                return_value=_FirstQuery(
                    SimpleNamespace(run_id=other_run, state="submitted")
                )
            ),
        )
        with pytest.raises(DocumentOutputPromotionError, match="run mismatch"):
            await promote_document_run_asset(origin, run_id=world.run.id)


@pytest.mark.anyio
async def test_job_provenance_can_stand_in_for_the_exact_run(
    tmp_path, monkeypatch: pytest.MonkeyPatch
):
    async with _database(), _storage(monkeypatch, tmp_path) as storage:
        world = await _world()
        origin = await _origin_asset(
            world,
            storage_key="sandbox-artifacts/2026/11/report.txt",
            run_id=uuid4(),
            job_id="job-1",
        )
        await storage.save(origin.storage_key, b"generated-image-bytes")

        row = await promote_document_run_asset(
            origin, run_id=world.run.id, origin_job_id="job-1"
        )
        assert row is not None
        assert row.task_id == world.task.id

        with pytest.raises(DocumentOutputPromotionError, match="not attributable"):
            await promote_document_run_asset(
                origin, run_id=world.run.id, origin_job_id="other-job"
            )


@pytest.mark.anyio
async def test_conversation_identity_branches(tmp_path, monkeypatch):
    async with _database(), _storage(monkeypatch, tmp_path) as storage:
        world = await _world()
        origin = await _origin_asset(world)
        await storage.save(origin.storage_key, b"generated-image-bytes")

        with pytest.raises(DocumentOutputPromotionError, match="conversation mismatch"):
            await promote_document_run_asset(
                origin,
                run_id=world.run.id,
                origin_conversation_id=uuid4(),
            )

        with pytest.raises(DocumentOutputPromotionError, match="not bound"):
            await promote_document_run_asset(
                origin,
                run_id=world.run.id,
                origin_conversation_id=world.conversation.id,
            )

        # A task without a conversation skips the conversation-ref check.
        await ProjectDocumentAgentTask.filter(id=world.task.id).update(
            conversation_id=None
        )
        await storage.save("generated-images/2026/11/two.png", b"bytes")
        second = await _origin_asset(
            world,
            storage_key="generated-images/2026/11/two.png",
            conversation_id=world.conversation.id,
        )
        row = await promote_document_run_asset(second, run_id=world.run.id)
        assert row is not None


@pytest.mark.anyio
async def test_missing_project_and_initiator_fail_closed(tmp_path, monkeypatch):
    async with _database(), _storage(monkeypatch, tmp_path) as storage:
        world = await _world()
        origin = await _origin_asset(world)
        await storage.save(origin.storage_key, b"generated-image-bytes")

        from app.core.timezone import now_utc as _now

        await Project.filter(id=world.project.id).update(deleted_at=_now())
        with pytest.raises(
            DocumentOutputPromotionError, match="project is unavailable"
        ):
            await promote_document_run_asset(origin, run_id=world.run.id)

        await Project.filter(id=world.project.id).update(deleted_at=None)
        await ProjectDocumentAgentTask.filter(id=world.task.id).update(
            initiator_id=None
        )
        with pytest.raises(
            DocumentOutputPromotionError, match="initiator is unavailable"
        ):
            await promote_document_run_asset(origin, run_id=world.run.id)


@pytest.mark.anyio
async def test_a_purged_project_copy_is_never_resurrected(tmp_path, monkeypatch):
    async with _database(), _storage(monkeypatch, tmp_path) as storage:
        world = await _world()
        origin = await _origin_asset(world)
        await storage.save(origin.storage_key, b"generated-image-bytes")
        key = _project_copy_key(origin, world.task)
        await Asset.create(
            storage_key=key,
            original_filename="cat.png",
            display_filename="cat.png",
            content_type="image/png",
            size=1,
            checksum="c" * 64,
            source=AssetSource.GENERATED_MEDIA,
            status=AssetStatus.DELETED,
            team_id=world.team.id,
            created_by_id=world.user.id,
        )

        assert await promote_document_run_asset(origin, run_id=world.run.id) is None
        assert (
            await ProjectDocumentAgentArtifact.filter(task_id=world.task.id).count()
            == 0
        )


@pytest.mark.anyio
async def test_a_trashed_project_link_blocks_new_provenance(tmp_path, monkeypatch):
    async with _database(), _storage(monkeypatch, tmp_path) as storage:
        world = await _world()
        origin = await _origin_asset(world)
        await storage.save(origin.storage_key, b"generated-image-bytes")
        key = _project_copy_key(origin, world.task)
        copy = await Asset.create(
            storage_key=key,
            original_filename="cat.png",
            display_filename="cat.png",
            content_type="image/png",
            size=1,
            checksum="c" * 64,
            source=AssetSource.GENERATED_MEDIA,
            status=AssetStatus.AVAILABLE,
            team_id=world.team.id,
            created_by_id=world.user.id,
        )
        await ProjectAsset.create(
            project_id=world.project.id,
            asset_id=copy.id,
            deleted_at=now_utc(),
        )

        assert await promote_document_run_asset(origin, run_id=world.run.id) is None
        assert (
            await ProjectDocumentAgentArtifact.filter(task_id=world.task.id).count()
            == 0
        )


@pytest.mark.anyio
async def test_integrity_error_without_artifact_raises(tmp_path, monkeypatch):
    async with _database(), _storage(monkeypatch, tmp_path) as storage:
        world = await _world()
        origin = await _origin_asset(world)
        await storage.save(origin.storage_key, b"generated-image-bytes")
        existing_artifact = await promote_document_run_asset(
            origin, run_id=world.run.id
        )
        assert existing_artifact is not None

        doomed_origin = await _origin_asset(
            world, storage_key="generated-images/2026/11/doomed.png"
        )
        await storage.save(doomed_origin.storage_key, b"generated-image-bytes")
        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(
                ProjectDocumentAgentArtifact,
                "get_or_create",
                AsyncMock(side_effect=IntegrityError("duplicate")),
            )
            with pytest.raises(DocumentOutputPromotionError, match="not persisted"):
                await promote_document_run_asset(doomed_origin, run_id=world.run.id)

        # A concurrent insert that wins the race is returned instead.
        raced_origin = await _origin_asset(
            world, storage_key="generated-images/2026/11/raced.png"
        )
        await storage.save(raced_origin.storage_key, b"generated-image-bytes")
        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(
                ProjectDocumentAgentArtifact,
                "get_or_create",
                AsyncMock(side_effect=IntegrityError("duplicate")),
            )
            mp.setattr(
                ProjectDocumentAgentArtifact,
                "get_or_none",
                AsyncMock(side_effect=[None, existing_artifact]),
            )
            recovered = await promote_document_run_asset(
                raced_origin, run_id=world.run.id
            )
        assert recovered is not None
        assert recovered.id == existing_artifact.id


@pytest.mark.anyio
async def test_projection_requires_a_run_id():
    assert await task_output_artifacts([SimpleNamespace(id=uuid4(), run_id=None)]) == {}


@pytest.mark.anyio
async def test_projection_tolerates_a_truthy_rows_view_without_asset_ids(
    monkeypatch,
):
    class _TruthyEmptyRows:
        def __bool__(self):
            return True

        def __iter__(self):
            return iter(())

    async def _order_by(*_args):
        return _TruthyEmptyRows()

    class _Query:
        def prefetch_related(self, *_args):
            return self

        order_by = staticmethod(_order_by)

    async with _database():
        world = await _world()
        monkeypatch.setattr(
            document_agent_outputs.ProjectDocumentAgentArtifact,
            "filter",
            MagicMock(return_value=_Query()),
        )
        assert await task_output_artifacts([world.task]) == {}


@pytest.mark.anyio
async def test_projection_skips_rows_without_a_candidate_task(tmp_path, monkeypatch):
    async with _database(), _storage(monkeypatch, tmp_path):
        world = await _world()
        fake_row = SimpleNamespace(
            task_id=uuid4(),
            run_id=world.run.id,
            project_id=world.project.id,
            document_id=world.document.id,
            asset_id=uuid4(),
            asset=None,
        )
        monkeypatch.setattr(
            document_agent_outputs.ProjectDocumentAgentArtifact,
            "filter",
            MagicMock(return_value=_RowsQuery([fake_row])),
        )
        assert await task_output_artifacts([world.task]) == {}


@pytest.mark.anyio
async def test_projection_skips_mismatched_run_project_and_team(tmp_path, monkeypatch):
    async with _database(), _storage(monkeypatch, tmp_path) as storage:
        world = await _world()
        origin = await _origin_asset(world)
        await storage.save(origin.storage_key, b"generated-image-bytes")
        row = await promote_document_run_asset(origin, run_id=world.run.id)
        assert row is not None

        fresh = await ProjectDocumentAgentTask.get(id=world.task.id)
        fresh.run_id = uuid4()
        assert await task_output_artifacts([fresh]) == {}

        fresh = await ProjectDocumentAgentTask.get(id=world.task.id)
        fresh.project_id = uuid4()
        assert await task_output_artifacts([fresh]) == {}

        fresh = await ProjectDocumentAgentTask.get(id=world.task.id)
        fresh.document_id = uuid4()
        assert await task_output_artifacts([fresh]) == {}

        other_team = await Team.create(name=f"other-{uuid4().hex[:8]}")
        await Asset.filter(id=row.asset_id).update(team_id=other_team.id)
        fresh = await ProjectDocumentAgentTask.get(id=world.task.id)
        assert await task_output_artifacts([fresh]) == {}


# ---------------------------------------------------------------------------
# document_pending_videos
# ---------------------------------------------------------------------------


@pytest.mark.anyio
async def test_document_task_for_run_branches():
    async with _database():
        world = await _world()
        assert await document_task_for_run(None) is None
        found = await document_task_for_run(world.run.id)
        assert found is not None
        assert found.id == world.task.id


@pytest.mark.anyio
async def test_persist_pending_video_validation_matrix():
    async with _database():
        world = await _world()

        async def _fresh_task():
            return await ProjectDocumentAgentTask.get(id=world.task.id)

        task = await _fresh_task()
        task.run_id = None
        with pytest.raises(DocumentOutputPromotionError, match="run mismatch"):
            await persist_pending_video(
                task=task,
                run_id=world.run.id,
                provider_task_id="p-run-none",
                model_id=world.model.id,
                response_model=None,
                conversation_id=None,
            )

        task = await _fresh_task()
        task.state = "cancelled"
        with pytest.raises(DocumentOutputPromotionError, match="is cancelled"):
            await persist_pending_video(
                task=task,
                run_id=world.run.id,
                provider_task_id="p-cancelled",
                model_id=world.model.id,
                response_model=None,
                conversation_id=None,
            )

        task = await _fresh_task()
        task.conversation_id = None
        with pytest.raises(
            DocumentOutputPromotionError, match="conversation is unavailable"
        ):
            await persist_pending_video(
                task=task,
                run_id=world.run.id,
                provider_task_id="p-no-conv",
                model_id=world.model.id,
                response_model=None,
                conversation_id=None,
            )

        task = await _fresh_task()
        with pytest.raises(DocumentOutputPromotionError, match="conversation mismatch"):
            await persist_pending_video(
                task=task,
                run_id=world.run.id,
                provider_task_id="p-wrong-conv",
                model_id=world.model.id,
                response_model=None,
                conversation_id=uuid4(),
            )

        task = await _fresh_task()
        with pytest.raises(DocumentOutputPromotionError, match="model is unavailable"):
            await persist_pending_video(
                task=task,
                run_id=world.run.id,
                provider_task_id="p-no-model",
                model_id=uuid4(),
                response_model=None,
                conversation_id=world.conversation.id,
            )

        task = await _fresh_task()
        fallback = await persist_pending_video(
            task=task,
            run_id=world.run.id,
            provider_task_id="p-bad-extension",
            model_id=world.model.id,
            response_model=None,
            conversation_id=world.conversation.id,
            file_extension="mp4",
        )
        assert fallback.file_extension == ".mp4"

        task = await _fresh_task()
        existing = await persist_pending_video(
            task=task,
            run_id=world.run.id,
            provider_task_id="p-race",
            model_id=world.model.id,
            response_model=None,
            conversation_id=world.conversation.id,
        )
        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(
                ProjectDocumentAgentPendingVideo,
                "get_or_create",
                AsyncMock(side_effect=IntegrityError("race")),
            )
            mp.setattr(
                ProjectDocumentAgentPendingVideo,
                "get_or_none",
                AsyncMock(return_value=existing),
            )
            recovered = await persist_pending_video(
                task=task,
                run_id=world.run.id,
                provider_task_id="p-race",
                model_id=world.model.id,
                response_model=None,
                conversation_id=world.conversation.id,
            )
        assert recovered.id == existing.id

        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(
                ProjectDocumentAgentPendingVideo,
                "get_or_create",
                AsyncMock(side_effect=IntegrityError("race")),
            )
            mp.setattr(
                ProjectDocumentAgentPendingVideo,
                "get_or_none",
                AsyncMock(return_value=None),
            )
            with pytest.raises(IntegrityError):
                await persist_pending_video(
                    task=task,
                    run_id=world.run.id,
                    provider_task_id="p-lost",
                    model_id=world.model.id,
                    response_model=None,
                    conversation_id=world.conversation.id,
                )


@pytest.mark.anyio
async def test_task_pending_videos_empty_input():
    assert await task_pending_videos([]) == {}


def test_content_type_matrix():
    assert (
        _content_type_for(SimpleNamespace(file_extension=".mov")) == "video/quicktime"
    )
    assert _content_type_for(SimpleNamespace(file_extension=".WEBM")) == "video/webm"
    assert _content_type_for(SimpleNamespace(file_extension=".mp4")) == "video/mp4"
    assert _content_type_for(SimpleNamespace(file_extension=None)) == "video/mp4"


@pytest.mark.anyio
async def test_materialize_video_payload_matrix(monkeypatch):
    row = SimpleNamespace(id=uuid4(), file_extension=".webm")

    plain = base64.b64encode(b"video-bytes").decode()
    content, content_type = await _materialize_video(row, VideoContent(base64=plain))
    assert content == b"video-bytes"
    assert content_type == "video/webm"

    data_uri = "data:video/quicktime;base64," + plain
    content, content_type = await _materialize_video(row, VideoContent(base64=data_uri))
    assert content == b"video-bytes"
    assert content_type == "video/quicktime"

    monkeypatch.setattr(document_pending_videos, "PENDING_VIDEO_MAX_BYTES", 1)
    with pytest.raises(DocumentOutputPromotionError, match="too large"):
        await _materialize_video(row, VideoContent(base64="QUJDRA=="))

    monkeypatch.setattr(document_pending_videos, "PENDING_VIDEO_MAX_BYTES", 4)
    with pytest.raises(DocumentOutputPromotionError, match="too large"):
        await _materialize_video(row, VideoContent(base64="QUJDREU="))

    monkeypatch.setattr(document_pending_videos, "PENDING_VIDEO_MAX_BYTES", 1024)
    with pytest.raises(DocumentOutputPromotionError, match="no content"):
        await _materialize_video(row, VideoContent())

    with pytest.raises(DocumentOutputPromotionError, match="untrusted internal"):
        await _materialize_video(
            row, VideoContent(url=f"{UPLOAD_FILE_PREFIX}some/other.mp4")
        )


@pytest.mark.anyio
async def test_materialize_video_reads_the_deterministic_internal_upload(
    tmp_path, monkeypatch
):
    async with _storage(monkeypatch, tmp_path) as storage:
        row = SimpleNamespace(id=uuid4(), file_extension=".mp4")
        key = _deterministic_storage_key(row)
        await storage.save(key, b"saved-video", content_type="video/mp4")

        content, content_type = await _materialize_video(
            row, VideoContent(url=f"{UPLOAD_FILE_PREFIX}{key}")
        )
        assert content == b"saved-video"
        assert content_type == "video/mp4"


@pytest.mark.anyio
async def test_origin_asset_reuses_and_validates_existing_asset(tmp_path, monkeypatch):
    async with _database(), _storage(monkeypatch, tmp_path):
        world = await _world()
        row = await _pending(world)
        key = _deterministic_storage_key(row)
        existing = await Asset.create(
            storage_key=key,
            original_filename=f"{row.id}.mp4",
            display_filename=f"{row.id}.mp4",
            content_type="video/mp4",
            size=1,
            checksum="c" * 64,
            source=AssetSource.GENERATED_MEDIA,
            status=AssetStatus.AVAILABLE,
            team_id=world.team.id,
            created_by_id=world.user.id,
            provenance={
                "run_id": str(row.run_id),
                "document_pending_video_id": str(row.id),
            },
        )

        reused = await _origin_asset_for(row, None, created_by_id=world.user.id)
        assert reused.id == existing.id

        await Asset.filter(id=existing.id).update(
            provenance={
                "run_id": str(row.run_id),
                "document_pending_video_id": str(uuid4()),
            }
        )
        with pytest.raises(DocumentOutputPromotionError, match="no longer available"):
            await _origin_asset_for(row, None, created_by_id=world.user.id)


@pytest.mark.anyio
async def test_origin_asset_materialization_failure_branches(tmp_path, monkeypatch):
    async with _database(), _storage(monkeypatch, tmp_path) as storage:
        world = await _world()

        missing = await _pending(world, provider_task_id="missing")
        with pytest.raises(DocumentOutputPromotionError, match="no content"):
            await _origin_asset_for(missing, None, created_by_id=world.user.id)

        oversized = await _pending(world, provider_task_id="oversized")
        await storage.save(_deterministic_storage_key(oversized), b"12345")
        monkeypatch.setattr(document_pending_videos, "PENDING_VIDEO_MAX_BYTES", 4)
        with pytest.raises(DocumentOutputPromotionError, match="too large"):
            await _origin_asset_for(oversized, None, created_by_id=world.user.id)
        monkeypatch.setattr(document_pending_videos, "PENDING_VIDEO_MAX_BYTES", 1024)

        lost = await _pending(world, provider_task_id="lost")
        monkeypatch.setattr(
            document_pending_videos.asset_service,
            "register_bytes",
            AsyncMock(side_effect=IntegrityError("race")),
        )
        with pytest.raises(IntegrityError):
            await _origin_asset_for(
                lost,
                VideoContent(base64=base64.b64encode(b"bytes").decode()),
                created_by_id=world.user.id,
            )

        existing = await _pending(world, provider_task_id="existing-race")
        existing_asset = await Asset.create(
            storage_key=_deterministic_storage_key(existing),
            original_filename=f"{existing.id}.mp4",
            display_filename=f"{existing.id}.mp4",
            content_type="video/mp4",
            size=1,
            checksum="c" * 64,
            source=AssetSource.GENERATED_MEDIA,
            status=AssetStatus.AVAILABLE,
            team_id=world.team.id,
            created_by_id=world.user.id,
            provenance={
                "run_id": str(existing.run_id),
                "document_pending_video_id": str(existing.id),
            },
        )
        monkeypatch.setattr(
            Asset,
            "get_or_none",
            AsyncMock(side_effect=[None, existing_asset]),
        )
        returned = await _origin_asset_for(
            existing,
            VideoContent(base64=base64.b64encode(b"bytes").decode()),
            created_by_id=world.user.id,
        )
        assert returned.id == existing_asset.id


@pytest.mark.anyio
async def test_promote_completed_video_cancels_missing_task_and_terminal_run(
    tmp_path, monkeypatch
):
    async with _database(), _storage(monkeypatch, tmp_path):
        world = await _world()
        row = await _pending(world)
        await ProjectDocumentAgentTask.filter(id=world.task.id).update(
            state="cancelled"
        )
        token = await claim_pending_video(row.id)
        assert token is not None
        outcome = await _promote_completed_video(row, token, None, now=now_utc())
        assert outcome == "cancelled"
        assert not await ProjectDocumentAgentPendingVideo.filter(id=row.id).exists()

        other = await _world(run_status=AgentRunStatus.STOPPED)
        other_row = await _pending(other)
        other_token = await claim_pending_video(other_row.id)
        assert other_token is not None
        assert (
            await _promote_completed_video(other_row, other_token, None, now=now_utc())
            == "cancelled"
        )

        running = await _world(run_status=AgentRunStatus.RUNNING)
        running_row = await _pending(running)
        running_token = await claim_pending_video(running_row.id)
        assert running_token is not None
        assert (
            await _promote_completed_video(
                running_row, running_token, None, now=now_utc()
            )
            == "pending"
        )
        await running_row.refresh_from_db()
        assert running_row.lease_token is None
        assert running_row.next_poll_at is not None


@pytest.mark.anyio
async def test_promote_completed_video_reuses_existing_artifact(tmp_path, monkeypatch):
    async with _database(), _storage(monkeypatch, tmp_path):
        world = await _world()
        row = await _pending(world)
        asset = await Asset.create(
            storage_key="generated-videos/existing.mp4",
            original_filename="existing.mp4",
            display_filename="existing.mp4",
            content_type="video/mp4",
            size=1,
            checksum="c" * 64,
            source=AssetSource.GENERATED_MEDIA,
            status=AssetStatus.AVAILABLE,
            team_id=world.team.id,
            created_by_id=world.user.id,
        )
        await ProjectDocumentAgentArtifact.create(
            task_id=world.task.id,
            run_id=world.run.id,
            document_id=world.document.id,
            project_id=world.project.id,
            team_id=world.team.id,
            origin_asset_id=asset.id,
            asset_id=asset.id,
            source=AssetSource.GENERATED_MEDIA,
        )
        await ProjectDocumentAgentPendingVideo.filter(id=row.id).update(
            origin_asset_id=asset.id
        )
        await row.refresh_from_db()
        token = await claim_pending_video(row.id)
        assert token is not None

        assert (
            await _promote_completed_video(row, token, None, now=now_utc())
            == "promoted"
        )
        assert not await ProjectDocumentAgentPendingVideo.filter(id=row.id).exists()


@pytest.mark.anyio
async def test_promote_completed_video_reuses_saved_bytes_when_origin_missing(
    tmp_path, monkeypatch
):
    async with _database(), _storage(monkeypatch, tmp_path) as storage:
        world = await _world()
        row = await _pending(world)
        unlinked = await Asset.create(
            storage_key="generated-videos/unlinked.mp4",
            original_filename="unlinked.mp4",
            display_filename="unlinked.mp4",
            content_type="video/mp4",
            size=1,
            checksum="c" * 64,
            source=AssetSource.GENERATED_MEDIA,
            status=AssetStatus.AVAILABLE,
            team_id=world.team.id,
            created_by_id=world.user.id,
        )
        await ProjectDocumentAgentPendingVideo.filter(id=row.id).update(
            origin_asset_id=unlinked.id
        )
        await row.refresh_from_db()
        await storage.save(_deterministic_storage_key(row), b"saved-bytes")
        token = await claim_pending_video(row.id)
        assert token is not None

        assert (
            await _promote_completed_video(row, token, None, now=now_utc())
            == "promoted"
        )


@pytest.mark.anyio
async def test_promote_completed_video_skips_lost_lease_and_stale_token(
    tmp_path, monkeypatch
):
    async with _database(), _storage(monkeypatch, tmp_path) as storage:
        world = await _world()
        row = await _pending(world)
        assert (
            await _promote_completed_video(
                row,
                uuid4(),
                VideoContent(url="https://provider.example/video.mp4"),
                now=now_utc(),
            )
            == "skipped"
        )

        stale = await _pending(world, provider_task_id="stale")
        await storage.save(_deterministic_storage_key(stale), b"saved-bytes")
        assert (
            await _promote_completed_video(stale, uuid4(), None, now=now_utc())
            == "skipped"
        )
        await stale.refresh_from_db()
        assert stale.origin_asset_id is None


@pytest.mark.anyio
async def test_promote_completed_video_none_artifact_branches(tmp_path, monkeypatch):
    async with _database(), _storage(monkeypatch, tmp_path) as storage:
        cancelled_world = await _world()
        cancelled_row = await _pending(cancelled_world)
        await storage.save(_deterministic_storage_key(cancelled_row), b"video-bytes")

        async def _cancel_then_none(*_args, **_kwargs):
            await ProjectDocumentAgentTask.filter(id=cancelled_world.task.id).update(
                state="cancelled"
            )
            return None

        monkeypatch.setattr(
            document_pending_videos, "promote_document_run_asset", _cancel_then_none
        )
        cancelled_token = await claim_pending_video(cancelled_row.id)
        assert cancelled_token is not None
        assert (
            await _promote_completed_video(
                cancelled_row, cancelled_token, None, now=now_utc()
            )
            == "cancelled"
        )

        failed_world = await _world()
        failed_row = await _pending(failed_world)
        await storage.save(_deterministic_storage_key(failed_row), b"video-bytes")
        monkeypatch.setattr(
            document_pending_videos,
            "promote_document_run_asset",
            AsyncMock(return_value=None),
        )
        failed_token = await claim_pending_video(failed_row.id)
        assert failed_token is not None
        assert (
            await _promote_completed_video(
                failed_row, failed_token, None, now=now_utc()
            )
            == "failed"
        )
        await failed_row.refresh_from_db()
        assert failed_row.status == FAILED_VIDEO_STATUS


@pytest.mark.anyio
async def test_completion_access_matrix():
    async with _database():
        world = await _world()
        task = world.task
        assert await _completion_access(task) == "ok"

        missing_project = SimpleNamespace(
            project_id=uuid4(),
            team_id=world.team.id,
            document_id=world.document.id,
            initiator_id=world.user.id,
        )
        assert await _completion_access(missing_project) == "cancelled"

        team_mismatch = await ProjectDocumentAgentTask.get(id=world.task.id)
        team_mismatch.team_id = uuid4()
        assert await _completion_access(team_mismatch) == "cancelled"

        await ProjectDocument.filter(id=world.document.id).update(deleted_at=now_utc())
        assert await _completion_access(task) == "cancelled"
        await ProjectDocument.filter(id=world.document.id).update(deleted_at=None)

        no_initiator = await ProjectDocumentAgentTask.get(id=world.task.id)
        no_initiator.initiator_id = None
        assert await _completion_access(no_initiator) == "failed"

        await User.filter(id=world.user.id).update(is_active=False)
        inactive = await ProjectDocumentAgentTask.get(id=world.task.id)
        assert await _completion_access(inactive) == "failed"
        await User.filter(id=world.user.id).update(is_active=True)


@pytest.mark.anyio
async def test_process_pending_video_missing_task_fences_on_the_lease(
    monkeypatch: pytest.MonkeyPatch,
):
    async with _database():
        world = await _world()
        row = await _pending(world)
        token = await claim_pending_video(row.id)
        assert token is not None
        counters = _counters()
        monkeypatch.setattr(
            ProjectDocumentAgentTask,
            "get_or_none",
            AsyncMock(return_value=None),
        )
        await _process_pending_video(row, token, now=now_utc(), counters=counters)
        assert counters["cancelled"] == 1

        stale_world = await _world()
        stale = await _pending(stale_world)
        monkeypatch.setattr(
            ProjectDocumentAgentTask,
            "get_or_none",
            AsyncMock(return_value=None),
        )
        counters = _counters()
        await _process_pending_video(stale, uuid4(), now=now_utc(), counters=counters)
        assert counters["cancelled"] == 0
        assert await ProjectDocumentAgentPendingVideo.filter(id=stale.id).exists()


@pytest.mark.anyio
async def test_process_pending_video_identity_mismatch_branches():
    async with _database():
        world = await _world()
        row = await _pending(world)
        await ProjectDocumentAgentPendingVideo.filter(id=row.id).update(
            project_id=uuid4()
        )
        await row.refresh_from_db()
        token = await claim_pending_video(row.id)
        assert token is not None
        counters = _counters()
        await _process_pending_video(row, token, now=now_utc(), counters=counters)
        assert counters["failed"] == 1
        await row.refresh_from_db()
        assert row.status == FAILED_VIDEO_STATUS

        other = await _world()
        stale = await _pending(other)
        await ProjectDocumentAgentPendingVideo.filter(id=stale.id).update(
            project_id=uuid4()
        )
        await stale.refresh_from_db()
        counters = _counters()
        await _process_pending_video(stale, uuid4(), now=now_utc(), counters=counters)
        assert counters["failed"] == 0
        await stale.refresh_from_db()
        assert stale.status == PENDING_VIDEO_STATUS


@pytest.mark.anyio
async def test_process_pending_video_cancelled_task_branches():
    async with _database():
        world = await _world()
        row = await _pending(world)
        await ProjectDocumentAgentTask.filter(id=world.task.id).update(
            state="cancelled"
        )
        token = await claim_pending_video(row.id)
        assert token is not None
        counters = _counters()
        await _process_pending_video(row, token, now=now_utc(), counters=counters)
        assert counters["cancelled"] == 1

        other = await _world()
        stale = await _pending(other)
        await ProjectDocumentAgentTask.filter(id=other.task.id).update(
            state="cancelled"
        )
        counters = _counters()
        await _process_pending_video(stale, uuid4(), now=now_utc(), counters=counters)
        assert counters["cancelled"] == 0
        assert await ProjectDocumentAgentPendingVideo.filter(id=stale.id).exists()


@pytest.mark.anyio
async def test_process_pending_video_access_cancelled_branches():
    async with _database():
        world = await _world()
        row = await _pending(world)
        await Project.filter(id=world.project.id).update(deleted_at=now_utc())
        token = await claim_pending_video(row.id)
        assert token is not None
        counters = _counters()
        await _process_pending_video(row, token, now=now_utc(), counters=counters)
        assert counters["cancelled"] == 1
        assert not await ProjectDocumentAgentPendingVideo.filter(id=row.id).exists()

        other = await _world()
        stale = await _pending(other)
        await Project.filter(id=other.project.id).update(deleted_at=now_utc())
        counters = _counters()
        await _process_pending_video(stale, uuid4(), now=now_utc(), counters=counters)
        assert counters["cancelled"] == 0
        assert await ProjectDocumentAgentPendingVideo.filter(id=stale.id).exists()


@pytest.mark.anyio
async def test_process_pending_video_access_failed_fails_without_polling():
    async with _database():
        world = await _world()
        row = await _pending(world)
        await User.filter(id=world.user.id).update(is_active=False)
        token = await claim_pending_video(row.id)
        assert token is not None
        counters = _counters()
        poll = AsyncMock()
        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(
                document_pending_videos.model_manager,
                "get_video_status",
                poll,
            )
            await _process_pending_video(row, token, now=now_utc(), counters=counters)
        assert counters["failed"] == 1
        poll.assert_not_awaited()
        await row.refresh_from_db()
        assert row.status == FAILED_VIDEO_STATUS

        stale_world = await _world()
        stale = await _pending(stale_world)
        await User.filter(id=stale_world.user.id).update(is_active=False)
        counters = _counters()
        await _process_pending_video(stale, uuid4(), now=now_utc(), counters=counters)
        assert counters["failed"] == 0
        await stale.refresh_from_db()
        assert stale.status == PENDING_VIDEO_STATUS


@pytest.mark.anyio
async def test_process_pending_video_terminal_run_and_deadline_branches():
    async with _database():
        world = await _world(run_status=AgentRunStatus.STOPPED)
        row = await _pending(world)
        token = await claim_pending_video(row.id)
        assert token is not None
        counters = _counters()
        await _process_pending_video(row, token, now=now_utc(), counters=counters)
        assert counters["cancelled"] == 1

        stale_run_world = await _world(run_status=AgentRunStatus.STOPPED)
        stale_run = await _pending(stale_run_world)
        counters = _counters()
        await _process_pending_video(
            stale_run, uuid4(), now=now_utc(), counters=counters
        )
        assert counters["cancelled"] == 0
        assert await ProjectDocumentAgentPendingVideo.filter(id=stale_run.id).exists()

        expired_world = await _world()
        expired = await _pending(expired_world)
        await ProjectDocumentAgentPendingVideo.filter(id=expired.id).update(
            deadline_at=now_utc() - timedelta(seconds=1)
        )
        await expired.refresh_from_db()
        expired_token = await claim_pending_video(expired.id)
        assert expired_token is not None
        counters = _counters()
        await _process_pending_video(
            expired, expired_token, now=now_utc(), counters=counters
        )
        assert counters["failed"] == 1
        await expired.refresh_from_db()
        assert expired.status == FAILED_VIDEO_STATUS

        stale_world = await _world()
        stale = await _pending(stale_world)
        await ProjectDocumentAgentPendingVideo.filter(id=stale.id).update(
            deadline_at=now_utc() - timedelta(seconds=1)
        )
        await stale.refresh_from_db()
        counters = _counters()
        await _process_pending_video(stale, uuid4(), now=now_utc(), counters=counters)
        assert counters["failed"] == 0
        await stale.refresh_from_db()
        assert stale.status == PENDING_VIDEO_STATUS


@pytest.mark.anyio
async def test_process_pending_video_provider_errors_and_failures():
    async with _database():
        world = await _world()
        missing = await _pending(world, provider_task_id="missing")
        token = await claim_pending_video(missing.id)
        assert token is not None
        counters = _counters()
        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(
                document_pending_videos.model_manager,
                "get_video_status",
                AsyncMock(side_effect=TaskNotFoundError("gone")),
            )
            await _process_pending_video(
                missing, token, now=now_utc(), counters=counters
            )
        assert counters["failed"] == 1

        stale = await _pending(world, provider_task_id="stale-missing")
        counters = _counters()
        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(
                document_pending_videos.model_manager,
                "get_video_status",
                AsyncMock(side_effect=TaskNotFoundError("gone")),
            )
            await _process_pending_video(
                stale, uuid4(), now=now_utc(), counters=counters
            )
        assert counters["failed"] == 0

        transient = await _pending(world, provider_task_id="transient")
        transient_token = await claim_pending_video(transient.id)
        assert transient_token is not None
        counters = _counters()
        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(
                document_pending_videos.model_manager,
                "get_video_status",
                AsyncMock(side_effect=RuntimeError("network")),
            )
            await _process_pending_video(
                transient, transient_token, now=now_utc(), counters=counters
            )
        assert counters["errors"] == 1
        await transient.refresh_from_db()
        assert transient.lease_token is None
        assert transient.next_poll_at is not None

        failed = await _pending(world, provider_task_id="provider-failed")
        failed_token = await claim_pending_video(failed.id)
        assert failed_token is not None
        counters = _counters()
        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(
                document_pending_videos.model_manager,
                "get_video_status",
                AsyncMock(
                    return_value=VideoGenerationResponse(
                        task_id="provider-failed",
                        status=TaskStatus.FAILED,
                        error="provider secret",
                        model="provider-video-v1",
                    )
                ),
            )
            await _process_pending_video(
                failed, failed_token, now=now_utc(), counters=counters
            )
        assert counters["failed"] == 1
        await failed.refresh_from_db()
        assert failed.status == FAILED_VIDEO_STATUS
        assert failed.error == document_pending_videos._safe_failure_message()

        stale_failed = await _pending(world, provider_task_id="stale-provider-failed")
        counters = _counters()
        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(
                document_pending_videos.model_manager,
                "get_video_status",
                AsyncMock(
                    return_value=VideoGenerationResponse(
                        task_id="stale-provider-failed",
                        status=TaskStatus.FAILED,
                        model="provider-video-v1",
                    )
                ),
            )
            await _process_pending_video(
                stale_failed, uuid4(), now=now_utc(), counters=counters
            )
        assert counters["failed"] == 0
        await stale_failed.refresh_from_db()
        assert stale_failed.status == PENDING_VIDEO_STATUS

        processing = await _pending(world, provider_task_id="provider-processing")
        processing_token = await claim_pending_video(processing.id)
        assert processing_token is not None
        counters = _counters()
        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(
                document_pending_videos.model_manager,
                "get_video_status",
                AsyncMock(
                    return_value=VideoGenerationResponse(
                        task_id="provider-processing",
                        status=TaskStatus.PROCESSING,
                        model="provider-video-v1",
                    )
                ),
            )
            await _process_pending_video(
                processing, processing_token, now=now_utc(), counters=counters
            )
        assert counters["pending"] == 1
        await processing.refresh_from_db()
        assert processing.lease_token is None


@pytest.mark.anyio
async def test_process_pending_video_completed_while_run_is_active():
    async with _database():
        world = await _world(run_status=AgentRunStatus.RUNNING)
        row = await _pending(world)
        token = await claim_pending_video(row.id)
        assert token is not None
        counters = _counters()
        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(
                document_pending_videos.model_manager,
                "get_video_status",
                AsyncMock(
                    return_value=VideoGenerationResponse(
                        task_id=row.provider_task_id,
                        status=TaskStatus.COMPLETED,
                        video=VideoContent(url="https://provider.example/video.mp4"),
                        model="provider-video-v1",
                    )
                ),
            )
            await _process_pending_video(row, token, now=now_utc(), counters=counters)
        assert counters["pending"] == 1
        await row.refresh_from_db()
        assert row.lease_token is None


@pytest.mark.anyio
async def test_process_pending_video_promotion_error_branches():
    async with _database():
        world = await _world()
        row = await _pending(world)
        token = await claim_pending_video(row.id)
        assert token is not None
        counters = _counters()
        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(
                document_pending_videos.model_manager,
                "get_video_status",
                AsyncMock(
                    return_value=VideoGenerationResponse(
                        task_id=row.provider_task_id,
                        status=TaskStatus.COMPLETED,
                        video=VideoContent(url="https://provider.example/video.mp4"),
                        model="provider-video-v1",
                    )
                ),
            )
            mp.setattr(
                document_pending_videos,
                "_promote_completed_video",
                AsyncMock(side_effect=DocumentOutputPromotionError("boom")),
            )
            await _process_pending_video(row, token, now=now_utc(), counters=counters)
        assert counters["failed"] == 1

        stale = await _pending(world, provider_task_id="stale-promote")
        counters = _counters()
        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(
                document_pending_videos.model_manager,
                "get_video_status",
                AsyncMock(
                    return_value=VideoGenerationResponse(
                        task_id=stale.provider_task_id,
                        status=TaskStatus.COMPLETED,
                        video=VideoContent(url="https://provider.example/video.mp4"),
                        model="provider-video-v1",
                    )
                ),
            )
            mp.setattr(
                document_pending_videos,
                "_promote_completed_video",
                AsyncMock(side_effect=DocumentOutputPromotionError("boom")),
            )
            await _process_pending_video(
                stale, uuid4(), now=now_utc(), counters=counters
            )
        assert counters["failed"] == 0
        await stale.refresh_from_db()
        assert stale.status == PENDING_VIDEO_STATUS


@pytest.mark.anyio
async def test_cleanup_hidden_failures_removes_only_unreachable_items(
    monkeypatch: pytest.MonkeyPatch,
):
    async with _database():
        world = await _world()
        active = await _failed_row(world)

        missing_task_world = await _world()
        missing_task = await _failed_row(missing_task_world)

        missing_run_world = await _world()
        missing_run = await _failed_row(missing_run_world)

        cancelled_world = await _world()
        cancelled = await _failed_row(cancelled_world)
        await ProjectDocumentAgentTask.filter(id=cancelled_world.task.id).update(
            state="cancelled"
        )

        terminal_world = await _world(run_status=AgentRunStatus.STOPPED)
        terminal = await _failed_row(terminal_world)

        real_task_get = ProjectDocumentAgentTask.get_or_none
        real_run_get = AgentRun.get_or_none

        async def _task_get(*args, **kwargs):
            if kwargs.get("id") == missing_task_world.task.id:
                return None
            return await real_task_get(*args, **kwargs)

        async def _run_get(*args, **kwargs):
            if kwargs.get("id") == missing_run_world.run.id:
                return None
            return await real_run_get(*args, **kwargs)

        monkeypatch.setattr(ProjectDocumentAgentTask, "get_or_none", _task_get)
        monkeypatch.setattr(AgentRun, "get_or_none", _run_get)

        removed = await _cleanup_hidden_failures(10)
        assert removed == 4
        assert await ProjectDocumentAgentPendingVideo.filter(id=active.id).exists()
        for row in (missing_task, missing_run, cancelled, terminal):
            assert not await ProjectDocumentAgentPendingVideo.filter(id=row.id).exists()


@pytest.mark.anyio
async def test_recover_skips_unclaimed_rows_and_recovers_crashes():
    async with _database():
        world = await _world()
        row = await _pending(world)
        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(
                document_pending_videos,
                "claim_pending_video",
                AsyncMock(return_value=None),
            )
            counters = await recover_pending_videos(
                batch_size=5, now=now_utc() + timedelta(seconds=1)
            )
        assert counters["scanned"] == 1
        assert counters["skipped"] == 1
        assert await ProjectDocumentAgentPendingVideo.filter(id=row.id).exists()
        await ProjectDocumentAgentPendingVideo.filter(id=row.id).delete()

        expired_world = await _world()
        expired = await _pending(expired_world)
        await ProjectDocumentAgentPendingVideo.filter(id=expired.id).update(
            deadline_at=now_utc() - timedelta(seconds=1)
        )
        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(
                document_pending_videos,
                "_process_pending_video",
                AsyncMock(side_effect=RuntimeError("crash")),
            )
            counters = await recover_pending_videos(
                batch_size=5, now=now_utc() + timedelta(seconds=1)
            )
        assert counters["errors"] == 1
        await expired.refresh_from_db()
        assert expired.status == FAILED_VIDEO_STATUS

        active_world = await _world()
        active = await _pending(active_world)
        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(
                document_pending_videos,
                "_process_pending_video",
                AsyncMock(side_effect=RuntimeError("crash")),
            )
            counters = await recover_pending_videos(
                batch_size=5, now=now_utc() + timedelta(seconds=1)
            )
        assert counters["errors"] == 1
        await active.refresh_from_db()
        assert active.status == PENDING_VIDEO_STATUS
        assert active.lease_token is None
        assert active.next_poll_at is not None
