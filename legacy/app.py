"""QRYVIX AI Business Intelligence Workspace (Streamlit)."""

from __future__ import annotations

import sys
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

_SRC = str(Path(__file__).resolve().parent.parent / "src")
if _SRC not in sys.path:
    sys.path.insert(0, _SRC)

from qryvix.agent import QRYVIXAgent, create_default_agent  # noqa: E402
from qryvix.config import get_settings, redact_secrets  # noqa: E402
from qryvix.db import get_table_schema, list_allowed_tables  # noqa: E402
from qryvix.etl import build_warehouse, ensure_warehouse_ready  # noqa: E402
from qryvix.exports import (  # noqa: E402
    build_json_audit_bytes,
    build_markdown_report,
    records_to_csv_bytes,
)
from qryvix.logging_utils import configure_logging  # noqa: E402
from qryvix.metrics import (  # noqa: E402
    analyze_revenue_change,
    get_data_quality_issues,
    get_executive_kpis,
    get_freshness_info,
    get_late_delivery_review_impact,
    get_monthly_revenue_series,
    get_payment_breakdown,
    get_promo_summary,
    get_region_target_attainment,
)
from qryvix.storage import ConversationStore, scoped_thread_id  # noqa: E402

# QRYVIX brand palette
CF_BG = "#0d0f12"
CF_SURFACE = "#1a1a1a"
CF_BORDER = "#2a2a2a"
CF_PURPLE = "#7833fe"
CF_PURPLE_SOFT = "#c7aaff"
CF_YELLOW = "#ffd21f"
CF_TEXT = "#ffffff"
CF_MUTED = "#a7a7a7"
CF_GREEN = "#22c55e"
CF_RED = "#ef4444"
CF_BLUE = "#38bdf8"

PLOTLY_COLORS = [CF_PURPLE, CF_YELLOW, CF_BLUE, CF_GREEN, CF_PURPLE_SOFT, "#fb7185"]

settings = get_settings()
configure_logging(level=settings.log_level, log_format=settings.log_format)

st.set_page_config(
    page_title="QRYVIX — Ask. Analyze. Understand.",
    page_icon=str(settings.logo_path.parent / "qryvix-icon.png"),
    layout="wide",
    initial_sidebar_state="expanded",
)

