"""History source markers are derived from task rows and re-authorized per viewer."""

from types import SimpleNamespace
from uuid import uuid4

import pytest
from tortoise import Tortoise

from app.models.colsland import Project, ProjectDocument, ProjectDocumentAgentTask
from app.models.user import Team, User
from app.schemas.response import BusinessError, ResponseCode
from app.services import document_agent_source


async def _setup():
    await Tortoise.init(db_url="sqlite://:memory:", modules={"models": ["app.models"]})
    await Tortoise.generate_schemas()
    team = await Team.create(name=f"src-{uuid4().hex[:8]}")
    project = await Project.create(team_id=team.id, name="Project")
    document = await ProjectDocument.create(project_id=project.id, title="Design")
    initiator = await User.create(
        username=f"init_{uuid4().hex[:8]}",
        email=f"init_{uuid4().hex[:8]}@example.com",
        hashed_password="x",
    )
    conversation_id = uuid4()
    task = await ProjectDocumentAgentTask.create(
        document_id=document.id,
        project_id=project.id,
        team_id=team.id,
        operation_id=uuid4(),
        mention_id=uuid4(),
        block_id="result-block",
        anchor_block_id="anchor-block",
        agent_id=uuid4(),
        initiator_id=initiator.id,
        instruction="Summarize",
        state="submitted",
        snapshot_title="Design snapshot",
        snapshot_hash="0" * 64,
        snapshot_blocks=[],
        conversation_id=conversation_id,
    )
    return project, document, initiator, task, conversation_id


def _allow(role="editor"):
    async def _check(project_id, user, *, write=False, manage=False):
        return SimpleNamespace(
            effective_role=role, project=SimpleNamespace(id=project_id)
        )

    return _check


def _deny(*_args, **_kwargs):
    raise BusinessError(
        code=ResponseCode.PERMISSION_DENIED,
        msg_key="operation_not_permitted",
        status_code=403,
    )


@pytest.mark.anyio
async def test_available_source_points_at_the_result_block(monkeypatch):
    project, document, initiator, task, conversation_id = await _setup()
    try:
        monkeypatch.setattr(document_agent_source, "check_project_access", _allow())
        sources = await document_agent_source.resolve_document_sources(
            [conversation_id], initiator
        )
        source = sources[conversation_id]
        assert source.available is True
        assert source.task_id == task.id
        assert source.document_id == document.id
        assert source.document_title == "Design"
        assert source.block_id == "result-block"
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_revoked_or_deleted_document_hides_the_location(monkeypatch):
    project, document, initiator, task, conversation_id = await _setup()
    try:
        monkeypatch.setattr(document_agent_source, "check_project_access", _deny)
        sources = await document_agent_source.resolve_document_sources(
            [conversation_id], initiator
        )
        assert sources[conversation_id].available is False
        assert sources[conversation_id].document_title is None
        assert sources[conversation_id].project_id is None

        monkeypatch.setattr(document_agent_source, "check_project_access", _allow())
        await ProjectDocument.filter(id=document.id).update(
            deleted_at="2026-01-01T00:00:00+00:00"
        )
        sources = await document_agent_source.resolve_document_sources(
            [conversation_id], initiator
        )
        assert sources[conversation_id].available is False
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_unknown_conversations_have_no_marker(monkeypatch):
    project, document, initiator, task, conversation_id = await _setup()
    try:
        monkeypatch.setattr(document_agent_source, "check_project_access", _allow())
        assert await document_agent_source.resolve_document_sources([], initiator) == {}
        assert (
            await document_agent_source.resolve_document_source(uuid4(), initiator)
            is None
        )
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_attach_skips_empty_input_and_sets_the_attribute(monkeypatch):
    project, document, initiator, task, conversation_id = await _setup()
    try:
        monkeypatch.setattr(document_agent_source, "check_project_access", _allow())
        await document_agent_source.attach_document_sources([], initiator)

        row = SimpleNamespace(id=conversation_id)
        other = SimpleNamespace(id=uuid4())
        await document_agent_source.attach_document_sources([row, other], initiator)
        assert row.document_source.available is True
        assert other.document_source is None
    finally:
        await Tortoise.close_connections()


def test_tortoise_not_initialized_returns_empty_mapping():
    # Additive enrichment must never break a conversation list in unit tests
    # that fake the conversation ORM without a live connection.
    assert document_agent_source.Tortoise.is_inited() is False
    import asyncio

    assert (
        asyncio.run(
            document_agent_source.resolve_document_sources(
                [uuid4()], SimpleNamespace(id=uuid4())
            )
        )
        == {}
    )


@pytest.mark.anyio
async def test_follow_up_tasks_resolve_source_to_latest_block(monkeypatch):
    project, document, initiator, task, conversation_id = await _setup()
    try:
        follow_up = await ProjectDocumentAgentTask.create(
            document_id=document.id,
            project_id=project.id,
            team_id=project.team_id,
            operation_id=uuid4(),
            mention_id=uuid4(),
            block_id="follow-up-block",
            anchor_block_id="follow-up-anchor",
            parent_task_id=task.id,
            agent_id=task.agent_id,
            initiator_id=initiator.id,
            instruction="Follow up",
            state="submitted",
            snapshot_title="Design snapshot",
            snapshot_hash="0" * 64,
            snapshot_blocks=[],
            conversation_id=conversation_id,
        )
        monkeypatch.setattr(document_agent_source, "check_project_access", _allow())
        sources = await document_agent_source.resolve_document_sources(
            [conversation_id], initiator
        )
        source = sources[conversation_id]
        assert source.task_id == follow_up.id
        assert source.block_id == "follow-up-block"
    finally:
        await Tortoise.close_connections()
