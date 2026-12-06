"""Deterministic offline model: one tool round trip, then a final answer.

Used only by the CLI tests so install/run/resume can be exercised without
network access or credentials. The final answer reports whether the plugin
context marker reached the model view and what the tool returned.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator, Mapping

from clouisle_harness.plugins import Plugin
from clouisle_harness.types import (
    FinishReason,
    JsonValue,
    ModelChunk,
    ModelReply,
    ModelRequest,
    StopDetails,
    StopReason,
    ToolCall,
    Usage,
)

_STOP = FinishReason.STOP
_TOOL_CALLS = FinishReason.TOOL_CALLS


def _usage() -> Usage:
    return Usage(
        prompt_tokens=1,
        completion_tokens=1,
        total_tokens=2,
        total_input_tokens=1,
    )


class ScriptedEchoModel:
    def __init__(self, config: Mapping[str, JsonValue]) -> None:
        self.tool_name = str(config.get("tool", "echo"))

    @staticmethod
    def _marker(request: ModelRequest) -> bool:
        return any(
            message.role == "system"
            and isinstance(message.content, str)
            and "plugin marker:" in message.content
            for message in request.messages
        )

    def stream(self, request: ModelRequest) -> AsyncIterator[ModelChunk]:
        return self._stream(request)

    async def _stream(self, request: ModelRequest) -> AsyncIterator[ModelChunk]:
        reply = await self.complete(request)
        if reply.tool_calls:
            yield ModelChunk(
                tool_call_starts=list(reply.tool_calls),
                tool_calls=list(reply.tool_calls),
                finish_reason=_TOOL_CALLS,
                usage=reply.usage,
            )
            return
        if reply.content:
            yield ModelChunk(content=reply.content)
        yield ModelChunk(finish_reason=_STOP, usage=reply.usage)

    async def complete(self, request: ModelRequest) -> ModelReply:
        tool_messages = [m for m in request.messages if m.role == "tool"]
        if tool_messages:
            tool_text = tool_messages[-1].content or ""
            try:
                parsed = json.loads(tool_text)
            except (TypeError, ValueError):
                parsed = tool_text
            return ModelReply(
                content=(
                    f"marker={self._marker(request)}; "
                    f"tool={json.dumps(parsed, sort_keys=True)}"
                ),
                finish_reason=_STOP,
                usage=_usage(),
            )
        text = ""
        for message in reversed(request.messages):
            if message.role == "user" and isinstance(message.content, str):
                text = message.content
                break
        return ModelReply(
            tool_calls=[
                ToolCall(
                    id="echo-1",
                    name=self.tool_name,
                    arguments=json.dumps({"text": text}),
                )
            ],
            finish_reason=_TOOL_CALLS,
            stop_details=StopDetails(reason=StopReason.TOOL_CALLS),
            usage=_usage(),
        )


def plugin(config: Mapping[str, JsonValue]) -> Plugin:
    return Plugin(api_version=1, factory=ScriptedEchoModel)


plugin_entry = Plugin(api_version=1, factory=ScriptedEchoModel)