st.markdown(
    f"""
    <style>
    @import url('https://fonts.googleapis.com/css2?family=DM+Sans:opsz,wght@9..40,400;9..40,500;9..40,700&display=swap');

    :root {{
        --background: {CF_BG};
        --foreground: {CF_TEXT};
        --muted: {CF_MUTED};
        --brand: {CF_PURPLE};
        --brand-soft: {CF_PURPLE_SOFT};
        --brand-secondary: {CF_YELLOW};
        --surface: {CF_SURFACE};
        --surface-soft: {CF_BORDER};
        --font: "DM Sans", Inter, system-ui, "Segoe UI", sans-serif;
    }}

    html, body, .stApp, .stMarkdown, p, li, h1, h2, h3, h4, label,
    button, input, textarea, [data-testid="stChatInput"] textarea {{
        font-family: var(--font) !important;
    }}

    .stApp {{ background: var(--background); }}
    header[data-testid="stHeader"] {{ background: transparent; }}
    .stAppDeployButton, #MainMenu {{ display: none; }}
    .block-container {{
        padding-top: 1.5rem;
        padding-bottom: 5rem;
        max-width: 1220px;
    }}

    section[data-testid="stSidebar"] {{
        background: var(--surface);
        border-right: 1px solid var(--surface-soft);
    }}
    section[data-testid="stSidebar"] .stButton button {{
        justify-content: flex-start;
        border-radius: 10px;
        border: 1px solid transparent;
        background: transparent;
        color: var(--foreground);
        min-height: 38px;
    }}
    section[data-testid="stSidebar"] .stButton button:hover {{
        background: var(--surface-soft);
        border-color: var(--surface-soft);
    }}
    section[data-testid="stSidebar"] .stButton button[kind="primary"] {{
        background: rgba(120, 51, 254, .22);
        border-color: var(--brand);
        color: var(--brand-soft);
    }}

    .st-key-new_chat button {{
        justify-content: center !important;
        background: var(--brand) !important;
        border-color: var(--brand) !important;
        font-weight: 700;
        color: white !important;
    }}

    .cf-header {{
        display: flex;
        flex-wrap: wrap;
        justify-content: space-between;
        align-items: center;
        gap: 12px;
        margin-bottom: 14px;
        padding-bottom: 12px;
        border-bottom: 1px solid var(--surface-soft);
    }}
    .cf-pill {{
        display: inline-block;
        background: var(--brand-secondary);
        color: #0d0f12;
        font-size: 11px;
        font-weight: 700;
        padding: 3px 10px;
        border-radius: 999px;
        letter-spacing: .03em;
        text-transform: uppercase;
    }}
    .cf-pill-muted {{
        display: inline-block;
        background: #231934;
        border: 1px solid rgba(120, 51, 254, 0.5);
        color: var(--brand-soft);
        font-size: 11px;
        font-weight: 600;
        padding: 3px 10px;
        border-radius: 999px;
    }}
    .cf-title {{
        font-size: 30px;
        font-weight: 700;
        line-height: 1.15;
        margin: 6px 0 4px;
    }}
    .cf-title span {{ color: var(--brand-soft); }}
    .cf-sub {{ color: var(--muted); font-size: 14px; margin: 0; }}

    .cf-kpi-card {{
        background: var(--surface);
        border: 1px solid var(--surface-soft);
        border-radius: 14px;
        padding: 14px 16px;
        height: 100%;
    }}
    .cf-kpi-label {{
        color: var(--muted);
        font-size: 12px;
        font-weight: 500;
        margin-bottom: 6px;
    }}
    .cf-kpi-val {{
        color: var(--foreground);
        font-size: 24px;
        font-weight: 700;
        line-height: 1.15;
    }}
    .cf-kpi-sub {{
        color: var(--brand-soft);
        font-size: 11px;
        margin-top: 5px;
    }}

    .cf-badge-ok {{
        display: inline-block;
        background: rgba(34, 197, 94, 0.14);
        border: 1px solid rgba(34, 197, 94, 0.45);
        color: #86efac;
        font-size: 11px;
        font-weight: 600;
        padding: 2px 8px;
        border-radius: 999px;
        margin-right: 6px;
    }}
    .cf-badge-warn {{
        display: inline-block;
        background: rgba(255, 210, 31, 0.14);
        border: 1px solid rgba(255, 210, 31, 0.45);
        color: #fde68a;
        font-size: 11px;
        font-weight: 600;
        padding: 2px 8px;
        border-radius: 999px;
        margin-right: 6px;
    }}
    .cf-badge-block {{
        display: inline-block;
        background: rgba(239, 68, 68, 0.14);
        border: 1px solid rgba(239, 68, 68, 0.45);
        color: #fca5a5;
        font-size: 11px;
        font-weight: 600;
        padding: 2px 8px;
        border-radius: 999px;
        margin-right: 6px;
    }}

    [data-testid="stChatMessage"] {{
        background: var(--surface);
        border: 1px solid var(--surface-soft);
        border-radius: 14px;
        padding: 14px 16px;
        margin-bottom: 12px;
    }}
    [data-testid="stChatMessage"]:has([data-testid="stChatMessageAvatarUser"]) {{
        background: rgba(120, 51, 254, .14);
        border-color: rgba(120, 51, 254, .45);
    }}
    [data-testid="stChatMessageAvatarAssistant"] {{
        background: var(--brand);
        color: white;
    }}
    [data-testid="stChatMessageAvatarUser"] {{
        background: var(--brand-secondary);
        color: #0d0f12;
    }}
    .side-label {{
        color: var(--muted);
        font-size: 11px;
        font-weight: 600;
        text-transform: uppercase;
        letter-spacing: .05em;
        margin: 14px 0 6px;
    }}
    .st-key-suggestions .stButton button {{
        width: 100%;
        min-height: 54px;
        text-align: left;
        justify-content: flex-start;
        background: var(--surface);
        border: 1px solid var(--surface-soft);
        border-radius: 12px;
        padding: 10px 14px;
        color: var(--foreground);
    }}
    .st-key-suggestions .stButton button:hover {{
        border-color: var(--brand);
        background: #1f1730;
    }}
    </style>
    """,
    unsafe_allow_html=True,
)


