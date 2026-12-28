"""Official OpenAI Chat Completions adapter.

No LangChain and no optional client at import time: the SDK is imported when
the adapter is built, so the core and CLI stay dependency-free without the
``openai`` extra. Streaming keeps the provider's tool-call indices, announces
calls whose arguments are still incomplete as ``tool_call_starts`` (never
dispatched), and pairs the completed calls with their provider ids. The final
usage block is preserved; an absent usage stays absent instead of becoming
zero. Only an explicit input-window rejection is mapped to
``ContextOverflowError``; automatic SDK retries are disabled so a timeout is
not silently replayed.

The first version supports text and function tools on the default OpenAI API.
A request with media content fails before the provider call. The product path
does not use this adapter and keeps its multimodal behaviour.
"""

from __future__ import annotations

import inspect
import logging
from collections.abc import AsyncIterator, Sequence
from typing import Any

from ..errors import ConfigurationError, ContextOverflowError, HarnessError
from ..ports import ModelAdapter
from ..types import (
    ContentPart,
    FinishReason,
    Message,
    ModelChunk,
    ModelReply,
    ModelRequest,
    StopDetails,
    StopReason,
    ToolCall,
    Usage,
)

logger = logging.getLogger(__name__)

MISSING_EXTRA = "Install clouisle-harness[openai] to use the openai model adapter"
DEFAULT_TIMEOUT_SECONDS = 120.0
REASONING_EFFORTS = frozenset(
    {"none", "minimal", "low", "medium", "high", "xhigh", "max"}
)

_OVERFLOW_MARKERS = (
    "context_length_exceeded",
    "context length",
    "context window",
    "maximum context length",
    "maximum context",
    "prompt is too long",
    "input is too long",
    "reduce the length of the messages",
    "exceeds the maximum number of tokens",
)

_FINISH_REASONS = {
    "stop": FinishReason.STOP,
    "length": FinishReason.LENGTH,
    "tool_calls": FinishReason.TOOL_CALLS,
    "function_call": FinishReason.TOOL_CALLS,
    "content_filter": FinishReason.CONTENT_FILTER,
}


def _is_overflow(exc: BaseException) -> bool:
    status = getattr(exc, "status_code", None) or getattr(exc, "status", None)
    if status not in (400, 413):
        return False
    message = str(exc).lower()
    return any(marker in message for marker in _OVERFLOW_MARKERS)


class _ToolCallAccumulator:
    """Position-based tool-call accumulation for Chat Completions deltas."""

    def __init__(self) -> None:
        self._calls: dict[int, dict[str, str]] = {}
        self._announced: dict[int, str] = {}

    def accumulate(self, delta_calls: Sequence[Any]) -> list[ToolCall]:
        started: list[ToolCall] = []
        for entry in delta_calls:
            index = int(getattr(entry, "index", 0) or 0)
            state = self._calls.setdefault(
                index, {"id": "", "name": "", "arguments": ""}
            )
            call_id = getattr(entry, "id", None)
            if call_id:
                state["id"] = str(call_id)
            function = getattr(entry, "function", None)
            if function is not None:
                name = getattr(function, "name", None)
                if name:
                    state["name"] += str(name)
                arguments = getattr(function, "arguments", None)
                if arguments:
                    state["arguments"] += str(arguments)
        for index, state in self._calls.items():
            if not state["id"] or not state["name"]:
                continue
            if self._announced.get(index) == state["name"]:
                continue
            self._announced[index] = state["name"]
            started.append(ToolCall(id=state["id"], name=state["name"], arguments="{}"))
        return started

    def finalize(self) -> list[ToolCall]:
        result: list[ToolCall] = []
        for state in self._calls.values():
            if not state["name"]:
                continue
            result.append(
                ToolCall(
                    id=state["id"] or _synthetic_id(len(result)),
                    name=state["name"],
                    arguments=state["arguments"] or "{}",
                )
            )
        return result

    def has_calls(self) -> bool:
        return bool(self._calls)


def _synthetic_id(index: int) -> str:
    return f"call_local_{index}"


def _stop_details(raw_reason: object) -> StopDetails | None:
    if not raw_reason:
        return None
    raw = str(raw_reason)
    if raw == "function_call":
        return StopDetails(reason=StopReason.TOOL_CALLS, raw=raw)
    try:
        return StopDetails(reason=StopReason(raw), raw=raw)
    except ValueError:
        return StopDetails(reason=StopReason.OTHER, raw=raw)


def _content_payload(message: Message) -> list[dict[str, Any]]:
    if message.content is None:
        return []
    if isinstance(message.content, str):
        return [{"type": "text", "text": message.content}]
    parts: list[dict[str, Any]] = []
    for part in message.content:
        _reject_media(part)
        if part.text:
            parts.append({"type": "text", "text": part.text})
    return parts


