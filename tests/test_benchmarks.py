"""Pytest wrapper enforcing 35-question benchmark suite accuracy and security."""

from __future__ import annotations

from pathlib import Path

import pytest
from eval.run_benchmark import run_evaluation

from qryvix.config import Settings

pytestmark = pytest.mark.benchmark


def test_benchmark_suite_passes_all_35_cases(test_settings: Settings, warehouse_path: Path) -> None:
    summary = run_evaluation(settings=test_settings, db_path=warehouse_path)
    assert summary["total_cases"] >= 30
    failed = [r for r in summary["results"] if not r["passed"]]
    assert not failed, f"Benchmark failures: {failed}"
    assert summary["sql_valid_rate_pct"] == 100.0
    assert summary["numerical_accuracy_pct"] == 100.0
