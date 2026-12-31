"""Automatic safe data cleaning, anomaly flagging, approval workflow, and before/after reporting."""

from __future__ import annotations

import re
from datetime import UTC, datetime
from typing import Any

import numpy as np
import pandas as pd

_NULL_TOKENS = frozenset({"", "na", "n/a", "null", "none", "nan", "-", "--", "?", "missing", "nil"})
_CURRENCY_RE = re.compile(
    r"^[\s$€£₹R]*-?\d{1,3}(?:,\d{3})*(?:\.\d+)?[\s%]*$|^[\s$€£₹R]*-?\d+(?:\.\d+)?[\s%]*$"
)


def _normalize_null_tokens(series: pd.Series) -> tuple[pd.Series, int]:
    """Convert common textual null placeholders ('N/A', 'null', '-', '') into real NaN."""
    if not (pd.api.types.is_object_dtype(series) or pd.api.types.is_string_dtype(series)):
        return series, 0
    s_str = series.astype("string")
    stripped = s_str.str.strip()
    is_placeholder = stripped.str.lower().isin(_NULL_TOKENS) & series.notna()
    count = int(is_placeholder.sum())
    if count > 0:
        out = series.copy()
        out = out.mask(is_placeholder, np.nan)
        return out, count
    return series, 0


def _try_parse_numeric_column(series: pd.Series) -> tuple[pd.Series | None, int]:
    """Safely convert numeric-looking text columns (e.g. '$1,234.50', '45%') into float."""
    if pd.api.types.is_numeric_dtype(series) or pd.api.types.is_bool_dtype(series):
        return None, 0
    non_null = series.dropna()
    if len(non_null) < 2:
        return None, 0
    sample = non_null.astype(str).str.strip()
    match_ratio = float(sample.str.match(_CURRENCY_RE).mean())
    if match_ratio < 0.80:
        return None, 0

    cleaned = (
        series.astype("string")
        .str.strip()
        .str.replace(r"^[R$€£₹\s]+", "", regex=True)
        .str.replace(",", "", regex=False)
        .str.replace("%", "", regex=False)
    )
    converted = pd.to_numeric(cleaned, errors="coerce")
    coerced_bad = int((series.notna() & converted.isna()).sum())
    return converted, coerced_bad


def _try_parse_date_column(series: pd.Series, col_name: str) -> tuple[pd.Series | None, int]:
    """Deterministically parse mixed ISO and DD/MM/YYYY date columns when confident."""
    if pd.api.types.is_datetime64_any_dtype(series):
        return None, 0
    if pd.api.types.is_numeric_dtype(series) or pd.api.types.is_bool_dtype(series):
        return None, 0
    non_null = series.dropna()
    if len(non_null) < 2:
        return None, 0

    name_hint = any(
        tok in col_name.lower()
        for tok in ("date", "time", "timestamp", "created", "updated", "month", "day")
    )
    sample = non_null.astype(str).str.strip().head(50)
    date_like = sample.str.match(
        r"^(\d{4}[-/]\d{1,2}[-/]\d{1,2}|\d{1,2}[-/]\d{1,2}[-/]\d{2,4}|[A-Za-z]{3,9}\s+\d{1,2},?\s+\d{4})"
    )
    if not name_hint and float(date_like.mean()) < 0.80:
        return None, 0
    if name_hint and float(date_like.mean()) < 0.60:
        return None, 0

    parsed_list: list[Any] = []
    mixed_count = 0
    for val in series:
        if pd.isna(val) or not str(val).strip():
            parsed_list.append(pd.NaT)
            continue
        text = str(val).strip()
        if "/" in text:
            mixed_count += 1
            # Prefer dayfirst for DD/MM/YYYY when first part > 12, else parse carefully
            first_part = text.split("/", 1)[0]
            use_dayfirst = first_part.isdigit() and int(first_part) > 12
            ts = pd.to_datetime(text, dayfirst=use_dayfirst, errors="coerce")
        else:
            ts = pd.to_datetime(text, errors="coerce")
        parsed_list.append(ts)

    parsed_series = pd.Series(parsed_list, index=series.index)
    valid_ratio = float(parsed_series.notna().sum() / max(1, len(non_null)))
    if valid_ratio >= 0.75:
        return parsed_series, mixed_count
    return None, 0


