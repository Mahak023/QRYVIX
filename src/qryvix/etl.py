"""Validated, cross-platform ETL pipeline for the QRYVIX DuckDB warehouse."""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import duckdb
import pandas as pd

from qryvix.config import Settings, get_settings
from qryvix.logging_utils import get_logger
from qryvix.schemas import DataQualityIssue, FreshnessInfo

logger = get_logger("etl")

REQUIRED_SOURCE_COLUMNS: dict[str, set[str]] = {
    "customers": {"customer_id", "customer_city", "customer_state"},
    "products": {"product_id", "product_category_name", "product_weight_g"},
    "sellers": {"seller_id", "seller_city", "seller_state"},
    "orders": {
        "order_id",
        "customer_id",
        "order_status",
        "order_purchase_timestamp",
        "order_approved_at",
        "order_delivered_customer_date",
        "order_estimated_delivery_date",
    },
    "order_items": {
        "order_id",
        "order_item_id",
        "product_id",
        "seller_id",
        "price",
        "freight_value",
    },
    "payments": {
        "order_id",
        "payment_sequential",
        "payment_type",
        "payment_installments",
        "payment_value",
    },
    "targets": {"month", "region", "category", "target_revenue"},
    "region_map": {"state", "region", "region_manager"},
    "promos": {
        "campaign_id",
        "campaign_name",
        "start_date",
        "end_date",
        "channel",
        "category",
        "region",
        "discount_pct",
        "spend",
    },
    "reviews": {
        "review_id",
        "order_id",
        "review_score",
        "review_comment_message",
        "review_creation_date",
    },
}

