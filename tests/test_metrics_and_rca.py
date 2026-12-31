"""Tests for semantic business metrics, fan-out join prevention, and root-cause analysis."""

from __future__ import annotations

from pathlib import Path

import duckdb
import pytest

from qryvix.metrics import (
    analyze_revenue_change,
    get_executive_kpis,
    get_late_delivery_review_impact,
    get_monthly_revenue_series,
    get_payment_breakdown,
    get_promo_summary,
    get_region_target_attainment,
)


def test_no_fan_out_duplication_in_semantic_views(warehouse_path: Path) -> None:
    conn = duckdb.connect(str(warehouse_path), read_only=True)
    try:
        orders_cnt = conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0]
        fin_cnt = conn.execute("SELECT COUNT(*) FROM v_order_financials").fetchone()[0]
        fin_distinct = conn.execute(
            "SELECT COUNT(DISTINCT order_id) FROM v_order_financials"
        ).fetchone()[0]

        rev_distinct = conn.execute("SELECT COUNT(DISTINCT order_id) FROM reviews").fetchone()[0]
        rev_dedup_cnt = conn.execute("SELECT COUNT(*) FROM v_order_reviews_dedup").fetchone()[0]

        # Compare naive fan-out join vs safe semantic view revenue
        raw_delivered_rev = conn.execute(
            """
            SELECT ROUND(SUM(oi.price), 2)
            FROM order_items oi
            JOIN orders o ON oi.order_id = o.order_id
            WHERE o.order_status = 'delivered'
            """
        ).fetchone()[0]
        view_delivered_rev = conn.execute(
            "SELECT ROUND(SUM(item_revenue), 2) FROM v_order_financials WHERE order_status = 'delivered'"
        ).fetchone()[0]
        monthly_sum_rev = conn.execute(
            "SELECT ROUND(SUM(revenue), 2) FROM v_monthly_kpis"
        ).fetchone()[0]
        item_view_rev = conn.execute(
            "SELECT ROUND(SUM(price), 2) FROM v_order_item_sales WHERE order_status = 'delivered'"
        ).fetchone()[0]
    finally:
        conn.close()

    assert fin_cnt == orders_cnt
    assert fin_distinct == orders_cnt
    assert rev_dedup_cnt == rev_distinct
    assert view_delivered_rev == pytest.approx(raw_delivered_rev, abs=0.01)
    assert monthly_sum_rev == pytest.approx(raw_delivered_rev, abs=0.05)
    assert item_view_rev == pytest.approx(raw_delivered_rev, abs=0.01)


def test_executive_kpis_exact_reconciliation(warehouse_path: Path) -> None:
    kpis = get_executive_kpis(warehouse_path)
    assert kpis["total_orders"] == 5804
    assert kpis["delivered_orders"] == 5508
    assert kpis["shipped_orders"] == 192
    assert kpis["canceled_orders"] == 104
    assert kpis["delivered_orders"] + kpis["shipped_orders"] + kpis["canceled_orders"] == 5804
    assert kpis["total_revenue"] > 1_800_000
    assert kpis["aov"] == pytest.approx(kpis["total_revenue"] / kpis["delivered_orders"], abs=0.05)

    payments = get_payment_breakdown(warehouse_path)
    pay_total = sum(float(p["total_payment_value"]) for p in payments)
    assert pay_total == pytest.approx(kpis["total_revenue"] + kpis["total_freight"], abs=0.1)


def test_monthly_series_flags_partial_september_and_august_shipped(warehouse_path: Path) -> None:
    series = get_monthly_revenue_series(warehouse_path)
    by_month = {row["month"]: row for row in series}
    assert by_month["2018-09"]["is_partial_month"] is True
    assert by_month["2018-09"]["delivered_orders"] == 0
    assert by_month["2018-08"]["has_high_in_flight_orders"] is True
    assert by_month["2018-08"]["shipped_orders"] == 126
    assert by_month["2018-05"]["revenue"] == pytest.approx(275727.93, abs=0.02)
    assert by_month["2018-06"]["revenue"] == pytest.approx(254356.02, abs=0.02)


def test_june_target_attainment_flags_missing_north_toys(warehouse_path: Path) -> None:
    rows = get_region_target_attainment("2018-06", db_path=warehouse_path)
    by_region = {r["region"]: r for r in rows}
    assert len(by_region) == 5
    assert by_region["North"]["missing_target_cells"] == 1
    assert by_region["Southeast"]["missing_target_cells"] == 0


def test_late_delivery_review_impact_deduplicated(warehouse_path: Path) -> None:
    rows = get_late_delivery_review_impact(warehouse_path)
    assert len(rows) == 2
    by_status = {r["delivery_status"]: r for r in rows}
    assert by_status["Late (>1 day)"]["avg_review_score"] < by_status["On time"]["avg_review_score"]


def test_promo_summary_has_unique_campaigns_only(warehouse_path: Path) -> None:
    promos = get_promo_summary(warehouse_path)
    ids = [p["campaign_id"] for p in promos]
    assert len(ids) == 9
    assert len(ids) == len(set(ids))
    assert ids.count("CMP06") == 1


def test_root_cause_analysis_algebra_is_exact(warehouse_path: Path) -> None:
    report = analyze_revenue_change("2018-05", "2018-06", db_path=warehouse_path)
    assert report.delta_revenue == pytest.approx(
        report.curr_revenue - report.prev_revenue, abs=0.02
    )
    assert report.volume_effect + report.aov_effect == pytest.approx(report.delta_revenue, abs=0.05)
    reg_sum = sum(d.delta_value for d in report.top_region_drivers)
    cat_sum = sum(d.delta_value for d in report.top_category_drivers)
    assert reg_sum == pytest.approx(report.delta_revenue, abs=0.10)
    assert cat_sum == pytest.approx(report.delta_revenue, abs=0.10)
    assert report.delta_revenue < 0  # June dropped vs May
    assert len(report.caveats) >= 1
