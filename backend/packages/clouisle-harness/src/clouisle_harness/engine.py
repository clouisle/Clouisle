"""The single agent state machine shared by the product and the standalone SDK.

One run is a bounded sequence of model turns and tool batches:

- one provider request per iteration, built by the ``ContextStrategy``,
- bounded input-overflow recovery before real output exists,
- streamed model deltas with an empty-stream fallback to ``complete``,
- tool batches split into consecutive shared runs and exclusive barriers,
- per-call call/result events in model order,
- durable pause for a tool that needs a user answer or approval,
- cooperative stop, heartbeat, steering input and deadline/iteration limits.

Persistence and transport stay outside: the engine emits semantic events to a
sink and returns plain data. The product passes an internal ``EngineHost`` that
owns product record writes, history encoding and observability; the standalone
``Harness`` uses observers, the public checkpoint store and its own history.

A product failure raised by an adapter or host propagates to the caller.
``asyncio.CancelledError`` always propagates. Observer failures are diagnostics
only.
"""

from __future__ import annotations

import asyncio
import inspect
import json
import logging
import time
from collections.abc import Awaitable, Callable, Mapping, Sequence
from contextlib import nullcontext
from dataclasses import dataclass, field, replace
from enum import Enum
from types import MappingProxyType
from typing import Any, Protocol

from .context import CONTEXT_OVERFLOW_OMISSION_NOTICE, build_token_budget
from .errors import (
    CheckpointError,
    ConfigurationError,
    ContextOverflowError,
    HarnessError,
)
from .ports import (
    CheckpointStore,
    ContextPreparation,
    ContextStrategy,
    ModelAdapter,
    RunObserver,
    ToolProvider,
)
from .runtime import checkpoint_to_dict
from .types import (
    Checkpoint,
    ConcurrencyPolicy,
    ContextRequest,
    FinishReason,
    JsonValue,
    Message,
    ModelChunk,
    ModelReply,
    ModelRequest,
    PreparedContext,
    ResumeInput,
    RunEvent,
    RunLimits,
    RunRequest,
    RunResult,
    RunStatus,
    StopReason,
    ToolCall,
    ToolContext,
    ToolPause,
    ToolProgress,
    ToolResult,
    ToolSpec,
    Usage,
)

logger = logging.getLogger(__name__)

CONTEXT_OVERFLOW_MAX_RETRIES = 2
DEADLINE_RECOVERY_GRACE_SECONDS = 2.0

# Provider-view protocol events (semantic; transports map them to their own).
EVENT_CONTENT_DELTA = "content_delta"
EVENT_REASONING_START = "reasoning_start"
EVENT_REASONING_DELTA = "reasoning_delta"
EVENT_REASONING_END = "reasoning_end"
EVENT_TOOL_CALL_START = "tool_call_start"
EVENT_TOOL_CALL = "tool_call"
EVENT_TOOL_CALL_PAUSE = "tool_call_pause"
EVENT_TOOL_RESULT = "tool_result"
EVENT_TOOL_PROGRESS = "tool_progress"
EVENT_COMPRESSION_START = "compression_start"
EVENT_COMPRESSION_END = "compression_end"
EVENT_OUTPUT_TRUNCATED = "output_truncated"
EVENT_ITERATION_CAP_REACHED = "iteration_cap_reached"
EVENT_HEARTBEAT = "heartbeat"

PAUSE_TURN_LIMIT = 8


class _Finish(Enum):
    """Internal terminal classification of one tool batch."""

    CONTINUE = "continue"
    WAITING = "waiting"
    STOPPED = "stopped"
    DEADLINE = "deadline"


@dataclass(slots=True)
class _Record:
    """One executed (or paused) call, persisted in model order."""

    call: ToolCall
    result: ToolResult | None = None
    pause: ToolPause | None = None


@dataclass(slots=True)
class _ModelTurn:
    """Accumulators of one model turn."""

    content: str = ""
    reasoning: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)
    finish_reason: str | None = None
    usage: Usage | None = None
    usage_calculated: bool = False
    provider_parts: Sequence[Mapping[str, JsonValue]] | None = None
    provider_parts_persisted: bool = False


class EngineHost(Protocol):
    """Internal product port built by the host, not part of the public SDK.

    The engine probes for the methods it needs, so a minimal host can omit
    observability and heartbeat entirely.
    """

    async def tools_for_turn(self) -> Sequence[ToolSpec]: ...

    async def persist_assistant_step(
        self,
        call_ids: Sequence[str],
        *,
        iteration: int,
        content: str,
        reasoning: str,
        provider_parts: Sequence[Mapping[str, JsonValue]] | None = None,
    ) -> None: ...

    async def persist_tool_result(
        self,
        call_id: str,
        *,
        iteration: int,
        name: str = "",
        model_content: str,
    ) -> None: ...

    async def pause(self, checkpoint: Checkpoint) -> None: ...

    async def consume_inputs(self) -> Sequence[object]: ...

    async def input_consumed(self, item: object) -> None: ...

    async def begin_input_round(
        self,
        items: Sequence[object],
        *,
        content: str,
        reasoning: str,
        iteration: int,
    ) -> None: ...

    async def stop_requested(self) -> bool: ...

    async def is_disconnected(self) -> bool: ...

    async def begin_model_trajectory(
        self,
        messages: Sequence[Message],
        tools: Sequence[ToolSpec],
        *,
        fallback: bool,
    ) -> object: ...

    async def finish_model_trajectory(
        self,
        handle: object,
        *,
        status: str,
        content: str,
        reasoning: str,
        tool_calls: Sequence[ToolCall],
        finish_reason: str | None,
        usage: Usage | None,
        error: str | None,
        first_token_ms: int | None = None,
    ) -> None: ...

    def calculate_usage(
        self,
        *,
        tools: Sequence[ToolSpec],
        messages: Sequence[Message],
        content: str,
        reasoning: str,
        tool_calls: Sequence[ToolCall],
        usage: Usage | None,
    ) -> tuple[int, int, int, int, int]: ...

    async def record_stream_usage(
        self, input_tokens: int, output_tokens: int
    ) -> None: ...


EventSink = Callable[[RunEvent], None]


