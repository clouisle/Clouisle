"""Product adapter for the shared harness core.

This module is the only place where Clouisle's ORM, provider DTOs, SSE
encoding and tool authorization meet ``clouisle_harness``. The core owns the
state machine; here a run is assembled from product objects:

- ``ClouisleModelAdapter`` wraps ``model_manager.team_chat*`` and converts at
  the boundary, keeping idle timeouts, provider usage estimates and the
  original exception chain,
- ``ClouisleToolProvider`` keeps authorization, approval, MCP sessions,
  sandbox resets, asset refs and team boundaries on the one execution
  boundary, and owns product record encodings (persisted result envelopes,
  media payloads, readback pages, observability),
- ``ClouisleContextStrategy`` wraps ``build_context_plan`` and
  ``ContextPlan.finalize``,
- ``_ProductHost`` performs the awaitable product writes in the exact order
  the worker needs: assistant step, tool result, pause payload, history,
  dependency metrics.

``AgentLoop`` keeps the pre-extraction product surface (context, result,
``run()`` generator) so transports and tests stay unchanged.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from collections.abc import AsyncIterator, Callable, Mapping, Sequence
from dataclasses import asdict, dataclass, field
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

from app.api.v1.endpoints.chat_helpers import iter_with_idle_timeout
from app.api.v1.endpoints.chat_sse import (
    build_media_result_sse_event,
    build_tool_call_sse_event,
    build_tool_progress_sse_event,
    build_tool_result_sse_event,
)
from app.api.v1.endpoints.chat_tools import AssetViewResult, execute_tool_call
from app.llm.errors import ContextLengthError
from app.llm.tools.interaction import ToolInteractionRequest
from app.llm.types import (
    ChatResponse,
    ChatStreamChunk,
    ContentPart as AppContentPart,
    ContentType as AppContentType,
    FinishReason as AppFinishReason,
    FunctionDefinition,
    Message as AppMessage,
    MessageRole as AppMessageRole,
    StopDetails as AppStopDetails,
    ToolCall as AppToolCall,
    ToolDefinition,
    Usage as AppUsage,
)
from app.services import agent_round
from app.services.sandbox.recovery import (
    capture_workspace_resets,
    sandbox_execution_scope,
)
from app.services.tool_context import (
    RuntimeToolIdentity,
    entrypoint_is_interactive,
    tool_identity_scope,
)
from app.utils.tool_output import (
    is_known_output_tool,
    ToolExecutionResult,
    get_tool_execution_payloads,
    persistable_model_result,
)
from clouisle_harness.context import (
    CONTEXT_OVERFLOW_OMISSION_NOTICE,
    CONTEXT_OVERFLOW_OMISSION_PREFIX,
)
from clouisle_harness.engine import (
    CONTEXT_OVERFLOW_MAX_RETRIES,
    EVENT_COMPRESSION_END,
    EVENT_COMPRESSION_START,
    EVENT_CONTENT_DELTA,
    EVENT_HEARTBEAT,
    EVENT_ITERATION_CAP_REACHED,
    EVENT_OUTPUT_TRUNCATED,
    EVENT_REASONING_DELTA,
    EVENT_REASONING_END,
    EVENT_REASONING_START,
    EVENT_TOOL_CALL,
    EVENT_TOOL_CALL_PAUSE,
    EVENT_TOOL_CALL_START,
    EVENT_TOOL_PROGRESS,
    EVENT_TOOL_RESULT,
    _Engine,
    reduce_history_messages as _core_reduce_history_messages,
)
from clouisle_harness.errors import ContextOverflowError
from clouisle_harness.ports import ContextPreparation
from clouisle_harness.types import (
    Checkpoint,
    ContentPart,
    FinishReason,
    JsonValue,
    Message as CoreMessage,
    ModelChunk,
    ModelReply,
    ModelRequest,
    PreparedContext,
    RunEvent,
    RunLimits,
    RunResult,
    RunStatus,
    StopDetails,
    StopReason,
    ToolCall as CoreToolCall,
    ToolContext,
    ToolPause,
    ToolProgress,
    ToolResult,
    ToolSpec,
    Usage,
)

logger = logging.getLogger(__name__)

# Public SSE names (unchanged transport contract).
HEARTBEAT = "heartbeat"
CONTENT_DELTA = "content_delta"
REASONING_START = "reasoning_start"
REASONING_DELTA = "reasoning_delta"
REASONING_END = "reasoning_end"
TOOL_CALL = "tool_call"
TOOL_RESULT = "tool_result"
TOOL_PROGRESS = "tool_progress"
MEDIA_RESULT = "media_result"
COMPRESSION_START = "compression_start"
COMPRESSION_END = "compression_end"
OUTPUT_TRUNCATED = "output_truncated"
ITERATION_CAP_REACHED = "iteration_cap_reached"

MAX_DEPENDENCY_METRICS_PER_PASS = 64


@dataclass(slots=True)
class AgentLoopContext:
    """Everything one product run needs.

    Model metadata is resolved once by the worker exactly like before, so the
    provider view and budgeting stay identical.
    """

    agent: Any
    conversation: Any
    user: Any
    model_id: str | None
    tokenizer_model_id: str | None
    model_provider: str | None
    model_context_limit: int | None
    model_max_output_tokens: int | None
    model_used: str | None
    user_message: str = ""
    input_capabilities: Any = None
    model_config: Any = None
    tools: list[Any] | None = None
    tool_discovery: Any = None
    resume_tool_visible_names: set[str] | None = None
    active_resume_tool_visible_names: set[str] | None = None
    resume_tool_call_ids: set[str] = field(default_factory=set)
    replay_tool_call_ids: set[str] = field(default_factory=set)
    resume_tool_calls: list[Any] | None = None
    tool_display_names: dict[str, str] = field(default_factory=dict)
    tool_timeouts: dict[str, Any] = field(default_factory=dict)
    global_timeout: float = 1800.0
    idle_timeout: float = 300.0
    heartbeat_interval: float = 300.0
    deadline_seconds: float | None = None
    sandbox_session_id: str | None = None
    current_images: list[Any] | None = None
    working_history_override: list[dict[str, Any]] | None = None
    image_pool: list[Any] = field(default_factory=list)
    image_inventory: list[dict[str, str]] = field(default_factory=list)
    append_generated_images: Callable[..., Any] | None = None
    current_user_message_id: UUID | None = None
    source_message_id: UUID | None = None
    exclude_message_ids: list[UUID] | None = None
    include_current_user_message: bool = True
    history_before_message_created_at: Any = None
    round_id: UUID | None = None
    protected_round_id: UUID | str | None = None
    user_locale: str | None = None
    enforce_tool_scope: bool = False
    max_iterations: int | None = None
    iteration_offset: int = 0
    initial_output_truncated: bool = False
    tool_entrypoint: str | None = None
    tool_entrypoint_id: str | None = None
    tool_api_key_id: UUID | None = None
    pause_for_user: Callable[..., Any] | None = None
    streaming: bool = True
    build_turn: Callable[..., Any] | None = None
    count_tool_definition_tokens: Callable[..., int] | None = None
    execute_tool_call: Callable[..., Any] | None = None
    tool_concurrency: Callable[[str], str] | None = None
    team_chat_stream: Callable[..., AsyncIterator[ChatStreamChunk]] | None = None
    team_chat: Callable[..., Any] | None = None
    system_chat_stream: Callable[..., AsyncIterator[ChatStreamChunk]] | None = None
    system_chat: Callable[..., Any] | None = None
    record_stream_usage: Callable[..., Any] | None = None
    calculate_usage: Callable[..., tuple[int, int, int, int, int]] | None = None
    send_heartbeat_if_needed: Callable[..., Any] | None = None
    is_disconnected: Callable[[], Any] | None = None
    request: Any = None
    initial_last_event_time: float | None = None
    consume_inputs: Callable[[], Any] | None = None
    stop_requested: Callable[[], Any] | None = None
    input_consumed: Callable[[Any], Any] | None = None
    begin_input_round: Callable[..., Any] | None = None
    formatter: Callable[[str, dict[str, Any]], str | None] | None = None
    persist_step_per_tool: bool = False
    collect_dependency_metrics: bool = False
    observability_run_id: UUID | None = None
    step_branch_parent_id: UUID | None = None
    first_round_index: int = 1
    created_message_count: int = 2
    cap_content: Callable[[], str] | None = None


@dataclass(slots=True)
class AgentLoopResult:
    """Terminal or durable-pause view of one run (product-facing)."""

    full_content: str = ""
    full_reasoning: str = ""
    output_truncated: bool = False
    max_iterations_reached: bool = False
    deadline_exceeded: bool = False
    manually_stopped: bool = False
    waiting_for_user: bool = False
    aggregate_input_tokens: int = 0
    aggregate_output_tokens: int = 0
    aggregate_cache_read_tokens: int = 0
    aggregate_cache_creation_tokens: int = 0
    aggregate_total_input_tokens: int = 0
    duration_ms: int = 0
    first_token_ms: int | None = None
    dependency_metrics: list[dict[str, Any]] = field(default_factory=list)
    dependency_metrics_truncated: bool = False
    created_message_count: int = 2
    final_round_index: int = 1


@dataclass(slots=True)
class ContextTurn:
    """Prepared provider context plus the summary decision for one turn."""

    prepared: Any = None
    plan: Any = None
    will_summarize: bool = False
    compression: Any = None


class _IncompleteToolCall:
    """Unused placeholder kept for older imports."""

    __slots__ = ("id",)

    def __init__(self, call_id: str) -> None:
        self.id = call_id


# ---------------------------------------------------------------------------
# Boundary conversions
# ---------------------------------------------------------------------------


def _safe_arguments(arguments: str | dict | None) -> dict[str, Any]:
    if not arguments:
        return {}
    if isinstance(arguments, dict):
        return arguments
    try:
        parsed = json.loads(arguments)
    except (json.JSONDecodeError, TypeError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _tool_call_arguments(arguments: str | dict | None) -> dict[str, Any]:
    parsed = _safe_arguments(arguments)
    try:
        detached = json.loads(json.dumps(parsed))
    except (TypeError, ValueError):
        return dict(parsed)
    return detached if isinstance(detached, dict) else {}


def _is_provider_context_overflow(exc: BaseException) -> bool:
    """Whether an error is unambiguously a provider *input* context overflow."""
    if not isinstance(exc, ContextLengthError):
        return False
    details = exc.details or {}
    if details.get("retryable") is False:
        return False
    reason = str(details.get("reason") or "")
    if reason.startswith(("protected_payload", "context_summary")):
        return False
    if str(getattr(exc, "code", "") or "") != "context_length_error":
        return False
    message = str(getattr(exc, "message", "") or str(exc)).lower()
    return any(
        marker in message
        for marker in (
            "context_length_exceeded",
            "context length",
            "context window",
            "maximum context",
            "max context",
            "prompt is too long",
            "prompt too long",
            "input is too long",
            "input too long",
            "input token count",
            "reduce the length of the messages",
            "exceeds the maximum number of tokens",
        )
    )


def _content_part_to_app(part: ContentPart) -> AppContentPart:
    payload: dict[str, Any] = {"type": AppContentType(part.type)}
    if part.text is not None:
        payload["text"] = part.text
    for field_name in ("image", "video", "audio", "file"):
        value = getattr(part, field_name)
        if value is not None:
            payload[field_name] = dict(value)
    return AppContentPart.model_validate(payload)


def to_app_message(message: CoreMessage) -> AppMessage:
    content = message.content
    if isinstance(content, Sequence) and not isinstance(content, str):
        content = [_content_part_to_app(part) for part in content]
    tool_calls = None
    if message.tool_calls is not None:
        tool_calls = [_app_tool_call(call) for call in message.tool_calls]
    provider_parts = (
        [dict(part) for part in message.provider_parts]
        if message.provider_parts is not None
        else None
    )
    return AppMessage(
        role=AppMessageRole(message.role),
        content=content,
        reasoning_content=message.reasoning_content,
        name=message.name,
        tool_call_id=message.tool_call_id,
        tool_calls=tool_calls,
        provider_parts=provider_parts,
    )


def to_provider_dict(message: CoreMessage) -> dict[str, Any]:
    return to_app_message(message).model_dump(exclude_none=True)


def to_core_message(message: AppMessage) -> CoreMessage:
    content = message.content
    if isinstance(content, list):
        content = [_content_part_from_app(part) for part in content]
    tool_calls = None
    if message.tool_calls is not None:
        tool_calls = [_core_tool_call(call) for call in message.tool_calls]
    role = getattr(message.role, "value", message.role)
    provider_parts = (
        [dict(part) for part in message.provider_parts]
        if message.provider_parts is not None
        else None
    )
    return CoreMessage(
        role=role,
        content=content,
        reasoning_content=message.reasoning_content,
        name=message.name,
        tool_call_id=message.tool_call_id,
        tool_calls=tool_calls,
        provider_parts=provider_parts,
    )


def provider_message_to_core(message: Any) -> CoreMessage:
    """Convert a provider-view message, accepting model-dump stubs."""
    if isinstance(message, AppMessage):
        return to_core_message(message)
    dump = getattr(message, "model_dump", None)
    if callable(dump):
        return to_core_message(AppMessage.model_validate(dump(exclude_none=True)))
    return to_core_message(message)


def _content_part_from_app(part: AppContentPart) -> ContentPart:
    part_type = getattr(part.type, "value", part.type)
    payload: dict[str, Any] = {"type": part_type, "text": part.text}
    for field_name in ("image", "video", "audio", "file"):
        value = getattr(part, field_name)
        if value is not None:
            payload[field_name] = value.model_dump(exclude_none=True)
    return ContentPart(**payload)


def _to_core_usage(usage: AppUsage | None) -> Usage | None:
    if usage is None:
        return None

    def value(raw: int | None) -> int | None:
        return int(raw) if raw else None

    return Usage(
        prompt_tokens=value(usage.prompt_tokens),
        completion_tokens=value(usage.completion_tokens),
        total_tokens=value(usage.total_tokens),
        cache_read_tokens=value(usage.cache_read_tokens),
        cache_creation_tokens=value(usage.cache_creation_tokens),
        total_input_tokens=value(usage.total_input_tokens),
    )


def _to_app_tool(chunk_usage: Usage | None) -> AppUsage | None:
    if chunk_usage is None:
        return None
    return AppUsage(
        prompt_tokens=chunk_usage.prompt_tokens or 0,
        completion_tokens=chunk_usage.completion_tokens or 0,
        total_tokens=chunk_usage.total_tokens or 0,
        cache_read_tokens=chunk_usage.cache_read_tokens or 0,
        cache_creation_tokens=chunk_usage.cache_creation_tokens or 0,
        total_input_tokens=chunk_usage.total_input_tokens or 0,
    )


def _core_tool_call(call: AppToolCall) -> CoreToolCall:
    arguments = call.function.arguments
    if not isinstance(arguments, str):
        arguments = json.dumps(arguments or {})
    return CoreToolCall(
        id=call.id,
        name=call.function.name,
        arguments=arguments,
        **_provider_metadata(call),
    )


def _app_tool_call(call: CoreToolCall) -> AppToolCall:
    return AppToolCall.model_validate(
        {
            "id": call.id,
            "type": "function",
            "function": {"name": call.name, "arguments": call.arguments},
            **_provider_metadata(call),
        }
    )


def _provider_metadata(call: Any) -> dict[str, str]:
    """Opaque tool-call metadata, omitted when the provider did not send any."""
    metadata: dict[str, str] = {}
    if isinstance(call, Mapping):
        provider_id = call.get("provider_id")
        thought_signature = call.get("thought_signature")
    else:
        provider_id = getattr(call, "provider_id", None)
        thought_signature = getattr(call, "thought_signature", None)
    if provider_id is not None:
        metadata["provider_id"] = provider_id
    if thought_signature is not None:
        metadata["thought_signature"] = thought_signature
    return metadata


def _core_stop_details(details: AppStopDetails | None) -> StopDetails | None:
    if details is None:
        return None
    reason = details.reason
    mapped = None
    if reason is not None:
        raw = getattr(reason, "value", reason)
        try:
            mapped = StopReason(raw)
        except ValueError:
            mapped = StopReason.OTHER
    return StopDetails(reason=mapped, raw=details.raw)


def _core_finish_reason(reason: AppFinishReason | None) -> FinishReason | None:
    if reason is None:
        return None
    return FinishReason(getattr(reason, "value", reason))


def _tool_definition(tool: ToolDefinition) -> ToolDefinition:
    return tool


def app_tool_definition(spec: ToolSpec) -> ToolDefinition:
    return ToolDefinition(
        type="function",
        function=FunctionDefinition(
            name=spec.name,
            description=spec.description,
            parameters=dict(spec.parameters),
            strict=spec.strict,
        ),
    )


def _json_mapping(value: Any) -> dict[str, JsonValue]:
    """JSON-safe copy of a product diagnostic object."""
    try:
        raw = asdict(value)
    except (TypeError, ValueError):
        raw = dict(getattr(value, "__dict__", {}) or {})
        if not raw:
            raw = {
                slot: getattr(value, slot)
                for slot in getattr(type(value), "__slots__", ())
                if hasattr(value, slot)
            }
    try:
        decoded = json.loads(json.dumps(raw, ensure_ascii=False, default=str))
    except (TypeError, ValueError):
        return {}
    return decoded if isinstance(decoded, dict) else {}


# ---------------------------------------------------------------------------
# Model adapter
# ---------------------------------------------------------------------------


class ClouisleModelAdapter:
    """Wrap the product model manager without changing its semantics."""

    def __init__(self, context: AgentLoopContext) -> None:
        self.context = context

    @property
    def model_id(self) -> str | None:
        return self.context.model_id

    def _messages(self, request: ModelRequest) -> list[dict[str, Any]]:
        return [to_provider_dict(message) for message in request.messages]

    def _tools(self, request: ModelRequest) -> list[Any] | None:
        if not request.tools:
            return None
        # Keep the product object the provider declared (a schema dict or a
        # ToolDefinition); the manager accepts both and consumers rely on the
        # original shape.
        definitions = getattr(self, "provider", None)
        return [
            (
                definitions.definitions_by_name.get(spec.name)
                if definitions is not None
                else None
            )
            or app_tool_definition(spec)
            for spec in request.tools
        ]

    def stream(self, request: ModelRequest) -> AsyncIterator[ModelChunk]:
        return self._stream(request)

    async def _stream(self, request: ModelRequest) -> AsyncIterator[ModelChunk]:
        ctx = self.context
        assert ctx.agent is not None
        is_team_less = ctx.agent.team_id is None
        if is_team_less:
            if ctx.system_chat_stream is None:
                return
        elif ctx.team_chat_stream is None:
            # A run without a streaming provider produces no turn; the
            # non-stream fallback then resolves it exactly like before.
            return
        stream = None
        try:
            if is_team_less:
                assert ctx.system_chat_stream is not None
                stream = ctx.system_chat_stream(
                    messages=self._messages(request),
                    model_id=ctx.model_id,
                    tools=self._tools(request),
                )
            else:
                assert ctx.team_chat_stream is not None
                stream = ctx.team_chat_stream(
                    team_id=str(ctx.agent.team_id),
                    messages=self._messages(request),
                    model_id=ctx.model_id,
                    tools=self._tools(request),
                )
            timed = iter_with_idle_timeout(
                stream,
                timeout_seconds=ctx.idle_timeout,
                activity_predicate=None,
            )
            async for chunk in timed:
                yield self._chunk(chunk)
        except ContextLengthError as exc:
            if _is_provider_context_overflow(exc):
                raise ContextOverflowError(str(exc), retryable=True) from exc
            raise
        finally:
            close = getattr(stream, "aclose", None)
            if callable(close):
                try:
                    await close()
                except Exception:
                    logger.debug("Provider stream close failed", exc_info=True)

    @staticmethod
    def _chunk(chunk: ChatStreamChunk) -> ModelChunk:
        delta = chunk.delta
        return ModelChunk(
            content=delta.content,
            reasoning_content=delta.reasoning_content,
            tool_call_starts=(
                [_core_tool_call(call) for call in delta.tool_call_starts]
                if delta.tool_call_starts
                else None
            ),
            tool_calls=(
                [_core_tool_call(call) for call in delta.tool_calls]
                if delta.tool_calls
                else None
            ),
            tool_call_delta=delta.tool_call_delta,
            stream_activity=delta.stream_activity,
            finish_reason=_core_finish_reason(chunk.finish_reason),
            stop_details=_core_stop_details(chunk.stop_details),
            usage=_to_core_usage(chunk.usage),
            provider_parts=(
                [dict(part) for part in chunk.provider_parts]
                if chunk.provider_parts is not None
                else None
            ),
        )

    async def complete(self, request: ModelRequest) -> ModelReply:
        ctx = self.context
        assert ctx.agent is not None
        is_team_less = ctx.agent.team_id is None
        if is_team_less:
            if ctx.system_chat is None:
                return ModelReply()
        elif ctx.team_chat is None:
            return ModelReply()
        try:
            if is_team_less:
                assert ctx.system_chat is not None
                response: ChatResponse = await ctx.system_chat(
                    messages=self._messages(request),
                    model_id=ctx.model_id,
                    tools=self._tools(request),
                )
            else:
                assert ctx.team_chat is not None
                response = await ctx.team_chat(
                    team_id=str(ctx.agent.team_id),
                    messages=self._messages(request),
                    model_id=ctx.model_id,
                    tools=self._tools(request),
                )
        except ContextLengthError as exc:
            if _is_provider_context_overflow(exc):
                raise ContextOverflowError(str(exc), retryable=True) from exc
            raise
        tool_calls = getattr(response, "tool_calls", None)
        return ModelReply(
            content=getattr(response, "content", None),
            reasoning_content=getattr(response, "reasoning_content", None),
            tool_calls=(
                [_core_tool_call(call) for call in tool_calls] if tool_calls else None
            ),
            finish_reason=_core_finish_reason(getattr(response, "finish_reason", None)),
            stop_details=_core_stop_details(getattr(response, "stop_details", None)),
            usage=_to_core_usage(getattr(response, "usage", None)),
            provider_parts=(
                [
                    dict(part)
                    for part in (getattr(response, "provider_parts", None) or ())
                ]
                if getattr(response, "provider_parts", None) is not None
                else None
            ),
        )


# ---------------------------------------------------------------------------
# Product run state, provider and context strategy
# ---------------------------------------------------------------------------


class _ProductState:
    """Mutable product facts the core must not own."""

    def __init__(self, context: AgentLoopContext) -> None:
        self.context = context
        self.records: dict[str, dict[str, Any]] = {}
        self.dependency_metrics: list[dict[str, Any]] = []
        self.dependency_metrics_truncated = False
        self.visible_readback_pages: set[tuple[str, int, str]] = set()
        self.readback_stalled = False
        self.active_visible_names: set[str] | None = None
        self.result_owner: Any = None
        self.round_index = context.first_round_index
        self.current_model_entry_id: Any = None
        self.engine: Any = None

    def sync_live_result(self) -> None:
        if self.result_owner is None or self.engine is None:
            return
        usage = self.engine.usage
        self.result_owner.aggregate_input_tokens = usage.prompt_tokens or 0
        self.result_owner.aggregate_output_tokens = usage.completion_tokens or 0
        self.result_owner.aggregate_cache_read_tokens = usage.cache_read_tokens or 0
        self.result_owner.aggregate_cache_creation_tokens = (
            usage.cache_creation_tokens or 0
        )
        self.result_owner.aggregate_total_input_tokens = usage.total_input_tokens or 0
        self.result_owner.duration_ms = self.engine._elapsed_ms()
        self.result_owner.first_token_ms = (
            int((self.engine._first_token_time - self.engine._started_monotonic) * 1000)
            if self.engine._first_token_time is not None
            else None
        )
        self.result_owner.created_message_count = self.created_message_count
        self.result_owner.final_round_index = self.round_index

    @property
    def created_message_count(self) -> int:
        return self.context.created_message_count

    @created_message_count.setter
    def created_message_count(self, value: int) -> None:
        self.context.created_message_count = value

    def metrics(self) -> list[dict[str, Any]]:
        if self.result_owner is not None:
            return self.result_owner.dependency_metrics
        return self.dependency_metrics

    def mark_metrics_truncated(self) -> None:
        self.dependency_metrics_truncated = True
        if self.result_owner is not None:
            self.result_owner.dependency_metrics_truncated = True

    def next_round_index(self) -> int:
        index = self.round_index
        self.round_index += 1
        return index


class ClouisleToolProvider:
    """One authorized execution boundary, product encodings included."""

    def __init__(self, context: AgentLoopContext, state: _ProductState) -> None:
        self.context = context
        self.state = state
        self.definitions_by_name: dict[str, Any] = {}
        self._resuming = bool(context.resume_tool_calls)
        self._mcp_tool_names = {
            name
            for tool in context.tools or []
            if (
                name := (
                    tool.get("function", {}).get("name", "")
                    if isinstance(tool, dict)
                    else tool.function.name
                )
            ).startswith("mcp_")
        }

    # -- directory -----------------------------------------------------
    def declared_names(self) -> list[str]:
        return [
            name
            for tool in self.context.tools or []
            if (
                name := (
                    tool.get("function", {}).get("name", "")
                    if isinstance(tool, dict)
                    else tool.function.name
                )
            )
        ]

    async def tools(self) -> Sequence[ToolSpec]:
        return self.tools_for_iteration(None)

    def tools_for_iteration(self, iteration: int | None) -> list[ToolSpec]:
        ctx = self.context
        if self._resuming:
            if ctx.tool_discovery is not None and ctx.resume_tool_visible_names:
                ctx.tool_discovery.turn_visible_names = set(
                    ctx.resume_tool_visible_names
                )
            definitions = list(ctx.tools or [])
        elif ctx.tool_discovery is not None:
            definitions = list(ctx.tool_discovery.tools_for_turn())
        else:
            definitions = list(ctx.tools or [])

        if (
            definitions
            and not self._resuming
            and (
                self.state.readback_stalled
                or (
                    ctx.max_iterations is not None
                    and iteration is not None
                    and iteration >= ctx.max_iterations
                    and self.state.visible_readback_pages
                )
            )
        ):
            definitions = [
                tool
                for tool in definitions
                if not _definition_name(tool).startswith("read_tool_result")
            ]
            self.state.readback_stalled = False

        specs: list[ToolSpec] = []
        self.definitions_by_name = {}
        for definition in definitions:
            if isinstance(definition, str):
                self.definitions_by_name[definition] = definition
                policy = (
                    self.context.tool_concurrency(definition)
                    if self.context.tool_concurrency is not None
                    else "exclusive"
                )
                specs.append(
                    ToolSpec(
                        name=definition,
                        description=None,
                        parameters={},
                        concurrency="shared" if policy == "shared" else "exclusive",
                    )
                )
                continue
            function = (
                definition.get("function", {})
                if isinstance(definition, dict)
                else getattr(definition, "function", None)
            )
            name = (
                function.get("name")
                if isinstance(function, dict)
                else getattr(function, "name", None)
            )
            description = (
                function.get("description")
                if isinstance(function, dict)
                else getattr(function, "description", None)
            )
            parameters = (
                function.get("parameters")
                if isinstance(function, dict)
                else getattr(function, "parameters", None)
            )
            if not isinstance(name, str) or not name:
                continue
            self.definitions_by_name[name] = definition
            policy = (
                self.context.tool_concurrency(name)
                if self.context.tool_concurrency is not None
                else "exclusive"
            )
            specs.append(
                ToolSpec(
                    name=name,
                    description=description,
                    parameters=dict(parameters or {}),
                    strict=None,
                    concurrency="shared" if policy == "shared" else "exclusive",
                )
            )
        visible = {spec.name for spec in specs}
        self.state.active_visible_names = visible
        if self._resuming:
            ctx.active_resume_tool_visible_names = (
                set(ctx.resume_tool_visible_names)
                if ctx.resume_tool_visible_names is not None
                else None
            )
        else:
            ctx.active_resume_tool_visible_names = set(visible)
        return specs

    async def reduce_for_retry(self) -> Sequence[str]:
        discovery = self.context.tool_discovery
        if discovery is None:
            return []
        reducer = getattr(discovery, "reduce_for_retry", None)
        if not callable(reducer):
            return []
        try:
            removed = await reducer()
        except Exception:
            logger.warning("Optional tool schema reduction failed", exc_info=True)
            return []
        return [str(name) for name in removed or () if name]

    # -- execution -----------------------------------------------------
    def _visibility_error(self, tool_name: str) -> str | None:
        ctx = self.context
        from app.services.document_agent import (
            DOCUMENT_TOOL_NAMES,
            current_document_context,
        )

        if tool_name in DOCUMENT_TOOL_NAMES and current_document_context() is not None:
            return None

        discovery = ctx.tool_discovery
        if discovery is not None:
            handles = getattr(discovery, "handles", None)
            is_visible = getattr(discovery, "is_visible", None)
            if callable(handles) and callable(is_visible):
                if handles(tool_name):
                    return None
                catalog = getattr(discovery, "catalog", None)
                if catalog is not None and tool_name not in catalog:
                    return self._visibility_error_text(tool_name, discovery)
                if not is_visible(tool_name):
                    return self._visibility_error_text(tool_name, discovery)
                return None

        if bool(getattr(ctx, "enforce_tool_scope", False)) or ctx.tools is not None:
            if tool_name not in set(self.declared_names()):
                return self._visibility_error_text(tool_name, None)
        return None

    @staticmethod
    def _visibility_error_text(tool_name: str, discovery: Any) -> str:
        undiscovered = (
            getattr(discovery, "undiscovered_error", None)
            if discovery is not None
            else None
        )
        if callable(undiscovered):
            return str(undiscovered(tool_name))
        from app.core.i18n import t

        return json.dumps(
            {"error": t("tool_not_found", tool_name=tool_name)},
            ensure_ascii=False,
        )

    async def execute(
        self, call: CoreToolCall, context: ToolContext
    ) -> ToolResult | ToolPause:
        ctx = self.context
        tool_name = call.name
        arguments = _safe_arguments(call.arguments)
        if not tool_name:
            error = json.dumps({"error": "tool_call_truncated"}, ensure_ascii=False)
            self._store_record(
                call, arguments, error, error, display_name="", result=True
            )
            return ToolResult(model_content=error, display_content=error, is_error=True)

        replay_validated = False
        if str(call.id) in ctx.replay_tool_call_ids and ctx.tool_discovery is not None:
            visible_names = ctx.active_resume_tool_visible_names
            catalog = getattr(ctx.tool_discovery, "catalog", {})
            currently_authorized = tool_name in catalog or ctx.tool_discovery.handles(
                tool_name
            )
            legacy_core_fallback = (
                visible_names is None
                and tool_name in getattr(ctx.tool_discovery, "core_names", ())
                and tool_name in catalog
                and ctx.tool_discovery.is_visible(tool_name)
            )
            visible = currently_authorized and (
                legacy_core_fallback
                or (
                    visible_names is not None
                    and tool_name in visible_names
                    and ctx.tool_discovery.is_visible(tool_name)
                )
            )
            if not visible:
                error = ctx.tool_discovery.undiscovered_error(tool_name)
                self._store_record(call, arguments, error, error, result=True)
                return ToolResult(
                    model_content=error, display_content=error, is_error=True
                )
            replay_validated = True

        if not replay_validated:
            visibility_error = self._visibility_error(tool_name)
            if visibility_error is not None:
                self._store_record(
                    call, arguments, visibility_error, visibility_error, result=True
                )
                return ToolResult(
                    model_content=visibility_error,
                    display_content=visibility_error,
                    is_error=True,
                )

        tool_runner = ctx.execute_tool_call or execute_tool_call
        reset_notices: list[dict[str, Any]] = []
        trajectory_arguments = arguments
        trajectory_started_at: float | None = None
        trajectory_started_clock = 0.0
        if ctx.observability_run_id is not None:
            trajectory_started_at = time.time()
            trajectory_started_clock = time.monotonic()
            try:
                trajectory_arguments = json.loads(json.dumps(arguments))
            except (TypeError, ValueError):
                pass
        collect_dependency_metric = (
            ctx.collect_dependency_metrics and tool_name != "ask_user"
        )
        tool_started_at = time.time() if collect_dependency_metric else None
        tool_started_clock = time.monotonic() if collect_dependency_metric else 0.0
        metric_status = "in_progress"
        metric_error_category: str | None = None
        tool_result: Any = None
        try:
            with (
                tool_identity_scope(
                    RuntimeToolIdentity(
                        run_id=(
                            UUID(str(ctx.observability_run_id))
                            if ctx.observability_run_id
                            else None
                        ),
                        tool_call_id=str(call.id),
                        entrypoint=ctx.tool_entrypoint or "agent_run",
                        entrypoint_id=ctx.tool_entrypoint_id or str(ctx.agent.id),
                        api_key_id=ctx.tool_api_key_id,
                        interactive=entrypoint_is_interactive(ctx.tool_entrypoint),
                        progress=self._progress_sink(call, tool_name, context),
                    )
                ),
                capture_workspace_resets() as reset_notices,
                sandbox_execution_scope(
                    deadline_at=context.deadline_at, stop_requested=ctx.stop_requested
                ),
            ):
                tool_result = await tool_runner(
                    tool_name,
                    arguments,
                    agent=ctx.agent,
                    tool_timeouts=ctx.tool_timeouts,
                    user=ctx.user,
                    session_id=ctx.sandbox_session_id,
                    current_images=ctx.image_pool,
                    conversation_id=ctx.conversation.id,
                    source_message_id=ctx.source_message_id,
                    is_internal_worker=bool(
                        getattr(ctx.conversation, "is_internal_worker", False)
                    ),
                )
            if tool_name == "read_tool_result" and isinstance(tool_result, str):
                page = _safe_arguments(tool_result)
                ref, offset, content = (
                    page.get(key) for key in ("ref", "offset", "content")
                )
                if (
                    isinstance(ref, str)
                    and isinstance(offset, int)
                    and isinstance(content, str)
                ):
                    key = (ref, offset, content)
                    if not content or key in self.state.visible_readback_pages:
                        self.state.readback_stalled = True
                        tool_result = json.dumps(
                            {
                                "ref": ref,
                                "status": "no_new_content",
                                "message": "Use evidence already returned; report any missing fields rather than rereading this page.",
                            }
                        )
            if isinstance(tool_result, ToolInteractionRequest):
                if tool_result.tool_name != tool_name:
                    raise ValueError("tool interaction name mismatch")
                is_approval = (
                    tool_result.arguments.get("interaction_kind") == "tool_approval"
                )
                if is_approval:
                    for tool in ctx.tools or []:
                        function = (
                            tool.get("function", {})
                            if isinstance(tool, dict)
                            else getattr(tool, "function", None)
                        )
                        name = (
                            function.get("name")
                            if isinstance(function, dict)
                            else getattr(function, "name", None)
                        )
                        if name != tool_name:
                            continue
                        description = (
                            function.get("description")
                            if isinstance(function, dict)
                            else getattr(function, "description", None)
                        )
                        if isinstance(description, str) and description.strip():
                            tool_result = ToolInteractionRequest(
                                tool_name=tool_name,
                                arguments={
                                    **tool_result.arguments,
                                    "tool_description": description.strip(),
                                },
                            )
                        break
                metric_status = "waiting"
                call_arguments = (
                    _tool_call_arguments(call.arguments)
                    if is_approval
                    else tool_result.arguments
                )
                display_name = ctx.tool_display_names.get(tool_name, tool_name)
                self._store_record(
                    call,
                    call_arguments,
                    "",
                    "",
                    display_name=display_name,
                    interaction=tool_result,
                )
                kind = "approval" if is_approval else "question"
                return ToolPause(
                    kind="approval" if kind == "approval" else "question",
                    input=dict(tool_result.arguments),
                )

            if isinstance(tool_result, AssetViewResult):
                llm_result = tool_result.llm_result
                persist_result = json.dumps(
                    {
                        "kind": "asset.view.persisted",
                        "version": 1,
                        "display": tool_result.display_result,
                        "marker": tool_result.llm_result,
                    },
                    ensure_ascii=False,
                )
                display_result = json.dumps(
                    tool_result.display_result, ensure_ascii=False
                )
                metric_status = "completed"
                self._store_record(
                    call,
                    arguments,
                    display_result,
                    llm_result,
                    persist_result=persist_result,
                    result=True,
                    metric_status="completed",
                )
                return ToolResult(
                    model_content=llm_result, display_content=display_result
                )

            display_result, llm_result = get_tool_execution_payloads(
                tool_result, tool_name
            )
            metric_status = "completed"
            if tool_started_at is not None or ctx.observability_run_id is not None:
                try:
                    parsed_result = json.loads(display_result)
                except (TypeError, ValueError):
                    parsed_result = None
                if (
                    isinstance(parsed_result, dict)
                    and parsed_result.get("error") is not None
                ):
                    metric_status = "failed"
                    metric_error_category = "tool_error"
            if ctx.append_generated_images is not None:
                ctx.append_generated_images(
                    ctx.image_pool, ctx.image_inventory, display_result
                )
        except Exception as exc:
            metric_error_category = type(exc).__name__[:32]
            metric_status = "failed"
            logger.warning(
                "Tool %s failed in AgentLoop: %s",
                tool_name,
                str(exc) or type(exc).__name__,
                exc_info=True,
            )
            display_result = json.dumps(
                {"error": str(exc) or type(exc).__name__}, ensure_ascii=False
            )
            llm_result = display_result
        finally:
            if tool_started_at is not None:
                metrics = self.state.metrics()
                if len(metrics) >= MAX_DEPENDENCY_METRICS_PER_PASS:
                    self.state.mark_metrics_truncated()
                else:
                    finished_at = time.time()
                    metrics.append(
                        {
                            "span_id": str(uuid4()),
                            "kind": (
                                "retrieval"
                                if tool_name == "knowledge_search"
                                else "tool"
                            ),
                            "name": tool_name[:100],
                            "tool_call_id": call.id[:100],
                            "status": metric_status,
                            "started_at": _iso(tool_started_at),
                            "finished_at": _iso(finished_at),
                            "duration_ms": max(
                                0,
                                int((time.monotonic() - tool_started_clock) * 1000),
                            ),
                            "error_category": metric_error_category,
                        }
                    )
            if ctx.observability_run_id is not None and trajectory_started_at:
                try:
                    from app.services.observability_trajectory import (
                        record_tool_call,
                    )

                    finished_clock = time.monotonic()
                    await record_tool_call(
                        run_id=ctx.observability_run_id,
                        conversation_id=ctx.conversation.id,
                        parent_id=self.state.current_model_entry_id,
                        tool_call_id=call.id,
                        tool_name=tool_name,
                        arguments=trajectory_arguments,
                        status=(
                            metric_status
                            if metric_status != "in_progress"
                            else "interrupted"
                        ),
                        started_at=trajectory_started_at,
                        finished_at=trajectory_started_at
                        + (finished_clock - trajectory_started_clock),
                        duration_ms=max(
                            0,
                            int((finished_clock - trajectory_started_clock) * 1000),
                        ),
                        kind=(
                            "retrieval" if tool_name == "knowledge_search" else "tool"
                        ),
                    )
                except Exception:
                    logger.debug("Tool trajectory dropped", exc_info=True)

        if reset_notices:
            display_result = _include_workspace_reset_result(
                display_result, reset_notices
            )
            llm_result = display_result

        persist_result = persistable_model_result(
            tool_name,
            display_result,
            llm_result,
            explicit=isinstance(tool_result, ToolExecutionResult),
        )
        if ctx.observability_run_id is not None:
            from app.services.observability_payload import record_tool_payload

            await record_tool_payload(
                run_id=ctx.observability_run_id,
                tool_call_id=call.id,
                tool_name=tool_name,
                display_result=display_result,
                model_result=llm_result,
                renderer=tool_name if is_known_output_tool(tool_name) else None,
                conversation_id=ctx.conversation.id,
                error=metric_error_category if metric_status == "failed" else None,
            )

        self._store_record(
            call,
            arguments,
            display_result,
            llm_result,
            persist_result=persist_result,
            result=True,
        )
        return ToolResult(
            model_content=llm_result,
            display_content=display_result,
            is_error=metric_status == "failed",
        )

    def _store_record(
        self,
        call: CoreToolCall,
        arguments: dict[str, Any],
        display_result: str,
        llm_result: str,
        *,
        display_name: str | None = None,
        persist_result: str | None = None,
        interaction: Any = None,
        result: bool = False,
        metric_status: str | None = None,
    ) -> None:
        ctx = self.context
        self.state.records[call.id] = {
            "id": call.id,
            "name": call.name,
            "display_name": display_name
            if display_name is not None
            else ctx.tool_display_names.get(call.name, call.name),
            "arguments": arguments,
            "display_result": display_result,
            "llm_result": llm_result,
            "persist_result": persist_result,
            **_provider_metadata(call),
        }
        if interaction is not None:
            self.state.records[call.id]["interaction"] = interaction

    def _progress_sink(
        self, call: CoreToolCall, tool_name: str, context: ToolContext
    ) -> Callable[[Any], None] | None:
        reporter = context.report_progress
        if reporter is None or self.context.formatter is None:
            return None

        async def report(update: Any) -> None:
            await reporter(
                ToolProgress(
                    progress=float(getattr(update, "progress", 0.0) or 0.0),
                    total=getattr(update, "total", None),
                    message=getattr(update, "message", None),
                )
            )

        return report

    def mcp_short_name(self, name: str) -> bool:
        """MCP partial-start names the stream must not surface early."""
        if name in self._mcp_tool_names:
            return False
        return bool(name.startswith("mcp_")) or any(
            name and other.startswith(name) for other in self._mcp_tool_names
        )


def _definition_name(definition: Any) -> str:
    function = (
        definition.get("function", {})
        if isinstance(definition, dict)
        else getattr(definition, "function", None)
    )
    name = (
        function.get("name")
        if isinstance(function, dict)
        else getattr(function, "name", None)
    )
    return name if isinstance(name, str) else ""


def _iso(timestamp: float) -> str:
    from datetime import datetime, timezone

    return datetime.fromtimestamp(timestamp, timezone.utc).isoformat()


def _include_workspace_reset_result(result: str, notices: list[dict[str, Any]]) -> str:
    """Append recovery control data without discarding the tool's own output."""
    try:
        payload = json.loads(result)
    except (TypeError, ValueError):
        payload = {"result": result}
    if not isinstance(payload, dict):
        payload = {"result": payload}
    payload["workspace_reset"] = notices[-1]
    return json.dumps(payload, ensure_ascii=False)


