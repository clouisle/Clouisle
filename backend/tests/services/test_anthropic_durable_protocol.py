"""Anthropic Messages protocol across durable persistence and recovery.

The adapter must replay provider-native content blocks verbatim. This test
drives a pause whose first parallel call is answered by the user, resumes the
remaining calls, and then rebuilds the provider view from the persisted rows
and the durable worker payload with the real context builder. The final request conversion must contain the
signed thinking / redacted-thinking / tool_use blocks byte-for-byte, with each
parallel tool_result present exactly once and nothing exposed publicly.
"""

from __future__ import annotations

import json
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from cryptography.fernet import Fernet
from tortoise import Tortoise

from app.core import tool_secrets
from app.core.config import settings
from app.llm.adapters.chat.anthropic_adapter import AnthropicAdapter
from app.llm.tools.interaction import ToolInteractionRequest
from app.llm.types import (
    ChatResponse,
    FinishReason,
    FunctionCall,
    Message as LLMMessage,
    MessageRole,
    ToolCall,
    ToolDefinition,
    FunctionDefinition,
    Usage,
)
from app.models.agent import (
    Agent,
    Conversation,
    Message,
    MessageRole as ConversationMessageRole,
)
from app.models.agent_run import AgentRun, AgentRunMode, AgentRunStatus
from app.models.user import Team, TeamMember, User
from app.schemas.agent import MessageOut, MessageRoundStep
from app.services import (
    agent_round,
    agent_run_store,
    agent_run_stream,
    chat_context,
    harness_runtime,
)
from app.services.agent_run_worker import run_agent_round
from clouisle_harness.runtime import checkpoint_from_dict, checkpoint_to_dict
from clouisle_harness.types import (
    Checkpoint,
    PauseKind,
    ToolCall as CoreToolCall,
    ToolPause,
)

ROUND = uuid4()
ANSWER = json.dumps({"answer": "yes, run both", "approved": True})

# A real extended-thinking turn: signed thinking, a redacted block, text and
# three parallel tool_use blocks in wire order.
PARTS = [
    {
        "type": "thinking",
        "thinking": "Both reads are independent; confirm with the user first.",
        "signature": "EqQBCkYIBxgCKkB" + "c2lnbmF0dXJlLXNhbXBsZQ" * 4,
    },
    {
        "type": "redacted_thinking",
        "data": "EmwKAhgBEgy" + "cmVkYWN0ZWQtZGF0YQ" * 3,
    },
    {
        "type": "text",
        "text": "I need approval before reading a.py and b.py.",
    },
    {
        "type": "tool_use",
        "id": "toolu_ask",
        "name": "ask_user",
        "input": {"question": "Proceed with both reads?"},
    },
    {
        "type": "tool_use",
        "id": "toolu_a",
        "name": "read_a",
        "input": {"path": "a.py"},
    },
    {
        "type": "tool_use",
        "id": "toolu_b",
        "name": "read_b",
        "input": {"path": "b.py"},
    },
]


def _adapter() -> AnthropicAdapter:
    return AnthropicAdapter(
        SimpleNamespace(
            model_id="claude-sonnet-4-5-20250929",
            api_key="test-key",
            base_url=None,
            config={"thinking": {"enabled": True}},
            default_params={},
            max_output_tokens=2048,
        )
    )


def _tool(name: str, call_id: str) -> ToolCall:
    return ToolCall(
        id=call_id,
        function=FunctionCall(name=name, arguments=json.dumps({})),
    )


def _tool_definitions(*names: str) -> list[ToolDefinition]:
    return [
        ToolDefinition(
            function=FunctionDefinition(
                name=name, description=name, parameters={"type": "object"}
            )
        )
        for name in names
    ]


@asynccontextmanager
async def _database():
    await Tortoise.init(db_url="sqlite://:memory:", modules={"models": ["app.models"]})
    try:
        await Tortoise.generate_schemas()
        yield
    finally:
        await Tortoise.close_connections()
        tool_secrets.reload_keyring()


