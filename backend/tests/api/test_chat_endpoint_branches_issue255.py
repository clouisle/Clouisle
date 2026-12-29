from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest

from app.api.v1.endpoints import chat
from app.models.agent import (
    AgentVisibility,
    MessageRole,
    MessageRoundRole,
    MessageRoundStatus,
)
from app.models.agent_run import AgentRunStatus
from app.schemas.response import BusinessError
from app.schemas.agent import RunAnswerCreate


def _query_with_first(value):
    query = MagicMock()
    query.prefetch_related.return_value.first = AsyncMock(return_value=value)
    return query


def test_extracts_provider_error_and_preserves_malformed_payload():
    provider_error = Exception(
        "request failed - {'error': {'message': 'provider unavailable'}}"
    )
    malformed_error = Exception("request failed - not-a-payload")

    assert chat._extract_llm_error_message(provider_error) == "provider unavailable"
    assert chat._extract_llm_error_message(malformed_error) == str(malformed_error)


def test_formats_empty_and_nonempty_llm_errors(monkeypatch):
    translate = MagicMock(side_effect=lambda key, **kwargs: (key, kwargs))
    monkeypatch.setattr(chat, "t", translate)

    assert chat._format_llm_error_message(Exception()) == ("model_call_failed", {})
    assert chat._format_llm_error_message(Exception("bad request")) == (
        "model_service_request_failed",
        {"message": "bad request"},
    )


@pytest.mark.asyncio
async def test_get_public_agent_requires_user_and_rejects_private_noncreator(
    monkeypatch,
):
    with pytest.raises(BusinessError):
        await chat.get_public_agent(uuid4())

    user = SimpleNamespace(id=uuid4(), is_superuser=False)
    agent = SimpleNamespace(
        visibility=AgentVisibility.PRIVATE,
        created_by=SimpleNamespace(id=uuid4()),
        team_id=uuid4(),
    )
    monkeypatch.setattr(
        chat.Agent, "filter", MagicMock(return_value=_query_with_first(agent))
    )

    with pytest.raises(BusinessError):
        await chat.get_public_agent(uuid4(), user)


@pytest.mark.asyncio
async def test_get_public_agent_allows_team_member_for_ownerless_private_agent(
    monkeypatch,
):
    user = SimpleNamespace(id=uuid4(), is_superuser=False)
    agent = SimpleNamespace(
        visibility=AgentVisibility.PRIVATE,
        created_by=None,
        team_id=uuid4(),
    )
    monkeypatch.setattr(
        chat.Agent, "filter", MagicMock(return_value=_query_with_first(agent))
    )
    member_query = MagicMock()
    member_query.exists = AsyncMock(return_value=True)
    monkeypatch.setattr(chat.TeamMember, "filter", MagicMock(return_value=member_query))

    assert await chat.get_public_agent(uuid4(), user) is agent


@pytest.mark.asyncio
async def test_build_round_steps_map_groups_only_steps_with_round_ids(monkeypatch):
    round_id = uuid4()
    canonical = SimpleNamespace(
        round_id=round_id,
        is_round_canonical=True,
        conversation_id=uuid4(),
    )
    step = SimpleNamespace(
        id=uuid4(),
        role=MessageRole.TOOL,
        content="result",
        tool_calls=None,
        tool_call_id="call-1",
        tool_name="search",
        reasoning_content=None,
        model_used=None,
        token_usage=None,
        duration_ms=4,
        is_manually_stopped=False,
        rag_context=None,
        created_at=None,
        round_id=round_id,
        round_index=1,
        round_role=MessageRoundRole.TOOL_RESULT,
        is_round_canonical=False,
        iteration_index=1,
        round_status=None,
    )
    orphan = SimpleNamespace(**{**vars(step), "round_id": None})
    query = MagicMock()
    query.order_by.return_value.all = AsyncMock(return_value=[step, orphan])
    monkeypatch.setattr(chat.Message, "filter", MagicMock(return_value=query))

    grouped = await chat.build_round_steps_map([canonical])

    assert grouped[round_id] == [
        {
            "id": step.id,
            "role": "tool",
            "content": "result",
            "tool_calls": None,
            "tool_call_id": "call-1",
            "tool_name": "search",
            "reasoning_content": None,
            "model_used": None,
            "token_usage": None,
            "duration_ms": 4,
            "is_manually_stopped": False,
            "rag_context": None,
            "created_at": None,
            "round_id": round_id,
            "round_index": 1,
            "round_role": "tool_result",
            "is_round_canonical": False,
            "iteration_index": 1,
            "round_status": None,
        }
    ]