class ClouisleContextStrategy:
    """Wrap ``build_context_plan`` / ``ContextPlan.finalize`` for the core."""

    def __init__(
        self,
        context: AgentLoopContext,
        state: _ProductState,
        provider: ClouisleToolProvider,
    ) -> None:
        self.context = context
        self.state = state
        self.provider = provider

    async def prepare(self, request) -> ContextPreparation:
        ctx = self.context
        tool_definitions = [app_tool_definition(spec) for spec in request.tools]
        tool_definition_tokens = (
            ctx.count_tool_definition_tokens(
                tool_definitions, ctx.tokenizer_model_id, ctx.model_provider
            )
            if ctx.count_tool_definition_tokens and tool_definitions
            else 0
        )
        assert ctx.build_turn is not None
        turn = await ctx.build_turn(**self._kwargs(tool_definition_tokens))
        if not hasattr(turn, "plan") or not hasattr(turn, "prepared"):
            raise TypeError("build_turn must return ContextTurn")

        async def _finalize() -> PreparedContext:
            if turn.plan is not None:
                prepared = await turn.plan.finalize()
            else:
                prepared = turn.prepared
            messages = [
                provider_message_to_core(message) for message in prepared.messages
            ]
            self._note_visible_readback_pages(messages)
            compression = getattr(prepared, "compression", None)
            budget = getattr(getattr(prepared, "token_budget", None), "input_budget", 0)
            return PreparedContext(
                messages=tuple(messages),
                protected_indexes=frozenset(
                    set(getattr(prepared, "protected_indexes", None) or ())
                ),
                compression=_json_mapping(compression) if compression else None,
                input_budget=int(budget or 0),
            )

        return ContextPreparation(
            bool(turn.will_summarize), _finalize, staged=turn.plan is not None
        )

    def _note_visible_readback_pages(self, messages: Sequence[CoreMessage]) -> None:
        self.state.visible_readback_pages.clear()
        for message in messages:
            if message.name != "read_tool_result" or not isinstance(
                message.content, str
            ):
                continue
            page = _safe_arguments(message.content)
            ref, offset, content = (
                page.get(key) for key in ("ref", "offset", "content")
            )
            if (
                isinstance(ref, str)
                and isinstance(offset, int)
                and isinstance(content, str)
            ):
                self.state.visible_readback_pages.add((ref, offset, content))

    def _kwargs(self, tool_definition_tokens: int) -> dict[str, Any]:
        ctx = self.context
        return dict(
            agent=ctx.agent,
            conversation=ctx.conversation,
            user_message=ctx.user_message,
            current_user_message_id=ctx.current_user_message_id,
            user_locale=ctx.user_locale,
            history_override=ctx.working_history_override,
            input_capabilities=ctx.input_capabilities,
            model_config=ctx.model_config,
            include_current_user_message=ctx.include_current_user_message,
            exclude_message_ids=ctx.exclude_message_ids,
            history_before_message_created_at=ctx.history_before_message_created_at,
            tool_timeouts=ctx.tool_timeouts,
            user=ctx.user,
            protected_round_id=ctx.protected_round_id,
            tool_definition_tokens=tool_definition_tokens,
            model_id=ctx.model_id,
            tokenizer_model_id=ctx.tokenizer_model_id,
            provider=ctx.model_provider,
            model_context_limit=ctx.model_context_limit,
            model_max_output_tokens=ctx.model_max_output_tokens,
            current_images=ctx.current_images,
        )


