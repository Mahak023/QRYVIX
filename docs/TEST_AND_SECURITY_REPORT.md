# QRYVIX — Test & Security Verification Report

Executed on **Windows** (`win32`) with **Python 3.13.3**, **Node v22.15.0**, **Next.js 15.5.31**, **FastAPI 0.170.7**, **DuckDB 1.5.6**, **SQLGlot 27.29.0**, **LangGraph 0.6.11**, **pytest 8.4.2**, **ruff 0.17.8**, **mypy 1.20.2**, **Bandit 1.9.4**, and **Playwright (Google Chrome)**.

## Automated Checks Summary

| Check | Command | Actual Result |
|---|---|---|
| Setup diagnostic (no secret leak) | `python check_setup.py` | **PASSED** (`GROQ_API_KEY configured: False (<not set>)`) |
| Formatting | `ruff format --check src tests eval loader.py tools.py agent.py check_setup.py app.py` | **PASSED** (36 files formatted) |
| Linting | `ruff check src tests eval loader.py tools.py agent.py check_setup.py app.py` | **PASSED** (`All checks passed!`) |
| Static typing | `mypy src/qryvix` | **PASSED** (`Success: no issues found in 19 source files`) |
| Static security scan | `bandit -r src/qryvix -ll -ii` | **PASSED** (`No issues identified.`, `High: 0`) |
| Complete pytest suite | `pytest -q --cov=qryvix --cov-report=term-missing` | **PASSED** (**103 passed, 0 failed, 1 warning, 88% coverage**) |
| Dynamic dataset & agent suite | `tests/test_dynamic_datasets.py` | **PASSED** (**8 tests**: messy CSV cleaning/approval/original preservation, Dataset A→B zero-stale switching & repeated uploads, multi-sheet `.xlsx`, cross-user isolation + SQLi block + invalid/empty uploads, sample load/refresh, casing tie-break & sparse-column drop approval, all 12 offline NL→SQL intents, Groq API failure redaction fallback) |
| FastAPI legacy integration tests | `tests/test_api_integration.py` | **PASSED** (health, readiness, security headers, KPIs/metrics/governance, SQL validator, JWT auth/isolation/exports, 429 rate limiting) |
| SQL security tests | `tests/test_sql_security.py` | **PASSED** (read-only SELECT/WITH allowlist, adversarial payloads blocked, LIMIT injection/capping, DuckDB `PermissionException`, query timeout interrupt) |
| 35-question legacy benchmark | `python eval/run_benchmark.py` | **PASSED** (**35 / 35 — 100.0%**, offline backend, avg **104.54 ms** — prior run) |
| Next.js typecheck & build | `npm run typecheck && npm run build` | **PASSED** (`tsc --noEmit` 0 errors; Next.js `15.5.31`, zero warnings after `metadataBase` fix; `/` `132 kB` / `234 kB` First Load JS) |
| Playwright E2E (Desktop + Mobile) | `npx playwright test --reporter=list` (Chrome) | **PASSED** (**3 passed, 1 skipped, 0 failed — 19.5s**: Desktop & Mobile full messy Dataset A → clean/approve → chat/SQLi block → Dataset B zero-stale switch → New Analysis; Mobile drawer, Upload Dataset, no Hinglish toggle, light/dark mode) |

## Key Coverage Breakdown (`pytest --cov=qryvix`)

- **Total:** **88%** (`3,284` statements, `405` missed)
- `exports.py` **100%** · `schemas.py` **100%** · `storage.py` **96%** · `cleaning.py` **95%** · `metrics.py` **95%** · `auth.py` **93%** · `analyzer.py` **92%** · `etl.py` **91%** · `config.py` **90%** · `agent.py` **89%** · `sql_security.py` **89%** · `datasets.py` **88%** · `rate_limit.py` **88%** · `api.py` **84%** · `db.py` **84%** · `logging_utils.py` **83%** · `llm.py` **78%** · `dynamic_agent.py` **74%**

## Dependency Vulnerability Scans (Honest Findings — Prior Audit)

### Frontend (`npm audit --audit-level=high`)
- **Fixed:** Upgraded `next` from `15.3.3` → **`15.5.31`** (`CVE-2025-66478`) and resolved `sharp` high-severity advisory.
- **Remaining (1 high, 1 moderate):** `postcss <=8.5.22` (transitive inside `next@15.5.31`; requires breaking upgrade to `next@16.x`).

### Backend (`pip-audit --local --skip-editable`)
- **24 advisories across 8 packages:** `langchain-core`, `langgraph`, `langgraph-checkpoint`, `langgraph-checkpoint-sqlite`, `langgraph-sdk`, and `pytest` require major-version upgrades; `orjson 3.13.0` and `pillow 13.0.0` had no published fix version listed.

## Fixes Applied in Latest Cleanup Pass

1. **Category casing tie-break + dedup order** ([cleaning.py](../src/qryvix/cleaning.py)): Deduplicated exact rows before casing frequency votes and added Title Case > UPPERCASE > mixed > lowercase tie-breaking (`North`, `South`, `East`, `West` render cleanly in [qryvix-dataset-a-overview.png](screenshots/qryvix-dataset-a-overview.png) while preserving abbreviations like `HR` and `USA`).
2. **Groq exception handling & secret redaction** ([dynamic_agent.py](../src/qryvix/dynamic_agent.py)): Wrapped `ChatGroq` structured-output invocation in `try/except`, redacting secrets (`[REDACTED_GROQ_KEY]`) and returning a safe fallback response instead of an unhandled `500`.
3. **Mobile drawer UX & E2E selectors** ([page.tsx](../web/src/app/page.tsx), [qryvix.spec.ts](../web/tests/e2e/qryvix.spec.ts)): Closed mobile drawer on Sign In and updated Playwright selectors for mobile/desktop duplicate sidebar DOM nodes.
4. **Build warning & repo hygiene:** Added `metadataBase` in [layout.tsx](../web/src/app/layout.tsx) (Next.js build now has zero warnings), removed stale `docs/_e2e_api.log`, and untracked `data/warehouse.duckdb` from Git (`git rm --cached`).

## Honest Remaining Limitations & Unresolved Work

- **Public cloud deployment not executed:** No Vercel, Render, Railway, or GitHub CLI credentials are connected in this environment.
- **Live Groq API testing not run:** No `GROQ_API_KEY` is configured locally; live LLM calls were validated only via mocked failure tests (redaction/retry).
- **`.xls` test coverage:** `.xls` reading is wired via `xlrd==2.0.2`, while automated tests exercise `.csv` and multi-sheet `.xlsx` uploads.
- **Single-node storage & rate limiting:** SQLite metadata and in-memory rate limiting fit single-instance deployments; multi-replica scaling should migrate to PostgreSQL and Redis.
- **Upstream warnings/advisories:** `langgraph` `LangChainPendingDeprecationWarning` (`allowed_objects`), `postcss` advisory inside `next@15.5.31`, and prior `pip-audit` major-version upgrades remain documented.
