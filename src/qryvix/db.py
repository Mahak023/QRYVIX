"""Safe, read-only DuckDB query executor with timeout protection and schema helpers."""

from __future__ import annotations

import math
import threading
import time
from contextlib import suppress
from datetime import date, datetime
from pathlib import Path
from typing import Any

import duckdb
import pandas as pd

from qryvix.config import get_settings
from qryvix.logging_utils import get_logger
from qryvix.schemas import QueryExecutionResult, SQLValidationResult
from qryvix.sql_security import DEFAULT_ALLOWED_TABLES, validate_sql

logger = get_logger("db")
_DUCKDB_CONN_LOCK = threading.Lock()


def _serialize_cell(value: Any) -> Any:
    """Convert pandas/numpy/datetime cells into JSON-safe Python primitives."""
    if value is None:
        return None
    if isinstance(value, (pd.Timestamp, datetime)):
        if pd.isna(value):
            return None
        return value.isoformat(sep=" ", timespec="seconds")
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, float):
        if math.isnan(value) or math.isinf(value):
            return None
        return round(value, 6)
    try:
        if pd.isna(value):
            return None
    except (TypeError, ValueError):
        pass
    # Convert numpy scalars if present
    if hasattr(value, "item"):
        scalar = value.item()
        if isinstance(scalar, float) and (math.isnan(scalar) or math.isinf(scalar)):
            return None
        return scalar
    return value


def dataframe_to_records(df: pd.DataFrame) -> list[dict[str, Any]]:
    """Convert a DataFrame into JSON-safe list of dictionaries."""
    records: list[dict[str, Any]] = []
    for row in df.to_dict(orient="records"):
        records.append({str(k): _serialize_cell(v) for k, v in row.items()})
    return records


def _connect_readonly(db_path: Path) -> duckdb.DuckDBPyConnection:
    """Open a hardened read-only DuckDB connection."""
    if not db_path.exists():
        raise FileNotFoundError(
            f"Warehouse database not found at '{db_path}'. Run `python loader.py` to build it."
        )
    config: dict[str, Any] = {
        "enable_external_access": False,
    }
    try:
        conn = duckdb.connect(str(db_path), read_only=True, config=config)
    except duckdb.InvalidInputException:
        # Fallback if DuckDB version/state complains about config option matching existing handle.
        conn = duckdb.connect(str(db_path), read_only=True)
        conn.execute("SET enable_external_access = false")
    return conn


def list_allowed_tables(db_path: Path | None = None) -> list[str]:
    """Return authorized tables/views currently present in the warehouse."""
    path = db_path or get_settings().warehouse_path
    with _DUCKDB_CONN_LOCK:
        conn = _connect_readonly(path)
        try:
            rows = conn.execute("SHOW TABLES").fetchall()
            present = sorted(str(row[0]) for row in rows)
            return [t for t in present if t.lower() in DEFAULT_ALLOWED_TABLES]
        finally:
            conn.close()


def get_table_schema(table_name: str, db_path: Path | None = None) -> str:
    """Inspect columns and 3 sample rows for an allowlisted table or view."""
    normalized = table_name.strip().lower()
    if normalized not in DEFAULT_ALLOWED_TABLES:
        return f"BLOCKED: Table or view '{table_name}' is not in the authorized allowlist."

    path = db_path or get_settings().warehouse_path
    with _DUCKDB_CONN_LOCK:
        conn = _connect_readonly(path)
        try:
            available = {
                str(r[0]).lower(): str(r[0]) for r in conn.execute("SHOW TABLES").fetchall()
            }
            if normalized not in available:
                return f"Could not inspect table '{table_name}': table does not exist."
            exact_name = available[normalized]
            quoted = '"' + exact_name.replace('"', '""') + '"'
            columns = conn.execute(f"DESCRIBE {quoted}").df()  # nosec B608 - allowlisted identifier
            rows = conn.execute(f"SELECT * FROM {quoted} LIMIT 3").df()  # nosec B608 - allowlisted identifier
        except duckdb.Error as exc:
            return f"Could not inspect table '{table_name}': {exc}"
        finally:
            conn.close()

    columns_text = columns[["column_name", "column_type"]].to_string(index=False)
    rows_text = rows.to_string(index=False) if not rows.empty else "(no rows)"
    return f"Table: {exact_name}\n\nColumns:\n{columns_text}\n\nSample rows:\n{rows_text}"


