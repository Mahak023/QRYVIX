"""Safe environment diagnostic script for QRYVIX (never prints secrets)."""

from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

import duckdb
import pandas as pd
import sqlglot

_SRC = str(Path(__file__).resolve().parent.parent / "src")
if _SRC not in sys.path:
    sys.path.insert(0, _SRC)

from qryvix.config import get_settings  # noqa: E402


def main() -> int:
    settings = get_settings()
    print("=== QRYVIX Environment Check ===")
    print(f"Python: {sys.version.split()[0]}")
    print(f"GROQ_API_KEY configured: {settings.has_groq_key} ({settings.masked_groq_key()})")
    print(f"Active LLM backend: {settings.active_llm_backend()} (model: {settings.llm_model})")

    # Verify source datasets safely
    if not settings.sales_db_path.exists():
        print(f"ERROR: Missing SQLite DB at {settings.sales_db_path}")
        return 1

    with sqlite3.connect(f"file:{settings.sales_db_path.as_posix()}?mode=ro", uri=True) as con:
        orders_count = con.execute("SELECT COUNT(*) FROM orders").fetchone()[0]
    print(f"Orders in SQLite DB: {orders_count:,}")

    targets_count = len(pd.read_excel(settings.targets_excel_path, sheet_name="Monthly_Targets"))
    print(f"Target rows (Excel): {targets_count:,}")

    reviews_count = len(pd.read_csv(settings.reviews_csv_path))
    print(f"Reviews rows (CSV): {reviews_count:,}")

    promos_count = len(pd.read_csv(settings.promos_csv_path))
    print(f"Promo rows (raw CSV): {promos_count:,}")

    # Verify DuckDB & SQLGlot
    check_val = duckdb.sql("SELECT 1 + 1").fetchone()
    print(f"DuckDB OK (v{duckdb.__version__}): 1 + 1 = {check_val[0] if check_val else '?'}")
    parsed = sqlglot.parse_one("SELECT 1 AS ok", read="duckdb")
    print(f"SQLGlot OK (v{sqlglot.__version__}): {parsed.sql(dialect='duckdb')}")
    print(f"Warehouse present: {settings.warehouse_path.exists()} ({settings.warehouse_path})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
