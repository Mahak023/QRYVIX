"""Backward-compatible LangChain tools backed by QRYVIX's hardened DB layer."""

from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd
from langchain_core.tools import tool

_SRC = str(Path(__file__).resolve().parent.parent / "src")
if _SRC not in sys.path:
    sys.path.insert(0, _SRC)

from qryvix.config import get_settings  # noqa: E402
from qryvix.db import execute_readonly_sql, get_table_schema, list_allowed_tables  # noqa: E402

DB_PATH = get_settings().warehouse_path


@tool
def list_tables() -> str:
    """List authorized tables and semantic views available in the QRYVIX warehouse."""
    tables = list_allowed_tables()
    return "\n".join(tables)


@tool
def get_schema(table_name: str) -> str:
    """Show columns and three sample rows for an authorized warehouse table or view."""
    return get_table_schema(table_name)


@tool
def run_sql(query: str) -> str:
    """Run one validated, read-only DuckDB SELECT query against the warehouse."""
    validation, result = execute_readonly_sql(query)
    if not validation.is_valid:
        return f"BLOCKED: {validation.error_message}"
    if not result.success:
        return f"ERROR: {result.error}"
    if not result.rows:
        return "WARNING: The query returned no rows."
    df = pd.DataFrame(result.rows, columns=result.columns)
    output = df.to_string(index=False)
    if result.warning:
        return f"WARNING: {result.warning}\n\n{output}"
    return output


__all__ = ["DB_PATH", "get_schema", "list_tables", "run_sql"]
