"""Web chat submission contract tests against an isolated real ORM."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest
import pytest_asyncio
from tortoise.context import TortoiseContext

from app.models.agent import Agent, AgentStatus, AgentVisibility, Conversation, Message
from app.models.agent_run import AgentRun, AgentRunMode, AgentRunStatus
from app.models.asset import (
    Asset,
    AssetScopeRef,
    AssetScopeType,
    AssetSource,
    MessageAsset,
)
from app.models.user import Team, User
from app.schemas.agent import ChatRequest
from app.services import agent_submission


class FakeAPIKey:
    def __init__(self, agents):
        self.id = uuid4()
        self.agents = agents


@pytest_asyncio.fixture
async def db():
    async with TortoiseContext() as context:
        await context.init(
            db_url="sqlite://:memory:", modules={"models": ["app.models"]}
        )
        await context.generate_schemas()
        yield


@pytest_asyncio.fixture
async def world(db, monkeypatch):
    user = await User.create(
        id=uuid4(),
        username="chatter",
        email="chatter@example.test",
        hashed_password="unused",
        is_active=True,
    )
    team = await Team.create(id=uuid4(), name="Chat team")
    agent = await Agent.create(
        id=uuid4(),
        name="Chat agent",
        team=team,
        created_by=user,
        status=AgentStatus.PUBLISHED,
        visibility=AgentVisibility.TEAM,
    )
    from app.models.user import TeamMember

    await TeamMember.create(team=team, user=user, role="member")

    published = []
    monkeypatch.setattr(agent_submission, "_publish", _recording_publish(published))
    return SimpleNamespace(user=user, team=team, agent=agent, published=published)


def _recording_publish(published):
    async def publish(run, payload, *, queue=None):
        published.append((run.id, payload))
        run.celery_task_id = str(run.id)
        await run.save(update_fields=["celery_task_id"])

    return publish


@pytest.mark.asyncio
async def test_multi_turn_continues_the_same_conversation(world):
    first = await agent_submission.submit_chat_run(
        world.agent.id,
        ChatRequest(message="first"),
        (world.user, None),
        mode=AgentRunMode.SEND,
    )
    second = await agent_submission.submit_chat_run(
        world.agent.id,
        ChatRequest(message="second", conversation_id=first.conversation_id),
        (world.user, None),
        mode=AgentRunMode.SEND,
    )

    assert first.conversation_id == second.conversation_id
    assert await Conversation.all().count() == 1
    assert await AgentRun.all().count() == 2
    assert len(world.published) == 2
    assert (
        await Message.filter(conversation_id=first.conversation_id, role="user").count()
        == 2
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("field", "filename", "mime_type"),
    [("images", "photo.png", "image/png"), ("file_urls", "report.txt", "text/plain")],
)
async def test_submission_persists_attachment_ids_in_message_and_payload(
    world, field, filename, mime_type
):
    asset = await Asset.create(
        team=world.team,
        created_by=world.user,
        storage_key=f"agent-attachments/{filename}",
        original_filename=filename,
        display_filename=filename,
        content_type=mime_type,
        size=12,
        checksum="a" * 64,
        source=AssetSource.UPLOAD,
    )
    request = ChatRequest.model_validate(
        {
            "message": "",
            field: [
                {
                    "asset_id": str(asset.id),
                    "url": f"/api/v1/upload/files/{asset.storage_key}",
                    "filename": filename,
                    "mime_type": mime_type,
                    "size": asset.size,
                }
            ],
        }
    )

    submission = await agent_submission.submit_chat_run(
        world.agent.id, request, (world.user, None)
    )

    message = await Message.get(id=submission.user_message_id)
    run = await AgentRun.get(id=submission.run_id)
    binding = await AssetScopeRef.get(
        scope_type=AssetScopeType.CONVERSATION,
        scope_id=submission.conversation_id,
        asset_id=asset.id,
    )
    attachments = getattr(message, field)
    assert attachments[0]["asset_id"] == str(asset.id)
    assert attachments[0]["asset_ref"] == binding.ref
    assert await MessageAsset.filter(
        message_id=message.id, asset_id=asset.id, role="attachment"
    ).exists()
    assert run.worker_payload is not None
    assert run.worker_payload["source_message_id"] == str(
        submission.user_message_id
    )
    assert run.source_message_id == submission.user_message_id
    assert run.worker_payload[field] == attachments
    assert world.published[0][1][field] == attachments


@pytest.mark.asyncio
async def test_submission_persists_history_round_ids_in_payload(world):
    round_id = str(uuid4())
    request = ChatRequest.model_validate(
        {
            "message": "follow-up",
            "history_override": [
                {"role": "assistant", "content": "prior reply", "round_id": round_id}
            ],
        }
    )

    submission = await agent_submission.submit_chat_run(
        world.agent.id, request, (world.user, None)
    )

    run = await AgentRun.get(id=submission.run_id)
    assert run.worker_payload is not None
    history = run.worker_payload["history_override"]
    assert history[0]["round_id"] == round_id
    assert "reasoning_content" not in history[0]
    assert world.published[0][1]["history_override"] == history


@pytest.mark.asyncio
async def test_api_key_without_agent_access_creates_no_run(world):
    from app.schemas.response import BusinessError

    other_agent = await Agent.create(
        id=uuid4(),
        name="Other agent",
        team=world.team,
        created_by=world.user,
        status=AgentStatus.PUBLISHED,
        visibility=AgentVisibility.TEAM,
    )
    key = FakeAPIKey(agents=SimpleNamespace(all=_granting_only(other_agent)))

    with pytest.raises(BusinessError):
        await agent_submission.submit_chat_run(
            world.agent.id,
            ChatRequest(message="hello"),
            (world.user, key),
            mode=AgentRunMode.SEND,
        )

    assert await AgentRun.all().count() == 0
    assert await Message.all().count() == 0
    assert world.published == []


def _granting_only(agent):
    async def granted():
        return [agent]

    return granted


@pytest.mark.asyncio
async def test_deferred_dispatch_publishes_nothing_until_asked(world):
    submission = await agent_submission.submit_chat_run(
        world.agent.id,
        ChatRequest(message="hello"),
        (world.user, None),
        mode=AgentRunMode.SEND,
        defer_dispatch=True,
    )
    assert world.published == []
    queued = await AgentRun.get(id=submission.run_id)
    assert queued.status == AgentRunStatus.QUEUED

    await submission.dispatch()
    assert len(world.published) == 1
    dispatched = await AgentRun.get(id=submission.run_id)
    assert dispatched.celery_task_id == str(submission.run_id)


@pytest.mark.asyncio
async def test_mode_defaults_to_send(world):
    submission = await agent_submission.submit_chat_run(
        world.agent.id,
        ChatRequest(message="hello"),
        (world.user, None),
        defer_dispatch=True,
    )
    submitted = await AgentRun.get(id=submission.run_id)
    assert submitted.mode == AgentRunMode.SEND


@pytest.mark.asyncio
async def test_submission_dispatch_publishes_once(world):
    submission = await agent_submission.submit_chat_run(
        world.agent.id,
        ChatRequest(message="hello"),
        (world.user, None),
        defer_dispatch=True,
    )

    await submission.dispatch()
    await submission.dispatch()

    assert len(world.published) == 1
    assert world.published[0][0] == submission.run_id


def test_split_run_auth_accepts_a_direct_user():
    user = SimpleNamespace(id=uuid4())

    assert agent_submission._split_run_auth(user) == (user, None)


@pytest.mark.asyncio
async def test_publish_without_broker_task_id_does_not_save_run(monkeypatch):

    run = SimpleNamespace(id=uuid4(), save=AsyncMock())
    task = SimpleNamespace(apply_async=MagicMock(return_value=SimpleNamespace(id="")))
    monkeypatch.setattr("app.tasks.agent.run_agent_task", task)

    await agent_submission._publish(run, {"run_id": str(run.id)})

    run.save.assert_not_awaited()


@pytest.mark.asyncio
async def test_submit_marks_queued_run_failed_when_dispatch_raises(world, monkeypatch):
    from app.models.agent_run import AgentRunStatus
    from app.services import agent_run_store

    async def fail_publish(*_args, **_kwargs):
        raise RuntimeError("broker unavailable")

    transition = AsyncMock()
    monkeypatch.setattr(agent_submission, "_publish", fail_publish)
    monkeypatch.setattr(agent_run_store, "transition_run_if_status", transition)

    with pytest.raises(RuntimeError, match="broker unavailable"):
        await agent_submission.submit_chat_run(
            world.agent.id,
            ChatRequest(message="hello"),
            (world.user, None),
        )

    assert transition.await_args.args[1:3] == (
        AgentRunStatus.QUEUED,
        AgentRunStatus.FAILED,
    )
    assert transition.await_args.kwargs["error_code"] == "enqueue_failed"


@pytest.mark.asyncio
async def test_api_key_submission_binds_run_and_payload_identity(world):
    """The durable run and worker payload both carry the authenticating key."""
    key = FakeAPIKey(agents=SimpleNamespace(all=_granting_only(world.agent)))

    submission = await agent_submission.submit_chat_run(
        world.agent.id,
        ChatRequest(message="hello"),
        (world.user, key),
        mode=AgentRunMode.SEND,
        defer_dispatch=True,
    )

    run = await AgentRun.get(id=submission.run_id)
    assert run.api_key_id == key.id
    payload = run.worker_payload
    assert payload["api_key_id"] == str(key.id)
    # Server-derived origin: a client cannot replace it with a different one.
    assert payload["tool_entrypoint"] == "api_key"
    assert payload["tool_entrypoint_id"] == str(key.id)
    assert world.published == []


@pytest.mark.asyncio
async def test_dispatch_run_forwards_payload_celery_queue(world, monkeypatch):
    from app.tasks import agent as agent_tasks

    submission = await agent_submission.submit_chat_run(
        world.agent.id,
        ChatRequest(message="route me"),
        (world.user, None),
        mode=AgentRunMode.SEND,
        defer_dispatch=True,
    )
    submission.payload["celery_queue"] = "bot_coordinator"

    apply_async = MagicMock(return_value=SimpleNamespace(id="task-q-1"))
    monkeypatch.setattr(agent_tasks.run_agent_task, "apply_async", apply_async)
    monkeypatch.undo()
    # Re-apply only apply_async patch so the real _publish runs.
    monkeypatch.setattr(agent_tasks.run_agent_task, "apply_async", apply_async)

    await agent_submission.dispatch_run(submission.payload, submission.run)

    apply_async.assert_called_once_with(
        args=(submission.payload,),
        task_id=str(submission.run.id),
        queue="bot_coordinator",
    )
    assert submission.run.celery_task_id == "task-q-1"
