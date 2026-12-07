"""Conversation provenance decides what Chat history may hide."""

from datetime import UTC, datetime
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest
from tortoise import Tortoise

from app.models.agent import Agent, Conversation
from app.models.agent_run import AgentRun, AgentRunMode
from app.models.user import Team, User
from app.services import conversation_origin


@pytest.mark.parametrize(
    ("run", "expected"),
    [
        ({"api_key_id": uuid4()}, True),
        ({"mode": AgentRunMode.NON_STREAM}, True),
        ({"mode": AgentRunMode.NON_STREAM.value}, True),
        (
            {"worker_payload": {"api_key_id": str(uuid4())}},
            True,
        ),
        (
            {
                "worker_payload": {
                    "tool_entrypoint": "api_key",
                    "tool_entrypoint_id": "key-1",
                }
            },
            True,
        ),
        (
            {
                "worker_payload": (
                    '{"tool_entrypoint": "api_key", "tool_entrypoint_id": "key-1"}'
                )
            },
            True,
        ),
        (
            {"worker_payload": {"tool_entrypoint": "api_key"}},
            False,
        ),
        (
            {"worker_payload": {"document_task_id": str(uuid4())}},
            True,
        ),
        ({"worker_payload": {"tool_entrypoint": "chat"}}, False),
        (
            {"mode": "send", "worker_payload": {"tool_entrypoint": "feishu_channel"}},
            False,
        ),
        ({"worker_payload": "not-json"}, False),
        ({}, False),
    ],
)
def test_run_is_external_uses_durable_evidence(run, expected):
    assert conversation_origin.run_is_external(run) is expected


@pytest.mark.anyio
async def test_document_tasks_and_external_first_runs_are_hidden(monkeypatch):
    document_id = uuid4()
    api_id = uuid4()
    chat_id = uuid4()
    unknown_id = uuid4()
    mixed_id = uuid4()
    documents = AsyncMock(return_value={document_id})
    unknown = AsyncMock(return_value={unknown_id})
    first_runs = AsyncMock(
        return_value={
            api_id: [{"api_key_id": uuid4()}],
            chat_id: [{"worker_payload": {"tool_entrypoint": "chat"}}],
            mixed_id: [
                {"mode": AgentRunMode.NON_STREAM.value},
                {"worker_payload": {"tool_entrypoint": "chat"}},
            ],
        }
    )
    monkeypatch.setattr(
        conversation_origin, "_document_task_conversation_ids", documents
    )
    monkeypatch.setattr(conversation_origin, "_runs_without_submitted_at", unknown)
    monkeypatch.setattr(conversation_origin, "_first_runs_by_conversation", first_runs)

    hidden = await conversation_origin.external_conversation_ids(
        [document_id, api_id, chat_id, unknown_id, mixed_id]
    )

    assert hidden == {document_id, api_id}
    # Orderless conversations (NULL submitted_at) are never classified.
    assert first_runs.await_args.args[0] == {document_id, api_id, chat_id, mixed_id}


@pytest.mark.anyio
async def test_empty_input_does_not_query(monkeypatch):
    calls = Mock()
    monkeypatch.setattr(conversation_origin, "_document_task_conversation_ids", calls)

    assert await conversation_origin.external_conversation_ids([]) == set()
    calls.assert_not_called()


class _RunQuery:
    def __init__(self, *, grouped=None, runs=None):
        self.grouped = grouped
        self.runs = runs
        self.annotated = False

    def annotate(self, **_kwargs):
        self.annotated = True
        return self

    def group_by(self, *_fields):
        return self

    async def values(self, *_fields):
        return self.grouped if self.annotated else self.runs


@pytest.mark.anyio
async def test_first_run_rows_keep_only_the_earliest_run(monkeypatch):
    conversation_id = uuid4()
    other_id = uuid4()
    first = datetime(2026, 1, 1, tzinfo=UTC)
    later = datetime(2026, 1, 2, tzinfo=UTC)
    grouped = _RunQuery(
        grouped=[
            {"conversation_id": conversation_id, "first_submitted_at": first},
            {"conversation_id": other_id, "first_submitted_at": first},
        ]
    )
    runs = _RunQuery(
        runs=[
            {
                "conversation_id": conversation_id,
                "submitted_at": first,
                "api_key_id": uuid4(),
            },
            {
                "conversation_id": conversation_id,
                "submitted_at": later,
                "api_key_id": None,
            },
            {
                "conversation_id": other_id,
                "submitted_at": first,
                "api_key_id": None,
                "worker_payload": {"tool_entrypoint": "chat"},
            },
        ]
    )
    monkeypatch.setattr(
        conversation_origin.AgentRun,
        "filter",
        Mock(side_effect=[grouped, runs]),
    )

    first_runs = await conversation_origin._first_runs_by_conversation(
        {conversation_id, other_id}
    )

    assert first_runs[conversation_id] == [
        {
            "conversation_id": conversation_id,
            "submitted_at": first,
            "api_key_id": runs.runs[0]["api_key_id"],
        }
    ]
    assert first_runs[other_id][0]["worker_payload"] == {"tool_entrypoint": "chat"}