_SEMANTIC_VIEWS_SQL: list[str] = [
    """
    CREATE OR REPLACE VIEW v_order_reviews_dedup AS
    SELECT
        order_id,
        AVG(CAST(review_score AS DOUBLE)) AS avg_review_score,
        COUNT(*) AS review_count,
        MIN(review_score) AS min_review_score,
        MAX(review_score) AS max_review_score,
        MAX(review_creation_date) AS latest_review_date
    FROM reviews
    GROUP BY order_id
    """,
    """
    CREATE OR REPLACE VIEW v_order_financials AS
    WITH item_agg AS (
        SELECT
            order_id,
            SUM(price) AS item_revenue,
            SUM(freight_value) AS freight_total,
            COUNT(*) AS item_count
        FROM order_items
        GROUP BY order_id
    ),
    pay_agg AS (
        SELECT
            order_id,
            SUM(payment_value) AS payment_total,
            COUNT(*) AS payment_count,
            MIN(payment_type) AS primary_payment_type,
            MAX(payment_installments) AS max_installments
        FROM payments
        GROUP BY order_id
    )
    SELECT
        o.order_id,
        o.customer_id,
        c.customer_city,
        c.customer_state,
        COALESCE(rm.region, 'Unknown') AS region,
        COALESCE(rm.region_manager, 'Unknown') AS region_manager,
        o.order_status,
        o.order_purchase_timestamp,
        strftime(o.order_purchase_timestamp, '%Y-%m') AS order_month,
        CAST(o.order_purchase_timestamp AS DATE) AS order_date,
        o.order_approved_at,
        o.order_delivered_customer_date,
        o.order_estimated_delivery_date,
        COALESCE(ia.item_revenue, 0.0) AS item_revenue,
        COALESCE(ia.freight_total, 0.0) AS freight_total,
        COALESCE(ia.item_count, 0) AS item_count,
        COALESCE(pa.payment_total, 0.0) AS payment_total,
        COALESCE(pa.payment_count, 0) AS payment_count,
        pa.primary_payment_type,
        COALESCE(pa.max_installments, 0) AS max_installments,
        rd.avg_review_score,
        COALESCE(rd.review_count, 0) AS review_count,
        (o.order_status = 'delivered') AS is_delivered,
        CASE
            WHEN o.order_status = 'delivered' AND o.order_delivered_customer_date IS NOT NULL
            THEN DATE_DIFF('day', o.order_purchase_timestamp, o.order_delivered_customer_date)
            ELSE NULL
        END AS delivery_days,
        CASE
            WHEN o.order_status = 'delivered'
                 AND o.order_delivered_customer_date IS NOT NULL
                 AND o.order_estimated_delivery_date IS NOT NULL
            THEN (CAST(o.order_delivered_customer_date AS DATE)
                  - CAST(o.order_estimated_delivery_date AS DATE))
            ELSE NULL
        END AS days_late,
        CASE
            WHEN o.order_status = 'delivered'
                 AND o.order_delivered_customer_date IS NOT NULL
                 AND o.order_estimated_delivery_date IS NOT NULL
                 AND o.order_delivered_customer_date > o.order_estimated_delivery_date + INTERVAL 1 DAY
            THEN TRUE
            ELSE FALSE
        END AS is_late_delivery
    FROM orders o
    LEFT JOIN customers c ON o.customer_id = c.customer_id
    LEFT JOIN region_map rm ON c.customer_state = rm.state
    LEFT JOIN item_agg ia ON o.order_id = ia.order_id
    LEFT JOIN pay_agg pa ON o.order_id = pa.order_id
    LEFT JOIN v_order_reviews_dedup rd ON o.order_id = rd.order_id
    """,
    """
    CREATE OR REPLACE VIEW v_order_item_sales AS
    SELECT
        oi.order_id,
        oi.order_item_id,
        o.order_status,
        o.order_purchase_timestamp,
        strftime(o.order_purchase_timestamp, '%Y-%m') AS order_month,
        CAST(o.order_purchase_timestamp AS DATE) AS order_date,
        o.customer_id,
        c.customer_city,
        c.customer_state,
        COALESCE(rm.region, 'Unknown') AS region,
        COALESCE(rm.region_manager, 'Unknown') AS region_manager,
        oi.product_id,
        COALESCE(NULLIF(TRIM(p.product_category_name), ''), 'unknown') AS category,
        p.product_weight_g,
        oi.seller_id,
        s.seller_city,
        s.seller_state,
        oi.price,
        oi.freight_value
    FROM order_items oi
    JOIN orders o ON oi.order_id = o.order_id
    LEFT JOIN customers c ON o.customer_id = c.customer_id
    LEFT JOIN region_map rm ON c.customer_state = rm.state
    LEFT JOIN products p ON oi.product_id = p.product_id
    LEFT JOIN sellers s ON oi.seller_id = s.seller_id
    """,
    """
    CREATE OR REPLACE VIEW v_monthly_kpis AS
    SELECT
        order_month AS month,
        COUNT(*) AS total_orders,
        SUM(CASE WHEN order_status = 'delivered' THEN 1 ELSE 0 END) AS delivered_orders,
        SUM(CASE WHEN order_status = 'shipped' THEN 1 ELSE 0 END) AS shipped_orders,
        SUM(CASE WHEN order_status = 'canceled' THEN 1 ELSE 0 END) AS canceled_orders,
        ROUND(SUM(CASE WHEN order_status = 'delivered' THEN item_revenue ELSE 0.0 END), 2) AS revenue,
        ROUND(SUM(CASE WHEN order_status = 'delivered' THEN freight_total ELSE 0.0 END), 2) AS freight,
        ROUND(
            SUM(CASE WHEN order_status = 'delivered' THEN item_revenue ELSE 0.0 END)
            / NULLIF(SUM(CASE WHEN order_status = 'delivered' THEN 1 ELSE 0 END), 0),
            2
        ) AS aov,
        ROUND(AVG(CASE WHEN order_status = 'delivered' THEN avg_review_score ELSE NULL END), 2) AS avg_review_score,
        ROUND(
            100.0 * SUM(CASE WHEN order_status = 'delivered' AND is_late_delivery THEN 1 ELSE 0 END)
            / NULLIF(SUM(CASE WHEN order_status = 'delivered' THEN 1 ELSE 0 END), 0),
            2
        ) AS late_delivery_rate_pct,
        (SUM(CASE WHEN order_status = 'delivered' THEN 1 ELSE 0 END) = 0 OR COUNT(*) < 50) AS is_partial_month,
        (
            SUM(CASE WHEN order_status = 'shipped' THEN 1 ELSE 0 END) * 100.0
            / NULLIF(COUNT(*), 0)
        ) > 10.0 AS has_high_in_flight_orders
    FROM v_order_financials
    GROUP BY order_month
    ORDER BY order_month
    """,
    """
    CREATE OR REPLACE VIEW v_monthly_region_category_sales AS
    SELECT
        order_month AS month,
        region,
        category,
        COUNT(DISTINCT order_id) AS delivered_orders,
        COUNT(*) AS items_sold,
        ROUND(SUM(price), 2) AS actual_revenue,
        ROUND(SUM(freight_value), 2) AS freight_total
    FROM v_order_item_sales
    WHERE order_status = 'delivered'
    GROUP BY order_month, region, category
    """,
    """
    CREATE OR REPLACE VIEW v_sales_vs_targets AS
    SELECT
        COALESCE(s.month, t.month) AS month,
        COALESCE(s.region, t.region) AS region,
        COALESCE(s.category, t.category) AS category,
        COALESCE(s.delivered_orders, 0) AS delivered_orders,
        ROUND(COALESCE(s.actual_revenue, 0.0), 2) AS actual_revenue,
        t.target_revenue,
        ROUND(COALESCE(s.actual_revenue, 0.0) - t.target_revenue, 2) AS variance,
        CASE
            WHEN t.target_revenue IS NOT NULL AND t.target_revenue > 0
            THEN ROUND(100.0 * COALESCE(s.actual_revenue, 0.0) / t.target_revenue, 2)
            ELSE NULL
        END AS attainment_pct,
        CASE
            WHEN t.target_revenue IS NOT NULL
            THEN COALESCE(s.actual_revenue, 0.0) < t.target_revenue
            ELSE NULL
        END AS missed_target,
        (t.target_revenue IS NULL) AS target_missing,
        (t.target_revenue IS NULL AND COALESCE(s.category, t.category) <> 'unknown') AS missing_finance_target
    FROM v_monthly_region_category_sales s
    FULL OUTER JOIN targets t
        ON s.month = t.month AND s.region = t.region AND s.category = t.category
    """,
    """
    CREATE OR REPLACE VIEW v_delivery_reviews AS
    SELECT
        order_id,
        order_month,
        region,
        customer_state,
        delivery_days,
        days_late,
        is_late_delivery,
        avg_review_score,
        review_count,
        item_revenue
    FROM v_order_financials
    WHERE order_status = 'delivered' AND avg_review_score IS NOT NULL
    """,
    """
    CREATE OR REPLACE VIEW v_promo_performance AS
    SELECT
        p.campaign_id,
        p.campaign_name,
        p.start_date,
        p.end_date,
        p.channel,
        p.category,
        p.region,
        p.discount_pct,
        p.spend,
        COUNT(DISTINCT s.order_id) AS attributed_orders,
        ROUND(COALESCE(SUM(s.price), 0.0), 2) AS attributed_revenue,
        ROUND(COALESCE(SUM(s.price), 0.0) / NULLIF(p.spend, 0), 2) AS roas
    FROM promos p
    LEFT JOIN v_order_item_sales s
        ON s.order_status = 'delivered'
        AND s.category = p.category
        AND s.order_date BETWEEN CAST(p.start_date AS DATE) AND CAST(p.end_date AS DATE)
        AND (p.region = 'All' OR s.region = p.region)
    GROUP BY
        p.campaign_id,
        p.campaign_name,
        p.start_date,
        p.end_date,
        p.channel,
        p.category,
        p.region,
        p.discount_pct,
        p.spend
    ORDER BY p.start_date
    """,
    """
    CREATE OR REPLACE VIEW v_payment_summary AS
    SELECT
        p.payment_type,
        COUNT(DISTINCT p.order_id) AS orders,
        COUNT(*) AS payment_transactions,
        ROUND(SUM(p.payment_value), 2) AS total_payment_value,
        ROUND(AVG(p.payment_installments), 2) AS avg_installments
    FROM payments p
    JOIN orders o ON p.order_id = o.order_id
    WHERE o.order_status = 'delivered'
    GROUP BY p.payment_type
    ORDER BY total_payment_value DESC
    """,
]


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()[:16]