async def _seed_agent():
    user = await User.create(
        id=uuid4(),
        username=f"anthropic_{uuid4().hex[:8]}",
        email=f"{uuid4().hex}@anthropic.test",
        hashed_password="x",
    )
    team = await Team.create(id=uuid4(), name=f"anthropic_team_{uuid4().hex[:8]}")
    await TeamMember.create(id=uuid4(), team_id=team.id, user_id=user.id, role="owner")
    agent = await Agent.create(id=uuid4(), team_id=team.id, name="anthropic-agent")
    conversation = await Conversation.create(
        id=uuid4(), agent_id=agent.id, user_id=user.id
    )
    return SimpleNamespace(user=user, team=team, agent=agent, conversation=conversation)


async def _build_provider_view(
    seed, *, current_user_message_id=None, include_current_user_message=False
):
    messages, _, _ = await chat_context._build_messages_with_file_content(
        agent=seed.agent,
        conversation=seed.conversation,
        user_message="run the task",
        file_content=None,
        user_locale="en",
        history_override=None,
        current_images=[],
        input_capabilities=None,
        model_config=None,
        current_user_message_id=current_user_message_id,
        include_current_user_message=include_current_user_message,
        exclude_message_ids=None,
        history_before_message_created_at=None,
        tool_timeouts=None,
        user=seed.user,
        protected_round_id=ROUND,
    )
    # Round-trip through the real provider DTO conversions the harness uses.
    restored = [
        harness_runtime.to_app_message(
            harness_runtime.provider_message_to_core(
                LLMMessage.model_validate(
                    harness_runtime.to_provider_dict(
                        harness_runtime.to_core_message(message)
                    )
                )
            )
        )
        for message in messages
    ]
    for original, round_tripped in zip(messages, restored):
        assert round_tripped.provider_parts == original.provider_parts
    return messages, restored


def _assert_anthropic_request(messages: list[LLMMessage]) -> list[dict]:
    """Convert like the adapter does and assert the exact wire shape."""
    system_prompt, converted = _adapter()._convert_messages(messages)
    assert system_prompt

    assistants = [message for message in converted if message["role"] == "assistant"]
    part_assistants = [
        message
        for message in assistants
        if any(block.get("type") == "thinking" for block in message["content"])
    ]
    assert len(part_assistants) == 1
    # The entire ordered block list is replayed, not reconstructed: signed
    # thinking, redacted thinking, text and every tool_use in model order.
    assert part_assistants[0]["content"] == PARTS
    assert [block.get("type") for block in part_assistants[0]["content"]] == [
        "thinking",
        "redacted_thinking",
        "text",
        "tool_use",
        "tool_use",
        "tool_use",
    ]

    tool_use_ids = [
        block["id"]
        for message in assistants
        for block in message["content"]
        if block.get("type") == "tool_use"
    ]
    assert tool_use_ids == ["toolu_ask", "toolu_a", "toolu_b"]

    tool_result_messages = [
        message
        for message in converted
        if message["role"] == "user"
        and isinstance(message["content"], list)
        and message["content"]
        and all(block.get("type") == "tool_result" for block in message["content"])
    ]
    assert len(tool_result_messages) == 1
    results = tool_result_messages[0]["content"]
    assert [block["tool_use_id"] for block in results] == [
        "toolu_ask",
        "toolu_a",
        "toolu_b",
    ]
    return converted


async def _persist_anthropic_turn(seed) -> None:
    """Persist one model turn the way per-tool durable pause/resume does.

    The signed parts ride the first assistant step only; the resumed parallel
    suffix is a second step with no parts, exactly like the harness.
    """
    await agent_round.persist_assistant_step(
        conversation=seed.conversation,
        content="",
        reasoning_content="Both reads are independent; confirm with the user first.",
        tool_calls=[
            {
                "id": "toolu_ask",
                "name": "ask_user",
                "arguments": {"question": "Proceed with both reads?"},
            },
        ],
        provider_parts=PARTS,
        model_used="claude-sonnet-4-5-20250929",
        round_id=ROUND,
        round_index=1,
        iteration_index=1,
    )
    await agent_round.persist_tool_result(
        conversation=seed.conversation,
        content=ANSWER,
        tool_call_id="toolu_ask",
        tool_name="ask_user",
        round_id=ROUND,
        round_index=2,
        iteration_index=1,
    )
    await agent_round.persist_assistant_step(
        conversation=seed.conversation,
        content="",
        reasoning_content=None,
        tool_calls=[
            {"id": "toolu_a", "name": "read_a", "arguments": {"path": "a.py"}},
            {"id": "toolu_b", "name": "read_b", "arguments": {"path": "b.py"}},
        ],
        provider_parts=None,
        model_used="claude-sonnet-4-5-20250929",
        round_id=ROUND,
        round_index=3,
        iteration_index=1,
    )
    await agent_round.persist_tool_result(
        conversation=seed.conversation,
        content=json.dumps({"ok": True, "file": "a.py"}),
        tool_call_id="toolu_a",
        tool_name="read_a",
        round_id=ROUND,
        round_index=4,
        iteration_index=1,
    )
    await agent_round.persist_tool_result(
        conversation=seed.conversation,
        content=json.dumps({"ok": True, "file": "b.py"}),
        tool_call_id="toolu_b",
        tool_name="read_b",
        round_id=ROUND,
        round_index=5,
        iteration_index=1,
    )


