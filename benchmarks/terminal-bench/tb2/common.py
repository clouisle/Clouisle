"""Shared constants and checksums for the pinned Terminal-Bench subset."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import tomllib

SELECTION_PATH = Path(__file__).resolve().parent / "selection.toml"

PROFILES = ("standalone", "product", "codex", "claude-code")
CLOUISLE_PROFILES = frozenset({"standalone", "product"})
CONTROL_PROFILES = frozenset({"codex", "claude-code"})

# Control agents keep their model endpoint, and nothing else.
CONTROL_ALLOWED_HOSTS = {
    "codex": ("api.openai.com",),
    "claude-code": ("api.anthropic.com",),
}

AGENT_LIMIT_MARGIN_SECONDS = 15.0
MAX_STANDALONE_ITERATIONS = 128


@dataclass(slots=True, frozen=True)
class Selection:
    source: str
    revision: str
    tasks: tuple[str, ...]

    def require_task(self, task: str) -> str:
        if task not in self.tasks:
            raise ValueError(
                f"task {task!r} is not in the allowlist; refusing to prepare it"
            )
        return task


def load_selection(path: Path | str = SELECTION_PATH) -> Selection:
    data = tomllib.loads(Path(path).read_text(encoding="utf-8"))
    tasks = data.get("tasks")
    if not isinstance(tasks, list) or not all(isinstance(t, str) for t in tasks):
        raise ValueError("selection.toml tasks must be a list of task directories")
    revision = data.get("revision")
    source = data.get("source")
    if not isinstance(revision, str) or not revision:
        raise ValueError("selection.toml revision is required")
    if not isinstance(source, str) or not source:
        raise ValueError("selection.toml source is required")
    return Selection(source=source, revision=revision, tasks=tuple(tasks))


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    return sha256_bytes(path.read_bytes())


def task_checksum(directory: Path) -> str:
    """Stable tree checksum: sorted relative paths plus their bytes."""
    digest = hashlib.sha256()
    for path in sorted(directory.rglob("*")):
        if not path.is_file():
            continue
        relative = path.relative_to(directory).as_posix()
        digest.update(relative.encode("utf-8"))
        digest.update(b"\0")
        digest.update(path.read_bytes())
        digest.update(b"\0")
    return digest.hexdigest()


def read_task_toml(path: Path) -> dict[str, Any]:
    return tomllib.loads(path.read_text(encoding="utf-8"))


def profile_network(profile: str) -> tuple[str, list[str]]:
    """Return (network_mode, allowed_hosts) for one profile."""
    if profile in CLOUISLE_PROFILES:
        return "no-network", []
    if profile in CONTROL_ALLOWED_HOSTS:
        return "allowlist", list(CONTROL_ALLOWED_HOSTS[profile])
    raise ValueError(f"unknown profile: {profile}")


def non_secret_config(config: Mapping[str, Any]) -> dict[str, Any]:
    """Drop credential-looking keys before writing a report."""
    secret = ("key", "token", "secret", "password", "authorization")
    cleaned: dict[str, Any] = {}
    for name, value in config.items():
        if any(marker in str(name).lower() for marker in secret):
            continue
        if isinstance(value, Mapping):
            cleaned[str(name)] = non_secret_config(value)
        else:
            cleaned[str(name)] = value
    return cleaned


def write_json(path: Path, data: object) -> None:
    path.write_text(
        json.dumps(data, indent=2, sort_keys=True, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )


def iter_trial_dirs(root: Path) -> Iterable[Path]:
    return (path for path in sorted(root.rglob("result.json")) if path.is_file())
