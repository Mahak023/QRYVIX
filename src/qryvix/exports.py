"""Downloadable report exporters (CSV, Markdown executive summary, JSON audit)."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

import pandas as pd

from qryvix.config import redact_secrets


def records_to_csv_bytes(rows: list[dict[str, Any]], columns: list[str] | None = None) -> bytes:
    """Serialize query result rows to UTF-8 CSV bytes."""
    if not rows:
        cols = columns or []
        return (",".join(cols) + "\n").encode("utf-8")
    df = pd.DataFrame(rows)
    if columns:
        ordered = [c for c in columns if c in df.columns]
        extras = [c for c in df.columns if c not in ordered]
        df = df[ordered + extras]
    return df.to_csv(index=False).encode("utf-8")


def build_markdown_report(
    title: str,
    messages: list[dict[str, Any]],
    *,
    kpi_snapshot: dict[str, Any] | None = None,
    dq_summary: list[dict[str, Any]] | None = None,
) -> str:
    """Build a polished Markdown executive analytics report from a conversation."""
    generated_at = datetime.now(tz=UTC).strftime("%Y-%m-%d %H:%M UTC")
    lines: list[str] = [
        f"# QRYVIX BI Report — {title}",
        "",
        f"*Generated:* {generated_at}",
        "",
    ]

    if kpi_snapshot:
        lines.extend(
            [
                "## Executive KPI Snapshot",
                "",
                "| Metric | Value |",
                "|---|---|",
            ]
        )
        for key, value in kpi_snapshot.items():
            lines.append(f"| {key} | {value} |")
        lines.append("")

    if dq_summary:
        lines.extend(
            [
                "## Data Quality Warnings",
                "",
            ]
        )
        for issue in dq_summary:
            sev = str(issue.get("severity", "info")).upper()
            lines.append(f"- **[{sev}] {issue.get('table_name', '')}:** {issue.get('summary', '')}")
        lines.append("")

    lines.extend(["## Analysis Transcript", ""])

    for msg in messages:
        role = msg.get("role", "user")
        content = redact_secrets(str(msg.get("content", "")))
        meta = msg.get("metadata") or {}
        if role == "user":
            lines.extend(["### Question", "", content, ""])
        else:
            lines.extend(["### Analyst Answer", "", content, ""])
            queries = meta.get("queries") or []
            if queries:
                lines.append("**Executed SQL:**")
                for sql in queries:
                    lines.extend(["", "```sql", str(sql), "```"])
                lines.append("")
            warnings = meta.get("data_warnings") or []
            if warnings:
                lines.append("**Data Caveats:**")
                for warning in warnings:
                    lines.append(f"- {warning}")
                lines.append("")
            tables = meta.get("tables_used") or []
            if tables:
                lines.append(f"**Tables used:** {', '.join(str(t) for t in tables)}")
                lines.append("")
            latency = meta.get("latency_ms")
            tokens = (meta.get("token_usage") or {}).get("total_tokens", 0)
            if latency is not None:
                lines.append(
                    f"*Telemetry: {float(latency):.0f} ms | {tokens} tokens | backend: {meta.get('llm_backend', 'unknown')}*"
                )
                lines.append("")
        lines.extend(["---", ""])

    return "\n".join(lines)


def build_json_audit_bytes(
    chat_meta: dict[str, Any],
    messages: list[dict[str, Any]],
) -> bytes:
    """Serialize a privacy-scrubbed JSON audit record for a conversation."""
    safe_messages = []
    for msg in messages:
        safe_messages.append(
            {
                "role": msg.get("role"),
                "content": redact_secrets(str(msg.get("content", ""))),
                "created_at": msg.get("created_at"),
                "metadata": msg.get("metadata", {}),
            }
        )
    payload = {
        "application": "QRYVIX AI BI Platform v2.0",
        "exported_at_utc": datetime.now(tz=UTC).isoformat(),
        "conversation": {
            "title": chat_meta.get("title"),
            "language": chat_meta.get("language"),
            "created_at": chat_meta.get("created_at"),
            "updated_at": chat_meta.get("updated_at"),
        },
        "messages": safe_messages,
    }
    return json.dumps(payload, indent=2, ensure_ascii=False, default=str).encode("utf-8")
