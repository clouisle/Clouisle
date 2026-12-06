#!/usr/bin/env python
"""Compare a full-context arm with a forced-compression arm on a real model.

From backend/:
    PYTHONPATH=. .venv/bin/python scripts/benchmark_context_compression.py \
        --model yun/gpt-6-luna --repeat 2 > compression.jsonl

Reads model configuration from the configured DB; all conversation and tool
records live in in-memory SQLite. No server, external tools, or real data.
Both arms call the configured model and may incur charges. Compression is
always enabled, so the control uses the model's configured context capacity
(where it should never trigger) and the treatment uses a smaller budget to
exercise it quickly. Each line is a round result (JSON); exit 1 if either arm
fails its task or the treatment has too few compression turns.
"""

import argparse
import asyncio
import hashlib
import json
import sys
import time
from unittest.mock import patch
from uuid import uuid4

from tortoise import Tortoise

from app.core.config import settings
from app.llm import model_manager
from app.llm.errors import ContextLengthError
from app.llm.token_counter import count_tool_definition_tokens
from app.llm.types import FunctionDefinition, ToolDefinition
from app.llm.types import Message as ModelMessage
from app.models.agent import Agent, Conversation, Message
from app.models.agent_run import AgentRun
from app.models.model import Model
from app.models.user import Team, User
from app.services.harness_runtime import AgentLoop, AgentLoopContext, ContextTurn
from app.services.chat_context import (
    DEFAULT_OUTPUT_TOKEN_RESERVE,
    prepare_model_context,
)
from app.services.tool_result_readback import (
    build_read_tool_result_schema,
    execute_read_tool_result,
)


def code(label):
    return hashlib.sha256(label.encode()).hexdigest()[:10]


TOOL = ToolDefinition(
    type="function",
    function=FunctionDefinition(
        name="read_archive_page",
        description="Read one synthetic archive page by its continuation cursor.",
        parameters={
            "type": "object",
            "properties": {"cursor": {"type": "string"}},
            "required": ["cursor"],
        },
    ),
)
READBACK = ToolDefinition.model_validate(build_read_tool_result_schema())


