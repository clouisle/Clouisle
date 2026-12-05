"""Test-only scripted agent for the first Harbor wiring check.

This is not a benchmark adapter and is never scored. It drives the same
`Harness` + `TrialWorkspaceProvider` path with a deterministic model so the
Harbor task/verifier pipeline can be validated without model credentials.
The official tasks must never receive this agent.
"""

from __future__ import annotations

import json

from clouisle_harness import (
    BudgetedContextStrategy,
    Harness,
    RunLimits,
    RunRequest,
    RunStatus,
)
from clouisle_harness.types import (
    FinishReason,
    Message,
    ModelChunk,
    ModelReply,
    ModelRequest,
    ToolCall,
    Usage,
)
from harbor.agents.base import BaseAgent
from tb2.workspace import TrialWorkspaceProvider

ANSWER = "TB2-WIRING-OK"


class _ScriptedModel:
    def __init__(self) -> None:
        self.calls = 0

    def stream(self, request: ModelRequest):
        return self._stream()

    async def _stream(self):
        self.calls += 1
        if self.calls == 1:
            call = ToolCall(
                id="wiring-write",
                name="write_file",
                arguments=json.dumps({"path": "answer.txt", "text": ANSWER}),
            )
            yield ModelChunk(
                tool_call_starts=[call],
                tool_calls=[call],
                finish_reason=FinishReason.TOOL_CALLS,
                usage=Usage(prompt_tokens=1, completion_tokens=1, total_tokens=2),
            )
            return
        yield ModelChunk(content="done")
        yield ModelChunk(
            finish_reason=FinishReason.STOP,
            usage=Usage(prompt_tokens=1, completion_tokens=1, total_tokens=2),
        )

    async def complete(self, request: ModelRequest) -> ModelReply:
        raise AssertionError("the wiring check uses the streaming path")


class ScriptedAgent(BaseAgent):
    @staticmethod
    def name() -> str:
        return "tb2-wiring-scripted"

    def version(self) -> str:
        return "0.1.0"

    async def setup(self, environment) -> None:
        return None

    async def run(self, instruction, environment, context) -> None:
        provider = TrialWorkspaceProvider(environment)
        harness = Harness(
            _ScriptedModel(),
            [provider],
            BudgetedContextStrategy(),
        )
        result = await harness.run(
            RunRequest(
                run_id="tb2-wiring",
                messages=[
                    Message(role="system", content="Write the requested file."),
                    Message(role="user", content=instruction),
                ],
                limits=RunLimits(max_iterations=4, deadline_seconds=60.0),
            )
        )
        if context is not None:
            context.metadata = {"status": result.status.value}
        if result.status != RunStatus.COMPLETED:
            raise RuntimeError(f"wiring run ended as {result.status.value}")


__all__ = ["ScriptedAgent"]
