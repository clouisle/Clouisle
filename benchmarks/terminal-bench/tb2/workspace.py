"""Trial workspace tools shared by the standalone and product paths.

The directory is fixed to ``/app`` inside the current trial environment. Every
path is relative, restricted to ``[A-Za-z0-9._-]`` components, and checked
component-by-component for symlinks by a fixed shell guard before any read or
write. Writes go through an adapter-generated upload file and ``install -m
600``, so model text never becomes part of a command. The per-call cap is
256 KiB and the write cap is checked before the file is touched.

``RemoteOps`` is the seam for offline tests; production uses ``ShellRemoteOps``
over ``BaseEnvironment.exec`` / ``upload_file``. The three tools are serialized
by the bridge so a late write cannot cross into the next trial.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import os
import re
import shlex
import tempfile
import time
import uuid
from collections.abc import Sequence
from typing import Protocol

from clouisle_harness.types import (
    ToolCall,
    ToolContext,
    ToolResult,
    ToolSpec,
)

MAX_FILE_BYTES = 256 * 1024
MAX_COMMAND_OUTPUT = 256 * 1024
COMMAND_TIMEOUT_SECONDS = 120
DEFAULT_ROOT = "/app"
_MAX_COMPONENTS = 16
_MAX_PATH_CHARS = 1024
_COMPONENT = re.compile(r"^[A-Za-z0-9._-]+$")

_GUARD_HEAD = """set -eu
root=$1
rel=$2
cur=$root
IFS=/
set -f
for part in $rel; do
  if [ -z "$part" ] || [ "$part" = "." ] || [ "$part" = ".." ]; then
    echo "invalid path component" >&2
    exit 6
  fi
  cur=$cur/$part
  if [ -L "$cur" ]; then
    echo "symlink traversal is not allowed" >&2
    exit 7
  fi
done
set +f
unset IFS
"""

LIST_SCRIPT = (
    _GUARD_HEAD
    + """
if [ ! -d "$cur" ]; then echo "not a directory" >&2; exit 8; fi
find -- "$cur" -mindepth 1 -maxdepth 1 -printf '%y\\t%s\\t%f\\n' | sort
"""
)

READ_SCRIPT = (
    _GUARD_HEAD
    + """
if [ ! -f "$cur" ]; then echo "not a regular file" >&2; exit 8; fi
if [ -L "$cur" ]; then echo "symlink traversal is not allowed" >&2; exit 7; fi
size=$(wc -c < "$cur")
if [ "$size" -gt "$3" ]; then echo "file is $size bytes, above the $3-byte limit" >&2; exit 9; fi
limit=$(( $3 + 1 ))
head -c "$limit" < "$cur" | base64
"""
)

RUN_SCRIPT = """set -u
timeout_sec=$1
half_limit=$2
cmd=$3
timeout_marker=$4
cap=$((half_limit + 1))
tmp=$(mktemp -d /tmp/tb2-run.XXXXXX)
cleanup() {
  rm -rf "$tmp"
}
trap cleanup EXIT INT TERM
mkfifo "$tmp/out" "$tmp/err"
{ head -c "$cap" > "$tmp/out.cap"; cat >/dev/null; } < "$tmp/out" &
pid_out=$!
{ head -c "$cap" > "$tmp/err.cap"; cat >/dev/null; } < "$tmp/err" &
pid_err=$!
timed_out=0
if command -v timeout >/dev/null 2>&1; then
  timeout -k 2 "$timeout_sec" sh -c 'sh -c "$1" tb2_inner; rc=$?; printf "%s\n" "$rc" > "$2"; exit "$rc"' tb2_timeout "$cmd" "$tmp/rc" > "$tmp/out" 2> "$tmp/err"
  rc=$?
  wait "$pid_out" 2>/dev/null || true
  wait "$pid_err" 2>/dev/null || true
  if [ ! -s "$tmp/rc" ] && { [ "$rc" -eq 124 ] || [ "$rc" -eq 137 ] || [ "$rc" -eq 143 ]; }; then
    timed_out=1
  fi
