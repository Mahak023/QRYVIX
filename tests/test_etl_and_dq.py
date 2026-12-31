"""Tests for validated ETL pipeline, deduplication, date parsing, and data quality checks."""

from __future__ import annotations

from pathlib import Path

import duckdb
import pytest

from qryvix.config import Settings
from qryvix.etl import build_warehouse
from qryvix.metrics import get_data_quality_issues, get_freshness_info


def test_warehouse_contains_expected_tables_and_views(warehouse_path: Path) -> None:
    conn = duckdb.connect(str(warehouse_path), read_only=True)
    try:
        names = {str(r[0]) for r in conn.execute("SHOW TABLES").fetchall()}
    finally:
        conn.close()

    expected = {
        "customers",
        "products",
        "sellers",
        "orders",
        "order_items",
        "payments",
        "targets",
        "region_map",
        "promos",
        "reviews",
        "data_quality_checks",
        "etl_metadata",
        "v_order_reviews_dedup",
        "v_order_financials",
        "v_order_item_sales",
        "v_monthly_kpis",
        "v_monthly_region_category_sales",
        "v_sales_vs_targets",
        "v_delivery_reviews",
        "v_promo_performance",
        "v_payment_summary",
    }
    assert expected.issubset(names)


def test_cmp06_deduplicated_and_cmp03_date_parsed_correctly(warehouse_path: Path) -> None:
    conn = duckdb.connect(str(warehouse_path), read_only=True)
    try:
        cmp06_cnt = conn.execute(
            "SELECT COUNT(*) FROM promos WHERE campaign_id = 'CMP06'"
        ).fetchone()[0]
        total_promos = conn.execute("SELECT COUNT(*) FROM promos").fetchone()[0]
        cmp03_date = conn.execute(
            "SELECT CAST(start_date AS DATE) FROM promos WHERE campaign_id = 'CMP03'"
        ).fetchone()[0]
    finally:
        conn.close()

    assert cmp06_cnt == 1
    assert total_promos == 9
    assert str(cmp03_date) == "2018-03-15"


def test_null_product_categories_mapped_to_unknown_in_view(warehouse_path: Path) -> None:
    conn = duckdb.connect(str(warehouse_path), read_only=True)
    try:
        raw_nulls = conn.execute(
            "SELECT COUNT(*) FROM products WHERE product_category_name IS NULL"
        ).fetchone()[0]
        view_nulls = conn.execute(
            "SELECT COUNT(*) FROM v_order_item_sales WHERE category IS NULL"
        ).fetchone()[0]
        unknown_rows = conn.execute(
            "SELECT COUNT(*) FROM v_order_item_sales WHERE category = 'unknown'"
        ).fetchone()[0]
    finally:
        conn.close()

    assert raw_nulls == 4
    assert view_nulls == 0
    assert unknown_rows > 0


def test_data_quality_audit_flags_all_known_anomalies(warehouse_path: Path) -> None:
    issues = get_data_quality_issues(warehouse_path)
    ids = {i.check_id for i in issues}
    assert "dq_promo_duplicates" in ids
    assert "dq_reviews_multi_per_order" in ids
    assert "dq_products_null_category" in ids
    assert "dq_targets_missing_cells" in ids
    assert "dq_orders_partial_2018-09" in ids
    assert "dq_orders_inflight_2018-08" in ids
    assert "dq_payment_reconciliation" in ids

    recon = next(i for i in issues if i.check_id == "dq_payment_reconciliation")
    assert recon.severity == "info"  # exact reconciliation match


def test_freshness_metadata_accurate(warehouse_path: Path) -> None:
    freshness = get_freshness_info(warehouse_path)
    assert freshness.latest_complete_month == "2018-08"
    assert "2018-09" in freshness.partial_months
    assert freshness.table_row_counts["orders"] == 5804
    assert freshness.table_row_counts["promos"] == 9
    assert freshness.table_row_counts["targets"] == 479
    assert len(freshness.source_files) == 4


def test_etl_fails_cleanly_on_missing_source(tmp_path: Path) -> None:
    bad_settings = Settings(
        QRYVIX_DATA_DIR=tmp_path / "does_not_exist",
        QRYVIX_WAREHOUSE_PATH=tmp_path / "out.duckdb",
    )
    with pytest.raises(FileNotFoundError, match="Missing required source file"):
        build_warehouse(bad_settings)
