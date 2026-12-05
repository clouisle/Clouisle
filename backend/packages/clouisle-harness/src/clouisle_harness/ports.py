"""The five implementable contracts of the harness.

The core deliberately exposes no generic middleware. Each extension point is a
single narrow interface with the smallest data it needs:

- ``ModelAdapter`` — one provider call, streamed or complete.
- ``ToolProvider`` — the visible tool directory and one call's outcome.
- ``ContextStrategy`` — the model view for one request, with an optional
  summary step so the caller can emit ``compression_start`` before the
  summarization call and ``compression_end`` after its own persistence.
- ``RunObserver`` — read-only event sink. It is never a place to persist run
  state, authorize a call or block progress.
- ``CheckpointStore`` — durable wait state with atomic consumption.

Providers are fixed for one ``Harness`` instance. Tool discovery may change
between turns, so ``tools()`` is re-read per turn.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Mapping, Sequence
from typing import Protocol, runtime_checkable

from .types import (
    Checkpoint,
    ContextFinalizer,
    ContextRequest,
    JsonValue,
    ModelChunk,
    ModelReply,
    ModelRequest,
    PreparedContext,
    RunEvent,
    ToolCall,
    ToolContext,
    ToolPause,
    ToolResult,
    ToolSpec,
)

ToolOutcome = ToolResult | ToolPause


class ContextPreparation:
    """Pending context work for one model request.

    ``will_summarize`` tells the core to emit ``compression_start`` before
    calling ``finalize()``. ``finalize`` performs the (possibly model-backed)
    summary and any configured persistence, then returns the exact model view.
    """

    __slots__ = ("will_summarize", "staged", "_finalize")

    def __init__(
        self,
        will_summarize: bool,
        finalize: ContextFinalizer,
        *,
        staged: bool | None = None,
    ) -> None:
        self.will_summarize = bool(will_summarize)
        #: True when ``finalize`` performs the summary step itself, so the
        #: core emits ``compression_end`` after it. Already-finalized views
        #: (``prepared``) need no compression event.
        self.staged = self.will_summarize if staged is None else bool(staged)
        self._finalize = finalize

    async def finalize(self) -> PreparedContext:
        prepared = await self._finalize()
        if not isinstance(prepared, PreparedContext):
            raise TypeError("context finalize must return PreparedContext")
        return prepared


@runtime_checkable
class ModelAdapter(Protocol):
    """One provider integration.

    Both methods are required: ``stream`` serves streaming runs and the
    fallback that retries an empty stream, ``complete`` serves non-streaming
    runs and empty-stream fallback. An unambiguously classified input-window
    overflow must raise :class:`ContextOverflowError` before yielding a chunk;
    anything after the first chunk is a real failure.
    """

    def stream(self, request: ModelRequest) -> AsyncIterator[ModelChunk]:
        """Yield deltas for one request."""
        ...

    async def complete(self, request: ModelRequest) -> ModelReply:
        """Return one complete response."""
        ...


@runtime_checkable
class ToolProvider(Protocol):
    """A fixed source of tool schemas and executions.

    ``tools()`` returns the currently visible directory; the core rejects a
    call whose name is not in the last returned directory. ``execute`` must
    authorize the call itself; a schema never grants permission. Pause-capable
    tools should declare :attr:`ConcurrencyPolicy.EXCLUSIVE` so sibling calls are
    not dispatched alongside a durable pause.

    An optional ``async def reduce_for_retry(self) -> Sequence[str]`` lets a
    provider shed optional schemas during an input-overflow retry; it returns
    the removed names and the core re-reads ``tools()``.
    """

    async def tools(self) -> Sequence[ToolSpec]:
        """Return the visible tool directory for the next request."""
        ...

    async def execute(self, call: ToolCall, context: ToolContext) -> ToolOutcome:
        """Execute one authorized call or suspend it for the user."""
        ...


@runtime_checkable
class ContextStrategy(Protocol):
    """Builds the model view for one request."""

    async def prepare(self, request: ContextRequest) -> ContextPreparation:
        """Prepare the view and decide whether a summary is needed."""
        ...


@runtime_checkable
class RunObserver(Protocol):
    """Read-only, synchronous event consumer."""

    def on_event(self, event: RunEvent) -> None:
        """Observe one event. Raising must not change the run outcome."""
        ...


@runtime_checkable
class CheckpointStore(Protocol):
    """Durable wait state with atomic consumption.

    ``consume`` must only succeed for the current waiting record of ``run_id``
    with a matching pending call id; a successful consume must never be
    replayable. ``load`` returns ``None`` when no checkpoint exists and raises
    on invalid content.
    """

    async def save(self, checkpoint: Checkpoint) -> None:
        """Persist a new waiting checkpoint."""
        ...

    async def load(self, run_id: str) -> Checkpoint | None:
        """Read the current waiting checkpoint, if any."""
        ...

    async def consume(self, run_id: str, pending_tool_call_id: str) -> bool:
        """Atomically claim the waiting checkpoint for one resume."""
        ...


class StaticContextStrategy:
    """Default strategy: the request messages are already the model view."""

    async def prepare(self, request: ContextRequest) -> ContextPreparation:
        async def _finalize() -> PreparedContext:
            return PreparedContext(
                messages=tuple(request.messages),
                input_budget=request.input_budget,
            )

        return ContextPreparation(False, _finalize)


__all__ = [
    "CheckpointStore",
    "ContextPreparation",
    "ContextStrategy",
    "ModelAdapter",
    "RunObserver",
    "StaticContextStrategy",
    "ToolOutcome",
    "ToolProvider",
]

# Re-exported for adapter implementations that annotate JSON payloads.
JsonMapping = Mapping[str, JsonValue]
