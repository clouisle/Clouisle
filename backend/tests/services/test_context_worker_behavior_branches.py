"""Residual behaviour branches for context checkpoint/compaction and the worker.

These tests exercise deterministic edge inputs that the broader suites leave
uncovered: malformed checkpoint payloads, empty tool groups, honest readback
downgrades, formatter persistence failures, and worker failure fallbacks.
No production behaviour is asserted beyond what the modules already promise.
"""

from __future__ import annotations

import asyncio
import json
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from app.llm.types import (
    ContentPart,
    ContentType,
    FunctionCall,
    Message,
    MessageRole,
    ToolCall,
)
from app.models.agent_run import AgentRunStatus
from app.schemas.response import BusinessError
from app.services import chat_context, context_checkpoint

ROUND = uuid4()
SUMMARY = "Goal: finish. Done: edited a.py; bash failed."


# ---------------------------------------------------------------------------
# context_checkpoint: malformed inputs and honest fallbacks
# ---------------------------------------------------------------------------


class _Rows:
    def __init__(self, rows):
        self.rows = rows

    def order_by(self, *_args):
        return self

    def only(self, *_args):
        return self

    async def _all(self):
        return list(self.rows)

    def __await__(self):
        return self._all().__await__()

    def __aiter__(self):
        async def iterate():
            for row in self.rows:
                yield row

        return iterate()


def test_infer_tool_result_status_reports_only_stored_outcomes():
    assert context_checkpoint.infer_tool_result_status(None) == "unconfirmed"
    assert context_checkpoint.infer_tool_result_status("{not json") == "unconfirmed"
    assert context_checkpoint.infer_tool_result_status("[1, 2]") == "unconfirmed"
    assert (
        context_checkpoint.infer_tool_result_status('{"error": "denied"}') == "failed"
    )
    assert (
        context_checkpoint.infer_tool_result_status('{"error": "   "}') == "unconfirmed"
    )
    assert context_checkpoint.infer_tool_result_status('{"success": true}') == (
        "succeeded"
    )
    assert context_checkpoint.infer_tool_result_status('{"success": null}') == (
        "unconfirmed"
    )


def test_result_reference_and_content_hash_reject_unaddressable_values():
    assert context_checkpoint.content_version_hash(None) is None
    assert context_checkpoint.content_version_hash(["x"]) is None
    assert (
        context_checkpoint.result_reference(
            role="assistant", tool_call_id="call-1", round_id=ROUND
        )
        is None
    )
    assert (
        context_checkpoint.result_reference(
            role="tool", tool_call_id="  ", round_id=ROUND
        )
        is None
    )
    assert (
        context_checkpoint.result_reference(
            role="tool", tool_call_id="call-1", round_id=None
        )
        is None
    )
    assert (
        context_checkpoint.result_reference(
            role="tool", tool_call_id="call-1", round_id="not-a-uuid"
        )
        is None
    )
    assert (
        context_checkpoint.result_reference(
            role="tool",
            tool_call_id="call-1",
            round_id=ROUND,
            tool_name="view_asset",
            content="{}",
        )
        is None
    )
    assert context_checkpoint._is_multimodal_view(None, 42) is False
    assert context_checkpoint._is_multimodal_view(None, '{"kind": "asset.view"}') is (
        True
    )
    assert (
        context_checkpoint.build_entry(
            context_checkpoint.ToolResultSource(
                tool_call_id="call-1", tool_name="bash", content="   ", round_id=ROUND
            )
        )
        is None
    )


def test_valid_entry_rejects_each_malformed_field():
    base = {
        "tool_call_id": "call-1",
        "tool_name": "bash",
        "status": "succeeded",
        "ref": f"tr1:{ROUND}:call-1",
        "content_sha256": "a" * 64,
    }
    assert context_checkpoint.valid_entry(None, round_id=ROUND) is False
    assert (
        context_checkpoint.valid_entry({**base, "tool_call_id": None}, round_id=ROUND)
        is False
    )
    assert (
        context_checkpoint.valid_entry({**base, "tool_name": 5}, round_id=ROUND)
        is False
    )
    assert (
        context_checkpoint.valid_entry({**base, "status": "maybe"}, round_id=ROUND)
        is False
    )
    assert context_checkpoint.valid_entry({**base, "ref": 5}, round_id=ROUND) is False
    assert (
        context_checkpoint.valid_entry(
            {**base, "ref": "tr1:bad:call-1"}, round_id=ROUND
        )
        is False
    )
    assert (
        context_checkpoint.valid_entry(
            {**base, "content_sha256": "not-a-sha"}, round_id=ROUND
        )
        is False
    )


def test_build_payload_downgrades_invalid_modes_and_sources():
    payload = context_checkpoint.build_payload(
        round_id=ROUND,
        entries=[],
        summary_text=SUMMARY,
        mode="semantic",
        source_sha256="not-a-hash",
    )
    assert payload["mode"] == "readback_only"
    assert payload["summary_text"] is None
    assert payload["source_sha256"] is None
    assert context_checkpoint._payload_matches("not-a-dict", payload) is False


@pytest.mark.asyncio
async def test_active_branch_version_hashes_handles_empty_and_plain_rows(monkeypatch):
    from app.models.agent import Message as AgentMessage

    assert (
        await context_checkpoint.active_branch_version_hashes(
            conversation_id=uuid4(), round_id=ROUND, tool_call_ids=["", None]
        )
        == {}
    )

    rows = [
        SimpleNamespace(tool_call_id="c0", tool_name="bash", content="not json"),
        SimpleNamespace(tool_call_id="c0", tool_name="bash", content='{"broken"'),
        SimpleNamespace(tool_call_id="unknown", tool_name="bash", content="{}"),
        SimpleNamespace(tool_call_id="c1", tool_name="bash", content=None),
    ]
    monkeypatch.setattr(
        AgentMessage,
        "filter",
        lambda **_kwargs: _Rows(rows),
    )
    versions = await context_checkpoint.active_branch_version_hashes(
        conversation_id=uuid4(), round_id=ROUND, tool_call_ids=["c0", "c1"]
    )
    assert set(versions) == {"c0", "c1"}
    assert versions["c0"] is not None
    assert versions["c1"] == context_checkpoint.content_version_hash("")


@pytest.mark.asyncio
async def test_load_checkpoint_missing_run_and_invalid_payloads(monkeypatch):
    async def no_run(*_args, **_kwargs):
        return None

    monkeypatch.setattr(context_checkpoint, "_find_run", no_run)
    assert (
        await context_checkpoint.load_round_checkpoint(
            conversation_id=uuid4(), round_id=ROUND
        )
        is None
    )

    run = SimpleNamespace(id=uuid4(), worker_payload={"active_round_checkpoint": 5})
    monkeypatch.setattr(context_checkpoint, "_find_run", AsyncMock(return_value=run))
    loaded = await context_checkpoint.load_round_checkpoint(
        conversation_id=uuid4(), round_id=ROUND
    )
    assert loaded is not None and loaded.entries == {}

    entry = context_checkpoint.build_entry(
        context_checkpoint.ToolResultSource(
            tool_call_id="c0",
            tool_name="bash",
            content='{"success": true}',
            round_id=ROUND,
        )
    )
    run.worker_payload = {
        "active_round_checkpoint": {
            "version": context_checkpoint.CHECKPOINT_VERSION,
            "round_id": str(ROUND),
            "mode": "semantic",
            "summary_text": SUMMARY,
            "source_sha256": "not-a-sha",
            "entries": [entry],
        }
    }
    loaded = await context_checkpoint.load_round_checkpoint(
        conversation_id=uuid4(), round_id=ROUND
    )
    assert loaded.mode == "readback_only"
    assert loaded.summary_text is None
    assert loaded.source_sha256 is None
    assert loaded.entries["c0"]["ref"] == entry["ref"]

    source = context_checkpoint.content_version_hash(entry["ref"])
    run.worker_payload["active_round_checkpoint"].update({"source_sha256": source})
    loaded = await context_checkpoint.load_round_checkpoint(
        conversation_id=uuid4(), round_id=ROUND
    )
    assert loaded.mode == "semantic"
    assert loaded.summary_text == SUMMARY
    assert loaded.source_sha256 == source


# ---------------------------------------------------------------------------
# chat_context: asset replay and tool-group boundaries
# ---------------------------------------------------------------------------


def _agent():
    return SimpleNamespace(
        id=uuid4(),
        team_id=uuid4(),
        system_prompt="prompt",
        tools_config=[],
        enable_memory=False,
        context_compression_config={},
    )


def _conversation():
    return SimpleNamespace(
        id=uuid4(),
        variables={},
        context_summary_text=None,
        context_summary_watermark_id=None,
    )


def _call(call_id, name="bash"):
    return ToolCall(id=call_id, function=FunctionCall(name=name, arguments="{}"))


