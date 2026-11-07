from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import pytest

from app.api.v1.colsland.endpoints import documents
from app.schemas.colsland import ProjectDocumentUpdate
from app.schemas.response import BusinessError, ResponseCode


class Query:
    def __init__(self, *, updated=0, first_value=None):
        self.updated = updated
        self.first_value = first_value

    def prefetch_related(self, *_args):
        return self

    async def first(self):
        return self.first_value

    async def update(self, **_kwargs):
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
        title="Draft",
        content=[],
        content_version=1,
        revision=revision,
        created_at=datetime.now(UTC),
        updated_at=datetime.now(UTC),
        updated_by=SimpleNamespace(username="other"),
    )


@pytest.mark.anyio
async def test_stale_revision_returns_conflict_payload():
    current_user = user()
    target_project = project()
    current_document = document(revision=5)
    access = SimpleNamespace(project=target_project, effective_role="editor")

    with (
        patch.object(documents, "check_project_access", AsyncMock(return_value=access)),
        patch.object(
            documents.ProjectDocument,
            "filter",
            side_effect=[
                Query(updated=0),
                Query(first_value=current_document),
            ],
        ),
        pytest.raises(BusinessError) as error,
    ):
        await documents.update_document(
            request=None,
            project_id=target_project.id,
            document_id=current_document.id,
            document_in=ProjectDocumentUpdate(title="Draft", content=[], revision=3),
            current_user=current_user,
        )

    assert error.value.code == ResponseCode.PROJECT_DOCUMENT_CONFLICT
    assert error.value.status_code == 409
    assert error.value.data["current_revision"] == 5
    assert error.value.data["updated_by"] == "other"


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