TEXT = {
    "English": {
        "sub": "Ask business questions in English or Hinglish. Every answer is backed by SQLGlot-validated read-only DuckDB queries.",
        "lang": "Language",
        "new": "New analysis",
        "history": "Private history",
        "empty": "No conversations in this private workspace yet.",
        "try": "Explore real business questions",
        "input": "Ask about revenue, targets, promotions, late deliveries, or data quality...",
        "followup": "Ask a follow-up question in this analysis...",
        "sql": "Inspect SQL & Verification",
        "data": "Data Table & Export",
        "chart": "Interactive Chart",
        "examples": [
            "What was total revenue by month in 2018?",
            "Why did revenue drop in June compared to May?",
            "Which regions missed their target in June 2018?",
            "Are late deliveries affecting review scores?",
            "Which promo campaigns had the highest ROAS?",
            "What data quality issues exist in the warehouse?",
        ],
    },
    "Hinglish": {
        "sub": "English ya Hinglish mein apne business data se sawaal poochiye. Har jawab SQLGlot-verified read-only DuckDB query par based hai.",
        "lang": "Bhasha",
        "new": "Nayi chat",
        "history": "Private history",
        "empty": "Is private workspace mein abhi koi chat nahi hai.",
        "try": "In business sawaalon se shuru kijiye",
        "input": "Revenue, targets, promotions, late delivery ya data quality ke baare mein poochiye...",
        "followup": "Is analysis par agla sawaal poochiye...",
        "sql": "SQL & Verification dekhiye",
        "data": "Data Table & CSV Export",
        "chart": "Interactive Chart",
        "examples": [
            "2018 mein har mahine ka total revenue kitna tha?",
            "June mein May ke comparison mein revenue kyun gira?",
            "June 2018 mein kaun se regions ne target miss kiya?",
            "Kya late delivery se review score par asar pada?",
            "Kaun si promo campaign ka ROAS sabse zyada tha?",
            "Warehouse mein kaun se data quality issues hain?",
        ],
    },
}


@st.cache_resource
def get_warehouse_path() -> Path:
    return ensure_warehouse_ready(settings)


@st.cache_resource
def get_store() -> ConversationStore:
    settings.ensure_directories()
    return ConversationStore(settings.conversation_db_path)


@st.cache_resource
def get_agent() -> QRYVIXAgent:
    return create_default_agent(use_sqlite_checkpointer=True)


def _style_plotly(fig: go.Figure, height: int = 340) -> go.Figure:
    fig.update_layout(
        template="plotly_dark",
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(26,26,26,0.55)",
        font=dict(family="DM Sans, Inter, sans-serif", color=CF_TEXT, size=12),
        height=height,
        margin=dict(l=16, r=16, t=42, b=18),
        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1),
        colorway=PLOTLY_COLORS,
    )
    fig.update_xaxes(showgrid=False, linecolor=CF_BORDER)
    fig.update_yaxes(gridcolor="rgba(255,255,255,0.06)", linecolor=CF_BORDER)
    return fig


def render_query_chart(
    rows: list[dict[str, Any]],
    chart_spec: dict[str, Any],
    *,
    key_prefix: str,
) -> None:
    """Render an interactive Plotly chart strictly from real query result rows."""
    if not rows or not chart_spec:
        return
    chart_type = chart_spec.get("chart_type", "none")
    if chart_type in ("none", "table"):
        return

    df = pd.DataFrame(rows)
    x_col = chart_spec.get("x_column")
    y_cols = [c for c in (chart_spec.get("y_columns") or []) if c in df.columns]
    color_col = chart_spec.get("color_column")
    title = chart_spec.get("title") or ""

    if not x_col or x_col not in df.columns or not y_cols:
        # Fallback auto-inference only when columns clearly support it
        numeric_cols = [c for c in df.columns if pd.api.types.is_numeric_dtype(df[c])]
        text_cols = [c for c in df.columns if c not in numeric_cols]
        if not numeric_cols or not text_cols:
            return
        x_col = text_cols[0]
        y_cols = [numeric_cols[0]]

    fig: go.Figure | None = None
    try:
        if chart_type == "line":
            fig = px.line(
                df,
                x=x_col,
                y=y_cols[0] if len(y_cols) == 1 else y_cols,
                color=color_col if color_col in df.columns else None,
                markers=True,
                title=title,
            )
        elif chart_type == "bar":
            fig = px.bar(
                df,
                x=x_col,
                y=y_cols[0] if len(y_cols) == 1 else y_cols,
                color=color_col if color_col in df.columns else None,
                barmode="group",
                title=title,
            )
        elif chart_type == "stacked_bar":
            fig = px.bar(
                df,
                x=x_col,
                y=y_cols,
                barmode="stack",
                title=title,
            )
        elif chart_type == "pie":
            fig = px.pie(df, names=x_col, values=y_cols[0], title=title, hole=0.4)
        elif chart_type == "scatter" and len(y_cols) >= 2:
            fig = px.scatter(df, x=y_cols[0], y=y_cols[1], color=x_col, title=title)
    except Exception:
        fig = None

    if fig is not None:
        st.plotly_chart(
            _style_plotly(fig, height=320),
            use_container_width=True,
            key=f"chart_{key_prefix}",
        )


