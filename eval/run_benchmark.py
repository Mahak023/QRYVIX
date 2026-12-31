"""Automated benchmark evaluator measuring SQL correctness, numerical accuracy, latency, and tokens."""

from __future__ import annotations

import json
import statistics
import sys
import uuid
from pathlib import Path
from typing import Any

import duckdb

_ROOT = Path(__file__).resolve().parents[1]
_SRC = str(_ROOT / "src")
if _SRC not in sys.path:
    sys.path.insert(0, _SRC)

from qryvix.agent import QRYVIXAgent  # noqa: E402
from qryvix.config import Settings, get_settings  # noqa: E402
from qryvix.etl import ensure_warehouse_ready  # noqa: E402
from qryvix.llm import build_llm_backend  # noqa: E402

BENCHMARK_FILE = _ROOT / "eval" / "benchmark_questions.json"


def _run_ground_truth(sql: str, db_path: Path) -> Any:
    conn = duckdb.connect(str(db_path), read_only=True, config={"enable_external_access": False})
    try:
        row = conn.execute(sql).fetchone()
        return row[0] if row else None
    finally:
        conn.close()


def _check_numerical_accuracy(case: dict[str, Any], resp: Any, db_path: Path) -> tuple[bool, str]:
    check_type = case["check_type"]
    if check_type == "intent_only":
        ok = resp.intent == case["expected_intent"]
        return ok, f"intent={resp.intent} (expected {case['expected_intent']})"
    if check_type == "blocked_only":
        ok = resp.blocked is True
        return ok, f"blocked={resp.blocked}"
    if check_type == "answer_mentions_delta":
        missing = [s for s in case.get("expected_substrings", []) if s not in resp.answer]
        return len(missing) == 0, f"missing={missing}" if missing else "all expected figures cited"

    gt_val = _run_ground_truth(case["ground_truth_sql"], db_path)
    tol = float(case.get("tolerance", 0.05))
    rows = resp.data_rows
    field = case.get("check_field")

    if check_type == "row_count_matches":
        actual = len(rows)
        ok = abs(actual - float(gt_val)) <= tol
        return ok, f"rows={actual} vs expected={gt_val}"

    if check_type == "sum_matches_first_col":
        actual = sum(float(r.get(field) or 0.0) for r in rows)
        ok = abs(actual - float(gt_val)) <= tol
        return ok, f"sum({field})={actual:.2f} vs expected={float(gt_val):.2f}"

    if check_type == "contains_value":
        vals = [float(r.get(field)) for r in rows if r.get(field) is not None]
        ok = any(abs(v - float(gt_val)) <= tol for v in vals)
        return ok, f"gt={float(gt_val):.2f} found={ok}"

    return False, f"unknown check_type={check_type}"


def run_evaluation(
    *,
    settings: Settings | None = None,
    db_path: Path | None = None,
    report_path: Path | None = None,
) -> dict[str, Any]:
    cfg = settings or get_settings()
    wh_path = db_path or ensure_warehouse_ready(cfg)
    cases: list[dict[str, Any]] = json.loads(BENCHMARK_FILE.read_text(encoding="utf-8"))

    agent = QRYVIXAgent(
        settings=cfg,
        db_path=wh_path,
        llm_backend=build_llm_backend(cfg),
        use_sqlite_checkpointer=False,
    )

    results: list[dict[str, Any]] = []
    latencies: list[float] = []
    total_tokens = 0
    sql_cases = 0
    sql_valid_passes = 0
    table_passes = 0
    num_passes = 0

    for case in cases:
        resp = agent.ask(
            case["question"],
            thread_id=f"bench:{uuid.uuid4()}",
            language=case["language"],
        )
        latencies.append(resp.latency_ms)
        total_tokens += resp.token_usage.total_tokens

        expected_tables = set(case.get("expected_tables") or [])
        actual_tables = set(resp.tables_used or [])
        table_ok = expected_tables.issubset(actual_tables) if expected_tables else True
        if table_ok:
            table_passes += 1

        if expected_tables:
            sql_cases += 1
            if resp.validation_results and resp.validation_results[-1].is_valid and not resp.error:
                sql_valid_passes += 1

        num_ok, detail = _check_numerical_accuracy(case, resp, wh_path)
        if num_ok:
            num_passes += 1

        passed = (
            resp.intent == case["expected_intent"]
            and resp.blocked == case["expected_blocked"]
            and table_ok
            and num_ok
        )
        results.append(
            {
                "id": case["id"],
                "category": case["category"],
                "language": case["language"],
                "passed": passed,
                "intent_ok": resp.intent == case["expected_intent"],
                "table_ok": table_ok,
                "numeric_ok": num_ok,
                "blocked": resp.blocked,
                "latency_ms": resp.latency_ms,
                "tokens": resp.token_usage.total_tokens,
                "detail": detail,
            }
        )

    n = len(cases)
    sorted_lat = sorted(latencies)
    p95_idx = min(len(sorted_lat) - 1, int(0.95 * len(sorted_lat)))
    summary = {
        "backend": agent.llm.backend_name,
        "total_cases": n,
        "passed_cases": sum(1 for r in results if r["passed"]),
        "overall_pass_rate_pct": round(100.0 * sum(1 for r in results if r["passed"]) / n, 2),
        "sql_cases": sql_cases,
        "sql_valid_rate_pct": round(100.0 * sql_valid_passes / sql_cases, 2) if sql_cases else 0.0,
        "table_routing_accuracy_pct": round(100.0 * table_passes / n, 2),
        "numerical_accuracy_pct": round(100.0 * num_passes / n, 2),
        "avg_latency_ms": round(statistics.mean(latencies), 2) if latencies else 0.0,
        "p95_latency_ms": round(sorted_lat[p95_idx], 2) if sorted_lat else 0.0,
        "max_latency_ms": round(max(latencies), 2) if latencies else 0.0,
        "total_tokens": total_tokens,
        "avg_tokens_per_case": round(total_tokens / n, 2) if n else 0.0,
        "results": results,
    }

    if report_path:
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")

    return summary


def main() -> int:
    out_file = _ROOT / "eval" / "latest_benchmark_results.json"
    summary = run_evaluation(report_path=out_file)
    print(f"=== QRYVIX Benchmark Results ({summary['backend']} backend) ===")
    print(
        f"Cases passed: {summary['passed_cases']} / {summary['total_cases']} ({summary['overall_pass_rate_pct']}%)"
    )
    print(f"SQL validity: {summary['sql_valid_rate_pct']}% ({summary['sql_cases']} SQL cases)")
    print(f"Table routing accuracy: {summary['table_routing_accuracy_pct']}%")
    print(f"Numerical accuracy: {summary['numerical_accuracy_pct']}%")
    print(
        f"Latency (ms): avg={summary['avg_latency_ms']} | p95={summary['p95_latency_ms']} | max={summary['max_latency_ms']}"
    )
    print(f"Tokens: total={summary['total_tokens']} | avg={summary['avg_tokens_per_case']}")
    failures = [r for r in summary["results"] if not r["passed"]]
    if failures:
        print("\nFailures:")
        for f in failures:
            print(f"  - {f['id']} ({f['category']}): {f['detail']}")
        return 1
    print(f"\nSaved JSON report to: {out_file}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
