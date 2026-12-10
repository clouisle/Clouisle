"""Cutover contract for the shared agent harness.

Both the pre-extraction loop and the extracted ``clouisle_harness`` state
machine must satisfy this fixture: the worker parks a real waiting run whose
durable payload keeps the one already-executed sibling out and the pending
suffix in, and resuming that payload runs the suffix once, in order, without
re-consuming the same model turn.

The test drives the real worker (``run_agent_round``), the real durable store
and the real ``AgentRunStream`` over SQLite and an in-memory Redis. Only the
product wiring inside ``_rebuild_context`` is replaced with a scripted model
and a scripted tool runner, which is exactly the seam the extraction keeps.
"""

from __future__ import annotations

import json
from contextlib import asynccontextmanager
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from cryptography.fernet import Fernet
from tortoise import Tortoise

from app.core import tool_secrets
from app.core.config import settings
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
    MessageRole as MessageRoleModel,
)
from app.models.agent_run import AgentRun, AgentRunMode, AgentRunStatus
from app.models.user import Team, TeamMember, User
from app.services import agent_run_store, agent_run_stream
from app.services.harness_runtime import AgentLoop, AgentLoopContext, ContextTurn
from app.services.agent_run_worker import run_agent_round


class _Redis:
    """In-memory Redis covering the store/stream operations used here."""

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


@asynccontextmanager
async def _database(monkeypatch):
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
    await Tortoise.init(db_url="sqlite://:memory:", modules={"models": ["app.models"]})
    try:
        await Tortoise.generate_schemas()
        yield redis
    finally:
        await Tortoise.close_connections()
        tool_secrets.reload_keyring()


async def _seed(monkeypatch):
    user = await User.create(
        id=uuid4(),
        username=f"cutover_{uuid4().hex[:8]}",
        email=f"{uuid4().hex}@cutover.test",
        hashed_password="x",
    )
    team = await Team.create(id=uuid4(), name=f"cutover_team_{uuid4().hex[:8]}")
    await TeamMember.create(id=uuid4(), team_id=team.id, user_id=user.id, role="owner")
    agent = await Agent.create(id=uuid4(), team_id=team.id, name="cutover-agent")
    conversation = await Conversation.create(
        id=uuid4(), agent_id=agent.id, user_id=user.id
    )
    round_id = uuid4()
    user_message = await Message.create(
        id=uuid4(),
        conversation_id=conversation.id,
        role=MessageRoleModel.USER,
        content="run the task",
        round_id=round_id,
    )
    run = await AgentRun.create(
        id=uuid4(),
        agent_id=agent.id,
        conversation_id=conversation.id,
        user_id=user.id,
        mode=AgentRunMode.NON_STREAM,
        active_round_id=round_id,
        status=AgentRunStatus.QUEUED,
    )
    payload = {
        "run_id": str(run.id),
        "agent_id": str(agent.id),
        "conversation_id": str(conversation.id),
        "user_id": str(user.id),
        "mode": AgentRunMode.NON_STREAM.value,
        "user_message_id": str(user_message.id),
        "round_id": str(round_id),
        "message": "run the task",
        "locale": "en",
        "include_current_user_message": True,
        "created_message_count": 2,
        "first_round_index": 1,
        "rag_contexts": [],
        "tool_entrypoint": "agent_run",
        "tool_entrypoint_id": str(agent.id),
    }
    run.worker_payload = dict(payload)
    await run.save(update_fields=["worker_payload"])
    return SimpleNamespace(
        user=user,
        agent=agent,
        conversation=conversation,
        round_id=round_id,
        user_message=user_message,
        run=run,
        payload=payload,
    )