def render_kpi_card(label: str, value: str, subtitle: str = "") -> None:
    st.markdown(
        f"""
        <div class="cf-kpi-card">
            <div class="cf-kpi-label">{label}</div>
            <div class="cf-kpi-val">{value}</div>
            <div class="cf-kpi-sub">{subtitle}</div>
        </div>
        """,
        unsafe_allow_html=True,
    )


def render_message_block(message: dict[str, Any], *, t: dict[str, Any], msg_key: str) -> None:
    role = message["role"]
    meta = message.get("metadata") or {}
    with st.chat_message(role):
        st.markdown(message["content"])

        if role != "assistant":
            return

        # Compact status badges
        badges: list[str] = []
        if meta.get("blocked"):
            badges.append('<span class="cf-badge-block">Blocked by SQL Guard</span>')
        elif meta.get("queries"):
            badges.append('<span class="cf-badge-ok">AST Verified • Read-Only</span>')

        grounding = meta.get("grounding") or {}
        if meta.get("data_rows"):
            if grounding.get("is_grounded", True):
                badges.append('<span class="cf-badge-ok">Grounded</span>')
            else:
                badges.append('<span class="cf-badge-warn">Check Figures</span>')

        if meta.get("latency_ms") is not None:
            tokens = (meta.get("token_usage") or {}).get("total_tokens", 0)
            backend = meta.get("llm_backend", "offline")
            badges.append(
                f'<span style="color:{CF_MUTED};font-size:11px;">'
                f"{float(meta['latency_ms']):.0f} ms • {tokens} tokens • {backend}"
                f"</span>"
            )
        if badges:
            st.markdown(" ".join(badges), unsafe_allow_html=True)

        # Data warnings inline
        for warning in meta.get("data_warnings") or []:
            st.caption(f"Warning: {warning}")

        rows = meta.get("data_rows") or []
        cols = meta.get("data_columns") or []
        chart_spec = meta.get("chart") or {}

        if rows and chart_spec.get("chart_type") not in (None, "none", "table"):
            render_query_chart(rows, chart_spec, key_prefix=msg_key)

        if rows:
            with st.expander(f"{t['data']} ({len(rows)} rows)", icon=":material/table_chart:"):
                df = pd.DataFrame(rows)
                if cols:
                    ordered = [c for c in cols if c in df.columns]
                    df = df[ordered + [c for c in df.columns if c not in ordered]]
                st.dataframe(df, use_container_width=True, hide_index=True)
                st.download_button(
                    label="Download CSV",
                    data=records_to_csv_bytes(rows, cols),
                    file_name=f"qryvix_query_{msg_key[:8]}.csv",
                    mime="text/csv",
                    key=f"csv_{msg_key}",
                    icon=":material/download:",
                )

        queries = meta.get("queries") or []
        if queries:
            with st.expander(t["sql"], icon=":material/code:"):
                validations = meta.get("validation_results") or []
                for idx, sql in enumerate(queries):
                    if idx < len(validations):
                        v = validations[idx]
                        status = (
                            "VALID" if v.get("is_valid") else f"BLOCKED ({v.get('error_code')})"
                        )
                        lim = f" • LIMIT {v.get('limit_applied')}" if v.get("limit_applied") else ""
                        st.caption(f"Query {idx + 1}: {status}{lim}")
                    st.code(sql, language="sql")
                if meta.get("tables_used"):
                    st.caption("Tables/views: " + ", ".join(meta["tables_used"]))


# Initialize database, store, and per-session private identity
warehouse_path = get_warehouse_path()
store = get_store()
bi_agent = get_agent()

if "lang" not in st.session_state:
    st.session_state.lang = "English"
if "session_user_id" not in st.session_state:
    st.session_state.session_user_id = f"session-{uuid.uuid4()}"
if "current_id" not in st.session_state:
    st.session_state.current_id = str(uuid.uuid4())