def execute_readonly_sql(
    sql: str,
    *,
    db_path: Path | None = None,
    timeout_seconds: float | None = None,
    default_limit: int | None = None,
    max_rows: int | None = None,
    allowed_tables: frozenset[str] = DEFAULT_ALLOWED_TABLES,
) -> tuple[SQLValidationResult, QueryExecutionResult]:
    """Validate SQL with SQLGlot and execute it safely with a hard timeout."""
    settings = get_settings()
    path = db_path or settings.warehouse_path
    timeout = timeout_seconds if timeout_seconds is not None else settings.query_timeout_seconds
    eff_default = default_limit if default_limit is not None else settings.default_limit
    eff_max = max_rows if max_rows is not None else settings.max_rows

    validation = validate_sql(
        sql,
        allowed_tables=allowed_tables,
        default_limit=eff_default,
        max_rows=eff_max,
    )
    if not validation.is_valid or not validation.sanitized_sql:
        logger.warning(
            "sql_validation_blocked",
            extra={
                "error_code": validation.error_code,
                "reason": validation.error_message,
            },
        )
        return (
            validation,
            QueryExecutionResult(
                success=False,
                sql=sql,
                error=validation.error_message or "SQL validation failed.",
            ),
        )

    sanitized_sql = validation.sanitized_sql
    timed_out = threading.Event()
    conn: duckdb.DuckDBPyConnection | None = None
    timer: threading.Timer | None = None
    started = time.perf_counter()

    def _interrupt() -> None:
        timed_out.set()
        if conn is not None:
            with suppress(Exception):
                conn.interrupt()

    try:
        with _DUCKDB_CONN_LOCK:
            conn = _connect_readonly(path)
            timer = threading.Timer(timeout, _interrupt)
            timer.daemon = True
            timer.start()
            try:
                df = conn.execute(sanitized_sql).df()
            finally:
                timer.cancel()
                with suppress(Exception):
                    conn.close()
                conn = None
        elapsed_ms = (time.perf_counter() - started) * 1000.0

        truncated = False
        if len(df) > eff_max:
            df = df.head(eff_max)
            truncated = True
        elif validation.was_limit_modified and len(df) == eff_max:
            truncated = True

        records = dataframe_to_records(df)
        warning: str | None = None
        if df.empty:
            warning = "The query returned no rows."
        elif truncated:
            warning = f"Result truncated to {eff_max} rows for safety."

        logger.info(
            "sql_query_executed",
            extra={
                "tables": validation.referenced_tables,
                "row_count": len(records),
                "latency_ms": round(elapsed_ms, 2),
                "truncated": truncated,
            },
        )
        return (
            validation,
            QueryExecutionResult(
                success=True,
                sql=sanitized_sql,
                columns=[str(c) for c in df.columns],
                rows=records,
                row_count=len(records),
                truncated=truncated,
                latency_ms=round(elapsed_ms, 2),
                warning=warning,
            ),
        )
    except duckdb.InterruptException:
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        logger.warning("sql_query_timeout", extra={"timeout_seconds": timeout})
        return (
            validation,
            QueryExecutionResult(
                success=False,
                sql=sanitized_sql,
                latency_ms=round(elapsed_ms, 2),
                error=f"TIMEOUT: Query exceeded {timeout:.1f}s execution limit and was interrupted.",
            ),
        )
    except (duckdb.Error, FileNotFoundError) as exc:
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        if timed_out.is_set():
            return (
                validation,
                QueryExecutionResult(
                    success=False,
                    sql=sanitized_sql,
                    latency_ms=round(elapsed_ms, 2),
                    error=f"TIMEOUT: Query exceeded {timeout:.1f}s execution limit and was interrupted.",
                ),
            )
        logger.warning("sql_query_error", extra={"error": str(exc)})
        return (
            validation,
            QueryExecutionResult(
                success=False,
                sql=sanitized_sql,
                latency_ms=round(elapsed_ms, 2),
                error=f"Database error: {exc}",
            ),
        )
    finally:
        if timer is not None:
            timer.cancel()
        if conn is not None:
            with suppress(Exception):
                conn.close()