def _tool_result(call_id, content, name="bash"):
    return Message(
        role=MessageRole.TOOL,
        name=name,
        content=content,
        tool_call_id=call_id,
    )


def _assistant(call_id, name="bash"):
    return Message(
        role=MessageRole.ASSISTANT,
        content="",
        tool_calls=[_call(call_id, name)],
    )


@pytest.mark.asyncio
async def test_rehydrate_asset_marker_swallows_document_bound_errors_only(monkeypatch):
    from app.models.asset import AssetScopeType

    conversation = _conversation()
    marker = {
        "kind": "asset.view",
        "version": 1,
        "ref": "asset-1",
        "checksum": "abc",
        "scope_type": AssetScopeType.CONVERSATION.value,
        "scope_id": str(conversation.id),
    }

    async def failing(*_args, **_kwargs):
        raise BusinessError(code=4040, msg_key="file_not_found", status_code=404)

    monkeypatch.setattr("app.services.asset_view.resolve_view_content", failing)
    monkeypatch.setattr(
        "app.services.document_agent_assets.is_document_bound_ref",
        AsyncMock(return_value=True),
    )
    assert (
        await chat_context._rehydrate_asset_view_marker(
            json.dumps(marker),
            tool_name="view_asset",
            user=SimpleNamespace(id=uuid4()),
            conversation=conversation,
            agent=_agent(),
            model_config=SimpleNamespace(),
        )
        is None
    )

    monkeypatch.setattr(
        "app.services.document_agent_assets.is_document_bound_ref",
        AsyncMock(return_value=False),
    )
    with pytest.raises(BusinessError):
        await chat_context._rehydrate_asset_view_marker(
            json.dumps(marker),
            tool_name="view_asset",
            user=SimpleNamespace(id=uuid4()),
            conversation=conversation,
            agent=_agent(),
            model_config=SimpleNamespace(),
        )


@pytest.mark.asyncio
async def test_resolve_message_asset_parts_documents_and_empty_view(monkeypatch):

    conversation = _conversation()
    agent = _agent()

    asset = SimpleNamespace(
        content_type="text/plain; charset=utf-8",
        display_filename="notes.txt",
        size=12,
    )
    image = SimpleNamespace(
        content_type="image/png",
        display_filename="p.png",
        size=10,
    )

    async def resolve_ref(ref, **_kwargs):
        return asset if ref == "doc-1" else image

    monkeypatch.setattr(
        "app.services.asset_access.resolve_authorized_asset_ref", resolve_ref
    )
    monkeypatch.setattr(
        "app.services.asset_view.resolve_view_content",
        AsyncMock(return_value=(image, None, "{}")),
    )

    parts, extracted = await chat_context._resolve_message_asset_parts(
        [
            {"asset_ref": "doc-1"},
            {"asset_ref": "img-1"},
            {"asset_ref": "img-1"},
            None,
        ],
        conversation=conversation,
        user=SimpleNamespace(id=uuid4()),
        agent=agent,
        model_config=SimpleNamespace(),
        input_capabilities=SimpleNamespace(),
    )
    assert parts == []
    assert json.loads(extracted) == {
        "documents": [
            {
                "ref": "doc-1",
                "filename": "notes.txt",
                "mime_type": "text/plain",
                "size": 12,
                "reading": "Use read_asset for bounded lines and search_asset to locate text; continue until eof to read the entire document.",
            }
        ]
    }


def test_complete_tool_groups_skips_empty_ids_and_foreign_results():
    messages = [
        Message(role=MessageRole.SYSTEM, content="s"),
        Message(role=MessageRole.USER, content="u"),
        Message(
            role=MessageRole.ASSISTANT,
            content="",
            tool_calls=[_call(""), _call("")],
        ),
        _tool_result("c0", "x"),
        _assistant("c1"),
        _tool_result("other", "y"),
        _tool_result("c1", "z"),
    ]
    meta = [
        {"round_id": None},
        {"round_id": ROUND},
        {"round_id": ROUND},
        {"round_id": ROUND},
        {"round_id": ROUND},
        {"round_id": ROUND},
        {"round_id": ROUND},
    ]
    groups = chat_context._complete_tool_groups(
        messages, meta, current_user_index=1, active_round_id=ROUND
    )
    assert [group["call_ids"] for group in groups] == [["c1"]]


def test_compact_tool_groups_skips_unaddressable_and_short_results(monkeypatch):
    messages = [
        Message(role=MessageRole.SYSTEM, content="s"),
        Message(role=MessageRole.USER, content="u"),
        _assistant("c0"),
        Message(
            role=MessageRole.TOOL,
            name="bash",
            content=[ContentPart(type=ContentType.TEXT, text="x")],
            tool_call_id="c0",
        ),
        _assistant("c1"),
        _tool_result("c1", "tiny"),
        _assistant("c2"),
        _tool_result("c2", "z" * 100),
    ]
    meta = [{"round_id": ROUND}] * len(messages)
    result, changed, covered = chat_context._compact_tool_groups(
        messages,
        meta,
        budget=0,
        hard_budget=0,
        tool_definition_tokens=0,
        current_user_index=1,
        model_id=None,
        provider=None,
        replacements={"c1": "a much longer replacement marker"},
        active_round_id=ROUND,
    )
    assert changed is False
    assert covered == []
    assert result == messages


# ---------------------------------------------------------------------------
# chat_context: checkpoint restore/compaction fallback boundaries
# ---------------------------------------------------------------------------


def _entry(call_id="c0", content='{"success": true}'):
    entry = context_checkpoint.build_entry(
        context_checkpoint.ToolResultSource(
            tool_call_id=call_id, tool_name="bash", content=content, round_id=ROUND
        )
    )
    assert entry is not None
    return entry


@pytest.mark.asyncio
async def test_restore_checkpoint_skips_scope_groups_and_loaded_states(monkeypatch):
    messages = [
        Message(role=MessageRole.SYSTEM, content="s"),
        Message(role=MessageRole.USER, content="u"),
        _assistant("c0"),
        _tool_result("c0", "ok"),
    ]
    meta = [{"round_id": ROUND}] * len(messages)

    assert (
        await chat_context._restore_round_checkpoint(messages, meta, None, None, 1)
        == messages
    )

    no_groups = [
        Message(role=MessageRole.SYSTEM, content="s"),
        Message(role=MessageRole.USER, content="u"),
    ]
    assert (
        await chat_context._restore_round_checkpoint(
            no_groups, meta[:2], uuid4(), ROUND, 1
        )
        == no_groups
    )

    monkeypatch.setattr(
        context_checkpoint, "load_round_checkpoint", AsyncMock(return_value=None)
    )
    assert (
        await chat_context._restore_round_checkpoint(messages, meta, uuid4(), ROUND, 1)
        == messages
    )

    empty = context_checkpoint.LoadedCheckpoint(
        run_id=uuid4(), round_id=str(ROUND), entries={}
    )
    monkeypatch.setattr(
        context_checkpoint, "load_round_checkpoint", AsyncMock(return_value=empty)
    )
    assert (
        await chat_context._restore_round_checkpoint(messages, meta, uuid4(), ROUND, 1)
        == messages
    )


@pytest.mark.asyncio
async def test_restore_semantic_checkpoint_without_long_host_stays_raw(monkeypatch):
    messages = [
        Message(role=MessageRole.SYSTEM, content="s"),
        Message(role=MessageRole.USER, content="u"),
        _assistant("c0"),
        _tool_result("c0", "ok"),
    ]
    meta = [{"round_id": ROUND}] * len(messages)
    entry = _entry("c0", "ok")
    entries = {"c0": entry}
    sources = {
        "c0": context_checkpoint.ToolResultSource(
            tool_call_id="c0", tool_name="bash", content="ok", round_id=ROUND
        )
    }
    groups = chat_context._complete_tool_groups(
        messages, meta, current_user_index=1, active_round_id=ROUND
    )
    transcript = chat_context._checkpoint_transcript(
        messages, groups, 1, entries, sources
    )
    loaded = context_checkpoint.LoadedCheckpoint(
        run_id=uuid4(),
        round_id=str(ROUND),
        entries=entries,
        mode="semantic",
        summary_text=SUMMARY,
        source_sha256=context_checkpoint.content_version_hash(
            chat_context._render_summary_transcript(transcript)
        ),
    )
    monkeypatch.setattr(
        context_checkpoint, "load_round_checkpoint", AsyncMock(return_value=loaded)
    )
    monkeypatch.setattr(
        context_checkpoint,
        "active_branch_version_hashes",
        AsyncMock(return_value={"c0": entry["content_sha256"]}),
    )
    assert (
        await chat_context._restore_round_checkpoint(messages, meta, uuid4(), ROUND, 1)
        == messages
    )


