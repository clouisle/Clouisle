"""Shared scripted doubles for the harness tests (no network, no app imports)."""

from __future__ import annotations

import asyncio
import json
from collections import deque
from collections.abc import AsyncIterator, Sequence

from clouisle_harness.types import (
    FinishReason,
    Message,
    ModelChunk,
    ModelReply,
    ModelRequest,
    ToolCall,
    ToolContext,
    ToolPause,
    ToolResult,
    ToolSpec,
    Usage,
)


def call(call_id: str, name: str, arguments: dict | str | None = None) -> ToolCall:
    if arguments is None:
        payload = "{}"
    elif isinstance(arguments, str):
        payload = arguments
    else:
        payload = json.dumps(arguments)
    return ToolCall(id=call_id, name=name, arguments=payload)


class ScriptedModel:
    """Model adapter replaying replies; records every request it receives."""

    def __init__(self, replies: Sequence[ModelReply], *, delay: float = 0.0) -> None:
        self.replies = deque(replies)
        self.requests: list[ModelRequest] = []
        self.delay = delay

    async def complete(self, request: ModelRequest) -> ModelReply:
        self.requests.append(request)
        if self.delay:
            await asyncio.sleep(self.delay)
        return self.replies.popleft()

    def stream(self, request: ModelRequest) -> AsyncIterator[ModelChunk]:
        return self._stream(request)

    async def _stream(self, request: ModelRequest) -> AsyncIterator[ModelChunk]:
        self.requests.append(request)
        if self.delay:
            await asyncio.sleep(self.delay)
        reply = self.replies.popleft()
        if reply.tool_calls:
            yield ModelChunk(
                tool_call_starts=list(reply.tool_calls),
                tool_calls=list(reply.tool_calls),
                finish_reason=FinishReason.TOOL_CALLS,
                usage=reply.usage,
                provider_parts=reply.provider_parts,
            )
        else:
            if reply.content:
                yield ModelChunk(content=reply.content)
            yield ModelChunk(
                finish_reason=reply.finish_reason or FinishReason.STOP,
                usage=reply.usage,
                provider_parts=reply.provider_parts,
            )


class RecordingTools:
    """Tool provider with a declared directory and scripted outcomes."""

    def __init__(
        self,
        names: Sequence[str],
        handler,
        *,
        descriptions: dict[str, str] | None = None,
    ) -> None:
        self.names = list(names)
        self.handler = handler
        self.descriptions = descriptions or {}
        self.calls: list[ToolCall] = []
        self.directory_calls = 0

    async def tools(self) -> Sequence[ToolSpec]:
        self.directory_calls += 1
        return [
            ToolSpec(
                name=name,
                description=self.descriptions.get(name, name),
                parameters={"type": "object", "properties": {}},
            )
            for name in self.names
        ]

    async def execute(
        self, call: ToolCall, context: ToolContext
    ) -> ToolResult | ToolPause:
        self.calls.append(call)
        outcome = self.handler(call, context)
        if asyncio.iscoroutine(outcome):
            outcome = await outcome
        if isinstance(outcome, (ToolResult, ToolPause)):
            return outcome
        payload = mean_json(outcome)
        return ToolResult(model_content=payload, display_content=payload)


def mean_json(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def user(text: str) -> Message:
    return Message(role="user", content=text)


def usage() -> Usage:
    return Usage(
        prompt_tokens=10,
        completion_tokens=5,
        total_tokens=15,
        total_input_tokens=10,
    )
