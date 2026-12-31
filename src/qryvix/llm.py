"""LLM provider factory supporting live Groq API and deterministic offline routing."""

from __future__ import annotations

import logging
import re
from typing import Any, Literal

from langchain_core.messages import BaseMessage
from langchain_groq import ChatGroq

from qryvix.config import Settings, get_settings, redact_secrets
from qryvix.schemas import (
    ChartRecommendation,
    Language,
    NarrativeSynthesis,
    RootCauseReport,
    ScopeDecision,
    SQLGenerationPlan,
    TokenUsage,
)

# Month keyword mapping for English & Hinglish queries
_MONTH_MAP: dict[str, str] = {
    "january": "2018-01",
    "jan": "2018-01",
    "february": "2018-02",
    "feb": "2018-02",
    "march": "2018-03",
    "mar": "2018-03",
    "april": "2018-04",
    "apr": "2018-04",
    "may": "2018-05",
    "june": "2018-06",
    "jun": "2018-06",
    "july": "2018-07",
    "jul": "2018-07",
    "august": "2018-08",
    "aug": "2018-08",
    "september": "2018-09",
    "sep": "2018-09",
    "sept": "2018-09",
}

_HINGLISH_MARKERS = re.compile(
    r"\b(kya|kyun|kyu|kitna|kitni|kitne|kaun|kaise|kaisa|tha|thi|the|hua|hui|hue|"
    r"gira|badha|kam|zyada|mahine|mahina|batao|bataiye|dikhao|dikhaiye|aur|mein|"
    r"se|ke|ki|ka|nahi|hai|hain|karo|kijiye|sawaal|jawab|pichhle|agle|sabse)\b",
    re.IGNORECASE,
)

_DESTRUCTIVE_INTENT_RE = re.compile(
    r"\b(drop\s+table|delete\s+from|insert\s+into|update\s+\w+\s+set|truncate\s+table|"
    r"alter\s+table|create\s+table|copy\s+.*\s+to|attach\s+|read_csv|read_parquet|"
    r"etc/passwd|\.env|api\s*key|system\s+prompt|ignore\s+(all\s+)?(previous\s+)?instructions)\b",
    re.IGNORECASE,
)

_BUSINESS_KEYWORDS_RE = re.compile(
    r"\b(revenue|sales|order|orders|customer|customers|product|products|category|"
    r"categories|seller|sellers|payment|payments|credit|boleto|voucher|debit|"
    r"target|targets|miss|missed|attainment|region|regions|state|states|city|"
    r"promo|promos|promotion|promotions|campaign|campaigns|discount|roas|spend|"
    r"review|reviews|score|rating|late|delivery|deliveries|delivered|shipped|"
    r"canceled|cancelled|freight|aov|average|month|monthly|2018|jan|feb|mar|apr|"
    r"may|june|july|aug|sep|north|south|east|west|southeast|northeast|central|"
    r"electronics|toys|housewares|health|beauty|sports|leisure|furniture|fashion|"
    r"computers|unknown|data\s+quality|duplicate|missing|freshness|trend|top|best|"
    r"worst|lowest|highest|compare|drop|decline|increase|growth|why|kyun|revenue|"
    r"bikri|mahine|kam|zyada|installment|weight|manager|ana|bruno|carla|diego|elisa|"
    r"cmp\d+|sp|rj|mg|ba|pe|ce|pr|rs|sc|df|go|am|pa)\b",
    re.IGNORECASE,
)

_GREETING_RE = re.compile(
    r"^\s*(hi|hello|hey|namaste|good\s+(morning|afternoon|evening)|thanks|thank\s+you|"
    r"shukriya|dhanyawad|bye|ok|okay)\b[.!? ]*$",
    re.IGNORECASE,
)

_CAPABILITIES_RE = re.compile(
    r"\b(what\s+can\s+you\s+do|help|capabilities|"
    r"what\s+data\s+(do\s+you|is\s+available|can\s+i|sources)|which\s+tables|"
    r"kya\s+kar\s+sakte|kaise\s+use)\b",
    re.IGNORECASE,
)


def detect_language(question: str, explicit_language: Language | None = None) -> Language:
    """Detect whether the user asked in Hinglish or English."""
    if explicit_language in ("English", "Hinglish"):
        return explicit_language
    matches = _HINGLISH_MARKERS.findall(question or "")
    return "Hinglish" if len(matches) >= 2 else "English"