def _standardize_category_casing(series: pd.Series) -> tuple[pd.Series, int]:
    """Canonicalize inconsistent casing/spacing in low-cardinality categorical text columns."""
    if not (pd.api.types.is_object_dtype(series) or pd.api.types.is_string_dtype(series)):
        return series, 0
    non_null = series.dropna().astype(str).str.strip()
    if len(non_null) < 3:
        return series, 0
    nunique_raw = non_null.nunique()
    nunique_lower = non_null.str.lower().nunique()
    # Only standardize when multiple raw casings actually collapse cleanly
    if nunique_lower == nunique_raw or nunique_lower > min(100, int(len(non_null) * 0.5) + 1):
        return series, 0

    # Pick the most frequent spelling for each lowercase key.
    # On frequency ties, prefer Title Case > UPPERCASE > mixed case > lowercase
    # so abbreviations like "HR"/"USA" stay intact and tied labels render cleanly.
    counts = non_null.value_counts()
    grouped: dict[str, list[tuple[int, int, str]]] = {}
    for val, cnt in counts.items():
        s_val = str(val)
        key = s_val.lower()
        if s_val == s_val.title():
            case_rank = 0
        elif s_val.isupper():
            case_rank = 1
        elif not s_val.islower():
            case_rank = 2
        else:
            case_rank = 3
        grouped.setdefault(key, []).append((-int(cnt), case_rank, s_val))

    canon_map: dict[str, str] = {key: min(items)[2] for key, items in grouped.items()}

    out = series.copy()
    changed = 0
    mask = out.notna()
    mapped = out.loc[mask].astype(str).str.strip().str.lower().map(canon_map)
    orig_vals = out.loc[mask].astype(str).str.strip()
    changed = int((mapped != orig_vals).sum())
    if changed > 0:
        out.loc[mask] = mapped.values
        return out, changed
    return series, 0


