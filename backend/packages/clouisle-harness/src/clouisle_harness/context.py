"""Context budgeting shared by every harness caller.

``build_token_budget`` is the single source of the input-budget arithmetic the
product used before the extraction: the context limit falls back to 32000, the
output reserve is capped by the model output limit and a third of the context,
and the input budget keeps everything else with a floor of 1.

``BudgetedContextStrategy`` is the standalone default. It never invents a
provider tokenizer: it uses the estimator the core hands it or a conservative
compact-JSON byte count. Trimming removes the oldest complete user turns and
keeps the system prefix, the current turn and every assistant/tool exchange
whole. A protected payload that cannot fit raises instead of silently dropping
system constraints or tool protocol.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass, replace

from .errors import ContextBudgetExceeded
from .ports import ContextPreparation
from .types import (
    ContentPart,
    Message,
    PreparedContext,
    RunEvent,  # noqa: F401 - re-exported typing convenience
    ToolSpec,
)

DEFAULT_CONTEXT_LIMIT = 32000
DEFAULT_OUTPUT_TOKEN_RESERVE = 4000
DEFAULT_SAFETY_MARGIN_TOKENS = 1000
CONTEXT_OVERFLOW_OMISSION_PREFIX = (
    "Earlier conversation history was omitted to fit the model's context window."
)
CONTEXT_OVERFLOW_OMISSION_NOTICE = (
    f"{CONTEXT_OVERFLOW_OMISSION_PREFIX} Do not assume its contents."
)


@dataclass(slots=True, frozen=True)
class TokenBudget:
    """Resolved request budget."""

    context_limit: int
    output_reserve: int
    safety_margin: int
    input_budget: int


def build_token_budget(
    *,
    context_limit: int | None,
    model_max_output_tokens: int | None,
    output_token_reserve: int = DEFAULT_OUTPUT_TOKEN_RESERVE,
    safety_margin_tokens: int = DEFAULT_SAFETY_MARGIN_TOKENS,
) -> TokenBudget:
    """Resolve the input budget from a context limit and output reserve."""
    resolved_context_limit = context_limit or DEFAULT_CONTEXT_LIMIT
    resolved_output_reserve = min(
        output_token_reserve,
        model_max_output_tokens or output_token_reserve,
        max(resolved_context_limit // 3, 1),
    )
    input_budget = max(
        resolved_context_limit - resolved_output_reserve - safety_margin_tokens,
        1,
    )
    return TokenBudget(
        context_limit=resolved_context_limit,
        output_reserve=resolved_output_reserve,
        safety_margin=safety_margin_tokens,
        input_budget=input_budget,
    )


def _message_json(message: Message) -> object:
    content = message.content
    if isinstance(content, Sequence) and not isinstance(content, str):
        content = [_content_part_json(part) for part in content]
    payload: dict[str, object] = {"role": message.role, "content": content}
    if message.reasoning_content is not None:
        payload["reasoning_content"] = message.reasoning_content
    if message.name is not None:
        payload["name"] = message.name
    if message.tool_call_id is not None:
        payload["tool_call_id"] = message.tool_call_id
    if message.tool_calls is not None:
        payload["tool_calls"] = [
            {
                "id": call.id,
                "type": "function",
                "function": {"name": call.name, "arguments": call.arguments},
            }
            for call in message.tool_calls
        ]
    return payload


def _content_part_json(part: ContentPart) -> dict[str, object]:
    payload: dict[str, object] = {"type": part.type}
    for field in ("text", "image", "video", "audio", "file"):
        value = getattr(part, field)
        if value is not None:
            payload[field] = dict(value) if isinstance(value, dict) else value
    return payload


def estimate_tokens(messages: Sequence[Message], tools: Sequence[ToolSpec]) -> int:
    """Conservative estimate: compact UTF-8 JSON bytes of view and schemas."""
    payload = {
        "messages": [_message_json(message) for message in messages],
        "tools": [
            {
                "name": tool.name,
                "description": tool.description,
                "parameters": dict(tool.parameters),
                "strict": tool.strict,
            }
            for tool in tools
        ],
    }
    encoded = json.dumps(
        payload, ensure_ascii=False, separators=(",", ":"), default=str
    ).encode("utf-8")
    # A token is never smaller than one UTF-8 byte; 4 bytes per token is the
    # usual English approximation and stays conservative for tool schemas.
    return max(1, len(encoded) // 4)


def _system_prefix_end(messages: Sequence[Message]) -> int:
    index = 0
    while index < len(messages) and messages[index].role == "system":
        index += 1
    return index


def _current_turn_start(messages: Sequence[Message], prefix_end: int) -> int:
    for index in range(len(messages) - 1, prefix_end - 1, -1):
        if messages[index].role == "user":
            return index
    return len(messages)


def _turn_starts(
    messages: Sequence[Message], prefix_end: int, anchor: int
) -> list[int]:
    starts: list[int] = []
    index = prefix_end
    while index < anchor:
        starts.append(index)
        if messages[index].role == "user":
            index += 1
        else:
            # A leading assistant/tool exchange without its user message is
            # still one unit; advance past the whole exchange.
            index += 1
            while index < anchor and messages[index].role != "user":
                index += 1
    return starts


class BudgetedContextStrategy:
    """Trim complete old turns until the budget fits, never the protected turn.

    A tool loop keeps appending assistant calls and tool results to the current
    turn. Older complete tool exchanges are omitted first (with an explicit
    notice), then oversized tool text is truncated in place while the tool
    call/result pairing and ids stay intact. The system prompt, the current
    user instruction and any latest exchange are never dropped; if they alone
    cannot fit, the strategy raises instead of silently discarding a protocol
    message.
    """

    def __init__(
        self,
        *,
        context_limit: int | None = None,
        model_max_output_tokens: int | None = None,
        estimator=None,
    ) -> None:
        self.budget = build_token_budget(
            context_limit=context_limit,
            model_max_output_tokens=model_max_output_tokens,
        )
        self._estimator = estimator or estimate_tokens

    def _estimate(self, request, messages: Sequence[Message]) -> int:
        estimator = request.estimate_tokens or self._estimator
        return int(estimator(messages, request.tools) or 0)

    async def prepare(self, request) -> ContextPreparation:
        budget = request.input_budget or self.budget.input_budget
        messages = list(request.messages)
        prefix_end = _system_prefix_end(messages)
        anchor = _current_turn_start(messages, prefix_end)
        tail = self._compact_tail(request, messages[anchor:], budget)
        if self._estimate(request, messages[:prefix_end] + tail) > budget:
            raise ContextBudgetExceeded(
                "protected context (system, current turn and tool schemas) "
                "exceeds the input budget"
            )

        starts = _turn_starts(messages, prefix_end, anchor)
        candidate = [*messages[:prefix_end], *tail]
        keep_from = anchor
        for keep in [*starts, anchor]:
            attempt = [*messages[:prefix_end], *messages[keep:anchor], *tail]
            if self._estimate(request, attempt) <= budget:
                candidate = attempt
                keep_from = keep
                break
        omitted = keep_from - prefix_end
        notice_index: int | None = None
        if omitted:
            notice_index = prefix_end
            candidate = [
                *candidate[:prefix_end],
                Message(role="user", content=CONTEXT_OVERFLOW_OMISSION_NOTICE),
                *candidate[prefix_end:],
            ]
            if self._estimate(request, candidate) > budget:
                raise ContextBudgetExceeded(
                    "context cannot fit even after omitting older turns"
                )

        async def _finalize() -> PreparedContext:
            history_start = prefix_end + (1 if notice_index is not None else 0)
            protected = set(range(prefix_end)) | set(
                range(history_start, len(candidate))
            )
            if notice_index is not None:
                protected.discard(notice_index)
            return PreparedContext(
                messages=tuple(candidate),
                protected_indexes=frozenset(protected),
                input_budget=budget,
            )

        return ContextPreparation(False, _finalize)

    # -- current-turn compaction -------------------------------------
    def _compact_tail(
        self, request, tail: Sequence[Message], budget: int
    ) -> list[Message]:
        """Fit the current turn while keeping every assistant/tool exchange."""
        if not tail:
            return []
        instruction = tail[0]
        units = _exchange_units(tail)
        if not units:
            return list(tail)
        if self._estimate(request, [instruction, *tail[1:]]) <= budget:
            return list(tail)

        kept = list(units)
        omitted = 0
        while len(kept) > 1:
            kept = kept[1:]
            omitted += 1
            candidate = _tail_from_units(tail, kept)
            if omitted:
                candidate = [
                    instruction,
                    Message(role="user", content=CONTEXT_OVERFLOW_OMISSION_NOTICE),
                    *candidate[1:],
                ]
            if self._estimate(request, candidate) <= budget:
                return candidate
        candidate = _tail_from_units(tail, kept)
        if omitted:
            candidate = [
                instruction,
                Message(role="user", content=CONTEXT_OVERFLOW_OMISSION_NOTICE),
                *candidate[1:],
            ]
        if self._estimate(request, candidate) <= budget:
            return candidate
        return self._truncate_tail(request, candidate, budget)

    def _truncate_tail(
        self, request, tail: list[Message], budget: int
    ) -> list[Message]:
        """Shorten oversized strings in place, preserving ids and pairing."""
        current = list(tail)
        for _ in range(64):
            if self._estimate(request, current) <= budget:
                return current
            index, field = _largest_text(current)
            if index is None:
                break
            message = current[index]
            if field == "content" and isinstance(message.content, str):
                clean = _strip_truncation_marker(message.content)
                if not clean:
                    break
                cut = max(1, len(clean) // 2)
                current[index] = replace(
                    message,
                    content=clean[:cut] + TAIL_TRUNCATION_MARKER,
                )
            elif field == "arguments" and message.tool_calls:
                for position, call in enumerate(message.tool_calls):
                    if call.arguments:
                        calls = list(message.tool_calls)
                        calls[position] = replace(
                            call,
                            arguments=TAIL_TRUNCATION_MARKER.strip(),
                        )
                        current[index] = replace(message, tool_calls=tuple(calls))
                        break
        if self._estimate(request, current) > budget:
            raise ContextBudgetExceeded(
                "the current turn cannot fit the input budget even after "
                "truncating tool output"
            )
        return current


TAIL_TRUNCATION_MARKER = "\n[harness: context truncated]"


def _strip_truncation_marker(value: str) -> str:
    return value.split(TAIL_TRUNCATION_MARKER, 1)[0]


def _exchange_units(tail: Sequence[Message]) -> list[tuple[int, int]]:
    """Group the current turn after its instruction into whole exchanges."""
    units: list[tuple[int, int]] = []
    index = 1
    while index < len(tail):
        end = index + 1
        if tail[index].role == "assistant" and tail[index].tool_calls:
            while end < len(tail) and tail[end].role == "tool":
                end += 1
        units.append((index, end))
        index = end
    return units


def _tail_from_units(
    tail: Sequence[Message], units: Sequence[tuple[int, int]]
) -> list[Message]:
    if not units:
        return [tail[0]]
    return [tail[0], *tail[units[0][0] : units[-1][1]]]


def _largest_text(messages: Sequence[Message]) -> tuple[int | None, str | None]:
    best_index: int | None = None
    best_field: str | None = None
    best_size = 0
    for index, message in enumerate(messages):
        if message.role == "tool" and isinstance(message.content, str):
            size = len(_strip_truncation_marker(message.content))
            if size > best_size:
                best_index, best_field, best_size = index, "content", size
        if message.role == "assistant" and isinstance(message.content, str):
            size = len(_strip_truncation_marker(message.content))
            if size > best_size:
                best_index, best_field, best_size = index, "content", size
        for call in message.tool_calls or ():
            if len(call.arguments) > best_size:
                best_index, best_field, best_size = (
                    index,
                    "arguments",
                    len(call.arguments),
                )
    return best_index, best_field


__all__ = [
    "BudgetedContextStrategy",
    "CONTEXT_OVERFLOW_OMISSION_NOTICE",
    "CONTEXT_OVERFLOW_OMISSION_PREFIX",
    "DEFAULT_CONTEXT_LIMIT",
    "DEFAULT_OUTPUT_TOKEN_RESERVE",
    "DEFAULT_SAFETY_MARGIN_TOKENS",
    "TokenBudget",
    "build_token_budget",
    "estimate_tokens",
]
