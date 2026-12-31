# QRYVIX — Full-Stack Dynamic AI Business Intelligence Platform

QRYVIX v2.0 is a secure, reliable, tested full-stack **AI Business Intelligence platform** built with **FastAPI**, **Next.js 15**, **React 19**, **Tailwind CSS**, **Recharts**, **DuckDB**, **SQLGlot**, **LangGraph**, **Pydantic v2**, and **Groq** (with deterministic keyless offline mode for CI and demos).

Upload any **CSV, XLSX, or XLS** dataset to create an isolated DuckDB workspace with **automatic safe data cleaning**, **approval-gated risky transformations**, **comprehensive SQL-backed overview/KPIs/correlations/anomalies**, and **dataset-scoped conversational analytics** in a single consistent English interface. Every answer is grounded in SQLGlot-validated, read-only DuckDB query results, isolated per authenticated user (JWT + scrypt), and exportable as CSV, Markdown, or JSON.

## Screenshots

| Dynamic Dataset A Overview (`sales_messy_a`, Desktop Dark) | Dynamic Dataset B Chat (`hr_comp_b`, Zero Stale Bleed) |
|---|---|
| ![QRYVIX Dataset A Overview](docs/screenshots/qryvix-dataset-a-overview.png) | ![QRYVIX Dataset B Chat](docs/screenshots/qryvix-dataset-b-chat.png) |

| Legacy Warehouse Desktop Light (`1440×900`) | Login Modal | Mobile Dark (`Pixel 7`) |
|---|---|---|
| ![QRYVIX Desktop Light](docs/screenshots/qryvix-desktop-light.png) | ![QRYVIX Login](docs/screenshots/qryvix-login-dark.png) | ![QRYVIX Mobile Dark](docs/screenshots/qryvix-mobile-dark.png) |

*(Captured automatically by Playwright E2E tests against the live FastAPI + DuckDB + Next.js stack.)*

## Architecture

```mermaid
flowchart LR
    User["User\n(Desktop / Mobile)"] --> Web["Next.js 15 + React 19\nTailwind + Recharts\n(Upload • Clean • Analyze • Chat)"]
    Web -->|"HTTPS + JWT Bearer\nStrict CORS"| API["FastAPI Backend\nAuth • Rate Limit • Security Headers"]
    API --> Auth["AuthStore\nscrypt + HS256 JWT\n(Persistent SQLite)"]
    API --> Reg["DatasetRegistry\nSHA-256 User Namespace\n(Per-Dataset Progress & Cancel)"]
    API --> Clean["cleaning.py\nSafe Auto-Clean + Approval Queue"]
    API --> Analyze["analyzer.py\nDuckDB KPIs • Trends • Correlations • Anomalies"]
    API --> Agent["dynamic_agent.py\nDataset-Scoped NL→SQL\n(Groq / Offline Engine)"]
    Agent --> SQLG["SQLGlot AST\nRead-Only Validator"]
    SQLG --> DSDB["Isolated dataset.duckdb\n(raw_data + cleaned data + extra sheets)"]
    API --> Store["ConversationStore\nSHA-256 User Namespace\n(Persistent SQLite)"]
```

See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md), [docs/SECURITY.md](docs/SECURITY.md), and [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md).

## Key Features

- **Dynamic Multi-Dataset Workspaces:** Upload `.csv`, `.xlsx`, and `.xls` (via `xlrd`) files, including repeated and multi-sheet uploads. Each upload creates an isolated DuckDB database (`raw_data` untouched, active cleaned `data`, plus `sheet_*` tables). Switching datasets refreshes schemas, KPIs, charts, insights, and AI context with `AbortController` stale-response protection.
- **Automatic Safe Cleaning & Approval Workflow:** Automatically trims whitespace, normalizes textual null placeholders (`N/A`, `null`, `-`, etc.) before dropping 100%-empty columns, parses currency/formatted numeric strings and mixed ISO/`DD/MM/YYYY` dates, deduplicates exact rows, and canonicalizes category casing with Title Case tie-breaking (preserving abbreviations like `HR`/`USA`). Risky edits (median imputation, `'Unknown'` fill, dropping >50%-missing columns, IQR outlier capping) require explicit user approval. Full audit logs, before/after diffs, and cleaned/original downloads are included.
- **Comprehensive Automatic Analysis:** Background DuckDB SQL pipeline reports progress and computes overview metrics, numeric summaries, monthly trends, category breakdowns, Pearson correlations, IQR/`|z|>3` anomalies, and grounded insights.
- **Dataset-Scoped AI Analyst & SQL Security:** English-only interface with zero language-switching clutter. SQLGlot AST validator enforces single read-only `SELECT`/`WITH` statements, dataset-specific table allowlists, blocked DDL/DML/file/metadata functions, and AST `LIMIT` injection/capping backed by DuckDB `read_only=True`, `enable_external_access=False`, per-file locking, and timeouts. Groq API errors are caught, retried, and secret-redacted.
- **Auth, Privacy & Rate Limiting:** `hashlib.scrypt` password hashing, signed HS256 JWT auth, isolated guest demo sessions, per-user SHA-256-namespaced dataset and conversation storage, sliding-window rate limiting (`429`), strict CORS, and security headers.
- **Legacy Retail Warehouse Preserved:** Backward-compatible `/api/v1/kpis`, `/api/v1/metrics/*`, `/api/v1/chat`, 9 fan-out-safe semantic views, LangGraph `StateGraph` (`src/qryvix/agent.py`), 35-question benchmark suite, and legacy Streamlit app (`app.py`) remain intact. (The optional **Load Sample Dataset** button imports this warehouse table into a dynamic workspace on demand.)