@pytest.mark.asyncio
async def test_persisted_split_steps_merge_and_replay_exact_blocks():
    async with _database():
        seed = await _seed_agent()
        await _persist_anthropic_turn(seed)

        stored = await Message.filter(
            conversation_id=seed.conversation.id,
            role=ConversationMessageRole.ASSISTANT,
            round_id=ROUND,
        ).order_by("round_index")
        assert [step.provider_parts for step in stored] == [PARTS, None]

        # Real context building: the split steps of one model turn are merged
        # ahead of their parallel results and keep the signed parts.
        messages, restored = await _build_provider_view(seed)
        assistants = [m for m in messages if m.role == MessageRole.ASSISTANT]
        assert len(assistants) == 1
        assert assistants[0].provider_parts == PARTS
        assert [call.id for call in assistants[0].tool_calls] == [
            "toolu_ask",
            "toolu_a",
            "toolu_b",
        ]

        converted = _assert_anthropic_request(restored)
        assert converted[-1] == {"role": "user", "content": "run the task"}

        # Checkpoints round-trip the raw parts unchanged.
        core_messages = [
            harness_runtime.to_core_message(message) for message in messages
        ]
        checkpoint = Checkpoint(
            schema_version=1,
            run_id="run-anthropic-protocol",
            iteration=1,
            messages=tuple(core_messages),
            pending_tool_call=CoreToolCall(
                id="toolu_ask", name="ask_user", arguments="{}"
            ),
            pending_pause=ToolPause(
                kind=PauseKind.QUESTION, input={"question": "Proceed?"}
            ),
            remaining_tool_calls=(
                CoreToolCall(id="toolu_a", name="read_a", arguments="{}"),
                CoreToolCall(id="toolu_b", name="read_b", arguments="{}"),
            ),
        )
        restored_checkpoint = checkpoint_from_dict(
            json.loads(json.dumps(checkpoint_to_dict(checkpoint)))
        )
        checkpoint_assistant = next(
            message
            for message in restored_checkpoint.messages
            if message.role == "assistant"
        )
        assert [dict(part) for part in checkpoint_assistant.provider_parts] == PARTS

        # The public message schemas never expose provider parts.
        public_message = MessageOut.model_validate(
            SimpleNamespace(
                id=uuid4(),
                conversation_id=seed.conversation.id,
                role="assistant",
                content="plan",
                tool_calls=None,
                tool_call_id=None,
                tool_name=None,
                reasoning_content=None,
                model_used=None,
                token_usage=None,
                duration_ms=None,
                first_token_ms=None,
                is_manually_stopped=False,
                rag_context=None,
                created_at=datetime.now(UTC),
                round_id=str(ROUND),
                round_index=1,
                round_role="assistant_step",
                is_round_canonical=False,
                iteration_index=1,
                round_status=None,
                provider_parts=PARTS,
            )
        )
        assert "provider_parts" not in public_message.model_dump()
        public_step = MessageRoundStep.model_validate(
            SimpleNamespace(
                id=uuid4(),
                role="assistant",
                content="plan",
                tool_calls=None,
                created_at=datetime.now(UTC),
                provider_parts=PARTS,
            )
        )
        assert "provider_parts" not in public_step.model_dump()


