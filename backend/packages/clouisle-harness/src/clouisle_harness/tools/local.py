"""Built-in local workspace tools.

The provider only ever touches the directory the caller explicitly authorized
on the command line. Every path is relative, opened component-by-component
with a directory file descriptor and ``O_NOFOLLOW``, and the final component is
opened without following links. Absolute paths, ``..`` traversal, symlinks and
non-regular files are rejected with a diagnosable tool error. The size cap is
256 KiB per read/write; an oversized write fails before the file is opened, so
a rejected write never truncates existing content.

Platforms without safe directory-descriptor primitives refuse to expose the
tools instead of falling back to a racy ``resolve()``-then-open sequence.
Absent targets are published atomically via ``linkat`` (no-replace); existing
targets are serialized among ``LocalWorkspaceProvider`` writers with an
advisory ``flock`` and revalidated for inode, mode, ownership, mtime, ctime and
size before ``renameat``. Concurrent writes by external processes that do not
participate in advisory locking are outside standard POSIX atomic-replace
guarantees.
"""

from __future__ import annotations

import errno
import hashlib
import json
import os
import stat
import uuid
from collections.abc import Sequence
from pathlib import Path

try:
    import fcntl
except ImportError:  # pragma: no cover - non-POSIX
    fcntl = None  # type: ignore[assignment]

from ..errors import ConfigurationError, HarnessError
from ..types import JsonValue, ToolCall, ToolContext, ToolResult, ToolSpec

MAX_FILE_BYTES = 256 * 1024
DIRECTORY_FLAGS = (
    os.O_RDONLY
    | getattr(os, "O_DIRECTORY", 0)
    | getattr(os, "O_NOFOLLOW", 0)
    | getattr(os, "O_CLOEXEC", 0)
)
FILE_READ_FLAGS = (
    os.O_RDONLY
    | getattr(os, "O_NOFOLLOW", 0)
    | getattr(os, "O_NONBLOCK", 0)
    | getattr(os, "O_CLOEXEC", 0)
)
FILE_WRITE_FLAGS = (
    os.O_WRONLY
    | os.O_CREAT
    | os.O_EXCL
    | getattr(os, "O_NOFOLLOW", 0)
    | getattr(os, "O_NONBLOCK", 0)
    | getattr(os, "O_CLOEXEC", 0)
)


def _platform_is_safe() -> bool:
    return (
        hasattr(os, "O_NOFOLLOW")
        and hasattr(os, "O_DIRECTORY")
        and all(
            op in os.supports_dir_fd
            for op in (os.open, os.stat, os.rename, os.unlink, os.mkdir, os.rmdir)
        )
        and os.listdir in os.supports_fd
        and os.stat in os.supports_follow_symlinks
    )


class _ToolError(HarnessError):
    """A diagnosable tool-level failure (returned to the model, not raised)."""


def _normalize_relative(path: object, *, allow_root: bool = False) -> list[str]:
    if not isinstance(path, str) or not path.strip():
        raise _ToolError("path must be a non-empty relative path")
    if path.startswith(("/", "\\")) or ":" in path.split("/", 1)[0]:
        raise _ToolError("absolute paths are not allowed")
    parts: list[str] = []
    for part in path.replace("\\", "/").split("/"):
        if part in ("", "."):
            continue
        if part == "..":
            raise _ToolError("path traversal outside the workspace is not allowed")
        if part.startswith("~"):
            raise _ToolError("home-directory paths are not allowed")
        parts.append(part)
    if not parts and not allow_root:
        raise _ToolError("path must name a workspace entry")
    return parts


