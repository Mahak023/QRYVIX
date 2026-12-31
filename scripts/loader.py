"""CLI entrypoint to build the validated QRYVIX DuckDB warehouse."""

from __future__ import annotations

import sys
from pathlib import Path

# Allow running directly from repo root without editable install.
_SRC = str(Path(__file__).resolve().parent.parent / "src")
if _SRC not in sys.path:
    sys.path.insert(0, _SRC)

from qryvix.config import get_settings  # noqa: E402
from qryvix.etl import build_warehouse  # noqa: E402
from qryvix.logging_utils import configure_logging  # noqa: E402


def main() -> int:
    settings = get_settings()
    configure_logging(level=settings.log_level, log_format="text")
    freshness = build_warehouse(settings)
    print(f"Warehouse ready: {settings.warehouse_path}")
    print(f"Built at (UTC): {freshness.built_at_utc}")
    print(f"Order date range: {freshness.min_order_date} to {freshness.max_order_date}")
    print(f"Latest complete month: {freshness.latest_complete_month}")
    print(f"Partial months: {', '.join(freshness.partial_months) or 'none'}")
    for table, count in freshness.table_row_counts.items():
        print(f"  - {table}: {count:,} rows")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