else
  set -m
  sh -c "$cmd" > "$tmp/out" 2> "$tmp/err" &
  cmd_pid=$!
  set +m
  (
    sleep "$timeout_sec" &
    spid=$!
    trap 'kill "$spid" 2>/dev/null || true; exit 0' TERM INT
    wait "$spid" 2>/dev/null || true
    printf '1\n' > "$tmp/timed_out"
    kill -TERM -"$cmd_pid" 2>/dev/null || kill -TERM "$cmd_pid" 2>/dev/null || true
    grace=2
    while [ "$grace" -gt 0 ]; do
      if ! kill -0 -"$cmd_pid" 2>/dev/null && ! kill -0 "$cmd_pid" 2>/dev/null; then
        exit 0
      fi
      sleep 1 &
      kpid=$!
      trap 'kill "$kpid" 2>/dev/null || true; exit 0' TERM INT
      wait "$kpid" 2>/dev/null || true
      grace=$((grace - 1))
    done
    kill -KILL -"$cmd_pid" 2>/dev/null || kill -KILL "$cmd_pid" 2>/dev/null || true
  ) &
  watcher=$!
  wait "$cmd_pid"
  rc=$?
  wait "$pid_out" 2>/dev/null || true
  wait "$pid_err" 2>/dev/null || true
  if [ -f "$tmp/timed_out" ]; then
    timed_out=1
    wait "$watcher" 2>/dev/null || true
  else
    kill "$watcher" 2>/dev/null || true
    wait "$watcher" 2>/dev/null || true
  fi
fi
cat "$tmp/out.cap"
cat "$tmp/err.cap" >&2
if [ "$timed_out" -eq 1 ]; then
  printf '\n%s\n' "$timeout_marker" >&2
fi
exit "$rc"
"""

WRITE_SCRIPT = (
    _GUARD_HEAD
    + """