def _round_view(count=4, content_prefix="result"):
    messages = [
        Message(role=MessageRole.SYSTEM, content="s"),
        Message(role=MessageRole.USER, content="u"),
    ]
    meta = [{"round_id": None}, {"round_id": ROUND}]
    for index in range(count):
        call_id = f"c{index}"
        messages.append(_assistant(call_id))
        messages.append(_tool_result(call_id, content_prefix + "-" + "x" * 4000))
        meta.append({"round_id": ROUND})
        meta.append({"round_id": ROUND})
    return messages, meta


@pytest.mark.asyncio
async def test_compact_active_round_without_durable_round_returns_raw(monkeypatch):
    messages, meta = _round_view(1)
    for entry in meta:
        entry["round_id"] = None
    result = await chat_context._compact_active_round(
        messages,
        meta,
        agent=_agent(),
        conversation=_conversation(),
        conversation_id=None,
        current_user_index=1,
        active_round_id=None,
        budget=0,
        hard_budget=0,
        tool_definition_tokens=0,
        model_id="model",
        tokenizer_model_id=None,
        provider=None,
    )
    assert result.changed is False
    assert result.messages == messages


@pytest.mark.asyncio
async def test_compact_active_round_skips_non_text_results(monkeypatch):
    messages = [
        Message(role=MessageRole.SYSTEM, content="s"),
        Message(role=MessageRole.USER, content="u"),
        _assistant("c0"),
        Message(
            role=MessageRole.TOOL,
            name="bash",
            content=[ContentPart(type=ContentType.TEXT, text="x")],
            tool_call_id="c0",
        ),
    ]
    meta = [{"round_id": ROUND}] * len(messages)
    result = await chat_context._compact_active_round(
        messages,
        meta,
        agent=_agent(),
        conversation=_conversation(),
        conversation_id=uuid4(),
        current_user_index=1,
        active_round_id=ROUND,
        budget=0,
        hard_budget=0,
        tool_definition_tokens=0,
        model_id="model",
        tokenizer_model_id=None,
        provider=None,
    )
    assert result.changed is False


@pytest.mark.asyncio
async def test_compact_active_round_drops_unaddressable_entry(monkeypatch):
    messages = [
        Message(role=MessageRole.SYSTEM, content="s"),
        Message(role=MessageRole.USER, content="u"),
        _assistant("c0"),
        _tool_result("c0", '{"kind": "asset.view"}', name="view_asset"),
    ]
    meta = [{"round_id": ROUND}] * len(messages)
    result = await chat_context._compact_active_round(
        messages,
        meta,
        agent=_agent(),
        conversation=_conversation(),
        conversation_id=uuid4(),
        current_user_index=1,
        active_round_id=ROUND,
        budget=0,
        hard_budget=0,
        tool_definition_tokens=0,
        model_id="model",
        tokenizer_model_id=None,
        provider=None,
    )
    assert result.changed is False


@pytest.mark.asyncio
async def test_compact_active_round_downgrades_when_semantic_view_over_budget(
    monkeypatch,
):
    messages, meta = _round_view(4)
    monkeypatch.setattr(
        chat_context, "_estimate_message_tokens", lambda *_a, **_k: 1_000
    )

    async def summarize(**_kwargs):
        return SUMMARY

    monkeypatch.setattr(chat_context, "_summarize_context", summarize)
    result = await chat_context._compact_active_round(
        messages,
        meta,
        agent=_agent(),
        conversation=_conversation(),
        conversation_id=uuid4(),
        current_user_index=1,
        active_round_id=ROUND,
        budget=1,
        hard_budget=1,
        tool_definition_tokens=0,
        model_id="model",
        tokenizer_model_id=None,
        provider=None,
    )
    assert result.changed is True
    assert result.diagnostics is not None
    assert result.diagnostics["mode"] == "readback_only"
    assert result.diagnostics["reason"] == "semantic_view_over_budget"


def _compression():
    return chat_context.CompressionMeta(
        stage="none", before_tokens=1, after_tokens=1, input_budget=100
    )


@pytest.mark.asyncio
async def test_persist_checkpoint_noop_and_diagnostics_paths(monkeypatch):
    assert (
        await chat_context._persist_active_round_checkpoint(
            None, messages=[], compression=_compression()
        )
        is None
    )

    compression = _compression()
    await chat_context._persist_active_round_checkpoint(
        {"entries": [], "mode": "semantic", "summary_text": SUMMARY},
        messages=[],
        compression=compression,
    )
    diagnostics = compression.active_round_checkpoint
    assert diagnostics is not None
    assert diagnostics["mode"] == "readback_only"
    assert diagnostics["persisted"] == "not_applied"


@pytest.mark.asyncio
async def test_persist_checkpoint_no_run_and_unexpected_save_status(monkeypatch):
    entry = _entry()
    marker = context_checkpoint.omission_marker(entry["ref"])
    messages = [
        Message(role=MessageRole.SYSTEM, content="s"),
        Message(
            role=MessageRole.TOOL,
            name="bash",
            content=marker,
            tool_call_id="c0",
        ),
    ]
    base = {
        "entries": [entry],
        "mode": "readback_only",
        "summary_text": None,
        "version_hashes": {"c0": entry["content_sha256"]},
        "loaded": None,
    }

    compression = _compression()
    await chat_context._persist_active_round_checkpoint(
        {**base, "conversation_id": None, "round_id": str(ROUND)},
        messages=messages,
        compression=compression,
    )
    assert compression.active_round_checkpoint["persisted"] == "no_run"

    saved = AsyncMock(return_value="no_run")
    monkeypatch.setattr(context_checkpoint, "save_round_checkpoint", saved)
    compression = _compression()
    await chat_context._persist_active_round_checkpoint(
        {**base, "conversation_id": uuid4(), "round_id": str(ROUND)},
        messages=messages,
        compression=compression,
    )
    assert compression.active_round_checkpoint["persisted"] == "no_run"
    assert "round_checkpoint_not_persisted" in (compression.actions or [])


@pytest.mark.asyncio
async def test_finalize_reraises_unexpected_summary_business_error(monkeypatch):
    messages = [
        Message(role=MessageRole.SYSTEM, content="s"),
        Message(role=MessageRole.USER, content="old"),
        Message(role=MessageRole.USER, content="current"),
    ]
    monkeypatch.setattr(chat_context, "_estimate_message_tokens", lambda *_a, **_k: 1)

    async def summarize(**_kwargs):
        raise BusinessError(code=5000, msg_key="unexpected_summary_error")

    monkeypatch.setattr(chat_context, "_summarize_context", summarize)
    plan = chat_context.ContextPlan(
        agent=_agent(),
        conversation=_conversation(),
        messages=messages,
        protected_indexes=set(),
        token_budget=chat_context.TokenBudget(
            context_limit=200_000,
            output_reserve=4_000,
            safety_margin=1_000,
            input_budget=100_000,
        ),
        compression=_compression(),
        compression_config={"enabled": True, "summary_max_tokens": 100},
        trigger_budget=50,
        current_user_index=2,
        tail_start_index=1,
        summarized=[messages[1]],
        previous_summary_text=None,
        meta=[{"round_id": None}, {"round_id": ROUND}, {"round_id": ROUND}],
        will_summarize=True,
        model_id="model",
        tokenizer_model_id=None,
        provider=None,
        tool_definition_tokens=0,
        history_override_is_none=True,
        current_user_message_id=None,
        exclude_message_ids=None,
        history_before_message_created_at=None,
        protected_round_id=None,
    )
    with pytest.raises(BusinessError, match="unexpected_summary_error"):
        await plan.finalize()


# ---------------------------------------------------------------------------
# chat_context: remaining short-marker and empty-transcript branches
# ---------------------------------------------------------------------------


def test_apply_result_markers_keeps_short_contents():
    messages = [
        Message(
            role=MessageRole.TOOL,
            name="bash",
            content="x",
            tool_call_id="c0",
        )
    ]
    result, applied = chat_context._apply_result_markers(
        messages, [0], {"c0": "a much longer marker"}
    )
    assert applied == []
    assert result[0].content == "x"


def test_checkpoint_transcript_without_entries_returns_empty():
    messages = [
        Message(role=MessageRole.SYSTEM, content="s"),
        Message(role=MessageRole.USER, content="u"),
    ]
    assert chat_context._checkpoint_transcript(messages, [], 1, {}, {}) == []