@pytest.mark.asyncio
async def test_build_round_steps_map_skips_query_without_canonical_rounds(monkeypatch):
    message_filter = MagicMock()
    monkeypatch.setattr(chat.Message, "filter", message_filter)

    assert await chat.build_round_steps_map([]) == {}
    message_filter.assert_not_called()


@pytest.mark.asyncio
async def test_build_message_round_payloads_skips_steps_and_attaches_them(monkeypatch):
    round_id = uuid4()
    user_message = SimpleNamespace(
        round_id=round_id,
        round_role=MessageRoundRole.USER_INPUT,
        is_round_canonical=True,
    )
    step_message = SimpleNamespace(round_id=round_id, is_round_canonical=False)
    final_message = SimpleNamespace(
        id=uuid4(),
        round_id=round_id,
        round_role=MessageRoundRole.ASSISTANT_FINAL,
        is_round_canonical=True,
    )
    monkeypatch.setattr(
        chat,
        "build_round_steps_map",
        AsyncMock(return_value={round_id: [{"content": "tool result"}]}),
    )
    query = MagicMock()
    query.annotate.return_value = query
    query.values = AsyncMock(return_value=[])
    monkeypatch.setattr(chat._AgentRunModel, "filter", MagicMock(return_value=query))
    validated = MagicMock()
    validated.model_dump.side_effect = [{"role": "user"}, {"role": "assistant"}]
    monkeypatch.setattr(
        chat.MessageOut, "model_validate", MagicMock(return_value=validated)
    )

    payloads = await chat.build_message_round_payloads(
        [user_message, step_message, final_message]
    )

    assert payloads == [
        {"role": "user"},
        {"role": "assistant", "steps": [{"content": "tool result"}]},
    ]


@pytest.mark.asyncio
async def test_history_attaches_only_events_bound_to_visible_message_and_round(
    monkeypatch,
):
    round_id, message_id = uuid4(), uuid4()
    final = SimpleNamespace(
        id=message_id,
        round_id=round_id,
        round_role=MessageRoundRole.ASSISTANT_FINAL,
        is_round_canonical=True,
    )
    monkeypatch.setattr(
        chat, "build_round_steps_map", AsyncMock(return_value={round_id: []})
    )
    validated = MagicMock()
    validated.model_dump.return_value = {"id": message_id}
    monkeypatch.setattr(
        chat.MessageOut, "model_validate", MagicMock(return_value=validated)
    )
    valid = {
        "message_id": str(message_id),
        "round_id": str(round_id),
        "timestamp": "2026-01-01T00:00:00Z",
        "payload": {"stage": "micro"},
    }
    stale = {**valid, "round_id": str(uuid4())}
    query = MagicMock()
    query.annotate.return_value = query
    query.values = AsyncMock(
        return_value=[
            {
                "canonical_message_id": message_id,
                "active_round_id": round_id,
                "compression_events": [valid, stale],
            }
        ]
    )
    monkeypatch.setattr(chat._AgentRunModel, "filter", MagicMock(return_value=query))
    result = await chat.build_message_round_payloads([final])
    assert result[0]["compression_events"] == [valid]


@pytest.mark.asyncio
async def test_persist_partial_round_error_uses_fallback_and_saves(monkeypatch):
    message = SimpleNamespace(
        conversation_id=uuid4(),
        round_id=uuid4(),
        save=AsyncMock(),
    )
    monkeypatch.setattr(
        chat, "round_has_persisted_trace", AsyncMock(return_value=False)
    )
    monkeypatch.setattr(chat, "now_utc", MagicMock(return_value="now"))
    monkeypatch.setattr(chat.time, "time", MagicMock(return_value=12.0))

    persisted = await chat.persist_partial_round_error(
        message,
        content="",
        reasoning="reasoning",
        model_used="model",
        start_time=10.0,
        first_token_time=10.5,
        fallback_content="request failed",
    )

    assert persisted is True
    assert message.content == "request failed"
    assert message.reasoning_content == "reasoning"
    assert message.duration_ms == 2000
    assert message.first_token_ms == 500
    assert message.round_status == MessageRoundStatus.ERROR
    message.save.assert_awaited_once()


@pytest.mark.asyncio
async def test_persist_partial_round_error_skips_empty_untraced_round(monkeypatch):
    message = SimpleNamespace(round_id=uuid4())
    monkeypatch.setattr(
        chat, "round_has_persisted_trace", AsyncMock(return_value=False)
    )

    assert not await chat.persist_partial_round_error(
        message,
        content="",
        reasoning="",
        model_used=None,
        start_time=0,
    )


