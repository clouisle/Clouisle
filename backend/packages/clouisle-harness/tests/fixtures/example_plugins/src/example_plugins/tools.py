"""Test tools: a fixed-prefix echo and a one-shot pause."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence

from clouisle_harness.plugins import Plugin
from clouisle_harness.types import (
    JsonValue,
    PauseKind,
    ToolCall,
    ToolContext,
    ToolPause,
    ToolResult,
    ToolSpec,
)


class EchoTools:
    def __init__(self, config: Mapping[str, JsonValue]) -> None:
        self.prefix = str(config.get("prefix", "echo:"))

    async def tools(self) -> Sequence[ToolSpec]:
        return [
            ToolSpec(
                name="echo",
                description="Echo text back with a fixed prefix",
                parameters={
                    "type": "object",
                    "properties": {"text": {"type": "string"}},
                    "required": ["text"],
                },
            )
        ]

    async def execute(self, call: ToolCall, context: ToolContext) -> ToolResult:
        text = str(call.parsed_arguments().get("text", ""))
        payload = json.dumps({"echoed": f"{self.prefix}{text}"}, ensure_ascii=False)
        return ToolResult(model_content=payload, display_content=payload)


class PauseTools:
    def __init__(self, config: Mapping[str, JsonValue]) -> None:
        self.mark = str(config.get("mark", "pause"))

    async def tools(self) -> Sequence[ToolSpec]:
        return [
            ToolSpec(
                name="confirm",
                description="Ask the user to confirm one step",
                parameters={
                    "type": "object",
                    "properties": {"question": {"type": "string"}},
                },
            )
        ]

    async def execute(self, call: ToolCall, context: ToolContext) -> ToolPause:
        return ToolPause(
            kind=PauseKind.QUESTION,
            input={"mark": self.mark, "question": "continue?"},
        )


def plugin(config: Mapping[str, JsonValue]) -> Plugin:
    return Plugin(api_version=1, factory=EchoTools)


pause_plugin = Plugin(api_version=1, factory=PauseTools)


plugin_entry = Plugin(api_version=1, factory=EchoTools)
