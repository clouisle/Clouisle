"""Local runtime helpers: checkpoint storage and JSON codec.

The file store is deliberately small and crash-aware:

- one JSON file per run id, owner-only directory (0700) and files (0600),
- writes go to a same-directory temporary file then ``os.replace``,
- ``load``/``consume`` take an exclusive ``flock`` on a per-run lock file, so
  two processes cannot both observe the same waiting record,
- ``consume`` renames the waiting file away before returning True, so a
  consumed checkpoint cannot be replayed,
- unconsumed checkpoints are never deleted automatically.

This store promises crash-safe resumption for the local CLI. It does not claim
exactly-once delivery for arbitrary tool side effects: a crash after a tool
ran but before its result is consumed is the caller's decision to make.
"""

from __future__ import annotations

import json
import os
import re
import stat
import uuid
from collections.abc import Mapping
from enum import Enum
from pathlib import Path
from typing import Any

from .errors import CheckpointError
from .types import (
    Checkpoint,
    ContentPart,
    JsonValue,
    Message,
    PauseKind,
    ToolCall,
    ToolPause,
)

_SAFE_RUN_ID = re.compile(r"^[A-Za-z0-9._-]{1,128}$")


def _require_run_id(run_id: str) -> str:
    if not isinstance(run_id, str) or not _SAFE_RUN_ID.fullmatch(run_id):
        raise CheckpointError("run id is not a safe file name")
    return run_id


def _enum(value: object) -> object:
    return value.value if isinstance(value, Enum) else value


def _tool_call_dict(call: ToolCall) -> dict[str, JsonValue]:
    payload: dict[str, JsonValue] = {
        "id": call.id,
        "name": call.name,
        "arguments": call.arguments,
    }
    if call.provider_id is not None:
        payload["provider_id"] = call.provider_id
    if call.thought_signature is not None:
        payload["thought_signature"] = call.thought_signature
    return payload


def _content_part_dict(part: ContentPart) -> dict[str, JsonValue]:
    payload: dict[str, JsonValue] = {"type": part.type}
    for field in ("text", "image", "video", "audio", "file"):
        value = getattr(part, field)
        if value is not None:
            payload[field] = dict(value) if isinstance(value, Mapping) else value
    return payload


def _message_dict(message: Message) -> dict[str, JsonValue]:
    content: JsonValue
    if isinstance(message.content, str) or message.content is None:
        content = message.content
    else:
        content = [_content_part_dict(part) for part in message.content]
    payload: dict[str, JsonValue] = {"role": message.role, "content": content}
    if message.reasoning_content is not None:
        payload["reasoning_content"] = message.reasoning_content
    if message.name is not None:
        payload["name"] = message.name
    if message.tool_call_id is not None:
        payload["tool_call_id"] = message.tool_call_id
    if message.tool_calls is not None:
        payload["tool_calls"] = [_tool_call_dict(call) for call in message.tool_calls]
    if message.provider_parts is not None:
        payload["provider_parts"] = [
            dict(part) if isinstance(part, Mapping) else part
            for part in message.provider_parts
        ]
    return payload


def checkpoint_to_dict(checkpoint: Checkpoint) -> dict[str, JsonValue]:
    payload: dict[str, JsonValue] = {
        "schema_version": checkpoint.schema_version,
        "run_id": checkpoint.run_id,
        "iteration": checkpoint.iteration,
        "messages": [_message_dict(message) for message in checkpoint.messages],
        "pending_tool_call": _tool_call_dict(checkpoint.pending_tool_call),
        "pending_pause": {
            "kind": checkpoint.pending_pause.kind.value,
            "input": dict(checkpoint.pending_pause.input),
        },
        "remaining_tool_calls": [
            _tool_call_dict(call) for call in checkpoint.remaining_tool_calls
        ],
        "visible_tool_names": list(checkpoint.visible_tool_names),
        "plugin_ids": list(checkpoint.plugin_ids),
        "output_truncated": checkpoint.output_truncated,
    }
    if checkpoint.tool_routes:
        payload["tool_routes"] = {
            str(name): int(index) for name, index in checkpoint.tool_routes.items()
        }
    return payload


