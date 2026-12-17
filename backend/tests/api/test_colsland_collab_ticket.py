from types import SimpleNamespace
from uuid import uuid4

import jwt
import pytest
from pycrdt import Doc, XmlElement, XmlFragment
from tortoise import Tortoise

from app.api.v1.colsland.endpoints import documents
from app.core.config import settings
from app.models.colsland import (
    Project,
    ProjectDocument,
    ProjectDocumentCollab,
    ProjectDocumentYUpdate,
)
from app.models.user import Team
from app.schemas.colsland import ProjectDocumentCollabTicketRequest
from app.schemas.response import BusinessError, ResponseCode


async def _setup():
    await Tortoise.init(db_url="sqlite://:memory:", modules={"models": ["app.models"]})
    await Tortoise.generate_schemas()
    team = await Team.create(name="Colsland team")
    project = await Project.create(team_id=team.id, name="Launch")
    document = await ProjectDocument.create(project_id=project.id, title="Draft")
    return project, document


@pytest.mark.anyio
async def test_ticket_claims_bootstrap_and_encodes_editor_claims(monkeypatch):
    project, document = await _setup()
    try:
        monkeypatch.setattr(
            documents,
            "check_project_access",
            _access("editor"),
        )
        user = SimpleNamespace(id=uuid4())

        first = await documents.create_collab_ticket(
            project_id=project.id, document_id=document.id, current_user=user
        )
        ticket = first["data"]
        assert ticket.bootstrap_required is True
        assert ticket.can_edit is True
        assert ticket.room == str(document.id)

        claims = jwt.decode(
            ticket.ticket,
            settings.SECRET_KEY,
            algorithms=[settings.ALGORITHM],
            audience="colsland-collab",
        )
        assert claims["sub"] == str(user.id)
        assert claims["doc"] == str(document.id)
        assert claims["proj"] == str(project.id)
        assert claims["edit"] is True
        assert claims["typ"] == "collab"

        row = await ProjectDocumentCollab.get(document_id=document.id)
        assert row.claim_expires_at is not None

        with pytest.raises(BusinessError) as error:
            await documents.create_collab_ticket(
                project_id=project.id, document_id=document.id, current_user=user
            )
        assert error.value.code == ResponseCode.PROJECT_DOCUMENT_NOT_READY
        assert error.value.status_code == 409
        assert error.value.data["retry_after_ms"] == 500
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_ticket_allows_reclaiming_after_lease_expiry(monkeypatch):
    project, document = await _setup()
    try:
        monkeypatch.setattr(documents, "check_project_access", _access("editor"))
        user = SimpleNamespace(id=uuid4())
        await ProjectDocumentCollab.create(
            document_id=document.id, claim_expires_at=_long_ago()
        )

        result = await documents.create_collab_ticket(
            project_id=project.id, document_id=document.id, current_user=user
        )
        assert result["data"].bootstrap_required is True
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_ticket_skips_bootstrap_when_updates_exist_and_marks_viewer_read_only(
    monkeypatch,
):
    project, document = await _setup()
    try:
        await ProjectDocumentYUpdate.create(
            document_id=document.id, update=_text_state("plain text")
        )
        monkeypatch.setattr(documents, "check_project_access", _access("viewer"))

        result = await documents.create_collab_ticket(
            project_id=project.id,
            document_id=document.id,
            current_user=SimpleNamespace(id=uuid4()),
        )
        assert result["data"].bootstrap_required is False
        assert result["data"].can_edit is False
        assert (
            jwt.decode(
                result["data"].ticket,
                settings.SECRET_KEY,
                algorithms=[settings.ALGORITHM],
                audience="colsland-collab",
            )["edit"]
            is False
        )
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_viewer_cannot_claim_bootstrap(monkeypatch):
    project, document = await _setup()
    try:
        monkeypatch.setattr(documents, "check_project_access", _access("viewer"))
        viewer = SimpleNamespace(id=uuid4())

        with pytest.raises(BusinessError) as error:
            await documents.create_collab_ticket(
                project_id=project.id, document_id=document.id, current_user=viewer
            )
        assert error.value.code == ResponseCode.PROJECT_DOCUMENT_NOT_READY

        # The viewer must not have consumed the lease: an editor can still seed.
        monkeypatch.setattr(documents, "check_project_access", _access("editor"))
        editor_ticket = await documents.create_collab_ticket(
            project_id=project.id,
            document_id=document.id,
            current_user=SimpleNamespace(id=uuid4()),
        )
        assert editor_ticket["data"].bootstrap_required is True

        await ProjectDocumentYUpdate.create(
            document_id=document.id, update=_text_state("plain text")
        )
        monkeypatch.setattr(documents, "check_project_access", _access("viewer"))
        viewer_ticket = await documents.create_collab_ticket(
            project_id=project.id, document_id=document.id, current_user=viewer
        )
        assert viewer_ticket["data"].bootstrap_required is False
        assert viewer_ticket["data"].can_edit is False
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_ticket_write_capability_governs_edit_claim(monkeypatch):
    project, document = await _setup()
    try:
        await ProjectDocumentYUpdate.create(
            document_id=document.id, update=_text_state("plain text")
        )

        async def editor_without_write(*_args, **_kwargs):
            return SimpleNamespace(effective_role="editor", can_write=False)

        monkeypatch.setattr(documents, "check_project_access", editor_without_write)
        result = await documents.create_collab_ticket(
            project_id=project.id,
            document_id=document.id,
            current_user=SimpleNamespace(id=uuid4()),
        )
        assert result["data"].can_edit is False
        claims = jwt.decode(
            result["data"].ticket,
            settings.SECRET_KEY,
            algorithms=[settings.ALGORITHM],
            audience="colsland-collab",
        )
        assert claims["edit"] is False
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_release_allows_immediate_reclaim(monkeypatch):
    project, document = await _setup()
    try:
        monkeypatch.setattr(documents, "check_project_access", _access("editor"))
        user = SimpleNamespace(id=uuid4())
        first = await documents.create_collab_ticket(
            project_id=project.id, document_id=document.id, current_user=user
        )
        assert first["data"].bootstrap_required is True

        released = await documents.release_collab_ticket(
            project_id=project.id, document_id=document.id, current_user=user
        )
        assert released["data"]["document_id"] == str(document.id)

        again = await documents.create_collab_ticket(
            project_id=project.id, document_id=document.id, current_user=user
        )
        assert again["data"].bootstrap_required is True
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_release_rejects_missing_document(monkeypatch):
    project, _document = await _setup()
    try:
        monkeypatch.setattr(documents, "check_project_access", _access("editor"))
        with pytest.raises(BusinessError) as error:
            await documents.release_collab_ticket(
                project_id=project.id,
                document_id=uuid4(),
                current_user=SimpleNamespace(id=uuid4()),
            )
        assert error.value.code == ResponseCode.PROJECT_DOCUMENT_NOT_FOUND
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_ticket_rejects_missing_document(monkeypatch):
    project, _document = await _setup()
    try:
        monkeypatch.setattr(documents, "check_project_access", _access("editor"))
        with pytest.raises(BusinessError) as error:
            await documents.create_collab_ticket(
                project_id=project.id,
                document_id=uuid4(),
                current_user=SimpleNamespace(id=uuid4()),
            )
        assert error.value.code == ResponseCode.PROJECT_DOCUMENT_NOT_FOUND
    finally:
        await Tortoise.close_connections()


