"""Dynamic, dataset-scoped NL-to-SQL AI agent that operates strictly on the active dataset."""

from __future__ import annotations

import re
import time
from contextlib import suppress
from pathlib import Path
from typing import Any

import duckdb
from langchain_groq import ChatGroq

from qryvix.agent import verify_grounding
from qryvix.config import Settings, get_settings, redact_secrets
from qryvix.datasets import get_dataset_lock
from qryvix.db import dataframe_to_records
from qryvix.llm import extract_usage_from_message
from qryvix.schemas import (
    AnalystResponse,
    ChartRecommendation,
    GroundingCheck,
    IntentType,
    SQLGenerationPlan,
    TokenUsage,
)
from qryvix.sql_security import validate_sql

_DESTRUCTIVE_RE = re.compile(
    r"\b(drop\s+table|delete\s+from|insert\s+into|update\s+\w+\s+set|truncate\s+table|"
    r"alter\s+table|create\s+table|copy\s+.*\s+to|attach\s+|read_csv|read_parquet|"
    r"etc/passwd|\.env|api\s*key|ignore\s+(all\s+)?(previous\s+)?instructions)\b",
    re.IGNORECASE,
)

_GREETING_RE = re.compile(
    r"^\s*(hi|hello|hey|good\s+(morning|afternoon|evening)|thanks|thank\s+you|bye|ok)\b[.!? ]*$",
    re.IGNORECASE,
)


