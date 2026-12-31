"""SQLGlot AST-based read-only SQL security validator for DuckDB."""

from __future__ import annotations

import re

import sqlglot
from sqlglot import exp
from sqlglot.errors import ParseError

from qryvix.schemas import SQLValidationResult

# Explicit allowlist of warehouse base tables, semantic views, and metadata tables.
DEFAULT_ALLOWED_TABLES: frozenset[str] = frozenset(
    {
        # Base cleaned tables
        "customers",
        "products",
        "sellers",
        "orders",
        "order_items",
        "payments",
        "targets",
        "region_map",
        "promos",
        "reviews",
        # Semantic / business metrics views (fan-out safe)
        "v_order_financials",
        "v_order_reviews_dedup",
        "v_order_item_sales",
        "v_monthly_kpis",
        "v_monthly_region_category_sales",
        "v_sales_vs_targets",
        "v_delivery_reviews",
        "v_promo_performance",
        "v_payment_summary",
        # Quality & freshness metadata
        "etl_metadata",
        "data_quality_checks",
    }
)

# Forbidden SQLGlot expression types anywhere inside the parsed AST.
_FORBIDDEN_EXPRESSION_NAMES: tuple[str, ...] = (
    "Insert",
    "Update",
    "Delete",
    "Create",
    "Drop",
    "Alter",
    "AlterColumn",
    "AlterRename",
    "Merge",
    "TruncateTable",
    "Copy",
    "Attach",
    "Detach",
    "Command",
    "Pragma",
    "Set",
    "Use",
    "Grant",
    "Revoke",
    "Transaction",
    "Commit",
    "Rollback",
    "LoadData",
    "Describe",
    "Show",
    "Kill",
    "Cache",
    "Analyze",
    "Refresh",
    "Into",
)

_FORBIDDEN_EXPRESSION_TYPES: tuple[type[exp.Expression], ...] = tuple(
    getattr(exp, name)
    for name in _FORBIDDEN_EXPRESSION_NAMES
    if hasattr(exp, name) and isinstance(getattr(exp, name), type)
)

# Dangerous DuckDB functions (file access, external scans, metadata, env, system).
BLOCKED_FUNCTIONS: frozenset[str] = frozenset(
    {
        "read_csv",
        "read_csv_auto",
        "read_parquet",
        "parquet_scan",
        "parquet_metadata",
        "parquet_schema",
        "parquet_kv_metadata",
        "read_json",
        "read_json_auto",
        "read_json_objects",
        "read_json_objects_auto",
        "read_ndjson",
        "read_ndjson_auto",
        "read_ndjson_objects",
        "read_text",
        "read_blob",
        "read_xlsx",
        "st_read",
        "glob",
        "sniff_csv",
        "sqlite_scan",
        "sqlite_attach",
        "postgres_scan",
        "postgres_scan_pushdown",
        "mysql_scan",
        "iceberg_scan",
        "iceberg_metadata",
        "delta_scan",
        "azure_scan",
        "http_get",
        "http_post",
        "getenv",
        "current_setting",
        "current_user",
        "session_user",
        "version",
        "duckdb_databases",
        "duckdb_tables",
        "duckdb_columns",
        "duckdb_views",
        "duckdb_schemas",
        "duckdb_functions",
        "duckdb_extensions",
        "duckdb_secrets",
        "duckdb_settings",
        "duckdb_constraints",
        "duckdb_indexes",
        "duckdb_types",
        "duckdb_memory",
        "duckdb_temporary_files",
        "duckdb_logs",
        "pragma_database_list",
        "pragma_table_info",
        "pragma_storage_info",
        "pragma_version",
        "query",
        "query_table",
        "load_extension",
        "install_extension",
        "system",
        "shell",
        "sleep",
        "pg_sleep",
        "copy",
        "export_database",
        "import_database",
        "which_secret",
    }
)

# Forbidden keyword tokens checked outside string literals & comments as defense-in-depth.
_FORBIDDEN_KEYWORDS_RE = re.compile(
    r"\b("
    r"INSERT|UPDATE|DELETE|DROP|CREATE|ALTER|TRUNCATE|MERGE|REPLACE|"
    r"ATTACH|DETACH|COPY|EXPORT|IMPORT|INSTALL|LOAD|PRAGMA|"
    r"CHECKPOINT|VACUUM|GRANT|REVOKE|CALL|PREPARE|EXECUTE|DEALLOCATE|"
    r"SET|RESET|SUMMARIZE|DESCRIBE|EXPLAIN"
    r")\b",
    re.IGNORECASE,
)