class _FlatQuery:
    def __init__(self, rows):
        self.rows = rows

    async def values_list(self, _field, flat=False):
        assert flat is True
        return self.rows


@pytest.mark.anyio
async def test_document_task_rows_ignore_null_conversation_links(monkeypatch):
    conversation_id = uuid4()
    monkeypatch.setattr(
        conversation_origin.ProjectDocumentAgentTask,
        "filter",
        Mock(return_value=_FlatQuery([conversation_id, None])),
    )

    assert await conversation_origin._document_task_conversation_ids(
        {conversation_id}
    ) == {conversation_id}


@pytest.mark.anyio
async def test_unordered_runs_are_reported_per_conversation(monkeypatch):
    conversation_id = uuid4()
    monkeypatch.setattr(
        conversation_origin.AgentRun,
        "filter",
        Mock(return_value=_FlatQuery([conversation_id])),
    )

    assert await conversation_origin._runs_without_submitted_at({conversation_id}) == {
        conversation_id
    }


@pytest.mark.anyio
async def test_first_run_lookup_without_ids_or_timestamps_is_empty(monkeypatch):
    calls = Mock()
    monkeypatch.setattr(conversation_origin.AgentRun, "filter", calls)

    assert await conversation_origin._first_runs_by_conversation(set()) == {}
    calls.assert_not_called()

    monkeypatch.setattr(
        conversation_origin.AgentRun,
        "filter",
        Mock(
            return_value=_RunQuery(
                grouped=[
                    {
                        "conversation_id": uuid4(),
                        "first_submitted_at": None,
                    }
                ]
            )
        ),
    )

    assert await conversation_origin._first_runs_by_conversation({uuid4()}) == {}


@pytest.mark.anyio
async def test_is_external_conversation_wraps_the_batch_lookup(monkeypatch):
    conversation_id = uuid4()
    lookup = AsyncMock(return_value={conversation_id})
    monkeypatch.setattr(conversation_origin, "external_conversation_ids", lookup)

    assert await conversation_origin.is_external_conversation(conversation_id) is True
    assert await conversation_origin.is_external_conversation(uuid4()) is False


def test_timestamp_key_normalizes_naive_and_non_datetime_values():
    naive = datetime(2026, 1, 1)
    aware = datetime(2026, 1, 1, tzinfo=UTC)

    assert conversation_origin._timestamp_key(naive) == aware
    assert conversation_origin._timestamp_key(aware) == aware
    assert conversation_origin._timestamp_key("not-a-time") == "not-a-time"


@pytest.mark.anyio
async def test_real_orm_classifies_first_run_and_preserves_unclassified_history():
    await Tortoise.init(db_url="sqlite://:memory:", modules={"models": ["app.models"]})
    try:
        await Tortoise.generate_schemas()
        user = await User.create(
            username="origin-test", email="origin@example.com", hashed_password="x"
        )
        team = await Team.create(name="origin-test")
        agent = await Agent.create(name="origin-test", team=team)
        api = await Conversation.create(agent=agent, user=user)
        chat = await Conversation.create(agent=agent, user=user)
        old = await Conversation.create(agent=agent, user=user)
        now = datetime.now(UTC)
        await AgentRun.create(
            agent=agent,
            user=user,
            conversation=api,
            mode=AgentRunMode.SEND,
            submitted_at=now,
            api_key_id=uuid4(),
        )
        await AgentRun.create(
            agent=agent,
            user=user,
            conversation=chat,
            mode=AgentRunMode.SEND,
            submitted_at=now,
        )
        assert await conversation_origin.external_conversation_ids(
            [api.id, chat.id, old.id]
        ) == {api.id}
    finally:
        await Tortoise.close_connections()