@pytest.mark.asyncio
async def test_compact_active_round_post_apply_budget_downgrade(monkeypatch):
    messages, meta = _round_view(4)

    def estimate(batch, **_kwargs):
        for message in batch:
            content = getattr(message, "content", None)
            if (
                isinstance(content, str)
                and content.startswith("[Active-round semantic checkpoint")
                and SUMMARY in content
            ):
                return 10_000
        return 1

    monkeypatch.setattr(chat_context, "_estimate_message_tokens", estimate)
    monkeypatch.setattr(chat_context, "count_tokens", lambda *_a, **_k: 1)

    async def summarize(**_kwargs):
        return SUMMARY

    monkeypatch.setattr(chat_context, "_summarize_context", summarize)
    result = await chat_context._compact_active_round(
        messages,
        meta,
        agent=_agent(),
        conversation=_conversation(),
        conversation_id=uuid4(),
        current_user_index=1,
        active_round_id=ROUND,
        budget=1,
        hard_budget=602,
        tool_definition_tokens=0,
        model_id="model",
        tokenizer_model_id=None,
        provider=None,
    )
    assert result.diagnostics["reason"] == "semantic_view_over_budget"
    assert result.diagnostics["mode"] == "readback_only"


# ---------------------------------------------------------------------------
# agent_run_worker: small pure helpers and tool catalog branches
# ---------------------------------------------------------------------------


def test_payload_api_key_id_and_sse_format_helpers():
    from app.services import agent_run_worker as worker

    assert worker._payload_api_key_id({"api_key_id": None}) is None
    assert worker._payload_api_key_id({"api_key_id": "not-a-uuid"}) is None
    key = uuid4()
    assert worker._payload_api_key_id({"api_key_id": str(key)}) == key
    assert worker._format_sse("done", {"ok": True}) == (
        'event: done\ndata: {"ok": true}\n\n'
    )


def test_history_override_has_tool_result_ignores_malformed_entries():
    from app.services.agent_run_worker import _history_override_has_tool_result

    assert _history_override_has_tool_result("nope") is False
    assert _history_override_has_tool_result([None, "x", 3]) is False
    assert (
        _history_override_has_tool_result(
            [
                {"role": "assistant", "tool_calls": "not-a-list"},
                {"role": "assistant", "tool_calls": [None, {"id": 5}]},
                {"role": "tool", "tool_call_id": "c0", "content": "ok"},
            ]
        )
        is False
    )
    assert (
        _history_override_has_tool_result(
            [
                {
                    "role": "assistant",
                    "tool_calls": [
                        {"id": "c0", "function": {"name": "bash"}},
                    ],
                },
                {"role": "tool", "tool_call_id": "c0", "content": "ok"},
            ]
        )
        is True
    )


@pytest.mark.asyncio
async def test_bind_execute_tool_call_routes_document_tools(monkeypatch):
    from app.services import agent_run_worker as worker
    from app.services.document_agent import DOCUMENT_OUTLINE_TOOL

    document = AsyncMock(return_value="document-result")
    base = AsyncMock(return_value="base-result")
    monkeypatch.setattr("app.services.document_agent.execute_document_tool", document)
    monkeypatch.setattr("app.api.v1.endpoints.chat_tools.execute_tool_call", base)
    discovery = SimpleNamespace(
        handles=lambda _name: False,
        is_visible=lambda _name: True,
        touch=lambda _name: None,
        execute=AsyncMock(),
    )
    runner = worker._bind_execute_tool_call(discovery)
    assert await runner(DOCUMENT_OUTLINE_TOOL, {}) == "document-result"
    document.assert_awaited_once_with(DOCUMENT_OUTLINE_TOOL, {})
    base.assert_not_awaited()


@pytest.mark.asyncio
async def test_load_authorized_tools_dedupes_catalog_and_readback(monkeypatch):
    from contextlib import nullcontext

    from app.services import agent_run_worker as worker
    from app.services.document_agent import DOCUMENT_OUTLINE_TOOL

    def schema(name):
        return {
            "type": "function",
            "function": {"name": name, "description": "", "parameters": {}},
        }

    mock_document_context = object()
    monkeypatch.setattr(
        "app.services.document_agent.load_document_context",
        AsyncMock(return_value=mock_document_context),
    )
    monkeypatch.setattr(
        "app.services.document_agent.set_document_context", lambda _ctx: None
    )
    monkeypatch.setattr(
        "app.services.tool_context.tool_identity_scope",
        lambda _identity: nullcontext(),
    )
    monkeypatch.setattr(worker, "_run_tool_identity", lambda _payload: {})
    monkeypatch.setattr(
        worker,
        "_load_tools",
        AsyncMock(
            return_value=[
                schema(DOCUMENT_OUTLINE_TOOL),
                schema("read_tool_result"),
                schema("ask_user"),
            ]
        ),
    )
    monkeypatch.setattr(
        "app.api.v1.endpoints.chat_helpers.asset_tools.build_asset_tools",
        lambda: [schema("asset_read")],
    )
    monkeypatch.setattr(
        worker,
        "_build_tool_discovery_state",
        AsyncMock(return_value=None),
    )
    tools_openai, _tools, discovery = await worker._load_authorized_tools(
        {"history_override": [{"role": "tool", "content": f"see tr1:{ROUND}:call-1"}]},
        SimpleNamespace(id=uuid4(), team_id=None),
        user_id=uuid4(),
        non_stream=True,
    )
    names = [tool["function"]["name"] for tool in tools_openai]
    assert names[:2] == [DOCUMENT_OUTLINE_TOOL, "read_tool_result"]
    assert "document_search" in names
    assert "asset_read" in names
    assert "ask_user" not in names
    assert names.count(DOCUMENT_OUTLINE_TOOL) == 1
    assert names.count("read_tool_result") == 1
    assert discovery is None


# ---------------------------------------------------------------------------
# agent_run_worker: formatter persistence, failure canonical, and run lifecycle
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_run_formatter_persists_compression_only_for_matching_round(
    monkeypatch,
):
    from app.services import agent_run_worker as worker

    class _Query:
        def __init__(self, fresh):
            self.fresh = fresh

        def using_db(self, _conn):
            return self

        def select_for_update(self):
            return self

        async def first(self):
            return self.fresh

    @asynccontextmanager
    async def transaction(*_args, **_kwargs):
        yield object()

    monkeypatch.setattr(worker, "in_transaction", transaction)

    async def exercise(fresh):
        class _AgentRun:
            @classmethod
            def filter(cls, **_kwargs):
                return _Query(fresh)

        monkeypatch.setattr(worker, "AgentRun", _AgentRun)
        stream = SimpleNamespace(publish=AsyncMock())
        run = SimpleNamespace(id=uuid4(), active_round_id=ROUND)
        formatter = worker.MicroBatchingCollector(
            event_queue=asyncio.Queue(),
            stream=stream,
            run=run,
            canonical_message_id=uuid4(),
        )
        await formatter.event_queue.put(("compression_end", {"stage": "macro"}))
        await formatter.event_queue.put(None)
        await formatter.run_loop()
        return stream, run

    mismatched = SimpleNamespace(
        active_round_id=uuid4(), worker_payload={}, save=AsyncMock()
    )
    stream, run = await exercise(mismatched)
    mismatched.save.assert_not_awaited()
    assert stream.publish.await_args_list[0].args[0] == "compression_end"

    failing = SimpleNamespace(
        active_round_id=ROUND,
        worker_payload={},
        save=AsyncMock(side_effect=RuntimeError("db down")),
    )
    stream, run = await exercise(failing)
    failing.save.assert_awaited_once()
    assert stream.publish.await_args_list[0].args[0] == "compression_end"


@pytest.mark.asyncio
async def test_collector_begin_round_reanchors_the_projection():
    """A new assistant round must not inherit the previous row's cached parts."""
    from app.services import agent_run_worker as worker

    old_canonical = uuid4()
    new_canonical = uuid4()
    collector = worker.MicroBatchingCollector(
        event_queue=asyncio.Queue(),
        stream=SimpleNamespace(publish=AsyncMock()),
        run=None,
        canonical_message_id=old_canonical,
    )
    collector.cached_projection = {
        "message_id": str(old_canonical),
        "text": "first answer",
        "reasoning": "",
        "parts": [{"type": "text", "text": "first answer"}],
    }
    collector.cached_projection_sequence = 5
    collector.cached_projection_part_index = 3

    await collector.begin_round(new_canonical, sequence=9)

    assert collector.canonical_message_id == new_canonical
    assert collector.cached_projection == {
        "message_id": str(new_canonical),
        "text": "",
        "reasoning": "",
        "parts": [],
    }
    # The stream cursor moves with the new round instead of rewinding.
    assert collector.cached_projection_sequence == 9
    assert collector.cached_projection_part_index == 0


class _EventRows:
    def __init__(self, rows):
        self.rows = list(rows)

    def order_by(self, *_args):
        return self

    def limit(self, limit):
        self.rows = self.rows[:limit]
        return self

    def __await__(self):
        async def result():
            return list(self.rows)

        return result().__await__()