def _parse_mixed_date_series(series: pd.Series, column_name: str) -> pd.Series:
    """Parse mixed ISO (YYYY-MM-DD) and day-first (DD/MM/YYYY) date strings deterministically."""
    parsed_values: list[Any] = []
    for raw in series:
        if pd.isna(raw) or not str(raw).strip():
            parsed_values.append(pd.NaT)
            continue
        text = str(raw).strip()
        if "/" in text:
            ts = pd.to_datetime(text, dayfirst=True, errors="coerce")
        else:
            ts = pd.to_datetime(text, errors="coerce")
        if pd.isna(ts):
            raise ValueError(f"Unable to parse date value '{text}' in column '{column_name}'.")
        parsed_values.append(ts)
    return pd.Series(parsed_values, index=series.index)


def _validate_columns(table_name: str, df: pd.DataFrame) -> None:
    expected = REQUIRED_SOURCE_COLUMNS[table_name]
    missing = expected - set(df.columns)
    if missing:
        raise ValueError(
            f"Source table '{table_name}' is missing required columns: {sorted(missing)}"
        )


def _extract_sources(settings: Settings) -> tuple[dict[str, pd.DataFrame], dict[str, str]]:
    """Read and validate all source datasets from SQLite, Excel, and CSV files."""
    required_files = {
        "sales_db": settings.sales_db_path,
        "targets_excel": settings.targets_excel_path,
        "promos_csv": settings.promos_csv_path,
        "reviews_csv": settings.reviews_csv_path,
    }
    for label, file_path in required_files.items():
        if not file_path.exists():
            raise FileNotFoundError(f"Missing required source file '{label}': {file_path}")

    source_hashes = {label: _sha256_file(path) for label, path in required_files.items()}

    # 1. SQLite source database
    sql_conn = sqlite3.connect(f"file:{settings.sales_db_path.as_posix()}?mode=ro", uri=True)
    try:
        customers = pd.read_sql_query("SELECT * FROM customers", sql_conn)
        products = pd.read_sql_query("SELECT * FROM products", sql_conn)
        sellers = pd.read_sql_query("SELECT * FROM sellers", sql_conn)
        orders = pd.read_sql_query("SELECT * FROM orders", sql_conn)
        order_items = pd.read_sql_query("SELECT * FROM order_items", sql_conn)
        payments = pd.read_sql_query("SELECT * FROM payments", sql_conn)
    finally:
        sql_conn.close()

    # 2. Excel finance workbook
    with pd.ExcelFile(settings.targets_excel_path) as xl:
        targets = pd.read_excel(xl, sheet_name="Monthly_Targets")
        region_map = pd.read_excel(xl, sheet_name="Region_Map")

    # 3. Google Sheets promo export & CSV customer reviews
    promos = pd.read_csv(settings.promos_csv_path)
    reviews = pd.read_csv(settings.reviews_csv_path)

    raw_tables: dict[str, pd.DataFrame] = {
        "customers": customers,
        "products": products,
        "sellers": sellers,
        "orders": orders,
        "order_items": order_items,
        "payments": payments,
        "targets": targets,
        "region_map": region_map,
        "promos": promos,
        "reviews": reviews,
    }
    for name, df in raw_tables.items():
        _validate_columns(name, df)

    return raw_tables, source_hashes


