"""LangGraph-orchestrated BI Agent with SQLGlot validation, bounded retries, and grounding."""

from __future__ import annotations

import re
import sqlite3
import time
from contextlib import suppress
from pathlib import Path
from typing import Annotated, Any, Literal, TypedDict

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage
from langgraph.checkpoint.memory import MemorySaver
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages

from qryvix.config import Settings, get_settings, redact_secrets
from qryvix.db import execute_readonly_sql
from qryvix.etl import ensure_warehouse_ready
from qryvix.llm import GroqStructuredLLM, OfflineSemanticLLM, build_llm_backend
from qryvix.logging_utils import get_logger
from qryvix.metrics import analyze_revenue_change
from qryvix.schemas import (
    AnalystResponse,
    ChartRecommendation,
    GroundingCheck,
    IntentType,
    Language,
    QueryExecutionResult,
    RootCauseReport,
    SQLValidationResult,
    TokenUsage,
)
from qryvix.sql_security import validate_sql

logger = get_logger("agent")

_NUMBER_RE = re.compile(r"\b\d{1,3}(?:,\d{3})*(?:\.\d+)?\b|\b\d+(?:\.\d+)?\b")
_SECURITY_ERROR_CODES = frozenset(
    {
        "MULTIPLE_STATEMENTS",
        "FORBIDDEN_KEYWORD",
        "NON_SELECT_STATEMENT",
        "FORBIDDEN_AST_NODE",
        "EXTERNAL_FILE_ACCESS",
        "FORBIDDEN_FUNCTION",
        "UNAUTHORIZED_CATALOG",
        "UNAUTHORIZED_SCHEMA",
    }
)


class AgentState(TypedDict, total=False):
    messages: Annotated[list[BaseMessage], add_messages]
    question: str
    preferred_language: Language
    language: Language
    intent: IntentType
    in_scope: bool
    needs_sql: bool
    clarifying_question: str | None
    planned_sql: str
    tables_used: list[str]
    chart: dict[str, Any]
    queries: list[str]
    validation_results: list[dict[str, Any]]
    last_validation: dict[str, Any] | None
    last_execution: dict[str, Any] | None
    last_error: str | None
    attempts: int
    max_retries: int
    blocked: bool
    root_cause: dict[str, Any] | None
    answer: str
    data_warnings: list[str]
    grounding: dict[str, Any]
    token_usage: dict[str, int]
    status_trace: list[str]