# Detect file-like / URL table targets (e.g. '/etc/passwd', 'data.csv', 'https://...').
_EXTERNAL_SOURCE_RE = re.compile(
    r"(/|\\|\.\.|https?://|s3://|gs://|az://|file://|"
    r"\.(csv|tsv|parquet|json|ndjson|xlsx|xls|db|sqlite|duckdb|txt|env|py|md)$)",
    re.IGNORECASE,
)

_COMMENT_AND_STRING_RE = re.compile(
    r"(--[^\n]*|/\*[\s\S]*?\*/|'(?:''|[^'])*'|\"(?:\"\"|[^\"])*\")",
    re.MULTILINE,
)

_MAX_QUERY_LENGTH = 8000


def _strip_comments_and_strings(sql: str) -> str:
    """Replace SQL comments and literals with spaces for keyword defense-in-depth."""
    return _COMMENT_AND_STRING_RE.sub(" ", sql)


def _has_forbidden_function_name(func_name: str) -> bool:
    norm = func_name.strip().lower()
    if norm in BLOCKED_FUNCTIONS:
        return True
    return norm.startswith(
        (
            "read_",
            "duckdb_",
            "pragma_",
            "sqlite_",
            "postgres_",
            "mysql_",
            "iceberg_",
            "delta_",
            "http_",
            "parquet_",
        )
    )


def _extract_cte_names(statement: exp.Expression) -> set[str]:
    names: set[str] = set()
    for cte in statement.find_all(exp.CTE):
        alias = cte.alias
        if alias:
            names.add(alias.lower())
    return names


def _extract_function_names(statement: exp.Expression) -> list[str]:
    found: list[str] = []
    seen: set[str] = set()
    for node in statement.find_all(exp.Func):
        if isinstance(node, exp.Anonymous):
            fname = node.name.lower()
        else:
            fname = (node.sql_name() or node.key or "").lower()
        if fname and fname not in seen:
            seen.add(fname)
            found.append(fname)
    return found


def _extract_raw_function_calls(statement_sql: str) -> list[str]:
    """Catch DuckDB table-valued or macro calls that SQLGlot may wrap unexpectedly."""
    stripped = _strip_comments_and_strings(statement_sql)
    # Remove quotes around identifiers and find identifier( patterns
    return [m.group(1).lower() for m in re.finditer(r"\b([A-Za-z_][A-Za-z0-9_]*)\s*\(", stripped)]


def _is_read_only_root(statement: exp.Expression) -> bool:
    """Only allow SELECT and set operations (UNION/INTERSECT/EXCEPT) of SELECTs."""
    if isinstance(statement, (exp.Select, exp.Subquery)):
        return True
    if isinstance(statement, exp.SetOperation):
        return _is_read_only_root(statement.this) and _is_read_only_root(statement.expression)
    return False


def _enforce_limit(
    statement: exp.Expression,
    default_limit: int,
    max_rows: int,
) -> tuple[exp.Expression, int, bool]:
    """Inject or cap top-level LIMIT clause in the AST."""
    if not isinstance(statement, (exp.Select, exp.SetOperation)):
        return statement, default_limit, False

    existing_limit = statement.args.get("limit")
    if existing_limit is None:
        statement.set("limit", exp.Limit(expression=exp.Literal.number(default_limit)))
        return statement, default_limit, True

    limit_expr = existing_limit.expression if isinstance(existing_limit, exp.Limit) else None
    if isinstance(limit_expr, exp.Literal) and limit_expr.is_int:
        try:
            requested = int(limit_expr.this)
        except ValueError:
            requested = max_rows + 1
        if requested <= 0:
            statement.set("limit", exp.Limit(expression=exp.Literal.number(default_limit)))
            return statement, default_limit, True
        if requested > max_rows:
            statement.set("limit", exp.Limit(expression=exp.Literal.number(max_rows)))
            return statement, max_rows, True
        return statement, requested, False

    # Non-literal limit (e.g., LIMIT ALL or arithmetic expression): force cap to max_rows.
    statement.set("limit", exp.Limit(expression=exp.Literal.number(max_rows)))
    return statement, max_rows, True


