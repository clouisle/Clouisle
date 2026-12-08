"""Data contracts of the Clouisle agent harness.

Everything here is plain data: slots dataclasses, enums and JSON values. The
core never imports the product ORM, Pydantic or a provider SDK, so a harness
can run in a bare Python environment with only the adapters a caller installed.

Field names and defaults mirror the product provider types so a bridge is a
value mapping, not a semantic translation:

- ``Message`` / ``ToolCall`` / ``ContentPart`` follow ``app/llm/types``,
- ``FinishReason`` / ``StopReason`` keep the provider-native values,
- ``Usage`` keeps the six counters and the "unreported means unknown" rule.
"""

from __future__ import annotations

import json
import math
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field
from enum import Enum
from typing import TYPE_CHECKING, Final, Literal, TypeAlias

if TYPE_CHECKING:  # pragma: no cover - typing only
    from .ports import ModelAdapter

JsonScalar: TypeAlias = None | bool | int | float | str
JsonValue: TypeAlias = JsonScalar | list["JsonValue"] | dict[str, "JsonValue"]

# Plain-data hooks a model adapter and a context strategy are handed. Concrete
# classes live in ``ports``; the aliases keep the value types dependency-free.
ModelAdapterRef: TypeAlias = "ModelAdapter"
TokenEstimator: TypeAlias = Callable[[Sequence["Message"], Sequence["ToolSpec"]], int]

ROLE_SYSTEM: Final = "system"
ROLE_USER: Final = "user"
ROLE_ASSISTANT: Final = "assistant"
ROLE_TOOL: Final = "tool"

MessageRole: TypeAlias = Literal["system", "user", "assistant", "tool"]
ContentType: TypeAlias = Literal["text", "image", "video", "audio", "file"]


class FinishReason(str, Enum):
    """Normalized completion reason (same values as the product types)."""

    STOP = "stop"
    LENGTH = "length"
    TOOL_CALLS = "tool_calls"
    CONTENT_FILTER = "content_filter"
    ERROR = "error"


class StopReason(str, Enum):
    """Provider-native stop detail, including non-terminal ``pause_turn``."""

    STOP = "stop"
    LENGTH = "length"
    TOOL_CALLS = "tool_calls"
    CONTENT_FILTER = "content_filter"
    PAUSE_TURN = "pause_turn"
    OTHER = "other"


class RunStatus(str, Enum):
    """Terminal or durable-pause state produced by one harness run."""

    COMPLETED = "completed"
    WAITING = "waiting"
    STOPPED = "stopped"
    DEADLINE_EXCEEDED = "deadline_exceeded"
    ITERATION_LIMIT = "iteration_limit"


class PauseKind(str, Enum):
    """Why a tool call suspended instead of returning a result."""

    QUESTION = "question"
    APPROVAL = "approval"


class ConcurrencyPolicy(str, Enum):
    """Scheduling policy a tool declares for sibling calls in one batch."""

    SHARED = "shared"
    EXCLUSIVE = "exclusive"


@dataclass(slots=True, frozen=True)
class Usage:
    """Token usage counters; ``None`` means the provider did not report it."""

    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    total_tokens: int | None = None
    cache_read_tokens: int | None = None
    cache_creation_tokens: int | None = None
    total_input_tokens: int | None = None

    def __add__(self, other: Usage) -> Usage:
        def add(left: int | None, right: int | None) -> int | None:
            if left is None and right is None:
                return None
            return (left or 0) + (right or 0)

        return Usage(
            prompt_tokens=add(self.prompt_tokens, other.prompt_tokens),
            completion_tokens=add(self.completion_tokens, other.completion_tokens),
            total_tokens=add(self.total_tokens, other.total_tokens),
            cache_read_tokens=add(self.cache_read_tokens, other.cache_read_tokens),
            cache_creation_tokens=add(
                self.cache_creation_tokens, other.cache_creation_tokens
            ),
            total_input_tokens=add(self.total_input_tokens, other.total_input_tokens),
        )

    def as_dict(self) -> dict[str, JsonValue]:
        return {
            "prompt_tokens": self.prompt_tokens,
            "completion_tokens": self.completion_tokens,
            "total_tokens": self.total_tokens,
            "cache_read_tokens": self.cache_read_tokens,
            "cache_creation_tokens": self.cache_creation_tokens,
            "total_input_tokens": self.total_input_tokens,
        }


