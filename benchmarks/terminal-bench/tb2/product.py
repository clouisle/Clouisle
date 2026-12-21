"""Product Terminal-Bench agent: drive an isolated Clouisle deployment.

The deployment is a dedicated evaluation instance whose Agent already has the
three bridge tools bound. This adapter submits one chat run per trial, polls
the durable run status, stops a run that waits for a human, and closes the
trial bridge before returning. It never retries the initial submission: a
network failure can leave a run behind, so the result is marked
``submission_unknown`` instead of creating a duplicate execution.

The Clouisle task status is never a reward. Rewards come only from the original
verifier; this adapter writes non-secret execution metadata.
"""

from __future__ import annotations

import asyncio
import os
import time
import uuid
from typing import Any

import httpx2
from clouisle_harness.errors import ConfigurationError
from harbor.agents.base import BaseAgent

from .bridge import DRAIN_TIMEOUT_SECONDS, TrialBridge, serve_bridge
from .common import AGENT_LIMIT_MARGIN_SECONDS
from .workspace import TrialWorkspaceProvider

TERMINAL_STATUSES = frozenset({"completed", "stopped", "failed", "interrupted"})

AGENT_NAME = "clouisle-harness-product"
AGENT_VERSION = "0.1.0"


class ClouisleRunError(RuntimeError):
    """The product deployment rejected or lost a run."""


def _required_env(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        raise ConfigurationError(f"{name} is required")
    return value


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
            "the official agent time limit is required; refusing to run an "
            "unbounded product trial"
        )
    return value