# Load KPIs, freshness & DQ audit directly from warehouse (real data only!)
kpis = get_executive_kpis(warehouse_path)
freshness = get_freshness_info(warehouse_path)
dq_issues = get_data_quality_issues(warehouse_path)
warning_count = sum(1 for i in dq_issues if i.severity in ("warning", "error"))

# Sidebar
if settings.logo_path.exists():
    try:
        st.logo(str(settings.logo_path), size="large")
    except TypeError:
        st.logo(str(settings.logo_path))

with st.sidebar:
    st.markdown('<div class="side-label">Privacy & Workspace</div>', unsafe_allow_html=True)
    custom_ws = st.text_input(
        "Private workspace ID (optional)",
        value="",
        placeholder="Auto-isolated session",
        type="password",
        help="Conversations are strictly scoped to a SHA-256 hash of your session or workspace ID. Leave blank for an isolated browser session.",
    )
    active_user_id = custom_ws.strip() if custom_ws.strip() else st.session_state.session_user_id
    if st.session_state.get("last_user_id") != active_user_id:
        st.session_state.last_user_id = active_user_id
        st.session_state.current_id = str(uuid.uuid4())

    st.radio(
        TEXT[st.session_state.lang]["lang"],
        ["English", "Hinglish"],
        key="lang",
        horizontal=True,
    )
    t = TEXT[st.session_state.lang]

    if st.button(
        t["new"],
        key="new_chat",
        icon=":material/add:",
        use_container_width=True,
    ):
        st.session_state.current_id = str(uuid.uuid4())
        st.rerun()

    st.markdown(f'<div class="side-label">{t["history"]}</div>', unsafe_allow_html=True)
    user_chats = store.list_chats(active_user_id)
    if not user_chats:
        st.caption(t["empty"])

    for chat in user_chats:
        cid = chat["chat_id"]
        is_current = cid == st.session_state.current_id
        c1, c2 = st.columns([6, 1], vertical_alignment="center")
        if c1.button(
            chat["title"],
            key=f"open_{cid}",
            use_container_width=True,
            type="primary" if is_current else "secondary",
        ):
            st.session_state.current_id = cid
            st.rerun()
        if c2.button("", key=f"del_{cid}", icon=":material/delete:", help="Delete"):
            store.delete_chat(active_user_id, cid)
            if is_current:
                st.session_state.current_id = str(uuid.uuid4())
            st.rerun()

    if user_chats and st.button(
        "Clear my history",
        key="purge_history",
        icon=":material/delete_sweep:",
        use_container_width=True,
    ):
        store.delete_all_user_chats(active_user_id)
        st.session_state.current_id = str(uuid.uuid4())
        st.rerun()

    # Downloads for active chat
    active_messages = store.get_messages(active_user_id, st.session_state.current_id)
    active_meta = store.get_chat(active_user_id, st.session_state.current_id)
    if active_messages and active_meta:
        st.markdown('<div class="side-label">Export Report</div>', unsafe_allow_html=True)
        kpi_snapshot = {
            "Delivered Revenue": f"{float(kpis.get('total_revenue') or 0):,.2f}",
            "Delivered Orders": f"{int(kpis.get('delivered_orders') or 0):,}",
            "Average Order Value": f"{float(kpis.get('aov') or 0):,.2f}",
            "Target Attainment (Jan-Aug)": f"{float(kpis.get('overall_attainment_pct') or 0):.2f}%",
            "Avg Review Score": f"{float(kpis.get('avg_review_score') or 0):.2f} / 5",
            "Late Delivery Rate": f"{float(kpis.get('late_delivery_rate_pct') or 0):.2f}%",
        }
        md_report = build_markdown_report(
            active_meta["title"],
            active_messages,
            kpi_snapshot=kpi_snapshot,
            dq_summary=[i.model_dump() for i in dq_issues if i.severity != "info"],
        )
        st.download_button(
            "Download Markdown (.md)",
            data=md_report.encode("utf-8"),
            file_name=f"qryvix_report_{st.session_state.current_id[:8]}.md",
            mime="text/markdown",
            use_container_width=True,
            icon=":material/description:",
        )
        st.download_button(
            "Download JSON Audit (.json)",
            data=build_json_audit_bytes(active_meta, active_messages),
            file_name=f"qryvix_audit_{st.session_state.current_id[:8]}.json",
            mime="application/json",
            use_container_width=True,
            icon=":material/data_object:",
        )

    st.divider()
    backend_label = (
        "Live Groq LLM" if settings.active_llm_backend() == "groq" else "Offline Semantic Mode"
    )
    st.caption(f"Engine: **{backend_label}**")
    st.caption(f"Data window: **{freshness.min_order_date}** → **{freshness.max_order_date}**")
    st.caption(f"Latest complete month: **{freshness.latest_complete_month}**")
    st.caption("Security: SQLGlot AST + Read-Only DuckDB + External Access Disabled.")