def _transform_and_audit(
    tables: dict[str, pd.DataFrame],
    built_at: str,
) -> tuple[dict[str, pd.DataFrame], list[DataQualityIssue], dict[str, Any]]:
    """Normalize types, deduplicate exact duplicate campaigns, and emit DQ audit findings."""
    issues: list[DataQualityIssue] = []

    orders = tables["orders"].copy()
    for col in [
        "order_purchase_timestamp",
        "order_approved_at",
        "order_delivered_customer_date",
        "order_estimated_delivery_date",
    ]:
        orders[col] = pd.to_datetime(orders[col], errors="coerce")

    reviews = tables["reviews"].copy()
    reviews["review_creation_date"] = pd.to_datetime(
        reviews["review_creation_date"], errors="coerce"
    )
    reviews["review_score"] = pd.to_numeric(reviews["review_score"], errors="coerce")

    promos = tables["promos"].copy()
    mixed_format_rows = int(
        promos["start_date"].astype(str).str.contains("/", na=False).sum()
        + promos["end_date"].astype(str).str.contains("/", na=False).sum()
    )
    promos["start_date"] = _parse_mixed_date_series(promos["start_date"], "promos.start_date")
    promos["end_date"] = _parse_mixed_date_series(promos["end_date"], "promos.end_date")
    promos["discount_pct"] = pd.to_numeric(promos["discount_pct"], errors="coerce")
    promos["spend"] = pd.to_numeric(promos["spend"], errors="coerce")

    if mixed_format_rows > 0:
        issues.append(
            DataQualityIssue(
                check_id="dq_promo_mixed_dates",
                severity="info",
                table_name="promos",
                category="format",
                summary=f"Normalized {mixed_format_rows} non-ISO date cell(s) (DD/MM/YYYY) to timestamps.",
                affected_rows=mixed_format_rows,
                details="Handled deterministically with day-first parsing for slash-delimited dates.",
                detected_at=built_at,
            )
        )

    # Deduplicate exact duplicate campaigns (e.g., CMP06)
    dup_campaign_mask = promos.duplicated(subset=["campaign_id"], keep="first")
    dup_campaign_ids = sorted(promos.loc[dup_campaign_mask, "campaign_id"].astype(str).unique())
    dup_campaign_count = int(dup_campaign_mask.sum())
    if dup_campaign_count > 0:
        promos = promos.drop_duplicates(subset=["campaign_id"], keep="first").reset_index(drop=True)
        issues.append(
            DataQualityIssue(
                check_id="dq_promo_duplicates",
                severity="warning",
                table_name="promos",
                category="duplicates",
                summary=(
                    f"Removed {dup_campaign_count} duplicate promo row(s) for campaign(s): "
                    f"{', '.join(dup_campaign_ids)}."
                ),
                affected_rows=dup_campaign_count,
                details="Deduplicated on campaign_id so marketing spend is never double-counted.",
                detected_at=built_at,
            )
        )

    # Check duplicate reviews per order (keep all raw rows; semantic view deduplicates safely)
    review_counts = reviews.groupby("order_id").size()
    multi_review_orders = int((review_counts > 1).sum())
    if multi_review_orders > 0:
        issues.append(
            DataQualityIssue(
                check_id="dq_reviews_multi_per_order",
                severity="warning",
                table_name="reviews",
                category="duplicates",
                summary=f"{multi_review_orders} orders have multiple customer reviews.",
                affected_rows=multi_review_orders,
                details="Use v_order_reviews_dedup or v_delivery_reviews to avoid double-weighting orders.",
                detected_at=built_at,
            )
        )

    # Check NULL product categories
    products = tables["products"].copy()
    null_cat_mask = products["product_category_name"].isna() | (
        products["product_category_name"].astype(str).str.strip() == ""
    )
    null_cat_count = int(null_cat_mask.sum())
    if null_cat_count > 0:
        issues.append(
            DataQualityIssue(
                check_id="dq_products_null_category",
                severity="warning",
                table_name="products",
                category="completeness",
                summary=f"{null_cat_count} products have NULL/missing category names.",
                affected_rows=null_cat_count,
                details="Semantic views map NULL categories to 'unknown' so joins never drop revenue.",
                detected_at=built_at,
            )
        )

    # Check missing targets grid cells
    targets = tables["targets"].copy()
    targets["month"] = targets["month"].astype(str).str.strip()
    targets["region"] = targets["region"].astype(str).str.strip()
    targets["category"] = targets["category"].astype(str).str.strip()
    targets["target_revenue"] = pd.to_numeric(targets["target_revenue"], errors="coerce")

    all_months = sorted(targets["month"].dropna().unique())
    all_regions = sorted(targets["region"].dropna().unique())
    all_categories = sorted(targets["category"].dropna().unique())
    existing_keys = set(zip(targets["month"], targets["region"], targets["category"], strict=False))
    missing_cells = [
        f"{m} / {r} / {c}"
        for m in all_months
        for r in all_regions
        for c in all_categories
        if (m, r, c) not in existing_keys
    ]
    if missing_cells:
        issues.append(
            DataQualityIssue(
                check_id="dq_targets_missing_cells",
                severity="warning",
                table_name="targets",
                category="completeness",
                summary=f"{len(missing_cells)} missing target cell(s): {', '.join(missing_cells[:5])}.",
                affected_rows=len(missing_cells),
                details="Sales vs target comparisons mark these rows with target_missing = TRUE.",
                detected_at=built_at,
            )
        )

    # Check partial months & high in-flight share
    orders["_month"] = orders["order_purchase_timestamp"].dt.strftime("%Y-%m")
    month_summary = (
        orders.groupby("_month")["order_status"].value_counts().unstack(fill_value=0).sort_index()
    )
    partial_months: list[str] = []
    complete_months: list[str] = []
    for month_str, row in month_summary.iterrows():
        total = int(row.sum())
        delivered = int(row.get("delivered", 0))
        shipped = int(row.get("shipped", 0))
        if delivered == 0 or total < 50:
            partial_months.append(str(month_str))
            issues.append(
                DataQualityIssue(
                    check_id=f"dq_orders_partial_{month_str}",
                    severity="warning",
                    table_name="orders",
                    category="freshness",
                    summary=(
                        f"{month_str} is a partial month ({total} orders, {delivered} delivered)."
                    ),
                    affected_rows=total,
                    details="Data collection ends early in this month; do not interpret as a real revenue drop.",
                    detected_at=built_at,
                )
            )
        else:
            complete_months.append(str(month_str))
            shipped_pct = (shipped / total) * 100.0 if total else 0.0
            if shipped_pct > 10.0:
                issues.append(
                    DataQualityIssue(
                        check_id=f"dq_orders_inflight_{month_str}",
                        severity="warning",
                        table_name="orders",
                        category="freshness",
                        summary=(
                            f"{month_str} has {shipped} shipped (not yet delivered) orders "
                            f"({shipped_pct:.1f}% of total)."
                        ),
                        affected_rows=shipped,
                        details="Recognized revenue only counts delivered orders, so this month looks artificially lower.",
                        detected_at=built_at,
                    )
                )

    orders = orders.drop(columns=["_month"])

    # Check unmapped states & orphan foreign keys
    customers = tables["customers"].copy()
    region_map = tables["region_map"].copy()
    order_items = tables["order_items"].copy()
    payments = tables["payments"].copy()
    sellers = tables["sellers"].copy()

    unmapped_states = sorted(set(customers["customer_state"]) - set(region_map["state"]))
    if unmapped_states:
        issues.append(
            DataQualityIssue(
                check_id="dq_customers_unmapped_state",
                severity="error",
                table_name="customers",
                category="referential_integrity",
                summary=f"Unmapped customer state(s): {', '.join(unmapped_states)}.",
                affected_rows=int(customers["customer_state"].isin(unmapped_states).sum()),
                detected_at=built_at,
            )
        )

    orphan_orders = int((~orders["customer_id"].isin(customers["customer_id"])).sum())
    orphan_items = int((~order_items["order_id"].isin(orders["order_id"])).sum())
    if orphan_orders > 0 or orphan_items > 0:
        issues.append(
            DataQualityIssue(
                check_id="dq_orphan_keys",
                severity="error",
                table_name="orders",
                category="referential_integrity",
                summary=f"Detected {orphan_orders} orphan orders and {orphan_items} orphan order items.",
                affected_rows=orphan_orders + orphan_items,
                detected_at=built_at,
            )
        )

    # Check payment vs item+freight reconciliation on delivered orders
    delivered_ids = set(orders.loc[orders["order_status"] == "delivered", "order_id"])
    item_plus_freight = float(
        (
            order_items.loc[order_items["order_id"].isin(delivered_ids), "price"]
            + order_items.loc[order_items["order_id"].isin(delivered_ids), "freight_value"]
        ).sum()
    )
    payment_total = float(
        payments.loc[payments["order_id"].isin(delivered_ids), "payment_value"].sum()
    )
    recon_diff = abs(item_plus_freight - payment_total)
    if recon_diff > 0.05:
        issues.append(
            DataQualityIssue(
                check_id="dq_payment_reconciliation",
                severity="warning",
                table_name="payments",
                category="reconciliation",
                summary=(
                    f"Delivered payments ({payment_total:,.2f}) differ from item+freight "
                    f"({item_plus_freight:,.2f}) by {recon_diff:,.2f}."
                ),
                affected_rows=0,
                detected_at=built_at,
            )
        )
    else:
        issues.append(
            DataQualityIssue(
                check_id="dq_payment_reconciliation",
                severity="info",
                table_name="payments",
                category="reconciliation",
                summary=(
                    f"Delivered payments reconcile exactly with item+freight "
                    f"({payment_total:,.2f})."
                ),
                affected_rows=0,
                detected_at=built_at,
            )
        )

    # Non-delivered orders missing delivery date (informational)
    missing_deliv_non_delivered = int(
        (
            orders["order_status"].isin(["shipped", "canceled"])
            & orders["order_delivered_customer_date"].isna()
        ).sum()
    )
    if missing_deliv_non_delivered > 0:
        issues.append(
            DataQualityIssue(
                check_id="dq_orders_expected_null_delivery",
                severity="info",
                table_name="orders",
                category="completeness",
                summary=(
                    f"{missing_deliv_non_delivered} shipped/canceled orders have no delivery date (expected)."
                ),
                affected_rows=missing_deliv_non_delivered,
                details="Delivery duration and late delivery flags restrict strictly to delivered orders.",
                detected_at=built_at,
            )
        )

    # Invalid negative prices/freight check
    bad_prices = int(((order_items["price"] <= 0) | order_items["price"].isna()).sum())
    if bad_prices > 0:
        issues.append(
            DataQualityIssue(
                check_id="dq_order_items_invalid_price",
                severity="error",
                table_name="order_items",
                category="validity",
                summary=f"{bad_prices} order items have zero, negative, or NULL price.",
                affected_rows=bad_prices,
                detected_at=built_at,
            )
        )

    # Multi-payment orders informational notice (fan-out guard)
    multi_pay_orders = int((payments.groupby("order_id").size() > 1).sum())
    if multi_pay_orders > 0:
        issues.append(
            DataQualityIssue(
                check_id="dq_payments_multi_per_order",
                severity="info",
                table_name="payments",
                category="join_safety",
                summary=(f"{multi_pay_orders} orders have split payments (>1 row in payments)."),
                affected_rows=multi_pay_orders,
                details="Never join order_items directly to payments without pre-aggregating by order_id.",
                detected_at=built_at,
            )
        )

    cleaned: dict[str, pd.DataFrame] = {
        "customers": customers,
        "products": products,
        "sellers": sellers,
        "orders": orders,
        "order_items": order_items,
        "payments": payments,
        "targets": targets,
        "region_map": region_map,
        "promos": promos,
        "reviews": reviews,
    }

    min_date = orders["order_purchase_timestamp"].min()
    max_date = orders["order_purchase_timestamp"].max()
    freshness_extra: dict[str, Any] = {
        "min_order_date": min_date.strftime("%Y-%m-%d") if pd.notna(min_date) else None,
        "max_order_date": max_date.strftime("%Y-%m-%d") if pd.notna(max_date) else None,
        "latest_complete_month": complete_months[-1] if complete_months else None,
        "partial_months": partial_months,
    }
    return cleaned, issues, freshness_extra