@dataclass(slots=True, frozen=True)
class ContentPart:
    """One multimodal part of a message.

    Media payloads stay native JSON mappings (url, base64, file path, asset
    reference, mime type, filename) because the harness never dereferences
    them; the product adapter owns resolution and encoding.
    """

    type: ContentType
    text: str | None = None
    image: Mapping[str, JsonValue] | None = None
    video: Mapping[str, JsonValue] | None = None
    audio: Mapping[str, JsonValue] | None = None
    file: Mapping[str, JsonValue] | None = None


@dataclass(slots=True, frozen=True)
class ToolCall:
    """A model-requested call; ``arguments`` is the original JSON text."""

    id: str
    name: str
    arguments: str = "{}"
    # Opaque provider metadata. ``provider_id`` is the provider's own call id
    # when it differs from the protocol id; ``thought_signature`` is the
    # base64-encoded provider token that must be replayed on follow-up turns.
    provider_id: str | None = None
    thought_signature: str | None = None

    def parsed_arguments(self) -> dict[str, JsonValue]:
        try:
            value = json.loads(self.arguments or "{}")
        except (TypeError, ValueError):
            return {}
        return value if isinstance(value, dict) else {}


@dataclass(slots=True, frozen=True)
class Message:
    """One provider-view message."""

    role: MessageRole
    content: str | Sequence[ContentPart] | None = None
    reasoning_content: str | None = None
    name: str | None = None
    tool_call_id: str | None = None
    tool_calls: Sequence[ToolCall] | None = None
    # Exact ordered provider parts when a non-function part carries opaque
    # replayed state (e.g. a Gemini thought signature on a text/thought part).
    provider_parts: Sequence[Mapping[str, JsonValue]] | None = None


@dataclass(slots=True, frozen=True)
class ToolSpec:
    """A tool schema visible to the model for one request."""

    name: str
    description: str | None
    parameters: Mapping[str, JsonValue]
    strict: bool | None = None
    concurrency: ConcurrencyPolicy = ConcurrencyPolicy.EXCLUSIVE


@dataclass(slots=True, frozen=True)
class ModelRequest:
    """One model call request."""

    messages: Sequence[Message]
    tools: Sequence[ToolSpec]
    max_output_tokens: int | None = None


@dataclass(slots=True, frozen=True)
class StopDetails:
    """Rich stop metadata carried alongside ``finish_reason``."""

    reason: StopReason | None = None
    raw: str | None = None


@dataclass(slots=True, frozen=True)
class ModelChunk:
    """One streamed model delta.

    ``tool_calls`` carries the complete accumulated calls when the provider
    finishes them; ``tool_call_starts`` only announces calls whose arguments
    are still streaming and must never be dispatched.
    """

    content: str | None = None
    reasoning_content: str | None = None
    tool_call_starts: Sequence[ToolCall] | None = None
    tool_calls: Sequence[ToolCall] | None = None
    tool_call_delta: bool = False
    stream_activity: bool = False
    finish_reason: FinishReason | None = None
    stop_details: StopDetails | None = None
    usage: Usage | None = None
    provider_parts: Sequence[Mapping[str, JsonValue]] | None = None


@dataclass(slots=True, frozen=True)
class ModelReply:
    """A complete (non-streamed) model response."""

    content: str | None = None
    reasoning_content: str | None = None
    tool_calls: Sequence[ToolCall] | None = None
    finish_reason: FinishReason | None = None
    stop_details: StopDetails | None = None
    usage: Usage | None = None
    provider_parts: Sequence[Mapping[str, JsonValue]] | None = None


@dataclass(slots=True, frozen=True)
class ToolResult:
    """A tool's model-visible result plus optional display text.

    ``display_content`` is what a user-facing surface renders; when omitted the
    model content is the display content. ``is_error`` marks a failed call
    whose model content must still enter provider history.
    """

    model_content: str
    display_content: str | None = None
    is_error: bool = False


@dataclass(slots=True, frozen=True)
class ToolPause:
    """A tool call suspended for a user question or approval decision."""

    kind: PauseKind
    input: Mapping[str, JsonValue]

    def __post_init__(self) -> None:
        if not isinstance(self.input, Mapping):
            raise TypeError("ToolPause.input must be a mapping")


@dataclass(slots=True, frozen=True)
class ToolProgress:
    """Presentation progress for a long-running call."""

    progress: float
    total: float | None = None
    message: str | None = None


StopQuery: TypeAlias = Callable[[], bool | Awaitable[bool]]
ProgressReporter: TypeAlias = Callable[[ToolProgress], Awaitable[None]]