@pytest.mark.asyncio
async def test_post_run_answer_forwards_explicit_skip(monkeypatch):
    agent_id = uuid4()
    run_id = uuid4()
    original = SimpleNamespace(status=AgentRunStatus.WAITING)
    resumed = SimpleNamespace(id=run_id, worker_payload={})
    submit = AsyncMock(return_value=resumed)
    current_user = SimpleNamespace(id=uuid4())
    monkeypatch.setattr(
        chat, "_split_run_auth", MagicMock(return_value=(current_user, None))
    )
    monkeypatch.setattr(chat.deps, "check_api_key_agent_access", AsyncMock())
    monkeypatch.setattr(chat, "_load_owned_run", AsyncMock(return_value=original))
    from app.services import agent_run_store
    from app.tasks.agent import run_agent_task

    monkeypatch.setattr(agent_run_store, "submit_user_answers", submit)
    monkeypatch.setattr(
        run_agent_task,
        "apply_async",
        MagicMock(return_value=SimpleNamespace(id=None)),
    )
    monkeypatch.setattr(
        chat, "_run_to_out", MagicMock(return_value={"id": str(run_id)})
    )
    monkeypatch.setattr(chat, "success", lambda *, data: {"data": data})

    result = await chat.post_run_answer(
        agent_id,
        run_id,
        RunAnswerCreate(tool_call_id="call-1", answers={}, skipped=True),
        auth_result=(current_user, None),
    )

    submit.assert_awaited_once_with(
        run_id,
        tool_call_id="call-1",
        answers={},
        skipped=True,
    )
    assert result == {"data": {"id": str(run_id)}}


@pytest.mark.asyncio
async def test_load_owned_run_allows_superuser_to_access_any_conversation(monkeypatch):
    agent_id = uuid4()
    run_id = uuid4()
    conv_id = uuid4()
    run = SimpleNamespace(id=run_id, agent_id=agent_id, conversation_id=conv_id)
    conv = SimpleNamespace(id=conv_id)

    from app.models.agent_run import AgentRun
    from app.models.agent import Conversation as _Conv

    monkeypatch.setattr(AgentRun, "get_or_none", AsyncMock(return_value=run))
    monkeypatch.setattr(_Conv, "get_or_none", AsyncMock(return_value=conv))

    superuser = SimpleNamespace(id=uuid4(), is_superuser=True)
    loaded = await chat._load_owned_run(agent_id, run_id, superuser)

    assert loaded is run
    _Conv.get_or_none.assert_awaited_once_with(id=conv_id)


@pytest.mark.asyncio
async def test_post_run_answer_rejects_non_waiting_and_wrong_tool(monkeypatch):
    from app.services import agent_run_store

    agent_id = uuid4()
    run_id = uuid4()
    current_user = SimpleNamespace(id=uuid4())
    monkeypatch.setattr(chat.deps, "check_api_key_agent_access", AsyncMock())
    monkeypatch.setattr(
        chat, "_split_run_auth", MagicMock(return_value=(current_user, None))
    )

    for status, expected_msg_key in (
        (AgentRunStatus.RUNNING, "run_not_waiting_for_answers"),
        (AgentRunStatus.WAITING, "pending_interaction_mismatch"),
    ):
        monkeypatch.setattr(
            chat,
            "_load_owned_run",
            AsyncMock(return_value=SimpleNamespace(status=status)),
        )
        monkeypatch.setattr(
            agent_run_store, "submit_user_answers", AsyncMock(return_value=None)
        )

        with pytest.raises(BusinessError) as exc_info:
            await chat.post_run_answer(
                agent_id,
                run_id,
                RunAnswerCreate(tool_call_id="call-1", answers={}),
                auth_result=(current_user, None),
            )

        assert exc_info.value.status_code == 409
        assert exc_info.value.msg_key == expected_msg_key