def _parse_tool_call(value: object) -> ToolCall:
    if not isinstance(value, Mapping):
        raise CheckpointError("checkpoint tool call is invalid")
    call_id = value.get("id")
    name = value.get("name")
    arguments = value.get("arguments", "{}")
    if not isinstance(call_id, str) or not isinstance(name, str):
        raise CheckpointError("checkpoint tool call is invalid")
    if isinstance(arguments, Mapping):
        arguments = json.dumps(arguments)
    if not isinstance(arguments, str):
        raise CheckpointError("checkpoint tool arguments are invalid")
    metadata: dict[str, str] = {}
    for field in ("provider_id", "thought_signature"):
        raw = value.get(field)
        if raw is None:
            continue
        if not isinstance(raw, str):
            raise CheckpointError("checkpoint tool call metadata is invalid")
        metadata[field] = raw
    return ToolCall(id=call_id, name=name, arguments=arguments, **metadata)


def _parse_message(value: object) -> Message:
    if not isinstance(value, Mapping):
        raise CheckpointError("checkpoint message is invalid")
    role = value.get("role")
    if role not in ("system", "user", "assistant", "tool"):
        raise CheckpointError("checkpoint message role is invalid")
    content = value.get("content")
    if isinstance(content, list):
        parts: list[ContentPart] = []
        for raw in content:
            if not isinstance(raw, Mapping):
                raise CheckpointError("checkpoint content part is invalid")
            part_type = raw.get("type")
            if part_type not in ("text", "image", "video", "audio", "file"):
                raise CheckpointError("checkpoint content part type is invalid")
            parts.append(
                ContentPart(
                    type=part_type,
                    text=raw.get("text"),
                    image=raw.get("image"),
                    video=raw.get("video"),
                    audio=raw.get("audio"),
                    file=raw.get("file"),
                )
            )
        content = parts
    elif content is not None and not isinstance(content, str):
        raise CheckpointError("checkpoint message content is invalid")
    raw_calls = value.get("tool_calls")
    tool_calls = (
        [_parse_tool_call(call) for call in raw_calls]
        if isinstance(raw_calls, list)
        else None
    )
    raw_provider_parts = value.get("provider_parts")
    provider_parts: list[Mapping[str, Any]] | None = None
    if raw_provider_parts is not None:
        if not isinstance(raw_provider_parts, list) or not all(
            isinstance(part, Mapping) for part in raw_provider_parts
        ):
            raise CheckpointError("checkpoint provider_parts is invalid")
        provider_parts = [dict(part) for part in raw_provider_parts]
    return Message(
        role=role,
        content=content,
        reasoning_content=value.get("reasoning_content"),
        name=value.get("name"),
        tool_call_id=value.get("tool_call_id"),
        tool_calls=tool_calls,
        provider_parts=provider_parts,
    )


def checkpoint_from_dict(data: Mapping[str, Any]) -> Checkpoint:
    if not isinstance(data, Mapping):
        raise CheckpointError("checkpoint is not an object")
    try:
        schema_version = int(data["schema_version"])
        run_id = str(data["run_id"])
        iteration = int(data["iteration"])
    except (KeyError, TypeError, ValueError) as exc:
        raise CheckpointError("checkpoint header is invalid") from exc
    raw_messages = data.get("messages")
    if not isinstance(raw_messages, list):
        raise CheckpointError("checkpoint messages are invalid")
    pause = data.get("pending_pause")
    if not isinstance(pause, Mapping):
        raise CheckpointError("checkpoint pause is invalid")
    try:
        kind = PauseKind(pause.get("kind"))
    except ValueError as exc:
        raise CheckpointError("checkpoint pause kind is invalid") from exc
    pause_input = pause.get("input", {})
    if not isinstance(pause_input, Mapping):
        raise CheckpointError("checkpoint pause input is invalid")
    raw_remaining = data.get("remaining_tool_calls")
    if raw_remaining is None:
        remaining: list[object] = []
    elif isinstance(raw_remaining, list):
        remaining = raw_remaining
    else:
        raise CheckpointError("checkpoint remaining_tool_calls is invalid")
    raw_names = data.get("visible_tool_names")
    if raw_names is None:
        names: list[object] = []
    elif isinstance(raw_names, list):
        names = raw_names
    else:
        raise CheckpointError("checkpoint visible_tool_names is invalid")
    raw_plugins = data.get("plugin_ids")
    if raw_plugins is None:
        plugin_ids: list[object] = []
    elif isinstance(raw_plugins, list):
        plugin_ids = raw_plugins
    else:
        raise CheckpointError("checkpoint plugin_ids is invalid")
    if not all(isinstance(item, str) for item in [*names, *plugin_ids]):
        raise CheckpointError("checkpoint identities are invalid")
    raw_routes = data.get("tool_routes")
    tool_routes: dict[str, int] = {}
    if raw_routes is not None:
        if not isinstance(raw_routes, Mapping):
            raise CheckpointError("checkpoint tool_routes is invalid")
        for key, value in raw_routes.items():
            if (
                not isinstance(key, str)
                or isinstance(value, bool)
                or not isinstance(value, int)
                or value < 0
            ):
                raise CheckpointError("checkpoint tool_routes is invalid")
            tool_routes[key] = value
    raw_output_truncated = data.get("output_truncated", False)
    if not isinstance(raw_output_truncated, bool):
        raise CheckpointError("checkpoint output_truncated is invalid")
    return Checkpoint(
        schema_version=schema_version,
        run_id=run_id,
        iteration=iteration,
        messages=[_parse_message(item) for item in raw_messages],
        pending_tool_call=_parse_tool_call(data.get("pending_tool_call")),
        pending_pause=ToolPause(kind=kind, input=dict(pause_input)),
        remaining_tool_calls=[_parse_tool_call(item) for item in remaining],
        visible_tool_names=tuple(names),
        plugin_ids=tuple(plugin_ids),
        tool_routes=tool_routes,
        output_truncated=raw_output_truncated,
    )