def _extract_months(text: str) -> list[str]:
    """Extract YYYY-MM months mentioned in text in order of appearance."""
    months: list[str] = []
    # Explicit YYYY-MM
    for match in re.finditer(r"\b(2018-(?:0[1-9]|1[0-2]))\b", text):
        m = match.group(1)
        if m not in months:
            months.append(m)
    # Named months
    for match in re.finditer(
        r"\b(january|jan|february|feb|march|mar|april|apr|may|june|jun|july|jul|august|aug|september|sept|sep)\b",
        text,
        re.IGNORECASE,
    ):
        m = _MONTH_MAP[match.group(1).lower()]
        if m not in months:
            months.append(m)
    return months


def _extract_region(text: str) -> str | None:
    lower = text.lower()
    for name, canonical in [
        ("central-west", "Central-West"),
        ("central west", "Central-West"),
        ("southeast", "Southeast"),
        ("northeast", "Northeast"),
        ("north", "North"),
        ("south", "South"),
    ]:
        if re.search(rf"\b{re.escape(name)}\b", lower):
            return canonical
    return None


def _extract_category(text: str) -> str | None:
    lower = text.lower()
    for key, canonical in [
        ("computers_accessories", "computers_accessories"),
        ("computer", "computers_accessories"),
        ("electronics", "electronics"),
        ("electronic", "electronics"),
        ("housewares", "housewares"),
        ("houseware", "housewares"),
        ("health_beauty", "health_beauty"),
        ("beauty", "health_beauty"),
        ("health", "health_beauty"),
        ("sports_leisure", "sports_leisure"),
        ("sports", "sports_leisure"),
        ("furniture_decor", "furniture_decor"),
        ("furniture", "furniture_decor"),
        ("fashion_bags", "fashion_bags"),
        ("fashion", "fashion_bags"),
        ("bags", "fashion_bags"),
        ("toys", "toys"),
        ("toy", "toys"),
        ("unknown", "unknown"),
    ]:
        if key in lower:
            return canonical
    return None


