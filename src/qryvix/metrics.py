"""Authoritative semantic business metrics layer & root-cause analysis."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from qryvix.config import get_settings
from qryvix.db import execute_readonly_sql
from qryvix.schemas import (
    DataQualityIssue,
    FreshnessInfo,
    RootCauseFactor,
    RootCauseReport,
)


def _fetch_rows(sql: str, db_path: Path | None = None) -> list[dict[str, Any]]:
    path = db_path or get_settings().warehouse_path
    _, result = execute_readonly_sql(sql, db_path=path, max_rows=500)
    if not result.success:
        raise RuntimeError(result.error or "Failed to query semantic metrics layer.")
    return result.rows


def get_freshness_info(db_path: Path | None = None) -> FreshnessInfo:
    """Read ETL freshness metadata from the warehouse."""
    rows = _fetch_rows("SELECT key, value FROM etl_metadata LIMIT 50", db_path=db_path)
    meta = {str(r["key"]): str(r["value"] or "") for r in rows}
    return FreshnessInfo(
        built_at_utc=meta.get("built_at_utc", ""),
        source_files=json.loads(meta.get("source_files_json") or "{}"),
        min_order_date=meta.get("min_order_date") or None,
        max_order_date=meta.get("max_order_date") or None,
        latest_complete_month=meta.get("latest_complete_month") or None,
        partial_months=json.loads(meta.get("partial_months_json") or "[]"),
        table_row_counts=json.loads(meta.get("table_row_counts_json") or "{}"),
    )


def get_data_quality_issues(db_path: Path | None = None) -> list[DataQualityIssue]:
    """Return structured data quality audit checks ordered by severity."""
    rows = _fetch_rows(
        """
        SELECT check_id, severity, table_name, category, summary, affected_rows, details, detected_at
        FROM data_quality_checks
        ORDER BY
            CASE severity WHEN 'error' THEN 1 WHEN 'warning' THEN 2 ELSE 3 END,
            check_id
        LIMIT 100
        """,
        db_path=db_path,
    )
    return [DataQualityIssue(**row) for row in rows]


def get_executive_kpis(db_path: Path | None = None) -> dict[str, Any]:
    """Compute core executive KPIs strictly from delivered orders (no fan-out)."""
    totals = _fetch_rows(
        """
        SELECT
            COUNT(*) AS total_orders,
            SUM(CASE WHEN order_status = 'delivered' THEN 1 ELSE 0 END) AS delivered_orders,
            SUM(CASE WHEN order_status = 'shipped' THEN 1 ELSE 0 END) AS shipped_orders,
            SUM(CASE WHEN order_status = 'canceled' THEN 1 ELSE 0 END) AS canceled_orders,
            ROUND(SUM(CASE WHEN order_status = 'delivered' THEN item_revenue ELSE 0 END), 2) AS total_revenue,
            ROUND(SUM(CASE WHEN order_status = 'delivered' THEN freight_total ELSE 0 END), 2) AS total_freight,
            ROUND(
                SUM(CASE WHEN order_status = 'delivered' THEN item_revenue ELSE 0 END)
                / NULLIF(SUM(CASE WHEN order_status = 'delivered' THEN 1 ELSE 0 END), 0),
                2
            ) AS aov,
            ROUND(AVG(CASE WHEN order_status = 'delivered' THEN avg_review_score ELSE NULL END), 2) AS avg_review_score,
            ROUND(
                100.0 * SUM(CASE WHEN order_status = 'delivered' AND is_late_delivery THEN 1 ELSE 0 END)
                / NULLIF(SUM(CASE WHEN order_status = 'delivered' THEN 1 ELSE 0 END), 0),
                2
            ) AS late_delivery_rate_pct
        FROM v_order_financials
        LIMIT 1
        """,
        db_path=db_path,
    )
    row = totals[0] if totals else {}

    target_rows = _fetch_rows(
        """
        SELECT
            ROUND(SUM(actual_revenue), 2) AS actual_in_complete_months,
            ROUND(SUM(target_revenue), 2) AS target_in_complete_months,
            ROUND(
                100.0 * SUM(actual_revenue) / NULLIF(SUM(target_revenue), 0),
                2
            ) AS overall_attainment_pct
        FROM v_sales_vs_targets
        WHERE month <= '2018-08' AND target_revenue IS NOT NULL
        LIMIT 1
        """,
        db_path=db_path,
    )
    trow = target_rows[0] if target_rows else {}

    return {**row, **trow}


def get_monthly_revenue_series(db_path: Path | None = None) -> list[dict[str, Any]]:
    """Return monthly KPI time series ordered chronologically."""
    return _fetch_rows(
        """
        SELECT
            month,
            delivered_orders,
            shipped_orders,
            canceled_orders,
            revenue,
            freight,
            aov,
            avg_review_score,
            late_delivery_rate_pct,
            is_partial_month,
            has_high_in_flight_orders
        FROM v_monthly_kpis
        ORDER BY month
        LIMIT 24
        """,
        db_path=db_path,
    )


def get_region_target_attainment(
    month: str = "2018-06",
    db_path: Path | None = None,
) -> list[dict[str, Any]]:
    """Aggregate sales vs target attainment by region for a YYYY-MM month."""
    safe_month = "".join(ch for ch in month if ch.isdigit() or ch == "-")[:7]
    return _fetch_rows(
        f"""
        SELECT
            region,
            ROUND(SUM(actual_revenue), 2) AS actual_revenue,
            ROUND(SUM(target_revenue), 2) AS target_revenue,
            ROUND(SUM(actual_revenue) - SUM(target_revenue), 2) AS variance,
            ROUND(100.0 * SUM(actual_revenue) / NULLIF(SUM(target_revenue), 0), 2) AS attainment_pct,
            SUM(CASE WHEN missing_finance_target THEN 1 ELSE 0 END) AS missing_target_cells,
            SUM(CASE WHEN category = 'unknown' THEN 1 ELSE 0 END) AS unknown_category_rows
        FROM v_sales_vs_targets
        WHERE month = '{safe_month}'
        GROUP BY region
        ORDER BY attainment_pct ASC
        LIMIT 20
        """,
        db_path=db_path,
    )


def get_late_delivery_review_impact(db_path: Path | None = None) -> list[dict[str, Any]]:
    """Compare deduplicated order-level review scores for late vs on-time deliveries."""
    return _fetch_rows(
        """
        SELECT
            CASE WHEN is_late_delivery THEN 'Late (>1 day)' ELSE 'On time' END AS delivery_status,
            COUNT(*) AS orders,
            ROUND(AVG(avg_review_score), 2) AS avg_review_score,
            ROUND(100.0 * SUM(CASE WHEN avg_review_score <= 2 THEN 1 ELSE 0 END) / COUNT(*), 2) AS low_score_pct,
            ROUND(AVG(days_late), 2) AS avg_days_late
        FROM v_delivery_reviews
        GROUP BY 1
        ORDER BY avg_review_score ASC
        LIMIT 10
        """,
        db_path=db_path,
    )


def get_promo_summary(db_path: Path | None = None) -> list[dict[str, Any]]:
    """Return deduplicated campaign performance metrics."""
    return _fetch_rows(
        """
        SELECT
            campaign_id,
            campaign_name,
            CAST(start_date AS DATE) AS start_date,
            CAST(end_date AS DATE) AS end_date,
            channel,
            category,
            region,
            discount_pct,
            spend,
            attributed_orders,
            attributed_revenue,
            roas
        FROM v_promo_performance
        ORDER BY start_date
        LIMIT 50
        """,
        db_path=db_path,
    )


def get_payment_breakdown(db_path: Path | None = None) -> list[dict[str, Any]]:
    """Return payment method summary across delivered orders (no fan-out)."""
    return _fetch_rows(
        """
        SELECT payment_type, orders, payment_transactions, total_payment_value, avg_installments
        FROM v_payment_summary
        ORDER BY total_payment_value DESC
        LIMIT 20
        """,
        db_path=db_path,
    )


def analyze_revenue_change(
    base_month: str,
    compare_month: str,
    db_path: Path | None = None,
) -> RootCauseReport:
    """Perform exact, data-grounded root-cause decomposition of revenue change.

    Decomposes delta revenue into:
    - Order Volume Effect: (curr_orders - prev_orders) * prev_aov
    - Average Order Value Effect: (curr_aov - prev_aov) * curr_orders
    And ranks exact dollar & contribution-percentage drivers by region and category.
    """
    m1 = "".join(ch for ch in base_month if ch.isdigit() or ch == "-")[:7]
    m2 = "".join(ch for ch in compare_month if ch.isdigit() or ch == "-")[:7]

    kpi_rows = _fetch_rows(
        f"""
        SELECT month, delivered_orders, shipped_orders, revenue, aov, is_partial_month, has_high_in_flight_orders
        FROM v_monthly_kpis
        WHERE month IN ('{m1}', '{m2}')
        ORDER BY month
        LIMIT 5
        """,
        db_path=db_path,
    )
    by_month = {str(r["month"]): r for r in kpi_rows}
    if m1 not in by_month or m2 not in by_month:
        raise ValueError(f"Monthly KPI data not available for both '{m1}' and '{m2}'.")

    prev = by_month[m1]
    curr = by_month[m2]

    prev_rev = float(prev["revenue"] or 0.0)
    curr_rev = float(curr["revenue"] or 0.0)
    delta_rev = round(curr_rev - prev_rev, 2)
    delta_pct = round((delta_rev / prev_rev) * 100.0, 2) if prev_rev else None

    prev_orders = int(prev["delivered_orders"] or 0)
    curr_orders = int(curr["delivered_orders"] or 0)
    delta_orders = curr_orders - prev_orders

    prev_aov = float(prev["aov"] or 0.0)
    curr_aov = float(curr["aov"] or 0.0)
    delta_aov = round(curr_aov - prev_aov, 2)

    # Exact algebraic decomposition: delta_rev = vol_effect + aov_effect
    vol_effect = round(
        (curr_orders - prev_orders) * (prev_rev / prev_orders if prev_orders else 0.0), 2
    )
    aov_effect = round(delta_rev - vol_effect, 2)

    def _dimension_drivers(dim_col: str) -> list[RootCauseFactor]:
        rows = _fetch_rows(
            f"""
            WITH grouped AS (
                SELECT
                    {dim_col} AS segment,
                    SUM(CASE WHEN month = '{m1}' THEN actual_revenue ELSE 0.0 END) AS prev_val,
                    SUM(CASE WHEN month = '{m2}' THEN actual_revenue ELSE 0.0 END) AS curr_val
                FROM v_monthly_region_category_sales
                WHERE month IN ('{m1}', '{m2}')
                GROUP BY {dim_col}
            )
            SELECT
                segment,
                ROUND(prev_val, 2) AS prev_val,
                ROUND(curr_val, 2) AS curr_val,
                ROUND(curr_val - prev_val, 2) AS delta_val
            FROM grouped
            ORDER BY ABS(curr_val - prev_val) DESC
            LIMIT 10
            """,
            db_path=db_path,
        )
        drivers: list[RootCauseFactor] = []
        for r in rows:
            pv = float(r["prev_val"] or 0.0)
            cv = float(r["curr_val"] or 0.0)
            dv = round(cv - pv, 2)
            dpct = round((dv / pv) * 100.0, 2) if pv else None
            cpct = round((dv / delta_rev) * 100.0, 2) if delta_rev else None
            drivers.append(
                RootCauseFactor(
                    dimension=dim_col,
                    segment=str(r["segment"]),
                    prev_value=pv,
                    curr_value=cv,
                    delta_value=dv,
                    delta_pct=dpct,
                    contribution_pct=cpct,
                )
            )
        return drivers

    caveats: list[str] = []
    if curr.get("is_partial_month") or prev.get("is_partial_month"):
        caveats.append("One of the compared months is partial (incomplete data collection).")
    if curr.get("has_high_in_flight_orders"):
        caveats.append(
            f"{m2} has {int(curr.get('shipped_orders') or 0)} orders still in 'shipped' status, "
            "which depresses delivered revenue."
        )
    if prev.get("has_high_in_flight_orders"):
        caveats.append(
            f"{m1} has {int(prev.get('shipped_orders') or 0)} orders still in 'shipped' status."
        )

    # Check if major promo started/ended across the two months
    promo_rows = _fetch_rows(
        f"""
        SELECT campaign_id, campaign_name, category, region, spend,
               CAST(start_date AS DATE) AS start_date, CAST(end_date AS DATE) AS end_date
        FROM promos
        WHERE strftime(start_date, '%Y-%m') IN ('{m1}', '{m2}')
           OR strftime(end_date, '%Y-%m') IN ('{m1}', '{m2}')
        ORDER BY spend DESC
        LIMIT 10
        """,
        db_path=db_path,
    )
    if promo_rows:
        top_p = promo_rows[0]
        caveats.append(
            f"Promotion activity changed across this period (largest: {top_p['campaign_id']} "
            f"'{top_p['campaign_name']}', {top_p['category']}/{top_p['region']}, "
            f"{top_p['start_date']} to {top_p['end_date']}, spend {float(top_p['spend']):,.0f})."
        )

    return RootCauseReport(
        base_month=m1,
        compare_month=m2,
        prev_revenue=prev_rev,
        curr_revenue=curr_rev,
        delta_revenue=delta_rev,
        delta_pct=delta_pct,
        prev_orders=prev_orders,
        curr_orders=curr_orders,
        delta_orders=delta_orders,
        prev_aov=prev_aov,
        curr_aov=curr_aov,
        delta_aov=delta_aov,
        volume_effect=vol_effect,
        aov_effect=aov_effect,
        top_region_drivers=_dimension_drivers("region"),
        top_category_drivers=_dimension_drivers("category"),
        caveats=caveats,
    )