_DIR_FLAGS = (
    os.O_RDONLY
    | getattr(os, "O_DIRECTORY", 0)
    | getattr(os, "O_NOFOLLOW", 0)
    | getattr(os, "O_CLOEXEC", 0)
)
_NOFOLLOW_FLAGS = getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0)


def _supports_dir_fd() -> bool:
    return (
        hasattr(os, "O_DIRECTORY")
        and hasattr(os, "O_NOFOLLOW")
        and hasattr(os, "fchmod")
        and os.open in os.supports_dir_fd
        and os.stat in os.supports_dir_fd
        and os.rename in os.supports_dir_fd
        and os.unlink in os.supports_dir_fd
    )


class _FileLock:
    """Exclusive advisory lock on a per-run lock file (POSIX ``flock``)."""

    def __init__(self, dir_fd: int, lock_name: str) -> None:
        self._dir_fd = dir_fd
        self._lock_name = lock_name
        self._fd: int | None = None

    def __enter__(self) -> "_FileLock":
        import fcntl

        fd = os.open(
            self._lock_name,
            os.O_CREAT | os.O_RDWR | _NOFOLLOW_FLAGS,
            0o600,
            dir_fd=self._dir_fd,
        )
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode):
                raise CheckpointError("checkpoint lock entry is not a regular file")
            fcntl.flock(fd, fcntl.LOCK_EX)
        except BaseException:
            os.close(fd)
            raise
        self._fd = fd
        return self

    def __exit__(self, *_exc: object) -> None:
        import fcntl

        if self._fd is not None:
            try:
                fcntl.flock(self._fd, fcntl.LOCK_UN)
            finally:
                os.close(self._fd)
                self._fd = None


def _read_fd_text(fd: int) -> str:
    with os.fdopen(fd, "rb") as handle:
        return handle.read().decode("utf-8")


def _canonical_checkpoint_json(checkpoint: Checkpoint) -> str:
    return json.dumps(
        checkpoint_to_dict(checkpoint),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )


class FileCheckpointStore:
    """Owner-only directory of JSON waiting checkpoints."""

    def __init__(self, directory: str | os.PathLike[str]) -> None:
        if not _supports_dir_fd():
            raise CheckpointError(
                "safe directory-descriptor checkpoint storage is unavailable on this platform"
            )
        self.directory = Path(directory).expanduser()
        self._dir_fd: int | None = None
        try:
            self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
            fd = os.open(self.directory, _DIR_FLAGS)
        except OSError as exc:
            raise CheckpointError(
                f"checkpoint directory {self.directory} cannot be opened safely"
            ) from exc
        try:
            try:
                info = os.fstat(fd)
            except OSError as exc:
                raise CheckpointError(
                    f"checkpoint directory {self.directory} cannot be inspected"
                ) from exc
            if not stat.S_ISDIR(info.st_mode):
                raise CheckpointError(
                    f"checkpoint path {self.directory} must be a real directory"
                )
            if hasattr(os, "geteuid") and info.st_uid != os.geteuid():
                raise CheckpointError(
                    f"checkpoint directory {self.directory} is not owned by the current user"
                )
            try:
                os.fchmod(fd, 0o700)
                after = os.fstat(fd)
            except OSError as exc:
                raise CheckpointError(
                    f"checkpoint directory {self.directory} cannot be made owner-only"
                ) from exc
            if stat.S_IMODE(after.st_mode) & 0o077:
                raise CheckpointError(
                    f"checkpoint directory {self.directory} allows group/other access"
                )
        except BaseException:
            os.close(fd)
            raise
        self._dir_fd = fd

    def close(self) -> None:
        fd = getattr(self, "_dir_fd", None)
        if fd is not None:
            self._dir_fd = None
            os.close(fd)

    def __del__(self) -> None:
        self.close()

    def _require_dir_fd(self) -> int:
        if self._dir_fd is None:
            raise CheckpointError("checkpoint store is closed")
        return self._dir_fd

    @staticmethod
    def _state_name(run_id: str) -> str:
        return f"{_require_run_id(run_id)}.json"

    @staticmethod
    def _lock_name(run_id: str) -> str:
        return f"{_require_run_id(run_id)}.lock"

    @staticmethod
    def _consumed_name(run_id: str) -> str:
        return f"{_require_run_id(run_id)}.consumed"

    async def save(self, checkpoint: Checkpoint) -> None:
        dir_fd = self._require_dir_fd()
        state_name = self._state_name(checkpoint.run_id)
        temp_name = f".{checkpoint.run_id}.{uuid.uuid4().hex}.tmp"
        payload = json.dumps(checkpoint_to_dict(checkpoint), ensure_ascii=False).encode(
            "utf-8"
        )
        with _FileLock(dir_fd, self._lock_name(checkpoint.run_id)):
            fd = os.open(
                temp_name,
                os.O_WRONLY | os.O_CREAT | os.O_EXCL | _NOFOLLOW_FLAGS,
                0o600,
                dir_fd=dir_fd,
            )
            try:
                try:
                    os.fchmod(fd, 0o600)
                    with os.fdopen(fd, "wb") as handle:
                        fd = -1
                        handle.write(payload)
                        handle.flush()
                        os.fsync(handle.fileno())
                finally:
                    if fd >= 0:
                        os.close(fd)
                os.rename(temp_name, state_name, src_dir_fd=dir_fd, dst_dir_fd=dir_fd)
                os.fsync(dir_fd)
            except BaseException:
                try:
                    os.unlink(temp_name, dir_fd=dir_fd)
                except OSError:
                    pass
                raise

    def _read_state_checkpoint(self, dir_fd: int, run_id: str) -> Checkpoint | None:
        state_name = self._state_name(run_id)
        try:
            fd = os.open(state_name, os.O_RDONLY | _NOFOLLOW_FLAGS, dir_fd=dir_fd)
        except FileNotFoundError:
            return None
        except OSError as exc:
            raise CheckpointError(f"checkpoint for run {run_id} is unreadable") from exc
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode):
                raise CheckpointError(
                    f"checkpoint for run {run_id} is not a regular file"
                )
            raw_fd = fd
            fd = -1
            text = _read_fd_text(raw_fd)
        except CheckpointError:
            raise
        except (OSError, UnicodeDecodeError) as exc:
            raise CheckpointError(f"checkpoint for run {run_id} is unreadable") from exc
        finally:
            if fd >= 0:
                os.close(fd)
        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            raise CheckpointError(f"checkpoint for run {run_id} is unreadable") from exc
        checkpoint = checkpoint_from_dict(data)
        if checkpoint.run_id != run_id:
            raise CheckpointError("checkpoint belongs to a different run")
        return checkpoint

    async def load(self, run_id: str) -> Checkpoint | None:
        dir_fd = self._require_dir_fd()
        with _FileLock(dir_fd, self._lock_name(run_id)):
            return self._read_state_checkpoint(dir_fd, run_id)

    async def consume(
        self,
        run_id: str,
        pending_tool_call_id: str,
        *,
        expected_checkpoint: Checkpoint | None = None,
    ) -> bool:
        dir_fd = self._require_dir_fd()
        state_name = self._state_name(run_id)
        with _FileLock(dir_fd, self._lock_name(run_id)):
            checkpoint = self._read_state_checkpoint(dir_fd, run_id)
            if checkpoint is None:
                return False
            if (
                checkpoint.run_id != run_id
                or checkpoint.pending_tool_call.id != pending_tool_call_id
            ):
                return False
            if expected_checkpoint is not None and _canonical_checkpoint_json(
                checkpoint
            ) != _canonical_checkpoint_json(expected_checkpoint):
                return False
            os.rename(
                state_name,
                self._consumed_name(run_id),
                src_dir_fd=dir_fd,
                dst_dir_fd=dir_fd,
            )
            os.fsync(dir_fd)
            return True


__all__ = [
    "FileCheckpointStore",
    "checkpoint_from_dict",
    "checkpoint_to_dict",
]