@pytest.mark.asyncio
async def test_collector_restore_round_keeps_paused_projection_and_replays_gap(
    monkeypatch,
):
    """A resumed assistant must keep its pre-pause content in the projection."""
    from app.services import agent_run_worker as worker

    canonical = uuid4()
    paused = {
        "message_id": str(canonical),
        "text": "partial answer",
        "reasoning": "thinking",
        "parts": [
            {"type": "reasoning", "text": "thinking", "state": "done"},
            {
                "type": "tool_call",
                "payload": {"name": "ask_user"},
                "part_index": 0,
                "round_id": None,
            },
        ],
        "through_sequence": 7,
    }
    rows = [
        SimpleNamespace(
            sequence=8, event_type="content_delta", payload={"delta": " tail"}
        ),
        SimpleNamespace(
            sequence=9, event_type="tool_result", payload={"tool_call_id": "c1"}
        ),
    ]
    monkeypatch.setattr(
        worker,
        "AgentRunEvent",
        SimpleNamespace(filter=lambda **_kwargs: _EventRows(rows)),
    )
    run = SimpleNamespace(
        id=uuid4(),
        active_round_id=ROUND,
        active_projection=paused,
        stream_sequence=9,
    )
    collector = worker.MicroBatchingCollector(
        event_queue=asyncio.Queue(),
        stream=SimpleNamespace(publish=AsyncMock()),
        run=run,
        canonical_message_id=uuid4(),
    )

    await collector.restore_round(canonical)

    assert collector.canonical_message_id == canonical
    assert collector.cached_projection["message_id"] == str(canonical)
    assert collector.cached_projection["text"] == "partial answer tail"
    assert collector.cached_projection["reasoning"] == "thinking"
    types = [part["type"] for part in collector.cached_projection["parts"]]
    assert types == ["reasoning", "tool_call", "text", "tool_result"]
    # Replayed non-delta events must keep the shared part indices unique.
    assert collector.cached_projection_part_index == 2
    # The cursor covers the replayed gap so the next save cannot skip it.
    assert collector.cached_projection_sequence == 9

    # The next collected event appends to the restored row instead of
    # replacing it with a post-resume-only snapshot.
    await collector._update_cached_projection("content_delta", {"delta": " more"}, 10)
    assert collector.cached_projection["text"] == "partial answer tail more"
    assert collector.cached_projection_sequence == 10


@pytest.mark.asyncio
async def test_collector_restore_round_ignores_another_message_projection(
    monkeypatch,
):
    """A stale checkpoint is rebuilt from this assistant's durable events."""
    from app.services import agent_run_worker as worker

    canonical = uuid4()
    previous = uuid4()
    filtered: list[dict] = []
    rows = [
        SimpleNamespace(
            sequence=1,
            event_type="content_delta",
            payload={"delta": "current"},
            envelope={"message_id": str(canonical)},
        ),
        SimpleNamespace(
            sequence=2,
            event_type="content_delta",
            payload={"delta": " previous"},
            envelope={"message_id": str(previous)},
        ),
        SimpleNamespace(
            sequence=3,
            event_type="tool_call",
            payload={"name": "lookup"},
            envelope={"message_id": str(canonical)},
        ),
    ]

    def _filter(**kwargs):
        filtered.append(kwargs)
        return _EventRows(rows)

    monkeypatch.setattr(worker, "AgentRunEvent", SimpleNamespace(filter=_filter))
    run = SimpleNamespace(
        id=uuid4(),
        active_round_id=ROUND,
        active_projection={
            "message_id": str(previous),
            "text": "previous round",
            "reasoning": "",
            "parts": [{"type": "text", "text": "previous round"}],
            "through_sequence": 4,
        },
        stream_sequence=4,
    )
    collector = worker.MicroBatchingCollector(
        event_queue=asyncio.Queue(),
        stream=SimpleNamespace(publish=AsyncMock()),
        run=run,
    )

    await collector.restore_round(canonical)

    assert collector.canonical_message_id == canonical
    # The other row's projection is never adopted; this row's own events are.
    assert filtered and filtered[0]["sequence__gt"] == 0
    assert collector.cached_projection["message_id"] == str(canonical)
    assert collector.cached_projection["text"] == "current"
    assert [part["type"] for part in collector.cached_projection["parts"]] == [
        "text",
        "tool_call",
    ]
    assert collector.cached_projection_part_index == 1
    # The cursor advances across the skipped row too, so the next save cannot
    # jump over unreplayed content.
    assert collector.cached_projection_sequence == 3
    assert collector.projection_degraded is False


@pytest.mark.asyncio
async def test_collector_restore_round_rebuilds_without_a_checkpoint(monkeypatch):
    """A missing checkpoint must not silently skip pre-pause events."""
    from app.services import agent_run_worker as worker

    canonical = uuid4()
    previous = uuid4()
    rows = [
        SimpleNamespace(
            sequence=1,
            event_type="message_start",
            payload={},
            envelope={"message_id": str(canonical)},
        ),
        SimpleNamespace(
            sequence=2,
            event_type="content_delta",
            payload={"delta": "rebuilt answer"},
            envelope={"message_id": str(canonical)},
        ),
        SimpleNamespace(
            sequence=3,
            event_type="content_delta",
            payload={"delta": " previous round"},
            envelope={"message_id": str(previous)},
        ),
        SimpleNamespace(
            sequence=4,
            event_type="tool_result",
            payload={"tool_call_id": "c1"},
            envelope={"message_id": str(canonical)},
        ),
    ]
    requested: list[int] = []

    def _filter(**kwargs):
        requested.append(kwargs["sequence__gt"])
        return _EventRows(rows)

    monkeypatch.setattr(worker, "AgentRunEvent", SimpleNamespace(filter=_filter))
    run = SimpleNamespace(
        id=uuid4(),
        active_round_id=ROUND,
        active_projection=None,
        stream_sequence=4,
    )
    collector = worker.MicroBatchingCollector(
        event_queue=asyncio.Queue(),
        stream=SimpleNamespace(publish=AsyncMock()),
        run=run,
        canonical_message_id=uuid4(),
    )

    await collector.restore_round(canonical)

    assert requested == [0]
    assert collector.cached_projection["message_id"] == str(canonical)
    assert collector.cached_projection["text"] == "rebuilt answer"
    assert [part["type"] for part in collector.cached_projection["parts"]] == [
        "text",
        "tool_result",
    ]
    assert collector.cached_projection_part_index == 1
    assert collector.cached_projection_sequence == 4
    assert collector.projection_degraded is False


@pytest.mark.asyncio
async def test_collector_restore_round_stops_at_an_event_gap(monkeypatch):
    from app.services import agent_run_worker as worker

    canonical = uuid4()
    rows = [
        SimpleNamespace(sequence=9, event_type="tool_call", payload={"name": "x"}),
    ]
    monkeypatch.setattr(
        worker,
        "AgentRunEvent",
        SimpleNamespace(filter=lambda **_kwargs: _EventRows(rows)),
    )
    run = SimpleNamespace(
        id=uuid4(),
        active_round_id=ROUND,
        active_projection={
            "message_id": str(canonical),
            "text": "paused",
            "reasoning": "",
            "parts": [{"type": "text", "text": "paused"}],
            "through_sequence": 7,
        },
        stream_sequence=10,
    )
    collector = worker.MicroBatchingCollector(
        event_queue=asyncio.Queue(),
        stream=SimpleNamespace(publish=AsyncMock()),
        run=run,
    )

    await collector.restore_round(canonical)

    assert collector.projection_degraded is True
    assert collector.cached_projection["text"] == "paused"
    assert len(collector.cached_projection["parts"]) == 1
    assert collector.cached_projection_sequence == 7
    # A degraded collector refuses to advance the cursor past the missing
    # rows, so the last durable snapshot stays authoritative.
    persist = AsyncMock()
    monkeypatch.setattr(collector, "_persist_cached_projection", persist)
    await collector._update_cached_projection("content_delta", {"delta": "leak"}, 9)
    assert collector.cached_projection["text"] == "paused"
    assert collector.cached_projection_sequence == 7
    persist.assert_not_awaited()