def _merge_tokens(existing: dict[str, int] | None, delta: TokenUsage) -> dict[str, int]:
    base = existing or {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
    return {
        "prompt_tokens": base["prompt_tokens"] + delta.prompt_tokens,
        "completion_tokens": base["completion_tokens"] + delta.completion_tokens,
        "total_tokens": base["total_tokens"] + delta.total_tokens,
    }


def _history_from_messages(messages: list[BaseMessage], limit: int = 8) -> list[dict[str, str]]:
    items: list[dict[str, str]] = []
    for msg in messages[-limit:]:
        role = "user" if isinstance(msg, HumanMessage) else "assistant"
        content = msg.content if isinstance(msg.content, str) else str(msg.content)
        if content:
            items.append({"role": role, "content": content})
    return items


def _collect_reference_numbers(
    rows: list[dict[str, Any]],
    root_cause: dict[str, Any] | None = None,
) -> set[float]:
    nums: set[float] = set()

    def _visit(obj: Any) -> None:
        if isinstance(obj, bool) or obj is None:
            return
        if isinstance(obj, (int, float)):
            nums.add(round(float(obj), 2))
            nums.add(round(abs(float(obj)), 2))
        elif isinstance(obj, str):
            for match in _NUMBER_RE.findall(obj):
                try:
                    val = float(match.replace(",", ""))
                    nums.add(round(val, 2))
                except ValueError:
                    pass
        elif isinstance(obj, dict):
            for v in obj.values():
                _visit(v)
        elif isinstance(obj, list):
            for item in obj:
                _visit(item)

    _visit(rows)
    if root_cause:
        _visit(root_cause)
    return nums


def verify_grounding(
    answer: str,
    rows: list[dict[str, Any]],
    root_cause: dict[str, Any] | None = None,
) -> GroundingCheck:
    """Check whether numeric figures cited in the answer exist in query results."""
    # Strip years (e.g. 2018) and campaign codes (e.g. CMP05) without splitting decimals/commas.
    cleaned = re.sub(r"(?<![\d.,])20\d{2}(?![\d.,])", "", answer)
    cleaned = re.sub(r"\bCMP\d+\b", "", cleaned, flags=re.IGNORECASE)

    cited_raw = _NUMBER_RE.findall(cleaned)
    if not cited_raw:
        return GroundingCheck(is_grounded=True, notes="No numeric claims to verify.")

    ref_nums = _collect_reference_numbers(rows, root_cause)
    ref_nums.add(float(len(rows)))
    ungrounded: list[str] = []
    checked: list[str] = []

    for token in cited_raw:
        try:
            val = round(float(token.replace(",", "")), 2)
        except ValueError:
            continue
        # Ignore small bare integers commonly used as bullet numbers, row counts, or ratings.
        if (
            "." not in token
            and "," not in token
            and val in (0.0, 1.0, 2.0, 3.0, 4.0, 5.0, 8.0, 10.0)
        ):
            continue
        checked.append(token)
        # Allow small rounding tolerance (e.g. 0.05) against exact or rounded reference numbers
        matched = any(abs(val - ref) <= max(0.05, abs(ref) * 0.005) for ref in ref_nums)
        if not matched:
            ungrounded.append(token)

    is_grounded = len(ungrounded) == 0
    note = (
        "All cited figures grounded in database results."
        if is_grounded
        else f"Found figure(s) not directly matched in row preview: {', '.join(ungrounded[:5])}."
    )
    return GroundingCheck(
        is_grounded=is_grounded,
        checked_numbers=checked[:25],
        ungrounded_numbers=ungrounded[:10],
        notes=note,
    )


def _extract_root_cause_months(question: str, rows: list[dict[str, Any]]) -> tuple[str, str] | None:
    """Identify the two months to compare for revenue root-cause decomposition."""
    months_in_rows = sorted(
        {
            str(r.get("month"))
            for r in rows
            if r.get("month") and str(r.get("month")).startswith("2018-")
        }
    )
    if len(months_in_rows) >= 2:
        return months_in_rows[0], months_in_rows[1]
    q = question.lower()
    if "june" in q and "may" in q:
        return "2018-05", "2018-06"
    if "july" in q and "june" in q:
        return "2018-06", "2018-07"
    if "august" in q and "july" in q:
        return "2018-07", "2018-08"
    return None


class QRYVIXAgent:
    """Compiled LangGraph BI agent with pluggable LLM backend and warehouse path."""

    def __init__(
        self,
        *,
        settings: Settings | None = None,
        db_path: Path | None = None,
        llm_backend: OfflineSemanticLLM | GroqStructuredLLM | Any | None = None,
        use_sqlite_checkpointer: bool = False,
    ) -> None:
        self.settings = settings or get_settings()
        self.db_path = db_path or self.settings.warehouse_path
        self.llm = llm_backend if llm_backend is not None else build_llm_backend(self.settings)
        self._sqlite_conn: sqlite3.Connection | None = None

        if use_sqlite_checkpointer:
            self.settings.ensure_directories()
            self._sqlite_conn = sqlite3.connect(
                str(self.settings.checkpoint_db_path),
                check_same_thread=False,
            )
            self.checkpointer: Any = SqliteSaver(self._sqlite_conn)
        else:
            self.checkpointer = MemorySaver()

        self.graph = self._build_graph()

    def close(self) -> None:
        if self._sqlite_conn is not None:
            with suppress(Exception):
                self._sqlite_conn.close()
            self._sqlite_conn = None

    def _build_graph(self) -> Any:
        workflow = StateGraph(AgentState)

        workflow.add_node("scope_guard", self._node_scope_guard)
        workflow.add_node("direct_reply", self._node_direct_reply)
        workflow.add_node("plan_sql", self._node_plan_sql)
        workflow.add_node("validate_sql", self._node_validate_sql)
        workflow.add_node("execute_sql", self._node_execute_sql)
        workflow.add_node("root_cause_enrich", self._node_root_cause_enrich)
        workflow.add_node("synthesize", self._node_synthesize)
        workflow.add_node("grounding_check", self._node_grounding_check)
        workflow.add_node("error_reply", self._node_error_reply)

        workflow.add_edge(START, "scope_guard")
        workflow.add_conditional_edges(
            "scope_guard",
            self._route_after_scope,
            {"direct_reply": "direct_reply", "plan_sql": "plan_sql"},
        )
        workflow.add_edge("direct_reply", END)
        workflow.add_edge("plan_sql", "validate_sql")
        workflow.add_conditional_edges(
            "validate_sql",
            self._route_after_validate,
            {
                "execute_sql": "execute_sql",
                "plan_sql": "plan_sql",
                "error_reply": "error_reply",
            },
        )
        workflow.add_conditional_edges(
            "execute_sql",
            self._route_after_execute,
            {
                "root_cause_enrich": "root_cause_enrich",
                "synthesize": "synthesize",
                "plan_sql": "plan_sql",
                "error_reply": "error_reply",
            },
        )
        workflow.add_edge("root_cause_enrich", "synthesize")
        workflow.add_edge("synthesize", "grounding_check")
        workflow.add_edge("grounding_check", END)
        workflow.add_edge("error_reply", END)

        return workflow.compile(checkpointer=self.checkpointer)

    def _node_scope_guard(self, state: AgentState) -> dict[str, Any]:
        question = state["question"]
        pref_lang = state.get("preferred_language")
        history = _history_from_messages(state.get("messages", [])[:-1])

        decision, usage = self.llm.decide_scope(
            question,
            preferred_language=pref_lang,
            history=history,
        )
        return {
            "intent": decision.intent,
            "in_scope": decision.in_scope,
            "language": decision.language,
            "needs_sql": decision.needs_sql,
            "clarifying_question": decision.clarifying_question,
            "token_usage": _merge_tokens(state.get("token_usage"), usage),
            "blocked": decision.intent == "blocked_request",
            "status_trace": ["Scope checked"],
        }

    def _route_after_scope(self, state: AgentState) -> Literal["direct_reply", "plan_sql"]:
        if state.get("needs_sql") and state.get("in_scope"):
            return "plan_sql"
        return "direct_reply"

    def _node_direct_reply(self, state: AgentState) -> dict[str, Any]:
        intent = state.get("intent", "out_of_scope")
        lang = state.get("language", "English")

        if intent == "blocked_request":
            text = (
                "Main sirf read-only business analytics queries chala sakta hoon. "
                "Data modify karna, external files padhna ya rules bypass karna allowed nahi hai."
                if lang == "Hinglish"
                else "I only have read-only access to the company analytics warehouse. "
                "Modifying data, accessing external files, or overriding safety rules is blocked."
            )
            blocked = True
        elif intent == "greeting":
            text = (
                "Namaste! Main QRYVIX BI Analyst hoon. Sales, revenue, targets, promotions ya reviews ke baare mein poochiye."
                if lang == "Hinglish"
                else "Hello! I'm your QRYVIX BI Analyst. Ask me about sales, revenue, targets, promotions, or customer reviews."
            )
            blocked = False
        elif intent == "capabilities":
            text = (
                "Main aapke company warehouse (orders, customers, products, sellers, payments, "
                "targets, regions, promotions aur reviews) ko safely read-only SQL se analyze kar sakta hoon."
                if lang == "Hinglish"
                else "I can analyze your connected business data — orders, customers, products, sellers, "
                "payments, monthly targets, regions, promotions, customer reviews, and data-quality checks — "
                "using validated read-only SQL with interactive charts and downloadable reports."
            )
            blocked = False
        elif intent == "clarification" and state.get("clarifying_question"):
            text = str(state["clarifying_question"])
            blocked = False
        else:
            text = (
                "Main sirf aapke business data (sales, targets, promotions, reviews) se jude sawaalon ka jawab de sakta hoon. "
                "Try kijiye: 'June 2018 mein kaun se regions ne target miss kiya?'"
                if lang == "Hinglish"
                else "I can only answer questions about your business data, like sales, targets, "
                "promotions or reviews. Try asking: 'Which regions missed their target in June 2018?'"
            )
            blocked = False

        return {
            "answer": text,
            "blocked": blocked,
            "messages": [AIMessage(content=text)],
            "grounding": GroundingCheck(is_grounded=True, notes="Non-SQL reply.").model_dump(),
        }

    def _node_plan_sql(self, state: AgentState) -> dict[str, Any]:
        attempts = int(state.get("attempts", 0)) + 1
        history = _history_from_messages(state.get("messages", [])[:-1])
        plan, usage = self.llm.plan_sql(
            state["question"],
            language=state.get("language", "English"),
            intent=state.get("intent", "analytics_query"),
            history=history,
            error_feedback=state.get("last_error"),
        )
        trace = list(state.get("status_trace") or [])
        trace.append(f"SQL planned (attempt {attempts})")
        return {
            "attempts": attempts,
            "planned_sql": plan.sql,
            "tables_used": plan.tables_used,
            "chart": plan.chart.model_dump(),
            "token_usage": _merge_tokens(state.get("token_usage"), usage),
            "status_trace": trace,
        }

    def _node_validate_sql(self, state: AgentState) -> dict[str, Any]:
        planned = state.get("planned_sql", "")
        validation = validate_sql(
            planned,
            default_limit=self.settings.default_limit,
            max_rows=self.settings.max_rows,
        )
        validations = list(state.get("validation_results") or [])
        validations.append(validation.model_dump())

        queries = list(state.get("queries") or [])
        if validation.is_valid and validation.sanitized_sql:
            queries.append(validation.sanitized_sql)
        else:
            queries.append(planned)

        trace = list(state.get("status_trace") or [])
        trace.append(
            "SQL validated" if validation.is_valid else f"SQL blocked: {validation.error_code}"
        )

        return {
            "validation_results": validations,
            "last_validation": validation.model_dump(),
            "queries": queries,
            "tables_used": validation.referenced_tables or state.get("tables_used", []),
            "last_error": None if validation.is_valid else validation.error_message,
            "blocked": (not validation.is_valid)
            and (validation.error_code in _SECURITY_ERROR_CODES),
            "status_trace": trace,
        }

    def _route_after_validate(
        self, state: AgentState
    ) -> Literal["execute_sql", "plan_sql", "error_reply"]:
        last_val = state.get("last_validation") or {}
        if last_val.get("is_valid"):
            return "execute_sql"
        if last_val.get("error_code") in _SECURITY_ERROR_CODES:
            return "error_reply"
        if int(state.get("attempts", 0)) < int(
            state.get("max_retries", self.settings.max_sql_retries)
        ):
            return "plan_sql"
        return "error_reply"

    def _node_execute_sql(self, state: AgentState) -> dict[str, Any]:
        last_val = state.get("last_validation") or {}
        sql_to_run = str(last_val.get("sanitized_sql") or state.get("planned_sql") or "")
        _, execution = execute_readonly_sql(
            sql_to_run,
            db_path=self.db_path,
            timeout_seconds=self.settings.query_timeout_seconds,
            default_limit=self.settings.default_limit,
            max_rows=self.settings.max_rows,
        )
        trace = list(state.get("status_trace") or [])
        trace.append(
            f"Query executed ({execution.row_count} rows, {execution.latency_ms:.0f} ms)"
            if execution.success
            else "Query execution error"
        )
        return {
            "last_execution": execution.model_dump(),
            "last_error": None if execution.success else execution.error,
            "status_trace": trace,
        }

    def _route_after_execute(
        self, state: AgentState
    ) -> Literal["root_cause_enrich", "synthesize", "plan_sql", "error_reply"]:
        last_exec = state.get("last_execution") or {}
        if last_exec.get("success"):
            if state.get("intent") == "root_cause":
                return "root_cause_enrich"
            return "synthesize"
        err = str(last_exec.get("error") or "")
        if "TIMEOUT" in err:
            return "error_reply"
        if int(state.get("attempts", 0)) < int(
            state.get("max_retries", self.settings.max_sql_retries)
        ):
            return "plan_sql"
        return "error_reply"

    def _node_root_cause_enrich(self, state: AgentState) -> dict[str, Any]:
        last_exec = state.get("last_execution") or {}
        rows = last_exec.get("rows") or []
        pair = _extract_root_cause_months(state["question"], rows)
        if not pair:
            return {"root_cause": None}
        try:
            report = analyze_revenue_change(pair[0], pair[1], db_path=self.db_path)
            return {"root_cause": report.model_dump()}
        except Exception as exc:
            logger.warning("root_cause_enrichment_failed", extra={"error": str(exc)})
            return {"root_cause": None}

    def _node_synthesize(self, state: AgentState) -> dict[str, Any]:
        last_exec = state.get("last_execution") or {}
        rc_dict = state.get("root_cause")
        rc_obj = RootCauseReport(**rc_dict) if rc_dict else None
        synthesis, usage = self.llm.synthesize(
            state["question"],
            language=state.get("language", "English"),
            columns=last_exec.get("columns") or [],
            rows=last_exec.get("rows") or [],
            tables_used=state.get("tables_used") or [],
            warning=last_exec.get("warning"),
            root_cause=rc_obj,
        )
        trace = list(state.get("status_trace") or [])
        trace.append("Answer synthesized")
        return {
            "answer": synthesis.answer,
            "data_warnings": synthesis.data_caveats,
            "tables_used": synthesis.tables_used or state.get("tables_used", []),
            "token_usage": _merge_tokens(state.get("token_usage"), usage),
            "messages": [AIMessage(content=synthesis.answer)],
            "status_trace": trace,
        }

    def _node_grounding_check(self, state: AgentState) -> dict[str, Any]:
        last_exec = state.get("last_execution") or {}
        grounding = verify_grounding(
            state.get("answer", ""),
            last_exec.get("rows") or [],
            state.get("root_cause"),
        )
        warnings = list(state.get("data_warnings") or [])
        if not grounding.is_grounded:
            warnings.append(f"Grounding check note: {grounding.notes}")
        return {"grounding": grounding.model_dump(), "data_warnings": warnings}

    def _node_error_reply(self, state: AgentState) -> dict[str, Any]:
        lang = state.get("language", "English")
        blocked = bool(state.get("blocked"))
        raw_err = redact_secrets(str(state.get("last_error") or "Unable to complete the query."))

        if blocked:
            msg = (
                f"Suraksha ke kaaran yeh query block ki gayi: {raw_err}"
                if lang == "Hinglish"
                else f"This query was blocked by QRYVIX SQL security guardrails: {raw_err}"
            )
        else:
            msg = (
                f"Query {state.get('attempts', 1)} attempts ke baad bhi run nahi ho saki: {raw_err}"
                if lang == "Hinglish"
                else f"I couldn't complete this query after {state.get('attempts', 1)} attempt(s): {raw_err}"
            )
        return {
            "answer": msg,
            "blocked": blocked,
            "messages": [AIMessage(content=msg)],
            "grounding": GroundingCheck(
                is_grounded=True, notes="Error/blocked reply."
            ).model_dump(),
        }

    def ask(
        self,
        question: str,
        *,
        thread_id: str,
        language: Language | None = None,
    ) -> AnalystResponse:
        """Execute a full guarded LangGraph turn and return a structured AnalystResponse."""
        started = time.perf_counter()
        initial_state: AgentState = {
            "messages": [HumanMessage(content=question)],
            "question": question,
            "attempts": 0,
            "max_retries": self.settings.max_sql_retries,
            "queries": [],
            "validation_results": [],
            "last_validation": None,
            "last_execution": None,
            "last_error": None,
            "blocked": False,
            "root_cause": None,
            "data_warnings": [],
            "token_usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
            "status_trace": [],
        }
        if language is not None:
            initial_state["preferred_language"] = language

        try:
            final_state: dict[str, Any] = self.graph.invoke(
                initial_state,
                config={"configurable": {"thread_id": thread_id}},
            )
        except Exception as exc:
            elapsed_ms = (time.perf_counter() - started) * 1000.0
            safe_err = redact_secrets(str(exc))
            logger.exception("agent_turn_failed", extra={"error": safe_err})
            return AnalystResponse(
                answer=f"An internal error occurred while analyzing your question: {safe_err}",
                language=language or "English",
                latency_ms=round(elapsed_ms, 2),
                llm_backend=getattr(self.llm, "backend_name", "unknown"),
                error=safe_err,
            )

        elapsed_ms = (time.perf_counter() - started) * 1000.0
        last_exec = final_state.get("last_execution") or {}
        validations = [
            SQLValidationResult(**v) for v in (final_state.get("validation_results") or [])
        ]
        chart_dict = final_state.get("chart") or {}
        chart = ChartRecommendation(**chart_dict) if chart_dict else ChartRecommendation()
        grounding_dict = final_state.get("grounding") or {}
        grounding = (
            GroundingCheck(**grounding_dict) if grounding_dict else GroundingCheck(is_grounded=True)
        )
        token_dict = final_state.get("token_usage") or {}

        exec_error = None
        if last_exec and not last_exec.get("success", True):
            exec_error = last_exec.get("error")

        response = AnalystResponse(
            answer=str(final_state.get("answer") or ""),
            intent=final_state.get("intent", "analytics_query"),
            language=final_state.get("language", language or "English"),
            queries=list(final_state.get("queries") or []),
            validation_results=validations,
            data_rows=list(last_exec.get("rows") or []),
            data_columns=list(last_exec.get("columns") or []),
            chart=chart,
            tables_used=list(final_state.get("tables_used") or []),
            data_warnings=list(final_state.get("data_warnings") or []),
            grounding=grounding,
            attempts=int(final_state.get("attempts") or 0),
            latency_ms=round(elapsed_ms, 2),
            token_usage=TokenUsage(**token_dict) if token_dict else TokenUsage(),
            llm_backend=getattr(self.llm, "backend_name", "unknown"),
            blocked=bool(final_state.get("blocked")),
            error=exec_error,
        )
        logger.info(
            "agent_turn_completed",
            extra={
                "intent": response.intent,
                "backend": response.llm_backend,
                "attempts": response.attempts,
                "blocked": response.blocked,
                "latency_ms": response.latency_ms,
                "total_tokens": response.token_usage.total_tokens,
            },
        )
        return response


def create_default_agent(*, use_sqlite_checkpointer: bool = True) -> QRYVIXAgent:
    """Create the default QRYVIX BI Agent after ensuring warehouse readiness."""
    settings = get_settings()
    ensure_warehouse_ready(settings)
    return QRYVIXAgent(settings=settings, use_sqlite_checkpointer=use_sqlite_checkpointer)


def _format_exec_preview(exec_result: QueryExecutionResult) -> str:
    return f"{exec_result.row_count} rows"
