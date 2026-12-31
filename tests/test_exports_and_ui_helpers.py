"""Tests for CSV, Markdown, and JSON audit report exporters."""

from __future__ import annotations

import json

from qryvix.exports import (
    build_json_audit_bytes,
    build_markdown_report,
    records_to_csv_bytes,
)


def test_records_to_csv_bytes() -> None:
    rows = [{"month": "2018-05", "revenue": 275727.93}, {"month": "2018-06", "revenue": 254356.02}]
    raw = records_to_csv_bytes(rows, columns=["month", "revenue"]).decode("utf-8")
    assert "month,revenue" in raw
    assert "2018-05,275727.93" in raw

    empty = records_to_csv_bytes([], columns=["a", "b"]).decode("utf-8")
    assert empty.strip() == "a,b"


def test_markdown_and_json_reports_scrub_secrets() -> None:
    messages = [
        {"role": "user", "content": "Show revenue", "created_at": "2026-01-01T00:00:00Z"},
        {
            "role": "assistant",
            "content": "Done. key leaked: gsk_abcdef1234567890abcdef",
            "created_at": "2026-01-01T00:00:01Z",
            "metadata": {
                "queries": ["SELECT * FROM v_monthly_kpis LIMIT 100"],
                "tables_used": ["v_monthly_kpis"],
                "data_warnings": ["Sept 2018 is partial"],
                "latency_ms": 42.5,
                "token_usage": {"total_tokens": 0},
                "llm_backend": "offline",
            },
        },
    ]
    md = build_markdown_report(
        "Monthly Revenue",
        messages,
        kpi_snapshot={"Delivered Orders": "5,508"},
        dq_summary=[{"severity": "warning", "table_name": "promos", "summary": "CMP06 deduped"}],
    )
    assert "# QRYVIX BI Report" in md
    assert "5,508" in md
    assert "SELECT * FROM v_monthly_kpis" in md
    assert "abcdef1234567890abcdef" not in md

    audit = json.loads(
        build_json_audit_bytes({"title": "Monthly Revenue"}, messages).decode("utf-8")
    )
    assert audit["application"] == "QRYVIX AI BI Platform v2.0"
    assert "abcdef1234567890abcdef" not in json.dumps(audit)