# ---------------------------------------------------------------------------
# Product host
# ---------------------------------------------------------------------------


class _ProductHost:
    """Awaitable product writes and product run facts."""

    def __init__(
        self,
        context: AgentLoopContext,
        state: _ProductState,
        provider: ClouisleToolProvider,
        adapter: ClouisleModelAdapter,
    ) -> None:
        self.context = context
        self.state = state
        self.provider = provider
        self.adapter = adapter
        # Assistant narratives that live only in ``working_history_override``
        # (pause-turn continuations) until the round switch persists them.
        self._narrative_entries: list[dict[str, Any]] = []

    # -- directory -----------------------------------------------------
    async def tools_for_turn(self, iteration: int | None = None) -> Sequence[ToolSpec]:
        return self.provider.tools_for_iteration(iteration)

    def persist_step_per_tool(self) -> bool:
        return bool(self.context.persist_step_per_tool)

    def tool_concurrency(self, name: str) -> str:
        if self.context.tool_concurrency is None:
            return "exclusive"
        return str(self.context.tool_concurrency(name) or "exclusive")

    def finish_resume_batch(self) -> None:
        """The saved suffix has executed; later turns see a fresh snapshot."""
        self.provider._resuming = False

    # -- persistence ---------------------------------------------------
    async def persist_assistant_step(
        self,
        call_ids: Sequence[str],
        *,
        iteration: int,
        content: str,
        reasoning: str,
        calls: Sequence[CoreToolCall] | None = None,
        provider_parts: Sequence[Mapping[str, Any]] | None = None,
    ) -> None:
        ctx = self.context
        calls_by_id = {call.id: call for call in (calls or ()) if call.id}
        tool_calls: list[dict[str, Any]] = []
        for call_id in call_ids:
            record = self.state.records.get(call_id)
            call = calls_by_id.get(call_id)
            if record is not None:
                if record["name"]:
                    entry = {
                        "id": record["id"],
                        "name": record["name"],
                        "display_name": record["display_name"],
                        "arguments": record["arguments"],
                        **_provider_metadata(record),
                    }
                    # The execution record is built before the core hands back
                    # the final calls, so take metadata from ``calls`` when it
                    # carries any; a stored record still wins for its own keys.
                    if call is not None:
                        entry.update(_provider_metadata(call))
                    tool_calls.append(entry)
                continue
            if call is not None and call.name:
                tool_calls.append(
                    {
                        "id": call.id,
                        "name": call.name,
                        "display_name": ctx.tool_display_names.get(
                            call.name, call.name
                        ),
                        "arguments": _safe_arguments(call.arguments),
                        **_provider_metadata(call),
                    }
                )
        if not tool_calls:
            return
        assert ctx.round_id is not None
        step_index = self.state.next_round_index()
        await agent_round.persist_assistant_step(
            conversation=ctx.conversation,
            content=content,
            reasoning_content=reasoning or None,
            tool_calls=tool_calls,
            provider_parts=(
                [dict(part) for part in provider_parts]
                if provider_parts is not None
                else None
            ),
            model_used=ctx.model_used,
            round_id=ctx.round_id,
            round_index=step_index,
            iteration_index=iteration,
            branch_parent_id=ctx.step_branch_parent_id,
        )
        self._append_history(
            role="assistant",
            content=content,
            reasoning_content=reasoning or None,
            tool_calls=tool_calls,
            provider_parts=(
                [dict(part) for part in provider_parts]
                if provider_parts is not None
                else None
            ),
            round_index=step_index,
            iteration=iteration,
        )
        self.state.created_message_count += 1

    async def persist_tool_result(
        self,
        call_id: str,
        *,
        iteration: int,
        name: str = "",
        model_content: str = "",
    ) -> None:
        ctx = self.context
        record = self.state.records.get(call_id)
        if record is None:
            # Protocol-complete results synthesized by the core (truncated or
            # skipped calls) still persist exactly like any other result.
            record = {
                "id": call_id,
                "name": name,
                "display_name": ctx.tool_display_names.get(name, name),
                "arguments": {},
                "display_result": model_content,
                "llm_result": model_content,
                "persist_result": None,
            }
        assert ctx.round_id is not None
        tool_index = self.state.next_round_index()
        await agent_round.persist_tool_result(
            conversation=ctx.conversation,
            content=record.get("persist_result") or record["display_result"],
            tool_call_id=record["id"],
            tool_name=record["name"],
            round_id=ctx.round_id,
            round_index=tool_index,
            iteration_index=iteration,
            branch_parent_id=ctx.step_branch_parent_id,
        )
        history = ctx.working_history_override
        already_in_history = bool(
            record["id"]
            and history is not None
            and any(
                entry.get("role") == "tool"
                and entry.get("tool_call_id") == record["id"]
                for entry in history
            )
        )
        if already_in_history:
            return
        self._append_history(
            role="tool",
            content=record["llm_result"],
            tool_call_id=record["id"],
            tool_name=record["name"],
            round_index=tool_index,
            iteration=iteration,
        )
        self.state.created_message_count += 1

    def _append_history(
        self,
        *,
        role: str,
        content: str,
        reasoning_content: str | None = None,
        tool_calls: list[dict[str, Any]] | None = None,
        provider_parts: list[dict[str, Any]] | None = None,
        tool_call_id: str | None = None,
        tool_name: str | None = None,
        round_index: int,
        iteration: int,
    ) -> None:
        from app.api.v1.endpoints.chat import append_round_history_entry

        ctx = self.context
        if ctx.working_history_override is None:
            ctx.working_history_override = []
        assert ctx.round_id is not None
        append_round_history_entry(
            ctx.working_history_override,
            role=role,
            content=content,
            reasoning_content=reasoning_content,
            tool_calls=tool_calls,
            provider_parts=provider_parts,
            tool_call_id=tool_call_id,
            tool_name=tool_name,
            round_id=ctx.round_id,
            round_index=round_index,
            round_role="assistant_step" if role == "assistant" else "tool_result",
            is_round_canonical=False,
            iteration_index=iteration,
        )

    async def append_assistant_history(
        self,
        *,
        content: str,
        reasoning: str,
        iteration: int,
        provider_parts: Sequence[Mapping[str, Any]] | None = None,
    ) -> None:
        if not content and not provider_parts:
            return
        self._append_history(
            role="assistant",
            content=content,
            reasoning_content=reasoning or None,
            provider_parts=(
                [dict(part) for part in provider_parts]
                if provider_parts is not None
                else None
            ),
            round_index=self.state.next_round_index(),
            iteration=iteration,
        )
        override = self.context.working_history_override
        if override:
            self._narrative_entries.append(override[-1])

    async def _persist_narrative_history(self) -> None:
        """Write assistant narratives the round still holds only in memory.

        A pause-turn response without tool calls is appended to the working
        history override, not the database. Switching rounds clears that
        override, so the narrative and its ``provider_parts`` would disappear
        from every later database-built request. Persist them as non-canonical
        steps first; steps that already have a row are never tracked here.
        """
        ctx = self.context
        override = ctx.working_history_override
        if not override or not self._narrative_entries:
            return
        # Entries dropped from the override (an already-switched round) are
        # stale bookkeeping; keep only what the current history still holds.
        pending = [
            entry
            for entry in self._narrative_entries
            if any(entry is candidate for candidate in override)
        ]
        self._narrative_entries = list(pending)
        assert ctx.round_id is not None
        for entry in pending:
            round_index = int(entry.get("round_index") or self.state.next_round_index())
            await agent_round.persist_assistant_step(
                conversation=ctx.conversation,
                content=str(entry.get("content") or ""),
                reasoning_content=entry.get("reasoning_content"),
                tool_calls=None,
                provider_parts=entry.get("provider_parts"),
                model_used=ctx.model_used,
                round_id=ctx.round_id,
                round_index=round_index,
                iteration_index=int(entry.get("iteration_index") or 0),
                branch_parent_id=ctx.step_branch_parent_id,
            )
            self.state.created_message_count += 1
            self._narrative_entries = [
                candidate
                for candidate in self._narrative_entries
                if candidate is not entry
            ]

    # -- pause ---------------------------------------------------------
    async def pause(self, checkpoint: Checkpoint) -> None:
        ctx = self.context
        if ctx.pause_for_user is None:
            raise RuntimeError("ask_user requires a durable pause callback")
        record = self.state.records.get(checkpoint.pending_tool_call.id, {})
        remaining = [_app_tool_call(call) for call in checkpoint.remaining_tool_calls]
        pause_index = self.state.next_round_index()
        # PAUSE_TURN narratives are tracked separately from persisted steps.
        # The resume payload carries the history override but not that
        # bookkeeping, so write them before parking; otherwise the first later
        # steer's round switch drops them without a database row.
        await self._persist_narrative_history()
        await ctx.pause_for_user(
            tool_call_id=checkpoint.pending_tool_call.id,
            tool_name=checkpoint.pending_tool_call.name,
            arguments=dict(checkpoint.pending_pause.input),
            round_id=ctx.round_id,
            round_index=pause_index,
            iteration_index=checkpoint.iteration,
            display_name=record.get(
                "display_name",
                ctx.tool_display_names.get(
                    checkpoint.pending_tool_call.name,
                    checkpoint.pending_tool_call.name,
                ),
            ),
            resume_tool_visible_names=(
                sorted(checkpoint.visible_tool_names)
                if checkpoint.visible_tool_names
                else None
            ),
            remaining_tool_calls=remaining,
            output_truncated=checkpoint.output_truncated,
            created_message_count=self.state.created_message_count,
        )

    # -- inputs / stop / heartbeat ------------------------------------
    async def consume_inputs(self) -> Sequence[object]:
        if self.context.consume_inputs is None:
            return []
        return await self.context.consume_inputs() or []

    async def input_consumed(self, item: object) -> None:
        if self.context.input_consumed is not None:
            await self.context.input_consumed(item)

    @property
    def begin_input_round(self) -> Callable[..., Any] | None:
        if self.context.begin_input_round is None:
            return None
        return self._begin_input_round

    async def _begin_input_round(
        self,
        items: Sequence[object],
        *,
        content: str,
        reasoning: str,
        iteration: int,
    ) -> None:
        if self.context.begin_input_round is None:
            for item in items:
                await self.input_consumed(item)
            return
        await self._persist_narrative_history()
        self.state.sync_live_result()
        await self.context.begin_input_round(
            items,
            content=content,
            reasoning=reasoning,
            round_index=self.state.round_index,
            created_message_count=self.state.created_message_count,
        )
        self.state.round_index = 1
        self.state.created_message_count = 2

    async def stop_requested(self) -> bool:
        if self.context.stop_requested is None:
            return False
        return bool(await self.context.stop_requested())

    async def is_disconnected(self) -> bool:
        if self.context.is_disconnected is None:
            return False
        return bool(await self.context.is_disconnected())

    async def send_heartbeat(
        self, last_event_time: float, interval: float, request: object
    ) -> tuple[bool, float]:
        if self.context.send_heartbeat_if_needed is None:
            return True, last_event_time
        return await self.context.send_heartbeat_if_needed(
            last_event_time, self.context.heartbeat_interval, self.context.request
        )

    def iteration_cap_content(self) -> str:
        if self.context.cap_content is None:
            return ""
        return self.context.cap_content()

    # -- observability -------------------------------------------------
    async def begin_model_trajectory(
        self,
        messages: Sequence[CoreMessage],
        tools: Sequence[ToolSpec],
        *,
        fallback: bool,
    ) -> object:
        ctx = self.context
        self.state.current_model_entry_id = None
        if ctx.observability_run_id is None:
            return None
        try:
            from app.services.observability_trajectory import (
                record_model_request,
                safe_model_options,
            )

            provider_view = [to_provider_dict(message) for message in messages]
            handle = await record_model_request(
                run_id=ctx.observability_run_id,
                conversation_id=ctx.conversation.id if ctx.conversation else None,
                model=ctx.tokenizer_model_id or ctx.model_used or ctx.model_id,
                provider=ctx.model_provider,
                model_id=ctx.model_id,
                streaming=bool(
                    ctx.streaming
                    and not fallback
                    and (
                        (
                            ctx.agent is not None
                            and ctx.agent.team_id is None
                            and ctx.system_chat_stream is not None
                        )
                        or (
                            (ctx.agent is None or ctx.agent.team_id is not None)
                            and ctx.team_chat_stream is not None
                        )
                    )
                ),
                messages=provider_view,
                tools=[app_tool_definition(spec) for spec in tools] or ctx.tools,
                options=safe_model_options(ctx.model_config),
                limits={
                    "context_limit": ctx.model_context_limit,
                    "configured_max_output_tokens": ctx.model_max_output_tokens,
                },
                fallback=fallback,
            )
        except Exception:
            logger.debug("Model request trajectory dropped", exc_info=True)
            return None
        self.state.current_model_entry_id = (
            handle.entry_id if handle is not None else None
        )
        return handle

    async def finish_model_trajectory(
        self,
        handle: object,
        *,
        status: str,
        content: str,
        reasoning: str,
        tool_calls: Sequence[CoreToolCall],
        finish_reason: str | None,
        usage: Usage | None,
        error: str | None,
        first_token_ms: int | None = None,
    ) -> None:
        if handle is None:
            return
        try:
            from app.services.observability_trajectory import finish_model_call

            token_usage: dict[str, int] | None = None
            if usage is not None:
                prompt = int(usage.prompt_tokens or 0)
                completion = int(usage.completion_tokens or 0)
                total = int(usage.total_tokens or 0) or (prompt + completion)
                token_usage = {
                    "prompt": prompt,
                    "completion": completion,
                    "total": total,
                }
                for key, attribute in (
                    ("cache_read", "cache_read_tokens"),
                    ("cache_creation", "cache_creation_tokens"),
                    ("total_input", "total_input_tokens"),
                ):
                    value = int(getattr(usage, attribute, 0) or 0)
                    if value:
                        token_usage[key] = value
            await finish_model_call(
                handle,
                status=status,
                content=content,
                reasoning=reasoning,
                tool_calls=[_app_tool_call(call) for call in tool_calls],
                finish_reason=finish_reason,
                token_usage=token_usage,
                error=error,
                first_token_ms=first_token_ms,
            )
        except Exception:
            logger.debug("Model response trajectory dropped", exc_info=True)

    def calculate_usage(
        self,
        *,
        tools: Sequence[ToolSpec],
        messages: Sequence[CoreMessage],
        content: str,
        reasoning: str,
        tool_calls: Sequence[CoreToolCall],
        usage: Usage | None,
    ) -> tuple[int, int, int, int, int]:
        ctx = self.context
        if ctx.calculate_usage is None:
            return (
                usage.prompt_tokens or 0 if usage else 0,
                usage.completion_tokens or 0 if usage else 0,
                usage.cache_read_tokens or 0 if usage else 0,
                usage.cache_creation_tokens or 0 if usage else 0,
                usage.total_input_tokens or 0 if usage else 0,
            )
        return ctx.calculate_usage(
            tools=[app_tool_definition(spec) for spec in tools],
            messages=[to_provider_dict(message) for message in messages],
            content=content,
            reasoning_content=reasoning,
            tool_calls=[_app_tool_call(call) for call in tool_calls],
            usage=_to_app_tool(usage),
            model_id=ctx.tokenizer_model_id,
            provider=ctx.model_provider,
        )

    async def record_stream_usage(self, input_tokens: int, output_tokens: int) -> None:
        ctx = self.context
        if (
            ctx.record_stream_usage is None
            or ctx.agent is None
            or ctx.agent.team_id is None
        ):
            return
        await ctx.record_stream_usage(
            team_id=str(ctx.agent.team_id),
            model_id=ctx.model_id,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
        )

    @property
    def next_round_index(self) -> int:
        return self.state.round_index


