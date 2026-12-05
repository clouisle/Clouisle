import json
from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.llm import model_manager
from app.llm.token_counter import count_tokens
from app.llm.types import FunctionCall, Message, MessageRole, ToolCall
from app.services.chat_context import (
    _compact_tool_groups,
    _render_summary_transcript,
    _summarize_context,
)


@pytest.mark.anyio
async def test_rolling_summary_preserves_exact_tool_evidence_without_model_echo(
    monkeypatch,
):
    responses = []

    async def summarize(*, messages, **_kwargs):
        responses.append(messages[-1].content)
        return SimpleNamespace(content="Processing continues.")

    monkeypatch.setattr(model_manager, "team_chat", summarize)
    previous = None
    for index in range(3):
        payload = {"receipt": f"r-{index}", "rows": ["noise"] * 1000}
        if index == 0:
            payload["archive_key"] = "archive-731"
        previous = await _summarize_context(
            agent=SimpleNamespace(team_id=uuid4()),
            conversation=SimpleNamespace(id=uuid4()),
            messages_to_summarize=[
                Message(role=MessageRole.TOOL, content=json.dumps(payload))
            ],
            model_id="gpt-4o",
            tokenizer_model_id="gpt-4o",
            provider="openai",
            max_tokens=37,
            max_transcript_tokens=1024,
            previous_summary=previous,
        )
        assert '"archive_key":"archive-731"' in previous
        assert f'"receipt":"r-{index}"' in previous
        assert '"archive_key":"archive-731"' in responses[-1]
        assert "noise" not in previous
        assert count_tokens(previous, model_id="gpt-4o", provider="openai") <= 37
    assert '"receipt":"r-1"' not in previous


def test_large_structured_tool_results_keep_exact_fields_and_original_reference():
    round_id = uuid4()
    payload = {
        "receipt": "r-001",
        "allowed": False,
        "cursor": None,
        "result": {"archive_key": "archive-731"},
        "rows": ["data"] * 1000,
    }
    raw = json.dumps(payload)
    result = Message(
        role=MessageRole.TOOL, name="fetch_rows", tool_call_id="call-1", content=raw
    )
    messages = [
        Message(role=MessageRole.USER, content="Fetch the report"),
        Message(
            role=MessageRole.ASSISTANT,
            tool_calls=[
                ToolCall(
                    id="call-1",
                    function=FunctionCall(name="fetch_rows", arguments="{}"),
                )
            ],
        ),
        result,
    ]
    reduced, changed, covered = _compact_tool_groups(
        messages,
        [{}, {"round_id": round_id}, {"round_id": round_id}],
        budget=512,
        hard_budget=512,
        tool_definition_tokens=0,
        current_user_index=0,
        model_id=None,
        provider=None,
    )
    assert changed and covered == [2]
    assert f"tr1:{round_id}:call-1" in reduced[2].content
    expected = {
        "receipt": "r-001",
        "allowed": False,
        "cursor": None,
        "result": {"archive_key": "archive-731"},
    }
    assert json.loads(reduced[2].content.split("\nRetained fields: ", 1)[1]) == expected
    transcript = _render_summary_transcript(messages, compact_tool_results=True)
    assert (
        json.loads(transcript.split("Retained fields (other fields omitted): ", 1)[1])
        == expected
    )
    assert result.content == raw


def test_compaction_keeps_tool_protocol_and_raw_results():
    round_id = uuid4()
    messages = [
        Message(role=MessageRole.SYSTEM, content="system"),
        Message(role=MessageRole.USER, content="request"),
    ]
    meta = [{}, {}]
    for index in range(3):
        call = ToolCall(
            id=f"call-{index}", function=FunctionCall(name="web_search", arguments="{}")
        )
        messages.extend(
            [
                Message(role=MessageRole.ASSISTANT, tool_calls=[call]),
                Message(
                    role=MessageRole.TOOL,
                    name="web_search",
                    tool_call_id=call.id,
                    content="long result " * 1000,
                ),
            ]
        )
        meta.extend([{"round_id": round_id}, {"round_id": round_id}])
    original = messages[3].content
    reduced, changed, _covered = _compact_tool_groups(
        messages,
        meta,
        budget=5000,
        hard_budget=5000,
        tool_definition_tokens=0,
        current_user_index=1,
        model_id=None,
        provider=None,
    )
    assert changed
    assert f"tr1:{round_id}:call-0" in reduced[3].content
    assert messages[3].content == original
    assert reduced[2].tool_calls[0].id == reduced[3].tool_call_id
    assert reduced[-1].content == messages[-1].content


