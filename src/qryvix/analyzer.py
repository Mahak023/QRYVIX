"""Automatic comprehensive dataset analysis powered strictly by real DuckDB SQL."""

from __future__ import annotations

import math
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import duckdb

from qryvix.datasets import get_dataset_lock
from qryvix.db import dataframe_to_records

_REVENUE_HINTS = (
    "revenue",
    "sales",
    "amount",
    "total",
    "price",
    "income",
    "gmv",
    "turnover",
    "value",
    "cost",
)
_QTY_HINTS = ("qty", "quantity", "units", "count", "orders", "volume")
_PROFIT_HINTS = ("profit", "margin", "net_income", "ebitda")


def _safe_float(val: Any) -> float | None:
    if val is None:
        return None
    try:
        f = float(val)
        return None if (math.isnan(f) or math.isinf(f)) else round(f, 4)
    except (TypeError, ValueError):
        return None


def _pick_primary_metric(numeric_cols: list[str]) -> str | None:
    if not numeric_cols:
        return None
    # Prefer semantic revenue/sales/amount columns, skip obvious ID columns
    non_id = [
        c for c in numeric_cols if not (c == "id" or c.endswith("_id") or c.startswith("id_"))
    ]
    candidates = non_id or numeric_cols
    for hint in _REVENUE_HINTS:
        for col in candidates:
            if hint in col.lower():
                return col
    for hint in _PROFIT_HINTS + _QTY_HINTS:
        for col in candidates:
            if hint in col.lower():
                return col
    return candidates[0]


def _format_num(val: float | None) -> str:
    if val is None:
        return "N/A"
    if abs(val) >= 1_000_000:
        return f"{val:,.2f}"
    if abs(val) >= 100:
        return f"{val:,.2f}"
    return f"{val:.2f}"