parent=$(dirname -- "$cur")
mkdir -p -- "$parent"
if [ -L "$cur" ]; then echo "symlink traversal is not allowed" >&2; exit 7; fi
if [ -e "$cur" ] && [ ! -f "$cur" ]; then echo "not a regular file" >&2; exit 8; fi
install -m 600 -- "$3" "$cur"
"""
)


class ToolError(Exception):
    """Diagnosable tool failure returned to the model."""


class RemoteOps(Protocol):
    async def list(self, relative: str, *, timeout: int) -> str: ...

    async def read(self, relative: str, *, max_bytes: int, timeout: int) -> bytes: ...

    async def write(self, relative: str, data: bytes, *, timeout: int) -> None: ...

    async def run(self, command: str, *, timeout: int) -> object: ...


def validate_relative(path: object, *, allow_root: bool = False) -> list[str]:
    if not isinstance(path, str) or not path.strip():
        raise ToolError("path must be a non-empty relative path")
    if len(path) > _MAX_PATH_CHARS:
        raise ToolError("path is too long")
    if path.startswith(("/", "\\", "-")):
        raise ToolError("absolute paths and option-like paths are not allowed")
    parts: list[str] = []
    for part in path.split("/"):
        if part in ("", "."):
            continue
        if part == "..":
            raise ToolError("path traversal outside /app is not allowed")
        if not _COMPONENT.fullmatch(part):
            raise ToolError(
                "path components may only contain letters, digits, '.', '_' and '-'"
            )
        parts.append(part)
    if not parts and not allow_root:
        raise ToolError("path must name a file under /app")
    if len(parts) > _MAX_COMPONENTS:
        raise ToolError("path has too many components")
    return parts


class ShellRemoteOps:
    """Production implementation over one trial environment."""

    def __init__(self, environment, *, root: str = DEFAULT_ROOT) -> None:
        self.environment = environment
        self.root = root
        self.upload_dir = f"/tmp/tb2-{uuid.uuid4().hex}"
        self._prepared = False

    async def _prepare(self, timeout: int) -> None:
        if self._prepared:
            return
        result = await self.environment.exec(
            f"mkdir -p -m 700 -- {shlex.quote(self.upload_dir)}",
            timeout_sec=timeout,
        )
        if result.return_code != 0:
            raise ToolError("cannot prepare the trial upload directory")
        self._prepared = True

    async def _exec(self, script: str, args: Sequence[str], timeout: int) -> object:
        command = " ".join(
            ["sh", "-c", shlex.quote(script), "tb2", *map(shlex.quote, args)]
        )
        return await self.environment.exec(command, timeout_sec=timeout)

    async def list(self, relative: str, *, timeout: int) -> str:
        result = await self._exec(LIST_SCRIPT, [self.root, relative], timeout)
        if result.return_code != 0:
            raise ToolError(_stderr(result) or "cannot list directory")
        return result.stdout or ""

    async def read(self, relative: str, *, max_bytes: int, timeout: int) -> bytes:
        result = await self._exec(
            READ_SCRIPT, [self.root, relative, str(max_bytes)], timeout
        )
        if result.return_code != 0:
            raise ToolError(_stderr(result) or "cannot read file")
        try:
            data = base64.b64decode(result.stdout or "", validate=False)
        except Exception as exc:
            raise ToolError("cannot decode file bytes") from exc
        if len(data) > max_bytes:
            raise ToolError(f"file is above the {max_bytes}-byte limit")
        return data

    async def write(self, relative: str, data: bytes, *, timeout: int) -> None:
        await self._prepare(timeout)
        remote_temp = f"{self.upload_dir}/{uuid.uuid4().hex}.data"
        with tempfile.NamedTemporaryFile(delete=False) as handle:
            handle.write(data)
            local_path = handle.name
        try:
            await self.environment.upload_file(local_path, remote_temp)
            result = await self._exec(
                WRITE_SCRIPT, [self.root, relative, remote_temp], timeout
            )
            if result.return_code != 0:
                raise ToolError(_stderr(result) or "cannot write file")
        finally:
            try:
                os.unlink(local_path)
            except OSError:
                pass
            await self.environment.exec(
                f"rm -f -- {shlex.quote(remote_temp)}", timeout_sec=timeout
            )

    async def run(self, command: str, *, timeout: int) -> object:
        half_limit = MAX_COMMAND_OUTPUT // 2
        timeout_marker = f"__tb2_timeout_{uuid.uuid4().hex}__"
        wrapped = " ".join(
            [
                "sh",
                "-c",
                shlex.quote(RUN_SCRIPT),
                "tb2",
                shlex.quote(str(int(timeout))),
                shlex.quote(str(half_limit)),
                shlex.quote(command),
                shlex.quote(timeout_marker),
            ]
        )
        result = await self.environment.exec(
            wrapped, cwd=self.root, timeout_sec=int(timeout) + 5
        )
        stderr = str(getattr(result, "stderr", "") or "")
        if timeout_marker in stderr:
            raise TimeoutError("command timed out")
        return result


def _stderr(result: object) -> str:
    return str(getattr(result, "stderr", "") or "").strip()


def _clip(text: str, *, half: bool = False) -> str:
    limit = MAX_COMMAND_OUTPUT // 2 if half else MAX_COMMAND_OUTPUT
    encoded = text.encode("utf-8")
    if len(encoded) <= limit:
        return text
    marker = "\n[output truncated by harness]"
    marker_bytes = marker.encode("utf-8")
    if limit <= len(marker_bytes):
        return marker_bytes[:limit].decode("utf-8", errors="ignore")
    budget = limit - len(marker_bytes)
    prefix = encoded[:budget].decode("utf-8", errors="ignore")
    return prefix + marker


class TrialWorkspaceProvider:
    """The workspace tools bound to one trial environment.

    ``list_files``/``read_file``/``write_file`` are the product bridge contract.
    The standalone benchmark may additionally enable ``run_command`` for tasks
    that require executing Python or shell; the product bridge leaves it off.
    """

    def __init__(
        self,
        environment,
        *,
        root: str = DEFAULT_ROOT,
        max_bytes: int = MAX_FILE_BYTES,
        call_timeout: int = 30,
        enable_command: bool = False,
        ops: RemoteOps | None = None,
    ) -> None:
        self.environment = environment
        self.root = root
        self.max_bytes = int(max_bytes)
        self.call_timeout = int(call_timeout)
        self.enable_command = bool(enable_command)
        self.ops = ops or ShellRemoteOps(environment, root=root)
        self.serial = asyncio.Lock()

    async def tools(self) -> Sequence[ToolSpec]:
        specs = [
            ToolSpec(
                name="list_files",
                description="List entries directly inside /app.",
                parameters={
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "description": "Relative directory"}
                    },
                    "additionalProperties": False,
                },
            ),
            ToolSpec(
                name="read_file",
                description="Read a UTF-8 file under /app (at most 256 KiB).",
                parameters={
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "description": "Relative file path"}
                    },
                    "required": ["path"],
                    "additionalProperties": False,
                },
            ),
            ToolSpec(
                name="write_file",
                description=(
                    "Write UTF-8 text to a file under /app (at most 256 KiB). "
                    "The content is rejected before an existing file is changed."
                ),
                parameters={
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "description": "Relative file path"},
                        "text": {"type": "string", "description": "Full file content"},
                    },
                    "required": ["path", "text"],
                    "additionalProperties": False,
                },
            ),
        ]
        if self.enable_command:
            specs.append(
                ToolSpec(
                    name="run_command",
                    description=(
                        "Run a shell command inside /app. The command may create "
                        "or modify files and run Python; network access is not "
                        "guaranteed. Output is limited to 256 KiB."
                    ),
                    parameters={
                        "type": "object",
                        "properties": {
                            "command": {
                                "type": "string",
                                "description": "Shell command line to execute in /app",
                            }
                        },
                        "required": ["command"],
                        "additionalProperties": False,
                    },
                )
            )
        return specs

    def _timeout(self, context: ToolContext, limit: int | None = None) -> int:
        cap = self.call_timeout if limit is None else int(limit)
        if context.deadline_at is None:
            return cap
        remaining = context.deadline_at - time.time()
        if remaining <= 0:
            raise ToolError("the agent deadline has passed")
        return max(1, min(cap, int(remaining)))

    async def execute(self, call: ToolCall, context: ToolContext) -> ToolResult:
        arguments = call.parsed_arguments()
        try:
            async with self.serial:
                limit = (
                    COMMAND_TIMEOUT_SECONDS
                    if call.name == "run_command"
                    else self.call_timeout
                )
                timeout = self._timeout(context, limit)
                text = await self._run(call.name, arguments, timeout)
        except ToolError as exc:
            content = json.dumps({"error": str(exc)}, ensure_ascii=False)
            return ToolResult(
                model_content=content, display_content=content, is_error=True
            )
        except TimeoutError:
            content = json.dumps({"error": "tool execution timed out"})
            return ToolResult(
                model_content=content, display_content=content, is_error=True
            )
        return ToolResult(model_content=text, display_content=text)

    async def _run(self, name: str, arguments: dict, timeout: int) -> str:
        if name == "list_files":
            parts = validate_relative(arguments.get("path", "."), allow_root=True)
            listing = await self.ops.list("/".join(parts), timeout=timeout)
            entries = []
            for line in listing.splitlines():
                kind, _, rest = line.partition("\t")
                size, _, entry = rest.partition("\t")
                if kind == "d":
                    entries.append({"name": entry, "kind": "dir", "size": None})
                elif kind == "f":
                    entries.append(
                        {
                            "name": entry,
                            "kind": "file",
                            "size": int(size) if size.isdigit() else None,
                        }
                    )
                else:
                    entries.append({"name": entry, "kind": "other", "size": None})
            return json.dumps(
                {"path": "/".join(parts) or ".", "entries": entries},
                ensure_ascii=False,
            )
        if name == "read_file":
            parts = validate_relative(arguments.get("path"))
            data = await self.ops.read(
                "/".join(parts), max_bytes=self.max_bytes, timeout=timeout
            )
            try:
                return data.decode("utf-8")
            except UnicodeDecodeError as exc:
                raise ToolError("file is not valid UTF-8 text") from exc
        if name == "run_command":
            if not self.enable_command:
                raise ToolError("run_command is not enabled for this agent")
            command = arguments.get("command")
            if not isinstance(command, str) or not command.strip():
                raise ToolError("command must be a non-empty string")
            if len(command) > 64 * 1024:
                raise ToolError("command is too long")
            result = await self.ops.run(command, timeout=timeout)
            stdout = _clip(str(getattr(result, "stdout", "") or ""), half=True)
            stderr = _clip(str(getattr(result, "stderr", "") or ""), half=True)
            return json.dumps(
                {
                    "exit_code": int(getattr(result, "return_code", -1)),
                    "stdout": stdout,
                    "stderr": stderr,
                },
                ensure_ascii=False,
            )
        if name == "write_file":
            parts = validate_relative(arguments.get("path"))
            text = arguments.get("text")
            if not isinstance(text, str):
                raise ToolError("text must be a string")
            payload = text.encode("utf-8")
            if len(payload) > self.max_bytes:
                raise ToolError(
                    f"content is {len(payload)} bytes, above the "
                    f"{self.max_bytes}-byte limit"
                )
            relative = "/".join(parts)
            await self.ops.write(relative, payload, timeout=timeout)
            digest = hashlib.sha256(payload).hexdigest()
            return json.dumps(
                {"path": relative, "bytes": len(payload), "sha256": digest}
            )
        raise ToolError(f"unknown tool {name!r}")


__all__ = [
    "MAX_FILE_BYTES",
    "RemoteOps",
    "ShellRemoteOps",
    "ToolError",
    "TrialWorkspaceProvider",
    "validate_relative",
]