def _tool(
    name: str,
    call_id: str,
    *,
    provider_id: str | None = None,
    thought_signature: str | None = None,
) -> ToolCall:
    return ToolCall(
        id=call_id,
        function=FunctionCall(name=name, arguments=json.dumps({})),
        provider_id=provider_id,
        thought_signature=thought_signature,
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


def _prepared(history: list[dict], user_text: str):
    messages = [LLMMessage(role=MessageRole.USER, content=user_text)]
    for entry in history:
        role = entry.get("role")
        if role == "assistant":
            calls = [
                {
                    "id": call["id"],
                    "type": "function",
                    "function": {
                        "name": call["name"],
                        "arguments": call.get("arguments") or {},
                    },
                }
                for call in entry.get("tool_calls") or []
            ]
            messages.append(
                LLMMessage(
                    role=MessageRole.ASSISTANT,
                    content=entry.get("content") or "",
                    tool_calls=[
                        ToolCall.model_validate(
                            {
                                "id": call["id"],
                                "type": "function",
                                "function": {
                                    "name": call["function"]["name"],
                                    "arguments": json.dumps(
                                        call["function"]["arguments"]
                                    ),
                                },
                            }
                        )
                        for call in calls
                    ],
                )
            )
        elif role == "tool":
            messages.append(
                LLMMessage(
                    role=MessageRole.TOOL,
                    tool_call_id=entry.get("tool_call_id"),
                    content=entry.get("content") or "",
                )
            )
        else:
            messages.append(
                LLMMessage(
                    role=MessageRole.USER if role == "user" else MessageRole.SYSTEM,
                    content=entry.get("content") or "",
                )
            )
    return SimpleNamespace(messages=messages)


def _install_loop(monkeypatch, seed, *, answers, tool_calls, calls, model_calls):
    """Replace ``_rebuild_context`` with the real loop over scripted fakes."""

    async def _chat(**_kwargs):
        model_calls.append(1)
        response = answers.pop(0)
        return response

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

        user_msg = await Message.get(id=UUID(payload["user_message_id"]))
        history = list(payload.get("history_override") or [])
        resume_calls = None
        if payload.get("pending_tool_calls_cipher"):
            raw = tool_secrets.decrypt_tool_secret(payload["pending_tool_calls_cipher"])
            resume_calls = [ToolCall.model_validate(item) for item in json.loads(raw)]

        context = AgentLoopContext(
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
            tools=_tool_definitions(*tool_calls),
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
            return ContextTurn(prepared=_prepared(merged, payload["message"]))

        context.build_turn = build_turn
        return context, user_msg, AgentLoop(context)

    monkeypatch.setattr(
        "app.services.agent_run_worker._rebuild_context", _rebuild_context
    )
    monkeypatch.setattr(
        agent_run_store, "record_observability_progress", lambda *a, **k: None
    )


@pytest.mark.asyncio
async def test_waiting_payload_keeps_pending_suffix_and_resumes_it_once(monkeypatch):
    async with _database(monkeypatch):
        seed = await _seed(monkeypatch)
        calls: list[str] = []
        model_calls: list[int] = []
        _install_loop(
            monkeypatch,
            seed,
            answers=[
                ChatResponse(
                    id="r1",
                    model="scripted",
                    provider_parts=[
                        {"text": "plan", "thought_signature": "sig-text"},
                        {"function_call": {"name": "before_tool", "args": {}}},
                    ],
                    tool_calls=[
                        _tool(
                            "before_tool",
                            "before-0",
                            provider_id="gemini-before",
                            thought_signature="sig-before",
                        ),
                        _tool(
                            "ask_user",
                            "approve-1",
                            provider_id="gemini-pending",
                            thought_signature="sig-pending",
                        ),
                        _tool(
                            "follow_a",
                            "follow-2",
                            provider_id="gemini-follow",
                            thought_signature="sig-follow",
                        ),
                        _tool("follow_b", "follow-3"),
                    ],
                    finish_reason=FinishReason.TOOL_CALLS,
                    usage=Usage(prompt_tokens=10, completion_tokens=5, total_tokens=15),
                ),
                ChatResponse(
                    id="r2",
                    model="scripted",
                    content="finished",
                    finish_reason=FinishReason.STOP,
                    usage=Usage(prompt_tokens=8, completion_tokens=3, total_tokens=11),
                ),
            ],
            tool_calls=("before_tool", "ask_user", "follow_a", "follow_b"),
            calls=calls,
            model_calls=model_calls,
        )

        outcome = await run_agent_round(dict(seed.payload))
        assert outcome["status"] == AgentRunStatus.WAITING.value
        assert outcome["tool_call_id"] == "approve-1"
        # Approval is a pause: the completed prefix ran once, ask_user paused,
        # and the suffix calls after it did not run before the decision.
        assert calls == ["before_tool", "ask_user"]

        run = await AgentRun.get(id=seed.run.id)
        assert run.status == AgentRunStatus.WAITING
        assert run.pending_tool_call_id == "approve-1"
        assert run.pending_tool_name == "ask_user"
        payload = dict(run.worker_payload or {})
        pending = json.loads(
            tool_secrets.decrypt_tool_secret(payload["pending_tool_calls_cipher"])
        )
        assert [item["id"] for item in pending] == ["follow-2", "follow-3"]
        assert [item["function"]["name"] for item in pending] == [
            "follow_a",
            "follow_b",
        ]
        assert pending[0]["provider_id"] == "gemini-follow"
        assert pending[0]["thought_signature"] == "sig-follow"
        assert "provider_id" not in pending[1]
        assert payload["pending_tool_visible_names"] == sorted(
            ["before_tool", "ask_user", "follow_a", "follow_b"]
        )
        assert payload["iteration_offset"] == 1
        assert payload["first_round_index"] == 4
        assert payload["created_message_count"] == 4
        assert payload["history_override"][-2]["role"] == "assistant"
        assert [tc["id"] for tc in payload["history_override"][-2]["tool_calls"]] == [
            "before-0",
            "approve-1",
        ]
        pause_history_calls = {
            tc["id"]: tc for tc in payload["history_override"][-2]["tool_calls"]
        }
        assert pause_history_calls["before-0"]["provider_id"] == "gemini-before"
        assert pause_history_calls["before-0"]["thought_signature"] == "sig-before"
        assert pause_history_calls["approve-1"]["provider_id"] == "gemini-pending"
        assert pause_history_calls["approve-1"]["thought_signature"] == "sig-pending"
        assert payload["history_override"][-2]["provider_parts"] == [
            {"text": "plan", "thought_signature": "sig-text"},
            {"function_call": {"name": "before_tool", "args": {}}},
        ]
        assert payload["history_override"][-1]["role"] == "tool"
        assert payload["history_override"][-1]["tool_call_id"] == "before-0"
        assert (
            await Message.filter(
                conversation_id=seed.conversation.id, tool_call_id="before-0"
            ).count()
            == 1
        )
        # No tool result exists for the paused call or pending suffix before approval.
        assert (
            await Message.filter(
                conversation_id=seed.conversation.id, tool_call_id="approve-1"
            ).count()
            == 0
        )
        assert (
            await Message.filter(
                conversation_id=seed.conversation.id, tool_call_id="follow-2"
            ).count()
            == 0
        )
        assert (
            await Message.filter(
                conversation_id=seed.conversation.id, tool_call_id="follow-3"
            ).count()
            == 0
        )

        events = await agent_run_stream.AgentRunStream(seed.run.id).get_all_events()
        types = [event["type"] for event in events]
        assert types[-2:] == ["tool_call", "run_status"]
        assert events[-2]["payload"]["tool_call_id"] == "approve-1"
        assert events[-1]["payload"]["status"] == "waiting"

        # ---- approval decision: the original call runs once, out of the loop
        run.status = AgentRunStatus.RUNNING
        await run.save(update_fields=["status"])
        updated = await agent_run_store.record_resumed_tool_result(
            run.id,
            tool_call_id="approve-1",
            tool_name="ask_user",
            tool_display_name="ask_user",
            display_result=json.dumps({"ok": True, "approved": True}),
            llm_result=json.dumps({"ok": True, "approved": True}),
            is_error=False,
            round_id=seed.round_id,
            round_index=run.pending_tool_round_index,
            iteration_index=run.pending_tool_iteration_index,
        )
        assert updated is not None
        calls.clear()
        model_calls.clear()

        outcome = await run_agent_round(dict(updated))
        assert outcome["status"] == AgentRunStatus.COMPLETED.value
        # Only the pending suffix executed, in order, without replaying the
        # completed prefix, and only the final model turn ran.
        assert calls == ["follow_a", "follow_b"]
        assert model_calls == [1]

        results = await Message.filter(
            conversation_id=seed.conversation.id,
            role=MessageRoleModel.TOOL,
        ).order_by("round_index")
        assert [message.tool_call_id for message in results] == [
            "before-0",
            "approve-1",
            "follow-2",
            "follow-3",
        ]
        for call_id in ("before-0", "approve-1", "follow-2", "follow-3"):
            assert (
                await Message.filter(
                    conversation_id=seed.conversation.id, tool_call_id=call_id
                ).count()
                == 1
            )
        completed = await AgentRun.get(id=seed.run.id)
        assert completed.status == AgentRunStatus.COMPLETED
        steps = await Message.filter(
            conversation_id=seed.conversation.id,
            role=MessageRoleModel.ASSISTANT,
            round_role="assistant_step",
        ).order_by("round_index")
        persisted_calls = {
            call["id"]: call for step in steps for call in (step.tool_calls or [])
        }
        assert persisted_calls["before-0"]["provider_id"] == "gemini-before"
        assert persisted_calls["before-0"]["thought_signature"] == "sig-before"
        assert persisted_calls["follow-2"]["provider_id"] == "gemini-follow"
        assert persisted_calls["follow-2"]["thought_signature"] == "sig-follow"
        assert "provider_id" not in persisted_calls["follow-3"]
        step_parts = {
            call["id"]: step.provider_parts
            for step in steps
            for call in (step.tool_calls or [])
        }
        assert step_parts["before-0"] == [
            {"text": "plan", "thought_signature": "sig-text"},
            {"function_call": {"name": "before_tool", "args": {}}},
        ]
        # The resumed suffix did not call the model again, so it must not
        # duplicate the prefix turn's exact provider parts.
        assert step_parts["follow-2"] is None
        canonical = await Message.get(id=completed.canonical_message_id)
        assert canonical.content == "finished"
        types = [
            event["type"]
            for event in await agent_run_stream.AgentRunStream(run.id).get_all_events()
        ]
        assert types[-1] == "run_end"
        assert "message_end" in types
        # The resumed tool result is replayed before the model's next turn.
        assert types.index("tool_result") < types.index("message_end")


@pytest.mark.asyncio
async def test_rejected_approval_continues_without_the_side_effect(monkeypatch):
    async with _database(monkeypatch):
        seed = await _seed(monkeypatch)
        calls: list[str] = []
        model_calls: list[int] = []
        _install_loop(
            monkeypatch,
            seed,
            answers=[
                ChatResponse(
                    id="r1",
                    model="scripted",
                    tool_calls=[_tool("ask_user", "approve-1")],
                    finish_reason=FinishReason.TOOL_CALLS,
                    usage=Usage(prompt_tokens=10, completion_tokens=5, total_tokens=15),
                ),
                ChatResponse(
                    id="r2",
                    model="scripted",
                    content="continued",
                    finish_reason=FinishReason.STOP,
                    usage=Usage(prompt_tokens=8, completion_tokens=3, total_tokens=11),
                ),
            ],
            tool_calls=("ask_user",),
            calls=calls,
            model_calls=model_calls,
        )

        outcome = await run_agent_round(dict(seed.payload))
        assert outcome["status"] == AgentRunStatus.WAITING.value
        run = await AgentRun.get(id=seed.run.id)
        payload = dict(run.worker_payload or {})
        assert "pending_tool_calls_cipher" not in payload
        run.status = AgentRunStatus.RUNNING
        await run.save(update_fields=["status"])

        error_result = json.dumps({"error": "rejected by approver"})
        updated = await agent_run_store.record_resumed_tool_result(
            run.id,
            tool_call_id="approve-1",
            tool_name="ask_user",
            tool_display_name="ask_user",
            display_result=error_result,
            llm_result=error_result,
            is_error=True,
            round_id=seed.round_id,
            round_index=run.pending_tool_round_index,
            iteration_index=run.pending_tool_iteration_index,
        )
        assert updated is not None
        calls.clear()
        outcome = await run_agent_round(dict(updated))
        assert outcome["status"] == AgentRunStatus.COMPLETED.value
        # Rejection never executes the deferred operation.
        assert calls == []
        stored = await Message.filter(
            conversation_id=seed.conversation.id,
            tool_call_id="approve-1",
            role=MessageRoleModel.TOOL,
        ).first()
        assert stored is not None
        assert "rejected" in (stored.content or "")
