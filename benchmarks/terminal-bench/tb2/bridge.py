"""Per-trial MCP bridge between the isolated Clouisle deployment and a trial.

One bridge serves one trial environment. The URL path carries a nonce and the
``Authorization`` header must match the trial token; both are generated per
trial and revoked before the next one starts. Tool calls are serialized and
bounded by a short deadline, and every call is counted so shutdown can prove
the workspace is quiescent before a verifier consumes it.

The production path uses the MCP Streamable HTTP server (``mcp`` 2.x
``MCPServer``); the product deployment only ever sees the three workspace
tools. Nothing here changes Clouisle's own MCP framework.
"""

from __future__ import annotations

import asyncio
import hmac
import logging
import uuid
from dataclasses import dataclass
from typing import Any

from clouisle_harness.types import ToolCall, ToolContext

from .workspace import TrialWorkspaceProvider

logger = logging.getLogger(__name__)

MAX_CALL_SECONDS = 30.0
DRAIN_TIMEOUT_SECONDS = 10.0


class BridgeClosed(RuntimeError):
    """A call arrived after the bridge stopped accepting work."""


class TrialBridge:
    """One trial's tool authority and in-flight accounting."""

    def __init__(
        self,
        provider: TrialWorkspaceProvider,
        *,
        token: str | None = None,
        nonce: str | None = None,
        max_call_seconds: float = MAX_CALL_SECONDS,
    ) -> None:
        self.provider = provider
        self.token = token or uuid.uuid4().hex
        self.nonce = nonce or uuid.uuid4().hex
        self.max_call_seconds = float(max_call_seconds)
        self.closed = False
        self.inflight = 0
        self.empty = asyncio.Event()
        self.empty.set()
        self.calls_completed = 0
        self.last_error: str | None = None

    @property
    def path(self) -> str:
        return f"/mcp/{self.nonce}"

    def authorized(self, authorization: str | None) -> bool:
        if self.closed or not authorization:
            return False
        return hmac.compare_digest(authorization, f"Bearer {self.token}")

    def revoke(self) -> None:
        self.closed = True
        self.token = ""

    async def quiesce(self, timeout: float = DRAIN_TIMEOUT_SECONDS) -> bool:
        """Stop accepting work, then wait for in-flight calls to finish."""
        self.closed = True
        try:
            await asyncio.wait_for(self.empty.wait(), timeout=timeout)
        except TimeoutError:
            return False
        return True

    async def call_tool(
        self, name: str, arguments: dict[str, Any], *, authorization: str | None
    ) -> str:
        if not self.authorized(authorization):
            raise PermissionError("invalid or revoked bridge token")
        return await self.invoke(name, arguments)

    async def invoke(self, name: str, arguments: dict[str, Any]) -> str:
        """Execute behind the authenticated ASGI boundary."""
        if self.closed:
            raise BridgeClosed("the bridge is closed")
        self.inflight += 1
        self.empty.clear()
        try:
            call = ToolCall(
                id=f"bridge-{uuid.uuid4().hex}",
                name=name,
                arguments=__import__("json").dumps(arguments, ensure_ascii=False),
            )
            context = ToolContext(run_id="trial", call_index=self.calls_completed + 1)
            result = await asyncio.wait_for(
                self.provider.execute(call, context), timeout=self.max_call_seconds
            )
            if result.is_error:
                self.last_error = result.model_content
            self.calls_completed += 1
            return result.model_content
        except TimeoutError:
            self.last_error = f"{name} timed out"
            raise
        finally:
            self.inflight -= 1
            if self.inflight == 0:
                self.empty.set()


def build_app(bridge: TrialBridge):
    """Build the Streamable HTTP ASGI app with bearer-token enforcement."""
    from mcp.server.mcpserver import MCPServer

    server = MCPServer(
        name="clouisle-benchmark-bridge",
        instructions="Trial workspace file tools",
    )

    async def list_files(path: str = ".") -> str:
        """List entries directly inside /app."""
        return await bridge.invoke("list_files", {"path": path})

    async def read_file(path: str) -> str:
        """Read a UTF-8 file under /app (at most 256 KiB)."""
        return await bridge.invoke("read_file", {"path": path})

    async def write_file(path: str, text: str) -> str:
        """Write UTF-8 text to a file under /app (at most 256 KiB)."""
        return await bridge.invoke("write_file", {"path": path, "text": text})

    server.add_tool(list_files, name="list_files")
    server.add_tool(read_file, name="read_file")
    server.add_tool(write_file, name="write_file")
    app = server.streamable_http_app(streamable_http_path=bridge.path)
    return _BearerAuth(app, bridge)


class _BearerAuth:
    """ASGI middleware rejecting any request without the trial token."""

    def __init__(self, app: Any, bridge: TrialBridge) -> None:
        self.app = app
        self.bridge = bridge

    async def __call__(self, scope, receive, send):
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return
        headers = dict(scope.get("headers") or [])
        authorization = headers.get(b"authorization", b"").decode("latin-1")
        if not self.bridge.authorized(authorization):
            await send(
                {
                    "type": "http.response.start",
                    "status": 401,
                    "headers": [(b"content-type", b"text/plain")],
                }
            )
            await send({"type": "http.response.body", "body": b"unauthorized"})
            return
        await self.app(scope, receive, send)


@dataclass(slots=True)
class BridgeServer:
    bridge: TrialBridge
    server: Any
    task: asyncio.Task
    quiescent: bool = True

    async def close(self) -> bool:
        self.bridge.closed = True
        self.server.should_exit = True
        try:
            await asyncio.wait_for(self.task, timeout=DRAIN_TIMEOUT_SECONDS)
        except TimeoutError:
            self.quiescent = False
        quiescent = await self.bridge.quiesce()
        self.bridge.revoke()
        self.quiescent = quiescent and self.quiescent
        return self.quiescent


async def serve_bridge(
    bridge: TrialBridge,
    *,
    host: str,
    port: int,
    ready_timeout: float = 10.0,
) -> BridgeServer:
    """Start the bridge on the runner's private endpoint."""
    import uvicorn

    app = build_app(bridge)
    config = uvicorn.Config(
        app,
        host=host,
        port=port,
        log_level="warning",
        access_log=False,
        lifespan="on",
    )
    server = uvicorn.Server(config)
    started = asyncio.Event()
    original_startup = server.startup

    async def startup(*args, **kwargs):
        await original_startup(*args, **kwargs)
        started.set()

    server.startup = startup  # type: ignore[method-assign]
    task = asyncio.create_task(server.serve())
    try:
        await asyncio.wait_for(started.wait(), timeout=ready_timeout)
    except TimeoutError:
        server.should_exit = True
        task.cancel()
        raise
    return BridgeServer(bridge=bridge, server=server, task=task)


__all__ = [
    "DRAIN_TIMEOUT_SECONDS",
    "MAX_CALL_SECONDS",
    "BridgeClosed",
    "BridgeServer",
    "TrialBridge",
    "build_app",
    "serve_bridge",
]