@pytest.mark.asyncio
async def test_collector_restore_round_pages_until_caught_up(monkeypatch):
    from app.services import agent_run_worker as worker

    canonical = uuid4()
    page = worker.MicroBatchingCollector.PROJECTION_REPLAY_PAGE
    rows = [
        SimpleNamespace(
            sequence=8 + index, event_type="content_delta", payload={"delta": "x"}
        )
        for index in range(page + 1)
    ]
    requested: list[int] = []

    class _PagedQuery:
        def __init__(self, after):
            self._rows = [row for row in rows if row.sequence > after]

        def order_by(self, *_args):
            return self

        def limit(self, limit):
            self._rows = self._rows[:limit]
            return self

        def __await__(self):
            async def result():
                return list(self._rows)

            return result().__await__()

    def _filter(**kwargs):
        requested.append(kwargs["sequence__gt"])
        return _PagedQuery(kwargs["sequence__gt"])

    monkeypatch.setattr(worker, "AgentRunEvent", SimpleNamespace(filter=_filter))
    run = SimpleNamespace(
        id=uuid4(),
        active_round_id=ROUND,
        active_projection={
            "message_id": str(canonical),
            "text": "pre",
            "reasoning": "",
            "parts": [{"type": "text", "text": "pre"}],
            "through_sequence": 7,
        },
        stream_sequence=8 + page,
    )
    collector = worker.MicroBatchingCollector(
        event_queue=asyncio.Queue(),
        stream=SimpleNamespace(publish=AsyncMock()),
        run=run,
    )

    await collector.restore_round(canonical)

    assert collector.projection_degraded is False
    # The second page is fetched from the last applied sequence, so no row is
    # left between the restored cursor and the next projection save.
    assert requested == [7, 7 + page]
    assert collector.cached_projection_sequence == 8 + page
    assert collector.cached_projection["text"] == "pre" + "x" * (page + 1)


@pytest.mark.asyncio
async def test_collector_begin_round_reenables_a_degraded_projection():
    from app.services import agent_run_worker as worker

    collector = worker.MicroBatchingCollector(
        event_queue=asyncio.Queue(),
        stream=SimpleNamespace(publish=AsyncMock()),
        run=None,
    )
    collector.canonical_message_id = uuid4()
    collector.cached_projection = {
        "message_id": "old",
        "text": "old",
        "reasoning": "",
        "parts": [],
    }
    collector.cached_projection_sequence = 9
    collector.projection_degraded = True
    new_canonical = uuid4()

    await collector.begin_round(new_canonical, sequence=12)

    assert collector.projection_degraded is False
    assert collector.cached_projection["message_id"] == str(new_canonical)
    assert collector.cached_projection_sequence == 12


@pytest.mark.asyncio
async def test_collector_restore_round_without_usable_projection(monkeypatch):
    from app.services import agent_run_worker as worker

    canonical = uuid4()

    async def _runs_without_replay(run_obj):
        return worker.MicroBatchingCollector(
            event_queue=asyncio.Queue(),
            stream=SimpleNamespace(publish=AsyncMock()),
            run=run_obj,
        )

    monkeypatch.setattr(
        worker, "AgentRunEvent", SimpleNamespace(filter=lambda **_kw: _EventRows([]))
    )

    # No run handle at all: only the canonical id is adopted.
    detached = await _runs_without_replay(None)
    await detached.restore_round(canonical)
    assert detached.canonical_message_id == canonical
    assert detached.cached_projection is None
    assert detached.projection_degraded is False

    # Missing and empty checkpoints are rebuilt from the durable event log so
    # the next post-resume save cannot skip pre-pause rows.
    fresh_run = await _runs_without_replay(
        SimpleNamespace(id=uuid4(), active_projection=None, stream_sequence=0)
    )
    await fresh_run.restore_round(canonical)
    assert fresh_run.cached_projection == {
        "message_id": str(canonical),
        "text": "",
        "reasoning": "",
        "parts": [],
    }
    assert fresh_run.cached_projection_sequence == 0
    assert fresh_run.projection_degraded is False

    empty_checkpoint = await _runs_without_replay(
        SimpleNamespace(id=uuid4(), active_projection={}, stream_sequence=2)
    )
    await empty_checkpoint.restore_round(canonical)
    assert empty_checkpoint.cached_projection["message_id"] == str(canonical)
    assert empty_checkpoint.projection_degraded is False

    # A non-dict projection, a projection without parts and one without a
    # cursor cannot be reconciled, so the collector stops updating it.
    for stored in (
        SimpleNamespace(message_id=str(canonical)),
        {"message_id": str(canonical)},
        {"message_id": str(canonical), "parts": []},
    ):
        collector = await _runs_without_replay(
            SimpleNamespace(id=uuid4(), active_projection=stored)
        )
        await collector.restore_round(canonical)
        assert collector.cached_projection is None
        assert collector.projection_degraded is True

    stored = {
        "message_id": str(canonical),
        "text": "kept",
        "reasoning": "",
        "parts": [{"type": "text", "text": "kept"}],
        "through_sequence": 3,
    }
    # Without a run id there is nothing to replay against.
    without_id = await _runs_without_replay(SimpleNamespace(active_projection=stored))
    await without_id.restore_round(canonical)
    assert without_id.cached_projection["text"] == "kept"
    assert without_id.projection_degraded is True

    # A replay failure keeps the restored cache but disables its mutation.
    def _filter_raises(**_kwargs):
        raise RuntimeError("db down")

    monkeypatch.setattr(worker, "AgentRunEvent", SimpleNamespace(filter=_filter_raises))
    restored = await _runs_without_replay(
        SimpleNamespace(
            id=uuid4(),
            active_projection=stored,
        )
    )
    await restored.restore_round(canonical)
    assert restored.cached_projection["text"] == "kept"
    assert restored.cached_projection_sequence == 3
    assert restored.projection_degraded is True


@pytest.mark.asyncio
async def test_collector_external_event_folds_resume_tool_result_into_snapshot(
    monkeypatch,
):
    from app.services import agent_run_worker as worker

    canonical = uuid4()
    saved = []

    class _FreshRun:
        id = uuid4()
        worker_generation = 1
        stream_sequence = 6
        active_projection = None

        async def save(self, using_db=None, update_fields=None):
            saved.append(self.active_projection)

    fresh = _FreshRun()

    class _Query:
        def using_db(self, _conn):
            return self

        def select_for_update(self):
            return self

        async def first(self):
            return fresh

    class _AgentRun:
        @classmethod
        def filter(cls, **_kwargs):
            return _Query()

    @asynccontextmanager
    async def _transaction(*_args, **_kwargs):
        yield object()

    monkeypatch.setattr(worker, "AgentRun", _AgentRun)
    monkeypatch.setattr(worker, "in_transaction", _transaction)
    monkeypatch.setattr(
        worker, "AgentRunEvent", SimpleNamespace(filter=lambda **_kw: _EventRows([]))
    )
    run = SimpleNamespace(
        id=fresh.id,
        active_round_id=ROUND,
        worker_generation=1,
        stream_sequence=8,
        active_projection={
            "message_id": str(canonical),
            "text": "pre",
            "reasoning": "",
            "parts": [{"type": "text", "text": "pre"}],
            "through_sequence": 5,
        },
    )
    collector = worker.MicroBatchingCollector(
        event_queue=asyncio.Queue(),
        stream=SimpleNamespace(publish=AsyncMock(), worker_generation=1),
        run=run,
    )
    await collector.restore_round(canonical)

    # Startup publishes the resumed tool result directly at sequence 6.
    await collector.observe_external_event("tool_result", {"tool_call_id": "c1"}, 6)
    assert saved[-1]["through_sequence"] == 6
    assert [part["type"] for part in saved[-1]["parts"]] == ["text", "tool_result"]

    # The next collected events advance the cursor without dropping it.
    await collector._update_cached_projection("content_delta", {"delta": "x"}, 7)
    fresh.stream_sequence = 8
    await collector._update_cached_projection("tool_progress", {"stage": "run"}, 8)

    persisted = saved[-1]
    assert persisted["through_sequence"] == 8
    assert persisted["text"] == "prex"
    assert [part["type"] for part in persisted["parts"]] == [
        "text",
        "tool_result",
        "text",
        "tool_progress",
    ]


@pytest.mark.asyncio
async def test_failure_canonical_message_resolution_fallbacks(monkeypatch):
    from app.services import agent_run_worker as worker

    run = SimpleNamespace(
        canonical_message_id=uuid4(), id=uuid4(), active_round_id=ROUND
    )
    conversation = SimpleNamespace(id=uuid4())
    existing = SimpleNamespace(id=run.canonical_message_id)
    monkeypatch.setattr(worker.Message, "get_or_none", AsyncMock(return_value=existing))
    assert (
        await worker._failure_canonical_message(
            run=run, payload={}, conversation=conversation, canonical=None
        )
        is existing
    )

    monkeypatch.setattr(worker.Message, "get_or_none", AsyncMock(return_value=None))
    assert (
        await worker._failure_canonical_message(
            run=run,
            payload={"user_message_id": "not-a-uuid"},
            conversation=conversation,
            canonical=None,
        )
        is None
    )
    assert (
        await worker._failure_canonical_message(
            run=run,
            payload={"user_message_id": str(uuid4())},
            conversation=conversation,
            canonical=None,
        )
        is None
    )
    assert (
        await worker._failure_canonical_message(
            run=run, payload={}, conversation=None, canonical=None
        )
        is None
    )