def _access(role: str):
    async def _check(*_args, **_kwargs):
        return SimpleNamespace(
            effective_role=role,
            can_write=role in {"owner", "editor"},
        )

    return _check


def _text_state(value: str) -> bytes:
    doc = Doc()
    doc.get("document-store", type=XmlFragment).children.append(
        XmlElement("paragraph", attributes={"label": value})
    )
    return doc.get_update()


def _mention_state() -> bytes:
    doc = Doc()
    doc.get("document-store", type=XmlFragment).children.append(
        XmlElement(
            "mention",
            attributes={
                "mentionId": str(uuid4()),
                "userId": str(uuid4()),
                "label": "reader",
            },
        )
    )
    return doc.get_update()


@pytest.mark.anyio
async def test_legacy_ticket_allows_document_without_mentions(monkeypatch):
    project, document = await _setup()
    try:
        await ProjectDocumentYUpdate.create(
            document_id=document.id, update=_text_state("plain text")
        )
        monkeypatch.setattr(documents, "check_project_access", _access("editor"))

        result = await documents.create_collab_ticket(
            project_id=project.id,
            document_id=document.id,
            current_user=SimpleNamespace(id=uuid4()),
        )
        ticket = result["data"]
        assert ticket.bootstrap_required is False
        assert ticket.can_edit is True
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_capable_ticket_allows_document_with_mention(monkeypatch):
    project, document = await _setup()
    try:
        await ProjectDocumentYUpdate.create(
            document_id=document.id, update=_mention_state()
        )
        monkeypatch.setattr(documents, "check_project_access", _access("editor"))

        editor = await documents.create_collab_ticket(
            project_id=project.id,
            document_id=document.id,
            ticket_in=ProjectDocumentCollabTicketRequest(
                mention_schema=True, agent_task_schema=True, math_schema=True
            ),
            current_user=SimpleNamespace(id=uuid4()),
        )
        assert editor["data"].bootstrap_required is False

        monkeypatch.setattr(documents, "check_project_access", _access("viewer"))
        viewer = await documents.create_collab_ticket(
            project_id=project.id,
            document_id=document.id,
            ticket_in=ProjectDocumentCollabTicketRequest(
                mention_schema=True, agent_task_schema=True, math_schema=True
            ),
            current_user=SimpleNamespace(id=uuid4()),
        )
        assert viewer["data"].can_edit is False
        assert viewer["data"].bootstrap_required is False
    finally:
        await Tortoise.close_connections()