def generate_comprehensive_analysis(
    duckdb_path: Path,
    dataset_name: str,
    cleaning_report: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Compute real overview, KPIs, trends, correlations, anomalies, charts & grounded insights."""
    lock = get_dataset_lock(duckdb_path)
    with lock:
        conn = duckdb.connect(
            str(duckdb_path),
            read_only=True,
            config={"enable_external_access": False},
        )
        try:
            row_tup = conn.execute('SELECT COUNT(*) FROM "data"').fetchone()
            total_rows = int(row_tup[0]) if row_tup else 0
            schema_df = conn.execute('DESCRIBE "data"').df()
            full_df = conn.execute('SELECT * FROM "data"').df()
            raw_tup = conn.execute('SELECT COUNT(*) FROM "raw_data"').fetchone()
            raw_rows = int(raw_tup[0]) if raw_tup else 0

            columns_info: list[dict[str, Any]] = []
            numeric_cols: list[str] = []
            date_cols: list[str] = []
            cat_cols: list[str] = []

            for _, srow in schema_df.iterrows():
                cname = str(srow["column_name"])
                ctype = str(srow["column_type"])
                series = full_df[cname]
                null_cnt = int(series.isna().sum())
                distinct_cnt = int(series.nunique(dropna=True))
                null_pct = round(100.0 * null_cnt / max(1, total_rows), 2)

                is_num = any(
                    t in ctype.upper()
                    for t in ("INT", "DOUBLE", "FLOAT", "DECIMAL", "BIGINT", "REAL", "HUGEINT")
                )
                is_date = any(t in ctype.upper() for t in ("DATE", "TIMESTAMP"))
                if is_num:
                    numeric_cols.append(cname)
                    col_role = "numeric"
                elif is_date:
                    date_cols.append(cname)
                    col_role = "date"
                else:
                    if 1 < distinct_cnt <= min(60, max(10, int(total_rows * 0.5))):
                        cat_cols.append(cname)
                    col_role = "categorical" if cname in cat_cols else "text"

                columns_info.append(
                    {
                        "name": cname,
                        "type": ctype,
                        "role": col_role,
                        "null_count": null_cnt,
                        "null_pct": null_pct,
                        "distinct_count": distinct_cnt,
                    }
                )

            # Numeric summary statistics via real DuckDB SQL
            numeric_stats: list[dict[str, Any]] = []
            for col in numeric_cols[:12]:
                qcol = '"' + col.replace('"', '""') + '"'
                stat = conn.execute(
                    f"""
                    SELECT
                        SUM({qcol}) AS s_sum,
                        AVG({qcol}) AS s_avg,
                        MEDIAN({qcol}) AS s_med,
                        MIN({qcol}) AS s_min,
                        MAX({qcol}) AS s_max,
                        STDDEV_SAMP({qcol}) AS s_std
                    FROM "data"
                    """  # nosec B608 - column name read from DESCRIBE data
                ).fetchone()
                vals = stat if stat is not None else (None, None, None, None, None, None)
                numeric_stats.append(
                    {
                        "column": col,
                        "sum": _safe_float(vals[0]),
                        "mean": _safe_float(vals[1]),
                        "median": _safe_float(vals[2]),
                        "min": _safe_float(vals[3]),
                        "max": _safe_float(vals[4]),
                        "stddev": _safe_float(vals[5]),
                    }
                )

            primary_metric = _pick_primary_metric(numeric_cols)
            primary_date = date_cols[0] if date_cols else None
            primary_cat = cat_cols[0] if cat_cols else None

            # Business KPI Cards (strictly measured!)
            total_nulls = int(full_df.isna().sum().sum())
            total_cells = max(1, total_rows * max(1, len(columns_info)))
            completeness_pct = round(100.0 * (1.0 - total_nulls / total_cells), 2)
            dup_count = int(full_df.duplicated().sum())

            kpis: list[dict[str, Any]] = [
                {
                    "id": "rows",
                    "label": "Active Rows",
                    "value": f"{total_rows:,}",
                    "numeric_value": total_rows,
                    "subtitle": f"From {raw_rows:,} raw rows",
                },
                {
                    "id": "columns",
                    "label": "Columns",
                    "value": f"{len(columns_info)}",
                    "numeric_value": len(columns_info),
                    "subtitle": f"{len(numeric_cols)} numeric • {len(date_cols)} date • {len(cat_cols)} cat",
                },
                {
                    "id": "completeness",
                    "label": "Completeness",
                    "value": f"{completeness_pct:.1f}%",
                    "numeric_value": completeness_pct,
                    "subtitle": f"{total_nulls:,} missing • {dup_count:,} dupes",
                },
            ]

            if primary_metric:
                pm_stat = next((s for s in numeric_stats if s["column"] == primary_metric), None)
                if pm_stat and pm_stat["sum"] is not None:
                    kpis.append(
                        {
                            "id": "primary_sum",
                            "label": f"Total {primary_metric.replace('_', ' ').title()}",
                            "value": _format_num(pm_stat["sum"]),
                            "numeric_value": pm_stat["sum"],
                            "subtitle": f"Avg: {_format_num(pm_stat['mean'])}",
                        }
                    )
                    kpis.append(
                        {
                            "id": "primary_median",
                            "label": f"Median {primary_metric.replace('_', ' ').title()}",
                            "value": _format_num(pm_stat["median"]),
                            "numeric_value": pm_stat["median"],
                            "subtitle": f"Range: {_format_num(pm_stat['min'])} to {_format_num(pm_stat['max'])}",
                        }
                    )

            # Charts built strictly from real SQL aggregations
            charts: list[dict[str, Any]] = []
            insights: list[str] = []

            # 1. Time trend chart
            trend_rows: list[dict[str, Any]] = []
            if primary_date:
                qd = '"' + primary_date.replace('"', '""') + '"'
                if primary_metric:
                    qm = '"' + primary_metric.replace('"', '""') + '"'
                    tdf = conn.execute(
                        f"""
                        SELECT strftime({qd}, '%Y-%m') AS period,
                               ROUND(SUM({qm}), 2) AS total_value,
                               COUNT(*) AS record_count
                        FROM "data"
                        WHERE {qd} IS NOT NULL
                        GROUP BY 1
                        ORDER BY 1
                        LIMIT 60
                        """  # nosec B608 - column names from DESCRIBE data
                    ).df()
                    trend_rows = dataframe_to_records(tdf)
                    if len(trend_rows) >= 2:
                        charts.append(
                            {
                                "title": f"Trend of {primary_metric.replace('_', ' ').title()} by Month",
                                "chart_type": "line",
                                "x_column": "period",
                                "y_columns": ["total_value"],
                                "rows": trend_rows,
                            }
                        )
                        first_v = _safe_float(trend_rows[0].get("total_value")) or 0.0
                        last_v = _safe_float(trend_rows[-1].get("total_value")) or 0.0
                        if first_v > 0:
                            pct = ((last_v - first_v) / first_v) * 100.0
                            direction = "increased" if pct >= 0 else "decreased"
                            insights.append(
                                f"Over time ({trend_rows[0]['period']} to {trend_rows[-1]['period']}), "
                                f"total '{primary_metric}' {direction} by {abs(pct):.1f}% "
                                f"({first_v:,.2f} to {last_v:,.2f})."
                            )
                else:
                    tdf = conn.execute(
                        f"""
                        SELECT strftime({qd}, '%Y-%m') AS period, COUNT(*) AS record_count
                        FROM "data" WHERE {qd} IS NOT NULL
                        GROUP BY 1 ORDER BY 1 LIMIT 60
                        """  # nosec B608 - column name from DESCRIBE data
                    ).df()
                    trend_rows = dataframe_to_records(tdf)
                    if len(trend_rows) >= 2:
                        charts.append(
                            {
                                "title": "Record Count Over Time",
                                "chart_type": "line",
                                "x_column": "period",
                                "y_columns": ["record_count"],
                                "rows": trend_rows,
                            }
                        )

            # 2. Group comparison charts (top 2 categorical columns)
            for ccol in cat_cols[:2]:
                qc = '"' + ccol.replace('"', '""') + '"'
                if primary_metric:
                    qm = '"' + primary_metric.replace('"', '""') + '"'
                    gdf = conn.execute(
                        f"""
                        SELECT COALESCE(CAST({qc} AS VARCHAR), 'Unknown') AS segment,
                               COUNT(*) AS records,
                               ROUND(SUM({qm}), 2) AS total_value
                        FROM "data"
                        GROUP BY 1
                        ORDER BY total_value DESC NULLS LAST
                        LIMIT 12
                        """  # nosec B608 - column names from DESCRIBE data
                    ).df()
                    grows = dataframe_to_records(gdf)
                    if grows:
                        charts.append(
                            {
                                "title": f"{primary_metric.replace('_', ' ').title()} by {ccol.replace('_', ' ').title()}",
                                "chart_type": "bar",
                                "x_column": "segment",
                                "y_columns": ["total_value"],
                                "rows": grows,
                            }
                        )
                        top_seg = grows[0]
                        insights.append(
                            f"Top '{ccol}' segment by '{primary_metric}' is '{top_seg['segment']}' "
                            f"with {float(top_seg['total_value'] or 0):,.2f} across {int(top_seg['records']):,} rows."
                        )
                else:
                    gdf = conn.execute(
                        f"""
                        SELECT COALESCE(CAST({qc} AS VARCHAR), 'Unknown') AS segment,
                               COUNT(*) AS records
                        FROM "data"
                        GROUP BY 1
                        ORDER BY records DESC
                        LIMIT 12
                        """  # nosec B608 - column name from DESCRIBE data
                    ).df()
                    grows = dataframe_to_records(gdf)
                    if grows:
                        charts.append(
                            {
                                "title": f"Top {ccol.replace('_', ' ').title()} Distribution",
                                "chart_type": "bar",
                                "x_column": "segment",
                                "y_columns": ["records"],
                                "rows": grows,
                            }
                        )

            # 3. Payment/distribution pie chart if a clean small-cardinality category exists
            small_cat = next(
                (
                    c["name"]
                    for c in columns_info
                    if c["role"] == "categorical" and 2 <= c["distinct_count"] <= 6
                ),
                None,
            )
            if small_cat and small_cat != primary_cat:
                qsc = '"' + small_cat.replace('"', '""') + '"'
                pdf_df = conn.execute(
                    f"""
                    SELECT COALESCE(CAST({qsc} AS VARCHAR), 'Unknown') AS segment, COUNT(*) AS count
                    FROM "data" GROUP BY 1 ORDER BY count DESC LIMIT 8
                    """  # nosec B608 - column name from DESCRIBE data
                ).df()
                prows = dataframe_to_records(pdf_df)
                if prows:
                    charts.append(
                        {
                            "title": f"Share by {small_cat.replace('_', ' ').title()}",
                            "chart_type": "pie",
                            "x_column": "segment",
                            "y_columns": ["count"],
                            "rows": prows,
                        }
                    )

            # 4. Correlations across numeric columns
            correlations: list[dict[str, Any]] = []
            corr_cols = [c for c in numeric_cols[:8] if full_df[c].nunique(dropna=True) > 1]
            if len(corr_cols) >= 2:
                corr_matrix = full_df[corr_cols].corr(numeric_only=True)
                for i in range(len(corr_cols)):
                    for j in range(i + 1, len(corr_cols)):
                        val = _safe_float(corr_matrix.iloc[i, j])
                        if val is not None:
                            correlations.append(
                                {
                                    "col_a": corr_cols[i],
                                    "col_b": corr_cols[j],
                                    "pearson_r": val,
                                    "strength": (
                                        "strong"
                                        if abs(val) >= 0.7
                                        else "moderate"
                                        if abs(val) >= 0.4
                                        else "weak"
                                    ),
                                }
                            )
                correlations.sort(key=lambda r: abs(r["pearson_r"]), reverse=True)
                top_corr = next((c for c in correlations if abs(c["pearson_r"]) >= 0.5), None)
                if top_corr:
                    direction = "positive" if top_corr["pearson_r"] > 0 else "negative"
                    insights.append(
                        f"Strongest measured relationship: {direction} correlation "
                        f"(r = {top_corr['pearson_r']:.2f}) between '{top_corr['col_a']}' and '{top_corr['col_b']}'."
                    )

            # 5. Anomaly detection (z-score |z| > 3 + IQR outliers)
            anomalies: list[dict[str, Any]] = []
            for col in numeric_cols[:10]:
                s = full_df[col].dropna()
                if len(s) < 10 or s.nunique() < 4:
                    continue
                std = float(s.std())
                mean = float(s.mean())
                q1, q3 = float(s.quantile(0.25)), float(s.quantile(0.75))
                iqr = q3 - q1
                z_count = int(((s - mean).abs() > 3 * std).sum()) if std > 0 else 0
                iqr_count = (
                    int(((s < q1 - 1.5 * iqr) | (s > q3 + 1.5 * iqr)).sum()) if iqr > 0 else 0
                )
                if z_count > 0 or iqr_count > 0:
                    anomalies.append(
                        {
                            "column": col,
                            "zscore_anomalies": z_count,
                            "iqr_outliers": iqr_count,
                            "min_value": round(float(s.min()), 2),
                            "max_value": round(float(s.max()), 2),
                            "mean_value": round(mean, 2),
                        }
                    )
            if anomalies:
                top_anom = max(anomalies, key=lambda a: a["iqr_outliers"] + a["zscore_anomalies"])
                insights.append(
                    f"Anomaly alert: '{top_anom['column']}' has {top_anom['iqr_outliers']} IQR outlier(s) "
                    f"and {top_anom['zscore_anomalies']} extreme z-score value(s) (range {top_anom['min_value']:,.2f} to {top_anom['max_value']:,.2f})."
                )

            # 6. Cleaning impact insight
            if cleaning_report:
                ba = cleaning_report.get("before_after", {})
                if ba.get("duplicates_removed", 0) > 0:
                    insights.append(
                        f"Auto-cleaning removed {ba['duplicates_removed']:,} exact duplicate row(s); "
                        "original unmodified records remain safely preserved in 'raw_data'."
                    )
                if ba.get("empty_cols_dropped"):
                    insights.append(
                        f"Auto-cleaning dropped {len(ba['empty_cols_dropped'])} completely empty column(s): "
                        f"{', '.join(ba['empty_cols_dropped'])}."
                    )
                pending = len(cleaning_report.get("pending_approvals", []))
                if pending > 0:
                    insights.append(
                        f"{pending} risky cleaning suggestion(s) (missing-value imputation, sparse columns, or outlier capping) "
                        "are awaiting your approval in the Data Cleaning tab."
                    )

            if not insights:
                insights.append(
                    f"Dataset '{dataset_name}' loaded with {total_rows:,} rows and {len(columns_info)} columns ({completeness_pct:.1f}% complete)."
                )

            # Generate dataset-specific starter questions strictly from REAL columns
            suggested_questions: list[str] = [
                f"Give me an overview of {dataset_name}",
                "How many missing values and duplicates are in this dataset?",
            ]
            if primary_metric and primary_cat:
                suggested_questions.append(f"Total {primary_metric} by {primary_cat}")
            if primary_metric and primary_date:
                suggested_questions.append(f"Show {primary_metric} trend by month")
            if primary_metric:
                suggested_questions.append(f"Detect outliers in {primary_metric}")
            if len(numeric_cols) >= 2:
                suggested_questions.append("Show correlation between numeric columns")

            return {
                "dataset_name": dataset_name,
                "generated_at_utc": datetime.now(tz=UTC).isoformat(),
                "overview": {
                    "row_count": total_rows,
                    "raw_row_count": raw_rows,
                    "column_count": len(columns_info),
                    "numeric_columns": numeric_cols,
                    "date_columns": date_cols,
                    "categorical_columns": cat_cols,
                    "completeness_pct": completeness_pct,
                    "total_missing_cells": total_nulls,
                    "duplicate_rows": dup_count,
                    "primary_metric": primary_metric,
                    "primary_date": primary_date,
                    "primary_category": primary_cat,
                },
                "kpis": kpis,
                "columns": columns_info,
                "numeric_stats": numeric_stats,
                "charts": charts,
                "correlations": correlations[:15],
                "anomalies": anomalies,
                "insights": insights,
                "suggested_questions": suggested_questions[:6],
            }
        finally:
            conn.close()