def validate_sql(
    raw_sql: str,
    *,
    allowed_tables: frozenset[str] = DEFAULT_ALLOWED_TABLES,
    default_limit: int = 100,
    max_rows: int = 500,
) -> SQLValidationResult:
    """Validate and sanitize a SQL query using SQLGlot AST parsing (DuckDB dialect).

    Guarantees:
    - Single read-only SELECT / WITH / set-operation statement.
    - No DDL, DML, PRAGMA, COPY, ATTACH, INSTALL, LOAD, SET, or admin commands.
    - No external file access, URL scans, or sensitive DuckDB metadata functions.
    - All referenced physical tables belong to *allowed_tables*.
    - Top-level LIMIT injected if absent and capped at *max_rows*.
    """
    original = raw_sql or ""
    if not isinstance(raw_sql, str) or not raw_sql.strip():
        return SQLValidationResult(
            is_valid=False,
            original_sql=original,
            error_code="EMPTY_QUERY",
            error_message="Query is empty. Please provide a single read-only SELECT statement.",
        )

    if len(raw_sql) > _MAX_QUERY_LENGTH:
        return SQLValidationResult(
            is_valid=False,
            original_sql=original,
            error_code="QUERY_TOO_LONG",
            error_message=f"Query exceeds maximum allowed length of {_MAX_QUERY_LENGTH} characters.",
        )

    if "\x00" in raw_sql:
        return SQLValidationResult(
            is_valid=False,
            original_sql=original,
            error_code="INVALID_CHARACTER",
            error_message="Null bytes are not permitted in SQL queries.",
        )

    # Strip a single trailing semicolon only; reject multiple statements or internal semicolons.
    cleaned = raw_sql.strip()
    if cleaned.endswith(";"):
        cleaned = cleaned[:-1].strip()

    # Check raw code outside string literals/comments for forbidden keywords.
    code_only = _strip_comments_and_strings(cleaned)
    if ";" in code_only:
        return SQLValidationResult(
            is_valid=False,
            original_sql=original,
            error_code="MULTIPLE_STATEMENTS",
            error_message="Blocked: Only one SQL statement is allowed at a time.",
        )

    # Reject REPLACE/SET only when not valid safe SELECT usage: check specifically via regex
    # Note: SQL function REPLACE('a','b','c') is safe; handle carefully after AST check.
    keyword_match = _FORBIDDEN_KEYWORDS_RE.search(code_only)
    if keyword_match:
        bad_kw = keyword_match.group(1).upper()
        # Allow legitimate string function calls like REPLACE(...) or SET inside harmless context?
        # We still strictly block DDL/DML keywords unconditionally, except REPLACE( function.
        is_replace_func = bad_kw == "REPLACE" and bool(
            re.search(r"\bREPLACE\s*\(", code_only, re.IGNORECASE)
        )
        # Allow 'SET' inside SQLGlot? No, DuckDB has no safe SET expression inside SELECT queries.
        # Allow 'LOAD' only if not keyword? Block all other matches directly.
        if not is_replace_func:
            return SQLValidationResult(
                is_valid=False,
                original_sql=original,
                error_code="FORBIDDEN_KEYWORD",
                error_message=f"Blocked: '{bad_kw}' is not permitted. Only read-only SELECT queries are allowed.",
            )

    # Parse with SQLGlot using DuckDB dialect.
    try:
        statements = sqlglot.parse(cleaned, read="duckdb")
    except ParseError as exc:
        return SQLValidationResult(
            is_valid=False,
            original_sql=original,
            error_code="PARSE_ERROR",
            error_message=f"Invalid SQL syntax: {exc}",
        )

    # Filter out empty trailing statements created by comments.
    non_empty_statements: list[exp.Expression] = [stmt for stmt in statements if stmt is not None]
    if len(non_empty_statements) != 1:
        return SQLValidationResult(
            is_valid=False,
            original_sql=original,
            error_code="MULTIPLE_STATEMENTS",
            error_message="Blocked: Exactly one SQL SELECT statement is required.",
        )

    stmt: exp.Expression = non_empty_statements[0]

    if not _is_read_only_root(stmt):
        return SQLValidationResult(
            is_valid=False,
            original_sql=original,
            error_code="NON_SELECT_STATEMENT",
            error_message=(
                f"Blocked: Statement type '{type(stmt).__name__}' is not allowed. "
                "Only read-only SELECT/WITH queries are permitted."
            ),
        )

    # Walk the entire AST for forbidden node types (catches nested DML/DDL inside CTEs/subqueries).
    if _FORBIDDEN_EXPRESSION_TYPES:
        for node in stmt.walk():
            if isinstance(node, _FORBIDDEN_EXPRESSION_TYPES):
                return SQLValidationResult(
                    is_valid=False,
                    original_sql=original,
                    error_code="FORBIDDEN_AST_NODE",
                    error_message=(
                        f"Blocked: Forbidden SQL operation '{type(node).__name__}' detected."
                    ),
                )

    # Reject SELECT ... FROM 'file.csv' / string literal table functions.
    for node in stmt.find_all(exp.Table):
        if isinstance(node.this, exp.Literal):
            return SQLValidationResult(
                is_valid=False,
                original_sql=original,
                error_code="EXTERNAL_FILE_ACCESS",
                error_message="Blocked: Direct file or URL access is not allowed in SQL queries.",
            )

    # Validate function calls (AST + raw identifier scan).
    referenced_functions = _extract_function_names(stmt)
    raw_funcs = _extract_raw_function_calls(cleaned)
    all_funcs = sorted(set(referenced_functions) | set(raw_funcs))
    for func_name in all_funcs:
        if _has_forbidden_function_name(func_name):
            return SQLValidationResult(
                is_valid=False,
                original_sql=original,
                error_code="FORBIDDEN_FUNCTION",
                error_message=(
                    f"Blocked: Function '{func_name}' is not allowed for security reasons."
                ),
            )

    # Validate table allowlist (excluding CTE aliases).
    cte_names = _extract_cte_names(stmt)
    allowed_lower = {t.lower() for t in allowed_tables}
    referenced_tables: list[str] = []
    seen_tables: set[str] = set()

    for table in stmt.find_all(exp.Table):
        catalog = (table.catalog or "").strip().lower()
        db_schema = (table.db or "").strip().lower()
        table_name = (table.name or "").strip()
        table_lower = table_name.lower()

        if not table_name:
            # Table-valued function like FROM range(10) — already checked by function rules.
            continue

        if _EXTERNAL_SOURCE_RE.search(table_name):
            return SQLValidationResult(
                is_valid=False,
                original_sql=original,
                error_code="EXTERNAL_FILE_ACCESS",
                error_message=f"Blocked: Unauthorized external source '{table_name}'.",
            )

        if catalog:
            return SQLValidationResult(
                is_valid=False,
                original_sql=original,
                error_code="UNAUTHORIZED_CATALOG",
                error_message=f"Blocked: Cross-database catalog access '{catalog}' is not allowed.",
            )

        if db_schema and db_schema != "main":
            return SQLValidationResult(
                is_valid=False,
                original_sql=original,
                error_code="UNAUTHORIZED_SCHEMA",
                error_message=f"Blocked: Access to schema '{db_schema}' is not allowed.",
            )

        if table_lower in cte_names and not db_schema:
            continue

        if table_lower not in allowed_lower:
            return SQLValidationResult(
                is_valid=False,
                original_sql=original,
                error_code="UNAUTHORIZED_TABLE",
                error_message=(
                    f"Blocked: Table or view '{table_name}' is not in the authorized warehouse allowlist."
                ),
            )

        if table_lower not in seen_tables:
            seen_tables.add(table_lower)
            referenced_tables.append(table_lower)

    # Also detect SELECT * FROM read_csv_auto(...) wrapped in Table -> Func node.
    for node in stmt.find_all(exp.ReadCSV):
        _ = node
        return SQLValidationResult(
            is_valid=False,
            original_sql=original,
            error_code="EXTERNAL_FILE_ACCESS",
            error_message="Blocked: File reading expressions are not permitted.",
        )

    # Enforce LIMIT on top-level query.
    bounded_stmt, limit_applied, was_modified = _enforce_limit(
        stmt, default_limit=default_limit, max_rows=max_rows
    )

    sanitized = bounded_stmt.sql(dialect="duckdb")

    return SQLValidationResult(
        is_valid=True,
        sanitized_sql=sanitized,
        original_sql=original,
        referenced_tables=referenced_tables,
        referenced_functions=referenced_functions,
        limit_applied=limit_applied,
        was_limit_modified=was_modified,
    )