# Header
st.markdown(
    f"""
    <div class="cf-header">
        <div>
            <span class="cf-pill">QRYVIX</span>
            <div class="cf-title">Ask. Analyze. <span>Understand.</span></div>
            <p class="cf-sub">{t["sub"]}</p>
        </div>
        <div>
            <span class="cf-pill-muted">Read-Only • {warning_count} DQ warnings</span>
        </div>
    </div>
    """,
    unsafe_allow_html=True,
)

# Executive KPI strip (real DuckDB figures)
k1, k2, k3, k4, k5 = st.columns(5)
with k1:
    render_kpi_card(
        "Delivered Revenue",
        f"R$ {float(kpis.get('total_revenue') or 0):,.0f}",
        f"Freight excl. ({float(kpis.get('total_freight') or 0):,.0f})",
    )
with k2:
    render_kpi_card(
        "Delivered Orders",
        f"{int(kpis.get('delivered_orders') or 0):,}",
        f"{int(kpis.get('shipped_orders') or 0)} shipped • {int(kpis.get('canceled_orders') or 0)} canceled",
    )
with k3:
    render_kpi_card(
        "Avg Order Value",
        f"R$ {float(kpis.get('aov') or 0):,.2f}",
        "Delivered revenue / order",
    )
with k4:
    render_kpi_card(
        "Target Attainment",
        f"{float(kpis.get('overall_attainment_pct') or 0):.1f}%",
        "Jan–Aug complete months",
    )
with k5:
    render_kpi_card(
        "Avg Review Score",
        f"{float(kpis.get('avg_review_score') or 0):.2f} / 5",
        f"Late (>1d): {float(kpis.get('late_delivery_rate_pct') or 0):.1f}%",
    )

if warning_count > 0:
    with st.expander(
        f"Data Quality Notice — {warning_count} active warning(s) affecting analysis",
        expanded=False,
        icon=":material/warning:",
    ):
        for issue in dq_issues:
            if issue.severity != "info":
                st.markdown(f"- **`{issue.table_name}`** ({issue.category}): {issue.summary}")

# Main workspace tabs
tab_chat, tab_exec, tab_dq = st.tabs(
    ["Conversational Analytics", "Executive Overview", "Data Quality & Governance"]
)

with tab_chat:
    current_id = st.session_state.current_id
    current_messages = store.get_messages(active_user_id, current_id)

    if not current_messages:
        st.markdown(f'<div class="side-label">{t["try"]}</div>', unsafe_allow_html=True)
        with st.container(key="suggestions"):
            cols = st.columns(3)
            for idx, ex in enumerate(t["examples"]):
                if cols[idx % 3].button(ex, key=f"ex_{idx}", use_container_width=True):
                    st.session_state.pending_prompt = ex
                    st.rerun()

    for idx, msg in enumerate(current_messages):
        render_message_block(msg, t=t, msg_key=f"{current_id}_{idx}")

    prompt = st.chat_input(t["followup"] if current_messages else t["input"])
    if "pending_prompt" in st.session_state:
        prompt = st.session_state.pop("pending_prompt")

    if prompt:
        store.append_message(
            active_user_id,
            current_id,
            "user",
            prompt,
            title_if_new=prompt,
            language=st.session_state.lang,
        )
        with st.chat_message("user"):
            st.markdown(prompt)

        with st.chat_message("assistant"):
            with st.spinner("Validating SQL & querying warehouse…"):
                try:
                    tid = scoped_thread_id(active_user_id, current_id)
                    response = bi_agent.ask(
                        prompt,
                        thread_id=tid,
                        language=st.session_state.lang,
                    )
                    reply_meta = {
                        "intent": response.intent,
                        "language": response.language,
                        "queries": response.queries,
                        "validation_results": [v.model_dump() for v in response.validation_results],
                        "data_rows": response.data_rows,
                        "data_columns": response.data_columns,
                        "chart": response.chart.model_dump(),
                        "tables_used": response.tables_used,
                        "data_warnings": response.data_warnings,
                        "grounding": response.grounding.model_dump(),
                        "attempts": response.attempts,
                        "latency_ms": response.latency_ms,
                        "token_usage": response.token_usage.model_dump(),
                        "llm_backend": response.llm_backend,
                        "blocked": response.blocked,
                    }
                    reply_text = response.answer
                except Exception as exc:
                    reply_text = f"Error: {redact_secrets(str(exc))}"
                    reply_meta = {"blocked": False, "error": redact_secrets(str(exc))}

            store.append_message(
                active_user_id,
                current_id,
                "assistant",
                reply_text,
                metadata=reply_meta,
                language=st.session_state.lang,
            )
        st.rerun()