def safe_arguments(
    arguments: str | Mapping[str, JsonValue] | None,
) -> dict[str, JsonValue]:
    """Parse model-supplied arguments without mutating the original text."""
    if not arguments:
        return {}
    if isinstance(arguments, dict):
        return arguments
    if isinstance(arguments, Mapping):
        return dict(arguments)
    try:
        value = json.loads(arguments)
    except (TypeError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def _reducible_history_units(
    messages: Sequence[Message],
    protected_indexes: set[int] | frozenset[int] | None = None,
) -> tuple[int, int, list[tuple[int, int]]]:
    """Split the view into system prefix, current instruction and units.

    Only history strictly between the system prompt and the last user message
    is reducible. Each unit is one message or an assistant tool-call message
    plus its immediately following tool results, so a retry can never orphan
    half of a tool exchange. Fails closed without a protection mask, and only
    plain assistant text without tool calls is droppable.
    """
    protected = protected_indexes or frozenset()
    prefix_end = 1 if messages and messages[0].role == "system" else 0
    anchor = len(messages)
    for index in range(len(messages) - 1, prefix_end - 1, -1):
        if messages[index].role == "user":
            anchor = index
            break
    if not protected:
        return prefix_end, anchor, []

    units: list[tuple[int, int]] = []
    index = prefix_end
    while index < anchor:
        message = messages[index]
        end = index + 1
        if message.role == "assistant" and message.tool_calls:
            while end < anchor and messages[end].role == "tool":
                end += 1
        droppable = message.role == "assistant" and not message.tool_calls
        if droppable and not any(
            index <= protected_index < end for protected_index in protected
        ):
            units.append((index, end))
        index = end
    return prefix_end, anchor, units


def reduce_history_messages(
    messages: Sequence[Message],
    *,
    drop_all: bool,
    protected_indexes: set[int] | frozenset[int] | None = None,
    notice_index: int | None = None,
) -> tuple[list[Message], int, set[int], int | None]:
    """Drop removable assistant history and disclose the omission explicitly.

    ``notice_index`` is the internally tracked position of a notice this loop
    inserted earlier, or ``None``. It is removed by index and replaced by one
    fresh notice; content is never matched. The system prompt, all user
    messages and all tool-call/tool-result history stay verbatim.
    """
    protected = set(protected_indexes or ())
    prefix_end, _anchor, units = _reducible_history_units(messages, protected)
    if not units:
        return list(messages), 0, protected, notice_index
    drop_count = len(units) if drop_all else max(1, len(units) // 2)
    dropped: set[int] = set()
    for start, end in units[:drop_count]:
        dropped.update(range(start, end))
    if not dropped:
        return list(messages), 0, protected, notice_index
    kept_pairs = [
        (index, message)
        for index, message in enumerate(messages)
        if index not in dropped and index != notice_index
    ]
    insert_at = 1 if prefix_end else 0
    remapped: set[int] = set()
    for new_position, (old_index, _message) in enumerate(kept_pairs):
        if old_index in protected:
            remapped.add(new_position + (1 if new_position >= insert_at else 0))
    kept = [message for _old_index, message in kept_pairs]
    kept.insert(
        insert_at, Message(role="user", content=CONTEXT_OVERFLOW_OMISSION_NOTICE)
    )
    return kept, len(dropped), remapped, insert_at


def tool_call_changed(previous: ToolCall, current: ToolCall) -> bool:
    """Whether a streamed call update changes visible metadata."""
    return previous.name != current.name or safe_arguments(
        previous.arguments
    ) != safe_arguments(current.arguments)


async def _close_stream(stream: object) -> None:
    close = getattr(stream, "aclose", None)
    if callable(close):
        try:
            await close()
        except Exception:
            logger.debug("Provider stream close failed", exc_info=True)


class _Engine:
    """One execution of the state machine."""

    def __init__(
        self,
        *,
        run_id: str,
        limits: RunLimits,
        streaming: bool,
        plugin_ids: tuple[str, ...],
        history: Sequence[Message],
        resume_calls: Sequence[ToolCall] | None,
        resume_visible_names: Sequence[str] | None,
        resume_tool_routes: Mapping[str, int] | None = None,
        iteration: int,
        model: ModelAdapter,
        tool_providers: Sequence[ToolProvider],
        context_strategy: ContextStrategy,
        host: EngineHost | None,
        sink: EventSink,
        checkpoint_store: CheckpointStore | None,
        estimate_tokens: Callable[[Sequence[Message], Sequence[ToolSpec]], int],
        save_checkpoint: bool,
        last_event_time: float | None = None,
        output_truncated: bool = False,
    ) -> None:
        self.run_id = run_id
        self.limits = limits
        self.streaming = streaming
        self.plugin_ids = plugin_ids
        self.history: list[Message] = list(history)
        self._resume_calls = list(resume_calls) if resume_calls is not None else None
        self._resume_visible_names = (
            tuple(resume_visible_names) if resume_visible_names is not None else None
        )
        self._resume_tool_routes = (
            dict(resume_tool_routes) if resume_tool_routes is not None else None
        )
        self._iteration = iteration
        self.model = model
        self.providers = tuple(tool_providers)
        self.context_strategy = context_strategy
        self.host = host
        self.sink = sink
        self.checkpoint_store = checkpoint_store
        self.estimate = estimate_tokens
        self.save_checkpoint = save_checkpoint

        self.sequence = 0
        self._started_monotonic = time.monotonic()
        self._started_wall = time.time()
        self._deadline_monotonic = (
            self._started_monotonic + limits.deadline_seconds
            if limits.deadline_seconds is not None
            else None
        )
        self.usage = Usage()
        self.duration_ms = 0
        self.first_token_ms: int | None = None
        self.terminal_content = ""
        self.terminal_reasoning = ""
        self.output_truncated = output_truncated
        self.checkpoint: Checkpoint | None = None
        self.waiting = False
        self.max_iterations_reached = False
        self.deadline_exceeded = False
        self.manually_stopped = False
        self._consecutive_pause_turns = 0
        self._call_index = 0
        self._last_event_time = (
            last_event_time if last_event_time is not None else time.monotonic()
        )
        self._active_model_finalizer: (
            Callable[[str, str | None], Awaitable[None]] | None
        ) = None
        self._owners: dict[str, ToolProvider] = {}
        self._declared: dict[str, set[str]] = {}
        self._provider_specs: dict[int, dict[str, ToolSpec]] = {}
        self._specs: list[ToolSpec] = []
        self._visible_names: list[str] = list(self._resume_visible_names or ())
        self._started_calls: set[str] = set()
        self._streamed_calls: dict[str, ToolCall] = {}
        # A resumed batch belongs to the model turn whose pause produced the
        # checkpoint; its calls are already declared by that turn's
        # provider-parts assistant step and must not be declared a second time.
        self._resumed_batch = False
        self._resume_pending_id: str | None = None
        self._first_token_time: float | None = None
        self._turn = _ModelTurn()

    # ---------------------------------------------------------------- events
    def _emit(
        self,
        event_type: str,
        payload: Mapping[str, JsonValue] | None = None,
        *,
        iteration: int,
        tool_call_id: str | None = None,
    ) -> None:
        self.sequence += 1
        event = RunEvent(
            sequence=self.sequence,
            type=event_type,
            iteration=iteration,
            tool_call_id=tool_call_id,
            payload=MappingProxyType(dict(payload or {})),
        )
        try:
            self.sink(event)
        except Exception:
            logger.debug("Run observer failed for %s", event_type, exc_info=True)

    def _stamp_turn(self) -> None:
        """Keep the current turn's content on terminal/pause returns."""
        self.terminal_content = self._turn.content
        self.terminal_reasoning = self._turn.reasoning

    def _elapsed_ms(self) -> int:
        return int((time.monotonic() - self._started_monotonic) * 1000)

    @property
    def _deadline_at(self) -> float | None:
        if self._deadline_monotonic is None:
            return None
        remaining = max(0.0, self._deadline_monotonic - time.monotonic())
        return time.time() + remaining

    def _remaining_deadline_seconds(self) -> float | None:
        if self._deadline_monotonic is None:
            return None
        return max(0.0, self._deadline_monotonic - time.monotonic())

    def _deadline_passed(self) -> bool:
        if self._deadline_monotonic is None:
            return False
        return time.monotonic() >= self._deadline_monotonic

    # ---------------------------------------------------------------- tools
    async def _collect_tools(self, iteration: int | None = None) -> list[ToolSpec]:
        if self.host is not None:
            try:
                specs = list(await self.host.tools_for_turn(iteration))
            except TypeError:
                specs = list(await self.host.tools_for_turn())
            self._declared = {"host": {spec.name for spec in specs}}
            self._provider_specs = {}
        else:
            specs = []
            self._provider_specs = {}
            for index, provider in enumerate(self.providers):
                declared = list(await provider.tools())
                self._declared[str(index)] = {spec.name for spec in declared}
                self._provider_specs[index] = {spec.name: spec for spec in declared}
                specs.extend(declared)
        self._owners = {}
        for spec in specs:
            if spec.name in self._owners:
                raise ConfigurationError(f"duplicate tool name: {spec.name!r}")
            owner = self._owner_of(spec.name)
            if owner is None:
                raise ConfigurationError(
                    f"tool {spec.name!r} was declared without a provider"
                )
            self._owners[spec.name] = owner
        self._specs = specs
        self._visible_names = [spec.name for spec in specs]
        return specs

    def _owner_of(self, name: str) -> ToolProvider | None:
        if self.host is not None:
            for provider in self.providers:
                declared = getattr(provider, "declared_names", None)
                names = set(declared() or ()) if callable(declared) else set()
                if name in names:
                    return provider
            return self.providers[0] if self.providers else None
        for index, provider in enumerate(self.providers):
            if name in self._declared.get(str(index), set()):
                return provider
        return None

    def _concurrency_of(self, name: str) -> str:
        probe = getattr(self.host, "tool_concurrency", None)
        if callable(probe):
            policy = probe(name)
            return (
                policy.value if isinstance(policy, ConcurrencyPolicy) else str(policy)
            )
        if self.host is None:
            owner = self._owners.get(name)
            if owner is not None:
                for index, provider in enumerate(self.providers):
                    if provider is owner:
                        spec = self._provider_specs.get(index, {}).get(name)
                        if spec is not None:
                            policy = spec.concurrency
                            return (
                                policy.value
                                if isinstance(policy, ConcurrencyPolicy)
                                else str(policy)
                            )
                        return ConcurrencyPolicy.EXCLUSIVE.value
        for spec in self._specs:
            if spec.name == name:
                policy = spec.concurrency
                return (
                    policy.value
                    if isinstance(policy, ConcurrencyPolicy)
                    else str(policy)
                )
        return ConcurrencyPolicy.EXCLUSIVE.value

    # ---------------------------------------------------------- persistence
    async def _persist_assistant_step(
        self,
        calls: Sequence[ToolCall],
        *,
        iteration: int,
        content: str,
        reasoning: str,
    ) -> None:
        named = [call for call in calls if call.name]
        declared_by_parts = (
            self.host is None
            and self._resumed_batch
            and self._declare_resumed_calls(named)
        )
        if named and not declared_by_parts:
            # One original model turn maps to exactly one provider replay
            # payload. Per-tool persistence writes several assistant steps for
            # that turn, so only the first step carries the parts; the history
            # merge restores them onto the grouped batch.
            provider_parts = None
            attach_provider_parts = (
                self._turn.provider_parts is not None
                and not self._turn.provider_parts_persisted
            )
            if attach_provider_parts:
                provider_parts = self._turn.provider_parts
            self.history.append(
                Message(
                    role="assistant",
                    content=content,
                    reasoning_content=reasoning or None,
                    tool_calls=tuple(
                        ToolCall(
                            id=call.id,
                            name=call.name,
                            arguments=call.arguments,
                            provider_id=call.provider_id,
                            thought_signature=call.thought_signature,
                        )
                        for call in named
                    ),
                    provider_parts=provider_parts,
                )
            )
        if self.host is not None and named:
            persist = self.host.persist_assistant_step
            params = inspect.signature(persist).parameters
            supports_kwargs = any(
                p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()
            )
            if "calls" in params or supports_kwargs:
                extra: dict[str, object] = {"calls": tuple(named)}
                if "provider_parts" in params or supports_kwargs:
                    extra["provider_parts"] = provider_parts
                await persist(  # type: ignore[call-arg]
                    [call.id for call in named],
                    iteration=iteration,
                    content=content,
                    reasoning=reasoning,
                    **extra,
                )
            else:
                await persist(
                    [call.id for call in named],
                    iteration=iteration,
                    content=content,
                    reasoning=reasoning,
                )
            if attach_provider_parts:
                self._turn.provider_parts_persisted = True

    def _declare_resumed_calls(self, calls: Sequence[ToolCall]) -> bool:
        """Declare resumed calls on their original provider-parts step.

        A paused batch was returned by one model turn. When that turn's
        assistant step carries ``provider_parts``, adapters replay it verbatim,
        so the resumed suffix must extend that same step instead of appending a
        second assistant entry that declares the calls again. Returns whether
        the calls were folded into an existing step.
        """
        pending_id = self._resume_pending_id
        if not pending_id or not calls:
            return False
        for index in range(len(self.history) - 1, -1, -1):
            entry = self.history[index]
            if entry.role != "assistant" or not entry.provider_parts:
                continue
            declared = {call.id for call in entry.tool_calls or () if call.id}
            if pending_id not in declared:
                continue
            merged = list(entry.tool_calls or ())
            for call in calls:
                if call.id and call.id in declared:
                    continue
                if call.id:
                    declared.add(call.id)
                merged.append(call)
            self.history[index] = replace(entry, tool_calls=tuple(merged))
            return True
        return False

    async def _persist_tool_result(self, record: _Record, *, iteration: int) -> None:
        if record.result is None:
            return
        if not (
            record.call.id
            and any(
                m.role == "tool" and m.tool_call_id == record.call.id
                for m in self.history
            )
        ):
            self.history.append(
                Message(
                    role="tool",
                    content=record.result.model_content,
                    name=record.call.name or None,
                    tool_call_id=record.call.id,
                )
            )
        if self.host is not None:
            await self.host.persist_tool_result(
                record.call.id,
                iteration=iteration,
                name=record.call.name,
                model_content=record.result.model_content,
            )

    async def _append_assistant_history(
        self,
        *,
        content: str,
        reasoning: str,
        iteration: int,
        provider_parts: Sequence[Mapping[str, JsonValue]] | None = None,
    ) -> None:
        if not content and not provider_parts:
            return
        self.history.append(
            Message(
                role="assistant",
                content=content,
                reasoning_content=reasoning or None,
                provider_parts=provider_parts,
            )
        )
        hook = getattr(self.host, "append_assistant_history", None)
        if callable(hook):
            params = inspect.signature(hook).parameters
            extra: dict[str, object] = {}
            if "provider_parts" in params or any(
                p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()
            ):
                extra["provider_parts"] = provider_parts
            await hook(
                content=content,
                reasoning=reasoning,
                iteration=iteration,
                **extra,
            )

    # ------------------------------------------------------------- overflow
    async def _shed_optional_tools(self) -> list[str]:
        removed: list[str] = []
        for provider in self.providers:
            reducer = getattr(provider, "reduce_for_retry", None)
            if not callable(reducer):
                continue
            try:
                names = await reducer()
            except Exception:
                logger.warning("Optional tool schema reduction failed", exc_info=True)
                continue
            removed.extend(str(name) for name in names or () if name)
        return removed

    def _estimate_tokens(
        self, messages: Sequence[Message], tools: Sequence[ToolSpec]
    ) -> int:
        try:
            return int(self.estimate(messages, tools) or 0)
        except Exception:
            logger.debug("Token estimation failed", exc_info=True)
            return 0

    async def _apply_context_overflow_retry(
        self,
        *,
        attempt: int,
        messages: Sequence[Message],
        tools: Sequence[ToolSpec],
        protected: set[int],
        notice_index: int | None,
    ) -> (
        tuple[list[Message], list[ToolSpec], list[str], int, set[int], int | None]
        | None
    ):
        if attempt >= CONTEXT_OVERFLOW_MAX_RETRIES:
            return None
        removed_tools: list[str] = []
        new_tools = list(tools)
        if attempt == 0:
            removed_tools = await self._shed_optional_tools()
            if removed_tools:
                new_tools = await self._collect_tools(self._iteration)
                if [spec.name for spec in new_tools] == [spec.name for spec in tools]:
                    removed_tools = []
        before = self._estimate_tokens(messages, tools)
        candidate = messages
        candidate_protected = set(protected)
        candidate_notice = notice_index
        removed_messages = 0
        for drop_all in (attempt > 0, True):
            reduced, dropped, remapped, new_notice = reduce_history_messages(
                messages,
                drop_all=drop_all,
                protected_indexes=protected,
                notice_index=notice_index,
            )
            if not dropped:
                continue
            if self._estimate_tokens(reduced, new_tools) < before:
                candidate = reduced
                candidate_protected = remapped
                candidate_notice = new_notice
                removed_messages = dropped
                break
        if candidate is messages and not removed_tools:
            return None
        return (
            candidate,
            new_tools,
            removed_tools,
            removed_messages,
            candidate_protected,
            candidate_notice,
        )

    def _overflow_compression_events(
        self,
        *,
        before_tokens: int,
        after_tokens: int,
        input_budget: int,
        removed_tools: Sequence[str],
        removed_messages: int,
        iteration: int,
    ) -> None:
        actions = ["provider_overflow_retry"]
        if removed_messages:
            actions.append("provider_overflow_history_omitted")
        if removed_tools:
            actions.append("provider_overflow_tool_schemas_shed")
        limit = int(self.limits.context_limit or 0)
        meta: dict[str, JsonValue] = {
            "stage": "fallback",
            "before_tokens": before_tokens,
            "after_tokens": after_tokens,
            "input_budget": input_budget or max(before_tokens, 1),
            "trigger_ratio": 0.9,
            "utilization_before": before_tokens / limit if limit else 0.0,
            "utilization_after": after_tokens / limit if limit else 0.0,
            "policy_used": "provider_overflow_retry",
            "actions": actions,
            "context_limit": limit,
            "context_limit_source": "configured" if limit else "default",
        }
        self._emit(
            EVENT_COMPRESSION_START,
            {"stage": "fallback", "trigger": "provider_overflow"},
            iteration=iteration,
        )
        self._emit(
            EVENT_COMPRESSION_END,
            {"compression": meta, "trigger": "provider_overflow"},
            iteration=iteration,
        )
        logger.warning(
            "Provider context overflow; retrying with a reduced request "
            "(messages_removed=%d, tools_shed=%d)",
            removed_messages,
            len(removed_tools),
        )

    async def _retry_view(
        self,
        *,
        exc: ContextOverflowError,
        attempt: int,
        messages: Sequence[Message],
        tools: Sequence[ToolSpec],
        protected: set[int],
        notice_index: int | None,
        input_budget: int,
        iteration: int,
    ) -> tuple[list[Message], list[ToolSpec], set[int], int | None] | None:
        if not exc.retryable:
            return None
        before = self._estimate_tokens(messages, tools)
        retry = await self._apply_context_overflow_retry(
            attempt=attempt,
            messages=messages,
            tools=tools,
            protected=protected,
            notice_index=notice_index,
        )
        if retry is None:
            return None
        messages, tools, removed_tools, removed_messages, protected, notice_index = (
            retry
        )
        self._overflow_compression_events(
            before_tokens=before,
            after_tokens=self._estimate_tokens(messages, tools),
            input_budget=input_budget,
            removed_tools=removed_tools,
            removed_messages=removed_messages,
            iteration=iteration,
        )
        return messages, tools, protected, notice_index

    # ------------------------------------------------------------ model turn
    async def _complete_with_retry(
        self,
        *,
        messages: list[Message],
        tools: list[ToolSpec],
        protected: set[int],
        notice_index: int | None,
        input_budget: int,
        iteration: int,
        finalize: Callable[[str, str | None], Awaitable[None]],
        on_retry: Callable[[list[Message], list[ToolSpec], set[int]], Awaitable[None]],
        initial_retries: int = 0,
    ) -> ModelReply:
        attempt = initial_retries
        while True:
            request = ModelRequest(
                messages=tuple(messages),
                tools=tuple(tools),
                max_output_tokens=self.limits.max_output_tokens,
            )
            try:
                return await self.model.complete(request)
            except asyncio.CancelledError:
                await finalize("cancelled", "cancelled")
                raise
            except ContextOverflowError as exc:
                await finalize("failed", f"{type(exc).__name__}: {exc}")
                retry = await self._retry_view(
                    exc=exc,
                    attempt=attempt,
                    messages=messages,
                    tools=tools,
                    protected=protected,
                    notice_index=notice_index,
                    input_budget=input_budget,
                    iteration=iteration,
                )
                if retry is None:
                    raise
                messages, tools, protected, notice_index = retry
                attempt += 1
                await on_retry(messages, tools, protected)
        raise AssertionError("unreachable")

    async def _stream_with_retry(
        self,
        *,
        messages: list[Message],
        tools: list[ToolSpec],
        protected: set[int],
        notice_index: int | None,
        input_budget: int,
        iteration: int,
        finalize: Callable[[str, str | None], Awaitable[None]],
        on_retry: Callable[[list[Message], list[ToolSpec], set[int]], Awaitable[None]],
        initial_retries: int = 0,
    ) -> tuple[ModelChunk | None, object, int, int | None]:
        """Return (first chunk, stream, retry count, notice index)."""
        attempt = initial_retries
        while True:
            request = ModelRequest(
                messages=tuple(messages),
                tools=tuple(tools),
                max_output_tokens=self.limits.max_output_tokens,
            )
            stream: object | None = None
            try:
                stream = self.model.stream(request)
                return await stream.__anext__(), stream, attempt, notice_index
            except StopAsyncIteration:
                return None, stream, attempt, notice_index
            except asyncio.CancelledError:
                if stream is not None:
                    await _close_stream(stream)
                await finalize("cancelled", "cancelled")
                raise
            except ContextOverflowError as exc:
                if stream is not None:
                    await _close_stream(stream)
                await finalize("failed", f"{type(exc).__name__}: {exc}")
                retry = await self._retry_view(
                    exc=exc,
                    attempt=attempt,
                    messages=messages,
                    tools=tools,
                    protected=protected,
                    notice_index=notice_index,
                    input_budget=input_budget,
                    iteration=iteration,
                )
                if retry is None:
                    raise
                messages, tools, protected, notice_index = retry
                attempt += 1
                await on_retry(messages, tools, protected)
            except Exception:
                if stream is not None:
                    await _close_stream(stream)
                raise

    async def _finalize_active_model(self, status: str, error: str | None) -> None:
        finalizer = self._active_model_finalizer
        if finalizer is None:
            return
        self._active_model_finalizer = None
        try:
            await finalizer(status, error)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.debug("Model trajectory finalization dropped", exc_info=True)

    async def _begin_trajectory(
        self,
        messages: Sequence[Message],
        tools: Sequence[ToolSpec],
        *,
        fallback: bool,
    ) -> object:
        if self.host is None or not hasattr(self.host, "begin_model_trajectory"):
            return None
        try:
            return await self.host.begin_model_trajectory(
                messages, tools, fallback=fallback
            )
        except Exception:
            logger.debug("Model request trajectory dropped", exc_info=True)
            return None

    async def _finish_trajectory(
        self,
        handle: object,
        turn: _ModelTurn,
        status: str,
        error: str | None = None,
        first_token_ms: int | None = None,
    ) -> None:
        if self.host is None or handle is None:
            return
        finish = getattr(self.host, "finish_model_trajectory", None)
        if not callable(finish):
            return
        try:
            kwargs: dict[str, Any] = {
                "status": status,
                "content": turn.content,
                "reasoning": turn.reasoning,
                "tool_calls": tuple(turn.tool_calls),
                "finish_reason": turn.finish_reason,
                "usage": turn.usage,
                "error": error,
            }
            if first_token_ms is not None:
                kwargs["first_token_ms"] = first_token_ms
            await finish(handle, **kwargs)
        except Exception:
            logger.debug("Model response trajectory dropped", exc_info=True)

    # ---------------------------------------------------------- tool batches
    def _partition_tool_batch(self, calls: Sequence[ToolCall]) -> list[list[ToolCall]]:
        groups: list[list[ToolCall]] = []
        current: list[ToolCall] = []
        current_shared = False
        for call in calls:
            shared = self._concurrency_of(call.name) == "shared"
            if current and shared != current_shared:
                groups.append(current)
                current = []
            if not current:
                current_shared = shared
            current.append(call)
        if current:
            groups.append(current)
        return groups

    def _emit_call(
        self,
        call: ToolCall,
        *,
        iteration: int,
        pause: bool = False,
        dedupe: bool = False,
    ) -> None:
        if not call.name:
            return
        if dedupe:
            previous = self._streamed_calls.get(call.id)
            if previous is not None and not tool_call_changed(previous, call):
                return
        self._emit(
            EVENT_TOOL_CALL_PAUSE if pause else EVENT_TOOL_CALL,
            {"id": call.id, "name": call.name, "arguments": call.arguments},
            iteration=iteration,
            tool_call_id=call.id,
        )

    def _error_result(self, message: str) -> ToolResult:
        content = json.dumps({"error": message}, ensure_ascii=False)
        return ToolResult(model_content=content, display_content=content, is_error=True)

    def _skipped(self, call: ToolCall, reason: str) -> _Record:
        return _Record(call=call, result=self._error_result(reason))

    def _progress_reporter(self, call: ToolCall, iteration: int):
        async def report(update: ToolProgress) -> None:
            self._report_progress(call, update, iteration=iteration)

        return report

    def _report_progress(
        self, call: ToolCall, update: ToolProgress, *, iteration: int
    ) -> None:
        self._emit(
            EVENT_TOOL_PROGRESS,
            {
                "id": call.id,
                "name": call.name,
                "progress": float(update.progress),
                "total": update.total,
                "message": update.message,
            },
            iteration=iteration,
            tool_call_id=call.id,
        )

    async def _stop_poll(self) -> bool:
        if self.host is None:
            return False
        return bool(await self.host.stop_requested())

    async def _disconnected(self) -> bool:
        if self.host is None:
            return False
        return bool(await self.host.is_disconnected())

    async def _execute_one(self, call: ToolCall, *, iteration: int) -> _Record:
        if not call.name:
            return self._skipped(call, "tool_call_truncated")
        owner = self._owners.get(call.name) or self._owner_of(call.name)
        if owner is None:
            return self._skipped(call, f"undeclared_tool: {call.name}")
        self._call_index += 1
        context = ToolContext(
            run_id=self.run_id,
            call_index=self._call_index,
            deadline_at=self._deadline_at,
            stop_requested=(
                self.host.stop_requested if self.host is not None else None
            ),
            report_progress=self._progress_reporter(call, iteration),
        )
        try:
            outcome = await owner.execute(call, context)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning(
                "Tool %s failed in harness: %s",
                call.name,
                str(exc) or type(exc).__name__,
                exc_info=True,
            )
            return _Record(
                call=call, result=self._error_result(str(exc) or type(exc).__name__)
            )
        if isinstance(outcome, ToolPause):
            return _Record(call=call, pause=outcome)
        if not isinstance(outcome, ToolResult):
            raise ConfigurationError("tool execute must return ToolResult or ToolPause")
        return _Record(call=call, result=outcome)

    async def _emit_result(self, record: _Record, *, iteration: int) -> None:
        result = record.result
        if result is None:
            return
        display = result.display_content
        self._emit(
            EVENT_TOOL_RESULT,
            {
                "id": record.call.id,
                "name": record.call.name,
                "display_result": (
                    result.model_content if display is None else display
                ),
                "model_result": result.model_content,
                "is_error": result.is_error,
            },
            iteration=iteration,
            tool_call_id=record.call.id,
        )

    async def _persist_step_and_result(
        self, record: _Record, *, iteration: int
    ) -> None:
        await self._persist_assistant_step(
            [record.call],
            iteration=iteration,
            content=self._turn.content,
            reasoning=self._turn.reasoning,
        )
        await self._persist_tool_result(record, iteration=iteration)

    async def _recover_deadline_records(
        self,
        completed_records: Sequence[_Record],
        *,
        emitted_ids: set[int],
        step_persisted_ids: set[int],
        result_persisted_ids: set[int],
        per_tool: bool,
        records: list[_Record],
        batch_records: list[_Record],
        iteration: int,
    ) -> None:
        to_persist: list[_Record] = []
        for completed in completed_records:
            if completed.pause is not None:
                continue
            rec_key = id(completed)
            if rec_key not in emitted_ids:
                await self._emit_result(completed, iteration=iteration)
                emitted_ids.add(rec_key)
                records.append(completed)
                batch_records.append(completed)
                self._started_calls.discard(completed.call.id)
            if rec_key not in step_persisted_ids or rec_key not in result_persisted_ids:
                to_persist.append(completed)
        try:
            async with asyncio.timeout(DEADLINE_RECOVERY_GRACE_SECONDS):
                if per_tool:
                    for completed in to_persist:
                        rec_key = id(completed)
                        if rec_key not in step_persisted_ids:
                            await self._persist_assistant_step(
                                [completed.call],
                                iteration=iteration,
                                content=self._turn.content,
                                reasoning=self._turn.reasoning,
                            )
                            step_persisted_ids.add(rec_key)
                        if rec_key not in result_persisted_ids:
                            await self._persist_tool_result(
                                completed, iteration=iteration
                            )
                            result_persisted_ids.add(rec_key)
                elif records:
                    await self._flush_records(records, iteration=iteration)
        except TimeoutError:
            logger.warning(
                "Deadline recovery persistence timed out after %.1fs",
                DEADLINE_RECOVERY_GRACE_SECONDS,
            )
        except Exception:
            logger.warning(
                "Deadline recovery persistence failed; preserving deadline result",
                exc_info=True,
            )

    async def _flush_records(
        self, records: Sequence[_Record], *, iteration: int
    ) -> None:
        """Persist the batch's assistant step, then results in model order."""
        await self._persist_assistant_step(
            [record.call for record in records],
            iteration=iteration,
            content=self._turn.content,
            reasoning=self._turn.reasoning,
        )
        for record in records:
            if record.result is not None:
                await self._persist_tool_result(record, iteration=iteration)

    async def _run_tool_batch(
        self, calls: Sequence[ToolCall], *, iteration: int
    ) -> _Finish:
        per_tool = False
        if self.host is not None:
            probe = getattr(self.host, "persist_step_per_tool", None)
            per_tool = bool(probe()) if callable(probe) else False

        records: list[_Record] = []
        batch_records: list[_Record] = []
        pause_record: _Record | None = None
        processed = 0
        for group in self._partition_tool_batch(calls):
            if self._deadline_passed():
                if not per_tool:
                    await self._flush_records(records, iteration=iteration)
                self.deadline_exceeded = True
                return _Finish.DEADLINE
            if await self._disconnected():
                await self._flush_records(records, iteration=iteration)
                self.manually_stopped = True
                return _Finish.STOPPED
            if await self._stop_poll():
                # Cooperative stop between barriers: unstarted calls get
                # explicit protocol-complete skipped results.
                for call in group:
                    record = self._skipped(call, "tool_call_skipped_due_to_stop")
                    self._emit_call(call, iteration=iteration)
                    await self._emit_result(record, iteration=iteration)
                    records.append(record)
                    if per_tool:
                        await self._persist_step_and_result(record, iteration=iteration)
                break

            shared = (
                len(group) > 1
                and self._concurrency_of(group[0].name)
                == ConcurrencyPolicy.SHARED.value
            )
            if shared:
                for call in group:
                    self._emit_call(call, iteration=iteration, dedupe=True)
                tasks = [
                    asyncio.create_task(self._execute_one(call, iteration=iteration))
                    for call in group
                ]
                try:
                    results = await asyncio.gather(*tasks, return_exceptions=True)
                except asyncio.CancelledError:
                    for task in tasks:
                        if not task.done():
                            task.cancel()
                    if self._deadline_passed():
                        completed_records = [
                            task.result()
                            for task in tasks
                            if task.done()
                            and not task.cancelled()
                            and task.exception() is None
                        ]
                        await self._recover_deadline_records(
                            completed_records,
                            emitted_ids=set(),
                            step_persisted_ids=set(),
                            result_persisted_ids=set(),
                            per_tool=per_tool,
                            records=records,
                            batch_records=batch_records,
                            iteration=iteration,
                        )
                    raise
                resolved_records: list[_Record] = []
                for call, result in zip(group, results):
                    processed += 1
                    if isinstance(result, BaseException):
                        if isinstance(result, asyncio.CancelledError):
                            raise result
                        result = self._skipped(
                            call, f"tool_execution_failed: {type(result).__name__}"
                        )
                    if result.pause is not None:
                        self._started_calls.discard(result.call.id)
                        if pause_record is None:
                            pause_record = result
                            batch_records.append(result)
                            continue
                        result = self._skipped(call, "concurrent_tool_pause_superseded")
                    batch_records.append(result)
                    resolved_records.append(result)
                emitted_ids: set[int] = set()
                step_persisted_ids: set[int] = set()
                result_persisted_ids: set[int] = set()
                try:
                    for result in resolved_records:
                        await self._emit_result(result, iteration=iteration)
                        emitted_ids.add(id(result))
                        records.append(result)
                        self._started_calls.discard(result.call.id)
                        if per_tool:
                            await self._persist_assistant_step(
                                [result.call],
                                iteration=iteration,
                                content=self._turn.content,
                                reasoning=self._turn.reasoning,
                            )
                            step_persisted_ids.add(id(result))
                            await self._persist_tool_result(result, iteration=iteration)
                            result_persisted_ids.add(id(result))
                except asyncio.CancelledError:
                    if self._deadline_passed():
                        await self._recover_deadline_records(
                            resolved_records,
                            emitted_ids=emitted_ids,
                            step_persisted_ids=step_persisted_ids,
                            result_persisted_ids=result_persisted_ids,
                            per_tool=per_tool,
                            records=records,
                            batch_records=batch_records,
                            iteration=iteration,
                        )
                    raise
                if pause_record is not None:
                    break
            else:
                for call in group:
                    if self._deadline_passed():
                        if not per_tool and records:
                            await self._recover_deadline_records(
                                (),
                                emitted_ids=set(),
                                step_persisted_ids=set(),
                                result_persisted_ids=set(),
                                per_tool=False,
                                records=records,
                                batch_records=batch_records,
                                iteration=iteration,
                            )
                        self.deadline_exceeded = True
                        return _Finish.DEADLINE
                    self._emit_call(call, iteration=iteration, dedupe=True)
                    try:
                        record = await self._execute_one(call, iteration=iteration)
                    except asyncio.CancelledError:
                        if not per_tool and records and self._deadline_passed():
                            await self._recover_deadline_records(
                                (),
                                emitted_ids=set(),
                                step_persisted_ids=set(),
                                result_persisted_ids=set(),
                                per_tool=False,
                                records=records,
                                batch_records=batch_records,
                                iteration=iteration,
                            )
                        raise
                    processed += 1
                    if record.pause is not None:
                        pause_record = record
                        batch_records.append(record)
                        break
                    self._started_calls.discard(call.id)
                    await self._emit_result(record, iteration=iteration)
                    records.append(record)
                    batch_records.append(record)
                    if per_tool:
                        await self._persist_step_and_result(record, iteration=iteration)
                if pause_record is not None:
                    break

        if pause_record is None:
            if not per_tool:
                await self._flush_records(records, iteration=iteration)
            return _Finish.CONTINUE

        # Ensure wait call IDs remain unique per run so a stale reply or
        # concurrent resume cannot match a later checkpoint.
        used_call_ids: set[str] = set()
        for message in self.history:
            if message.tool_call_id:
                used_call_ids.add(message.tool_call_id)
            for existing_call in message.tool_calls or ():
                if existing_call.id:
                    used_call_ids.add(existing_call.id)
        for prior_record in batch_records:
            if prior_record is not pause_record and prior_record.call.id:
                used_call_ids.add(prior_record.call.id)
        for remaining_call in calls[processed:]:
            if remaining_call.id:
                used_call_ids.add(remaining_call.id)
        if not pause_record.call.id or pause_record.call.id in used_call_ids:
            raise CheckpointError(
                "pending tool call id must be unique across waits in a run"
            )

        # The assistant message carries every call of the batch, including the
        # paused one; only the paused call has no result yet.
        if per_tool:
            await self._persist_assistant_step(
                [pause_record.call],
                iteration=iteration,
                content=self._turn.content,
                reasoning=self._turn.reasoning,
            )
        else:
            await self._flush_records(batch_records, iteration=iteration)
        remaining = list(calls[processed:])
        tool_routes: dict[str, int] = {}
        for name in self._resume_visible_names or self._visible_names:
            owner = self._owners.get(name) or self._owner_of(name)
            if owner is not None:
                for index, provider in enumerate(self.providers):
                    if provider is owner:
                        tool_routes[name] = index
                        break
        checkpoint = Checkpoint(
            schema_version=1,
            run_id=self.run_id,
            iteration=iteration,
            messages=tuple(self.history),
            pending_tool_call=pause_record.call,
            pending_pause=pause_record.pause or ToolPause(kind="question", input={}),
            remaining_tool_calls=tuple(remaining),
            visible_tool_names=tuple(self._resume_visible_names or self._visible_names),
            plugin_ids=self.plugin_ids,
            tool_routes=tool_routes,
            output_truncated=self.output_truncated,
        )
        self.checkpoint = checkpoint
        if self.host is not None:
            await self.host.pause(checkpoint)
        if self.save_checkpoint and self.checkpoint_store is not None:
            await self.checkpoint_store.save(checkpoint)
        self._emit_call(pause_record.call, iteration=iteration, pause=True)
        return _Finish.WAITING

    # --------------------------------------------------------- context/turn
    async def _prepare_turn(
        self, tools: Sequence[ToolSpec], *, iteration: int
    ) -> tuple[PreparedContext, int]:
        budget = build_token_budget(
            context_limit=self.limits.context_limit,
            model_max_output_tokens=self.limits.max_output_tokens,
        )
        request = ContextRequest(
            messages=tuple(self.history),
            tools=tuple(tools),
            input_budget=budget.input_budget,
            retry=0,
            estimate_tokens=self.estimate,
            model=self.model,
        )
        preparation = await self.context_strategy.prepare(request)
        if not isinstance(preparation, ContextPreparation):
            raise ConfigurationError("context prepare must return ContextPreparation")
        if preparation.will_summarize:
            self._emit(
                EVENT_COMPRESSION_START,
                {"stage": "macro", "trigger": "context_limit"},
                iteration=iteration,
            )
        prepared = await preparation.finalize()
        if preparation.staged:
            self._emit(
                EVENT_COMPRESSION_END,
                {"compression": prepared.compression, "trigger": "context_limit"},
                iteration=iteration,
            )
        return prepared, prepared.input_budget or budget.input_budget

    async def _consume_inputs(self) -> None:
        if self.host is None:
            return
        consume = getattr(self.host, "consume_inputs", None)
        if not callable(consume):
            return
        items = list(await consume())
        if not items:
            return
        begin_round = getattr(self.host, "begin_input_round", None)
        if callable(begin_round):
            await begin_round(
                items,
                content="",
                reasoning="",
                iteration=self._iteration,
            )
            self._turn = _ModelTurn()
            self.terminal_content = ""
            self.terminal_reasoning = ""
            return
        consumed = getattr(self.host, "input_consumed", None)
        if callable(consumed):
            for item in items:
                await consumed(item)

    async def _apply_inputs(self) -> bool:
        """Consume queued inputs; return whether steering changed the turn."""
        if self.host is None:
            return False
        consume = getattr(self.host, "consume_inputs", None)
        if not callable(consume):
            return False
        items = list(await consume())
        if not items:
            return False
        begin_round = getattr(self.host, "begin_input_round", None)
        if callable(begin_round):
            await begin_round(
                items,
                content=self._turn.content,
                reasoning=self._turn.reasoning,
                iteration=self._iteration,
            )
            self.terminal_content = ""
            self.terminal_reasoning = ""
            return True
        consumed = getattr(self.host, "input_consumed", None)
        if callable(consumed):
            for item in items:
                await consumed(item)
        await self._append_assistant_history(
            content=self._turn.content,
            reasoning=self._turn.reasoning,
            iteration=self._iteration,
        )
        return True

    def _emit_truncated_started_calls(
        self, known_ids: set[str], *, iteration: int
    ) -> None:
        started = set(self._started_calls)
        for call_id in sorted(started - known_ids):
            self._started_calls.discard(call_id)
            truncated = self._error_result("tool_call_truncated")
            self._emit(
                EVENT_TOOL_RESULT,
                {
                    "id": call_id,
                    "name": "",
                    "display_result": truncated.model_content,
                    "model_result": truncated.model_content,
                    "is_error": True,
                },
                iteration=iteration,
                tool_call_id=call_id,
            )

    # ---------------------------------------------------------------- model
    async def _model_turn(
        self,
        prepared: PreparedContext,
        tools: Sequence[ToolSpec],
        *,
        iteration: int,
        turn_protected: set[int],
        input_budget: int,
        first_token_time: float | None,
    ) -> tuple[
        _ModelTurn,
        bool,
        bool,
        float | None,
        bool,
        list[Message],
        list[ToolSpec],
    ]:
        turn = _ModelTurn()
        self._turn = turn
        messages = list(prepared.messages)
        tool_list = list(tools)
        protected = set(turn_protected)
        notice_index: int | None = None
        client_disconnected = False
        pause_turn_pending = False
        emitted_any = False
        used_fallback = False
        streamed: dict[str, ToolCall] = {}
        state: dict[str, Any] = {
            "finalized": False,
            "handle": None,
            "started_clock": time.monotonic(),
            "first_token_clock": None,
        }

        async def finalize_model(status: str, error: str | None = None) -> None:
            if state["finalized"]:
                return
            state["finalized"] = True
            self._active_model_finalizer = None
            if (
                turn.usage is None
                and self.host is not None
                and status in {"completed", "paused"}
            ):
                try:
                    (
                        input_tokens,
                        output_tokens,
                        cache_read,
                        cache_creation,
                        total_input,
                    ) = self.host.calculate_usage(
                        tools=tool_list,
                        messages=messages,
                        content=turn.content,
                        reasoning=turn.reasoning,
                        tool_calls=turn.tool_calls,
                        usage=None,
                    )
                    if input_tokens or output_tokens:
                        turn.usage = Usage(
                            prompt_tokens=input_tokens,
                            completion_tokens=output_tokens,
                            total_tokens=input_tokens + output_tokens,
                            cache_read_tokens=cache_read,
                            cache_creation_tokens=cache_creation,
                            total_input_tokens=total_input,
                        )
                    turn.usage_calculated = True
                except Exception:
                    logger.debug("Turn usage estimation failed", exc_info=True)
            turn_first_token_ms: int | None = None
            if state["first_token_clock"] is not None:
                turn_first_token_ms = max(
                    0,
                    int((state["first_token_clock"] - state["started_clock"]) * 1000),
                )
            await self._finish_trajectory(
                state["handle"],
                turn,
                status,
                error,
                first_token_ms=turn_first_token_ms,
            )

        async def arm_trajectory(*, fallback: bool) -> None:
            state["started_clock"] = time.monotonic()
            state["first_token_clock"] = None
            state["handle"] = await self._begin_trajectory(
                messages, tool_list, fallback=fallback
            )
            state["finalized"] = False
            self._active_model_finalizer = finalize_model

        async def on_retry(
            retry_messages: list[Message],
            retry_tools: list[ToolSpec],
            retry_protected: set[int],
        ) -> None:
            nonlocal messages, tool_list, protected
            messages = retry_messages
            tool_list = retry_tools
            protected = retry_protected
            turn.usage = None
            await arm_trajectory(fallback=False)

        await arm_trajectory(fallback=False)

        if self.streaming:
            (
                first,
                stream,
                stream_retries,
                stream_notice,
            ) = await self._stream_with_retry(
                messages=messages,
                tools=tool_list,
                protected=protected,
                notice_index=notice_index,
                input_budget=input_budget,
                iteration=iteration,
                finalize=finalize_model,
                on_retry=on_retry,
            )

            async def chunks():
                if first is not None:
                    yield first
                async for item in stream:  # type: ignore[union-attr]
                    yield item

            try:
                stream_finished = False
                async for chunk in chunks():
                    if stream_finished:
                        if chunk.usage:
                            turn.usage = chunk.usage
                        break
                    if chunk.usage:
                        turn.usage = chunk.usage
                    if chunk.provider_parts is not None:
                        turn.provider_parts = list(chunk.provider_parts)
                    if await self._disconnected():
                        client_disconnected = True
                        break
                    if chunk.reasoning_content:
                        emitted_any = True
                        if not turn.reasoning:
                            self._emit(EVENT_REASONING_START, {}, iteration=iteration)
                        turn.reasoning += chunk.reasoning_content
                        self.terminal_reasoning = turn.reasoning
                        if state["first_token_clock"] is None:
                            state["first_token_clock"] = time.monotonic()
                        if first_token_time is None:
                            first_token_time = state["first_token_clock"]
                            self._first_token_time = first_token_time
                        self._emit(
                            EVENT_REASONING_DELTA,
                            {"delta": chunk.reasoning_content},
                            iteration=iteration,
                        )
                    if chunk.content:
                        if turn.reasoning and not turn.content:
                            self._emit(EVENT_REASONING_END, {}, iteration=iteration)
                        turn.content += chunk.content
                        self.terminal_content = turn.content
                        if state["first_token_clock"] is None:
                            state["first_token_clock"] = time.monotonic()
                        if first_token_time is None:
                            first_token_time = state["first_token_clock"]
                            self._first_token_time = first_token_time
                        self._emit(
                            EVENT_CONTENT_DELTA,
                            {"delta": chunk.content},
                            iteration=iteration,
                        )
                    if chunk.tool_call_delta:
                        if state["first_token_clock"] is None:
                            state["first_token_clock"] = time.monotonic()
                    if chunk.tool_calls:
                        emitted_any = True
                        if state["first_token_clock"] is None:
                            state["first_token_clock"] = time.monotonic()
                        turn.tool_calls = list(chunk.tool_calls)
                    if chunk.tool_call_starts:
                        emitted_any = True
                        if state["first_token_clock"] is None:
                            state["first_token_clock"] = time.monotonic()
                        for tool_call in chunk.tool_call_starts:
                            if not tool_call.id:
                                continue
                            self._started_calls.add(tool_call.id)
                            previous = streamed.get(tool_call.id)
                            if previous is not None and not tool_call_changed(
                                previous, tool_call
                            ):
                                continue
                            streamed[tool_call.id] = tool_call
                            self._emit(
                                EVENT_TOOL_CALL_START,
                                {
                                    "id": tool_call.id,
                                    "name": tool_call.name,
                                    "arguments": tool_call.arguments,
                                },
                                iteration=iteration,
                                tool_call_id=tool_call.id,
                            )
                    if (
                        chunk.stop_details
                        and chunk.stop_details.reason == StopReason.PAUSE_TURN
                    ):
                        pause_turn_pending = True
                    if chunk.finish_reason:
                        turn.finish_reason = chunk.finish_reason.value
                        if turn.reasoning and not turn.content:
                            self._emit(EVENT_REASONING_END, {}, iteration=iteration)
                        if chunk.finish_reason == FinishReason.LENGTH:
                            self.output_truncated = True
                            self._emit(EVENT_OUTPUT_TRUNCATED, {}, iteration=iteration)
                        stream_finished = True
                        continue
            except asyncio.CancelledError:
                await finalize_model("cancelled", "cancelled")
                raise
            except Exception as exc:
                if stream_finished:
                    logger.debug(
                        "Trailing stream error ignored after finish_reason: %s",
                        exc,
                        exc_info=True,
                    )
                else:
                    await finalize_model("failed", f"{type(exc).__name__}: {exc}")
                    raise
            finally:
                await _close_stream(stream)  # type: ignore[arg-type]

            if turn.finish_reason in (
                FinishReason.LENGTH.value,
                FinishReason.CONTENT_FILTER.value,
                FinishReason.ERROR.value,
            ):
                turn.tool_calls = []
                turn.provider_parts = None

            if (
                not emitted_any
                and not turn.content
                and not turn.tool_calls
                # A pause_turn carrying provider parts is a replayable
                # assistant turn, not an empty stream: the fallback request
                # cannot include it and would discard the saved parts.
                and not (pause_turn_pending and turn.provider_parts)
                and not client_disconnected
                and turn.finish_reason
                not in (
                    FinishReason.LENGTH.value,
                    FinishReason.CONTENT_FILTER.value,
                    FinishReason.ERROR.value,
                )
            ):
                # The fallback is a distinct provider invocation; finalize the
                # empty stream separately instead of conflating it.
                await finalize_model("empty")
                await arm_trajectory(fallback=True)

                async def on_fallback_retry(
                    retry_messages: list[Message],
                    retry_tools: list[ToolSpec],
                    retry_protected: set[int],
                ) -> None:
                    nonlocal messages, tool_list, protected
                    messages = retry_messages
                    tool_list = retry_tools
                    protected = retry_protected
                    turn.usage = None
                    await arm_trajectory(fallback=True)

                reply = await self._complete_with_retry(
                    messages=messages,
                    tools=tool_list,
                    protected=protected,
                    notice_index=stream_notice,
                    input_budget=input_budget,
                    iteration=iteration,
                    finalize=finalize_model,
                    on_retry=on_fallback_retry,
                    initial_retries=stream_retries,
                )
                used_fallback = True
                _apply_reply(turn, reply, emit=self._emit, iteration=iteration)
                if turn.finish_reason == FinishReason.LENGTH.value:
                    self.output_truncated = True
                if (
                    reply.stop_details
                    and reply.stop_details.reason == StopReason.PAUSE_TURN
                ):
                    pause_turn_pending = True
        else:
            reply = await self._complete_with_retry(
                messages=messages,
                tools=tool_list,
                protected=protected,
                notice_index=notice_index,
                input_budget=input_budget,
                iteration=iteration,
                finalize=finalize_model,
                on_retry=on_retry,
            )
            _apply_reply(turn, reply, emit=self._emit, iteration=iteration)
            if turn.finish_reason == FinishReason.LENGTH.value:
                self.output_truncated = True
            if (
                reply.stop_details
                and reply.stop_details.reason == StopReason.PAUSE_TURN
            ):
                pause_turn_pending = True

        if turn.finish_reason == FinishReason.ERROR.value and not client_disconnected:
            self._emit_truncated_started_calls(set(), iteration=iteration)
            await finalize_model("failed", "model_finish_reason_error")
            raise HarnessError("model finished with error")

        status = (
            "cancelled"
            if client_disconnected
            else "paused"
            if pause_turn_pending
            else "completed"
        )
        await finalize_model(status)
        return (
            turn,
            client_disconnected,
            pause_turn_pending,
            first_token_time,
            used_fallback,
            messages,
            tool_list,
        )

    async def _account_usage(
        self,
        turn: _ModelTurn,
        *,
        tools: Sequence[ToolSpec],
        messages: Sequence[Message],
        used_fallback: bool,
    ) -> None:
        if self.host is None:
            self.usage = self.usage + (turn.usage or Usage())
            return
        if turn.usage_calculated:
            resolved = turn.usage or Usage()
            input_tokens = int(resolved.prompt_tokens or 0)
            output_tokens = int(resolved.completion_tokens or 0)
            cache_read = int(resolved.cache_read_tokens or 0)
            cache_creation = int(resolved.cache_creation_tokens or 0)
            total_input = int(resolved.total_input_tokens or input_tokens)
        else:
            values = self.host.calculate_usage(
                tools=tools,
                messages=messages,
                content=turn.content,
                reasoning=turn.reasoning,
                tool_calls=turn.tool_calls,
                usage=turn.usage,
            )
            (
                input_tokens,
                output_tokens,
                cache_read,
                cache_creation,
                total_input,
            ) = values
        self.usage = self.usage + Usage(
            prompt_tokens=input_tokens,
            completion_tokens=output_tokens,
            cache_read_tokens=cache_read,
            cache_creation_tokens=cache_creation,
            total_input_tokens=total_input,
        )
        if not used_fallback:
            record = getattr(self.host, "record_stream_usage", None)
            if callable(record):
                await record(input_tokens, output_tokens)

    # ------------------------------------------------------------------ run
    def _mark_iteration_cap(self, iteration: int) -> None:
        self.max_iterations_reached = True
        cap = (
            self.host.iteration_cap_content()
            if self.host is not None and hasattr(self.host, "iteration_cap_content")
            else ""
        )
        self._emit(
            EVENT_ITERATION_CAP_REACHED,
            {"content": cap},
            iteration=iteration,
        )
        self.terminal_content = ""
        self.terminal_reasoning = ""

    async def _prepare_resumed_directory(self, iteration: int) -> list[ToolSpec]:
        if self.host is not None:
            await self._collect_tools(iteration)
            return list(self._specs)
        # Preserve original checkpoint routing for the resumed suffix even
        # when fresh discovery omits a previously visible tool.
        specs = await self._collect_tools(iteration)
        routes = self._resume_tool_routes or {}
        for name, index in routes.items():
            if 0 <= index < len(self.providers):
                self._owners[name] = self.providers[index]
        for name in self._resume_visible_names or ():
            if name in self._owners:
                continue
            for provider in self.providers:
                declared = getattr(provider, "declared_names", None)
                handles = getattr(provider, "handles", None)
                if callable(declared) and name in set(declared() or ()):
                    self._owners[name] = provider
                    break
                if callable(handles) and handles(name):
                    self._owners[name] = provider
                    break
            else:
                if len(self.providers) == 1:
                    self._owners[name] = self.providers[0]
        return list(specs)

    async def execute(self) -> RunResult:
        timeout_cm = (
            asyncio.timeout(self._remaining_deadline_seconds())
            if self._deadline_monotonic is not None
            else nullcontext()
        )
        try:
            async with timeout_cm:
                await self._run()
        except TimeoutError:
            if getattr(timeout_cm, "expired", lambda: False)():
                await self._finalize_active_model("cancelled", "deadline_exceeded")
                self.deadline_exceeded = True
                self._stamp_turn()
            else:
                await self._finalize_active_model("failed", "TimeoutError")
                self.duration_ms = self._elapsed_ms()
                raise
        except asyncio.CancelledError:
            await self._finalize_active_model("cancelled", "cancelled")
            self.duration_ms = self._elapsed_ms()
            raise
        except Exception as exc:
            await self._finalize_active_model("failed", f"{type(exc).__name__}: {exc}")
            self.duration_ms = self._elapsed_ms()
            raise
        self.duration_ms = self._elapsed_ms()
        if self._first_token_time is not None:
            self.first_token_ms = int(
                (self._first_token_time - self._started_monotonic) * 1000
            )
        status = (
            RunStatus.WAITING
            if self.waiting
            else RunStatus.DEADLINE_EXCEEDED
            if self.deadline_exceeded
            else RunStatus.ITERATION_LIMIT
            if self.max_iterations_reached
            else RunStatus.STOPPED
            if self.manually_stopped
            else RunStatus.COMPLETED
        )
        return RunResult(
            status=status,
            content=self.terminal_content,
            reasoning_content=self.terminal_reasoning,
            output_truncated=self.output_truncated,
            usage=self.usage,
            duration_ms=self.duration_ms,
            first_token_ms=self.first_token_ms,
            checkpoint=self.checkpoint,
        )

    def partial_result(self) -> RunResult:
        """State captured so far, for a caller that logs the failure."""
        return RunResult(
            status=RunStatus.STOPPED,
            content=self.terminal_content,
            reasoning_content=self.terminal_reasoning,
            output_truncated=self.output_truncated,
            usage=self.usage,
            duration_ms=self._elapsed_ms(),
            first_token_ms=self.first_token_ms,
            checkpoint=self.checkpoint,
        )

    async def _run(self) -> None:
        iteration = self._iteration
        first_token_time: float | None = None
        resume_calls = self._resume_calls

        while True:
            if (
                self.limits.max_iterations is not None
                and iteration >= self.limits.max_iterations
                and not resume_calls
            ):
                if resume_calls is not None or self._consecutive_pause_turns > 0:
                    self._mark_iteration_cap(iteration)
                break
            iteration += 1
            self._iteration = iteration
            if self._deadline_passed():
                self.deadline_exceeded = True
                self._stamp_turn()
                return

            heartbeat = getattr(self.host, "send_heartbeat", None)
            if callable(heartbeat):
                should_continue, new_last = await heartbeat(
                    self._last_event_time, 0.0, None
                )
                if not should_continue:
                    self.manually_stopped = True
                    self._stamp_turn()
                    return
                if new_last > self._last_event_time:
                    self._emit(EVENT_HEARTBEAT, {}, iteration=iteration)
                    self._last_event_time = new_last

            if resume_calls is None:
                await self._consume_inputs()
            if await self._stop_poll():
                self.manually_stopped = True
                self._stamp_turn()
                return

            prepared: PreparedContext | None = None
            turn_protected: set[int] = set()
            input_budget = build_token_budget(
                context_limit=self.limits.context_limit,
                model_max_output_tokens=self.limits.max_output_tokens,
            ).input_budget
            if resume_calls is None:
                turn_tools = await self._collect_tools(iteration)
                prepared, input_budget = await self._prepare_turn(
                    turn_tools, iteration=iteration
                )
                turn_protected = set(prepared.protected_indexes)
            else:
                # A resumed batch keeps the schemas and routing of the original
                # response while leaving fresh discovery for the next model turn.
                turn_tools = await self._prepare_resumed_directory(iteration)

            self._turn = _ModelTurn()
            self._streamed_calls = {}
            used_fallback = False
            client_disconnected = False
            pause_turn_pending = False
            was_resume = resume_calls is not None
            self._resumed_batch = was_resume
            if was_resume:
                self._turn.tool_calls = list(resume_calls)
                resume_calls = None
                self._resume_calls = None
                iteration -= 1
                self._resume_pending_id = next(
                    (
                        message.tool_call_id
                        for message in reversed(self.history)
                        if message.role == "tool" and message.tool_call_id
                    ),
                    None,
                )
            else:
                assert prepared is not None
                (
                    self._turn,
                    client_disconnected,
                    pause_turn_pending,
                    first_token_time,
                    used_fallback,
                    effective_messages,
                    effective_tools,
                ) = await self._model_turn(
                    prepared,
                    turn_tools,
                    iteration=iteration,
                    turn_protected=turn_protected,
                    input_budget=input_budget,
                    first_token_time=first_token_time,
                )
                await self._account_usage(
                    self._turn,
                    tools=effective_tools,
                    messages=effective_messages,
                    used_fallback=used_fallback,
                )
                if self._deadline_passed():
                    self.deadline_exceeded = True
                    return
                known = {call.id for call in self._turn.tool_calls if call.id}
                self._emit_truncated_started_calls(known, iteration=iteration)
                if client_disconnected:
                    self.manually_stopped = True
                    self._stamp_turn()
                    return

            if self._turn.tool_calls:
                self._consecutive_pause_turns = 0
                finish = await self._run_tool_batch(
                    self._turn.tool_calls, iteration=iteration
                )
                if was_resume:
                    self._resume_visible_names = None
                    self._resume_tool_routes = None
                    reset = getattr(self.host, "finish_resume_batch", None)
                    if callable(reset):
                        reset()
                if finish == _Finish.DEADLINE:
                    self._stamp_turn()
                    return
                if finish == _Finish.STOPPED:
                    self._stamp_turn()
                    return
                if finish == _Finish.WAITING:
                    self.waiting = True
                    self._stamp_turn()
                    return
                if (
                    self.limits.max_iterations is not None
                    and iteration >= self.limits.max_iterations
                ):
                    self._mark_iteration_cap(iteration)
                    break
                continue

            if was_resume:
                # The saved suffix is done (or empty); the next model turn
                # consumes the imported result with a fresh tool directory.
                self._resume_visible_names = None
                self._resume_tool_routes = None
                reset = getattr(self.host, "finish_resume_batch", None)
                if callable(reset):
                    reset()
                continue

            if pause_turn_pending and not self._turn.tool_calls:
                if self._consecutive_pause_turns < PAUSE_TURN_LIMIT:
                    self._consecutive_pause_turns += 1
                    await self._append_assistant_history(
                        content=self._turn.content,
                        reasoning=self._turn.reasoning,
                        iteration=iteration,
                        provider_parts=self._turn.provider_parts,
                    )
                    self._turn = _ModelTurn()
                    continue
            if await self._stop_poll():
                self.manually_stopped = True
                self._stamp_turn()
                return
            if await self._apply_inputs():
                self._turn = _ModelTurn()
                continue
            if await self._stop_poll():
                self.manually_stopped = True
                self._stamp_turn()
                return
            break

        self.terminal_content = self._turn.content
        self.terminal_reasoning = self._turn.reasoning


def _apply_reply(turn: _ModelTurn, reply: ModelReply, *, emit, iteration: int) -> None:
    turn.finish_reason = (
        reply.finish_reason.value if reply.finish_reason is not None else None
    )
    turn.usage = reply.usage
    truncated_or_blocked = reply.finish_reason in (
        FinishReason.LENGTH,
        FinishReason.CONTENT_FILTER,
        FinishReason.ERROR,
    )
    turn.tool_calls = [] if truncated_or_blocked else list(reply.tool_calls or ())
    turn.content = reply.content or ""
    turn.reasoning = reply.reasoning_content or ""
    turn.provider_parts = (
        None
        if truncated_or_blocked
        else list(reply.provider_parts)
        if reply.provider_parts is not None
        else None
    )
    if reply.reasoning_content:
        emit(EVENT_REASONING_START, {}, iteration=iteration)
        emit(
            EVENT_REASONING_DELTA,
            {"delta": reply.reasoning_content},
            iteration=iteration,
        )
        emit(EVENT_REASONING_END, {}, iteration=iteration)
    if reply.content:
        emit(EVENT_CONTENT_DELTA, {"delta": reply.content}, iteration=iteration)
    if reply.finish_reason == FinishReason.LENGTH:
        emit(EVENT_OUTPUT_TRUNCATED, {}, iteration=iteration)


# ---------------------------------------------------------------------------
# Public SDK
# ---------------------------------------------------------------------------


class Harness:
    """One harness assembled from fixed components.

    ``tool_providers`` are fixed for the instance; each provider's ``tools()``
    is re-read per turn so gradual discovery stays possible. Observers receive
    semantic events in core order; ``checkpoint_store`` persists a waiting run
    so another process can resume it with ``Harness.run(..., resume=...)``.
    """

    def __init__(
        self,
        model: ModelAdapter,
        tool_providers: Sequence[ToolProvider],
        context_strategy: ContextStrategy,
        *,
        observers: Sequence[RunObserver] = (),
        checkpoint_store: CheckpointStore | None = None,
        estimate_tokens: (
            Callable[[Sequence[Message], Sequence[ToolSpec]], int] | None
        ) = None,
    ) -> None:
        if not (
            callable(getattr(model, "stream", None))
            and callable(getattr(model, "complete", None))
        ):
            raise ConfigurationError("model adapter must implement stream/complete")
        if not callable(getattr(context_strategy, "prepare", None)):
            raise ConfigurationError("context strategy must implement prepare")
        if not tool_providers:
            raise ConfigurationError("at least one tool provider is required")
        for provider in tool_providers:
            if not callable(getattr(provider, "tools", None)) or not callable(
                getattr(provider, "execute", None)
            ):
                raise ConfigurationError("tool provider must implement tools/execute")
        self.model = model
        self.tool_providers = tuple(tool_providers)
        self.context_strategy = context_strategy
        self.observers = tuple(observers)
        self.checkpoint_store = checkpoint_store
        self.estimate_tokens = estimate_tokens or _default_estimate
        self._pending_checkpoints: dict[str, Checkpoint] = {}
        self._resume_locks: dict[str, asyncio.Lock] = {}

    async def run(
        self, request: RunRequest, *, resume: ResumeInput | None = None
    ) -> RunResult:
        history = list(request.messages)
        resume_calls: list[ToolCall] | None = None
        visible_names: Sequence[str] | None = None
        tool_routes: Mapping[str, int] | None = None
        iteration = 0
        output_truncated = False
        if resume is not None:
            lock = self._resume_locks.setdefault(request.run_id, asyncio.Lock())
            async with lock:
                checkpoint = await self._resume_checkpoint(request, resume)
                history = list(checkpoint.messages)
                history.append(
                    Message(
                        role="tool",
                        content=resume.result.model_content,
                        name=checkpoint.pending_tool_call.name or None,
                        tool_call_id=checkpoint.pending_tool_call.id,
                    )
                )
                resume_calls = list(checkpoint.remaining_tool_calls)
                visible_names = tuple(checkpoint.visible_tool_names)
                tool_routes = dict(checkpoint.tool_routes)
                iteration = checkpoint.iteration
                output_truncated = checkpoint.output_truncated
                self._pending_checkpoints.pop(request.run_id, None)

        engine = _Engine(
            run_id=request.run_id,
            limits=request.limits,
            streaming=request.streaming,
            plugin_ids=tuple(request.plugin_ids),
            history=history,
            resume_calls=resume_calls,
            resume_visible_names=visible_names,
            resume_tool_routes=tool_routes,
            iteration=iteration,
            model=self.model,
            tool_providers=self.tool_providers,
            context_strategy=self.context_strategy,
            host=None,
            sink=_ObserverSink(self.observers),
            checkpoint_store=self.checkpoint_store,
            estimate_tokens=self.estimate_tokens,
            save_checkpoint=True,
            output_truncated=output_truncated,
        )
        result = await engine.execute()
        if result.status == RunStatus.WAITING and result.checkpoint is not None:
            self._pending_checkpoints[request.run_id] = result.checkpoint
        return result

    async def _resume_checkpoint(
        self, request: RunRequest, resume: ResumeInput
    ) -> Checkpoint:
        checkpoint = resume.checkpoint
        pending = self._pending_checkpoints.get(request.run_id)
        if (
            checkpoint is None
            and self.checkpoint_store is not None
            and not request.plugin_ids
            and pending is None
        ):
            # Without a stable component identity a stored wait state is only
            # valid for the same instances; cross-process resume must opt in.
            raise CheckpointError("cross-process resume requires explicit plugin_ids")
        if checkpoint is None and self.checkpoint_store is not None:
            checkpoint = await self.checkpoint_store.load(request.run_id)
            if (
                checkpoint is not None
                and not request.plugin_ids
                and (
                    pending is None
                    or checkpoint_to_dict(checkpoint) != checkpoint_to_dict(pending)
                )
            ):
                raise CheckpointError(
                    "loaded checkpoint is not this harness's pending wait state"
                )
        if checkpoint is None:
            raise CheckpointError("no checkpoint exists for this run")
        _validate_checkpoint(checkpoint, request, resume)
        if resume.checkpoint is not None:
            if pending is None or (checkpoint is not pending and checkpoint != pending):
                raise CheckpointError(
                    "explicit checkpoint is not this harness's pending wait state"
                )
        if self.checkpoint_store is not None:
            consume = self.checkpoint_store.consume
            params = inspect.signature(consume).parameters
            if "expected_checkpoint" in params or any(
                p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()
            ):
                consumed = await consume(  # type: ignore[call-arg]
                    request.run_id,
                    resume.tool_call_id,
                    expected_checkpoint=checkpoint,
                )
            else:
                consumed = await consume(request.run_id, resume.tool_call_id)
            if not consumed:
                raise CheckpointError(
                    "checkpoint was already consumed or no longer matches"
                )
        elif resume.checkpoint is None:
            raise CheckpointError("no checkpoint store is configured")
        return checkpoint


def _validate_checkpoint(
    checkpoint: Checkpoint, request: RunRequest, resume: ResumeInput
) -> None:
    if not isinstance(checkpoint, Checkpoint):
        raise CheckpointError("checkpoint has an invalid type")
    if checkpoint.schema_version != 1:
        raise CheckpointError(
            f"unsupported checkpoint schema version {checkpoint.schema_version}"
        )
    if checkpoint.run_id != request.run_id:
        raise CheckpointError("checkpoint belongs to a different run")
    if checkpoint.pending_tool_call.id != resume.tool_call_id:
        raise CheckpointError("resume tool call id is not the pending call")
    if tuple(checkpoint.plugin_ids) != tuple(request.plugin_ids):
        raise CheckpointError("checkpoint was created with different plugins")


def _default_estimate(messages: Sequence[Message], tools: Sequence[ToolSpec]) -> int:
    from .context import estimate_tokens

    return estimate_tokens(messages, tools)


class _ObserverSink:
    __slots__ = ("observers",)

    def __init__(self, observers: Sequence[RunObserver]) -> None:
        self.observers = tuple(observers)

    def __call__(self, event: RunEvent) -> None:
        for observer in self.observers:
            try:
                observer.on_event(event)
            except Exception:
                logger.debug("Run observer failed", exc_info=True)


__all__ = [
    "CONTEXT_OVERFLOW_MAX_RETRIES",
    "EngineHost",
    "Harness",
    "reduce_history_messages",
    "safe_arguments",
]