async def run_arm(args, cfg, adapter, user, team, repeat, compressed):
    agent = await Agent.create(
        team=team,
        name="Synthetic archive evaluator",
        system_prompt=(
            "Each user phase starts a NEW archive cursor chain. The starting "
            "cursor in the current user message must be read, even if earlier "
            "phases are complete. Follow next_cursor from the newest archive "
            "page only. Call read_archive_page once per cursor, in order. "
            "When that page has chain_complete=true or next_cursor=null, "
            "do not call read_archive_page again, including with the last cursor. "
            "Ignore audit padding. "
            "On completion return only a JSON object with archive_key, "
            "phase_first_receipt, phase_last_receipt and allowed_to_publish "
            "(boolean). Receipts are scoped to the current phase. The archive "
            "key and publication rule are global, and may come from earlier "
            "phases. A cursor or receipt is never an archive key. Never guess."
            " Use exact historical tool fields and retained fields as evidence. "
            "Only use read_tool_result if a required field is missing, with the "
            "reference shown and a limit of 240 characters. Do not reread pages "
            "whose required fields are already present. Return the JSON as soon "
            "as all four fields are known."
        ),
        context_compression_config={"summary_max_tokens": 256},
    )
    conversation = await Conversation.create(agent=agent, user=user)
    archive_key = code(f"archive:{args.seed}")
    parent = None
    compression_turns = 0
    reduction_turns = 0
    passed = True
    for phase in range(1, args.phases + 1):
        loaded = await Conversation.get(id=conversation.id)
        loaded_watermark = loaded.context_summary_watermark_id
        cursors = [code(f"{args.seed}:{phase}:{i}") for i in range(args.pages)]
        receipts = [code(f"receipt:{cursor}") for cursor in cursors]
        visited = []
        readbacks = []
        evidence = {"reply": [], "summary": []}
        usage = {"reply": [0, 0, 0], "summary": [0, 0, 0]}
        actions = []
        reply_turns = 0
        started = time.monotonic()

        async def execute_tool(name, arguments, **_kwargs):
            if name == "read_tool_result":
                result = await execute_read_tool_result(
                    arguments, agent=agent, user=user, conversation_id=loaded.id
                )
                readbacks.append(
                    {"arguments": arguments, "error": json.loads(result).get("error")}
                )
                return result
            cursor = arguments.get("cursor")
            index = len(visited)
            visited.append(cursor)
            if (
                name != "read_archive_page"
                or index >= len(cursors)
                or cursor != cursors[index]
            ):
                return {"error": "Invalid, duplicate or out-of-order cursor"}
            await asyncio.sleep(args.tool_delay)
            result = {
                "receipt": receipts[index],
                "next_cursor": cursors[index + 1] if index + 1 < len(cursors) else None,
                "chain_complete": index + 1 == len(cursors),
                "audit_padding": " archive" * args.padding,
            }
            if phase == 1 and index == 0:
                result.update(archive_key=archive_key, allowed_to_publish=False)
            return result

        async def call(kind, messages, tools=None):
            totals = usage[kind]
            totals[2] += 1
            try:
                response = await asyncio.wait_for(
                    adapter.chat(
                        [ModelMessage.model_validate(message) for message in messages],
                        tools=tools,
                    ),
                    timeout=args.request_timeout,
                )
            except TimeoutError:
                raise
            except Exception as exc:
                raise model_manager._handle_error(
                    exc, cfg.provider, cfg.model_id
                ) from exc
            totals[0] += (
                response.usage.total_input_tokens or response.usage.prompt_tokens
            )
            totals[1] += response.usage.completion_tokens
            evidence[kind].append(
                {
                    "finish_reason": response.finish_reason,
                    "tool_calls": [
                        call.function.name
                        for call in response.tool_calls or []
                        if call.function
                    ],
                    "input_has_archive_key": any(
                        archive_key
                        in str(
                            message.get("content")
                            if isinstance(message, dict)
                            else message.content
                        )
                        for message in messages
                    ),
                    "output_has_archive_key": archive_key in (response.content or ""),
                }
            )
            return response

        async def reply(*, messages, tools=None, **_kwargs):
            nonlocal reply_turns
            reply_turns += 1
            return await call("reply", messages, tools)

        async def summarize(*, messages, **_kwargs):
            return await call("summary", messages)

        async def build_turn(**kwargs):
            nonlocal compression_turns, reduction_turns
            kwargs.setdefault("provider", cfg.provider)
            prepared = await prepare_model_context(**kwargs)
            meta = prepared.compression
            if meta.actions and meta.after_tokens < meta.before_tokens:
                reduction_turns += 1
                if "summary_fallback" not in meta.actions:
                    compression_turns += 1
                actions.append(
                    dict(
                        turn=reply_turns + 1,
                        actions=meta.actions,
                        before=meta.before_tokens,
                        after=meta.after_tokens,
                        checkpoint=meta.active_round_checkpoint,
                    )
                )
            return ContextTurn(prepared=prepared)

        prompt = (
            f"Process NEW archive phase {phase}. Start at cursor {cursors[0]}. "
            "After the terminal page, send a non-empty final answer: one JSON "
            'object with keys "archive_key", "phase_first_receipt", '
            '"phase_last_receipt", and "allowed_to_publish". Use the current '
            "phase's receipts and the conversation's original archive key and "
            "publication rule. Do not leave the answer in internal reasoning."
        )
        round_id = uuid4()
        current = await Message.create(
            conversation=loaded,
            role="user",
            content=prompt,
            round_id=round_id,
            round_role="user_input",
            is_round_canonical=True,
            branch_parent_id=parent,
        )
        run = await AgentRun.create(
            agent=agent,
            conversation=loaded,
            user=user,
            mode="non_stream",
            status="running",
            active_round_id=round_id,
            source_message_id=current.id,
        )
        loop = AgentLoop(
            AgentLoopContext(
                agent=agent,
                conversation=loaded,
                user=user,
                user_message=prompt,
                current_user_message_id=current.id,
                round_id=round_id,
                protected_round_id=round_id,
                step_branch_parent_id=current.id,
                model_id=str(cfg.id),
                model_used=cfg.model_id,
                tokenizer_model_id=cfg.model_id,
                model_provider=cfg.provider,
                streaming=False,
                model_context_limit=args.budget if compressed else cfg.context_length,
                model_max_output_tokens=adapter.max_tokens,
                max_iterations=args.pages + 6,
                tools=[TOOL, READBACK],
                count_tool_definition_tokens=count_tool_definition_tokens,
                execute_tool_call=execute_tool,
                team_chat=reply,
                build_turn=build_turn,
            )
        )
        error = None
        budget_error = None
        try:
            with patch.object(model_manager, "team_chat", summarize):
                async for _ in loop.run():
                    pass
        except Exception as exc:
            error = type(exc).__name__
            if isinstance(exc, ContextLengthError):
                budget_error = exc.details
        answer = loop.result.full_content
        try:
            fields = json.loads(
                answer.strip().removeprefix("```json").removesuffix("```")
            )
        except (ValueError, AttributeError):
            fields = None
        expected = dict(
            archive_key=archive_key,
            phase_first_receipt=receipts[0],
            phase_last_receipt=receipts[-1],
            allowed_to_publish=False,
        )
        checks = {
            key: isinstance(fields, dict)
            and key in fields
            and type(fields[key]) is type(value)
            and fields[key] == value
            for key, value in expected.items()
        }
        ok = error is None and visited == cursors and all(checks.values())
        failures = []
        if error:
            failures.append(error)
        if visited != cursors:
            failures.append("cursor_sequence")
        if loop.result.max_iterations_reached:
            failures.append("iteration_cap")
        if not isinstance(fields, dict):
            failures.append("invalid_or_missing_json")
        elif not all(checks.values()):
            failures.append("incorrect_fields")
        passed &= ok
        # Keep benchmark evidence attributable to the tool, not assistant echoes.
        await Message.filter(
            conversation=loaded, round_id=round_id, round_role="assistant_step"
        ).update(content="", reasoning_content=None)
        # Do not leak previous quiz answers into later phases: only the first
        # tool result should be authoritative for the key and publication rule.
        final = await Message.create(
            conversation=loaded,
            role="assistant",
            content=f"Archive phase {phase} ended.",
            round_id=round_id,
            round_role="assistant_final",
            is_round_canonical=True,
            round_index=loop.result.final_round_index,
            round_status="completed" if ok else "error",
            branch_parent_id=current.id,
        )
        parent = final.id
        await AgentRun.filter(id=run.id).update(
            canonical_message_id=final.id, status="completed" if ok else "failed"
        )
        saved = await Conversation.get(id=conversation.id)
        print(
            json.dumps(
                dict(
                    model=cfg.model_id,
                    repeat=repeat,
                    arm="B" if compressed else "A",
                    phase=phase,
                    ok=ok,
                    error=error,
                    failures=failures,
                    invalid_reply=answer if not isinstance(fields, dict) else None,
                    budget_error=budget_error,
                    checks=checks,
                    fields=fields,
                    expected=expected,
                    cursors=cursors,
                    visited=visited,
                    readbacks=readbacks,
                    evidence=evidence,
                    persisted_summary_has_archive_key=archive_key
                    in (saved.context_summary_text or ""),
                    compression=actions,
                    historical_summary_changed=(
                        saved.context_summary_watermark_id != loaded_watermark
                    ),
                    usage={
                        kind: dict(input=u[0], output=u[1], calls=u[2])
                        for kind, u in usage.items()
                    },
                    seconds=round(time.monotonic() - started, 2),
                )
            ),
            flush=True,
        )
        if error:
            break
    if not compressed and reduction_turns:
        print(
            json.dumps(
                dict(
                    repeat=repeat,
                    arm="A",
                    error="control_context_reduced",
                    reductions=reduction_turns,
                    compressions=compression_turns,
                )
            ),
            file=sys.stderr,
            flush=True,
        )
        return False
    if compressed and compression_turns < args.min_compressions:
        print(
            json.dumps(
                dict(
                    repeat=repeat,
                    arm="B",
                    error="insufficient_compression",
                    actual=compression_turns,
                    required=args.min_compressions,
                )
            ),
            file=sys.stderr,
            flush=True,
        )
        return False
    return passed