class _Redis:
    def __init__(self) -> None:
        self.data: dict[str, object] = {}

    async def set(self, key, value, ex=None, nx=False):
        if nx and key in self.data:
            return False
        self.data[key] = value
        return True

    async def get(self, key):
        return self.data.get(key)

    async def expire(self, key, seconds):
        return key in self.data

    async def delete(self, key):
        self.data.pop(key, None)
        return True

    async def eval(self, script, numkeys, key, owner, *args):
        assert numkeys == 1
        if self.data.get(key) != owner:
            return 0
        if "EXPIRE" in script:
            return int(await self.expire(key, int(args[0])))
        assert "DEL" in script
        return int(await self.delete(key))

    async def rpush(self, key, value):
        values = self.data.setdefault(key, [])
        assert isinstance(values, list)
        values.append(value)
        return len(values)

    async def lrange(self, key, start, end):
        values = self.data.get(key) or []
        assert isinstance(values, list)
        if end is None or end < 0:
            return values[start:]
        return values[start : end + 1]

    async def publish(self, channel, message):
        return 1

    async def pubsub(self):
        raise AssertionError("worker tests do not subscribe")


async def _seed_run(monkeypatch):
    monkeypatch.setattr(
        agent_run_store, "record_observability_progress", lambda *a, **k: None
    )
    redis = _Redis()

    async def _get_redis():
        return redis

    monkeypatch.setattr(agent_run_store, "get_redis", _get_redis)
    monkeypatch.setattr(agent_run_stream, "get_redis", _get_redis)
    keyring = f"test:{Fernet.generate_key().decode()}"
    monkeypatch.setattr(settings, "TOOL_SECRET_KEYS", keyring)
    monkeypatch.setattr(settings, "TOOL_SECRET_PRIMARY_KEY_ID", "test")
    tool_secrets.reload_keyring()

    seed = await _seed_agent()
    user_message = await Message.create(
        id=uuid4(),
        conversation_id=seed.conversation.id,
        role=ConversationMessageRole.USER,
        content="run the task",
        round_id=ROUND,
    )
    run = await AgentRun.create(
        id=uuid4(),
        agent_id=seed.agent.id,
        conversation_id=seed.conversation.id,
        user_id=seed.user.id,
        mode=AgentRunMode.NON_STREAM,
        active_round_id=ROUND,
        status=AgentRunStatus.QUEUED,
    )
    payload = {
        "run_id": str(run.id),
        "agent_id": str(seed.agent.id),
        "conversation_id": str(seed.conversation.id),
        "user_id": str(seed.user.id),
        "mode": AgentRunMode.NON_STREAM.value,
        "user_message_id": str(user_message.id),
        "round_id": str(ROUND),
        "message": "run the task",
        "locale": "en",
        "include_current_user_message": True,
        "created_message_count": 2,
        "first_round_index": 1,
        "rag_contexts": [],
        "tool_entrypoint": "agent_run",
        "tool_entrypoint_id": str(seed.agent.id),
    }
    run.worker_payload = dict(payload)
    await run.save(update_fields=["worker_payload"])
    seed.user_message = user_message
    seed.run = run
    seed.payload = payload
    return seed


def _history_messages(history: list[dict], user_text: str) -> list[LLMMessage]:
    """Build the provider view from durable history entries.

    Uses the real assistant tool-call conversion and the real context merge so
    the resumed model turn sees one assistant batch with the signed parts.
    """
    messages = [
        LLMMessage(role=MessageRole.SYSTEM, content="You are a test agent."),
        LLMMessage(role=MessageRole.USER, content=user_text),
    ]
    meta: list[dict] = [{"round_role": "system"}, {"round_role": "user_input"}]
    for entry in history:
        role = entry.get("role")
        if role == "assistant":
            tool_calls, _ = chat_context._build_assistant_tool_calls(
                entry.get("tool_calls")
            )
            messages.append(
                LLMMessage(
                    role=MessageRole.ASSISTANT,
                    content=entry.get("content") or "",
                    reasoning_content=entry.get("reasoning_content"),
                    tool_calls=tool_calls,
                    provider_parts=entry.get("provider_parts"),
                )
            )
            meta.append(
                {
                    "round_id": entry.get("round_id"),
                    "round_role": entry.get("round_role"),
                    "iteration_index": entry.get("iteration_index"),
                }
            )
        elif role == "tool":
            messages.append(
                LLMMessage(
                    role=MessageRole.TOOL,
                    tool_call_id=entry.get("tool_call_id"),
                    name=entry.get("tool_name"),
                    content=entry.get("content") or "",
                )
            )
            meta.append({"round_role": "tool_result"})
        else:
            messages.append(
                LLMMessage(
                    role=MessageRole.USER if role == "user" else MessageRole.SYSTEM,
                    content=entry.get("content") or "",
                )
            )
            meta.append({"round_role": entry.get("round_role")})
    merged, _, _ = chat_context._merge_split_parallel_tool_steps(messages, set(), meta)
    return merged


