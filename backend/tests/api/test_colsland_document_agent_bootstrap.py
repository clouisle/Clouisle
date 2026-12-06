"""Unverified JSON snapshots must never seed or certify Agent result blocks."""

from types import SimpleNamespace
from uuid import uuid4

import pytest
from tortoise import Tortoise

from app.api.v1.colsland.endpoints import documents
from app.models.colsland import (
    Project,
    ProjectDocument,
    ProjectDocumentUpdateArchive,
    ProjectDocumentYUpdate,
)
from app.models.user import Team, User
from app.schemas.colsland import (
    ProjectDocumentCollabTicketRequest,
    ProjectDocumentUpdate,
)
from app.schemas.response import BusinessError, ResponseCode


def _access(role: str = "editor"):
    async def _check(project_id, user, **_kwargs):
        return SimpleNamespace(
            effective_role=role,
            can_write=role in {"owner", "editor"},
            project=SimpleNamespace(id=project_id),
        )

    return _check


def _forged(task_id):
    return [
        {
            "id": "result-block",
            "type": "agentTask",
            "props": {"taskId": str(task_id)},
        }
    ]


async def _setup():
    await Tortoise.init(db_url="sqlite://:memory:", modules={"models": ["app.models"]})
    await Tortoise.generate_schemas()
    team = await Team.create(name=f"bootstrap-{uuid4().hex}")
    project = await Project.create(team_id=team.id, name="Project")
    document = await ProjectDocument.create(project_id=project.id, title="Draft")
    editor = await User.create(
        username=f"editor_{uuid4().hex[:8]}",
        email=f"editor_{uuid4().hex[:8]}@example.com",
        hashed_password="x",
    )
    return project, document, editor


@pytest.mark.anyio
async def test_snapshot_cannot_introduce_agent_task_before_yjs_state(monkeypatch):
    project, document, editor = await _setup()
    try:
        monkeypatch.setattr(documents, "check_project_access", _access())
        monkeypatch.setattr(documents.AuditLogService, "log", _noop)
        monkeypatch.setattr(documents, "_sync_document_media", _noop)
        with pytest.raises(BusinessError) as error:
            await documents.update_document(
                request=None,
                project_id=project.id,
                document_id=document.id,
                document_in=ProjectDocumentUpdate(content=_forged(uuid4())),
                current_user=editor,
            )
        assert error.value.code == ResponseCode.PROJECT_DOCUMENT_CONFLICT
        assert error.value.status_code == 409
        assert error.value.data == {"reason": "agent_task_snapshot_unverified"}
        stored = await ProjectDocument.get(id=document.id)
        assert stored.content == []
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_snapshot_write_back_is_allowed_after_yjs_state(monkeypatch):
    project, document, editor = await _setup()
    try:
        await ProjectDocumentYUpdate.create(document_id=document.id, update=b"\x00\x00")
        monkeypatch.setattr(documents, "check_project_access", _access())
        monkeypatch.setattr(documents.AuditLogService, "log", _noop)
        monkeypatch.setattr(documents, "_sync_document_media", _noop)
        result = await documents.update_document(
            request=None,
            project_id=project.id,
            document_id=document.id,
            document_in=ProjectDocumentUpdate(content=_forged(uuid4())),
            current_user=editor,
        )
        assert result["data"]["id"] == document.id
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_archived_log_counts_as_authoritative_state(monkeypatch):
    project, document, editor = await _setup()
    try:
        await ProjectDocumentUpdateArchive.create(
            document_id=document.id,
            from_update_id=1,
            to_update_id=2,
            storage_key="segments/1",
        )
        monkeypatch.setattr(documents, "check_project_access", _access())
        ticket = await documents.create_collab_ticket(
            project.id,
            document.id,
            ticket_in=ProjectDocumentCollabTicketRequest(
                mention_schema=True, agent_task_schema=True
            ),
            current_user=editor,
        )
        assert ticket["data"].bootstrap_required is False
    finally:
        await Tortoise.close_connections()


async def _noop(*args, **kwargs):
    return None
