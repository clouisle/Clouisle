"""Tests for multi-level cache-aware context compression (L1-L4).

Covers:
- L1 soft trigger cap for large-context models (e.g. 1M context window),
- L3 bounded view_asset rehydration window with concurrent loading,
- L4 time-based microcompact when prompt cache has expired after an idle gap,
- L2 active-round checkpoint oversized write/edit argument compaction + restore,
- L2 two-stage summary <analysis>/<summary> formatting.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from app.llm.types import (
    ContentPart,
    ContentType,
    FunctionCall,
    ImageContent,
    Message,
    MessageRole,
    ToolCall,
)
from app.models.agent import MessageRole as ConversationMessageRole
from app.services import chat_context, context_checkpoint


def _agent(**overrides):
    defaults = {
        "id": uuid4(),
        "team_id": uuid4(),
        "system_prompt": "system prompt",
        "enable_memory": False,
        "tools_config": [],
        "enable_attachments": False,
        "enable_image_generation": False,
        "enable_video_generation": False,
        "context_compression_config": {},
    }
    defaults.update(overrides)
    return SimpleNamespace(**defaults)


def _conversation():
    return SimpleNamespace(
        id=uuid4(),
        variables={},
        context_summary_text=None,
        context_summary_watermark_id=None,
    )


def test_format_compact_summary_strips_analysis_and_unwraps_summary():
    raw = (
        "<analysis>\nDraft thoughts that should not be persisted.\n</analysis>\n\n"
        "<summary>\nTask: Migrate dashboard.\nCompleted: Updated charts.\n</summary>"
    )
    assert (
        context_checkpoint.format_compact_summary(raw)
        == "Task: Migrate dashboard.\nCompleted: Updated charts."
    )
    assert context_checkpoint.format_compact_summary("Plain summary") == "Plain summary"
    assert context_checkpoint.format_compact_summary("") == ""


def test_compact_tool_call_arguments_shrinks_oversized_write_and_edit_only():
    big_code = "print('hello')\n" * 400
    write_args = json.dumps({"path": "/workspace/app.py", "content": big_code})
    compacted = context_checkpoint.compact_tool_call_arguments("write", write_args)
    assert compacted is not None
    parsed = json.loads(compacted)
    assert parsed["path"] == "/workspace/app.py"
    assert "omitted" in parsed["content"]
    assert "read()" in parsed["content"]
    assert len(compacted) < len(write_args)

    # Non-write/edit tools and small arguments stay untouched.
    assert context_checkpoint.compact_tool_call_arguments("bash", write_args) is None
    assert (
        context_checkpoint.compact_tool_call_arguments(
            "write", json.dumps({"path": "/workspace/small.py", "content": "x = 1"})
        )
        is None
    )


@pytest.mark.anyio
async def test_soft_trigger_caps_large_context_models_without_affecting_small_models(
    monkeypatch,
):
    agent = _agent()
    conversation = _conversation()
    monkeypatch.setattr(
        chat_context,
        "get_visible_conversation_messages",
        AsyncMock(return_value=[]),
    )

    # 1M context model gets capped at DEFAULT_SUMMARY_SOFT_TRIGGER_TOKENS (160K)
    plan_1m = await chat_context.build_context_plan(
        agent=agent,
        conversation=conversation,
        user_message="hello",
        model_id="deepseek-v4.1-flash",
        model_context_limit=1_000_000,
        model_max_output_tokens=8192,
        provider="deepseek",
    )
    assert plan_1m.trigger_budget == chat_context.DEFAULT_SUMMARY_SOFT_TRIGGER_TOKENS

    # 32K context model keeps its 85% reserve-aware trigger (23,808 < 160K)
    plan_32k = await chat_context.build_context_plan(
        agent=agent,
        conversation=conversation,
        user_message="hello",
        model_id="gpt-4o-mini",
        model_context_limit=32_000,
        model_max_output_tokens=4096,
        provider="openai",
    )
    assert plan_32k.trigger_budget < 32_000
    assert plan_32k.trigger_budget == min(
        32_000 - max(int(32_000 * chat_context.DEFAULT_SUMMARY_RESERVE_RATIO), 4096),
        plan_32k.token_budget.input_budget,
    )


@pytest.mark.anyio
async def test_view_asset_rehydration_keeps_only_recent_window_and_omits_older(
    monkeypatch,
):
    conversation = _conversation()
    agent = _agent(context_compression_config={"max_rehydrated_asset_views": 2})

    resolved_refs: list[str] = []

    async def fake_resolve(ref, **_kwargs):
        resolved_refs.append(ref)
        asset = SimpleNamespace(
            id=f"asset-{ref}",
            checksum=f"sum-{ref}",
            content_type="image/png",
            display_filename=f"{ref}.png",
        )
        part = ContentPart(
            type=ContentType.IMAGE,
            image=ImageContent(mime_type="image/png", asset_ref=ref),
        )
        marker = json.dumps(
            {
                "version": 1,
                "kind": "asset.view",
                "ref": ref,
                "asset_id": str(asset.id),
                "scope_type": "conversation",
                "scope_id": str(conversation.id),
                "modality": "image",
                "mime_type": "image/png",
                "wire_mime_type": "image/png",
                "checksum": asset.checksum,
                "extracted_text": False,
                "selection": None,
                "representation": {"kind": "native"},
            }
        )
        return asset, part, marker

    monkeypatch.setattr("app.services.asset_view.resolve_view_content", fake_resolve)
    monkeypatch.setattr(
        chat_context,
        "_resolve_message_asset_parts",
        AsyncMock(return_value=([], "")),
    )

    history = []
    for i in range(4):
        ref = f"r{i}"
        call_id = f"call-{i}"
        marker_json = json.dumps(
            {
                "version": 1,
                "kind": "asset.view",
                "ref": ref,
                "asset_id": f"asset-{ref}",
                "scope_type": "conversation",
                "scope_id": str(conversation.id),
                "modality": "image",
                "mime_type": "image/png",
                "wire_mime_type": "image/png",
                "checksum": f"sum-{ref}",
                "extracted_text": False,
                "selection": None,
                "representation": {"kind": "native"},
            }
        )
        persisted = json.dumps(
            {
                "kind": "asset.view.persisted",
                "version": 1,
                "display": {"kind": "asset.view", "ref": ref, "filename": f"{ref}.png"},
                "marker": marker_json,
            }
        )
        history.append(
            SimpleNamespace(
                id=uuid4(),
                role=ConversationMessageRole.ASSISTANT,
                content="",
                reasoning_content=None,
                tool_calls=[
                    {"id": call_id, "name": "view_asset", "arguments": {"ref": ref}}
                ],
                round_id=uuid4(),
                round_role=None,
                is_round_canonical=False,
                created_at=datetime.now(UTC),
            )
        )
        history.append(
            SimpleNamespace(
                id=uuid4(),
                role=ConversationMessageRole.TOOL,
                tool_name="view_asset",
                tool_call_id=call_id,
                content=persisted,
                round_id=history[-1].round_id,
                round_role=None,
                is_round_canonical=False,
                created_at=datetime.now(UTC),
            )
        )

    monkeypatch.setattr(
        chat_context,
        "get_visible_conversation_messages",
        AsyncMock(return_value=history),
    )

    messages, _protected, _meta = await chat_context._build_messages_with_file_content(
        agent=agent,
        conversation=conversation,
        user_message="compare slides",
        file_content=None,
        user_locale="en",
        history_override=None,
        current_images=None,
        input_capabilities=SimpleNamespace(
            modalities=frozenset({ContentType.TEXT, ContentType.IMAGE})
        ),
        model_config=None,
        include_current_user_message=False,
        exclude_message_ids=None,
        history_before_message_created_at=None,
        user=SimpleNamespace(id=uuid4()),
    )

    # Only the 2 most recent view_asset calls (r2, r3) were resolved.
    assert resolved_refs == ["r2", "r3"]
    image_refs = [
        part.image.asset_ref
        for msg in messages
        if isinstance(msg.content, list)
        for part in msg.content
        if part.type == ContentType.IMAGE and part.image is not None
    ]
    assert image_refs == ["r2", "r3"]

    # Older tool messages (r0, r1) carry compact omission notices with ref preserved.
    tool_msgs = [msg for msg in messages if msg.role == MessageRole.TOOL]
    assert len(tool_msgs) == 4
    older_0 = json.loads(tool_msgs[0].content)
    assert older_0["ref"] == "r0"
    assert older_0["omitted_from_context"] is True


def test_time_based_microcompact_clears_only_after_idle_gap():
    now_ts = datetime(2026, 12, 8, 12, 0, tzinfo=UTC)
    stale_ts = now_ts - timedelta(minutes=90)
    fresh_ts = now_ts - timedelta(minutes=10)
    big_output = "log line\n" * 100
    big_code = "x = 1\n" * 600

    def _build_msgs(ts: datetime):
        messages = [
            Message(role=MessageRole.SYSTEM, content="sys"),
            Message(
                role=MessageRole.ASSISTANT,
                content="",
                tool_calls=[
                    ToolCall(
                        id="c1",
                        function=FunctionCall(
                            name="write",
                            arguments=json.dumps({"path": "a.py", "content": big_code}),
                        ),
                    )
                ],
            ),
            Message(
                role=MessageRole.TOOL,
                name="bash",
                tool_call_id="c1",
                content=big_output,
            ),
            Message(
                role=MessageRole.ASSISTANT,
                content="",
                tool_calls=[
                    ToolCall(
                        id="c2",
                        function=FunctionCall(
                            name="bash", arguments=json.dumps({"cmd": "ls"})
                        ),
                    )
                ],
            ),
            Message(
                role=MessageRole.TOOL,
                name="bash",
                tool_call_id="c2",
                content=big_output,
            ),
            Message(role=MessageRole.USER, content="new question"),
        ]
        meta = [
            {"source_role": "system"},
            {"source_role": "assistant", "created_at": ts},
            {"source_role": "tool", "created_at": ts},
            {"source_role": "assistant", "created_at": ts},
            {"source_role": "tool", "created_at": ts},
            {"source_role": "user"},
        ]
        return messages, meta

    # Fresh session (10 min gap < 60 min): no mutation, prompt cache stays warm.
    fresh_msgs, fresh_meta = _build_msgs(fresh_ts)
    out_fresh, changed_fresh = chat_context._apply_time_based_microcompact(
        fresh_msgs,
        fresh_meta,
        current_user_index=5,
        protected_round_id=None,
        gap_threshold_minutes=60,
        keep_recent=1,
        now_timestamp=now_ts,
    )
    assert changed_fresh is False
    assert out_fresh[2].content == big_output

    # Stale session (90 min gap >= 60 min): oldest clearable tool + write args compacted, newest kept.
    stale_msgs, stale_meta = _build_msgs(stale_ts)
    out_stale, changed_stale = chat_context._apply_time_based_microcompact(
        stale_msgs,
        stale_meta,
        current_user_index=5,
        protected_round_id=None,
        gap_threshold_minutes=60,
        keep_recent=1,
        now_timestamp=now_ts,
    )
    assert changed_stale is True
    assert out_stale[2].content == context_checkpoint.TIME_BASED_CLEARED_PLACEHOLDER
    assert "omitted" in out_stale[1].tool_calls[0].function.arguments
    # Newest tool result (index 4) kept verbatim.
    assert out_stale[4].content == big_output


def test_signed_provider_arguments_are_not_falsely_compacted():
    args = json.dumps({"path": "file.py", "content": "x" * 10000})
    call = ToolCall(id="c1", function=FunctionCall(name="write", arguments=args))
    parts = [
        {"type": "thinking", "thinking": "plan", "signature": "sig"},
        {"type": "tool_use", "id": "c1", "name": "write", "input": json.loads(args)},
    ]
    assistant = Message(
        role=MessageRole.ASSISTANT, tool_calls=[call], provider_parts=parts
    )
    group = {
        "assistant_index": 0,
        "result_indexes": [1],
        "call_ids": ["c1"],
        "round_id": "r",
    }
    messages = [
        assistant,
        Message(role=MessageRole.TOOL, name="write", tool_call_id="c1", content="ok"),
    ]
    reduced, changed = chat_context._apply_assistant_arg_compaction(
        messages, [group], {"c1"}
    )
    assert not changed
    assert reduced[0].tool_calls[0].function.arguments == args
    assert reduced[0].provider_parts == parts


def test_signed_tool_call_arguments_stay_verbatim_without_provider_parts():
    big_code = "x = 1\n" * 600
    signed_args = json.dumps({"path": "signed.py", "content": big_code})
    unsigned_args = json.dumps({"path": "unsigned.py", "content": big_code})
    signed = ToolCall(
        id="signed",
        function=FunctionCall(name="write", arguments=signed_args),
        thought_signature="sig-abc",
    )
    unsigned = ToolCall(
        id="unsigned",
        function=FunctionCall(name="write", arguments=unsigned_args),
    )

    updated, compacted_ids = context_checkpoint.compact_assistant_tool_calls(
        [signed, unsigned]
    )

    assert compacted_ids == ["unsigned"]
    assert updated is not None
    kept_signed, kept_unsigned = updated
    assert kept_signed.function.arguments == signed_args
    assert kept_signed.thought_signature == "sig-abc"
    assert "omitted" in kept_unsigned.function.arguments
    assert kept_unsigned.thought_signature is None

    # A signed call with no unsigned sibling stays completely untouched.
    assert context_checkpoint.compact_assistant_tool_calls([signed]) == (None, [])


def test_time_based_microcompact_keeps_signed_arguments_verbatim():
    now_ts = datetime(2026, 12, 8, 12, 0, tzinfo=UTC)
    stale_ts = now_ts - timedelta(minutes=90)
    big_code = "x = 1\n" * 600
    signed_args = json.dumps({"path": "signed.py", "content": big_code})
    unsigned_args = json.dumps({"path": "unsigned.py", "content": big_code})
    messages = [
        Message(role=MessageRole.SYSTEM, content="sys"),
        Message(
            role=MessageRole.ASSISTANT,
            content="",
            tool_calls=[
                ToolCall(
                    id="signed",
                    function=FunctionCall(name="write", arguments=signed_args),
                    thought_signature="sig-abc",
                ),
                ToolCall(
                    id="unsigned",
                    function=FunctionCall(name="write", arguments=unsigned_args),
                ),
            ],
        ),
        Message(
            role=MessageRole.TOOL,
            name="bash",
            tool_call_id="signed",
            content="log line\n" * 100,
        ),
        Message(
            role=MessageRole.ASSISTANT,
            content="",
            tool_calls=[
                ToolCall(
                    id="latest",
                    function=FunctionCall(name="bash", arguments='{"cmd": "ls"}'),
                )
            ],
        ),
        Message(
            role=MessageRole.TOOL,
            name="bash",
            tool_call_id="latest",
            content="log line\n" * 100,
        ),
        Message(role=MessageRole.USER, content="new question"),
    ]
    meta = [
        {"source_role": "system"},
        {"source_role": "assistant", "created_at": stale_ts},
        {"source_role": "tool", "created_at": stale_ts},
        {"source_role": "assistant", "created_at": stale_ts},
        {"source_role": "tool", "created_at": stale_ts},
        {"source_role": "user"},
    ]

    result, changed = chat_context._apply_time_based_microcompact(
        messages,
        meta,
        current_user_index=5,
        protected_round_id=None,
        gap_threshold_minutes=60,
        keep_recent=1,
        now_timestamp=now_ts,
    )

    assert changed
    signed, unsigned = result[1].tool_calls
    assert signed.function.arguments == signed_args
    assert signed.thought_signature == "sig-abc"
    assert "omitted" in unsigned.function.arguments