def _install_loop(monkeypatch, *, answers, calls, model_calls, captured):
    async def _chat(**kwargs):
        captured.append(list(kwargs.get("messages") or []))
        model_calls.append(1)
        return answers.pop(0)

    async def _tool_runner(tool_name, arguments, **_kwargs):
        calls.append(tool_name)
        if tool_name == "ask_user":
            return ToolInteractionRequest(
                tool_name="ask_user",
                arguments={
                    "interaction_kind": "tool_approval",
                    "execution_id": str(uuid4()),
                },
            )
        return {"ok": True, "tool": tool_name, "arguments": arguments}

    async def _rebuild_context(payload, *, agent, conversation, event_queue):
        from app.services.agent_run_worker import _RunFormatter

        user_msg = await Message.get(id=payload["user_message_id"])
        history = list(payload.get("history_override") or [])
        resume_calls = None
        if payload.get("pending_tool_calls_cipher"):
            raw = tool_secrets.decrypt_tool_secret(payload["pending_tool_calls_cipher"])
            resume_calls = [ToolCall.model_validate(item) for item in json.loads(raw)]

        context = harness_runtime.AgentLoopContext(
            agent=agent,
            conversation=conversation,
            user=SimpleNamespace(id=conversation.user_id, locale="en"),
            user_message=payload["message"],
            model_id="scripted",
            tokenizer_model_id=None,
            model_provider="scripted",
            model_context_limit=100_000,
            model_max_output_tokens=1000,
            model_used="scripted",
            tools=_tool_definitions("ask_user", "read_a", "read_b"),
            streaming=False,
            deadline_seconds=120.0,
            working_history_override=history,
            round_id=UUID(payload["round_id"]),
            protected_round_id=UUID(payload["round_id"]),
            include_current_user_message=True,
            current_user_message_id=user_msg.id,
            resume_tool_calls=resume_calls,
            resume_tool_call_ids={
                str(call.id) for call in resume_calls or [] if call.id
            },
            resume_tool_visible_names=(
                set(payload["pending_tool_visible_names"])
                if isinstance(payload.get("pending_tool_visible_names"), list)
                else None
            ),
            team_chat=_chat,
            execute_tool_call=_tool_runner,
            tool_concurrency=lambda _name: "exclusive",
            formatter=_RunFormatter(event_queue, agent=agent),
            first_round_index=int(payload.get("first_round_index", 1)),
            created_message_count=int(payload.get("created_message_count", 2)),
            iteration_offset=int(payload.get("iteration_offset", 0)),
        )

        async def build_turn(**kwargs):
            merged = list(kwargs.get("history_override") or [])
            return harness_runtime.ContextTurn(
                prepared=SimpleNamespace(
                    messages=_history_messages(merged, payload["message"])
                )
            )

        context.build_turn = build_turn
        return context, user_msg, harness_runtime.AgentLoop(context)

    monkeypatch.setattr(
        "app.services.agent_run_worker._rebuild_context", _rebuild_context
    )