with tab_exec:
    monthly_df = pd.DataFrame(get_monthly_revenue_series(warehouse_path))
    if not monthly_df.empty:
        col_l, col_r = st.columns([3, 2])
        with col_l:
            fig_rev = px.bar(
                monthly_df,
                x="month",
                y="revenue",
                color="is_partial_month",
                color_discrete_map={False: CF_PURPLE, True: CF_YELLOW},
                title="Monthly Delivered Revenue (Partial Month Highlighted)",
                labels={"revenue": "Revenue (R$)", "is_partial_month": "Partial Month"},
            )
            st.plotly_chart(_style_plotly(fig_rev, height=340), use_container_width=True)
        with col_r:
            fig_ord = px.line(
                monthly_df,
                x="month",
                y=["delivered_orders", "shipped_orders"],
                markers=True,
                title="Delivered vs Shipped Orders by Month",
                labels={"value": "Orders", "variable": "Status"},
            )
            st.plotly_chart(_style_plotly(fig_ord, height=340), use_container_width=True)

    st.divider()
    st.subheader("Root-Cause Revenue Change Analyzer")
    complete_months = [
        "2018-01",
        "2018-02",
        "2018-03",
        "2018-04",
        "2018-05",
        "2018-06",
        "2018-07",
        "2018-08",
    ]
    rc_c1, rc_c2 = st.columns(2)
    base_m = rc_c1.selectbox("Base month", complete_months, index=4)
    comp_m = rc_c2.selectbox("Compare month", complete_months, index=5)

    if base_m != comp_m:
        rc = analyze_revenue_change(base_m, comp_m, db_path=warehouse_path)
        rc_k1, rc_k2, rc_k3, rc_k4 = st.columns(4)
        with rc_k1:
            render_kpi_card(
                f"Delta ({base_m} → {comp_m})",
                f"R$ {rc.delta_revenue:,.2f}",
                f"{rc.delta_pct:+.2f}%",
            )
        with rc_k2:
            render_kpi_card(
                "Order Volume Effect",
                f"R$ {rc.volume_effect:,.2f}",
                f"{rc.prev_orders} → {rc.curr_orders} ({rc.delta_orders:+d})",
            )
        with rc_k3:
            render_kpi_card(
                "AOV Effect",
                f"R$ {rc.aov_effect:,.2f}",
                f"R$ {rc.prev_aov:,.2f} → R$ {rc.curr_aov:,.2f}",
            )
        with rc_k4:
            top_reg = rc.top_region_drivers[0] if rc.top_region_drivers else None
            render_kpi_card(
                "Top Region Driver",
                top_reg.segment if top_reg else "N/A",
                f"R$ {top_reg.delta_value:,.2f}" if top_reg else "",
            )

        rc_p1, rc_p2 = st.columns(2)
        with rc_p1:
            reg_df = pd.DataFrame([d.model_dump() for d in rc.top_region_drivers])
            fig_rd = px.bar(
                reg_df,
                x="segment",
                y="delta_value",
                color=reg_df["delta_value"] >= 0,
                color_discrete_map={True: CF_GREEN, False: CF_RED},
                title=f"Revenue Change by Region ({base_m} → {comp_m})",
                labels={"segment": "Region", "delta_value": "Delta (R$)"},
            )
            fig_rd.update_layout(showlegend=False)
            st.plotly_chart(_style_plotly(fig_rd, height=300), use_container_width=True)
        with rc_p2:
            cat_df = pd.DataFrame([d.model_dump() for d in rc.top_category_drivers])
            fig_cd = px.bar(
                cat_df,
                x="segment",
                y="delta_value",
                color=cat_df["delta_value"] >= 0,
                color_discrete_map={True: CF_GREEN, False: CF_RED},
                title=f"Revenue Change by Category ({base_m} → {comp_m})",
                labels={"segment": "Category", "delta_value": "Delta (R$)"},
            )
            fig_cd.update_layout(showlegend=False)
            st.plotly_chart(_style_plotly(fig_cd, height=300), use_container_width=True)

        for caveat in rc.caveats:
            st.info(caveat)

    st.divider()
    st.subheader("Regional Sales vs Target Attainment")
    sel_month = st.selectbox("Select month", complete_months, index=5, key="target_month_sel")
    tgt_df = pd.DataFrame(get_region_target_attainment(sel_month, db_path=warehouse_path))
    if not tgt_df.empty:
        fig_tgt = px.bar(
            tgt_df,
            x="region",
            y=["actual_revenue", "target_revenue"],
            barmode="group",
            title=f"Actual vs Target Revenue by Region ({sel_month})",
        )
        st.plotly_chart(_style_plotly(fig_tgt, height=320), use_container_width=True)
        st.dataframe(tgt_df, use_container_width=True, hide_index=True)

    st.divider()
    b1, b2 = st.columns(2)
    with b1:
        deliv_df = pd.DataFrame(get_late_delivery_review_impact(warehouse_path))
        if not deliv_df.empty:
            fig_dr = px.bar(
                deliv_df,
                x="delivery_status",
                y="avg_review_score",
                color="delivery_status",
                title="Late Delivery Impact on Review Score (Deduplicated Orders)",
            )
            st.plotly_chart(_style_plotly(fig_dr, height=300), use_container_width=True)
            st.dataframe(deliv_df, use_container_width=True, hide_index=True)
    with b2:
        pay_df = pd.DataFrame(get_payment_breakdown(warehouse_path))
        if not pay_df.empty:
            fig_pay = px.pie(
                pay_df,
                names="payment_type",
                values="total_payment_value",
                hole=0.45,
                title="Payment Value Mix (Delivered Orders)",
            )
            st.plotly_chart(_style_plotly(fig_pay, height=300), use_container_width=True)
            st.dataframe(pay_df, use_container_width=True, hide_index=True)

    st.subheader("Marketing Campaign Performance (Deduplicated)")
    promo_df = pd.DataFrame(get_promo_summary(warehouse_path))
    if not promo_df.empty:
        st.dataframe(promo_df, use_container_width=True, hide_index=True)

