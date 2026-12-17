from datetime import timedelta
from types import SimpleNamespace
from uuid import uuid4

import jwt
import pytest
from tortoise import Tortoise

from app.collab import auth
from app.core.config import settings
from app.core.timezone import now_utc
from app.models.colsland import Project, ProjectDocument
from app.models.user import Team, User


def _ticket(
    *,
    user_id,
    project_id,
    document_id,
    edit=True,
    expires_in=120,
    doc=None,
    **claims,
):
    issued_at = now_utc()
    return jwt.encode(
        {
            "typ": "collab",
            "aud": "colsland-collab",
            "sub": str(user_id),
            "doc": doc or str(document_id),
            "proj": str(project_id),
            "edit": edit,
            "iat": issued_at,
            "exp": issued_at + timedelta(seconds=expires_in),
            **claims,
        },
        settings.SECRET_KEY,
        algorithm=settings.ALGORITHM,
    )


async def _setup():
    await Tortoise.init(db_url="sqlite://:memory:", modules={"models": ["app.models"]})
    await Tortoise.generate_schemas()
    user = await User.create(
        id=uuid4(),
        username=f"collab_{uuid4().hex[:8]}",
        email=f"{uuid4().hex}@collab.test",
        hashed_password="x",
    )
    team = await Team.create(id=uuid4(), name=f"collab_{uuid4().hex[:8]}")
    project = await Project.create(team_id=team.id, name="Launch")
    document = await ProjectDocument.create(project_id=project.id, title="Draft")
    return user, project, document


@pytest.mark.anyio
async def test_decode_ticket_returns_identity_claims():
    user_id, project_id, document_id = uuid4(), uuid4(), uuid4()
    token = _ticket(
        user_id=user_id, project_id=project_id, document_id=document_id, edit=True
    )
    assert auth.decode_ticket(token, document_id) == (
        user_id,
        project_id,
        True,
    )


@pytest.mark.anyio
async def test_decode_ticket_rejects_expired_and_mismatched_tokens():
    user_id, project_id, document_id = uuid4(), uuid4(), uuid4()
    expired = _ticket(
        user_id=user_id,
        project_id=project_id,
        document_id=document_id,
        expires_in=-10,
    )
    with pytest.raises(auth.CollabRejected) as error:
        auth.decode_ticket(expired, document_id)
    assert error.value.code == auth.CLOSE_INVALID_TICKET

    other_document = _ticket(
        user_id=user_id, project_id=project_id, document_id=document_id
    )
    with pytest.raises(auth.CollabRejected):
        auth.decode_ticket(other_document, uuid4())


@pytest.mark.anyio
async def test_decode_ticket_capabilities_reads_declared_schema_flags():
    user_id, project_id, document_id = uuid4(), uuid4(), uuid4()
    legacy = _ticket(user_id=user_id, project_id=project_id, document_id=document_id)
    assert auth.decode_ticket_capabilities(legacy, document_id) == frozenset()

    capable = _ticket(
        user_id=user_id,
        project_id=project_id,
        document_id=document_id,
        mention_schema=True,
        agent_task_schema=True,
        math_schema=True,
    )
    assert auth.decode_ticket_capabilities(capable, document_id) == {
        "mention_schema",
        "agent_task_schema",
        "math_schema",
    }
    assert auth.decode_ticket(capable, document_id) == (user_id, project_id, True)


@pytest.mark.anyio
async def test_authorize_rejects_missing_document(monkeypatch):
    user, project, document = await _setup()
    try:
        monkeypatch.setattr(
            auth,
            "check_project_access",
            _access("editor"),
        )
        missing_document_id = uuid4()
        token = _ticket(
            user_id=user.id,
            project_id=project.id,
            document_id=document.id,
            doc=str(missing_document_id),
        )
        with pytest.raises(auth.CollabRejected) as error:
            await auth.authorize(token, missing_document_id)
        assert error.value.code == auth.CLOSE_DOCUMENT_NOT_FOUND
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_authorize_downgrades_edit_when_live_role_is_viewer(monkeypatch):
    user, project, document = await _setup()
    try:
        monkeypatch.setattr(auth, "check_project_access", _access("viewer"))
        token = _ticket(
            user_id=user.id,
            project_id=project.id,
            document_id=document.id,
            edit=True,
        )
        identity = await auth.authorize(token, document.id)
        assert identity.can_edit is False
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_authorize_keeps_edit_for_live_editor(monkeypatch):
    user, project, document = await _setup()
    try:
        monkeypatch.setattr(auth, "check_project_access", _access("editor"))
        token = _ticket(user_id=user.id, project_id=project.id, document_id=document.id)
        identity = await auth.authorize(token, document.id)
        assert identity.can_edit is True
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_authorize_rejects_inactive_user(monkeypatch):
    user, project, document = await _setup()
    try:
        await User.filter(id=user.id).update(is_active=False)
        monkeypatch.setattr(auth, "check_project_access", _access("editor"))
        token = _ticket(user_id=user.id, project_id=project.id, document_id=document.id)
        with pytest.raises(auth.CollabRejected) as error:
            await auth.authorize(token, document.id)
        assert error.value.code == auth.CLOSE_FORBIDDEN
        assert error.value.reason == "user_inactive"
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_authorize_edit_ticket_requires_write_capability(monkeypatch):
    user, project, document = await _setup()
    try:

        async def editor_without_write(*_args, **_kwargs):
            return SimpleNamespace(effective_role="editor", can_write=False)

        monkeypatch.setattr(auth, "check_project_access", editor_without_write)
        token = _ticket(
            user_id=user.id, project_id=project.id, document_id=document.id, edit=True
        )
        identity = await auth.authorize(token, document.id)
        assert identity.can_edit is False
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_revalidate_edit_requires_write_capability(monkeypatch):
    user, project, document = await _setup()
    try:

        async def read_only(*_args, **_kwargs):
            return SimpleNamespace(effective_role="viewer", can_write=False)

        monkeypatch.setattr(auth, "check_project_access", read_only)
        assert await auth.revalidate_edit(user.id, project.id, document.id) is False

        async def writable(*_args, **_kwargs):
            return SimpleNamespace(effective_role="editor", can_write=True)

        monkeypatch.setattr(auth, "check_project_access", writable)
        assert await auth.revalidate_edit(user.id, project.id, document.id) is True
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_revalidate_rejects_inactive_user():
    user, project, document = await _setup()
    try:
        await User.filter(id=user.id).update(is_active=False)
        assert await auth.revalidate(user.id, project.id, document.id) is False
    finally:
        await Tortoise.close_connections()


def _access(role: str):
    async def _check(*_args, **_kwargs):
        return SimpleNamespace(
            effective_role=role,
            can_write=role in {"owner", "editor"},
        )

    return _check