@pytest.mark.asyncio
async def test_question_pause_resume_replay(monkeypatch):
    async with _database():
        seed = await _seed_run(monkeypatch)
        calls: list[str] = []
        model_calls: list[int] = []
        captured: list[list[LLMMessage]] = []
        _install_loop(
            monkeypatch,
            answers=[
                ChatResponse(
                    id="r1",
                    model="claude-sonnet-4-5-20250929",
                    content="",
                    reasoning_content="Both reads are independent; confirm with the user first.",
                    provider_parts=[dict(part) for part in PARTS],
                    tool_calls=[
                        _tool("ask_user", "toolu_ask"),
                        _tool("read_a", "toolu_a"),
                        _tool("read_b", "toolu_b"),
                    ],
                    finish_reason=FinishReason.TOOL_CALLS,
                    usage=Usage(prompt_tokens=10, completion_tokens=5, total_tokens=15),
                ),
                ChatResponse(
                    id="r2",
                    model="claude-sonnet-4-5-20250929",
                    content="Both files are fine.",
                    finish_reason=FinishReason.STOP,
                    usage=Usage(prompt_tokens=8, completion_tokens=3, total_tokens=11),
                ),
            ],
            calls=calls,
            model_calls=model_calls,
            captured=captured,
        )

        outcome = await run_agent_round(dict(seed.payload))
        assert outcome["status"] == AgentRunStatus.WAITING.value
        assert calls == ["ask_user"]

        run = await AgentRun.get(id=seed.run.id)
        assert run.pending_tool_call_id == "toolu_ask"
        payload = dict(run.worker_payload or {})
        assert payload["history_override"][-1]["provider_parts"] == PARTS
        step = await Message.filter(
            conversation_id=seed.conversation.id,
            role=ConversationMessageRole.ASSISTANT,
            round_role="assistant_step",
        ).first()
        assert step is not None
        assert step.provider_parts == PARTS
        assert [call["id"] for call in step.tool_calls] == ["toolu_ask"]
        assert (
            await Message.filter(
                conversation_id=seed.conversation.id, tool_call_id="toolu_ask"
            ).count()
            == 0
        )

        # The user answers the paused question; the suffix runs once.
        run.status = AgentRunStatus.RUNNING
        await run.save(update_fields=["status"])
        updated = await agent_run_store.record_resumed_tool_result(
            run.id,
            tool_call_id="toolu_ask",
            tool_name="ask_user",
            tool_display_name="ask_user",
            display_result=ANSWER,
            llm_result=ANSWER,
            is_error=False,
            round_id=ROUND,
            round_index=run.pending_tool_round_index,
            iteration_index=run.pending_tool_iteration_index,
        )
        assert updated is not None
        calls.clear()
        model_calls.clear()

        outcome = await run_agent_round(dict(updated))
        assert outcome["status"] == AgentRunStatus.COMPLETED.value
        assert calls == ["read_a", "read_b"]
        assert model_calls == [1]

        results = await Message.filter(
            conversation_id=seed.conversation.id,
            role=ConversationMessageRole.TOOL,
        ).order_by("round_index")
        assert [message.tool_call_id for message in results] == [
            "toolu_ask",
            "toolu_a",
            "toolu_b",
        ]
        for call_id in ("toolu_ask", "toolu_a", "toolu_b"):
            assert (
                await Message.filter(
                    conversation_id=seed.conversation.id, tool_call_id=call_id
                ).count()
                == 1
            )

        steps = await Message.filter(
            conversation_id=seed.conversation.id,
            role=ConversationMessageRole.ASSISTANT,
            round_role="assistant_step",
        ).order_by("round_index")
        with_parts = [step for step in steps if step.provider_parts]
        assert len(with_parts) == 1
        assert with_parts[0].provider_parts == PARTS
        assert [call["id"] for call in with_parts[0].tool_calls] == ["toolu_ask"]
        assert all(
            step.provider_parts is None for step in steps if step is not with_parts[0]
        )

        # The resumed model turn is what the adapter would see: the worker's
        # durable history merged by the real context builder, retaining the
        # exact signed blocks and one result per parallel call.
        request = [LLMMessage.model_validate(entry) for entry in captured[-1]]
        merged_assistants = [m for m in request if m.role == MessageRole.ASSISTANT]
        assert len(merged_assistants) == 1
        assert merged_assistants[0].provider_parts == PARTS
        assert [call.id for call in merged_assistants[0].tool_calls] == [
            "toolu_ask",
            "toolu_a",
            "toolu_b",
        ]

        converted = _assert_anthropic_request(request)
        assert converted[0] == {"role": "user", "content": "run the task"}
        tool_results = next(
            message
            for message in converted
            if message["role"] == "user"
            and isinstance(message["content"], list)
            and message["content"]
            and all(block.get("type") == "tool_result" for block in message["content"])
        )
        assert "run both" in tool_results["content"][0]["content"]
        assert [block["tool_use_id"] for block in tool_results["content"]] == [
            "toolu_ask",
            "toolu_a",
            "toolu_b",
        ]
        assert model_calls == [1]