def _round_run(status=AgentRunStatus.RUNNING, **values):
    run = SimpleNamespace(
        id=uuid4(),
        agent_id=uuid4(),
        conversation_id=uuid4(),
        user_id=uuid4(),
        mode=SimpleNamespace(value="send"),
        status=status,
        source_message_id=None,
        canonical_message_id=None,
        active_round_id=ROUND,
        started_at=None,
        message_started_at=None,
        first_token_ms=None,
        finished_at=None,
        error_code=None,
        error_message=None,
        pending_tool_call_id=None,
        pending_tool_name=None,
        pending_tool_input=None,
        worker_payload=None,
        cell_task_id=None,
    )
    run.save = AsyncMock(return_value=None)
    for key, value in values.items():
        setattr(run, key, value)
    return run


def _round_result(**values):
    defaults = {
        "waiting_for_user": False,
        "deadline_exceeded": False,
        "manually_stopped": False,
        "max_iterations_reached": False,
        "output_truncated": False,
        "full_content": "answer",
        "full_reasoning": None,
        "aggregate_input_tokens": 0,
        "aggregate_output_tokens": 0,
        "aggregate_cache_read_tokens": 0,
        "aggregate_cache_creation_tokens": 0,
        "aggregate_total_input_tokens": 0,
        "duration_ms": 0,
        "first_token_ms": None,
        "dependency_metrics": [],
        "dependency_metrics_truncated": False,
        "created_message_count": 2,
        "final_round_index": 1,
    }
    defaults.update(values)
    return SimpleNamespace(**defaults)


def _approval_payload(run):
    return {
        "run_id": str(run.id),
        "agent_id": str(run.agent_id),
        "conversation_id": str(run.conversation_id),
        "locale": "en",
        "resume_tool_approval": {
            "execution_id": str(uuid4()),
            "tool_call_id": "call-1",
            "tool_name": "worker_tool",
        },
    }


def _prepare_worker_round(monkeypatch, *, run=None, result=None, loop_callback=None):
    from app.services import agent_run_worker as worker
    from app.services.harness_runtime import AgentLoopContext

    run = run or _round_run()
    result = result or _round_result()
    agent = SimpleNamespace(
        id=run.agent_id, rag_mode=SimpleNamespace(value="off"), team_id=None
    )
    conversation = SimpleNamespace(
        id=run.conversation_id,
        user_id=run.user_id,
        title="title",
        message_count=0,
        token_usage=0,
    )
    user_message = SimpleNamespace(
        id=uuid4(), content="question", rag_context=None, round_id=uuid4()
    )
    canonical = SimpleNamespace(id=uuid4(), branch_parent_id=None, save=AsyncMock())
    stream = SimpleNamespace(seed_sequence=AsyncMock(), publish=AsyncMock())
    context = AgentLoopContext(
        agent=agent,
        conversation=conversation,
        user=SimpleNamespace(id=run.user_id),
        model_id="model",
        tokenizer_model_id=None,
        model_provider=None,
        model_context_limit=None,
        model_max_output_tokens=None,
        model_used="model",
        sandbox_session_id=None,
        round_id=run.active_round_id,
        deadline_seconds=120.0,
    )

    class _Loop:
        def __init__(self):
            self.result = result

        async def run(self):
            if loop_callback is not None:
                await loop_callback(context)
            yield "chunk"

    loop = _Loop()

    async def _rebuild(*_args, **kwargs):
        loop.event_queue = kwargs["event_queue"]
        return context, user_message, loop

    async def transition(current, expected, status, **_kwargs):
        if current.status != expected:
            return None
        current.status = status
        return current

    async def _heartbeat(_run_id, _conversation_id, stop):
        await stop.wait()

    monkeypatch.setattr(worker.agent_run_store, "get_run", AsyncMock(return_value=run))
    monkeypatch.setattr(worker.Agent, "get_or_none", AsyncMock(return_value=agent))
    monkeypatch.setattr(
        worker.Conversation, "get_or_none", AsyncMock(return_value=conversation)
    )
    monkeypatch.setattr(
        worker.Message, "get_or_none", AsyncMock(return_value=canonical)
    )
    monkeypatch.setattr(
        worker, "_create_placeholder", AsyncMock(return_value=canonical)
    )
    monkeypatch.setattr(worker, "_rebuild_context", _rebuild)
    monkeypatch.setattr(worker, "AgentRunStream", lambda _run_id: stream)
    monkeypatch.setattr(
        worker.agent_run_store, "acquire_run_lock", AsyncMock(return_value=True)
    )
    monkeypatch.setattr(worker.agent_run_store, "release_run_lock", AsyncMock())
    monkeypatch.setattr(worker.agent_run_store, "heartbeat_run_lock", _heartbeat)
    monkeypatch.setattr(
        worker.agent_run_store, "has_pending_inputs", AsyncMock(return_value=False)
    )
    monkeypatch.setattr(
        worker.agent_run_store, "consume_next_input", AsyncMock(return_value=None)
    )
    monkeypatch.setattr(worker.agent_run_store, "drop_pending_inputs", AsyncMock())
    monkeypatch.setattr(worker.agent_run_store, "park_run_waiting", AsyncMock())
    monkeypatch.setattr(
        worker.agent_run_store,
        "queue_agent_run_resume_if_approval_terminal",
        AsyncMock(return_value=None),
    )
    monkeypatch.setattr(worker, "_finalize_completed", AsyncMock())
    monkeypatch.setattr(worker, "_finalize_stopped", AsyncMock())
    monkeypatch.setattr(worker, "record_dependency_metrics", AsyncMock())
    monkeypatch.setattr(worker.agent_run_store, "transition_run_if_status", transition)
    monkeypatch.setattr(
        worker.agent_run_store, "record_observability_progress", lambda *a, **k: None
    )
    monkeypatch.setattr(
        worker,
        "sandbox_gateway",
        SimpleNamespace(begin_round=AsyncMock(), finish_round=AsyncMock()),
    )
    return run, stream, canonical, user_message, loop


@pytest.mark.asyncio
async def test_stop_approved_resume_survives_cancel_failure(monkeypatch):
    from app.services import agent_run_worker as worker

    run = _round_run(status=AgentRunStatus.STOPPING)
    monkeypatch.setattr(worker.agent_run_store, "get_run", AsyncMock(return_value=run))
    monkeypatch.setattr(
        "app.services.tool_approvals.cancel_execution",
        AsyncMock(side_effect=RuntimeError("cancel failed")),
    )
    monkeypatch.setattr(worker.agent_run_store, "drop_pending_inputs", AsyncMock())

    async def transition(current, _status, **_kwargs):
        current.status = AgentRunStatus.STOPPED
        return current, True

    monkeypatch.setattr(worker, "_transition_active_run", transition)
    stream = SimpleNamespace(seed_sequence=AsyncMock(), publish=AsyncMock())
    monkeypatch.setattr(worker, "AgentRunStream", lambda _run_id: stream)

    result = await worker.run_agent_round(_approval_payload(run))
    assert result == {"status": AgentRunStatus.STOPPED.value}
    assert ("run_end", {"status": "stopped"}) in [
        call.args for call in stream.publish.await_args_list
    ]


@pytest.mark.asyncio
async def test_stop_approved_resume_lost_transition_paths(monkeypatch):
    from app.services import agent_run_worker as worker

    run = _round_run(status=AgentRunStatus.STOPPING)
    monkeypatch.setattr(worker.agent_run_store, "get_run", AsyncMock(return_value=run))
    monkeypatch.setattr("app.services.tool_approvals.cancel_execution", AsyncMock())
    monkeypatch.setattr(worker.agent_run_store, "drop_pending_inputs", AsyncMock())
    stream = SimpleNamespace(seed_sequence=AsyncMock(), publish=AsyncMock())
    monkeypatch.setattr(worker, "AgentRunStream", lambda _run_id: stream)

    monkeypatch.setattr(
        worker,
        "_transition_active_run",
        AsyncMock(return_value=(None, False)),
    )
    with pytest.raises(LookupError, match="run not found"):
        await worker.run_agent_round(_approval_payload(run))

    monkeypatch.setattr(
        worker,
        "_transition_active_run",
        AsyncMock(side_effect=lambda current, _status, **_kw: (current, False)),
    )
    result = await worker.run_agent_round(_approval_payload(run))
    assert result == {"status": AgentRunStatus.STOPPING.value}


