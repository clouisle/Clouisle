"""Standalone Terminal-Bench agent: the harness with the bundled OpenAI adapter.

The official instruction is passed unchanged as the only user message. The
system prompt only describes the authorized workspace and its three tools. A
new run id is used every trial, the already-shortened agent deadline bounds the
run, and usage is reported only when the provider actually reported it.

A missing model credential, model id, agent time budget or trial environment
fails during ``setup``; Harbor then records an agent-setup error, which the
report classifies as infrastructure, never as a failed task.
"""

from __future__ import annotations

import json
import logging
import os
import time
import uuid
from pathlib import Path
from typing import Any

from clouisle_harness import (
    BudgetedContextStrategy,
    Harness,
    RunLimits,
    RunRequest,
    RunResult,
    RunStatus,
)
from clouisle_harness.adapters.openai import OpenAIModelAdapter
from clouisle_harness.errors import ConfigurationError
from clouisle_harness.types import Message
from harbor.agents.base import BaseAgent

from .common import AGENT_LIMIT_MARGIN_SECONDS, MAX_STANDALONE_ITERATIONS
from .workspace import TrialWorkspaceProvider

DEFAULT_CONTEXT_LIMIT = 128_000

logger = logging.getLogger(__name__)

AGENT_NAME = "clouisle-harness-standalone"
AGENT_VERSION = "0.1.0"
SYSTEM_PROMPT = (
    "You are working in a Linux container. /app is the task workspace. "
    "Use list_files, read_file and write_file for file work; paths are relative "
    "to /app and each call is limited to 256 KiB. Finish the task by leaving the "
    "correct final files in /app."
)


def _resolve_timeout(explicit: float | str | None) -> float:
    value: float | None = None
    if explicit is not None:
        value = float(explicit)
    else:
        raw = os.environ.get("TB2_AGENT_TIMEOUT_SECONDS")
        if raw:
            value = float(raw)
    if value is None or value <= AGENT_LIMIT_MARGIN_SECONDS:
        raise ConfigurationError(
            "the official agent time limit is required (pass "
            "agent_timeout_seconds or set TB2_AGENT_TIMEOUT_SECONDS); refusing "
            "to run without a bounded trial"
        )
    return value


class StandaloneAgent(BaseAgent):
    """Official OpenAI adapter + bundled workspace tools."""

    def __init__(
        self,
        *args: Any,
        agent_timeout_seconds: float | str | None = None,
        max_iterations: int = MAX_STANDALONE_ITERATIONS,
        context_limit: int | str | None = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(*args, **kwargs)
        self.agent_timeout_seconds = agent_timeout_seconds
        self.max_iterations = int(max_iterations)
        self.context_limit = int(
            context_limit or os.environ.get("TB2_CONTEXT_LIMIT", DEFAULT_CONTEXT_LIMIT)
        )
        self.timeout_seconds: float | None = None
        self.model: str | None = None

    @staticmethod
    def name() -> str:
        return AGENT_NAME

    def version(self) -> str:
        return AGENT_VERSION

    async def setup(self, environment) -> None:
        self.timeout_seconds = _resolve_timeout(self.agent_timeout_seconds)
        if not os.environ.get("OPENAI_API_KEY"):
            raise ConfigurationError("OPENAI_API_KEY is required")
        self.model = self._model_name()
        if not self.model:
            raise ConfigurationError("a model id is required (pass -m openai/<model>)")

    async def run(self, instruction, environment, context) -> None:
        provider = TrialWorkspaceProvider(environment, enable_command=True)
        harness = Harness(
            OpenAIModelAdapter(model=self.model),
            [provider],
            BudgetedContextStrategy(context_limit=self.context_limit),
        )
        budget = max(self.timeout_seconds - AGENT_LIMIT_MARGIN_SECONDS, 1.0)
        request = RunRequest(
            run_id=f"tb2-{uuid.uuid4().hex}",
            messages=[
                Message(role="system", content=SYSTEM_PROMPT),
                Message(role="user", content=instruction),
            ],
            limits=RunLimits(
                max_iterations=self.max_iterations,
                deadline_seconds=budget,
                context_limit=self.context_limit,
            ),
        )
        started = time.monotonic()
        result: RunResult | None = None
        try:
            result = await harness.run(request)
        finally:
            self._populate_context(context, result)
            self._write_summary(instruction, result, time.monotonic() - started)

    def _model_name(self) -> str | None:
        name = self.model_name
        if not name:
            return None
        # Harbor uses ``provider/model``; the official adapter takes the id.
        return str(name).split("/", 1)[-1] if "/" in str(name) else str(name)

    @staticmethod
    def _populate_context(context, result: RunResult | None) -> None:
        if context is None or result is None:
            return
        usage = result.usage
        if usage.prompt_tokens is not None:
            context.n_input_tokens = usage.prompt_tokens
        if usage.cache_read_tokens is not None:
            context.n_cache_tokens = usage.cache_read_tokens
        if usage.completion_tokens is not None:
            context.n_output_tokens = usage.completion_tokens
        metadata = dict(getattr(context, "metadata", None) or {})
        metadata["harness_status"] = result.status.value
        if result.status == RunStatus.DEADLINE_EXCEEDED:
            metadata["harness_deadline_exceeded"] = True
        context.metadata = metadata

    def _write_summary(
        self, instruction: str, result: RunResult | None, elapsed: float
    ) -> None:
        logs_dir = Path(self.logs_dir)
        logs_dir.mkdir(parents=True, exist_ok=True)
        payload = {
            "agent": AGENT_NAME,
            "agent_version": AGENT_VERSION,
            "model": self._model_name(),
            "status": result.status.value if result is not None else "failed",
            "elapsed_seconds": round(elapsed, 3),
            "instruction_chars": len(instruction),
            "max_iterations": self.max_iterations,
            "timeout_seconds": self.timeout_seconds,
        }
        (logs_dir / "harness-summary.json").write_text(
            json.dumps(payload, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )


__all__ = ["AGENT_NAME", "AGENT_VERSION", "SYSTEM_PROMPT", "StandaloneAgent"]