def test_incomplete_parallel_tool_group_is_never_compacted():
    round_id = uuid4()
    calls = [
        ToolCall(id=name, function=FunctionCall(name="tool", arguments="{}"))
        for name in ("a", "b")
    ]
    messages = [
        Message(role=MessageRole.USER, content="request"),
        Message(role=MessageRole.ASSISTANT, tool_calls=calls),
        Message(
            role=MessageRole.TOOL,
            name="tool",
            tool_call_id="a",
            content="large " * 2000,
        ),
    ]
    reduced, changed, _covered = _compact_tool_groups(
        messages,
        [{}, {"round_id": round_id}, {"round_id": round_id}],
        budget=1,
        hard_budget=1,
        tool_definition_tokens=0,
        current_user_index=0,
        model_id=None,
        provider=None,
    )
    assert not changed
    assert reduced[2].content == messages[2].content


def test_multimodal_view_is_preserved_under_pressure():
    round_id = uuid4()
    call = ToolCall(id="view", function=FunctionCall(name="view_asset", arguments="{}"))
    messages = [
        Message(role=MessageRole.USER, content="describe image"),
        Message(role=MessageRole.ASSISTANT, tool_calls=[call]),
        Message(
            role=MessageRole.TOOL,
            name="view_asset",
            tool_call_id="view",
            content="asset " * 1000,
        ),
    ]
    reduced, changed, _covered = _compact_tool_groups(
        messages,
        [{}, {"round_id": round_id}, {"round_id": round_id}],
        budget=1,
        hard_budget=1,
        tool_definition_tokens=0,
        current_user_index=0,
        model_id=None,
        provider=None,
    )
    assert not changed
    assert reduced[-1].content == messages[-1].content


def test_result_from_another_round_is_never_grouped():
    assistant_round = uuid4()
    result_round = uuid4()
    calls = [
        ToolCall(id="a", function=FunctionCall(name="tool", arguments="{}")),
        ToolCall(id="b", function=FunctionCall(name="tool", arguments="{}")),
    ]
    messages = [
        Message(role=MessageRole.USER, content="request"),
        Message(role=MessageRole.ASSISTANT, tool_calls=calls),
        Message(role=MessageRole.TOOL, tool_call_id="a", content="large " * 2000),
        Message(role=MessageRole.TOOL, tool_call_id="b", content="large " * 2000),
    ]
    # Both results claim the same round, but it is not the assistant's round.
    meta = [
        {},
        {"round_id": assistant_round},
        {"round_id": result_round},
        {"round_id": result_round},
    ]
    reduced, changed, covered = _compact_tool_groups(
        messages,
        meta,
        budget=1,
        hard_budget=1,
        tool_definition_tokens=0,
        current_user_index=0,
        model_id=None,
        provider=None,
    )
    assert not changed
    assert covered == []
    assert [message.content for message in reduced] == [
        message.content for message in messages
    ]


def test_hard_budget_allows_compacting_latest_complete_exchange():
    round_id = uuid4()
    call = ToolCall(id="one", function=FunctionCall(name="web_search", arguments="{}"))
    messages = [
        Message(role=MessageRole.USER, content="request"),
        Message(role=MessageRole.ASSISTANT, tool_calls=[call]),
        Message(
            role=MessageRole.TOOL,
            name="web_search",
            tool_call_id="one",
            content="large result " * 1000,
        ),
    ]
    reduced, changed, _covered = _compact_tool_groups(
        messages,
        [{}, {"round_id": round_id}, {"round_id": round_id}],
        budget=500,
        hard_budget=1000,
        tool_definition_tokens=0,
        current_user_index=0,
        model_id=None,
        provider=None,
    )
    assert changed
    assert f"tr1:{round_id}:one" in reduced[-1].content
    assert messages[-1].content != reduced[-1].content