@pytest.mark.asyncio
async def test_post_run_answer_enqueue_failure_publishes_terminal_events(monkeypatch):
    from app.services import agent_run_stream, agent_run_store
    from app.tasks.agent import run_agent_task

    agent_id = uuid4()
    run_id = uuid4()
    current_user = SimpleNamespace(id=uuid4())
    original = SimpleNamespace(status=AgentRunStatus.WAITING)
    resumed = SimpleNamespace(worker_payload=None)
    stream = SimpleNamespace(seed_sequence=AsyncMock(), publish=AsyncMock())
    monkeypatch.setattr(chat.deps, "check_api_key_agent_access", AsyncMock())
    monkeypatch.setattr(chat, "_load_owned_run", AsyncMock(return_value=original))
    monkeypatch.setattr(
        agent_run_store, "submit_user_answers", AsyncMock(return_value=resumed)
    )
    monkeypatch.setattr(
        run_agent_task,
        "apply_async",
        MagicMock(side_effect=RuntimeError("broker down")),
    )
    monkeypatch.setattr(
        agent_run_store,
        "transition_run_if_status",
        AsyncMock(return_value=resumed),
    )
    monkeypatch.setattr(agent_run_stream, "AgentRunStream", lambda _run_id: stream)
    monkeypatch.setattr(chat, "_run_to_out", lambda run: run)
    monkeypatch.setattr(chat, "success", lambda *, data: {"data": data})

    with pytest.raises(RuntimeError, match="run resume payload is missing"):
        await chat.post_run_answer(
            agent_id,
            run_id,
            RunAnswerCreate(tool_call_id="call-1", answers={}),
            auth_result=(current_user, None),
        )

    assert [call.args for call in stream.publish.await_args_list] == [
        ("error", {"code": "enqueue_failed", "msg": "Unable to resume run"}),
        ("run_end", {"status": "failed"}),
    ]


@pytest.mark.asyncio
async def test_post_run_answer_enqueue_failure_skips_events_after_lost_transition(
    monkeypatch,
):
    from app.services import agent_run_stream, agent_run_store
    from app.tasks.agent import run_agent_task

    agent_id = uuid4()
    run_id = uuid4()
    current_user = SimpleNamespace(id=uuid4())
    original = SimpleNamespace(status=AgentRunStatus.WAITING)
    resumed = SimpleNamespace(id=run_id, worker_payload={})
    stream_factory = MagicMock()
    monkeypatch.setattr(chat.deps, "check_api_key_agent_access", AsyncMock())
    monkeypatch.setattr(chat, "_load_owned_run", AsyncMock(return_value=original))
    monkeypatch.setattr(
        agent_run_store, "submit_user_answers", AsyncMock(return_value=resumed)
    )
    monkeypatch.setattr(
        run_agent_task,
        "apply_async",
        MagicMock(side_effect=RuntimeError("broker down")),
    )
    monkeypatch.setattr(
        agent_run_store,
        "transition_run_if_status",
        AsyncMock(return_value=None),
    )
    monkeypatch.setattr(agent_run_stream, "AgentRunStream", stream_factory)

    with pytest.raises(RuntimeError, match="broker down"):
        await chat.post_run_answer(
            agent_id,
            run_id,
            RunAnswerCreate(tool_call_id="call-1", answers={}),
            auth_result=(current_user, None),
        )

    stream_factory.assert_not_called()


def _patch_run_route(monkeypatch, run):
    current_user = SimpleNamespace(id=uuid4())
    monkeypatch.setattr(chat.deps, "check_api_key_agent_access", AsyncMock())
    monkeypatch.setattr(chat, "_load_owned_run", AsyncMock(return_value=run))
    monkeypatch.setattr(chat, "_run_to_out", lambda value: value)
    monkeypatch.setattr(chat, "success", lambda *, data: {"data": data})
    return current_user


@pytest.mark.asyncio
async def test_stop_run_waiting_success_publishes_run_end(monkeypatch):
    from app.services import agent_run_stream, agent_run_store

    run_id = uuid4()
    stopped = SimpleNamespace(status=AgentRunStatus.STOPPED)
    current_user = _patch_run_route(
        monkeypatch, SimpleNamespace(status=AgentRunStatus.WAITING)
    )
    stream = SimpleNamespace(seed_sequence=AsyncMock(), publish=AsyncMock())
    monkeypatch.setattr(
        agent_run_store, "stop_waiting_run", AsyncMock(return_value=stopped)
    )
    monkeypatch.setattr(agent_run_stream, "AgentRunStream", lambda _run_id: stream)

    result = await chat.stop_run(uuid4(), run_id, auth_result=(current_user, None))

    assert result == {"data": stopped}
    stream.publish.assert_awaited_once_with("run_end", {"status": "stopped"})