def _text_content(message: Message, parts: Sequence[dict[str, Any]]) -> str:
    if isinstance(message.content, str):
        return message.content
    return "".join(str(part.get("text") or "") for part in parts)


def _reject_media(part: ContentPart) -> None:
    if part.type != "text" and any(
        getattr(part, field) is not None
        for field in ("image", "video", "audio", "file")
    ):
        raise ConfigurationError(
            "the official OpenAI adapter supports text and function tools only; "
            "use a custom ModelAdapter for media requests"
        )


def _to_openai_messages(messages: Sequence[Message]) -> list[dict[str, Any]]:
    payload: list[dict[str, Any]] = []
    for message in messages:
        parts = _content_payload(message)
        if message.role == "tool":
            payload.append(
                {
                    "role": "tool",
                    "tool_call_id": message.tool_call_id or "",
                    "content": _text_content(message, parts),
                }
            )
            continue
        entry: dict[str, Any] = {"role": message.role}
        if message.tool_calls:
            entry["tool_calls"] = [
                {
                    "id": call.id,
                    "type": "function",
                    "function": {"name": call.name, "arguments": call.arguments},
                }
                for call in message.tool_calls
            ]
            entry["content"] = _text_content(message, parts) or None
        else:
            entry["content"] = parts
        if message.name and message.role in ("system", "user"):
            entry["name"] = message.name
        payload.append(entry)
    return payload


def _to_openai_tools(request: ModelRequest) -> list[dict[str, Any]] | None:
    if not request.tools:
        return None
    return [
        {
            "type": "function",
            "function": {
                "name": spec.name,
                "description": spec.description,
                "parameters": dict(spec.parameters),
                **({"strict": spec.strict} if spec.strict is not None else {}),
            },
        }
        for spec in request.tools
    ]


def _usage_from(raw: Any) -> Usage | None:
    if raw is None:
        return None
    prompt = getattr(raw, "prompt_tokens", None)
    completion = getattr(raw, "completion_tokens", None)
    total = getattr(raw, "total_tokens", None)
    cached = None
    details = getattr(raw, "prompt_tokens_details", None)
    if details is not None:
        cached = getattr(details, "cached_tokens", None)
    if prompt == 0 and completion == 0:
        # The SDK pads absent counters with zero; keep "unreported" unknown.
        return None
    return Usage(
        prompt_tokens=prompt,
        completion_tokens=completion,
        total_tokens=total,
        cache_read_tokens=cached,
        total_input_tokens=prompt,
    )


