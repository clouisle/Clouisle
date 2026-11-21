from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import pytest

from app.api.v1.colsland.endpoints import documents
from app.schemas.colsland import ProjectDocumentUpdate
from app.schemas.response import BusinessError, ResponseCode


class Query:
    def __init__(self, *, updated=0, first_value=None):
        self.updated = updated
        self.first_value = first_value
        self.update_kwargs: dict | None = None

    def prefetch_related(self, *_args):
        return self

    async def first(self):
        return self.first_value

    async def update(self, **kwargs):
        self.update_kwargs = kwargs
        return self.updated


def user():
    return SimpleNamespace(
        id=uuid4(),
        username="editor",
        email="editor@example.com",
        is_superuser=False,
    )


def project():
    return SimpleNamespace(id=uuid4(), team_id=uuid4(), name="Launch")


def document(revision=3):
    return SimpleNamespace(
        id=uuid4(),
        project_id=uuid4(),
        folder_id=None,
        title="Draft",
        content=[],
        content_version=1,
        revision=revision,
        created_at=datetime.now(UTC),
        updated_at=datetime.now(UTC),
        updated_by=SimpleNamespace(
            id=uuid4(), username="other", email="other@example.com", avatar_url=None
        ),
    )


@pytest.mark.anyio
async def test_snapshot_write_ignores_revision_and_returns_stored_document():
    current_user = user()
    target_project = project()
    stored = document(revision=7)
    access = SimpleNamespace(project=target_project, effective_role="editor")
    update_query = Query(updated=1)

    with (
        patch.object(documents, "check_project_access", AsyncMock(return_value=access)),
        patch.object(documents.ProjectAssetFolder, "filter", MagicMock()),
        patch.object(
            documents.ProjectDocument,
            "filter",
            side_effect=[update_query, Query(first_value=stored)],
        ),
        patch.object(documents.AuditLogService, "log", AsyncMock()),
        patch.object(documents, "_sync_document_media", AsyncMock()),
    ):
        result = await documents.update_document(
            request=None,
            project_id=target_project.id,
            document_id=stored.id,
            document_in=ProjectDocumentUpdate(content=[], revision=3),
            current_user=current_user,
        )

    assert update_query.update_kwargs is not None
    assert "revision" not in update_query.update_kwargs
    assert update_query.update_kwargs["content"] == []
    assert result["data"]["revision"] == 7


@pytest.mark.anyio
async def test_oversized_content_is_rejected_before_writing():
    current_user = user()
    target_project = project()

    with (
        patch.object(
            documents,
            "check_project_access",
            AsyncMock(
                return_value=SimpleNamespace(
                    project=target_project, effective_role="editor"
                )
            ),
        ),
        patch.object(documents.ProjectDocument, "filter") as filter_mock,
        pytest.raises(BusinessError) as error,
    ):
        await documents.update_document(
            request=None,
            project_id=target_project.id,
            document_id=uuid4(),
            document_in=ProjectDocumentUpdate(
                title="Draft",
                content=[{"type": "paragraph", "text": "x" * (9 * 1024 * 1024)}],
                revision=0,
            ),
            current_user=current_user,
        )

    assert error.value.code == ResponseCode.PROJECT_DOCUMENT_TOO_LARGE
    filter_mock.assert_not_called()


def agent_task(*, initiator_id):
    now = datetime.now(UTC)
    return SimpleNamespace(
        id=uuid4(),
        agent_id=uuid4(),
        initiator_id=initiator_id,
        run_id=None,
        state="queued",
        instruction="Write the summary",
        result_text=None,
        error_code=None,
        block_id="block-1",
        anchor_block_id=None,
        conversation_id=None,
        created_at=now,
        updated_at=now,
        read_calls=0,
        read_blocks=0,
        read_chars=0,
        read_truncated=False,
    )


async def task_projection(task, *, current_user):
    with (
        patch("app.models.agent.Agent.get_or_none", AsyncMock(return_value=None)),
        patch.object(
            documents,
            "_reading_positions",
            AsyncMock(return_value={"locations": [], "locations_truncated": False}),
        ),
    ):
        return await documents._task_out(
            task=task,
            run=None,
            current_user=current_user,
            effective_role="viewer",
        )


@pytest.mark.anyio
async def test_task_projection_exposes_initiator_username_only():
    current_user = user()
    task = agent_task(initiator_id=uuid4())
    initiator = SimpleNamespace(
        id=task.initiator_id,
        username="alice",
        email="alice@example.com",
    )

    with patch.object(
        documents.User, "get_or_none", AsyncMock(return_value=initiator)
    ) as lookup:
        projected = await task_projection(task, current_user=current_user)

    lookup.assert_awaited_once_with(id=task.initiator_id)
    assert projected["initiator_username"] == "alice"
    # The projection must not leak the initiator's account email.
    assert "email" not in projected
    assert "alice@example.com" not in repr(projected)


@pytest.mark.anyio
async def test_task_projection_returns_null_when_initiator_was_deleted():
    current_user = user()
    task = agent_task(initiator_id=uuid4())

    with patch.object(
        documents.User, "get_or_none", AsyncMock(return_value=None)
    ) as lookup:
        projected = await task_projection(task, current_user=current_user)

    lookup.assert_awaited_once_with(id=task.initiator_id)
    assert projected["initiator_username"] is None


@pytest.mark.anyio
async def test_task_projection_skips_lookup_without_initiator_id():
    current_user = user()
    task = agent_task(initiator_id=None)

    with patch.object(documents.User, "get_or_none", AsyncMock()) as lookup:
        projected = await task_projection(task, current_user=current_user)

    lookup.assert_not_awaited()
    assert projected["initiator_username"] is None


def test_task_out_schema_accepts_initiator_username():
    from app.schemas.colsland import ProjectDocumentAgentTaskOut

    now = datetime.now(UTC)
    out = ProjectDocumentAgentTaskOut.model_validate(
        {
            "id": uuid4(),
            "status": "queued",
            "instruction": "Write the summary",
            "agent_id": uuid4(),
            "created_at": now,
            "updated_at": now,
            "can_view_chat": False,
            "can_manage": False,
            "initiator_username": "alice",
        }
    )
    assert out.initiator_username == "alice"