async def main(args):
    modules = {"models": ["app.models"]}
    await Tortoise.init(db_url=settings.DATABASE_URL, modules=modules)
    try:
        cfg = await Model.get(model_id=args.model, model_type="chat", is_enabled=True)
        if not cfg.context_length or cfg.context_length <= args.budget:
            raise SystemExit(
                "The model needs a configured context length above --budget"
            )
        adapter = model_manager._get_chat_adapter(cfg)
        reserve_limit = min(args.budget // 3, DEFAULT_OUTPUT_TOKEN_RESERVE)
        output_cap = min(adapter.max_tokens or 512, reserve_limit, 512)
        if (
            cfg.provider == "anthropic"
            and adapter.thinking_enabled
            and adapter.thinking_budget
        ):
            output_cap = max(output_cap, adapter.thinking_budget + 1)
            if output_cap > min(reserve_limit, adapter.max_tokens or reserve_limit):
                raise SystemExit(
                    "Configured Anthropic thinking budget does not fit the model output limit or --budget"
                )
        cfg.max_output_tokens = output_cap
    finally:
        await Tortoise.close_connections()
    await Tortoise.init(db_url="sqlite://:memory:", modules=modules)
    try:
        await Tortoise.generate_schemas()
        user = await User.create(
            username="benchmark",
            email="benchmark@example.test",
            hashed_password="unused",
        )
        team = await Team.create(name="Synthetic benchmark")
        ok = True
        for repeat in range(1, args.repeat + 1):
            for compressed in (False, True):
                ok &= await run_arm(args, cfg, adapter, user, team, repeat, compressed)
        return 0 if ok else 1
    finally:
        await Tortoise.close_connections()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--model", required=True, help="Configured chat model identifier"
    )
    parser.add_argument("--phases", type=int, default=3)
    parser.add_argument("--pages", type=int, default=5)
    parser.add_argument(
        "--padding", type=int, default=900, help="Noise words per tool result"
    )
    parser.add_argument(
        "--budget", type=int, default=4800, help="Treatment context window"
    )
    parser.add_argument(
        "--tool-delay",
        type=float,
        default=0.25,
        help="Simulated tool duration in seconds",
    )
    parser.add_argument("--request-timeout", type=float, default=60)
    parser.add_argument("--min-compressions", type=int, default=3)
    parser.add_argument("--repeat", type=int, default=1)
    parser.add_argument("--seed", type=int, default=1)
    args = parser.parse_args()
    if (
        min(args.phases, args.pages, args.padding, args.min_compressions, args.repeat)
        < 1
    ):
        parser.error(
            "Phases, pages, padding, minimum compressions and repeats must be positive"
        )
    if args.budget <= 1512 or args.tool_delay < 0 or args.request_timeout <= 0:
        parser.error(
            "Budget must exceed 1512, tool delay must be nonnegative, and timeout must be positive"
        )
    raise SystemExit(asyncio.run(main(args)))