# ---------------------------------------------------------------------------
# AgentLoop facade
# ---------------------------------------------------------------------------


class AgentLoop:
    """One run of the product agent loop on the shared core."""

    def __init__(self, context: AgentLoopContext) -> None:
        self.context = context
        self.result = AgentLoopResult(
            created_message_count=context.created_message_count,
            final_round_index=context.first_round_index,
        )
        self._state = _ProductState(context)
        self._state.result_owner = self.result
        self._emitted: list[str] = []
        self._provider = ClouisleToolProvider(context, self._state)
        self._adapter = ClouisleModelAdapter(context)
        self._adapter.provider = self._provider
        self._strategy = ClouisleContextStrategy(context, self._state, self._provider)
        self._host = _ProductHost(context, self._state, self._provider, self._adapter)

    def _sink(self, event: RunEvent) -> None:
        formatter = self.context.formatter
        if formatter is None:
            return
        if event.type == EVENT_TOOL_RESULT:
            payload = dict(event.payload)
            name = str(payload.get("name") or "")
            display_result = str(payload.get("display_result") or "")
            # The result event and its media payload stay adjacent: a client
            # renders the tool result before the media it produced.
            self._format(
                formatter,
                TOOL_RESULT,
                {
                    "sse": build_tool_result_sse_event(
                        tool_call_id=str(payload.get("id") or ""),
                        tool_name=name,
                        tool_display_name=self.context.tool_display_names.get(
                            name, name
                        ),
                        display_result=display_result,
                    )
                },
            )
            media = build_media_result_sse_event(display_result)
            if media:
                self._format(formatter, MEDIA_RESULT, {"sse": media})
            return
        mapped = self._map_event(event)
        if mapped is None:
            return
        self._format(formatter, mapped[0], mapped[1])

    def _format(
        self,
        formatter: Callable[[str, dict[str, Any]], str | None],
        name: str,
        payload: dict[str, Any],
    ) -> None:
        output = formatter(name, payload)
        if output:
            self._emitted.append(output)

    async def _finish_model_trajectory(
        self,
        handle: Any,
        *,
        status: str,
        content: str,
        reasoning: str,
        tool_calls: list[Any],
        finish_reason: str | None,
        usage: Any,
        error: str | None = None,
        first_token_ms: int | None = None,
    ) -> None:
        await self._host.finish_model_trajectory(
            handle,
            status=status,
            content=content,
            reasoning=reasoning,
            tool_calls=[self._core_call(call) for call in tool_calls],
            finish_reason=finish_reason,
            usage=usage,
            error=error,
            first_token_ms=first_token_ms,
        )

    async def _finalize_active_model(self, status: str, error: str | None) -> None:
        finalizer = getattr(self, "_active_model_finalizer", None)
        if finalizer is None:
            return
        self._active_model_finalizer = None
        try:
            await finalizer(status, error)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.debug("Model trajectory finalization dropped", exc_info=True)

    PAUSE_TURN_LIMIT = 8

    def _context_kwargs(self, tool_definition_tokens: int) -> dict[str, Any]:
        return self._strategy._kwargs(tool_definition_tokens)

    def _partition_tool_batch(self, calls: Sequence[Any]) -> list[list[Any]]:
        groups: list[list[Any]] = []
        current: list[Any] = []
        current_shared = False
        for call in calls:
            name = getattr(getattr(call, "function", None), "name", None) or ""
            policy = (
                self.context.tool_concurrency(name)
                if self.context.tool_concurrency is not None
                else "exclusive"
            )
            shared = policy == "shared"
            if current and shared != current_shared:
                groups.append(current)
                current = []
            if not current:
                current_shared = shared
            current.append(call)
        if current:
            groups.append(current)
        return groups

    def _skipped_tool(
        self, tc: Any, *, reason: str
    ) -> tuple[str, str, str | None, dict[str, Any]]:
        name = getattr(getattr(tc, "function", None), "name", None) or ""
        arguments = _safe_arguments(
            getattr(getattr(tc, "function", None), "arguments", None)
        )
        display_name = self.context.tool_display_names.get(name, name)
        error_result = json.dumps({"error": reason}, ensure_ascii=False)
        result_sse = (
            build_tool_result_sse_event(
                tool_call_id=tc.id,
                tool_name=name,
                tool_display_name=display_name,
                display_result=error_result,
            )
            if name
            else ""
        )
        return (
            self._build_tool_call_sse(tc),
            result_sse,
            None,
            {
                "id": tc.id,
                "name": name,
                "arguments": arguments,
                "display_result": error_result,
                "llm_result": error_result,
                "display_name": display_name,
                **_provider_metadata(tc),
            },
        )

    async def _persist_tool_record(
        self,
        record: dict[str, Any],
        *,
        iteration: int,
        content: str,
        reasoning: str,
    ) -> None:
        """Persist one protocol pair in stable round order (diagnostics seam)."""
        self._state.records[record["id"]] = dict(record)
        if record.get("name"):
            await self._host.persist_assistant_step(
                [record["id"]],
                iteration=iteration,
                content=content,
                reasoning=reasoning,
            )
        await self._host.persist_tool_result(
            record["id"],
            iteration=iteration,
            name=record.get("name", ""),
            model_content=record.get("llm_result")
            or record.get("display_result")
            or "",
        )

    def _build_tool_call_sse(self, tc: Any) -> str:
        function = getattr(tc, "function", None)
        tool_name = getattr(function, "name", None) or ""
        if not tool_name:
            return ""
        return build_tool_call_sse_event(
            tool_call_id=tc.id,
            tool_name=tool_name,
            tool_display_name=self.context.tool_display_names.get(tool_name, tool_name),
            arguments=_safe_arguments(getattr(function, "arguments", None)),
        )

    async def _execute_one_tool(
        self, *, tc: Any, image_pool: list[Any], image_inventory: list[Any]
    ) -> tuple[str, str, str | None, dict[str, Any]]:
        """Execute one call outside a round (kept for product diagnostics)."""
        engine = _Engine(
            run_id=str(self.context.observability_run_id or uuid4()),
            limits=RunLimits(
                max_iterations=self.context.max_iterations or 1,
                deadline_seconds=self.context.deadline_seconds,
            ),
            streaming=False,
            plugin_ids=(),
            history=[],
            resume_calls=None,
            resume_visible_names=None,
            iteration=0,
            model=self._adapter,
            tool_providers=(self._provider,),
            context_strategy=self._strategy,
            host=self._host,  # type: ignore[arg-type]
            sink=self._sink,
            checkpoint_store=None,
            estimate_tokens=self._estimate_tokens,
            save_checkpoint=False,
            last_event_time=self.context.initial_last_event_time,
        )
        await engine._collect_tools(1)
        core_call = self._core_call(tc)
        previous_pool = self.context.image_pool
        previous_inventory = self.context.image_inventory
        self.context.image_pool = image_pool
        self.context.image_inventory = image_inventory
        try:
            await engine._execute_one(core_call, iteration=1)
        finally:
            self.context.image_pool = previous_pool
            self.context.image_inventory = previous_inventory
        product = self._state.records.get(core_call.id, {})
        display_result = str(product.get("display_result") or "")
        result_sse = build_tool_result_sse_event(
            tool_call_id=core_call.id,
            tool_name=core_call.name,
            tool_display_name=self.context.tool_display_names.get(
                core_call.name, core_call.name
            ),
            display_result=display_result,
        )
        return (
            self._build_tool_call_sse(tc),
            result_sse,
            build_media_result_sse_event(display_result),
            product,
        )

    def _map_event(self, event: RunEvent) -> tuple[str, dict[str, Any]] | None:
        ctx = self.context
        payload = dict(event.payload)
        if event.type == EVENT_CONTENT_DELTA:
            return (CONTENT_DELTA, {"delta": payload.get("delta")})
        if event.type == EVENT_REASONING_START:
            return (REASONING_START, {})
        if event.type == EVENT_REASONING_DELTA:
            return (REASONING_DELTA, {"delta": payload.get("delta")})
        if event.type == EVENT_REASONING_END:
            return (REASONING_END, {})
        if event.type == EVENT_HEARTBEAT:
            return (HEARTBEAT, {})
        if event.type == EVENT_OUTPUT_TRUNCATED:
            return (OUTPUT_TRUNCATED, {})
        if event.type == EVENT_ITERATION_CAP_REACHED:
            return (ITERATION_CAP_REACHED, {"content": payload.get("content", "")})
        if event.type == EVENT_COMPRESSION_START:
            return (
                COMPRESSION_START,
                {
                    "stage": payload.get("stage", "macro"),
                    "trigger": payload.get("trigger", "context_limit"),
                },
            )
        if event.type == EVENT_COMPRESSION_END:
            compression = payload.get("compression") or {}
            if isinstance(compression, dict):
                compression = SimpleNamespace(**compression)
            return (
                COMPRESSION_END,
                {
                    "compression": compression,
                    "trigger": payload.get("trigger", "context_limit"),
                },
            )
        if event.type == EVENT_TOOL_PROGRESS:
            sse = build_tool_progress_sse_event(
                tool_call_id=str(payload.get("id") or ""),
                tool_name=str(payload.get("name") or ""),
                progress=float(payload.get("progress") or 0.0),
                total=payload.get("total"),
                message=payload.get("message"),
            )
            return (TOOL_PROGRESS, {"sse": sse})
        if event.type in (EVENT_TOOL_CALL_START, EVENT_TOOL_CALL):
            name = str(payload.get("name") or "")
            if not name:
                return None
            if event.type == EVENT_TOOL_CALL_START and self._provider.mcp_short_name(
                name
            ):
                return None
            if name == "ask_user":
                # The interaction event is emitted once, at the pause.
                return None
            sse = build_tool_call_sse_event(
                tool_call_id=str(payload.get("id") or ""),
                tool_name=name,
                tool_display_name=ctx.tool_display_names.get(name, name),
                arguments=_safe_arguments(payload.get("arguments")),
            )
            return (TOOL_CALL, {"sse": sse})
        if event.type == EVENT_TOOL_CALL_PAUSE:
            name = str(payload.get("name") or "")
            if not name:
                return None
            sse = build_tool_call_sse_event(
                tool_call_id=str(payload.get("id") or ""),
                tool_name=name,
                tool_display_name=ctx.tool_display_names.get(name, name),
                arguments=_safe_arguments(payload.get("arguments")),
            )
            return (TOOL_CALL, {"sse": sse})
        return None

    async def run(self) -> AsyncIterator[str | None]:
        """Drive the core, then replay the formatted outputs.

        Product transports consume the ordered formatter queue synchronously
        (``_RunFormatter``), so this generator is a legacy surface: it yields
        the same formatted strings after the run, keeping callers unchanged.
        """
        ctx = self.context
        if ctx.max_iterations is None and ctx.deadline_seconds is None:
            raise ValueError(
                "AgentLoopContext must specify at least one bound: "
                "max_iterations or deadline_seconds"
            )
        limits = RunLimits(
            max_iterations=ctx.max_iterations,
            deadline_seconds=ctx.deadline_seconds,
            context_limit=ctx.model_context_limit,
            max_output_tokens=ctx.model_max_output_tokens,
        )
        resume_calls = (
            [self._core_call(call) for call in ctx.resume_tool_calls]
            if ctx.resume_tool_calls
            else None
        )
        if resume_calls:
            ctx.replay_tool_call_ids = set(ctx.resume_tool_call_ids)
        ctx.resume_tool_calls = None
        engine = _Engine(
            run_id=str(ctx.observability_run_id or uuid4()),
            limits=limits,
            streaming=ctx.streaming,
            plugin_ids=(),
            history=[],
            resume_calls=resume_calls,
            resume_visible_names=(
                sorted(ctx.resume_tool_visible_names)
                if ctx.resume_tool_visible_names is not None
                else None
            ),
            iteration=int(ctx.iteration_offset or 0),
            model=self._adapter,
            tool_providers=(self._provider,),
            context_strategy=self._strategy,
            host=self._host,  # type: ignore[arg-type]
            sink=self._sink,
            checkpoint_store=None,
            estimate_tokens=self._estimate_tokens,
            save_checkpoint=False,
            last_event_time=self.context.initial_last_event_time,
            output_truncated=ctx.initial_output_truncated,
        )
        core: RunResult | None = None
        self._state.engine = engine
        try:
            try:
                core = await engine.execute()
            except ContextOverflowError as exc:
                # The classification is internal; callers keep the provider's
                # original exception (with its effect) when recovery gives up.
                if exc.__cause__ is not None:
                    raise exc.__cause__
                raise
        finally:
            self._state.engine = None
            self._apply_result(core if core is not None else engine.partial_result())
        for output in self._emitted:
            yield output

    def _apply_result(self, core: RunResult) -> None:
        # Mutate in place: tests and diagnostics may hold the result object, and
        # a replaced list would drop metrics collected through that reference.
        self.result.full_content = core.content
        self.result.full_reasoning = core.reasoning_content
        self.result.output_truncated = getattr(core, "output_truncated", False)
        self.result.max_iterations_reached = core.status == RunStatus.ITERATION_LIMIT
        self.result.deadline_exceeded = core.status == RunStatus.DEADLINE_EXCEEDED
        self.result.manually_stopped = core.status == RunStatus.STOPPED
        self.result.waiting_for_user = core.status == RunStatus.WAITING
        self.result.aggregate_input_tokens = core.usage.prompt_tokens or 0
        self.result.aggregate_output_tokens = core.usage.completion_tokens or 0
        self.result.aggregate_cache_read_tokens = core.usage.cache_read_tokens or 0
        self.result.aggregate_cache_creation_tokens = (
            core.usage.cache_creation_tokens or 0
        )
        self.result.aggregate_total_input_tokens = core.usage.total_input_tokens or 0
        self.result.duration_ms = core.duration_ms
        self.result.first_token_ms = core.first_token_ms
        self.result.dependency_metrics_truncated = (
            self._state.dependency_metrics_truncated
        )
        self.result.created_message_count = self._state.created_message_count
        self.result.final_round_index = self._state.round_index

    def _estimate_tokens(
        self, messages: Sequence[CoreMessage], tools: Sequence[ToolSpec]
    ) -> int:
        from app.llm.token_counter import count_message_tokens

        ctx = self.context
        provider_messages = [to_provider_dict(message) for message in messages]
        try:
            total = count_message_tokens(
                provider_messages,
                model_id=ctx.tokenizer_model_id,
                provider=ctx.model_provider,
                include_tool_calls=True,
            )
        except Exception:
            total = (
                sum(
                    len(str(message.get("content") or ""))
                    for message in provider_messages
                )
                // 4
            )
        if tools and ctx.count_tool_definition_tokens is not None:
            try:
                total += int(
                    ctx.count_tool_definition_tokens(
                        [app_tool_definition(spec) for spec in tools],
                        ctx.tokenizer_model_id,
                        ctx.model_provider,
                    )
                    or 0
                )
            except Exception:
                logger.debug("Tool schema token estimation failed", exc_info=True)
        return total

    @staticmethod
    def _core_call(call: Any) -> CoreToolCall:
        function = getattr(call, "function", None)
        if function is not None:
            arguments = function.arguments
            if not isinstance(arguments, str):
                arguments = json.dumps(arguments or {})
            return CoreToolCall(
                id=str(call.id),
                name=function.name or "",
                arguments=arguments,
                **_provider_metadata(call),
            )
        return CoreToolCall(
            id=str(getattr(call, "id", "")),
            name=str(getattr(call, "name", "")),
            arguments=str(getattr(call, "arguments", "{}")),
            **_provider_metadata(call),
        )


