# QRYVIX BI Agent — System Architecture

## Overview

QRYVIX v2.0 is a full-stack, multi-dataset AI Business Intelligence platform powered by **FastAPI**, **Next.js 15**, **DuckDB**, **SQLGlot**, **LangGraph**, and **Pydantic v2**. It combines two tightly isolated analytical engines:

1. **Dynamic Multi-Dataset Engine (Primary UI):** Users upload `.csv`, `.xlsx`, or `.xls` files (including multi-sheet workbooks and repeated uploads). Each dataset gets its own SHA-256-namespaced directory, SQLite job/progress record, and isolated `dataset.duckdb` containing immutable `raw_data`, cleaned `data`, and any extra `sheet_*` tables.
2. **Legacy Semantic Retail Warehouse (Preserved):** Pre-built retail warehouse (`loader.py`, 9 fan-out-safe views, LangGraph `StateGraph` in `src/qryvix/agent.py`) kept for `/api/v1/kpis`, `/api/v1/metrics/*`, `/api/v1/chat`, the 35-question benchmark, and optional **Load Sample Dataset** import.

```mermaid
flowchart TD
    User["Business User (Desktop / Mobile)"] --> Web["Next.js 15 + React 19 (web/)"]
    Web -->|"JWT Bearer + AbortController"| API["FastAPI (src/qryvix/api.py)"]

    subgraph Dynamic["Dynamic Multi-Dataset Pipeline"]
        API --> Reg["DatasetRegistry (datasets.py)\nSQLite Metadata + User Namespace"]
        Reg --> Clean["cleaning.py\nSafe Auto-Clean + Approval Queue"]
        Clean --> Mat["materialize_duckdb\nraw_data + data + sheet_*"]
        Mat --> Ana["analyzer.py\nKPIs, Trends, Correlations, Anomalies"]
        API --> DAgent["dynamic_agent.py\nDataset-Scoped NL→SQL (Groq / Offline)"]
        DAgent --> SQLG["SQLGlot AST Read-Only Guard\nPer-Dataset Table Allowlist"]
        SQLG --> DSDB["Isolated dataset.duckdb\nRO + No External Access + Timeout"]
    end

    subgraph Legacy["Legacy Retail Warehouse (Preserved)"]
        API --> LAgent["QRYVIXAgent (LangGraph StateGraph)"]
        LAgent --> SQLG2["SQLGlot AST Guard"]
        SQLG2 --> WH["data/warehouse.duckdb\n(9 Fan-Out-Safe Semantic Views)"]
    end

    API --> Auth["AuthStore (auth.py)\nscrypt + HS256 JWT"]
    API --> Store["ConversationStore (storage.py)\nSHA-256 User Namespace"]
```

## Module Responsibilities