class OpenAIModelAdapter(ModelAdapter):
    """Chat Completions adapter for the default OpenAI API."""

    def __init__(
        self,
        *,
        model: str,
        api_key: str | None = None,
        base_url: str | None = None,
        timeout: float | None = None,
        reasoning_effort: str | None = None,
    ) -> None:
        if reasoning_effort is not None and reasoning_effort not in REASONING_EFFORTS:
            raise ConfigurationError("invalid OpenAI Chat Completions reasoning effort")
        try:
            import openai
        except ImportError as exc:  # pragma: no cover - exercised by bare install
            raise ConfigurationError(MISSING_EXTRA) from exc
        self._openai = openai
        self.model = model
        self.reasoning_effort = reasoning_effort
        resolved_timeout = DEFAULT_TIMEOUT_SECONDS if timeout is None else timeout
        # ``max_retries=0`` keeps a timeout or a failure visible to the caller
        # instead of being retried behind its back.
        try:
            self.client = openai.AsyncOpenAI(
                api_key=api_key,
                base_url=base_url,
                timeout=resolved_timeout,
                max_retries=0,
            )
        except Exception as exc:
            # Missing credentials are a configuration problem, not a model
            # failure; never echo a credential value in the message.
            raise ConfigurationError(
                f"cannot create the OpenAI client ({type(exc).__name__}); "
                "set OPENAI_API_KEY or pass api_key"
            ) from exc

    def _request_kwargs(self, request: ModelRequest, *, stream: bool) -> dict[str, Any]:
        kwargs: dict[str, Any] = {
            "model": self.model,
            "messages": _to_openai_messages(request.messages),
        }
        tools = _to_openai_tools(request)
        if tools:
            kwargs["tools"] = tools
        if request.max_output_tokens is not None:
            kwargs["max_completion_tokens"] = request.max_output_tokens
        if self.reasoning_effort is not None:
            kwargs["reasoning_effort"] = self.reasoning_effort
        if stream:
            kwargs["stream"] = True
            kwargs["stream_options"] = {"include_usage": True}
        return kwargs

    def stream(self, request: ModelRequest) -> AsyncIterator[ModelChunk]:
        return self._stream(request)

    async def _stream(self, request: ModelRequest) -> AsyncIterator[ModelChunk]:
        accumulator = _ToolCallAccumulator()
        finish: FinishReason | None = None
        raw_finish: str | None = None
        usage: Usage | None = None
        try:
            stream = await self.client.chat.completions.create(
                **self._request_kwargs(request, stream=True)
            )
        except Exception as exc:
            if _is_overflow(exc):
                raise ContextOverflowError(str(exc), retryable=True) from exc
            raise
        try:
            saw_chunk = False
            async for chunk in stream:
                saw_chunk = True
                choices = getattr(chunk, "choices", None) or []
                if getattr(chunk, "usage", None) is not None:
                    usage = _usage_from(chunk.usage)
                if not choices:
                    if usage is not None:
                        yield ModelChunk(usage=usage)
                    continue
                choice = choices[0]
                delta = getattr(choice, "delta", None)
                content = getattr(delta, "content", None) if delta is not None else None
                reasoning = (
                    getattr(delta, "reasoning_content", None)
                    if delta is not None
                    else None
                )
                started: list[ToolCall] = []
                has_tool_delta = bool(
                    delta is not None and getattr(delta, "tool_calls", None)
                )
                if has_tool_delta:
                    started = accumulator.accumulate(delta.tool_calls)
                    if not started and not accumulator.has_calls():
                        started = []
                raw_reason = getattr(choice, "finish_reason", None)
                if raw_reason:
                    raw_finish = str(raw_reason)
                    finish = _FINISH_REASONS.get(
                        raw_finish,
                        FinishReason.TOOL_CALLS
                        if accumulator.has_calls()
                        else FinishReason.STOP,
                    )
                should_finalize = (
                    bool(raw_reason)
                    and accumulator.has_calls()
                    and finish
                    not in (
                        FinishReason.LENGTH,
                        FinishReason.CONTENT_FILTER,
                        FinishReason.ERROR,
                    )
                )
                completed = accumulator.finalize() if should_finalize else []
                yield ModelChunk(
                    content=content,
                    reasoning_content=reasoning,
                    tool_call_starts=started or None,
                    tool_calls=completed or None,
                    tool_call_delta=has_tool_delta,
                    stream_activity=bool(
                        content or reasoning or started or has_tool_delta
                    ),
                    finish_reason=finish if raw_reason else None,
                    stop_details=_stop_details(raw_finish if raw_reason else None),
                    usage=usage,
                )
            if saw_chunk and raw_finish is None and accumulator.has_calls():
                raise HarnessError(
                    "model stream ended without finish_reason while a tool call "
                    "was incomplete"
                )
        finally:
            await _close_async_stream(stream)

    async def complete(self, request: ModelRequest) -> ModelReply:
        try:
            response = await self.client.chat.completions.create(
                **self._request_kwargs(request, stream=False)
            )
        except Exception as exc:
            if _is_overflow(exc):
                raise ContextOverflowError(str(exc), retryable=True) from exc
            raise
        choice = response.choices[0] if response.choices else None
        if choice is None:
            return ModelReply()
        message = choice.message
        tool_calls = [
            ToolCall(
                id=call.id,
                name=call.function.name,
                arguments=call.function.arguments or "{}",
            )
            for call in (getattr(message, "tool_calls", None) or [])
        ]
        raw_reason = getattr(choice, "finish_reason", None)
        finish = (
            _FINISH_REASONS.get(
                str(raw_reason),
                FinishReason.TOOL_CALLS if tool_calls else FinishReason.STOP,
            )
            if raw_reason
            else None
        )
        return ModelReply(
            content=getattr(message, "content", None),
            reasoning_content=getattr(message, "reasoning_content", None),
            tool_calls=tool_calls or None,
            finish_reason=finish,
            stop_details=_stop_details(raw_reason),
            usage=_usage_from(getattr(response, "usage", None)),
        )


async def _close_async_stream(stream: object) -> None:
    """Close an SDK stream whose ``close`` may itself be a coroutine."""
    close = getattr(stream, "close", None)
    if callable(close):
        try:
            result = close()
            if inspect.isawaitable(result):
                await result
        except Exception:
            logger.debug("OpenAI stream close failed", exc_info=True)
        return
    aclose = getattr(stream, "aclose", None)
    if callable(aclose):
        try:
            await aclose()
        except Exception:
            logger.debug("OpenAI stream close failed", exc_info=True)


__all__ = ["OpenAIModelAdapter"]
