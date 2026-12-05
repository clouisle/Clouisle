import json

import pytest

from scripts.check_coverage import check_coverage, coverage_percent


def _entry(covered_lines, covered_branches):
    return {
        "summary": {
            "covered_lines": covered_lines,
            "num_statements": 100,
            "covered_branches": covered_branches,
            "num_branches": 100,
        }
    }


def write_report(
    tmp_path,
    *,
    product_lines=95,
    product_branches=95,
    harness_lines=95,
    harness_branches=95,
):
    report = tmp_path / "coverage.json"
    report.write_text(
        json.dumps(
            {
                "files": {
                    "app/service.py": _entry(product_lines, product_branches),
                    "packages/clouisle-harness/src/clouisle_harness/engine.py": _entry(
                        harness_lines, harness_branches
                    ),
                }
            }
        )
    )
    return report


def test_check_coverage_accepts_independent_metrics_at_threshold(tmp_path):
    check_coverage(write_report(tmp_path))


@pytest.mark.parametrize(("product_lines", "product_branches"), [(94, 95), (95, 94)])
def test_check_coverage_rejects_product_metric_below_threshold(
    tmp_path, product_lines, product_branches
):
    with pytest.raises(SystemExit):
        check_coverage(
            write_report(
                tmp_path,
                product_lines=product_lines,
                product_branches=product_branches,
            )
        )


@pytest.mark.parametrize(("harness_lines", "harness_branches"), [(89, 95), (95, 89)])
def test_check_coverage_rejects_harness_metric_below_threshold(
    tmp_path, harness_lines, harness_branches
):
    with pytest.raises(SystemExit):
        check_coverage(
            write_report(
                tmp_path,
                harness_lines=harness_lines,
                harness_branches=harness_branches,
            )
        )


def test_coverage_percent_handles_empty_denominator():
    assert coverage_percent(0, 0) == 100
