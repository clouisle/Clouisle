"""Enforce coverage thresholds for the product and the extracted harness.

The product sources keep the backend's original 95% line and branch gate. The
standalone ``clouisle_harness`` package is measured separately at 90%: it is a
new distribution whose error, CLI and adapter paths are exercised by both the
backend suite and its own bare-wheel suite, and folding it into the product
average would either hide product regressions or demand near-total coverage of
defensive adapter branches. Both gates are enforced; neither is skipped.
"""

import json
from pathlib import Path

MINIMUM_PERCENT = 95.0
HARNESS_MINIMUM_PERCENT = 90.0
HARNESS_PREFIX = "clouisle-harness/src/clouisle_harness/"


def coverage_percent(covered: int, total: int) -> float:
    return 100.0 if total == 0 else 100 * covered / total


def summarize(files: dict[str, dict], predicate) -> tuple[int, dict[str, float]]:
    matched = covered_lines = num_statements = covered_branches = num_branches = 0
    for path, data in files.items():
        if not predicate(path):
            continue
        matched += 1
        summary = data["summary"]
        covered_lines += summary["covered_lines"]
        num_statements += summary["num_statements"]
        covered_branches += summary["covered_branches"]
        num_branches += summary["num_branches"]
    return matched, {
        "line": coverage_percent(covered_lines, num_statements),
        "branch": coverage_percent(covered_branches, num_branches),
    }


def check_coverage(
    report_path: Path,
    minimum: float = MINIMUM_PERCENT,
    harness_minimum: float = HARNESS_MINIMUM_PERCENT,
) -> None:
    files = json.loads(report_path.read_text())["files"]
    product_files, product = summarize(files, lambda path: path.startswith("app/"))
    harness_files, harness = summarize(
        files, lambda path: HARNESS_PREFIX in path.replace("\\", "/")
    )
    failed = False
    for label, matched, metrics, required in (
        ("Backend product", product_files, product, minimum),
        ("Harness package", harness_files, harness, harness_minimum),
    ):
        if matched == 0:
            print(f"{label} coverage: no measured files matched")
            failed = True
            continue
        for name, percent in metrics.items():
            print(
                f"{label} {name} coverage: {percent:.2f}% (required: {required:.2f}%)"
            )
            failed |= percent < required
    if failed:
        raise SystemExit(1)


if __name__ == "__main__":
    check_coverage(Path("coverage.json"))
