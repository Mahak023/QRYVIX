# QRYVIX BI Agent — Security Model

## Defense-in-Depth Controls

QRYVIX enforces multiple independent security layers so an LLM error, prompt injection, or adversarial user query cannot mutate data, read host files, leak API keys, or expose another user's chats.

### 1. AST-Based SQL Validation (`src/qryvix/sql_security.py`)
Every SQL query passes through **SQLGlot** (`read="duckdb"`) before touching DuckDB:
- **Single statement only:** rejects internal semicolons and multi-statement payloads.
- **Read-only root enforcement:** allows only `SELECT`, `WITH` CTEs, and `UNION`/`INTERSECT`/`EXCEPT` over `SELECT`.
- **Forbidden AST node walk:** rejects `Insert`, `Update`, `Delete`, `Create`, `Drop`, `Alter`, `Merge`, `TruncateTable`, `Copy`, `Attach`, `Detach`, `Command`, `Pragma`, `Set`, `Use`, `Grant`, `Revoke`, `Transaction`, `Show`, `Describe`, etc., anywhere in the syntax tree.
- **Defense-in-depth keyword scan:** scans comment- and string-stripped SQL to catch obfuscated tokens (`DROP\nTABLE`, `/*comment*/ DROP`).
- **Blocked dangerous functions:** blocks `read_csv*`, `read_parquet*`, `read_json*`, `read_text`, `read_blob`, `glob`, `sqlite_scan`, `postgres_scan`, `mysql_scan`, `http_*`, `getenv`, `current_setting`, `duckdb_*`, `pragma_*`, `system`, `shell`, etc.
- **Strict table allowlist:** every physical table/view (excluding CTE aliases) must belong to `DEFAULT_ALLOWED_TABLES`. External paths (`'/etc/passwd'`, `'data.csv'`), cross-catalog, and non-`main` schema references are rejected.
- **AST-level LIMIT enforcement:** injects `LIMIT <default_limit>` when absent and caps oversized `LIMIT` values at `max_rows` (immune to strings containing `"LIMIT"`).
- **Length & null-byte checks:** rejects queries exceeding 8,000 characters or containing `\x00`.

### 2. Engine-Level Isolation (`src/qryvix/db.py`)
Even if a validator bug occurred:
- Connections open with `read_only=True`.
- DuckDB is configured with `enable_external_access=False`, which causes DuckDB itself to throw `PermissionException` on file/network access attempts.
- A daemon `threading.Timer` invokes `conn.interrupt()` after `QRYVIX_QUERY_TIMEOUT_SECONDS` (default 5.0 s) to stop runaway queries.

### 3. Secrets & Logging Protection
- `GROQ_API_KEY` is stored as Pydantic `SecretStr` and **never printed** by `check_setup.py` (fixed from the original prototype, which printed the raw key!).
- `SecretRedactingFilter` and `redact_secrets()` scrub `gsk_*`, `sk-*`, `api_key=...`, and active environment secrets from logs, error replies, and exported reports.
- `.env` is excluded via `.gitignore`; `.env.example` holds placeholders only.

### 4. Multi-User Privacy & Conversation Isolation (`src/qryvix/storage.py`)
- Replaced the original globally shared `chats.json` file with a SQLite `ConversationStore` keyed by `(chat_id, user_ns)`.
- Each browser session gets a unique UUID; optional workspace IDs are hashed with SHA-256 (`hash_user_namespace`).
- Every read, list, append, and delete query filters explicitly on `user_ns`. Guessing another user's `chat_id` returns `None` / `False`.
- LangGraph checkpointer `thread_id` values are namespaced as `<user_ns>:<chat_id>`.

### 5. Prompt Injection & Scope Guard
- Pre-LLM regex gate detects overt destructive SQL, `.env`/API key exfiltration, and instruction overrides (`"ignore previous instructions"`), halting before any SQL tool executes.
- Security validation errors (`FORBIDDEN_FUNCTION`, `FORBIDDEN_KEYWORD`, `EXTERNAL_FILE_ACCESS`, etc.) halt immediately in 1 attempt instead of retrying.

## Residual Risks & Production Hardening Checklist

This application is **not** claimed to be hardened for unauthenticated public internet SaaS deployment without adding:
1. Proper user authentication (OIDC/OAuth2/SSO) replacing optional self-entered workspace IDs.
2. Process/container-level network egress controls and read-only filesystem mounts.
3. Rate limiting and per-tenant token budgets in front of the live LLM endpoint.
4. Centralized PostgreSQL storage with TLS and encrypted backups.
5. Independent penetration testing and dependency vulnerability scanning (`pip-audit`).
