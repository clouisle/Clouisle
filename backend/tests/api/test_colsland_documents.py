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