@dataclass(slots=True, frozen=True)
class ToolContext:
    """Call-scoped facts a tool may use; no user credential is included."""

    run_id: str
    call_index: int
    deadline_at: float | None = None
    stop_requested: StopQuery | None = None
    report_progress: ProgressReporter | None = None


@dataclass(slots=True, frozen=True)
class RunEvent:
    """A semantic run event, ordered by the core and read-only for observers."""

    sequence: int
    type: str
    iteration: int
    tool_call_id: str | None
    payload: Mapping[str, JsonValue]


@dataclass(slots=True, frozen=True)
class RunLimits:
    """Explicit run bounds. At least one must be positive."""

    max_iterations: int | None = None
    deadline_seconds: float | None = None
    context_limit: int | None = None
    max_output_tokens: int | None = None

    def __post_init__(self) -> None:
        for name in ("max_iterations", "context_limit", "max_output_tokens"):
            value = getattr(self, name)
            if value is not None and (
                not isinstance(value, int) or isinstance(value, bool) or value <= 0
            ):
                raise ValueError(f"{name} must be a positive integer")
        deadline = self.deadline_seconds
        if deadline is not None and (
            not isinstance(deadline, (int, float))
            or isinstance(deadline, bool)
            or not math.isfinite(deadline)
            or deadline <= 0
        ):
            raise ValueError("deadline_seconds must be a positive number")
        if self.max_iterations is None and self.deadline_seconds is None:
            raise ValueError("max_iterations or deadline_seconds must be positive")


@dataclass(slots=True, frozen=True)
class RunRequest:
    """One harness run request."""

    run_id: str
    messages: Sequence[Message]
    limits: RunLimits
    streaming: bool = True
    plugin_ids: tuple[str, ...] = ()


@dataclass(slots=True, frozen=True)
class Checkpoint:
    """Resumable wait state, independent of any product storage schema.

    ``messages`` is the protocol history at the pause, ending with the
    assistant message that carries ``pending_tool_call``. ``remaining_tool_calls``
    is the not-yet-executed suffix of the same model batch.
    """

    schema_version: int
    run_id: str
    iteration: int
    messages: Sequence[Message]
    pending_tool_call: ToolCall
    pending_pause: ToolPause
    remaining_tool_calls: Sequence[ToolCall] = ()
    visible_tool_names: Sequence[str] = ()
    plugin_ids: Sequence[str] = ()
    tool_routes: Mapping[str, int] = field(default_factory=dict)
    output_truncated: bool = False

    @property
    def pending_tool_call_id(self) -> str:
        return self.pending_tool_call.id


@dataclass(slots=True, frozen=True)
class ResumeInput:
    """A verified result for the currently pending tool call."""

    tool_call_id: str
    result: ToolResult
    checkpoint: Checkpoint | None = None


@dataclass(slots=True, frozen=True)
class RunResult:
    """Outcome of one harness run."""

    status: RunStatus
    content: str = ""
    reasoning_content: str = ""
    usage: Usage = field(default_factory=Usage)
    duration_ms: int = 0
    first_token_ms: int | None = None
    checkpoint: Checkpoint | None = None
    output_truncated: bool = False


@dataclass(slots=True, frozen=True)
class ContextRequest:
    """Input of one context preparation."""

    messages: Sequence[Message]
    tools: Sequence[ToolSpec]
    input_budget: int
    retry: int
    estimate_tokens: TokenEstimator
    model: ModelAdapterRef


@dataclass(slots=True, frozen=True)
class PreparedContext:
    """The exact model view for one request."""

    messages: Sequence[Message]
    protected_indexes: frozenset[int] = frozenset()
    compression: Mapping[str, JsonValue] | None = None
    input_budget: int | None = None


ContextFinalizer: TypeAlias = Callable[[], Awaitable[PreparedContext]]


__all__ = [
    "Checkpoint",
    "ConcurrencyPolicy",
    "ContentPart",
    "ContentType",
    "ContextFinalizer",
    "ContextRequest",
    "FinishReason",
    "JsonScalar",
    "JsonValue",
    "Message",
    "MessageRole",
    "ModelChunk",
    "ModelReply",
    "ModelRequest",
    "PauseKind",
    "PreparedContext",
    "ResumeInput",
    "RunEvent",
    "RunLimits",
    "RunRequest",
    "RunResult",
    "RunStatus",
    "StopDetails",
    "StopReason",
    "ToolCall",
    "ToolContext",
    "ToolPause",
    "ToolProgress",
    "ToolResult",
    "ToolSpec",
    "Usage",
]
