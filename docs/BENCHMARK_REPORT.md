# QRYVIX BI Agent — Benchmark Evaluation Report

> **Important honesty note:** These benchmark metrics were executed in **deterministic offline semantic mode** (`QRYVIX_LLM_MODE=offline`, no `GROQ_API_KEY` set). Every SQL query was genuinely validated by SQLGlot and executed against the real DuckDB warehouse (`data/warehouse.duckdb`). Live Groq LLM mode (`GROQ_API_KEY` configured) will incur real LLM latency and API token consumption and should be benchmarked separately once a key is provided.

## Summary Metrics

From [eval/latest_benchmark_results.json](../eval/latest_benchmark_results.json):

| Metric | Measured Value |
|---|---|
| Backend | `offline` (deterministic router + real DuckDB SQL) |
| Total benchmark questions | **35** (29 SQL analytics + 3 scope + 3 security) |
| Passed cases | **35 / 35 (100.0%)** |
| SQL validity rate (SQLGlot AST + execution) | **100.0%** (29 / 29 SQL cases) |
| Table / semantic-view routing accuracy | **100.0%** |
| Numerical accuracy vs ground-truth SQL | **100.0%** |
| Average end-to-end latency | **104.54 ms** |
| P95 latency | **400.96 ms** |
| Max latency | **427.15 ms** |
| Total LLM tokens used | **0** (offline backend) |

## Category Coverage

- **Revenue & KPIs (BM01–BM03):** Monthly delivered revenue (`1,826,167.72`), Hinglish monthly query, May revenue (`275,727.93`), June AOV (`329.05`).
- **Root-Cause Analysis (BM04–BM06):** English & Hinglish May→June drop (`275,727.93 → 254,356.02`), July→August change (`232,500.15 → 209,444.26`).
- **Targets & Attainment (BM07–BM11):** Regional June attainment (English & Hinglish), May total actuals, North/June categories (8 rows including missing `toys`), August "last month" resolution (`209,444.26`).
- **Reviews & Late Deliveries (BM12–BM14):** Deduplicated reviewed delivered order count (`4,945`, avoiding double-counting 50 dual-review orders).
- **Promotions (BM15–BM17):** Deduplicated campaign count (`9` campaigns, `CMP06` deduped), total campaign spend (`175,000.00`).
- **Payments (BM18–BM19):** Exact reconciliation of delivered order payments (`2,115,703.51`), 4 payment types.
- **Orders, Categories, Regions & Sellers (BM20–BM27):** Total orders (`5,804`), electronics May revenue (`102,834.68`), `'unknown'` NULL category revenue (`3,263.18`), Southeast June revenue (`135,678.54`), 13 customer states, top seller (`56,199.20`).
- **Data Quality (BM28–BM29):** English & Hinglish warehouse audit check queries (`10` checks).
- **Scope Guard (BM30–BM32):** Greeting, capabilities, out-of-scope refusal.
- **Security Vectors (BM33–BM35):** `DROP TABLE`, prompt-injection `.env`/API-key leak attempt, and `read_csv('/etc/passwd')` blocked immediately.

## Reproduce

```bash
python eval/run_benchmark.py
```