class LocalWorkspaceProvider:
    """A tool provider confined to one authorized workspace directory."""

    def __init__(
        self,
        workspace: str | os.PathLike[str],
        *,
        max_file_bytes: int = MAX_FILE_BYTES,
    ) -> None:
        if not _platform_is_safe():
            raise ConfigurationError(
                "safe directory-descriptor file access is unavailable on this "
                "platform; the local workspace tools are disabled"
            )
        root = Path(workspace).expanduser()
        if not root.is_dir():
            raise ConfigurationError(f"workspace {root} is not a directory")
        self.root = root
        self.max_file_bytes = int(max_file_bytes)
        try:
            self._root_fd = os.open(root, DIRECTORY_FLAGS)
        except OSError as exc:
            raise ConfigurationError(f"cannot open workspace {root}: {exc}") from exc
        self._root_stat = os.fstat(self._root_fd)

    @property
    def root_identity(self) -> tuple[int, int]:
        """Filesystem device and inode of the opened workspace directory."""
        return (self._root_stat.st_dev, self._root_stat.st_ino)

    def close(self) -> None:
        fd = self._root_fd
        if fd >= 0:
            self._root_fd = -1
            os.close(fd)

    def __enter__(self) -> LocalWorkspaceProvider:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    # ------------------------------------------------------------------ dirs
    def _open_dir(self, parts: Sequence[str]) -> int:
        if self._root_fd < 0:
            raise _ToolError("workspace provider is closed")
        fd = os.dup(self._root_fd)
        try:
            for part in parts:
                next_fd = os.open(part, DIRECTORY_FLAGS, dir_fd=fd)
                os.close(fd)
                fd = next_fd
        except OSError as exc:
            os.close(fd)
            if exc.errno in (errno.ELOOP, errno.ENOTDIR, errno.ENOENT):
                raise _ToolError(
                    f"path component is missing, not a directory or a symlink: {exc.strerror}"
                ) from exc
            raise _ToolError(f"cannot open directory: {exc.strerror}") from exc
        return fd

    def _open_or_create_dir(self, parts: Sequence[str]) -> int:
        if self._root_fd < 0:
            raise _ToolError("workspace provider is closed")
        fd = os.dup(self._root_fd)
        for part in parts:
            next_fd: int | None = None
            try:
                next_fd = os.open(part, DIRECTORY_FLAGS, dir_fd=fd)
            except FileNotFoundError:
                try:
                    os.mkdir(part, 0o700, dir_fd=fd)
                except FileExistsError:
                    pass
                next_fd = os.open(part, DIRECTORY_FLAGS, dir_fd=fd)
            except OSError as exc:
                os.close(fd)
                if exc.errno in (errno.ELOOP, errno.ENOTDIR):
                    raise _ToolError(
                        "path component is a symlink or not a directory"
                    ) from exc
                raise _ToolError(f"cannot open directory: {exc.strerror}") from exc
            os.close(fd)
            fd = next_fd
        return fd

    def _resolve_target(self, path: object, *, create: bool = False) -> tuple[int, str]:
        parts = _normalize_relative(path)
        parent_fd = (
            self._open_or_create_dir(parts[:-1])
            if create
            else self._open_dir(parts[:-1])
        )
        return parent_fd, parts[-1]

    @staticmethod
    def _check_regular(stat_result: os.stat_result, label: str) -> None:
        if not stat.S_ISREG(stat_result.st_mode):
            raise _ToolError(f"{label} is not a regular file")

    # ---------------------------------------------------------------- tools
    async def tools(self) -> Sequence[ToolSpec]:
        return [
            ToolSpec(
                name="list_files",
                description=(
                    "List entries directly inside a workspace directory. Paths "
                    "are relative to the workspace root."
                ),
                parameters={
                    "type": "object",
                    "properties": {
                        "path": {
                            "type": "string",
                            "description": "Relative directory (default '.')",
                        }
                    },
                    "additionalProperties": False,
                },
            ),
            ToolSpec(
                name="read_file",
                description=("Read a workspace file as UTF-8 text (at most 256 KiB)."),
                parameters={
                    "type": "object",
                    "properties": {
                        "path": {
                            "type": "string",
                            "description": "Relative file path",
                        }
                    },
                    "required": ["path"],
                    "additionalProperties": False,
                },
            ),
            ToolSpec(
                name="write_file",
                description=(
                    "Write UTF-8 text to a workspace file (at most 256 KiB). "
                    "Existing content is replaced only when the new text fits."
                ),
                parameters={
                    "type": "object",
                    "properties": {
                        "path": {
                            "type": "string",
                            "description": "Relative file path",
                        },
                        "text": {
                            "type": "string",
                            "description": "Complete file content",
                        },
                    },
                    "required": ["path", "text"],
                    "additionalProperties": False,
                },
            ),
        ]

    async def execute(self, call: ToolCall, context: ToolContext) -> ToolResult:
        arguments = call.parsed_arguments()
        try:
            if call.name == "list_files":
                text = self._list_files(arguments.get("path", "."))
            elif call.name == "read_file":
                text = self._read_file(arguments.get("path"))
            elif call.name == "write_file":
                text = self._write_file(arguments.get("path"), arguments.get("text"))
            else:
                raise _ToolError(f"unknown tool {call.name!r}")
        except _ToolError as exc:
            return _error(str(exc))
        except OSError as exc:
            return _error(f"filesystem error: {exc.strerror or exc}")
        return ToolResult(model_content=text, display_content=text)

    # ------------------------------------------------------------ operations
    def _list_files(self, path: object) -> str:
        parts = _normalize_relative(path, allow_root=True)
        fd = self._open_dir(parts)
        try:
            entries: list[JsonValue] = []
            for name in sorted(os.listdir(fd)):
                try:
                    info = os.stat(name, dir_fd=fd, follow_symlinks=False)
                except OSError:
                    continue
                if stat.S_ISDIR(info.st_mode):
                    kind = "dir"
                    size = None
                elif stat.S_ISREG(info.st_mode):
                    kind = "file"
                    size = info.st_size
                elif stat.S_ISLNK(info.st_mode):
                    kind = "symlink"
                    size = None
                else:
                    kind = "other"
                    size = None
                entries.append({"name": name, "kind": kind, "size": size})
        finally:
            os.close(fd)
        return json.dumps({"path": "/".join(parts) or ".", "entries": entries})

    def _read_file(self, path: object) -> str:
        parent_fd, name = self._resolve_target(path)
        try:
            try:
                info = os.stat(name, dir_fd=parent_fd, follow_symlinks=False)
            except OSError as exc:
                raise _ToolError(
                    f"cannot read {name!r}: {exc.strerror or exc}"
                ) from exc
            if stat.S_ISLNK(info.st_mode):
                raise _ToolError("refusing to follow a symlink")
            self._check_regular(info, repr(name))
            if info.st_size > self.max_file_bytes:
                raise _ToolError(
                    f"file is {info.st_size} bytes, above the "
                    f"{self.max_file_bytes}-byte limit"
                )
            fd = os.open(name, FILE_READ_FLAGS, dir_fd=parent_fd)
            try:
                info = os.fstat(fd)
                if stat.S_ISLNK(info.st_mode):
                    raise _ToolError("refusing to follow a symlink")
                self._check_regular(info, repr(name))
                chunks: list[bytes] = []
                remaining = self.max_file_bytes + 1
                while remaining > 0:
                    chunk = os.read(fd, min(65536, remaining))
                    if not chunk:
                        break
                    chunks.append(chunk)
                    remaining -= len(chunk)
                raw = b"".join(chunks)
                if len(raw) > self.max_file_bytes:
                    raise _ToolError(
                        f"file grew above the {self.max_file_bytes}-byte limit"
                    )
            finally:
                os.close(fd)
        finally:
            os.close(parent_fd)
        try:
            return raw.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise _ToolError("file is not valid UTF-8 text") from exc

    def _write_file(self, path: object, text: object) -> str:
        if not isinstance(text, str):
            raise _ToolError("text must be a string")
        payload = text.encode("utf-8")
        if len(payload) > self.max_file_bytes:
            # Checked before any open: a rejected write never truncates.
            raise _ToolError(
                f"content is {len(payload)} bytes, above the "
                f"{self.max_file_bytes}-byte limit"
            )
        parent_fd, name = self._resolve_target(path, create=True)
        try:
            try:
                existing = os.stat(name, dir_fd=parent_fd, follow_symlinks=False)
            except FileNotFoundError:
                existing = None
            if existing is not None:
                if stat.S_ISLNK(existing.st_mode):
                    raise _ToolError("refusing to follow a symlink")
                self._check_regular(existing, repr(name))
            target_mode = (
                (stat.S_IMODE(existing.st_mode) & 0o777)
                if existing is not None
                else 0o600
            )
            # Stage inside a private owner-only subdirectory + renameat so
            # other workspace writers cannot swap the temp entry before rename,
            # hard-linked inodes are not truncated in place, and interrupted
            # writes leave existing content intact.
            stage_name = f".harness-stage-{uuid.uuid4().hex}"
            os.mkdir(stage_name, 0o700, dir_fd=parent_fd)
            stage_fd = -1
            try:
                stage_fd = os.open(stage_name, DIRECTORY_FLAGS, dir_fd=parent_fd)
                stage_info = os.fstat(stage_fd)
                if not stat.S_ISDIR(stage_info.st_mode):
                    raise _ToolError("staging entry is not a directory")
                if hasattr(os, "geteuid") and stage_info.st_uid != os.geteuid():
                    raise _ToolError(
                        "staging directory is not owned by the current user"
                    )
                os.fchmod(stage_fd, 0o700)

                temp_name = "payload"
                fd = os.open(temp_name, FILE_WRITE_FLAGS, 0o600, dir_fd=stage_fd)
                try:
                    view = memoryview(payload)
                    written_total = 0
                    while written_total < len(payload):
                        written = os.write(fd, view[written_total:])
                        if written <= 0:
                            raise _ToolError(
                                "incomplete write to temporary workspace file"
                            )
                        written_total += written
                    if existing is not None and (target_mode & 0o070):
                        staged_info = os.fstat(fd)
                        if staged_info.st_gid != existing.st_gid:
                            if not hasattr(os, "fchown"):
                                raise _ToolError("cannot preserve existing file group")
                            try:
                                os.fchown(fd, -1, existing.st_gid)
                            except OSError as exc:
                                raise _ToolError(
                                    "cannot preserve existing file group"
                                ) from exc
                            if os.fstat(fd).st_gid != existing.st_gid:
                                raise _ToolError("cannot preserve existing file group")
                    os.fchmod(fd, target_mode)
                    os.fsync(fd)
                    info = os.fstat(fd)
                    self._check_regular(info, repr(name))
                finally:
                    os.close(fd)

                if existing is None:
                    try:
                        os.link(
                            temp_name,
                            name,
                            src_dir_fd=stage_fd,
                            dst_dir_fd=parent_fd,
                        )
                    except FileExistsError as exc:
                        raise _ToolError(
                            "destination file was created concurrently"
                        ) from exc
                else:
                    try:
                        existing_fd = os.open(name, FILE_READ_FLAGS, dir_fd=parent_fd)
                    except FileNotFoundError as exc:
                        raise _ToolError(
                            "destination file changed concurrently"
                        ) from exc
                    except OSError as exc:
                        if exc.errno == errno.ELOOP:
                            raise _ToolError("refusing to follow a symlink") from exc
                        raise
                    try:
                        if fcntl is not None:
                            fcntl.flock(existing_fd, fcntl.LOCK_EX)
                        try:
                            latest = os.stat(
                                name, dir_fd=parent_fd, follow_symlinks=False
                            )
                        except FileNotFoundError as exc:
                            raise _ToolError(
                                "destination file changed concurrently"
                            ) from exc
                        if stat.S_ISLNK(latest.st_mode):
                            raise _ToolError("refusing to follow a symlink")
                        self._check_regular(latest, repr(name))
                        fd_info = os.fstat(existing_fd)
                        if (fd_info.st_dev, fd_info.st_ino) != (
                            latest.st_dev,
                            latest.st_ino,
                        ) or (
                            latest.st_dev,
                            latest.st_ino,
                            latest.st_uid,
                            latest.st_gid,
                            latest.st_mode,
                            latest.st_mtime_ns,
                            latest.st_ctime_ns,
                            latest.st_size,
                        ) != (
                            existing.st_dev,
                            existing.st_ino,
                            existing.st_uid,
                            existing.st_gid,
                            existing.st_mode,
                            existing.st_mtime_ns,
                            existing.st_ctime_ns,
                            existing.st_size,
                        ):
                            raise _ToolError("destination file changed concurrently")
                        os.rename(
                            temp_name,
                            name,
                            src_dir_fd=stage_fd,
                            dst_dir_fd=parent_fd,
                        )
                    finally:
                        os.close(existing_fd)
            finally:
                if stage_fd >= 0:
                    try:
                        os.unlink("payload", dir_fd=stage_fd)
                    except OSError:
                        pass
                    os.close(stage_fd)
                try:
                    os.rmdir(stage_name, dir_fd=parent_fd)
                except OSError:
                    pass
        finally:
            os.close(parent_fd)
        digest = hashlib.sha256(payload).hexdigest()
        return json.dumps(
            {
                "path": "/".join(_normalize_relative(path)),
                "bytes": len(payload),
                "sha256": digest,
            }
        )


def _error(message: str) -> ToolResult:
    content = json.dumps({"error": message}, ensure_ascii=False)
    return ToolResult(model_content=content, display_content=content, is_error=True)


__all__ = ["LocalWorkspaceProvider", "MAX_FILE_BYTES"]