def _long_ago():
    from datetime import timedelta

    from app.core.timezone import now_utc

    return now_utc() - timedelta(minutes=5)


def _agent_state(tag: str) -> bytes:
    doc = Doc()
    doc.get("document-store", type=XmlFragment).children.append(
        XmlElement(tag, attributes={"blockId": str(uuid4())})
    )
    return doc.get_update()


def _math_state(tag: str = "mathInline") -> bytes:
    doc = Doc()
    doc.get("document-store", type=XmlFragment).children.append(
        XmlElement(
            tag,
            attributes={"latex": "x^2"},
        )
    )
    return doc.get_update()


@pytest.mark.anyio
@pytest.mark.parametrize("tag", ["mathInline", "mathBlock"])
async def test_legacy_ticket_is_rejected_for_formula_state_and_capable_is_allowed(
    monkeypatch, tag
):
    project, document = await _setup()
    try:
        await ProjectDocumentYUpdate.create(
            document_id=document.id, update=_math_state(tag)
        )
        monkeypatch.setattr(documents, "check_project_access", _access("editor"))

        with pytest.raises(BusinessError) as error:
            await documents.create_collab_ticket(
                project_id=project.id,
                document_id=document.id,
                current_user=SimpleNamespace(id=uuid4()),
            )
        assert error.value.status_code == 426
        assert error.value.code == ResponseCode.PROJECT_DOCUMENT_CONFLICT
        assert error.value.data == {"reason": "client_schema_upgrade_required"}

        result = await documents.create_collab_ticket(
            project_id=project.id,
            document_id=document.id,
            ticket_in=ProjectDocumentCollabTicketRequest(math_schema=True),
            current_user=SimpleNamespace(id=uuid4()),
        )
        assert result["data"].bootstrap_required is False
        claims = jwt.decode(
            result["data"].ticket,
            settings.SECRET_KEY,
            algorithms=[settings.ALGORITHM],
            audience="colsland-collab",
        )
        assert claims["math_schema"] is True
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_formula_snapshot_is_gated_before_bootstrap_claim(monkeypatch):
    project, document = await _setup()
    try:
        document.content = [
            {
                "type": "paragraph",
                "content": [{"type": "mathInline", "props": {"latex": "x^2"}}],
            }
        ]
        await document.save()
        monkeypatch.setattr(documents, "check_project_access", _access("editor"))

        with pytest.raises(BusinessError) as error:
            await documents.create_collab_ticket(
                project_id=project.id,
                document_id=document.id,
                current_user=SimpleNamespace(id=uuid4()),
            )
        assert error.value.status_code == 426
        assert error.value.data == {"reason": "client_schema_upgrade_required"}
        assert not await ProjectDocumentCollab.filter(document_id=document.id).exists()

        result = await documents.create_collab_ticket(
            project_id=project.id,
            document_id=document.id,
            ticket_in=ProjectDocumentCollabTicketRequest(math_schema=True),
            current_user=SimpleNamespace(id=uuid4()),
        )
        assert result["data"].bootstrap_required is True
    finally:
        await Tortoise.close_connections()
