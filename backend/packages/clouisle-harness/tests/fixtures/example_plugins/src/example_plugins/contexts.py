"""Test context plugin: inject one marked system message into the model view."""

from __future__ import annotations

from collections.abc import Mapping

from clouisle_harness.plugins import Plugin
from clouisle_harness.ports import ContextPreparation
from clouisle_harness.types import (
    JsonValue,
    Message,
    PreparedContext,
)


class MarkedContext:
    def __init__(self, config: Mapping[str, JsonValue]) -> None:
        self.marker = str(config.get("marker", "MARK"))

    async def prepare(self, request) -> ContextPreparation:
        system = Message(role="system", content=f"plugin marker: {self.marker}")
        messages = (system, *request.messages)

        async def _finalize() -> PreparedContext:
            return PreparedContext(
                messages=messages,
                protected_indexes=frozenset({0}),
                input_budget=request.input_budget,
            )

        return ContextPreparation(False, _finalize)


def plugin(config: Mapping[str, JsonValue]) -> Plugin:
    return Plugin(api_version=1, factory=MarkedContext)


plugin_entry = Plugin(api_version=1, factory=MarkedContext)