def build_warehouse(
    settings: Settings | None = None,
    *,
    output_path: Path | None = None,
) -> FreshnessInfo:
    """Build the DuckDB warehouse atomically with semantic views and DQ audit tables."""
    cfg = settings or get_settings()
    target_path = (output_path or cfg.warehouse_path).resolve()
    target_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = target_path.with_suffix(".duckdb.tmp")
    if tmp_path.exists():
        tmp_path.unlink()

    built_at = datetime.now(tz=UTC).isoformat()
    raw_tables, source_hashes = _extract_sources(cfg)
    cleaned_tables, dq_issues, freshness_extra = _transform_and_audit(raw_tables, built_at)

    row_counts = {name: int(len(df)) for name, df in cleaned_tables.items()}
    freshness = FreshnessInfo(
        built_at_utc=built_at,
        source_files=source_hashes,
        min_order_date=freshness_extra["min_order_date"],
        max_order_date=freshness_extra["max_order_date"],
        latest_complete_month=freshness_extra["latest_complete_month"],
        partial_months=freshness_extra["partial_months"],
        table_row_counts=row_counts,
    )

    dq_df = pd.DataFrame([issue.model_dump() for issue in dq_issues])
    metadata_df = pd.DataFrame(
        [
            {"key": "built_at_utc", "value": freshness.built_at_utc},
            {"key": "source_files_json", "value": json.dumps(freshness.source_files)},
            {"key": "min_order_date", "value": freshness.min_order_date or ""},
            {"key": "max_order_date", "value": freshness.max_order_date or ""},
            {"key": "latest_complete_month", "value": freshness.latest_complete_month or ""},
            {"key": "partial_months_json", "value": json.dumps(freshness.partial_months)},
            {"key": "table_row_counts_json", "value": json.dumps(freshness.table_row_counts)},
        ]
    )

    conn = duckdb.connect(str(tmp_path))
    try:
        for name, df in cleaned_tables.items():
            conn.register("_staging_df", df)
            conn.execute(
                f'CREATE OR REPLACE TABLE "{name}" AS SELECT * FROM _staging_df'  # nosec B608 - internal dict key
            )
            conn.unregister("_staging_df")

        conn.register("_dq_df", dq_df)
        conn.execute('CREATE OR REPLACE TABLE "data_quality_checks" AS SELECT * FROM _dq_df')
        conn.unregister("_dq_df")

        conn.register("_meta_df", metadata_df)
        conn.execute('CREATE OR REPLACE TABLE "etl_metadata" AS SELECT * FROM _meta_df')
        conn.unregister("_meta_df")

        for view_sql in _SEMANTIC_VIEWS_SQL:
            conn.execute(view_sql)

        # Verify views are queryable before replacing live warehouse file.
        conn.execute("SELECT COUNT(*) FROM v_monthly_kpis").fetchone()
        conn.execute("SELECT COUNT(*) FROM v_sales_vs_targets").fetchone()
        conn.execute("SELECT COUNT(*) FROM v_promo_performance").fetchone()
    except Exception:
        conn.close()
        if tmp_path.exists():
            tmp_path.unlink()
        raise
    else:
        conn.close()

    os.replace(str(tmp_path), str(target_path))
    logger.info(
        "warehouse_build_complete",
        extra={
            "warehouse_path": str(target_path),
            "tables": row_counts,
            "dq_issues": len(dq_issues),
            "latest_complete_month": freshness.latest_complete_month,
        },
    )
    return freshness


def ensure_warehouse_ready(settings: Settings | None = None) -> Path:
    """Ensure the DuckDB warehouse exists and has semantic views; build if missing."""
    cfg = settings or get_settings()
    if cfg.warehouse_path.exists():
        try:
            conn = duckdb.connect(str(cfg.warehouse_path), read_only=True)
            try:
                tables = {str(r[0]) for r in conn.execute("SHOW TABLES").fetchall()}
            finally:
                conn.close()
            if {"v_monthly_kpis", "data_quality_checks", "etl_metadata"}.issubset(tables):
                return cfg.warehouse_path
        except duckdb.Error:
            pass
    build_warehouse(cfg)
    return cfg.warehouse_path
