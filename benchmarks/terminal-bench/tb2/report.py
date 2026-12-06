"""Offline report for a Terminal-Bench subset run.

The manifest enumerates the expected ``profile, task, repeat, trial_dir`` rows;
the report never infers expectations from successful artifacts. Each trial's
Harbor ``result.json`` is parsed as a 0.28.0 ``TrialResult`` and classified in a
fixed order:

1. bridge/client/infrastructure failure (including ``submission_unknown`` and
   ``workspace_quiescence_unknown``) — not a task result,
2. agent timeout — a valid task result that did not pass,
3. the original verifier reward — exactly one binary value.

Only when ``valid == expected`` is the resolution rate ``passed / expected``;
otherwise the missing denominator is reported instead of a flattering number.
Product-side token usage stays ``null`` when the deployment does not expose it.
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import sys
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from harbor.models.trial.result import TrialResult

from .common import PROFILES, redact_report_config, write_json

INFRA_EXCEPTION_MARKERS = (
    "environment",
    "verifier",
    "infrastructure",
    "bridge",
    "client",
    "submission",
    "quiescence",
    "connect",
    "http",
    "api",
    "setup",
)


@dataclass(slots=True)
class ExpectedTrial:
    profile: str
    task: str
    repeat: int
    trial_dir: Path


@dataclass(slots=True)
class TrialRow:
    expected: ExpectedTrial
    valid: bool = False
    passed: bool = False
    task_timeout: bool = False
    infrastructure_error: bool = False
    invalid_reason: str | None = None
    reward: float | int | None = None
    status: str | None = None
    task_checksum: str | None = None
    agent: str | None = None
    agent_version: str | None = None
    model: str | None = None
    usage: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "profile": self.expected.profile,
            "task": self.expected.task,
            "repeat": self.expected.repeat,
            "trial_dir": str(self.expected.trial_dir),
            "expected": 1,
            "valid": self.valid,
            "passed": self.passed,
            "task_timeout": self.task_timeout,
            "infrastructure_error": self.infrastructure_error,
            "invalid_reason": self.invalid_reason,
            "reward": self.reward,
            "status": self.status,
            "task_checksum": self.task_checksum,
            "agent": self.agent,
            "agent_version": self.agent_version,
            "model": self.model,
            **self.usage,
        }


def read_manifest(path: Path) -> list[ExpectedTrial]:
    rows: list[ExpectedTrial] = []
    with path.open(newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(
            line for line in handle if line.strip() and not line.startswith("#")
        )
        required = {"profile", "task", "repeat", "trial_dir"}
        if reader.fieldnames is None or not required.issubset(reader.fieldnames):
            raise ValueError("manifest header must be profile,task,repeat,trial_dir")
        seen: set[tuple[str, str, int]] = set()
        seen_dirs: set[Path] = set()
        for line, raw in enumerate(reader, start=2):
            profile = str(raw.get("profile") or "").strip()
            task = str(raw.get("task") or "").strip()
            if profile not in PROFILES:
                raise ValueError(f"line {line}: unknown profile {profile!r}")
            if not task:
                raise ValueError(f"line {line}: task is required")
            try:
                repeat = int(str(raw.get("repeat") or ""))
            except ValueError as exc:
                raise ValueError(f"line {line}: repeat must be an integer") from exc
            key = (profile, task, repeat)
            if key in seen:
                raise ValueError(f"line {line}: duplicate expected trial {key}")
            seen.add(key)
            trial_dir = Path(str(raw.get("trial_dir") or "")).expanduser()
            canonical_dir = trial_dir.resolve(strict=False)
            if canonical_dir in seen_dirs:
                raise ValueError(f"line {line}: duplicate trial_dir {trial_dir}")
            seen_dirs.add(canonical_dir)
            rows.append(
                ExpectedTrial(
                    profile=profile,
                    task=task,
                    repeat=repeat,
                    trial_dir=trial_dir,
                )
            )
    if not rows:
        raise ValueError("manifest has no expected trials")
    return rows


def _exception_names(result: TrialResult) -> list[str]:
    return [exc.exception_type for exc in result.recorded_exceptions()]


def _is_agent_timeout(result: TrialResult) -> bool:
    names = _exception_names(result)
    if any(name == "AgentTimeoutError" for name in names):
        return True
    if names:
        return False
    metadata = (result.agent_result.metadata if result.agent_result else None) or {}
    return bool(metadata.get("harness_deadline_exceeded"))


def _is_infrastructure(result: TrialResult) -> bool:
    names = _exception_names(result)
    if any(
        any(marker in name.lower() for marker in INFRA_EXCEPTION_MARKERS)
        for name in names
    ):
        return True
    metadata = (result.agent_result.metadata if result.agent_result else None) or {}
    return bool(
        metadata.get("submission_unknown")
        or metadata.get("workspace_quiescence_unknown")
        or metadata.get("waiting_stop_unconfirmed")
        or metadata.get("poll_deadline_exceeded")
    )


def _binary_reward(result: TrialResult) -> float | int | None:
    verifier = result.verifier_result
    if verifier is None or not verifier.rewards:
        return None
    if len(verifier.rewards) != 1:
        return None
    value = next(iter(verifier.rewards.values()))
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)) and value in (0, 1):
        return value
    return None


def _selection_index(path: Path | None) -> dict[str, dict[str, Any]]:
    if path is None:
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    tasks = data.get("tasks") or []
    return {
        str(item.get("task") or item.get("path")): item
        for item in tasks
        if isinstance(item, dict)
    }


def classify(
    row: TrialRow,
    result: TrialResult,
    selection: dict[str, dict[str, Any]],
) -> TrialRow:
    row.status = "completed" if result.verifier_result else "no_verifier"
    row.task_checksum = result.task_checksum
    row.agent = result.agent_info.name
    row.agent_version = result.agent_info.version
    model_info = result.agent_info.model_info
    row.model = model_info.name if model_info is not None else None
    n_input, n_cache, n_output, cost = result.compute_token_cost_totals()
    if isinstance(cost, float) and not math.isfinite(cost):
        cost = None
    row.usage = {
        "n_input_tokens": n_input,
        "n_cache_tokens": n_cache,
        "n_output_tokens": n_output,
        "cost_usd": cost,
    }
    expected = selection.get(row.expected.task)
    if expected is not None and expected.get("staged_checksum") not in (
        None,
        result.task_checksum,
    ):
        row.invalid_reason = "task_checksum_mismatch"
        return row
    if result.task_name != row.expected.task:
        row.invalid_reason = "task_name_mismatch"
        return row
    if _is_infrastructure(result):
        row.infrastructure_error = True
        return row
    if _is_agent_timeout(result):
        row.task_timeout = True
        row.valid = True
        return row
    if result.recorded_exceptions():
        # An unclassified trial-level failure is an infrastructure problem, not
        # a task the agent failed.
        row.infrastructure_error = True
        return row
    reward = _binary_reward(result)
    if reward is None or not result.reward_valid:
        row.invalid_reason = "missing_or_non_binary_reward"
        return row
    row.reward = reward
    row.valid = True
    row.passed = reward == 1
    return row


def _aggregate(rows: list[TrialRow]) -> dict[str, dict[str, int]]:
    totals: dict[str, dict[str, int]] = defaultdict(
        lambda: {
            "expected": 0,
            "valid": 0,
            "passed": 0,
            "task_timeout": 0,
            "infrastructure_error": 0,
            "invalid": 0,
        }
    )
    for row in rows:
        for key in (row.expected.profile, "all"):
            bucket = totals[key]
            bucket["expected"] += 1
            bucket["valid"] += int(row.valid)
            bucket["passed"] += int(row.passed)
            bucket["task_timeout"] += int(row.task_timeout)
            bucket["infrastructure_error"] += int(row.infrastructure_error)
            bucket["invalid"] += int(
                not row.valid and not row.infrastructure_error and not row.task_timeout
            )
    return dict(totals)


def render_markdown(rows: list[TrialRow], aggregates: dict[str, dict[str, int]]) -> str:
    lines = [
        "# Terminal-Bench 2.0 subset report",
        "",
        "Resource-fixed compliance subset, not an official full-registry score.",
        "Only `valid == expected` yields a resolution rate.",
        "",
        "| profile | expected | valid | passed | task_timeout | infrastructure_error | invalid | passed/expected | passed/valid |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for name in [*PROFILES, "all"]:
        bucket = aggregates.get(name)
        if not bucket:
            continue
        expected = bucket["expected"]
        valid = bucket["valid"]
        rate = (
            f"{bucket['passed']}/{expected}"
            if valid == expected
            else "n/a (incomplete denominator)"
        )
        valid_rate = f"{bucket['passed']}/{valid}" if valid else "n/a"
        lines.append(
            f"| {name} | {expected} | {valid} | {bucket['passed']} | "
            f"{bucket['task_timeout']} | {bucket['infrastructure_error']} | "
            f"{bucket['invalid']} | {rate} | {valid_rate} |"
        )
    lines += ["", "## Trials", ""]
    lines.append("| profile | task | repeat | valid | passed | reward | note |")
    lines.append("| --- | --- | ---: | --- | --- | --- | --- |")
    for row in rows:
        note = (
            "task timeout"
            if row.task_timeout
            else "infrastructure"
            if row.infrastructure_error
            else (row.invalid_reason or "")
        )
        lines.append(
            f"| {row.expected.profile} | {row.expected.task} | {row.expected.repeat} | "
            f"{row.valid} | {row.passed} | {row.reward} | {note} |"
        )
    lines.append("")
    return "\n".join(lines)


def _selection_document(path: Path | None) -> dict[str, Any]:
    if path is None:
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    return data if isinstance(data, dict) else {}


def build_report(
    manifest: Path,
    output: Path,
    *,
    selection_path: Path | None = None,
) -> list[TrialRow]:
    expected = read_manifest(manifest)
    selection = _selection_index(selection_path)
    selection_document = _selection_document(selection_path)
    rows: list[TrialRow] = []
    for item in expected:
        row = TrialRow(expected=item)
        result_path = item.trial_dir / "result.json"
        if not result_path.is_file():
            row.invalid_reason = "missing_result"
            rows.append(row)
            continue
        try:
            result = TrialResult.model_validate_json(result_path.read_text("utf-8"))
        except (ValueError, OSError):
            row.invalid_reason = "unreadable_result"
            rows.append(row)
            continue
        rows.append(classify(row, result, selection))
    aggregates = _aggregate(rows)
    output.mkdir(parents=True, exist_ok=True)
    with (output / "results.jsonl").open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row.as_dict(), sort_keys=True) + "\n")
    (output / "report.md").write_text(
        render_markdown(rows, aggregates), encoding="utf-8"
    )
    write_json(
        output / "summary.json",
        {
            "expected": len(rows),
            "complete": all(row.valid or row.infrastructure_error for row in rows),
            "aggregates": aggregates,
            "source_revision": selection_document.get("revision"),
            "network": selection_document.get("network"),
            "config": redact_report_config(
                {"manifest": str(manifest), "selection": str(selection_path or "")}
            ),
        },
    )
    return rows


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m tb2.report")
    parser.add_argument("--manifest", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--selection", type=Path, default=None)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        build_report(args.manifest, args.output, selection_path=args.selection)
    except ValueError as exc:
        print(f"report failed: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
