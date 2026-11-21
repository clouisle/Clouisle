"""Chat history hides document/API origins; orchestration history keeps them."""

from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest

from app.api.v1.endpoints import agents
from app.models.agent_run import AgentRun
from app.schemas.response import BusinessError, ResponseCode
from app.services import document_agent_source


class Query:
    def __init__(self, value=None, *, count=0, ids=(), values_result=None):
        self.value = value
        self.count_value = count
        self.ids = list(ids)
        self.values_result = values_result if values_result is not None else []
        self.exclude_calls = []

    def filter(self, *_args, **_kwargs):
        return self

    def exclude(self, *_args, **kwargs):
        self.exclude_calls.append(kwargs)
        return self

    def prefetch_related(self, *_args):
        return self

    def offset(self, _value):
        return self

    def limit(self, _value):
        return self

    def order_by(self, _value):
        return self

    def annotate(self, **_kwargs):
        return self

    def group_by(self, *_args):
        return self

    async def values_list(self, _field, flat=False):
        assert flat is True
        return self.ids

    async def values(self, *_args):
        return self.values_result

    async def first(self):
        return self.value

    async def count(self):
        return self.count_value

    def __await__(self):
        async def resolve():
            return self.value

        return resolve().__await__()


def user():
    return SimpleNamespace(id=uuid4(), is_superuser=False)


def conversation():
    now = datetime.now(UTC)
    return SimpleNamespace(
        id=uuid4(),
        agent_id=uuid4(),
        agent=SimpleNamespace(name="Agent", icon=None),
        user_id=uuid4(),
        title="Chat",
        message_count=1,
        created_at=now,
        updated_at=now,
    )


def _stub_document_source(monkeypatch, value=None):
    monkeypatch.setattr(
        document_agent_source,
        "resolve_document_sources",
        AsyncMock(return_value={}),
    )
    monkeypatch.setattr(
        document_agent_source,
        "resolve_document_source",
        AsyncMock(return_value=value),
    )


@pytest.mark.anyio
async def test_chat_list_excludes_external_ids_before_pagination(monkeypatch):
    conv = conversation()
    hidden_id = uuid4()
    query = Query([conv], count=1, ids=[conv.id, hidden_id])
    monkeypatch.setattr(
        agents,
        "check_agent_access",
        AsyncMock(return_value=SimpleNamespace(name="Agent", icon=None)),
    )
    monkeypatch.setattr(agents.Conversation, "filter", lambda **_kwargs: query)
    helper = AsyncMock(return_value={hidden_id})
    monkeypatch.setattr(agents, "external_conversation_ids", helper)
    _stub_document_source(monkeypatch)

    result = await agents.list_agent_conversations(
        conv.agent_id,
        search=None,
        created_after=None,
        created_before=None,
        sort_by="updated_at",
        exclude_external=True,
        page=1,
        page_size=20,
        current_user=user(),
    )

    helper.assert_awaited_once_with([conv.id, hidden_id])
    assert query.exclude_calls == [{"id__in": [hidden_id]}]
    assert result["data"]["items"][0]["id"] == conv.id
    assert result["data"]["total"] == 1


@pytest.mark.anyio
async def test_orchestration_list_keeps_every_source_by_default(monkeypatch):
    conv = conversation()
    query = Query([conv], count=1, ids=[conv.id])
    monkeypatch.setattr(
        agents,
        "check_agent_access",
        AsyncMock(return_value=SimpleNamespace(name="Agent", icon=None)),
    )
    monkeypatch.setattr(agents.Conversation, "filter", lambda **_kwargs: query)
    helper = AsyncMock(return_value={conv.id})
    monkeypatch.setattr(agents, "external_conversation_ids", helper)
    _stub_document_source(monkeypatch)

    result = await agents.list_agent_conversations(
        conv.agent_id,
        search=None,
        created_after=None,
        created_before=None,
        sort_by="updated_at",
        page=1,
        page_size=20,
        current_user=user(),
    )

    helper.assert_not_awaited()
    assert query.exclude_calls == []
    assert result["data"]["total"] == 1


@pytest.mark.anyio
async def test_chat_detail_rejects_a_hidden_conversation(monkeypatch):
    conv = conversation()
    monkeypatch.setattr(agents.Conversation, "filter", lambda **_kwargs: Query(conv))
    monkeypatch.setattr(
        agents, "is_external_conversation", AsyncMock(return_value=True)
    )
    loader = AsyncMock()
    monkeypatch.setattr(agents, "get_visible_conversation_messages", loader)

    with pytest.raises(BusinessError) as error:
        await agents.get_conversation(
            conv.id, current_user=user(), exclude_external=True
        )

    assert error.value.code == ResponseCode.CONVERSATION_NOT_FOUND
    assert error.value.msg_key == "conversation_not_found"
    assert error.value.status_code == 404
    loader.assert_not_awaited()


@pytest.mark.anyio
async def test_orchestration_detail_never_applies_the_chat_gate(monkeypatch):
    conv = conversation()
    message = SimpleNamespace(
        id=uuid4(), parent_id=None, round_id=None, is_round_canonical=True
    )
    monkeypatch.setattr(agents.Conversation, "filter", lambda **_kwargs: Query(conv))
    gate = AsyncMock(side_effect=AssertionError("chat-only gate"))
    monkeypatch.setattr(agents, "is_external_conversation", gate)
    monkeypatch.setattr(
        agents,
        "get_visible_conversation_messages",
        AsyncMock(return_value=[message]),
    )
    monkeypatch.setattr(
        agents,
        "build_message_round_payloads",
        AsyncMock(return_value=[{"id": message.id}]),
    )
    monkeypatch.setattr(
        agents.Message, "filter", Mock(return_value=Query(values_result=[]))
    )
    monkeypatch.setattr(
        agents.ConversationOut,
        "model_validate",
        Mock(return_value=SimpleNamespace(model_dump=lambda: {"id": conv.id})),
    )
    monkeypatch.setattr(AgentRun, "filter", lambda **_kwargs: Query(None))
    _stub_document_source(monkeypatch)

    result = await agents.get_conversation(conv.id, current_user=user())

    gate.assert_not_awaited()
    assert result["data"]["messages"][0]["id"] == message.id


@pytest.mark.anyio
async def test_chat_list_without_hidden_ids_skips_exclusion(monkeypatch):
    conv = conversation()
    query = Query([conv], count=1, ids=[conv.id])
    monkeypatch.setattr(
        agents,
        "check_agent_access",
        AsyncMock(return_value=SimpleNamespace(name="Agent", icon=None)),
    )
    monkeypatch.setattr(agents.Conversation, "filter", lambda **_kwargs: query)
    monkeypatch.setattr(
        agents, "external_conversation_ids", AsyncMock(return_value=set())
    )
    _stub_document_source(monkeypatch)

    result = await agents.list_agent_conversations(
        conv.agent_id,
        exclude_external=True,
        search=None,
        created_after=None,
        created_before=None,
        sort_by="updated_at",
        page=1,
        page_size=20,
        current_user=user(),
    )

    assert query.exclude_calls == []
    assert result["data"]["total"] == 1