@pytest.mark.asyncio
async def test_stop_run_waiting_race_reloads_terminal_run(monkeypatch):
    from app.services import agent_run_store

    run_id = uuid4()
    terminal = SimpleNamespace(status=AgentRunStatus.COMPLETED)
    current_user = _patch_run_route(
        monkeypatch, SimpleNamespace(status=AgentRunStatus.WAITING)
    )
    monkeypatch.setattr(
        agent_run_store, "stop_waiting_run", AsyncMock(return_value=None)
    )
    monkeypatch.setattr(
        chat._AgentRunModel, "get_or_none", AsyncMock(return_value=terminal)
    )

    result = await chat.stop_run(uuid4(), run_id, auth_result=(current_user, None))

    assert result == {"data": terminal}


@pytest.mark.asyncio
async def test_stop_run_queued_success_without_task_id_publishes_run_end(monkeypatch):
    from app.services import agent_run_stream, agent_run_store

    run_id = uuid4()
    stopped = SimpleNamespace(status=AgentRunStatus.STOPPED, celery_task_id=None)
    current_user = _patch_run_route(
        monkeypatch, SimpleNamespace(status=AgentRunStatus.QUEUED)
    )
    stream = SimpleNamespace(seed_sequence=AsyncMock(), publish=AsyncMock())
    monkeypatch.setattr(
        agent_run_store, "stop_queued_run", AsyncMock(return_value=stopped)
    )
    monkeypatch.setattr(agent_run_stream, "AgentRunStream", lambda _run_id: stream)

    result = await chat.stop_run(uuid4(), run_id, auth_result=(current_user, None))

    assert result == {"data": stopped}
    stream.publish.assert_awaited_once_with("run_end", {"status": "stopped"})


@pytest.mark.asyncio
async def test_stop_run_queued_race_reloads_terminal_run(monkeypatch):
    from app.services import agent_run_store

    run_id = uuid4()
    terminal = SimpleNamespace(status=AgentRunStatus.COMPLETED)
    current_user = _patch_run_route(
        monkeypatch, SimpleNamespace(status=AgentRunStatus.QUEUED)
    )
    monkeypatch.setattr(
        agent_run_store, "stop_queued_run", AsyncMock(return_value=None)
    )
    monkeypatch.setattr(
        chat._AgentRunModel, "get_or_none", AsyncMock(return_value=terminal)
    )

    result = await chat.stop_run(uuid4(), run_id, auth_result=(current_user, None))

    assert result == {"data": terminal}


@pytest.mark.asyncio
async def test_stop_run_running_race_retries_and_queues_stop(monkeypatch):
    from app.services import agent_run_store

    run_id = uuid4()
    refreshed = SimpleNamespace(status=AgentRunStatus.RUNNING)
    stopping = SimpleNamespace(status=AgentRunStatus.STOPPING)
    current_user = _patch_run_route(
        monkeypatch, SimpleNamespace(status=AgentRunStatus.RUNNING)
    )
    transition = AsyncMock(side_effect=[None, None])
    enqueue = AsyncMock()
    monkeypatch.setattr(agent_run_store, "transition_run_if_status", transition)
    monkeypatch.setattr(agent_run_store, "enqueue_input", enqueue)
    monkeypatch.setattr(
        chat._AgentRunModel,
        "get_or_none",
        AsyncMock(side_effect=[refreshed, stopping]),
    )

    result = await chat.stop_run(uuid4(), run_id, auth_result=(current_user, None))

    assert result == {"data": stopping}
    enqueue.assert_awaited_once()


@pytest.mark.asyncio
async def test_stop_run_running_race_returns_terminal_reload(monkeypatch):
    from app.services import agent_run_store

    run_id = uuid4()
    terminal = SimpleNamespace(status=AgentRunStatus.COMPLETED)
    current_user = _patch_run_route(
        monkeypatch, SimpleNamespace(status=AgentRunStatus.RUNNING)
    )
    monkeypatch.setattr(
        agent_run_store, "transition_run_if_status", AsyncMock(return_value=None)
    )
    monkeypatch.setattr(
        chat._AgentRunModel, "get_or_none", AsyncMock(return_value=terminal)
    )

    result = await chat.stop_run(uuid4(), run_id, auth_result=(current_user, None))

    assert result == {"data": terminal}