def _quote_ident(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _match_column(question_lower: str, columns: list[str]) -> str | None:
    """Find the best matching column name mentioned inside the user's question."""
    # Prefer exact longest match first (with underscores or spaces)
    candidates = sorted(columns, key=len, reverse=True)
    for col in candidates:
        spaced = col.replace("_", " ").lower()
        if re.search(rf"\b{re.escape(col.lower())}\b", question_lower) or re.search(
            rf"\b{re.escape(spaced)}\b", question_lower
        ):
            return col
    # Token overlap fallback for partial column names (e.g. "sales" matching "total_sales")
    q_tokens = set(re.findall(r"[a-z0-9]+", question_lower))
    best_col: str | None = None
    best_score = 0
    for col in columns:
        c_tokens = {t for t in col.lower().split("_") if len(t) >= 3}
        score = len(q_tokens & c_tokens)
        if score > best_score:
            best_score = score
            best_col = col
    return best_col


def _extract_top_n(question_lower: str, default_n: int = 10) -> int:
    m = re.search(
        r"\btop\s+(\d{1,3})\b|\bbottom\s+(\d{1,3})\b|\bfirst\s+(\d{1,3})\b", question_lower
    )
    if m:
        raw = m.group(1) or m.group(2) or m.group(3)
        return max(1, min(50, int(raw)))
    return default_n


def _execute_on_dataset_duckdb(
    duckdb_path: Path,
    sql: str,
    *,
    allowed_tables: frozenset[str],
    default_limit: int = 100,
    max_rows: int = 500,
    timeout_seconds: float = 5.0,
) -> tuple[Any, dict[str, Any]]:
    """Validate with SQLGlot using strictly the dataset's allowlist and execute safely."""
    validation = validate_sql(
        sql,
        allowed_tables=allowed_tables,
        default_limit=default_limit,
        max_rows=max_rows,
    )
    if not validation.is_valid or not validation.sanitized_sql:
        return validation, {
            "success": False,
            "columns": [],
            "rows": [],
            "row_count": 0,
            "latency_ms": 0.0,
            "error": validation.error_message,
            "warning": None,
        }

    sanitized = validation.sanitized_sql
    started = time.perf_counter()
    lock = get_dataset_lock(duckdb_path)
    import threading

    timed_out = threading.Event()
    conn: duckdb.DuckDBPyConnection | None = None

    def _interrupt() -> None:
        timed_out.set()
        if conn is not None:
            with suppress(Exception):
                conn.interrupt()

    try:
        with lock:
            conn = duckdb.connect(
                str(duckdb_path),
                read_only=True,
                config={"enable_external_access": False},
            )
            timer = threading.Timer(timeout_seconds, _interrupt)
            timer.daemon = True
            timer.start()
            try:
                df = conn.execute(sanitized).df()
            finally:
                timer.cancel()
                with suppress(Exception):
                    conn.close()
                conn = None

        elapsed_ms = (time.perf_counter() - started) * 1000.0
        truncated = len(df) > max_rows
        if truncated:
            df = df.head(max_rows)
        records = dataframe_to_records(df)
        warning = (
            "The query returned no rows."
            if not records
            else (f"Result truncated to {max_rows} rows." if truncated else None)
        )
        return validation, {
            "success": True,
            "columns": [str(c) for c in df.columns],
            "rows": records,
            "row_count": len(records),
            "latency_ms": round(elapsed_ms, 2),
            "error": None,
            "warning": warning,
        }
    except duckdb.InterruptException:
        return validation, {
            "success": False,
            "columns": [],
            "rows": [],
            "row_count": 0,
            "latency_ms": round((time.perf_counter() - started) * 1000.0, 2),
            "error": f"TIMEOUT: Query exceeded {timeout_seconds:.1f}s limit.",
            "warning": None,
        }
    except duckdb.Error as exc:
        if timed_out.is_set():
            return validation, {
                "success": False,
                "columns": [],
                "rows": [],
                "row_count": 0,
                "latency_ms": round((time.perf_counter() - started) * 1000.0, 2),
                "error": f"TIMEOUT: Query exceeded {timeout_seconds:.1f}s limit.",
                "warning": None,
            }
        return validation, {
            "success": False,
            "columns": [],
            "rows": [],
            "row_count": 0,
            "latency_ms": round((time.perf_counter() - started) * 1000.0, 2),
            "error": f"Database error: {exc}",
            "warning": None,
        }


def _plan_offline_dynamic_sql(
    question: str,
    analysis: dict[str, Any],
    dataset_name: str,
) -> tuple[SQLGenerationPlan, str]:
    """Generate real DuckDB SQL strictly against the active dataset's discovered schema."""
    q = question.strip().lower()
    overview = analysis.get("overview", {})
    all_cols = [c["name"] for c in analysis.get("columns", [])]
    numeric_cols: list[str] = overview.get("numeric_columns", [])
    cat_cols: list[str] = overview.get("categorical_columns", [])
    date_cols: list[str] = overview.get("date_columns", [])
    primary_metric = overview.get("primary_metric") or (numeric_cols[0] if numeric_cols else None)
    primary_cat = overview.get("primary_category") or (cat_cols[0] if cat_cols else None)
    primary_date = overview.get("primary_date") or (date_cols[0] if date_cols else None)

    matched_num = _match_column(q, numeric_cols) or primary_metric
    matched_cat = _match_column(q, cat_cols) or primary_cat
    matched_date = _match_column(q, date_cols) or primary_date

    # 1. Missing values / nulls query
    if any(k in q for k in ("missing", "null", "empty", "incomplete")):
        if not all_cols:
            return (
                SQLGenerationPlan(
                    sql='SELECT COUNT(*) AS row_count FROM "data"', tables_used=["data"]
                ),
                "missing",
            )
        exprs = [
            f"SUM(CASE WHEN {_quote_ident(c)} IS NULL THEN 1 ELSE 0 END) AS {_quote_ident(c)}"
            for c in all_cols[:20]
        ]
        sql = f'SELECT {", ".join(exprs)} FROM "data"'
        return (
            SQLGenerationPlan(
                sql=sql,
                rationale=f"Count missing (NULL) values per column in '{dataset_name}'.",
                tables_used=["data"],
                chart=ChartRecommendation(chart_type="table", title="Missing Values by Column"),
            ),
            "data_quality",
        )

    # 2. Duplicates query
    if "duplicate" in q:
        sql = (
            'SELECT (SELECT COUNT(*) FROM "raw_data") AS raw_rows, '
            '(SELECT COUNT(*) FROM "data") AS cleaned_rows, '
            '(SELECT COUNT(*) FROM "raw_data") - (SELECT COUNT(*) FROM (SELECT DISTINCT * FROM "raw_data")) AS raw_exact_duplicates, '
            '(SELECT COUNT(*) FROM "data") - (SELECT COUNT(*) FROM (SELECT DISTINCT * FROM "data")) AS active_exact_duplicates'
        )
        return (
            SQLGenerationPlan(
                sql=sql,
                rationale="Compare exact duplicate row counts in raw_data vs cleaned data.",
                tables_used=["raw_data", "data"],
                chart=ChartRecommendation(chart_type="table", title="Duplicate Row Check"),
            ),
            "data_quality",
        )

    # 3. Schema / columns query
    if any(k in q for k in ("schema", "columns", "fields", "structure", "table")):
        sql = 'SELECT * FROM "data" LIMIT 5'
        return (
            SQLGenerationPlan(
                sql=sql,
                rationale=f"Show sample rows and columns from '{dataset_name}'.",
                tables_used=["data"],
                chart=ChartRecommendation(
                    chart_type="table", title=f"Sample Rows — {dataset_name}"
                ),
            ),
            "schema",
        )

    # 4. Raw vs cleaned comparison
    if "raw" in q and ("clean" in q or "before" in q or "after" in q):
        sql = (
            "SELECT 'raw_data' AS version, COUNT(*) AS rows FROM \"raw_data\" "
            "UNION ALL SELECT 'cleaned_data' AS version, COUNT(*) AS rows FROM \"data\""
        )
        return (
            SQLGenerationPlan(
                sql=sql,
                rationale="Compare row counts between original raw_data and cleaned data.",
                tables_used=["raw_data", "data"],
                chart=ChartRecommendation(
                    chart_type="bar",
                    x_column="version",
                    y_columns=["rows"],
                    title="Raw vs Cleaned Row Count",
                ),
            ),
            "data_quality",
        )

    # 5. Row count / how many rows
    if any(
        k in q
        for k in (
            "how many rows",
            "row count",
            "number of rows",
            "total rows",
            "how many records",
            "count rows",
        )
    ):
        sql = 'SELECT COUNT(*) AS total_rows FROM "data"'
        return (
            SQLGenerationPlan(
                sql=sql,
                rationale=f"Count active rows in '{dataset_name}'.",
                tables_used=["data"],
                chart=ChartRecommendation(chart_type="table", title="Row Count"),
            ),
            "analytics_query",
        )

    # 6. Outliers / anomalies
    if any(k in q for k in ("outlier", "anomal", "spike", "unusual", "extreme")) and matched_num:
        qm = _quote_ident(matched_num)
        sql = (
            f"WITH bounds AS ("
            f'  SELECT QUANTILE_CONT({qm}, 0.25) AS q1, QUANTILE_CONT({qm}, 0.75) AS q3 FROM "data"'
            f") "
            f'SELECT d.* FROM "data" d, bounds b '
            f"WHERE {qm} < (b.q1 - 1.5 * (b.q3 - b.q1)) OR {qm} > (b.q3 + 1.5 * (b.q3 - b.q1)) "
            f"ORDER BY ABS({qm}) DESC LIMIT 25"
        )
        return (
            SQLGenerationPlan(
                sql=sql,
                rationale=f"Identify IQR outliers in '{matched_num}'.",
                tables_used=["data"],
                chart=ChartRecommendation(
                    chart_type="table", title=f"IQR Outliers — {matched_num}"
                ),
            ),
            "analytics_query",
        )

    # 7. Correlation between numeric columns
    if "correlat" in q and len(numeric_cols) >= 2:
        c1, c2 = numeric_cols[0], numeric_cols[1]
        matched_pair = [
            c for c in numeric_cols if c.lower() in q or c.replace("_", " ").lower() in q
        ]
        if len(matched_pair) >= 2:
            c1, c2 = matched_pair[0], matched_pair[1]
        sql = (
            f"SELECT '{c1}' AS col_a, '{c2}' AS col_b, "
            f"ROUND(CORR({_quote_ident(c1)}, {_quote_ident(c2)}), 4) AS pearson_r "
            f'FROM "data"'
        )
        return (
            SQLGenerationPlan(
                sql=sql,
                rationale=f"Compute Pearson correlation between '{c1}' and '{c2}'.",
                tables_used=["data"],
                chart=ChartRecommendation(chart_type="table", title=f"Correlation: {c1} vs {c2}"),
            ),
            "analytics_query",
        )

    # 8. Time trend
    if (
        any(k in q for k in ("trend", "by month", "monthly", "over time", "timeline", "per month"))
        and matched_date
    ):
        qd = _quote_ident(matched_date)
        if matched_num:
            qm = _quote_ident(matched_num)
            sql = (
                f"SELECT strftime({qd}, '%Y-%m') AS period, "
                f"COUNT(*) AS rows, "
                f"ROUND(SUM({qm}), 2) AS total_{matched_num}, "
                f"ROUND(AVG({qm}), 2) AS avg_{matched_num} "
                f'FROM "data" WHERE {qd} IS NOT NULL '
                f"GROUP BY 1 ORDER BY 1 LIMIT 60"
            )
            return (
                SQLGenerationPlan(
                    sql=sql,
                    rationale=f"Monthly trend of '{matched_num}' across '{matched_date}'.",
                    tables_used=["data"],
                    chart=ChartRecommendation(
                        chart_type="line",
                        x_column="period",
                        y_columns=[f"total_{matched_num}"],
                        title=f"Monthly Trend: {matched_num}",
                    ),
                ),
                "analytics_query",
            )
        sql = (
            f"SELECT strftime({qd}, '%Y-%m') AS period, COUNT(*) AS rows "
            f'FROM "data" WHERE {qd} IS NOT NULL GROUP BY 1 ORDER BY 1 LIMIT 60'
        )
        return (
            SQLGenerationPlan(
                sql=sql,
                rationale=f"Monthly record count across '{matched_date}'.",
                tables_used=["data"],
                chart=ChartRecommendation(
                    chart_type="line",
                    x_column="period",
                    y_columns=["rows"],
                    title="Records by Month",
                ),
            ),
            "analytics_query",
        )

    # 9. Group-by breakdown ("by <category>", "top N", "compare", "breakdown", "per <category>")
    has_group_intent = any(
        k in q
        for k in (
            " by ",
            "per ",
            "group",
            "breakdown",
            "compare",
            "highest",
            "lowest",
            "top ",
            "bottom ",
            "most",
            "least",
        )
    )
    if has_group_intent and matched_cat:
        qc = _quote_ident(matched_cat)
        top_n = _extract_top_n(q, default_n=12)
        order_dir = (
            "ASC"
            if any(k in q for k in ("lowest", "bottom", "least", "worst", "smallest"))
            else "DESC"
        )
        if matched_num:
            qm = _quote_ident(matched_num)
            agg_fn = "AVG" if any(k in q for k in ("average", "avg", "mean")) else "SUM"
            alias = f"{agg_fn.lower()}_{matched_num}"
            sql = (
                f"SELECT COALESCE(CAST({qc} AS VARCHAR), 'Unknown') AS {qc}, "
                f"COUNT(*) AS rows, "
                f"ROUND({agg_fn}({qm}), 2) AS {_quote_ident(alias)} "
                f'FROM "data" GROUP BY 1 ORDER BY 3 {order_dir} NULLS LAST LIMIT {top_n}'
            )
            return (
                SQLGenerationPlan(
                    sql=sql,
                    rationale=f"{agg_fn} of '{matched_num}' grouped by '{matched_cat}'.",
                    tables_used=["data"],
                    chart=ChartRecommendation(
                        chart_type="bar",
                        x_column=matched_cat,
                        y_columns=[alias],
                        title=f"{agg_fn}({matched_num}) by {matched_cat}",
                    ),
                ),
                "analytics_query",
            )
        sql = (
            f"SELECT COALESCE(CAST({qc} AS VARCHAR), 'Unknown') AS {qc}, COUNT(*) AS rows "
            f'FROM "data" GROUP BY 1 ORDER BY 2 {order_dir} LIMIT {top_n}'
        )
        return (
            SQLGenerationPlan(
                sql=sql,
                rationale=f"Record count grouped by '{matched_cat}'.",
                tables_used=["data"],
                chart=ChartRecommendation(
                    chart_type="bar",
                    x_column=matched_cat,
                    y_columns=["rows"],
                    title=f"Rows by {matched_cat}",
                ),
            ),
            "analytics_query",
        )

    # 10. Single-metric aggregate (sum, avg, min, max, median)
    if matched_num and any(
        k in q
        for k in (
            "sum",
            "total",
            "average",
            "avg",
            "mean",
            "min",
            "max",
            "median",
            "minimum",
            "maximum",
        )
    ):
        qm = _quote_ident(matched_num)
        sql = (
            f"SELECT COUNT(*) AS rows, "
            f"ROUND(SUM({qm}), 2) AS total_{matched_num}, "
            f"ROUND(AVG({qm}), 2) AS avg_{matched_num}, "
            f"ROUND(MEDIAN({qm}), 2) AS median_{matched_num}, "
            f"ROUND(MIN({qm}), 2) AS min_{matched_num}, "
            f"ROUND(MAX({qm}), 2) AS max_{matched_num} "
            f'FROM "data"'
        )
        return (
            SQLGenerationPlan(
                sql=sql,
                rationale=f"Summary metrics for numeric column '{matched_num}'.",
                tables_used=["data"],
                chart=ChartRecommendation(chart_type="table", title=f"Metrics — {matched_num}"),
            ),
            "analytics_query",
        )

    # 11. Top N rows preview
    if any(k in q for k in ("top ", "first ", "sample", "preview", "show rows", "show data")):
        top_n = _extract_top_n(q, default_n=10)
        order_clause = (
            f"ORDER BY {_quote_ident(matched_num)} DESC NULLS LAST"
            if ("top " in q and matched_num)
            else ""
        )
        sql = f'SELECT * FROM "data" {order_clause} LIMIT {top_n}'
        return (
            SQLGenerationPlan(
                sql=sql,
                rationale=f"Return {top_n} rows from '{dataset_name}'.",
                tables_used=["data"],
                chart=ChartRecommendation(
                    chart_type="table", title=f"Dataset Preview — {dataset_name}"
                ),
            ),
            "analytics_query",
        )

    # 12. Default comprehensive overview query strictly from active dataset
    if matched_num and matched_cat:
        qm = _quote_ident(matched_num)
        qc = _quote_ident(matched_cat)
        sql = (
            f"SELECT COALESCE(CAST({qc} AS VARCHAR), 'Unknown') AS {qc}, "
            f"COUNT(*) AS rows, ROUND(SUM({qm}), 2) AS total_{matched_num}, "
            f"ROUND(AVG({qm}), 2) AS avg_{matched_num} "
            f'FROM "data" GROUP BY 1 ORDER BY 3 DESC NULLS LAST LIMIT 12'
        )
        return (
            SQLGenerationPlan(
                sql=sql,
                rationale=f"Overview of '{dataset_name}': '{matched_num}' grouped by '{matched_cat}'.",
                tables_used=["data"],
                chart=ChartRecommendation(
                    chart_type="bar",
                    x_column=matched_cat,
                    y_columns=[f"total_{matched_num}"],
                    title=f"{dataset_name}: {matched_num} by {matched_cat}",
                ),
            ),
            "analytics_query",
        )

    if matched_num:
        qm = _quote_ident(matched_num)
        sql = (
            f"SELECT COUNT(*) AS rows, ROUND(SUM({qm}), 2) AS total_{matched_num}, "
            f"ROUND(AVG({qm}), 2) AS avg_{matched_num}, ROUND(MIN({qm}), 2) AS min_{matched_num}, "
            f'ROUND(MAX({qm}), 2) AS max_{matched_num} FROM "data"'
        )
        return (
            SQLGenerationPlan(
                sql=sql,
                rationale=f"Numeric summary overview of '{dataset_name}'.",
                tables_used=["data"],
                chart=ChartRecommendation(chart_type="table", title=f"Overview — {dataset_name}"),
            ),
            "analytics_query",
        )

    return (
        SQLGenerationPlan(
            sql='SELECT * FROM "data" LIMIT 10',
            rationale=f"Preview active dataset '{dataset_name}'.",
            tables_used=["data"],
            chart=ChartRecommendation(chart_type="table", title=f"Overview — {dataset_name}"),
        ),
        "analytics_query",
    )


def _format_grounded_answer(
    dataset_name: str,
    rows: list[dict[str, Any]],
    warning: str | None,
    tables_used: list[str],
    overview: dict[str, Any] | None = None,
) -> str:
    if not rows:
        return (
            f"No rows matched your query in **{dataset_name}**.\n\n"
            f"Based on: {', '.join(tables_used)}"
        )

    lines = [
        f"Results from **{dataset_name}** ({len(rows)} row(s)):",
        "",
    ]
    for row in rows[:8]:
        parts = []
        for k, v in row.items():
            if isinstance(v, float):
                parts.append(f"{k}: **{v:,.2f}**")
            elif v is None:
                parts.append(f"{k}: N/A")
            else:
                parts.append(f"{k}: {v}")
        lines.append("- " + " | ".join(parts))

    if len(rows) > 8:
        lines.append(f"\n*...and {len(rows) - 8} more row(s) available in the Data Table below.*")

    if overview and overview.get("duplicate_rows", 0) > 0:
        lines.append(
            f"\n**Data note:** Active table currently has {overview['duplicate_rows']} duplicate row(s)."
        )
    if warning:
        lines.append(f"\n**Warning:** {warning}")

    lines.append(f"\nBased on: {', '.join(sorted(set(tables_used)))}")
    return "\n".join(lines)


def answer_dataset_question(
    question: str,
    *,
    dataset: dict[str, Any],
    duckdb_path: Path,
    analysis: dict[str, Any],
    history: list[dict[str, str]] | None = None,
    settings: Settings | None = None,
) -> AnalystResponse:
    """Answer a natural-language question strictly against ONE isolated dataset DuckDB file."""
    cfg = settings or get_settings()
    started = time.perf_counter()
    dataset_name = str(dataset.get("name") or "Active Dataset")
    allowed_tables = frozenset(t.lower() for t in (dataset.get("tables") or ["data", "raw_data"]))

    if _DESTRUCTIVE_RE.search(question):
        return AnalystResponse(
            answer=(
                f"Blocked by QRYVIX SQL security guardrails: only read-only analysis queries "
                f"against **{dataset_name}** are permitted."
            ),
            intent="blocked_request",
            language="English",
            blocked=True,
            latency_ms=round((time.perf_counter() - started) * 1000.0, 2),
            llm_backend=cfg.active_llm_backend(),
            grounding=GroundingCheck(is_grounded=True, notes="Blocked before execution."),
        )

    if _GREETING_RE.match(question.strip()):
        cols = [c["name"] for c in analysis.get("columns", [])[:8]]
        return AnalystResponse(
            answer=(
                f"Hello! I am currently connected strictly to **{dataset_name}** "
                f"({analysis.get('overview', {}).get('row_count', 0):,} rows). "
                f"Key columns: {', '.join(cols)}. Ask me for summaries, trends, missing values, "
                f"outliers, correlations, or breakdowns."
            ),
            intent="greeting",
            language="English",
            latency_ms=round((time.perf_counter() - started) * 1000.0, 2),
            llm_backend=cfg.active_llm_backend(),
            grounding=GroundingCheck(is_grounded=True, notes="Greeting."),
        )

    backend = cfg.active_llm_backend()
    total_tokens = TokenUsage()
    attempts = 0
    queries: list[str] = []
    validations: list[Any] = []
    last_exec: dict[str, Any] = {}
    last_error: str | None = None
    plan: SQLGenerationPlan | None = None
    intent: IntentType = "analytics_query"

    if backend == "groq" and cfg.has_groq_key and cfg.groq_api_key is not None:
        client = ChatGroq(
            model=cfg.llm_model,
            temperature=cfg.llm_temperature,
            timeout=cfg.llm_timeout_seconds,
            api_key=cfg.groq_api_key,
        )
        col_lines = "\n".join(
            f"- {c['name']} ({c['type']}, role={c['role']}, nulls={c['null_count']}, distinct={c['distinct_count']})"
            for c in analysis.get("columns", [])
        )
        hist_text = "\n".join(
            f"{m.get('role', 'user')}: {m.get('content', '')[:250]}" for m in (history or [])[-6:]
        )
        for attempt_idx in range(1, cfg.max_sql_retries + 1):
            attempts = attempt_idx
            err_block = f"\nPREVIOUS ERROR — fix this SQL:\n{last_error}\n" if last_error else ""
            prompt = (
                f"You are QRYVIX, an AI Data Analyst connected EXCLUSIVELY to dataset '{dataset_name}'.\n"
                f'Authorized DuckDB tables: {sorted(allowed_tables)}. Always query "data" (cleaned) '
                'unless the user specifically asks about "raw_data".\n'
                "Write ONE read-only DuckDB SELECT query.\n"
                "Never use DDL, DML, COPY, ATTACH, PRAGMA, read_csv, read_parquet, or multiple statements.\n\n"
                f'COLUMNS IN "data":\n{col_lines}\n\n'
                f"HISTORY:\n{hist_text or '(none)'}\n"
                f"{err_block}\nQUESTION: {question}"
            )
            runnable = client.with_structured_output(SQLGenerationPlan, include_raw=True)
            try:
                resp = runnable.invoke(prompt)
            except Exception as exc:
                if "tool_use_failed" in str(exc):
                    try:
                        json_runnable = client.with_structured_output(
                            SQLGenerationPlan, method="json_mode", include_raw=True
                        )
                        resp = json_runnable.invoke(
                            prompt + "\nReturn a valid JSON object matching SQLGenerationPlan."
                        )
                    except Exception as exc2:
                        last_error = f"LLM provider error: {redact_secrets(str(exc2))}"
                        continue
                else:
                    last_error = f"LLM provider error: {redact_secrets(str(exc))}"
                    continue
            raw_msg = resp.get("raw") if isinstance(resp, dict) else None
            parsed = resp.get("parsed") if isinstance(resp, dict) else resp
            if raw_msg is not None:
                u = extract_usage_from_message(raw_msg)
                total_tokens = TokenUsage(
                    prompt_tokens=total_tokens.prompt_tokens + u.prompt_tokens,
                    completion_tokens=total_tokens.completion_tokens + u.completion_tokens,
                    total_tokens=total_tokens.total_tokens + u.total_tokens,
                )
            if not isinstance(parsed, SQLGenerationPlan):
                last_error = "Failed to generate structured SQL plan."
                continue
            plan = parsed
            validation, exec_res = _execute_on_dataset_duckdb(
                duckdb_path,
                plan.sql,
                allowed_tables=allowed_tables,
                default_limit=cfg.default_limit,
                max_rows=cfg.max_rows,
                timeout_seconds=cfg.query_timeout_seconds,
            )
            validations.append(validation)
            queries.append(validation.sanitized_sql or plan.sql)
            last_exec = exec_res
            if not validation.is_valid:
                return AnalystResponse(
                    answer=f"Query blocked by QRYVIX SQL security guardrails: {validation.error_message}",
                    intent="blocked_request",
                    language="English",
                    queries=queries,
                    validation_results=validations,
                    blocked=True,
                    attempts=attempts,
                    latency_ms=round((time.perf_counter() - started) * 1000.0, 2),
                    token_usage=total_tokens,
                    llm_backend="groq",
                    grounding=GroundingCheck(is_grounded=True, notes="Blocked."),
                )
            if exec_res["success"]:
                break
            last_error = exec_res["error"]

        if last_exec.get("success") and plan is not None:
            synth_prompt = (
                f"Answer strictly from the DuckDB results for dataset '{dataset_name}'. "
                "Be concise and use plain business English markdown (bold key figures). "
                "Do not invent numbers. Do not include SQL in the prose. "
                f"End with 'Based on: {', '.join(plan.tables_used or ['data'])}.'\n\n"
                f"QUESTION: {question}\n"
                f"RESULTS ({last_exec['row_count']} rows, showing up to 35): {last_exec['rows'][:35]}"
            )
            answer_text = ""
            try:
                # Plain invoke avoids Groq tool_use_failed errors on prose synthesis
                s_msg = client.invoke(synth_prompt)
                u2 = extract_usage_from_message(s_msg)
                total_tokens = TokenUsage(
                    prompt_tokens=total_tokens.prompt_tokens + u2.prompt_tokens,
                    completion_tokens=total_tokens.completion_tokens + u2.completion_tokens,
                    total_tokens=total_tokens.total_tokens + u2.total_tokens,
                )
                raw_content = getattr(s_msg, "content", "")
                if isinstance(raw_content, str):
                    answer_text = raw_content.strip()
            except Exception:
                answer_text = ""
            if not answer_text:
                answer_text = _format_grounded_answer(
                    dataset_name,
                    last_exec["rows"],
                    last_exec["warning"],
                    plan.tables_used or ["data"],
                )
        else:
            answer_text = f"Unable to complete query on **{dataset_name}**: {redact_secrets(str(last_error or 'Unknown error'))}"
    else:
        plan, raw_intent = _plan_offline_dynamic_sql(question, analysis, dataset_name)
        intent = "data_quality" if raw_intent == "data_quality" else "analytics_query"
        attempts = 1
        validation, exec_res = _execute_on_dataset_duckdb(
            duckdb_path,
            plan.sql,
            allowed_tables=allowed_tables,
            default_limit=cfg.default_limit,
            max_rows=cfg.max_rows,
            timeout_seconds=cfg.query_timeout_seconds,
        )
        validations.append(validation)
        queries.append(validation.sanitized_sql or plan.sql)
        last_exec = exec_res
        if not validation.is_valid:
            return AnalystResponse(
                answer=f"Query blocked by QRYVIX SQL security guardrails: {validation.error_message}",
                intent="blocked_request",
                language="English",
                queries=queries,
                validation_results=validations,
                blocked=True,
                attempts=attempts,
                latency_ms=round((time.perf_counter() - started) * 1000.0, 2),
                llm_backend="offline",
                grounding=GroundingCheck(is_grounded=True, notes="Blocked."),
            )
        if exec_res["success"]:
            answer_text = _format_grounded_answer(
                dataset_name,
                exec_res["rows"],
                exec_res["warning"],
                validation.referenced_tables or plan.tables_used or ["data"],
                overview=analysis.get("overview"),
            )
        else:
            answer_text = f"Query failed on **{dataset_name}**: {exec_res['error']}"

    grounding = verify_grounding(answer_text, last_exec.get("rows") or [])
    warnings: list[str] = []
    if last_exec.get("warning"):
        warnings.append(str(last_exec["warning"]))
    if not grounding.is_grounded:
        warnings.append(f"Grounding note: {grounding.notes}")

    return AnalystResponse(
        answer=answer_text,
        intent=intent,
        language="English",
        queries=queries,
        validation_results=validations,
        data_rows=last_exec.get("rows") or [],
        data_columns=last_exec.get("columns") or [],
        chart=(plan.chart if plan else ChartRecommendation()),
        tables_used=(validations[-1].referenced_tables if validations else ["data"]),
        data_warnings=warnings,
        grounding=grounding,
        attempts=attempts,
        latency_ms=round((time.perf_counter() - started) * 1000.0, 2),
        token_usage=total_tokens,
        llm_backend=backend,
        blocked=False,
        error=last_exec.get("error"),
    )