def _compute_outlier_actions(df: pd.DataFrame) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Detect IQR outliers in numeric columns and return summary + approval-required actions."""
    summaries: list[dict[str, Any]] = []
    actions: list[dict[str, Any]] = []
    for col in df.columns:
        if not pd.api.types.is_numeric_dtype(df[col]) or pd.api.types.is_bool_dtype(df[col]):
            continue
        s = df[col].dropna()
        if len(s) < 8 or s.nunique() < 4:
            continue
        q1 = float(s.quantile(0.25))
        q3 = float(s.quantile(0.75))
        iqr = q3 - q1
        if iqr <= 0:
            continue
        lower = q1 - 1.5 * iqr
        upper = q3 + 1.5 * iqr
        out_count = int(((s < lower) | (s > upper)).sum())
        if out_count > 0:
            summaries.append(
                {
                    "column": col,
                    "outlier_count": out_count,
                    "pct_rows": round(100.0 * out_count / max(1, len(s)), 2),
                    "lower_bound": round(lower, 4),
                    "upper_bound": round(upper, 4),
                    "min_value": round(float(s.min()), 4),
                    "max_value": round(float(s.max()), 4),
                }
            )
            actions.append(
                {
                    "action_id": f"cap_outliers:{col}",
                    "action_type": "cap_outliers",
                    "column": col,
                    "risk": "medium",
                    "description": (
                        f"Cap {out_count} outlier(s) in '{col}' to IQR bounds "
                        f"[{lower:,.2f}, {upper:,.2f}] (preserves rows)."
                    ),
                    "affected_rows": out_count,
                    "params": {"lower": lower, "upper": upper},
                }
            )
    return summaries, actions


def _compute_missing_actions(df: pd.DataFrame) -> list[dict[str, Any]]:
    """Suggest approval-required cleaning actions for missing values and sparse columns."""
    actions: list[dict[str, Any]] = []
    total_rows = max(1, len(df))
    for col in df.columns:
        null_count = int(df[col].isna().sum())
        if null_count == 0:
            continue
        null_pct = (null_count / total_rows) * 100.0
        if null_pct > 50.0:
            actions.append(
                {
                    "action_id": f"drop_column:{col}",
                    "action_type": "drop_column",
                    "column": col,
                    "risk": "high",
                    "description": (
                        f"Drop sparse column '{col}' ({null_count:,} missing, {null_pct:.1f}% empty)."
                    ),
                    "affected_rows": null_count,
                    "params": {},
                }
            )
        elif pd.api.types.is_numeric_dtype(df[col]) and not pd.api.types.is_bool_dtype(df[col]):
            median_val = float(df[col].median()) if df[col].notna().any() else 0.0
            actions.append(
                {
                    "action_id": f"impute_median:{col}",
                    "action_type": "impute_median",
                    "column": col,
                    "risk": "medium",
                    "description": (
                        f"Fill {null_count:,} missing value(s) in numeric column '{col}' "
                        f"with median ({median_val:,.2f})."
                    ),
                    "affected_rows": null_count,
                    "params": {"value": median_val},
                }
            )
        elif pd.api.types.is_object_dtype(df[col]) or pd.api.types.is_string_dtype(df[col]):
            actions.append(
                {
                    "action_id": f"fill_unknown:{col}",
                    "action_type": "fill_unknown",
                    "column": col,
                    "risk": "low",
                    "description": (
                        f"Fill {null_count:,} missing value(s) in '{col}' with 'Unknown'."
                    ),
                    "affected_rows": null_count,
                    "params": {"value": "Unknown"},
                }
            )
    return actions


def auto_clean_dataframe(raw_df: pd.DataFrame) -> tuple[pd.DataFrame, dict[str, Any]]:
    """Run safe automatic cleaning on a copy of *raw_df* and return (clean_df, report)."""
    now = datetime.now(tz=UTC).isoformat()
    df = raw_df.copy()

    rows_before = int(len(df))
    cols_before = int(len(df.columns))
    nulls_before = int(df.isna().sum().sum())
    dup_rows_before = int(df.duplicated().sum())

    cleaning_log: list[dict[str, Any]] = []
    empty_cols_dropped: list[str] = []
    whitespace_trimmed = 0
    placeholders_normalized = 0
    date_cols_parsed: list[str] = []
    numeric_cols_coerced: list[str] = []
    category_cols_standardized: list[str] = []

    # 1. Trim whitespace & normalize textual null placeholders (safe) FIRST
    # so columns containing only '-', 'N/A', 'null', or whitespace are caught as empty.
    for col in list(df.columns):
        if pd.api.types.is_object_dtype(df[col]) or pd.api.types.is_string_dtype(df[col]):
            orig_s = df[col]
            mask = orig_s.notna()
            if mask.any():
                raw_vals = orig_s.loc[mask].astype(str)
                trimmed = raw_vals.str.replace(r"[\x00-\x1f\x7f]+", " ", regex=True).str.strip()
                diff_cnt = int((raw_vals != trimmed).sum())
                if diff_cnt > 0:
                    df.loc[mask, col] = trimmed.values
                    whitespace_trimmed += diff_cnt
                    cleaning_log.append(
                        {
                            "timestamp": now,
                            "mode": "auto",
                            "rule": "trim_whitespace",
                            "column": col,
                            "affected": diff_cnt,
                            "summary": f"Trimmed whitespace / control chars in {diff_cnt:,} cell(s) of '{col}'.",
                        }
                    )
            df[col], norm_cnt = _normalize_null_tokens(df[col])
            if norm_cnt > 0:
                placeholders_normalized += norm_cnt
                cleaning_log.append(
                    {
                        "timestamp": now,
                        "mode": "auto",
                        "rule": "normalize_null_tokens",
                        "column": col,
                        "affected": norm_cnt,
                        "summary": f"Converted {norm_cnt:,} placeholder value(s) (e.g. N/A, null, -) to NULL in '{col}'.",
                    }
                )

    # 2. Drop 100% empty columns (safe)
    for col in list(df.columns):
        s = df[col]
        all_empty = bool(s.isna().all()) or (
            (pd.api.types.is_object_dtype(s) or pd.api.types.is_string_dtype(s))
            and bool(s.dropna().astype(str).str.strip().eq("").all())
        )
        if all_empty:
            df = df.drop(columns=[col])
            empty_cols_dropped.append(col)
            cleaning_log.append(
                {
                    "timestamp": now,
                    "mode": "auto",
                    "rule": "drop_empty_column",
                    "column": col,
                    "affected": rows_before,
                    "summary": f"Dropped completely empty column '{col}'.",
                }
            )

    # 3. Safe numeric coercion for currency/formatted numeric text columns
    for col in list(df.columns):
        converted_num, bad_cnt = _try_parse_numeric_column(df[col])
        if converted_num is not None:
            df[col] = converted_num
            numeric_cols_coerced.append(col)
            cleaning_log.append(
                {
                    "timestamp": now,
                    "mode": "auto",
                    "rule": "parse_numeric_column",
                    "column": col,
                    "affected": int(converted_num.notna().sum()),
                    "summary": (
                        f"Converted formatted text column '{col}' to numeric"
                        + (f" ({bad_cnt} unparseable values set to NULL)." if bad_cnt else ".")
                    ),
                }
            )

    # 4. Safe date parsing for mixed ISO / DD/MM/YYYY date columns
    for col in list(df.columns):
        parsed_dt, mixed_cnt = _try_parse_date_column(df[col], col)
        if parsed_dt is not None:
            df[col] = parsed_dt
            date_cols_parsed.append(col)
            cleaning_log.append(
                {
                    "timestamp": now,
                    "mode": "auto",
                    "rule": "parse_date_column",
                    "column": col,
                    "affected": int(parsed_dt.notna().sum()),
                    "summary": (
                        f"Parsed '{col}' as datetime"
                        + (
                            f" (normalized {mixed_cnt} slash-delimited dates)."
                            if mixed_cnt
                            else "."
                        )
                    ),
                }
            )

    # 5. Deduplicate exact duplicate rows first so repeated raw duplicates do not
    # skew category-casing frequency votes.
    exact_dups = int(df.duplicated().sum())
    if exact_dups > 0:
        df = df.drop_duplicates(keep="first").reset_index(drop=True)

    # 6. Standardize inconsistent category casing (safe canonicalization)
    for col in list(df.columns):
        std_s, changed_cnt = _standardize_category_casing(df[col])
        if changed_cnt > 0:
            df[col] = std_s
            category_cols_standardized.append(col)
            cleaning_log.append(
                {
                    "timestamp": now,
                    "mode": "auto",
                    "rule": "standardize_category_casing",
                    "column": col,
                    "affected": changed_cnt,
                    "summary": f"Standardized inconsistent casing in {changed_cnt:,} cell(s) of '{col}'.",
                }
            )

    # 6b. Remove any additional exact duplicates surfaced after casing canonicalization
    extra_dups = int(df.duplicated().sum())
    if extra_dups > 0:
        df = df.drop_duplicates(keep="first").reset_index(drop=True)
        exact_dups += extra_dups
    if exact_dups > 0:
        cleaning_log.append(
            {
                "timestamp": now,
                "mode": "auto",
                "rule": "drop_exact_duplicates",
                "column": "*",
                "affected": exact_dups,
                "summary": f"Removed {exact_dups:,} exact duplicate row(s) (preserved original in raw_data).",
            }
        )

    # 7. Detect risky/approval-required actions (missing values, sparse cols, outliers)
    outlier_summary, outlier_actions = _compute_outlier_actions(df)
    missing_actions = _compute_missing_actions(df)
    pending_actions = missing_actions + outlier_actions

    rows_after = int(len(df))
    cols_after = int(len(df.columns))
    nulls_after = int(df.isna().sum().sum())

    report: dict[str, Any] = {
        "cleaned_at_utc": now,
        "before_after": {
            "rows_before": rows_before,
            "rows_after": rows_after,
            "cols_before": cols_before,
            "cols_after": cols_after,
            "duplicates_detected": dup_rows_before,
            "duplicates_removed": exact_dups,
            "nulls_before": nulls_before,
            "nulls_after": nulls_after,
            "empty_cols_dropped": empty_cols_dropped,
            "whitespace_cells_trimmed": whitespace_trimmed,
            "placeholders_normalized": placeholders_normalized,
            "numeric_cols_coerced": numeric_cols_coerced,
            "date_cols_parsed": date_cols_parsed,
            "category_cols_standardized": category_cols_standardized,
        },
        "outlier_summary": outlier_summary,
        "cleaning_log": cleaning_log,
        "pending_approvals": pending_actions,
        "approved_actions": [],
    }
    return df, report


def apply_approved_actions(
    df: pd.DataFrame,
    report: dict[str, Any],
    action_ids: list[str],
) -> tuple[pd.DataFrame, dict[str, Any], list[str]]:
    """Apply explicitly user-approved risky cleaning actions and refresh logs/report."""
    now = datetime.now(tz=UTC).isoformat()
    pending_map = {a["action_id"]: a for a in report.get("pending_approvals", [])}
    out = df.copy()
    applied: list[str] = []
    remaining_pending: list[dict[str, Any]] = []
    log = list(report.get("cleaning_log", []))
    approved_list = list(report.get("approved_actions", []))

    for aid in action_ids:
        action = pending_map.get(aid)
        if not action:
            continue
        col = action["column"]
        atype = action["action_type"]
        if col not in out.columns:
            continue

        affected = 0
        if atype == "drop_column":
            affected = int(len(out))
            out = out.drop(columns=[col])
            summary = f"Approved: dropped sparse column '{col}'."
        elif atype == "impute_median":
            val = float(action["params"]["value"])
            affected = int(out[col].isna().sum())
            out[col] = out[col].fillna(val)
            summary = (
                f"Approved: filled {affected:,} missing value(s) in '{col}' with median {val:,.2f}."
            )
        elif atype == "fill_unknown":
            text_val = str(action["params"].get("value", "Unknown"))
            affected = int(out[col].isna().sum())
            out[col] = out[col].fillna(text_val)
            summary = (
                f"Approved: filled {affected:,} missing value(s) in '{col}' with '{text_val}'."
            )
        elif atype == "cap_outliers":
            lower = float(action["params"]["lower"])
            upper = float(action["params"]["upper"])
            mask = (out[col] < lower) | (out[col] > upper)
            affected = int(mask.sum())
            out[col] = out[col].clip(lower=lower, upper=upper)
            summary = f"Approved: capped {affected:,} outlier(s) in '{col}' to [{lower:,.2f}, {upper:,.2f}]."
        else:
            continue

        applied.append(aid)
        approved_list.append({**action, "applied_at": now, "affected_rows": affected})
        log.append(
            {
                "timestamp": now,
                "mode": "approved",
                "rule": atype,
                "column": col,
                "affected": affected,
                "summary": summary,
            }
        )

    for action in report.get("pending_approvals", []):
        if action["action_id"] not in applied:
            remaining_pending.append(action)

    updated_report = dict(report)
    ba = dict(report.get("before_after", {}))
    ba["rows_after"] = int(len(out))
    ba["cols_after"] = int(len(out.columns))
    ba["nulls_after"] = int(out.isna().sum().sum())
    updated_report["before_after"] = ba
    updated_report["cleaning_log"] = log
    updated_report["pending_approvals"] = remaining_pending
    updated_report["approved_actions"] = approved_list
    updated_report["cleaned_at_utc"] = now
    return out, updated_report, applied
