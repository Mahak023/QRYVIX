"""Pydantic structured schemas for LLM outputs, SQL validation, analytics, and telemetry."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

Language = Literal["English", "Hinglish"]
IntentType = Literal[
    "analytics_query",
    "root_cause",
    "data_quality",
    "greeting",
    "capabilities",
    "clarification",
    "out_of_scope",
    "blocked_request",
]


class TokenUsage(BaseModel):
    """Token accounting for a single agent turn or LLM call."""

    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0


class ScopeDecision(BaseModel):
    """Structured routing decision produced by the scope guard node."""

    intent: IntentType
    in_scope: bool = True
    language: Language = "English"
    needs_sql: bool = False
    reason: str = ""
    clarifying_question: str | None = None


class ChartRecommendation(BaseModel):
    """Structured visualization recommendation bound to actual query columns."""

    chart_type: Literal["none", "line", "bar", "stacked_bar", "pie", "scatter", "table"] = "none"
    x_column: str | None = None
    y_columns: list[str] = Field(default_factory=list)
    color_column: str | None = None
    title: str = ""


class SQLGenerationPlan(BaseModel):
    """Structured SQL generation output from the LLM planner."""

    sql: str = Field(..., description="Single read-only DuckDB SELECT or WITH query.")
    rationale: str = Field(default="", description="Brief business logic explanation.")
    tables_used: list[str] = Field(default_factory=list)
    chart: ChartRecommendation = Field(default_factory=ChartRecommendation)
    needs_clarification: bool = False
    clarifying_question: str | None = None


class SQLValidationResult(BaseModel):
    """Output of SQLGlot AST read-only security validation."""

    is_valid: bool
    sanitized_sql: str | None = None
    original_sql: str
    referenced_tables: list[str] = Field(default_factory=list)
    referenced_functions: list[str] = Field(default_factory=list)
    limit_applied: int | None = None
    was_limit_modified: bool = False
    error_code: str | None = None
    error_message: str | None = None


class QueryExecutionResult(BaseModel):
    """Structured outcome of executing a validated DuckDB query."""

    success: bool
    sql: str
    columns: list[str] = Field(default_factory=list)
    rows: list[dict[str, Any]] = Field(default_factory=list)
    row_count: int = 0
    truncated: bool = False
    latency_ms: float = 0.0
    error: str | None = None
    warning: str | None = None


class DataQualityIssue(BaseModel):
    """Structured data quality finding stored during ETL."""

    check_id: str
    severity: Literal["info", "warning", "error"]
    table_name: str
    category: str
    summary: str
    affected_rows: int = 0
    details: str = ""
    detected_at: str = ""


class FreshnessInfo(BaseModel):
    """Data freshness and ETL run metadata."""

    built_at_utc: str
    source_files: dict[str, str] = Field(default_factory=dict)
    min_order_date: str | None = None
    max_order_date: str | None = None
    latest_complete_month: str | None = None
    partial_months: list[str] = Field(default_factory=list)
    table_row_counts: dict[str, int] = Field(default_factory=dict)


class RootCauseFactor(BaseModel):
    """Single verified driver inside a revenue change decomposition."""

    dimension: str
    segment: str
    prev_value: float
    curr_value: float
    delta_value: float
    delta_pct: float | None = None
    contribution_pct: float | None = None


class RootCauseReport(BaseModel):
    """Deterministic multi-dimensional revenue change root-cause report."""

    base_month: str
    compare_month: str
    prev_revenue: float
    curr_revenue: float
    delta_revenue: float
    delta_pct: float | None = None
    prev_orders: int
    curr_orders: int
    delta_orders: int
    prev_aov: float
    curr_aov: float
    delta_aov: float
    volume_effect: float
    aov_effect: float
    top_region_drivers: list[RootCauseFactor] = Field(default_factory=list)
    top_category_drivers: list[RootCauseFactor] = Field(default_factory=list)
    caveats: list[str] = Field(default_factory=list)


class NarrativeSynthesis(BaseModel):
    """Structured grounded final narrative produced by the synthesizer."""

    answer: str
    key_numbers: list[str] = Field(default_factory=list)
    possible_reasons: list[str] = Field(default_factory=list)
    data_caveats: list[str] = Field(default_factory=list)
    tables_used: list[str] = Field(default_factory=list)
    confidence: Literal["high", "medium", "low"] = "high"


class GroundingCheck(BaseModel):
    """Result of verifying that cited numbers appear in tool/query outputs."""

    is_grounded: bool
    checked_numbers: list[str] = Field(default_factory=list)
    ungrounded_numbers: list[str] = Field(default_factory=list)
    notes: str = ""


class AnalystResponse(BaseModel):
    """Complete structured response returned by the QRYVIX BI Agent."""

    answer: str
    intent: IntentType = "analytics_query"
    language: Language = "English"
    queries: list[str] = Field(default_factory=list)
    validation_results: list[SQLValidationResult] = Field(default_factory=list)
    data_rows: list[dict[str, Any]] = Field(default_factory=list)
    data_columns: list[str] = Field(default_factory=list)
    chart: ChartRecommendation = Field(default_factory=ChartRecommendation)
    tables_used: list[str] = Field(default_factory=list)
    data_warnings: list[str] = Field(default_factory=list)
    grounding: GroundingCheck = Field(default_factory=lambda: GroundingCheck(is_grounded=True))
    attempts: int = 0
    latency_ms: float = 0.0
    token_usage: TokenUsage = Field(default_factory=TokenUsage)
    llm_backend: str = "offline"
    blocked: bool = False
    error: str | None = None