class ClouisleAgent(BaseAgent):
    """Submit one durable chat run to the evaluation deployment."""

    def __init__(
        self,
        *args: Any,
        agent_timeout_seconds: float | str | None = None,
        poll_interval: float = 2.0,
        request_timeout: float = 30.0,
        bridge_host: str | None = None,
        bridge_port: int | None = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(*args, **kwargs)
        self.agent_timeout_seconds = agent_timeout_seconds
        self.poll_interval = float(poll_interval)
        self.request_timeout = float(request_timeout)
        self.bridge_host = bridge_host or os.environ.get(
            "CLOUISLE_BENCH_BRIDGE_HOST", "127.0.0.1"
        )
        self.bridge_port = int(
            bridge_port or os.environ.get("CLOUISLE_BENCH_BRIDGE_PORT", "8765")
        )
        raw_allowed = os.environ.get("CLOUISLE_BENCH_BRIDGE_ALLOWED_HOSTS", "")
        self.bridge_allowed_hosts = [
            item.strip() for item in raw_allowed.split(",") if item.strip()
        ]
        self.base_url = ""
        self.agent_id = ""
        self.api_key = ""
        self.timeout_seconds: float | None = None

    @staticmethod
    def name() -> str:
        return AGENT_NAME

    def version(self) -> str:
        return AGENT_VERSION

    async def setup(self, environment) -> None:
        required_margin = max(
            AGENT_LIMIT_MARGIN_SECONDS,
            2 * self.request_timeout + 2 * DRAIN_TIMEOUT_SECONDS + 5.0,
        )
        timeout_seconds = _resolve_timeout(self.agent_timeout_seconds)
        if timeout_seconds <= required_margin:
            raise ConfigurationError(
                "agent timeout is too small for the stop request and bridge drain margin"
            )
        self.timeout_seconds = timeout_seconds
        self.base_url = _required_env("CLOUISLE_BENCH_URL").rstrip("/")
        self.agent_id = _required_env("CLOUISLE_BENCH_AGENT_ID")
        self.api_key = _required_env("CLOUISLE_BENCH_API_KEY")
        _required_env("CLOUISLE_BENCH_BRIDGE_NONCE")
        _required_env("CLOUISLE_BENCH_BRIDGE_TOKEN")

    async def run(self, instruction, environment, context) -> None:
        metadata: dict[str, Any] = {
            "product": AGENT_NAME,
            "product_version": AGENT_VERSION,
            "agent_id": self.agent_id,
        }
        started = time.monotonic()
        bridge_server = await self._start_bridge(environment)
        margin = max(
            AGENT_LIMIT_MARGIN_SECONDS,
            2 * self.request_timeout + 2 * DRAIN_TIMEOUT_SECONDS + 5.0,
        )
        deadline = started + max(self.timeout_seconds - margin, 1.0)
        try:
            if time.monotonic() >= deadline:
                metadata["poll_deadline_exceeded"] = True
                metadata["submission_skipped_deadline"] = True
                metadata["run_status"] = "deadline_before_submission"
            else:
                await self._drive(instruction, deadline, metadata, context)
        finally:
            if bridge_server is not None:
                quiescent = await bridge_server.close()
                metadata["workspace_quiesced"] = bool(quiescent)
                if not quiescent:
                    metadata["workspace_quiescence_unknown"] = True
            if context is not None:
                context.metadata = metadata
            self._write_summary(metadata)

    # ---------------------------------------------------------- lifecycle
    async def _start_bridge(self, environment):
        token = os.environ.get("CLOUISLE_BENCH_BRIDGE_TOKEN") or ""
        nonce = os.environ.get("CLOUISLE_BENCH_BRIDGE_NONCE") or ""
        if not token or not nonce:
            return None
        provider = TrialWorkspaceProvider(environment)
        bridge = TrialBridge(provider, token=token, nonce=nonce)
        return await serve_bridge(
            bridge,
            host=self.bridge_host,
            port=self.bridge_port,
            allowed_hosts=self.bridge_allowed_hosts,
        )

    async def _drive(
        self,
        instruction: str,
        deadline: float,
        metadata: dict[str, Any],
        context,
    ) -> None:
        trial_id = str(
            getattr(context, "trial_id", None) or f"trial-{uuid.uuid4().hex}"
        )
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        async with httpx2.AsyncClient(
            base_url=self.base_url,
            timeout=self.request_timeout,
        ) as client:
            try:
                response = await client.post(
                    f"/api/v1/agents/{self.agent_id}/chat/runs",
                    json={"message": instruction},
                    headers=headers,
                )
            except httpx2.HTTPError as exc:
                # No run_id means the submission outcome is unknowable. Never
                # retry: a duplicate run could execute tools twice.
                metadata["submission_unknown"] = True
                metadata["submission_error"] = type(exc).__name__
                return
            if response.status_code >= 400:
                metadata["submission_unknown"] = True
                metadata["submission_error"] = f"http_{response.status_code}"
                return
            data = _data_of(response)
            run_id = str(data.get("run_id") or "")
            if not run_id:
                metadata["submission_unknown"] = True
                return
            metadata["run_id"] = run_id
            metadata["conversation_id"] = data.get("conversation_id")
            metadata["stream_url"] = data.get("stream_url")

            final_status = await self._poll(
                client, headers, run_id, deadline, metadata, trial_id
            )
            metadata["run_status"] = final_status

    async def _poll(
        self,
        client: httpx2.AsyncClient,
        headers: dict[str, str],
        run_id: str,
        deadline: float,
        metadata: dict[str, Any],
        trial_id: str,
    ) -> str:
        stop_sent = False
        last_status = "unknown"
        # All stop attempts (during polling or on deadline) share a single
        # bounded cleanup window after `deadline` so bridge drain always fits.
        cleanup_deadline = deadline + self.request_timeout
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            poll_timeout = min(self.request_timeout, max(remaining, 0.1))
            try:
                response = await client.get(
                    f"/api/v1/agents/{self.agent_id}/chat/runs/{run_id}",
                    headers=headers,
                    timeout=poll_timeout,
                )
            except httpx2.HTTPError:
                sleep_for = min(
                    self.poll_interval, max(0.0, deadline - time.monotonic())
                )
                if sleep_for > 0:
                    await asyncio.sleep(sleep_for)
                continue
            if response.status_code >= 400:
                last_status = f"http_{response.status_code}"
                break
            data = _data_of(response)
            last_status = str(data.get("status") or "unknown")
            if last_status in TERMINAL_STATUSES:
                return last_status
            if last_status == "waiting" and not stop_sent:
                stop_remaining = cleanup_deadline - time.monotonic()
                if stop_remaining <= 0:
                    break
                stop_sent = await self._stop_waiting(
                    client,
                    headers,
                    run_id,
                    trial_id,
                    metadata,
                    timeout=min(self.request_timeout, max(stop_remaining, 0.1)),
                )
            sleep_for = min(self.poll_interval, max(0.0, deadline - time.monotonic()))
            if sleep_for > 0:
                await asyncio.sleep(sleep_for)
        metadata["poll_deadline_exceeded"] = True
        if not stop_sent and last_status not in TERMINAL_STATUSES:
            stop_remaining = cleanup_deadline - time.monotonic()
            if stop_remaining > 0:
                await self._stop_waiting(
                    client,
                    headers,
                    run_id,
                    trial_id,
                    metadata,
                    timeout=min(self.request_timeout, max(stop_remaining, 0.1)),
                )
        return last_status

    async def _stop_waiting(
        self,
        client: httpx2.AsyncClient,
        headers: dict[str, str],
        run_id: str,
        trial_id: str,
        metadata: dict[str, Any],
        *,
        timeout: float | None = None,
    ) -> bool:
        del trial_id
        metadata["waiting_stop_requested"] = True
        request_timeout = self.request_timeout if timeout is None else timeout
        try:
            response = await client.post(
                f"/api/v1/agents/{self.agent_id}/chat/runs/{run_id}/stop",
                headers=headers,
                timeout=request_timeout,
            )
        except httpx2.HTTPError:
            metadata["waiting_stop_unconfirmed"] = True
            return False
        if response.status_code >= 400:
            metadata["waiting_stop_unconfirmed"] = True
            return False
        metadata.pop("waiting_stop_unconfirmed", None)
        return True

    def _write_summary(self, metadata: dict[str, Any]) -> None:
        import json
        from pathlib import Path

        logs_dir = Path(self.logs_dir)
        logs_dir.mkdir(parents=True, exist_ok=True)
        safe = {
            key: value
            for key, value in metadata.items()
            if "token" not in key.lower() and "key" not in key.lower()
        }
        (logs_dir / "product-summary.json").write_text(
            json.dumps(safe, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )


def _data_of(response: httpx2.Response) -> dict[str, Any]:
    try:
        body = response.json()
    except ValueError:
        return {}
    if not isinstance(body, dict):
        return {}
    data = body.get("data")
    return data if isinstance(data, dict) else {}


__all__ = [
    "AGENT_NAME",
    "AGENT_VERSION",
    "TERMINAL_STATUSES",
    "ClouisleAgent",
    "ClouisleRunError",
]
