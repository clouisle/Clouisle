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
    assert projected["initiator_id"] == task.initiator_id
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
    assert projected["initiator_id"] is None


@pytest.mark.anyio
async def test_task_projection_skips_lookup_without_initiator_id():
    current_user = user()
    task = agent_task(initiator_id=None)

    with patch.object(documents.User, "get_or_none", AsyncMock()) as lookup:
        projected = await task_projection(task, current_user=current_user)

    lookup.assert_not_awaited()
    assert projected["initiator_username"] is None
    assert projected["initiator_id"] is None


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


@pytest.mark.anyio
async def test_create_document_agent_task_follow_up_reuses_and_forks(monkeypatch):
    from tortoise import Tortoise

    from app.api.v1.endpoints import agents as agents_endpoint
    from app.models.agent import Agent, Conversation
    from app.models.agent_run import AgentRun, AgentRunMode, AgentRunStatus
    from app.models.colsland import (
        Project,
        ProjectAgent,
        ProjectDocument,
        ProjectDocumentAgentTask,
    )
    from app.models.user import Team, User
    from app.schemas.colsland import ProjectDocumentAgentTaskCreate
    from app.schemas.response import BusinessError, ResponseCode
    from app.services import agent_submission

    await Tortoise.init(db_url="sqlite://:memory:", modules={"models": ["app.models"]})
    await Tortoise.generate_schemas()
    try:
        team = await Team.create(name=f"t-{uuid4().hex[:8]}")
        owner = await User.create(
            username=f"owner_{uuid4().hex[:8]}",
            email=f"owner_{uuid4().hex[:8]}@example.com",
            hashed_password="x",
            is_active=True,
        )
        collaborator = await User.create(
            username=f"collab_{uuid4().hex[:8]}",
            email=f"collab_{uuid4().hex[:8]}@example.com",
            hashed_password="x",
            is_active=True,
        )
        project = await Project.create(team_id=team.id, name="P")
        doc = await ProjectDocument.create(
            project_id=project.id, title="Doc", content=[]
        )
        agent = await Agent.create(
            team_id=team.id,
            name="Writer",
            status="published",
            visibility="team",
            created_by=owner,
        )
        await ProjectAgent.create(project_id=project.id, agent_id=agent.id)
        conv = await Conversation.create(agent=agent, user=owner)
        parent_run = await AgentRun.create(
            agent_id=agent.id,
            conversation_id=conv.id,
            user_id=owner.id,
            mode=AgentRunMode.SEND,
            status=AgentRunStatus.COMPLETED,
        )
        parent = await ProjectDocumentAgentTask.create(
            document_id=doc.id,
            project_id=project.id,
            team_id=team.id,
            operation_id=uuid4(),
            mention_id=uuid4(),
            block_id="result-1",
            anchor_block_id="anchor-1",
            agent_id=agent.id,
            initiator_id=owner.id,
            conversation_id=conv.id,
            run_id=parent_run.id,
            instruction="Initial instruction",
            state="submitted",
            result_text="Initial result",
            snapshot_title="Doc",
            snapshot_hash="same",
            snapshot_blocks=[],
        )

        async def _allow_project(pid, u, *, write=False, manage=False):
            return SimpleNamespace(effective_role="editor", project=project)

        async def _allow_agent(aid, u):
            return agent

        monkeypatch.setattr(documents, "check_project_access", _allow_project)
        monkeypatch.setattr(agents_endpoint, "check_agent_access", _allow_agent)
        monkeypatch.setattr(
            documents, "_require_project_agent_callable", lambda _a: None
        )

        captured: list[dict] = []

        async def _fake_submit(agent_id, chat_in, user_obj, **kwargs):
            captured.append(
                {
                    "conversation_id": kwargs.get("conversation_id"),
                    "message": chat_in.message,
                }
            )
            return SimpleNamespace(
                run_id=uuid4(),
                conversation_id=kwargs.get("conversation_id") or uuid4(),
                dispatch=AsyncMock(),
            )

        monkeypatch.setattr(agent_submission, "submit_chat_run", _fake_submit)

        # 1. Same initiator -> reuses parent.conversation_id
        res = await documents.create_document_agent_task(
            project_id=project.id,
            document_id=doc.id,
            task_in=ProjectDocumentAgentTaskCreate(
                agent_id=agent.id,
                result_block_id="result-2",
                mention_id=uuid4(),
                instruction="Make it shorter",
                anchor_block_id="anchor-2",
                parent_task_id=parent.id,
            ),
            current_user=owner,
        )
        assert res["data"].conversation_id == conv.id
        assert captured[-1]["conversation_id"] == conv.id
        assert "[Previous turn context]" not in captured[-1]["message"]

        # 2. Collaborator -> forks new conversation with previous context injected
        res_collab = await documents.create_document_agent_task(
            project_id=project.id,
            document_id=doc.id,
            task_in=ProjectDocumentAgentTaskCreate(
                agent_id=agent.id,
                result_block_id="result-3",
                mention_id=uuid4(),
                instruction="Translate to English",
                anchor_block_id="anchor-3",
                parent_task_id=parent.id,
            ),
            current_user=collaborator,
        )
        assert res_collab["data"].conversation_id != conv.id
        assert captured[-1]["conversation_id"] is None
        assert "[Previous turn context]" in captured[-1]["message"]
        assert "Initial instruction" in captured[-1]["message"]
        assert "Initial result" in captured[-1]["message"]

        # 2b. A -> B -> A: owner resumes own ancestor conversation and gets B's Q/A context
        collab_task = await ProjectDocumentAgentTask.get(id=res_collab["data"].task_id)
        collab_conv = await Conversation.create(agent=agent, user=collaborator)
        collab_run = await AgentRun.create(
            agent_id=agent.id,
            conversation_id=collab_conv.id,
            user_id=collaborator.id,
            mode=AgentRunMode.SEND,
            status=AgentRunStatus.COMPLETED,
        )
        collab_task.state = "submitted"
        collab_task.conversation_id = collab_conv.id
        collab_task.run_id = collab_run.id
        collab_task.result_text = "Translated result"
        await collab_task.save()
        res_owner_again = await documents.create_document_agent_task(
            project_id=project.id,
            document_id=doc.id,
            task_in=ProjectDocumentAgentTaskCreate(
                agent_id=agent.id,
                result_block_id="result-3b",
                mention_id=uuid4(),
                instruction="Polish the translation",
                anchor_block_id="anchor-3b",
                parent_task_id=res_collab["data"].task_id,
            ),
            current_user=owner,
        )
        assert res_owner_again["data"].conversation_id == conv.id
        assert captured[-1]["conversation_id"] == conv.id
        assert "[Previous turn context]" in captured[-1]["message"]
        assert "Translate to English" in captured[-1]["message"]
        assert "Translated result" in captured[-1]["message"]

        # 3. Missing parent_task_id -> 404
        with pytest.raises(BusinessError) as missing_exc:
            await documents.create_document_agent_task(
                project_id=project.id,
                document_id=doc.id,
                task_in=ProjectDocumentAgentTaskCreate(
                    agent_id=agent.id,
                    result_block_id="result-4",
                    mention_id=uuid4(),
                    instruction="Nope",
                    parent_task_id=uuid4(),
                ),
                current_user=owner,
            )
        assert missing_exc.value.code == ResponseCode.PROJECT_AGENT_TASK_NOT_FOUND

        # 4. Active parent task -> 409 conflict
        running_parent = await ProjectDocumentAgentTask.create(
            document_id=doc.id,
            project_id=project.id,
            team_id=team.id,
            operation_id=uuid4(),
            mention_id=uuid4(),
            block_id="result-running",
            agent_id=agent.id,
            initiator_id=owner.id,
            instruction="Still running",
            state="queued",
            snapshot_title="Doc",
            snapshot_hash="same",
            snapshot_blocks=[],
        )
        with pytest.raises(BusinessError) as conflict_exc:
            await documents.create_document_agent_task(
                project_id=project.id,
                document_id=doc.id,
                task_in=ProjectDocumentAgentTaskCreate(
                    agent_id=agent.id,
                    result_block_id="result-5",
                    mention_id=uuid4(),
                    instruction="Too early",
                    parent_task_id=running_parent.id,
                ),
                current_user=owner,
            )
        assert conflict_exc.value.code == ResponseCode.PROJECT_AGENT_TASK_CONFLICT

        # 5. List tasks: initiator sees conversation_id & can_view_chat; collaborator does not
        owner_list = await documents.list_document_agent_tasks(
            project_id=project.id,
            document_id=doc.id,
            current_user=owner,
        )
        collab_list = await documents.list_document_agent_tasks(
            project_id=project.id,
            document_id=doc.id,
            current_user=collaborator,
        )
        assert len(owner_list["data"]) >= 3
        owner_parent_item = next(
            item for item in owner_list["data"] if item.id == parent.id
        )
        collab_parent_item = next(
            item for item in collab_list["data"] if item.id == parent.id
        )
        assert owner_parent_item.can_view_chat is True
        assert owner_parent_item.conversation_id == conv.id
        assert owner_parent_item.result_block_id == "result-1"
        assert collab_parent_item.can_view_chat is False
        assert collab_parent_item.conversation_id is None
        assert collab_parent_item.result is not None
        assert collab_parent_item.result.text == "Initial result"
    finally:
        await Tortoise.close_connections()