| Module | Purpose |
|---|---|
| `src/qryvix/api.py` | FastAPI REST layer with `/api/v1/datasets/*` dynamic lifecycle, async progress/cancel/retry/refresh, auth, rate limiting, security headers, and preserved legacy warehouse endpoints |
| `src/qryvix/datasets.py` | `DatasetRegistry` (SQLite), `.csv`/`.xlsx`/`.xls` (`xlrd`) multi-sheet ingestion, header/table sanitization, per-file DuckDB locks, progress/cancel tracking, atomic `dataset.duckdb` materialization |
| `src/qryvix/cleaning.py` | Safe auto-cleaning (trim whitespace, normalize null tokens before dropping empty cols, currency/date parsing, exact dedup, category casing tie-break), approval queue (median impute, `'Unknown'` fill, sparse-column drop, IQR outlier cap), audit logs, before/after report |
| `src/qryvix/analyzer.py` | Real DuckDB SQL profiling: overview, business KPIs, numeric stats, monthly trends, top-category charts, Pearson correlation matrix, IQR/`|z|>3` anomalies, grounded insights, dynamic starter questions |
| `src/qryvix/dynamic_agent.py` | Dataset-scoped NL→SQL engine (live Groq structured output with redacted exception handling + deterministic offline SQL covering summaries, trends, correlations, outliers, missing values, duplicates, schema, and raw-vs-cleaned) |
| `src/qryvix/config.py` | OS-agnostic `pathlib.Path` resolution, Pydantic v2 settings, `SecretStr` API key handling, secret redaction helper |
| `src/qryvix/logging_utils.py` | Single-line JSON / console structured logging with `SecretRedactingFilter` |
| `src/qryvix/etl.py` | Validated retail warehouse ETL pipeline with mixed date normalization (`CMP03`), campaign deduplication (`CMP06`), DQ checks, SHA-256 freshness metadata, and fan-out-safe semantic views |
| `src/qryvix/sql_security.py` | SQLGlot DuckDB AST validator enforcing single read-only `SELECT`/`WITH` statements, allowlisted tables/views, blocked file/metadata functions, and AST-level `LIMIT` injection/capping |
| `src/qryvix/db.py` | Hardened DuckDB read-only executor (`enable_external_access=False`), timer-based `conn.interrupt()` timeout protection, thread-safe lock, JSON-safe cell serialization |
| `src/qryvix/metrics.py` | Authoritative semantic KPI queries and exact algebraic revenue root-cause decomposition |
| `src/qryvix/schemas.py` | Pydantic v2 structured output contracts |
| `src/qryvix/llm.py` | Pluggable LLM layer for the legacy warehouse agent |
| `src/qryvix/agent.py` | LangGraph `StateGraph` orchestration for the legacy retail warehouse |
| `src/qryvix/auth.py` | `hashlib.scrypt` password hashing and HS256 JWT authentication |
| `src/qryvix/storage.py` | Per-user isolated SQLite conversation store using SHA-256 hashed namespaces |
| `src/qryvix/exports.py` | Secret-scrubbed CSV, Markdown executive report, and JSON audit bundle exporters |

## Data Cleaning & Preservation Design

- **Immutable raw source:** Original uploaded file and `raw_data` DuckDB table are preserved unmodified; downloads support both `?version=original` and `?version=cleaned`.
- **Safe auto-clean order:** Whitespace trimming & null-token normalization run *before* 100%-empty-column removal (catching columns filled only with `'-'`, `'N/A'`, or `'null'`). Exact duplicates are removed *before* category-casing frequency votes so repeated duplicates cannot bias casing, with Title Case tie-breaking preserving abbreviations (`HR`, `USA`).
- **Approval gate:** Destructive or statistical changes (dropping >50%-missing columns, median imputation, `'Unknown'` fill, IQR outlier capping) remain pending until explicitly approved via `POST /api/v1/datasets/{id}/cleaning/approve`.

## Fan-Out Join Prevention (Legacy Warehouse)

In raw retail schemas, joining `order_items` directly to `payments` (135 split-payment orders) or `reviews` (50 multi-review orders) silently multiplies revenue. Pre-aggregated views eliminate this bug: `v_order_reviews_dedup`, `v_order_financials`, `v_order_item_sales`, `v_sales_vs_targets`, `v_promo_performance`, and `v_payment_summary`.

## Known Limitations

- **Offline mode scope:** When `GROQ_API_KEY` is absent (`QRYVIX_LLM_MODE=offline`), the deterministic dynamic SQL router handles standard analytical intents using real DuckDB queries, whereas highly novel phrasing benefits from live Groq LLM mode.
- **Single-node local storage:** DuckDB and SQLite are well-suited for single-instance analytical workloads. Multi-replica cloud deployments should migrate auth/dataset/chat metadata to PostgreSQL and rate limits to Redis.
- **Numeric grounding heuristic:** The deterministic verifier checks cited numbers against query result cells; complex derived prose ratios can occasionally trigger a `"Check Figures"` advisory badge.