@pytest.mark.parametrize(
    "error_text, expected_key, expected_kwargs",
    [
        ("pending questions are invalid", "pending_questions_invalid", {}),
        ("answers must be an object", "answers_must_be_object", {}),
        ("skipped must be a boolean", "skipped_must_be_boolean", {}),
        ("skipped answers must be empty", "skipped_answers_must_be_empty", {}),
        (
            "answers contain an unknown question id",
            "answers_unknown_question_id",
            {},
        ),
        (
            "answer required for target",
            "answer_required_for_question",
            {"question_id": "target"},
        ),
        (
            "answer must be a non-empty string for target",
            "answer_must_be_string",
            {"question_id": "target"},
        ),
        ("unknown value error", "validation_error", {}),
    ],
)
@pytest.mark.asyncio
async def test_post_run_answer_value_error_converts_to_business_error(
    monkeypatch, error_text, expected_key, expected_kwargs
):
    from app.services import agent_run_store

    agent_id = uuid4()
    run_id = uuid4()
    current_user = SimpleNamespace(id=uuid4())
    monkeypatch.setattr(chat.deps, "check_api_key_agent_access", AsyncMock())
    monkeypatch.setattr(
        chat, "_split_run_auth", MagicMock(return_value=(current_user, None))
    )
    monkeypatch.setattr(
        chat,
        "_load_owned_run",
        AsyncMock(return_value=SimpleNamespace(status=AgentRunStatus.WAITING)),
    )
    monkeypatch.setattr(
        agent_run_store,
        "submit_user_answers",
        AsyncMock(side_effect=ValueError(error_text)),
    )

    with pytest.raises(BusinessError) as exc_info:
        await chat.post_run_answer(
            agent_id,
            run_id,
            RunAnswerCreate(tool_call_id="call-1", answers={}),
            auth_result=(current_user, None),
        )

    assert exc_info.value.status_code == 400
    assert exc_info.value.msg_key == expected_key
    for k, v in expected_kwargs.items():
        assert exc_info.value.kwargs.get(k) == v


class _AsyncEmpty:
    def __await__(self):
        async def _resolve():
            return []

        return _resolve().__await__()


@pytest.mark.asyncio
async def test_get_agent_tools_without_knowledge_associations_omits_search_tool(
    monkeypatch,
):
    from app.models.agent import RAGMode

    monkeypatch.setattr(
        chat.AgentKnowledgeBase,
        "filter",
        lambda **_kwargs: SimpleNamespace(
            prefetch_related=lambda *_args: _AsyncEmpty()
        ),
    )
    agent = SimpleNamespace(
        id=uuid4(),
        tools_config=[],
        enable_memory=False,
        enable_user_input_request=False,
        rag_mode=RAGMode.AGENTIC,
        enable_attachments=False,
        enable_image_generation=False,
        enable_video_generation=False,
    )

    assert await chat.get_agent_tools(agent) == []


@pytest.mark.asyncio
async def test_get_agent_tools_ignores_skill_without_identifier():
    from app.models.agent import RAGMode

    agent = SimpleNamespace(
        id=uuid4(),
        tools_config=[{"type": "skill"}],
        enable_memory=False,
        enable_user_input_request=False,
        rag_mode=RAGMode.OFF,
        enable_attachments=False,
        enable_image_generation=False,
        enable_video_generation=False,
    )

    assert await chat.get_agent_tools(agent) == []


@pytest.mark.asyncio
async def test_get_tool_display_names_uses_mcp_prefix_without_server_roundtrip(
    monkeypatch,
):
    tool_id = uuid4()
    mcp_tool = SimpleNamespace(
        name="docs", display_name="Documentation", mcp_config={"url": "local"}
    )
    query = SimpleNamespace(first=AsyncMock(return_value=mcp_tool))
    monkeypatch.setattr("app.models.tool.Tool.filter", lambda **_kwargs: query)
    agent = SimpleNamespace(
        id=uuid4(),
        tools_config=[{"type": "mcp", "server_id": tool_id}],
        rag_mode="off",
        enable_image_generation=False,
        enable_video_generation=False,
        enable_memory=False,
    )

    names = await chat.get_tool_display_names(agent, enumerate_mcp_tools=False)

    assert names["mcp_docs_"] == "Documentation/"


@pytest.mark.asyncio
async def test_get_tool_display_names_omits_mcp_tool_without_configuration(
    monkeypatch,
):
    tool_id = uuid4()
    query = SimpleNamespace(first=AsyncMock(return_value=None))
    monkeypatch.setattr("app.models.tool.Tool.filter", lambda **_kwargs: query)
    agent = SimpleNamespace(
        id=uuid4(),
        tools_config=[{"type": "mcp", "tool_id": tool_id}],
        rag_mode="off",
        enable_image_generation=False,
        enable_video_generation=False,
        enable_memory=False,
    )

    assert await chat.get_tool_display_names(agent) == {}