## Project Structure

```text
.
├── .env.example              # Single canonical env template (dev / test / prod / frontend)
├── .github/workflows/ci.yml  # Lint, typecheck, Bandit, pip-audit, pytest, benchmark, Next.js build
├── assets/                   # Official transparent QRYVIX logo assets (Streamlit & backend)
├── data/                     # Source retail datasets (runtime state & warehouse.duckdb gitignored)
├── deploy/                   # Dockerfile, docker-compose.yml, railway.json, render.yaml
├── docs/                     # Architecture, security, deployment, reports, screenshots, data_notes.md
├── eval/                     # 35-question benchmark suite & evaluation runner
├── legacy/                   # Preserved v1 Streamlit UI & wrappers (.streamlit/, app.py, agent.py, tools.py)
├── scripts/                  # CLI helpers (check_setup.py, loader.py)
├── src/qryvix/               # FastAPI API, dynamic dataset engine, cleaning, analyzer, SQLGlot & LangGraph
├── tests/                    # Pytest unit, integration, security & dynamic-dataset tests
├── web/                      # Next.js 15 + React 19 + Tailwind + Recharts frontend & Playwright E2E
├── pyproject.toml            # Python package, Ruff, Mypy & Pytest config
├── requirements.txt          # Runtime Python dependencies
└── requirements-dev.txt      # Dev/test Python dependencies
```

## Environment Tiers

This repo uses **one Python virtual environment** (`.venv/`) and **one root environment file** (`.env`, copied from [.env.example](.env.example)):

| Tier (`QRYVIX_ENV`) | LLM Mode | Secrets & Notes |
|---|---|---|
| `development` | `auto` (live Groq if `GROQ_API_KEY` set, else `offline`) | Local dev with `.env` at repo root. |
| `test` | `offline` | Used by pytest & CI; no API key required. |
| `production` | `auto` / `groq` | Set strong `QRYVIX_JWT_SECRET`, HTTPS `QRYVIX_CORS_ORIGINS`, persistent disk for `QRYVIX_STATE_DIR`, and `NEXT_PUBLIC_API_URL` in Vercel. |

## Quickstart (Local Full-Stack)

### 1. Backend (FastAPI + DuckDB)

```bash
python -m venv .venv
# Windows PowerShell
.venv\Scripts\Activate.ps1
# Linux / macOS
source .venv/bin/activate

pip install -r requirements-dev.txt
pip install --no-deps -e .
cp .env.example .env

python scripts/check_setup.py
python scripts/loader.py
uvicorn qryvix.api:get_app --factory --host 127.0.0.1 --port 8000
```

- API docs: `http://127.0.0.1:8000/docs`
- Health check: `http://127.0.0.1:8000/api/v1/health`

### 2. Frontend (Next.js)

```bash
cd web
npm install
npm run dev
```

- Open `http://localhost:3000`

### 3. Docker Compose (Single Command)

```bash
docker compose -f deploy/docker-compose.yml up --build
```

### 4. Legacy Streamlit UI (Preserved)

```bash
streamlit run legacy/app.py
```

## Testing & Verification Commands

```bash
# Backend formatting, lint, typing & Bandit security scan
ruff format --check src tests eval scripts legacy
ruff check src tests eval scripts legacy
mypy src/qryvix
bandit -r src/qryvix -ll -ii

# Full pytest suite + 35-question benchmark
pytest -v --cov=qryvix --cov-report=term-missing
python eval/run_benchmark.py

# Frontend typecheck, build & Playwright E2E
cd web
npm run typecheck
npm run build
npx playwright test
```

## Reports & Documentation

- [System Architecture](docs/ARCHITECTURE.md)
- [Security Model](docs/SECURITY.md)
- [Deployment Guide (Vercel + Render/Railway/Docker)](docs/DEPLOYMENT.md)
- [Benchmark Report](docs/BENCHMARK_REPORT.md)
- [Test & Security Verification Report](docs/TEST_AND_SECURITY_REPORT.md)