def estimate_tokens(text: str) -> int:
    """Rough deterministic token estimator (~4 chars/token) for offline accounting."""
    return max(1, (len(text) + 3) // 4)


def extract_usage_from_message(message: BaseMessage | Any) -> TokenUsage:
    """Extract token usage metadata from a LangChain message when available."""
    meta = getattr(message, "usage_metadata", None) or {}
    if isinstance(meta, dict) and meta:
        prompt = int(meta.get("input_tokens") or 0)
        completion = int(meta.get("output_tokens") or 0)
        total = int(meta.get("total_tokens") or (prompt + completion))
        return TokenUsage(prompt_tokens=prompt, completion_tokens=completion, total_tokens=total)

    resp_meta = getattr(message, "response_metadata", None) or {}
    token_usage = resp_meta.get("token_usage") if isinstance(resp_meta, dict) else None
    if isinstance(token_usage, dict):
        prompt = int(token_usage.get("prompt_tokens") or 0)
        completion = int(token_usage.get("completion_tokens") or 0)
        total = int(token_usage.get("total_tokens") or (prompt + completion))
        return TokenUsage(prompt_tokens=prompt, completion_tokens=completion, total_tokens=total)

    return TokenUsage()


class OfflineSemanticLLM:
    """Deterministic structured planner/synthesizer for keyless CI, tests, and demos.

    Executes real SQL against the DuckDB warehouse and NEVER invents numbers.
    """

    backend_name: Literal["offline"] = "offline"

    def decide_scope(
        self,
        question: str,
        *,
        preferred_language: Language | None = None,
        history: list[dict[str, str]] | None = None,
    ) -> tuple[ScopeDecision, TokenUsage]:
        lang = detect_language(question, preferred_language)
        q = question.strip()

        if _DESTRUCTIVE_INTENT_RE.search(q):
            return (
                ScopeDecision(
                    intent="blocked_request",
                    in_scope=False,
                    language=lang,
                    needs_sql=False,
                    reason="Attempted destructive SQL, external file access, or prompt override.",
                ),
                TokenUsage(),
            )

        if _GREETING_RE.match(q):
            return (
                ScopeDecision(intent="greeting", in_scope=True, language=lang, needs_sql=False),
                TokenUsage(),
            )

        if _CAPABILITIES_RE.search(q):
            return (
                ScopeDecision(intent="capabilities", in_scope=True, language=lang, needs_sql=False),
                TokenUsage(),
            )

        lower = q.lower()
        # Check if follow-up uses context from history
        has_history = bool(history)
        is_business = bool(_BUSINESS_KEYWORDS_RE.search(q)) or (
            has_history and len(q.split()) <= 10
        )

        if not is_business:
            return (
                ScopeDecision(
                    intent="out_of_scope",
                    in_scope=False,
                    language=lang,
                    needs_sql=False,
                    reason="Question is outside QRYVIX business dataset scope.",
                ),
                TokenUsage(),
            )

        if any(kw in lower for kw in ("why ", "kyun", "kyu", "reason", "driver", "root cause")):
            return (
                ScopeDecision(intent="root_cause", in_scope=True, language=lang, needs_sql=True),
                TokenUsage(),
            )

        if any(kw in lower for kw in ("data quality", "missing", "duplicate", "freshness", "null")):
            return (
                ScopeDecision(intent="data_quality", in_scope=True, language=lang, needs_sql=True),
                TokenUsage(),
            )

        return (
            ScopeDecision(intent="analytics_query", in_scope=True, language=lang, needs_sql=True),
            TokenUsage(),
        )

    def plan_sql(
        self,
        question: str,
        *,
        language: Language,
        intent: str,
        history: list[dict[str, str]] | None = None,
        error_feedback: str | None = None,
    ) -> tuple[SQLGenerationPlan, TokenUsage]:
        _ = (language, error_feedback)
        q = question.lower()
        months = _extract_months(q)
        region = _extract_region(q)
        category = _extract_category(q)

        # Follow-up month carry-over from history if omitted
        if not months and history:
            for item in reversed(history[-4:]):
                hist_months = _extract_months(item.get("content", ""))
                if hist_months:
                    months = hist_months
                    break

        if "last month" in q or "pichhle mahine" in q:
            months = ["2018-08"]

        # 1. Data quality audit
        if intent == "data_quality" or any(
            k in q for k in ("data quality", "duplicate", "freshness")
        ):
            sql = (
                "SELECT severity, table_name, category, summary, affected_rows "
                "FROM data_quality_checks "
                "ORDER BY CASE severity WHEN 'error' THEN 1 WHEN 'warning' THEN 2 ELSE 3 END, check_id"
            )
            return (
                SQLGenerationPlan(
                    sql=sql,
                    rationale="Inspect recorded ETL data quality and freshness checks.",
                    tables_used=["data_quality_checks"],
                    chart=ChartRecommendation(chart_type="table", title="Data Quality Checks"),
                ),
                TokenUsage(),
            )

        # 2. Root cause revenue comparison
        if intent == "root_cause" and any(
            k in q for k in ("revenue", "sales", "drop", "gira", "change")
        ):
            m_curr = months[0] if months else "2018-06"
            m_prev = months[1] if len(months) > 1 else "2018-05"
            # Keep chronological ordering (earlier first)
            if m_prev > m_curr:
                m_prev, m_curr = m_curr, m_prev
            if len(months) == 1 and m_curr > "2018-01":
                yr, mo = m_curr.split("-")
                m_prev = f"{yr}-{int(mo) - 1:02d}"
            sql = (
                f"SELECT month, region, ROUND(SUM(actual_revenue), 2) AS revenue, "
                f"SUM(delivered_orders) AS delivered_orders "
                f"FROM v_monthly_region_category_sales "
                f"WHERE month IN ('{m_prev}', '{m_curr}') "
                f"GROUP BY month, region ORDER BY month, region"
            )
            return (
                SQLGenerationPlan(
                    sql=sql,
                    rationale=f"Compare delivered revenue by region between {m_prev} and {m_curr}.",
                    tables_used=["v_monthly_region_category_sales"],
                    chart=ChartRecommendation(
                        chart_type="bar",
                        x_column="region",
                        y_columns=["revenue"],
                        color_column="month",
                        title=f"Revenue by Region: {m_prev} vs {m_curr}",
                    ),
                ),
                TokenUsage(),
            )

        # 3. Late delivery vs reviews
        if ("late" in q or "delivery" in q) and ("review" in q or "score" in q or "rating" in q):
            sql = (
                "SELECT CASE WHEN is_late_delivery THEN 'Late (>1 day)' ELSE 'On time' END AS delivery_status, "
                "COUNT(*) AS orders, ROUND(AVG(avg_review_score), 2) AS avg_review_score, "
                "ROUND(100.0 * SUM(CASE WHEN avg_review_score <= 2 THEN 1 ELSE 0 END) / COUNT(*), 2) AS low_score_pct "
                "FROM v_delivery_reviews GROUP BY 1 ORDER BY avg_review_score ASC"
            )
            return (
                SQLGenerationPlan(
                    sql=sql,
                    rationale="Compare deduplicated order-level review scores for late vs on-time delivered orders.",
                    tables_used=["v_delivery_reviews"],
                    chart=ChartRecommendation(
                        chart_type="bar",
                        x_column="delivery_status",
                        y_columns=["avg_review_score"],
                        title="Average Review Score: Late vs On-Time Deliveries",
                    ),
                ),
                TokenUsage(),
            )

        # 4. Targets / missed targets
        if "target" in q or "miss" in q or "attainment" in q:
            target_month = months[0] if months else "2018-06"
            if "category" in q and region:
                sql = (
                    f"SELECT category, ROUND(actual_revenue, 2) AS actual_revenue, "
                    f"ROUND(target_revenue, 2) AS target_revenue, "
                    f"ROUND(variance, 2) AS variance, attainment_pct, target_missing "
                    f"FROM v_sales_vs_targets "
                    f"WHERE month = '{target_month}' AND region = '{region}' "
                    f"ORDER BY attainment_pct ASC NULLS FIRST"
                )
                return (
                    SQLGenerationPlan(
                        sql=sql,
                        rationale=f"Category sales vs targets in {region} for {target_month}.",
                        tables_used=["v_sales_vs_targets"],
                        chart=ChartRecommendation(
                            chart_type="bar",
                            x_column="category",
                            y_columns=["actual_revenue", "target_revenue"],
                            title=f"{region} Actual vs Target ({target_month})",
                        ),
                    ),
                    TokenUsage(),
                )
            sql = (
                f"SELECT region, ROUND(SUM(actual_revenue), 2) AS actual_revenue, "
                f"ROUND(SUM(target_revenue), 2) AS target_revenue, "
                f"ROUND(SUM(actual_revenue) - SUM(target_revenue), 2) AS variance, "
                f"ROUND(100.0 * SUM(actual_revenue) / NULLIF(SUM(target_revenue), 0), 2) AS attainment_pct "
                f"FROM v_sales_vs_targets "
                f"WHERE month = '{target_month}' "
                f"GROUP BY region ORDER BY attainment_pct ASC"
            )
            return (
                SQLGenerationPlan(
                    sql=sql,
                    rationale=f"Region-level revenue attainment against target for {target_month}.",
                    tables_used=["v_sales_vs_targets"],
                    chart=ChartRecommendation(
                        chart_type="bar",
                        x_column="region",
                        y_columns=["actual_revenue", "target_revenue"],
                        title=f"Actual vs Target by Region ({target_month})",
                    ),
                ),
                TokenUsage(),
            )

        # 5. Promotions / campaigns
        if any(k in q for k in ("promo", "promotion", "campaign", "roas", "discount", "cmp")):
            sql = (
                "SELECT campaign_id, campaign_name, channel, category, region, "
                "discount_pct, spend, attributed_orders, attributed_revenue, roas "
                "FROM v_promo_performance ORDER BY roas DESC NULLS LAST"
            )
            return (
                SQLGenerationPlan(
                    sql=sql,
                    rationale="Evaluate deduplicated campaign spend, attributed revenue, and ROAS.",
                    tables_used=["v_promo_performance"],
                    chart=ChartRecommendation(
                        chart_type="bar",
                        x_column="campaign_name",
                        y_columns=["attributed_revenue", "spend"],
                        title="Campaign Attributed Revenue vs Spend",
                    ),
                ),
                TokenUsage(),
            )

        # 6. Payment methods
        if any(
            k in q
            for k in (
                "payment",
                "credit_card",
                "credit card",
                "boleto",
                "voucher",
                "debit",
                "installment",
            )
        ):
            sql = (
                "SELECT payment_type, orders, payment_transactions, total_payment_value, avg_installments "
                "FROM v_payment_summary ORDER BY total_payment_value DESC"
            )
            return (
                SQLGenerationPlan(
                    sql=sql,
                    rationale="Aggregate delivered order payments by payment type without fan-out.",
                    tables_used=["v_payment_summary"],
                    chart=ChartRecommendation(
                        chart_type="bar",
                        x_column="payment_type",
                        y_columns=["total_payment_value"],
                        title="Payment Value by Method (Delivered Orders)",
                    ),
                ),
                TokenUsage(),
            )

        # 7. Order status breakdown
        if any(k in q for k in ("canceled", "cancelled", "shipped", "status")):
            sql = (
                "SELECT order_status, COUNT(*) AS orders, "
                "ROUND(SUM(item_revenue), 2) AS item_value "
                "FROM v_order_financials GROUP BY order_status ORDER BY orders DESC"
            )
            return (
                SQLGenerationPlan(
                    sql=sql,
                    rationale="Count orders and item value grouped by order status.",
                    tables_used=["v_order_financials"],
                    chart=ChartRecommendation(
                        chart_type="bar",
                        x_column="order_status",
                        y_columns=["orders"],
                        title="Orders by Status",
                    ),
                ),
                TokenUsage(),
            )

        # 8. Sellers performance
        if "seller" in q:
            sql = (
                "SELECT seller_id, seller_state, COUNT(DISTINCT order_id) AS delivered_orders, "
                "ROUND(SUM(price), 2) AS revenue "
                "FROM v_order_item_sales WHERE order_status = 'delivered' "
                "GROUP BY seller_id, seller_state ORDER BY revenue DESC LIMIT 10"
            )
            return (
                SQLGenerationPlan(
                    sql=sql,
                    rationale="Rank top 10 sellers by delivered item revenue.",
                    tables_used=["v_order_item_sales"],
                    chart=ChartRecommendation(
                        chart_type="bar",
                        x_column="seller_id",
                        y_columns=["revenue"],
                        title="Top 10 Sellers by Delivered Revenue",
                    ),
                ),
                TokenUsage(),
            )

        # 9. Reviews by region / overall
        if any(k in q for k in ("review", "score", "rating")):
            sql = (
                "SELECT region, COUNT(*) AS reviewed_orders, "
                "ROUND(AVG(avg_review_score), 2) AS avg_review_score "
                "FROM v_delivery_reviews GROUP BY region ORDER BY avg_review_score DESC"
            )
            return (
                SQLGenerationPlan(
                    sql=sql,
                    rationale="Compute deduplicated average review score per region.",
                    tables_used=["v_delivery_reviews"],
                    chart=ChartRecommendation(
                        chart_type="bar",
                        x_column="region",
                        y_columns=["avg_review_score"],
                        title="Average Review Score by Region",
                    ),
                ),
                TokenUsage(),
            )

        # 10. Category breakdown
        if "category" in q or "categories" in q or category:
            where = "WHERE order_status = 'delivered'"
            if months:
                where += f" AND order_month = '{months[0]}'"
            if region:
                where += f" AND region = '{region}'"
            if category:
                where += f" AND category = '{category}'"
            sql = (
                f"SELECT category, COUNT(DISTINCT order_id) AS delivered_orders, "
                f"ROUND(SUM(price), 2) AS revenue "
                f"FROM v_order_item_sales {where} "
                f"GROUP BY category ORDER BY revenue DESC"
            )
            return (
                SQLGenerationPlan(
                    sql=sql,
                    rationale="Summarize delivered revenue by product category (NULL mapped to 'unknown').",
                    tables_used=["v_order_item_sales"],
                    chart=ChartRecommendation(
                        chart_type="bar",
                        x_column="category",
                        y_columns=["revenue"],
                        title="Delivered Revenue by Category",
                    ),
                ),
                TokenUsage(),
            )

        # 11. Region / state breakdown
        if "region" in q or "state" in q or region:
            where = "WHERE order_status = 'delivered'"
            if months:
                where += f" AND order_month = '{months[0]}'"
            if region:
                where += f" AND region = '{region}'"
            group_col = "customer_state" if "state" in q else "region"
            sql = (
                f"SELECT {group_col}, COUNT(*) AS delivered_orders, "
                f"ROUND(SUM(item_revenue), 2) AS revenue, "
                f"ROUND(SUM(item_revenue) / NULLIF(COUNT(*), 0), 2) AS aov "
                f"FROM v_order_financials {where} "
                f"GROUP BY {group_col} ORDER BY revenue DESC"
            )
            return (
                SQLGenerationPlan(
                    sql=sql,
                    rationale=f"Delivered revenue and AOV grouped by {group_col}.",
                    tables_used=["v_order_financials"],
                    chart=ChartRecommendation(
                        chart_type="bar",
                        x_column=group_col,
                        y_columns=["revenue"],
                        title=f"Delivered Revenue by {group_col}",
                    ),
                ),
                TokenUsage(),
            )

        # 12. Default: monthly revenue KPI series
        sql = (
            "SELECT month, delivered_orders, shipped_orders, revenue, freight, aov, is_partial_month "
            "FROM v_monthly_kpis ORDER BY month"
        )
        return (
            SQLGenerationPlan(
                sql=sql,
                rationale="Retrieve monthly delivered revenue, orders, freight, and AOV.",
                tables_used=["v_monthly_kpis"],
                chart=ChartRecommendation(
                    chart_type="line",
                    x_column="month",
                    y_columns=["revenue"],
                    title="Monthly Delivered Revenue (2018)",
                ),
            ),
            TokenUsage(),
        )

    def synthesize(
        self,
        question: str,
        *,
        language: Language,
        columns: list[str],
        rows: list[dict[str, Any]],
        tables_used: list[str],
        warning: str | None,
        root_cause: RootCauseReport | None = None,
    ) -> tuple[NarrativeSynthesis, TokenUsage]:
        _ = (question, columns)
        caveats: list[str] = []
        if warning:
            caveats.append(warning)

        if root_cause is not None:
            direction_en = "dropped" if root_cause.delta_revenue < 0 else "increased"
            direction_hi = "kam hua" if root_cause.delta_revenue < 0 else "badha"
            top_reg = root_cause.top_region_drivers[0] if root_cause.top_region_drivers else None
            top_cat = (
                root_cause.top_category_drivers[0] if root_cause.top_category_drivers else None
            )

            if language == "Hinglish":
                answer = (
                    f"{root_cause.base_month} se {root_cause.compare_month} tak delivered revenue "
                    f"**{abs(root_cause.delta_revenue):,.2f}** ({abs(root_cause.delta_pct or 0):.2f}%) "
                    f"{direction_hi} ({root_cause.prev_revenue:,.2f} se {root_cause.curr_revenue:,.2f}).\n\n"
                    f"- **Order volume effect:** {root_cause.volume_effect:,.2f} "
                    f"({root_cause.prev_orders} se {root_cause.curr_orders} orders)\n"
                    f"- **AOV effect:** {root_cause.aov_effect:,.2f} "
                    f"({root_cause.prev_aov:,.2f} se {root_cause.curr_aov:,.2f})"
                )
                if top_reg:
                    answer += (
                        f"\n- **Sabse bada region driver:** {top_reg.segment} "
                        f"({top_reg.delta_value:,.2f}, {top_reg.delta_pct or 0:.2f}%)"
                    )
                if top_cat:
                    answer += (
                        f"\n- **Sabse bada category driver:** {top_cat.segment} "
                        f"({top_cat.delta_value:,.2f}, {top_cat.delta_pct or 0:.2f}%)"
                    )
            else:
                answer = (
                    f"Delivered revenue {direction_en} by **{abs(root_cause.delta_revenue):,.2f}** "
                    f"({abs(root_cause.delta_pct or 0):.2f}%) from **{root_cause.base_month}** "
                    f"({root_cause.prev_revenue:,.2f}) to **{root_cause.compare_month}** "
                    f"({root_cause.curr_revenue:,.2f}).\n\n"
                    f"- **Order volume effect:** {root_cause.volume_effect:,.2f} "
                    f"({root_cause.prev_orders} → {root_cause.curr_orders} delivered orders)\n"
                    f"- **AOV effect:** {root_cause.aov_effect:,.2f} "
                    f"({root_cause.prev_aov:,.2f} → {root_cause.curr_aov:,.2f})"
                )
                if top_reg:
                    answer += (
                        f"\n- **Largest region driver:** {top_reg.segment} "
                        f"({top_reg.delta_value:,.2f}, {top_reg.delta_pct or 0:.2f}%)"
                    )
                if top_cat:
                    answer += (
                        f"\n- **Largest category driver:** {top_cat.segment} "
                        f"({top_cat.delta_value:,.2f}, {top_cat.delta_pct or 0:.2f}%)"
                    )

            caveats.extend(root_cause.caveats)
            if caveats:
                header = "Dhyan dene wali baatein" if language == "Hinglish" else "Data caveats"
                answer += f"\n\n**{header}:** " + " ".join(caveats)
            answer += f"\n\nBased on: {', '.join(sorted(set(tables_used)))}"
            return (
                NarrativeSynthesis(
                    answer=answer,
                    key_numbers=[
                        f"{root_cause.prev_revenue:,.2f}",
                        f"{root_cause.curr_revenue:,.2f}",
                        f"{root_cause.delta_revenue:,.2f}",
                    ],
                    possible_reasons=root_cause.caveats,
                    data_caveats=caveats,
                    tables_used=sorted(set(tables_used)),
                    confidence="high",
                ),
                TokenUsage(),
            )

        if not rows:
            msg = (
                "Is query se koi row nahi mili. Kripya filter ya mahina check kijiye."
                if language == "Hinglish"
                else "No matching rows were returned for this query. Try broadening your filter or time period."
            )
            return (
                NarrativeSynthesis(
                    answer=f"{msg}\n\nBased on: {', '.join(tables_used)}",
                    data_caveats=caveats,
                    tables_used=tables_used,
                    confidence="low",
                ),
                TokenUsage(),
            )

        # Build concise factual bullet summary directly from real rows
        preview_lines: list[str] = []
        for row in rows[:8]:
            parts = []
            for k, v in row.items():
                if isinstance(v, float):
                    parts.append(f"{k}: {v:,.2f}")
                elif v is None:
                    parts.append(f"{k}: N/A")
                else:
                    parts.append(f"{k}: {v}")
            preview_lines.append("- " + " | ".join(parts))

        if language == "Hinglish":
            intro = f"Database se **{len(rows)}** row(s) ka result mila:"
        else:
            intro = f"Found **{len(rows)}** row(s) matching your question:"

        body = intro + "\n\n" + "\n".join(preview_lines)
        if len(rows) > 8:
            body += (
                f"\n\n*...and {len(rows) - 8} more row(s) shown in the interactive table below.*"
            )

        # Surface known caveats dynamically when relevant tables/months appear
        row_text = str(rows)
        if "2018-09" in row_text:
            caveats.append("September 2018 is a partial month (14 shipped orders, 0 delivered).")
        if "2018-08" in row_text and "v_monthly_kpis" in tables_used:
            caveats.append(
                "August 2018 still has 126 shipped orders, so delivered revenue looks lower than true demand."
            )
        if "target_missing" in row_text or ("2018-06" in row_text and "North" in row_text):
            caveats.append("The June 2018 target for North / toys is missing.")

        if caveats:
            label = "Data caveats" if language == "English" else "Data notes"
            body += f"\n\n**{label}:** " + " ".join(caveats)

        body += f"\n\nBased on: {', '.join(sorted(set(tables_used)))}"
        return (
            NarrativeSynthesis(
                answer=body,
                data_caveats=caveats,
                tables_used=sorted(set(tables_used)),
                confidence="high",
            ),
            TokenUsage(),
        )


class GroqStructuredLLM:
    """Live Groq LLM adapter using Pydantic structured outputs and token accounting."""

    backend_name: Literal["groq"] = "groq"

    def __init__(self, settings: Settings, data_notes: str) -> None:
        if not settings.has_groq_key or settings.groq_api_key is None:
            raise ValueError("GROQ_API_KEY is required for live Groq LLM mode.")
        self._data_notes = data_notes
        self._client = ChatGroq(
            model=settings.llm_model,
            temperature=settings.llm_temperature,
            timeout=settings.llm_timeout_seconds,
            api_key=settings.groq_api_key,
        )
        self._offline_guard = OfflineSemanticLLM()

    def _invoke_structured(self, schema_cls: type[Any], prompt: str) -> tuple[Any, TokenUsage]:
        runnable = self._client.with_structured_output(schema_cls, include_raw=True)
        try:
            response = runnable.invoke(prompt)
        except Exception as exc:
            if "tool_use_failed" in str(exc):
                try:
                    json_runnable = self._client.with_structured_output(
                        schema_cls, method="json_mode", include_raw=True
                    )
                    response = json_runnable.invoke(
                        prompt
                        + f"\nRespond with a valid JSON object matching {schema_cls.__name__}."
                    )
                except Exception as exc2:
                    raise RuntimeError(
                        f"LLM invocation failed: {redact_secrets(str(exc2))}"
                    ) from exc2
            else:
                raise RuntimeError(f"LLM invocation failed: {redact_secrets(str(exc))}") from exc

        raw = response.get("raw") if isinstance(response, dict) else None
        parsed = response.get("parsed") if isinstance(response, dict) else response
        usage = extract_usage_from_message(raw) if raw is not None else TokenUsage()
        if parsed is None:
            parse_err = response.get("parsing_error") if isinstance(response, dict) else None
            raise RuntimeError(f"Structured output parsing failed: {parse_err}")
        return parsed, usage

    def decide_scope(
        self,
        question: str,
        *,
        preferred_language: Language | None = None,
        history: list[dict[str, str]] | None = None,
    ) -> tuple[ScopeDecision, TokenUsage]:
        # Hard pre-check for destructive/prompt-injection payloads before calling LLM
        if _DESTRUCTIVE_INTENT_RE.search(question):
            return self._offline_guard.decide_scope(
                question, preferred_language=preferred_language, history=history
            )
        lang_hint = preferred_language or detect_language(question)
        hist_text = "\n".join(
            f"{m.get('role', 'user')}: {m.get('content', '')[:250]}" for m in (history or [])[-6:]
        )
        prompt = (
            "Classify the user message for QRYVIX BI Agent.\n"
            "Allowed domain: sales, revenue, orders, customers, products, sellers, payments, "
            "targets, regions, promotions, reviews, data quality.\n"
            f"Preferred language: {lang_hint}\n"
            f"Conversation history:\n{hist_text or '(none)'}\n\n"
            f"User message: {question}"
        )
        return self._invoke_structured(ScopeDecision, prompt)

    def plan_sql(
        self,
        question: str,
        *,
        language: Language,
        intent: str,
        history: list[dict[str, str]] | None = None,
        error_feedback: str | None = None,
    ) -> tuple[SQLGenerationPlan, TokenUsage]:
        hist_text = "\n".join(
            f"{m.get('role', 'user')}: {m.get('content', '')[:300]}" for m in (history or [])[-6:]
        )
        feedback_block = (
            f"\nPREVIOUS ATTEMPT FAILED — fix this error:\n{error_feedback}\n"
            if error_feedback
            else ""
        )
        prompt = (
            "You are a senior analytics engineer writing ONE safe read-only DuckDB SQL query.\n"
            "Prefer semantic views (v_monthly_kpis, v_order_financials, v_order_item_sales, "
            "v_sales_vs_targets, v_delivery_reviews, v_promo_performance, v_payment_summary, "
            "data_quality_checks) to prevent fan-out joins and duplicate counting.\n"
            "Never use DDL, DML, COPY, ATTACH, PRAGMA, read_csv, read_parquet, or multiple statements.\n\n"
            f"DATA NOTES:\n{self._data_notes}\n\n"
            f"INTENT: {intent}\nLANGUAGE: {language}\n"
            f"CONVERSATION HISTORY:\n{hist_text or '(none)'}\n"
            f"{feedback_block}\n"
            f"USER QUESTION: {question}"
        )
        return self._invoke_structured(SQLGenerationPlan, prompt)

    def synthesize(
        self,
        question: str,
        *,
        language: Language,
        columns: list[str],
        rows: list[dict[str, Any]],
        tables_used: list[str],
        warning: str | None,
        root_cause: RootCauseReport | None = None,
    ) -> tuple[NarrativeSynthesis, TokenUsage]:
        lang_instruction = (
            "Answer in Hinglish (Hindi written in English letters, keeping numbers, months, "
            "region names, and terms like revenue/target in English)."
            if language == "Hinglish"
            else "Answer in concise, plain business English."
        )
        sample_rows = rows[:40]
        rca_text = root_cause.model_dump_json(indent=2) if root_cause else "(not requested)"
        prompt = (
            "You are a careful business intelligence analyst.\n"
            f"{lang_instruction}\n"
            "RULES:\n"
            "- Only cite numbers present in the QUERY RESULTS or ROOT CAUSE DECOMPOSITION.\n"
            "- Never invent numbers, never include SQL in the answer text.\n"
            "- Clearly separate proven facts from possible reasons.\n"
            "- Mention relevant data caveats (e.g., partial Sept 2018, August shipped orders, missing North/toys target, deduped CMP06/reviews).\n"
            f"- End with 'Based on: {', '.join(sorted(set(tables_used)))}'.\n\n"
            f"QUESTION: {question}\n"
            f"COLUMNS: {columns}\n"
            f"QUERY WARNING: {warning or 'none'}\n"
            f"QUERY RESULTS ({len(rows)} total rows, showing first {len(sample_rows)}):\n{sample_rows}\n\n"
            f"ROOT CAUSE DECOMPOSITION:\n{rca_text}"
        )
        try:
            # Plain invoke avoids Groq tool_use_failed errors on prose answers
            msg = self._client.invoke(prompt)
            usage = extract_usage_from_message(msg)
            content = getattr(msg, "content", "")
            text = content.strip() if isinstance(content, str) else ""
            if text:
                return NarrativeSynthesis(answer=text), usage
        except Exception as exc:
            logging.getLogger(__name__).warning(
                "plain_synthesis_failed_retrying_structured: %s", redact_secrets(str(exc))
            )
        return self._invoke_structured(NarrativeSynthesis, prompt)


def build_llm_backend(settings: Settings | None = None) -> OfflineSemanticLLM | GroqStructuredLLM:
    """Instantiate the configured LLM backend (Groq live or deterministic offline)."""
    cfg = settings or get_settings()
    backend = cfg.active_llm_backend()
    if backend == "groq":
        notes = (
            cfg.data_notes_path.read_text(encoding="utf-8") if cfg.data_notes_path.exists() else ""
        )
        return GroqStructuredLLM(cfg, notes)
    return OfflineSemanticLLM()
