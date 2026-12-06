"""Stage the pinned Terminal-Bench tasks for one agent profile.

The source checkout is read-only. Only the three allowlisted task directories
are copied, byte for byte, and the only intentional difference from upstream is
an ``[agent] network_mode`` (plus ``allowed_hosts`` for control agents) added
to ``task.toml``. Existing override keys fail instead of being replaced. The
generated ``selection.json`` records the source revision, original instruction
and test hashes, and the staged tree checksum so a report can prove which bytes
produced a score.
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

from .common import (
    PROFILES,
    Selection,
    load_selection,
    profile_network,
    read_task_toml,
    sha256_file,
    task_checksum,
    write_json,
)

OVERRIDE_KEYS = ("network_mode", "allowed_hosts")


def _git(source: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(source), *args],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        raise RuntimeError(
            f"git {' '.join(args)} failed: {result.stderr.strip() or result.stdout.strip()}"
        )
    return result.stdout.strip()


def verify_source(source: Path, selection: Selection) -> None:
    if not source.is_dir():
        raise FileNotFoundError(f"source checkout {source} does not exist")
    head = _git(source, "rev-parse", "HEAD")
    if head != selection.revision:
        raise ValueError(f"source checkout is at {head}, expected {selection.revision}")


def verify_clean_tasks(source: Path, selection: Selection) -> None:
    for task in selection.tasks:
        changes = _git(
            source,
            "status",
            "--porcelain",
            "--ignored",
            "--untracked-files=all",
            "--",
            task,
        )
        if changes:
            raise ValueError(
                f"task {task!r} has uncommitted or ignored changes; refusing to "
                "stage a modified benchmark"
            )


def _insert_agent_network(task_toml: Path, *, profile: str) -> None:
    mode, hosts = profile_network(profile)
    text = task_toml.read_text(encoding="utf-8")
    data = read_task_toml(task_toml)
    agent = data.get("agent", {})
    if not isinstance(agent, dict):
        raise ValueError(f"{task_toml} [agent] is not a table")  # noqa: TRY004
    existing = [key for key in OVERRIDE_KEYS if key in agent]
    if existing:
        raise ValueError(
            f"{task_toml} already sets {existing}; refusing to overwrite the "
            "task's own network configuration"
        )
    lines = [f'network_mode = "{mode}"']
    if hosts:
        rendered = ", ".join(f'"{host}"' for host in hosts)
        lines.append(f"allowed_hosts = [{rendered}]")
    block = "\n".join(lines)

    if "[agent]" in text:
        text = text.replace("[agent]", f"[agent]\n{block}", 1)
    else:
        text = text + f"[agent]\n{block}\n"
    task_toml.write_text(text, encoding="utf-8")


def stage_task(
    source: Path,
    output: Path,
    task: str,
    *,
    profile: str,
    selection: Selection | None = None,
) -> dict[str, Any]:
    if selection is not None:
        selection.require_task(task)
    source_task = source / task
    original_task_toml = (
        read_task_toml(source_task / "task.toml")
        if (source_task / "task.toml").is_file()
        else {}
    )
    original_agent = original_task_toml.get("agent", {})
    agent_timeout = (
        original_agent.get("timeout_sec") if isinstance(original_agent, dict) else None
    )
    if not source_task.is_dir():
        raise FileNotFoundError(f"task directory {source_task} does not exist")
    instruction = source_task / "instruction.md"
    tests_dir = source_task / "tests"
    if not instruction.is_file() or not tests_dir.is_dir():
        raise ValueError(
            f"task {task!r} does not look like a Terminal-Bench task "
            "(missing instruction.md or tests/)"
        )
    original_hashes = {
        "instruction": sha256_file(instruction),
        "tests": {
            path.relative_to(tests_dir).as_posix(): sha256_file(path)
            for path in sorted(tests_dir.rglob("*"))
            if path.is_file()
        },
    }
    target = output / task
    shutil.copytree(source_task, target, symlinks=True)
    task_toml = target / "task.toml"
    if not task_toml.is_file():
        raise ValueError(f"task {task!r} has no task.toml")
    _insert_agent_network(task_toml, profile=profile)
    return {
        "task": task,
        "path": task,
        "profile": profile,
        "agent_timeout_sec": agent_timeout,
        "original": original_hashes,
        "staged_checksum": task_checksum(target),
        "task_toml_sha256": sha256_file(task_toml),
    }


def prepare(source: Path, output: Path, *, profile: str) -> Path:
    if profile not in PROFILES:
        raise ValueError(f"unknown profile: {profile}")
    if output.exists():
        raise FileExistsError(f"output directory {output} already exists")
    selection = load_selection()
    verify_source(source, selection)
    verify_clean_tasks(source, selection)
    output.mkdir(parents=True)
    staged = [
        stage_task(source, output, task, profile=profile, selection=selection)
        for task in selection.tasks
    ]
    write_json(
        output / "selection.json",
        {
            "source": selection.source,
            "revision": selection.revision,
            "profile": profile,
            "network": dict(zip(("mode", "allowed_hosts"), profile_network(profile))),
            "tasks": staged,
        },
    )
    return output


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m tb2.prepare")
    parser.add_argument("--source", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--profile", required=True, choices=PROFILES)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        prepare(args.source, args.output, profile=args.profile)
    except (ValueError, FileNotFoundError, FileExistsError, RuntimeError) as exc:
        print(f"prepare failed: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