def _dict_reduce_history_messages(
    messages: Sequence[dict[str, Any]],
    *,
    drop_all: bool,
    protected_indexes: set[int] | None = None,
    notice_index: int | None = None,
) -> tuple[list[dict[str, Any]], int, set[int], int | None]:
    """Dict-level view of the core reduction (provider history is dicts)."""
    core = [to_core_message(AppMessage.model_validate(message)) for message in messages]
    reduced, dropped, protected, notice = _core_reduce_history_messages(
        core,
        drop_all=drop_all,
        protected_indexes=protected_indexes,
        notice_index=notice_index,
    )
    return (
        [to_provider_dict(message) for message in reduced],
        dropped,
        protected,
        notice,
    )


# Backwards-compatible helper names for the product tests.
_reduce_history_messages = _dict_reduce_history_messages


__all__ = [
    "AgentLoop",
    "AgentLoopContext",
    "AgentLoopResult",
    "AssetViewResult",
    "CONTEXT_OVERFLOW_MAX_RETRIES",
    "CONTEXT_OVERFLOW_OMISSION_NOTICE",
    "CONTEXT_OVERFLOW_OMISSION_PREFIX",
    "COMPRESSION_END",
    "COMPRESSION_START",
    "ContextTurn",
    "ITERATION_CAP_REACHED",
    "MAX_DEPENDENCY_METRICS_PER_PASS",
    "MEDIA_RESULT",
    "OUTPUT_TRUNCATED",
    "REASONING_DELTA",
    "REASONING_END",
    "REASONING_START",
    "TOOL_CALL",
    "TOOL_PROGRESS",
    "TOOL_RESULT",
    "_is_provider_context_overflow",
    "_reduce_history_messages",
    "_safe_arguments",
]