@pytest.mark.asyncio
async def test_approved_resume_without_payload_returns_current_status(monkeypatch):
    from app.services import agent_run_worker as worker

    run = _round_run()
    stopped = _round_run(status=AgentRunStatus.STOPPING)
    run, stream, _canonical, _user, _loop = _prepare_worker_round(monkeypatch, run=run)
    current = _round_run(status=AgentRunStatus.RUNNING)
    monkeypatch.setattr(
        worker.agent_run_store,
        "get_run",
        AsyncMock(side_effect=[run, current]),
    )
    monkeypatch.setattr(
        worker, "_execute_approved_pending_tool", AsyncMock(return_value=None)
    )

    result = await worker.run_agent_round(_approval_payload(run))
    assert result == {"status": AgentRunStatus.RUNNING.value}
    assert worker.agent_run_store.drop_pending_inputs.await_count == 0

    other = _round_run()
    other, stream2, *_ = _prepare_worker_round(monkeypatch, run=other)
    monkeypatch.setattr(
        worker.agent_run_store,
        "get_run",
        AsyncMock(side_effect=[other, stopped]),
    )
    monkeypatch.setattr(
        worker, "_execute_approved_pending_tool", AsyncMock(return_value=None)
    )
    monkeypatch.setattr(
        worker,
        "_transition_active_run",
        AsyncMock(side_effect=lambda current, _status, **_kw: (current, False)),
    )

    result = await worker.run_agent_round(_approval_payload(other))
    assert result == {"status": AgentRunStatus.STOPPING.value}
    assert not any(
        call.args and call.args[0] == "run_end"
        for call in stream2.publish.await_args_list
    )


@pytest.mark.asyncio
async def test_completed_run_stores_document_task_result(monkeypatch):
    from app.services import agent_run_worker as worker

    run = _round_run()
    run, stream, canonical, _user, _loop = _prepare_worker_round(monkeypatch, run=run)
    stored = AsyncMock()
    monkeypatch.setattr(
        "app.services.document_agent.store_document_task_result", stored
    )
    monkeypatch.setattr(
        "app.tasks.memory.schedule_background_memory_extraction", AsyncMock()
    )
    payload = {
        "run_id": str(run.id),
        "agent_id": str(run.agent_id),
        "conversation_id": str(run.conversation_id),
        "locale": "en",
        "message": "question",
        "document_task_id": "task-1",
    }
    result = await worker.run_agent_round(payload)
    assert result == {
        "status": AgentRunStatus.COMPLETED.value,
        "message_id": str(canonical.id),
    }
    stored.assert_awaited_once_with(payload, canonical.id)


@pytest.mark.asyncio
async def test_rebuild_context_registers_discovery_names_and_approval(monkeypatch):
    from app.services import agent_run_worker as worker

    agent = SimpleNamespace(
        id=uuid4(),
        team_id=None,
        rag_mode=SimpleNamespace(value="off"),
        tools_config=[],
        enable_user_input_request=False,
        enable_memory=False,
        enable_attachments=False,
        enable_image_generation=False,
        enable_video_generation=False,
        streaming_config=None,
    )
    conversation = SimpleNamespace(id=uuid4(), user_id=uuid4())
    user_msg = SimpleNamespace(id=uuid4(), rag_context=None, content="q")
    chat_model = SimpleNamespace(
        model_id="db-model",
        tokenizer_model_id=None,
        provider=None,
        context_length=128_000,
        max_output_tokens=None,
        model=SimpleNamespace(),
        input_capabilities=SimpleNamespace(modalities=frozenset()),
    )
    discovery = SimpleNamespace(loaded_names=[])

    async def create_session(**_kwargs):
        return "session"

    monkeypatch.setattr(
        "app.services.sandbox.gateway.sandbox_gateway.create_session",
        create_session,
    )
    monkeypatch.setattr(
        worker, "_load_authorized_tools", AsyncMock(return_value=([], None, discovery))
    )
    monkeypatch.setattr("app.core.i18n.resolve_language", AsyncMock(return_value="en"))
    monkeypatch.setattr("app.core.i18n.set_language", lambda _lang: None)
    monkeypatch.setattr(worker, "_load_tool_display_names", AsyncMock(return_value={}))
    monkeypatch.setattr(
        "app.services.document_agent.current_document_context", lambda: None
    )
    monkeypatch.setattr(
        "app.api.v1.endpoints.chat_helpers.resolve_agent_chat_model",
        AsyncMock(return_value=chat_model),
    )
    monkeypatch.setattr(
        "app.api.v1.endpoints.chat_helpers.get_streaming_config",
        lambda _agent: {
            "tool_timeouts": {},
            "global_timeout": 10.0,
            "idle_timeout": 5.0,
            "heartbeat_interval": 1.0,
        },
    )
    monkeypatch.setattr(
        "app.api.v1.endpoints.chat_helpers.collect_conversation_images",
        lambda *_a, **_k: ([], {}),
    )
    monkeypatch.setattr(
        "app.api.v1.endpoints.chat_helpers.append_generated_images",
        lambda *a, **k: None,
    )
    monkeypatch.setattr(worker, "_visible_messages", AsyncMock(return_value=[]))
    monkeypatch.setattr(worker.Message, "get_or_none", AsyncMock(return_value=user_msg))
    monkeypatch.setattr(
        "app.models.asset.MessageAsset.filter",
        lambda **_kwargs: SimpleNamespace(
            prefetch_related=lambda *_a: SimpleNamespace(
                order_by=lambda *_a: _empty_asset_links()
            )
        ),
    )
    monkeypatch.setattr(
        "app.services.tool_context.get_agent_tool_require_approval",
        lambda _agent, name: name == "bash",
    )
    monkeypatch.setattr(
        worker, "AgentRunStream", lambda _id: SimpleNamespace(seed_sequence=AsyncMock())
    )
    monkeypatch.setattr(
        "app.services.chat_context.build_context_plan",
        AsyncMock(return_value=SimpleNamespace(will_summarize=False, compression=None)),
    )

    loop_context, _loaded, _loop = await worker._rebuild_context(
        {
            "run_id": str(uuid4()),
            "round_id": str(uuid4()),
            "user_message_id": str(user_msg.id),
            "mode": "send",
            "message": "q",
        },
        agent=agent,
        conversation=conversation,
        event_queue=asyncio.Queue(),
    )
    from app.services.tool_discovery import DISCOVERY_TOOL_DISPLAY_NAMES

    for name, label in DISCOVERY_TOOL_DISPLAY_NAMES.items():
        assert loop_context.tool_display_names[name] == label
    assert loop_context.tool_concurrency("bash") == "exclusive"


async def _empty_asset_links():
    return []


@pytest.mark.asyncio
async def test_in_round_stop_path_handles_lost_and_unclaimed_transitions(monkeypatch):
    from app.services import agent_run_worker as worker

    # Pending STOP is invisible before the lock (so the round proceeds) and
    # visible at the protected lifecycle boundary.
    for transition_result, expected in (
        ((None, False), None),
        ((_round_run(status=AgentRunStatus.STOPPED), False), "no-run-end"),
        ((_round_run(status=AgentRunStatus.STOPPED), True), "run-end"),
    ):
        run = _round_run()
        run, stream, _canonical, _user, _loop = _prepare_worker_round(
            monkeypatch, run=run
        )

        async def pending(_run_id, **_kwargs):
            return False

        calls = {"count": 0}

        async def pending_sequence(_run_id, **_kwargs):
            calls["count"] += 1
            return calls["count"] > 1

        monkeypatch.setattr(
            worker.agent_run_store, "has_pending_inputs", pending_sequence
        )
        monkeypatch.setattr("app.services.tool_approvals.cancel_execution", AsyncMock())
        stopped_run, transitioned = transition_result
        if stopped_run is not None:
            stopped_run.status = AgentRunStatus.STOPPED
        monkeypatch.setattr(
            worker,
            "_transition_active_run",
            AsyncMock(return_value=(stopped_run, transitioned)),
        )

        if expected is None:
            with pytest.raises(LookupError, match="run not found"):
                await worker.run_agent_round(_approval_payload(run))
            continue
        result = await worker.run_agent_round(_approval_payload(run))
        assert result == {"status": AgentRunStatus.STOPPED.value}
        run_end = [
            call
            for call in stream.publish.await_args_list
            if call.args and call.args[0] == "run_end"
        ]
        assert bool(run_end) is (expected == "run-end")


@pytest.mark.asyncio
async def test_consumed_non_steering_input_is_only_announced(monkeypatch):
    from app.services import agent_run_worker as worker
    from app.models.agent_run import AgentRunInputKind

    item = SimpleNamespace(kind=AgentRunInputKind.STOP, content="stop now", sequence=1)

    async def observe(context):
        assert await context.consume_inputs() == [item]
        await context.begin_input_round(
            [item],
            content="",
            reasoning="",
            round_index=1,
            created_message_count=2,
        )

    run, _stream, _canonical, _user, _loop = _prepare_worker_round(
        monkeypatch, loop_callback=observe
    )
    monkeypatch.setattr(
        worker.agent_run_store,
        "consume_next_input",
        AsyncMock(side_effect=[item, None]),
    )
    result = await worker.run_agent_round(
        {
            "run_id": str(run.id),
            "agent_id": str(run.agent_id),
            "conversation_id": str(run.conversation_id),
            "locale": "en",
            "message": "question",
        }
    )
    assert result["status"] == AgentRunStatus.COMPLETED.value