with tab_dq:
    st.subheader("Warehouse Freshness & Lineage")
    f1, f2, f3, f4 = st.columns(4)
    with f1:
        render_kpi_card(
            "Last Build (UTC)", freshness.built_at_utc[:19].replace("T", " "), "Atomic DuckDB build"
        )
    with f2:
        render_kpi_card(
            "Date Coverage", f"{freshness.min_order_date}", f"to {freshness.max_order_date}"
        )
    with f3:
        render_kpi_card(
            "Complete Month", str(freshness.latest_complete_month), "Default 'last month'"
        )
    with f4:
        render_kpi_card(
            "Partial Months", ", ".join(freshness.partial_months) or "None", "Excluded from trends"
        )

    if st.button("Rebuild Warehouse Now", icon=":material/refresh:"):
        with st.spinner("Re-running validated ETL pipeline…"):
            build_warehouse(settings)
            st.cache_resource.clear()
        st.success("Warehouse rebuilt atomically.")
        st.rerun()

    st.subheader("Automated Data Quality Audit Log")
    sev_filter = st.multiselect(
        "Filter severity",
        ["error", "warning", "info"],
        default=["error", "warning", "info"],
    )
    dq_df = pd.DataFrame([i.model_dump() for i in dq_issues if i.severity in sev_filter])
    st.dataframe(dq_df, use_container_width=True, hide_index=True)
    st.download_button(
        "Export DQ Audit CSV",
        data=records_to_csv_bytes(dq_df.to_dict(orient="records")),
        file_name="qryvix_data_quality_audit.csv",
        mime="text/csv",
        icon=":material/download:",
    )

    st.subheader("Authorized Schema Explorer")
    tables = list_allowed_tables(warehouse_path)
    chosen = st.selectbox("Select table or semantic view", tables)
    if chosen:
        st.code(get_table_schema(chosen, warehouse_path), language="text")

    st.caption(
        f"Loaded at {datetime.now().strftime('%Y-%m-%d %H:%M')} • Source hashes: {freshness.source_files}"
    )
