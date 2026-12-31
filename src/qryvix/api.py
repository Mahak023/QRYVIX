"""Production FastAPI application exposing QRYVIX BI Analytics & Agent APIs."""

from __future__ import annotations

import io
import threading
import time
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import duckdb
import jwt
import pandas as pd
from fastapi import (
    Depends,
    FastAPI,
    File,
    Form,
    Header,
    HTTPException,
    Query,
    Request,
    Response,
    UploadFile,
    status,
)
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from pydantic import BaseModel, Field

from qryvix import __version__
from qryvix.agent import QRYVIXAgent
from qryvix.analyzer import generate_comprehensive_analysis
from qryvix.auth import AuthenticatedUser, AuthStore, AuthTokenResponse
from qryvix.cleaning import apply_approved_actions, auto_clean_dataframe
from qryvix.config import Settings, get_settings, redact_secrets
from qryvix.datasets import (
    MAX_UPLOAD_BYTES,
    DatasetRegistry,
    clean_column_headers,
    get_dataset_lock,
    read_uploaded_dataframe,
)
from qryvix.db import dataframe_to_records, get_table_schema, list_allowed_tables
from qryvix.dynamic_agent import answer_dataset_question
from qryvix.etl import ensure_warehouse_ready
from qryvix.exports import build_json_audit_bytes, build_markdown_report
from qryvix.llm import build_llm_backend
from qryvix.logging_utils import configure_logging, get_logger
from qryvix.metrics import (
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
from qryvix.rate_limit import SlidingWindowRateLimiter
from qryvix.schemas import AnalystResponse, SQLValidationResult
from qryvix.sql_security import validate_sql
from qryvix.storage import ConversationStore, scoped_thread_id

logger = get_logger("api")


class RegisterRequest(BaseModel):
    email: str = Field(..., min_length=5, max_length=120)
    password: str = Field(..., min_length=8, max_length=128)
    display_name: str = Field(default="", max_length=60)


class LoginRequest(BaseModel):
    email: str = Field(..., min_length=3, max_length=120)
    password: str = Field(..., min_length=1, max_length=128)


class GuestRequest(BaseModel):
    display_name: str = Field(default="Demo Analyst", max_length=40)


class ChatRequest(BaseModel):
    question: str = Field(..., min_length=1, max_length=1500)
    chat_id: str | None = Field(default=None, max_length=80)


class CleaningApproveRequest(BaseModel):
    action_ids: list[str] = Field(..., min_length=1, max_length=50)


class ChatTurnResponse(BaseModel):
    chat_id: str
    response: AnalystResponse


class SQLValidateRequest(BaseModel):
    sql: str = Field(..., min_length=1, max_length=8000)


class AppRuntime:
    """Container holding initialized backend services attached to FastAPI app.state."""

    def __init__(self, settings: Settings, *, llm_backend: Any | None = None) -> None:
        self.settings = settings
        self.settings.ensure_directories()
        self.warehouse_path = ensure_warehouse_ready(self.settings)
        self.auth_store = AuthStore(db_path=self.settings.auth_db_path, settings=self.settings)
        self.conversation_store = ConversationStore(db_path=self.settings.conversation_db_path)
        self.dataset_registry = DatasetRegistry(settings=self.settings)
        self.agent = QRYVIXAgent(
            settings=self.settings,
            db_path=self.warehouse_path,
            llm_backend=llm_backend
            if llm_backend is not None
            else build_llm_backend(self.settings),
            use_sqlite_checkpointer=True,
        )
        self.api_limiter = SlidingWindowRateLimiter(
            max_requests=self.settings.rate_limit_api_per_min, window_seconds=60.0
        )
        self.chat_limiter = SlidingWindowRateLimiter(
            max_requests=self.settings.rate_limit_chat_per_min, window_seconds=60.0
        )

    def close(self) -> None:
        self.agent.close()


def _client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for", "")
    if forwarded:
        return forwarded.split(",")[0].strip()
    if request.client and request.client.host:
        return request.client.host
    return "unknown"


def create_app(
    settings: Settings | None = None,
    *,
    llm_backend: Any | None = None,
) -> FastAPI:
    """Build and configure the QRYVIX FastAPI application."""
    cfg = settings or get_settings()
    configure_logging(level=cfg.log_level, log_format=cfg.log_format)

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        if not hasattr(application.state, "runtime"):
            application.state.runtime = AppRuntime(cfg, llm_backend=llm_backend)
        logger.info(
            "api_startup",
            extra={
                "version": __version__,
                "environment": cfg.environment,
                "backend": application.state.runtime.agent.llm.backend_name,
            },
        )
        try:
            yield
        finally:
            rt: AppRuntime | None = getattr(application.state, "runtime", None)
            if rt is not None:
                rt.close()

    app = FastAPI(
        title="QRYVIX BI API",
        version=__version__,
        description=(
            "Hardened AI Business Intelligence API powered by DuckDB, SQLGlot AST validation, "
            "LangGraph orchestration, semantic metrics layer, and user-isolated conversation storage."
        ),
        lifespan=lifespan,
    )

    # Eagerly attach runtime only when settings/llm_backend explicitly provided (or via lifespan).
    app.state.runtime = AppRuntime(cfg, llm_backend=llm_backend)

    # Strict CORS configuration
    cors_origins = cfg.parsed_cors_origins
    if cors_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=cors_origins,
            allow_credentials=True,
            allow_methods=["GET", "POST", "DELETE", "OPTIONS"],
            allow_headers=["Authorization", "Content-Type", "X-Request-ID"],
            expose_headers=["X-Request-ID", "X-RateLimit-Remaining"],
        )

    @app.middleware("http")
    async def security_and_logging_middleware(request: Request, call_next: Any) -> Response:
        req_id = request.headers.get("x-request-id") or uuid.uuid4().hex[:16]
        started = time.perf_counter()

        # Global per-IP rate limiting (skip health probes)
        if request.url.path not in ("/health", "/api/v1/health", "/api/v1/readiness"):
            rt: AppRuntime = request.app.state.runtime
            allowed, remaining, retry_after = rt.api_limiter.check(f"ip:{_client_ip(request)}")
            if not allowed:
                return JSONResponse(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    content={"detail": "Rate limit exceeded. Please retry shortly."},
                    headers={"Retry-After": str(retry_after), "X-Request-ID": req_id},
                )
        else:
            remaining = cfg.rate_limit_api_per_min

        response: Response = await call_next(request)
        elapsed_ms = (time.perf_counter() - started) * 1000.0

        response.headers["X-Request-ID"] = req_id
        response.headers["X-RateLimit-Remaining"] = str(remaining)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        response.headers["Permissions-Policy"] = "geolocation=(), microphone=(), camera=()"
        if request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"

        logger.info(
            "http_request",
            extra={
                "request_id": req_id,
                "method": request.method,
                "path": request.url.path,
                "status_code": response.status_code,
                "latency_ms": round(elapsed_ms, 2),
            },
        )
        return response

    @app.exception_handler(Exception)
    async def safe_exception_handler(request: Request, exc: Exception) -> JSONResponse:
        safe_msg = redact_secrets(str(exc))
        logger.exception("unhandled_api_error", extra={"path": request.url.path, "error": safe_msg})
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content={"detail": "An internal server error occurred."},
        )

    def get_runtime(request: Request) -> AppRuntime:
        rt: AppRuntime = request.app.state.runtime
        return rt

    def get_current_user(
        request: Request,
        authorization: str | None = Header(default=None),
    ) -> AuthenticatedUser:
        if not authorization or not authorization.lower().startswith("bearer "):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Authentication required. Provide a Bearer token.",
                headers={"WWW-Authenticate": "Bearer"},
            )
        token = authorization.split(" ", 1)[1].strip()
        if not token:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Bearer token is empty.",
            )
        rt = get_runtime(request)
        try:
            return rt.auth_store.verify_token(token)
        except jwt.ExpiredSignatureError as exc:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Session token expired. Please sign in again.",
            ) from exc
        except jwt.InvalidTokenError as exc:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid authentication token.",
            ) from exc

    # --- Health & Readiness ---

    @app.get("/health")
    @app.get("/api/v1/health")
    def health(request: Request) -> dict[str, Any]:
        rt = get_runtime(request)
        return {
            "status": "ok",
            "service": "qryvix-bi-api",
            "version": __version__,
            "llm_backend": rt.agent.llm.backend_name,
            "environment": rt.settings.environment,
        }

    @app.get("/api/v1/readiness")
    def readiness(request: Request) -> dict[str, Any]:
        rt = get_runtime(request)
        freshness = get_freshness_info(rt.warehouse_path)
        tables = list_allowed_tables(rt.warehouse_path)
        return {
            "status": "ready",
            "warehouse_tables": len(tables),
            "latest_complete_month": freshness.latest_complete_month,
            "partial_months": freshness.partial_months,
            "built_at_utc": freshness.built_at_utc,
        }

    # --- Authentication ---

    @app.post("/api/v1/auth/register", response_model=AuthTokenResponse, status_code=201)
    def register(payload: RegisterRequest, request: Request) -> AuthTokenResponse:
        rt = get_runtime(request)
        try:
            return rt.auth_store.register(
                email=payload.email,
                password=payload.password,
                display_name=payload.display_name,
            )
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    @app.post("/api/v1/auth/login", response_model=AuthTokenResponse)
    def login(payload: LoginRequest, request: Request) -> AuthTokenResponse:
        rt = get_runtime(request)
        try:
            return rt.auth_store.login(email=payload.email, password=payload.password)
        except PermissionError as exc:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=str(exc)) from exc

    @app.post("/api/v1/auth/guest", response_model=AuthTokenResponse)
    def guest_session(request: Request, payload: GuestRequest | None = None) -> AuthTokenResponse:
        rt = get_runtime(request)
        label = payload.display_name if payload else "Demo Analyst"
        return rt.auth_store.create_guest_session(label=label)

    @app.get("/api/v1/auth/me", response_model=AuthenticatedUser)
    def me(user: AuthenticatedUser = Depends(get_current_user)) -> AuthenticatedUser:  # noqa: B008
        return user

    # --- Semantic Metrics & Dashboard Endpoints (Public Read-Only Aggregate Demo Data) ---

    @app.get("/api/v1/kpis")
    def kpis(request: Request) -> dict[str, Any]:
        rt = get_runtime(request)
        return get_executive_kpis(rt.warehouse_path)

    @app.get("/api/v1/metrics/monthly")
    def monthly_metrics(request: Request) -> list[dict[str, Any]]:
        rt = get_runtime(request)
        return get_monthly_revenue_series(rt.warehouse_path)

    @app.get("/api/v1/metrics/targets")
    def target_metrics(
        request: Request,
        month: str = Query(default="2018-06", pattern=r"^2018-(0[1-9]|1[0-2])$"),
    ) -> list[dict[str, Any]]:
        rt = get_runtime(request)
        return get_region_target_attainment(month=month, db_path=rt.warehouse_path)

    @app.get("/api/v1/metrics/root-cause")
    def root_cause_metrics(
        request: Request,
        base_month: str = Query(default="2018-05", pattern=r"^2018-(0[1-9]|1[0-2])$"),
        compare_month: str = Query(default="2018-06", pattern=r"^2018-(0[1-9]|1[0-2])$"),
    ) -> dict[str, Any]:
        if base_month == compare_month:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="base_month and compare_month must differ.",
            )
        rt = get_runtime(request)
        try:
            report = analyze_revenue_change(base_month, compare_month, db_path=rt.warehouse_path)
            return report.model_dump()
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc

    @app.get("/api/v1/metrics/delivery-reviews")
    def delivery_reviews(request: Request) -> list[dict[str, Any]]:
        rt = get_runtime(request)
        return get_late_delivery_review_impact(rt.warehouse_path)

    @app.get("/api/v1/metrics/payments")
    def payments(request: Request) -> list[dict[str, Any]]:
        rt = get_runtime(request)
        return get_payment_breakdown(rt.warehouse_path)

    @app.get("/api/v1/metrics/promos")
    def promos(request: Request) -> list[dict[str, Any]]:
        rt = get_runtime(request)
        return get_promo_summary(rt.warehouse_path)

    # --- Data Quality, Freshness & Governance ---

    @app.get("/api/v1/quality")
    def quality(request: Request) -> list[dict[str, Any]]:
        rt = get_runtime(request)
        return [i.model_dump() for i in get_data_quality_issues(rt.warehouse_path)]

    @app.get("/api/v1/freshness")
    def freshness(request: Request) -> dict[str, Any]:
        rt = get_runtime(request)
        return get_freshness_info(rt.warehouse_path).model_dump()

    @app.get("/api/v1/schema")
    def list_schema_tables(request: Request) -> dict[str, list[str]]:
        rt = get_runtime(request)
        return {"tables": list_allowed_tables(rt.warehouse_path)}

    @app.get("/api/v1/schema/{table_name}")
    def inspect_schema(table_name: str, request: Request) -> dict[str, str]:
        rt = get_runtime(request)
        result = get_table_schema(table_name, db_path=rt.warehouse_path)
        if result.startswith("BLOCKED:"):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=result)
        if result.startswith("Could not inspect"):
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=result)
        return {"table_name": table_name, "schema": result}

    @app.post("/api/v1/sql/validate", response_model=SQLValidationResult)
    def dry_run_validate_sql(payload: SQLValidateRequest, request: Request) -> SQLValidationResult:
        rt = get_runtime(request)
        return validate_sql(
            payload.sql,
            default_limit=rt.settings.default_limit,
            max_rows=rt.settings.max_rows,
        )

    def _run_dataset_pipeline(rt: AppRuntime, user_id: str, dataset_id: str) -> None:
        """Execute ingestion, safe auto-cleaning, DuckDB materialization, and real SQL analysis."""
        ds = rt.dataset_registry.get_dataset(user_id, dataset_id)
        if not ds:
            return
        paths = rt.dataset_registry.paths_for(user_id, dataset_id, ds["file_ext"])
        try:
            if rt.dataset_registry.is_cancelled(user_id, dataset_id):
                rt.dataset_registry.update_status(
                    user_id, dataset_id, status="cancelled", stage_message="Cancelled by user."
                )
                return

            rt.dataset_registry.update_status(
                user_id,
                dataset_id,
                status="cleaning",
                progress_pct=20,
                stage_message="Parsing uploaded file & normalizing column headers…",
                clear_error=True,
                cancel_requested=False,
            )
            raw_orig, extra_orig = read_uploaded_dataframe(paths["original"])
            raw_df, col_map = clean_column_headers(raw_orig)
            extra_clean: dict[str, pd.DataFrame] = {}
            for tname, edf in extra_orig.items():
                ce, _ = clean_column_headers(edf)
                extra_clean[tname] = ce

            if rt.dataset_registry.is_cancelled(user_id, dataset_id):
                rt.dataset_registry.update_status(
                    user_id, dataset_id, status="cancelled", stage_message="Cancelled by user."
                )
                return

            rt.dataset_registry.update_status(
                user_id,
                dataset_id,
                status="cleaning",
                progress_pct=45,
                stage_message="Running safe automatic data cleaning & anomaly checks…",
            )
            clean_df, cleaning_report = auto_clean_dataframe(raw_df)
            clean_df.to_csv(paths["cleaned_csv"], index=False)
            rt.dataset_registry.save_json(paths["cleaning_json"], cleaning_report)

            if rt.dataset_registry.is_cancelled(user_id, dataset_id):
                rt.dataset_registry.update_status(
                    user_id, dataset_id, status="cancelled", stage_message="Cancelled by user."
                )
                return

            rt.dataset_registry.update_status(
                user_id,
                dataset_id,
                status="analyzing",
                progress_pct=65,
                stage_message="Building isolated DuckDB workspace…",
            )
            table_names = rt.dataset_registry.materialize_duckdb(
                paths["duckdb"], raw_df, clean_df, extra_tables=extra_clean
            )

            if rt.dataset_registry.is_cancelled(user_id, dataset_id):
                rt.dataset_registry.update_status(
                    user_id, dataset_id, status="cancelled", stage_message="Cancelled by user."
                )
                return

            rt.dataset_registry.update_status(
                user_id,
                dataset_id,
                status="analyzing",
                progress_pct=85,
                stage_message="Generating KPIs, trends, correlations, anomalies & insights…",
            )
            analysis = generate_comprehensive_analysis(
                paths["duckdb"], ds["name"], cleaning_report=cleaning_report
            )
            rt.dataset_registry.save_json(paths["analysis_json"], analysis)

            rt.dataset_registry.update_status(
                user_id,
                dataset_id,
                status="ready",
                progress_pct=100,
                stage_message="Analysis ready.",
                raw_rows=int(len(raw_df)),
                clean_rows=int(len(clean_df)),
                raw_cols=int(len(raw_df.columns)),
                clean_cols=int(len(clean_df.columns)),
                tables=table_names,
                column_map=col_map,
                cleaning_version=int(ds.get("cleaning_version", 0)) + 1,
                clear_error=True,
            )
            logger.info(
                "dataset_pipeline_ready",
                extra={
                    "dataset_id": dataset_id,
                    "rows": len(clean_df),
                    "cols": len(clean_df.columns),
                },
            )
        except Exception as exc:
            safe_err = redact_secrets(str(exc))
            logger.exception(
                "dataset_pipeline_failed",
                extra={"dataset_id": dataset_id, "error": safe_err},
            )
            rt.dataset_registry.update_status(
                user_id,
                dataset_id,
                status="failed",
                stage_message="Analysis failed.",
                error_message=safe_err,
            )

    def _start_pipeline_async(rt: AppRuntime, user_id: str, dataset_id: str) -> None:
        t = threading.Thread(
            target=_run_dataset_pipeline,
            args=(rt, user_id, dataset_id),
            daemon=True,
        )
        t.start()

    def _ds_chat_scope(user_id: str, dataset_id: str) -> str:
        """Namespace chat history strictly by both user and dataset so contexts never mix."""
        return f"{user_id}::ds::{dataset_id}"

    def _enforce_user_dataset_quota(rt: AppRuntime, user_id: str, incoming_bytes: int) -> None:
        existing = rt.dataset_registry.list_datasets(user_id)
        max_count = rt.settings.max_datasets_per_user
        if len(existing) >= max_count:
            raise HTTPException(
                status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                detail=(
                    f"Dataset quota reached ({max_count} datasets per user). "
                    "Delete an older dataset before uploading another."
                ),
            )
        max_bytes = rt.settings.max_user_storage_mb * 1024 * 1024
        used_bytes = sum(int(d.get("file_size_bytes") or 0) for d in existing)
        if used_bytes + incoming_bytes > max_bytes:
            raise HTTPException(
                status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                detail=(
                    f"Storage quota exceeded ({rt.settings.max_user_storage_mb} MB per user). "
                    "Delete older datasets to free space."
                ),
            )

    # --- Dynamic Dataset Upload, Cleaning, Auto-Analysis & Isolated Chat ---

    @app.post("/api/v1/datasets/upload", status_code=202)
    async def upload_dataset(
        request: Request,
        file: UploadFile = File(...),  # noqa: B008
        name: str | None = Form(default=None),
        sync: bool = Query(default=False),
        user: AuthenticatedUser = Depends(get_current_user),  # noqa: B008
    ) -> dict[str, Any]:
        rt = get_runtime(request)
        raw_bytes = await file.read(MAX_UPLOAD_BYTES + 1)
        if len(raw_bytes) > MAX_UPLOAD_BYTES:
            raise HTTPException(
                status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                detail=f"File exceeds {MAX_UPLOAD_BYTES // (1024 * 1024)} MB limit.",
            )
        _enforce_user_dataset_quota(rt, user.user_id, len(raw_bytes))
        try:
            ds = rt.dataset_registry.create_dataset(
                user.user_id,
                file.filename or "dataset.csv",
                raw_bytes,
                display_name=name,
            )
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

        if sync:
            _run_dataset_pipeline(rt, user.user_id, ds["dataset_id"])
            ds = rt.dataset_registry.get_dataset(user.user_id, ds["dataset_id"]) or ds
        else:
            _start_pipeline_async(rt, user.user_id, ds["dataset_id"])
        return {"dataset": ds}

    @app.post("/api/v1/datasets/load-sample", status_code=202)
    def load_sample_dataset(
        request: Request,
        sync: bool = Query(default=False),
        user: AuthenticatedUser = Depends(get_current_user),  # noqa: B008
    ) -> dict[str, Any]:
        """Explicitly load a real sample e-commerce dataset into an isolated workspace."""
        rt = get_runtime(request)
        with duckdb.connect(
            str(rt.warehouse_path), read_only=True, config={"enable_external_access": False}
        ) as con:
            df = con.execute(
                """
                SELECT
                    order_id, order_date, order_month, order_status, region,
                    customer_state, item_revenue AS revenue, freight_total AS freight,
                    item_count AS items, payment_total, primary_payment_type AS payment_type,
                    avg_review_score AS review_score, is_late_delivery
                FROM v_order_financials
                ORDER BY order_date
                """
            ).df()
        buf = io.StringIO()
        df.to_csv(buf, index=False)
        csv_bytes = buf.getvalue().encode("utf-8")
        _enforce_user_dataset_quota(rt, user.user_id, len(csv_bytes))
        ds = rt.dataset_registry.create_dataset(
            user.user_id,
            "sample_ecommerce_2018.csv",
            csv_bytes,
            display_name="Sample E-Commerce Sales (2018)",
        )
        if sync:
            _run_dataset_pipeline(rt, user.user_id, ds["dataset_id"])
            ds = rt.dataset_registry.get_dataset(user.user_id, ds["dataset_id"]) or ds
        else:
            _start_pipeline_async(rt, user.user_id, ds["dataset_id"])
        return {"dataset": ds}

    @app.get("/api/v1/datasets")
    def list_user_datasets(
        request: Request,
        user: AuthenticatedUser = Depends(get_current_user),  # noqa: B008
    ) -> dict[str, list[dict[str, Any]]]:
        rt = get_runtime(request)
        return {"datasets": rt.dataset_registry.list_datasets(user.user_id)}

    @app.get("/api/v1/datasets/{dataset_id}")
    def get_user_dataset(
        dataset_id: str,
        request: Request,
        user: AuthenticatedUser = Depends(get_current_user),  # noqa: B008
    ) -> dict[str, Any]:
        rt = get_runtime(request)
        ds = rt.dataset_registry.get_dataset(user.user_id, dataset_id)
        if not ds:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Dataset not found.")
        return {"dataset": ds}

    @app.get("/api/v1/datasets/{dataset_id}/analysis")
    def get_dataset_analysis(
        dataset_id: str,
        request: Request,
        user: AuthenticatedUser = Depends(get_current_user),  # noqa: B008
    ) -> dict[str, Any]:
        rt = get_runtime(request)
        ds = rt.dataset_registry.get_dataset(user.user_id, dataset_id)
        if not ds:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Dataset not found.")
        paths = rt.dataset_registry.paths_for(user.user_id, dataset_id, ds["file_ext"])
        report = rt.dataset_registry.load_json(paths["analysis_json"])
        if not report:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Analysis not ready yet (status: {ds['status']}).",
            )
        return report

    @app.get("/api/v1/datasets/{dataset_id}/preview")
    def preview_dataset(
        dataset_id: str,
        request: Request,
        table: str = Query(default="data", pattern=r"^(data|raw_data|sheet_[a-zA-Z0-9_]+)$"),
        limit: int = Query(default=50, ge=1, le=200),
        user: AuthenticatedUser = Depends(get_current_user),  # noqa: B008
    ) -> dict[str, Any]:
        rt = get_runtime(request)
        ds = rt.dataset_registry.get_dataset(user.user_id, dataset_id)
        if not ds:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Dataset not found.")
        if table not in (ds.get("tables") or ["data", "raw_data"]):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Unauthorized table.")
        paths = rt.dataset_registry.paths_for(user.user_id, dataset_id, ds["file_ext"])
        if not paths["duckdb"].exists():
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Dataset not ready.")
        with get_dataset_lock(paths["duckdb"]):
            conn = duckdb.connect(
                str(paths["duckdb"]), read_only=True, config={"enable_external_access": False}
            )
            try:
                quoted = '"' + table.replace('"', '""') + '"'
                df = conn.execute(f"SELECT * FROM {quoted} LIMIT {int(limit)}").df()  # nosec B608 - validated allowlisted table
                total_tup = conn.execute(f"SELECT COUNT(*) FROM {quoted}").fetchone()  # nosec B608 - validated allowlisted table
                total = int(total_tup[0]) if total_tup else 0
            finally:
                conn.close()
        return {
            "table": table,
            "total_rows": total,
            "columns": [str(c) for c in df.columns],
            "rows": dataframe_to_records(df),
        }

    @app.get("/api/v1/datasets/{dataset_id}/cleaning")
    def get_dataset_cleaning(
        dataset_id: str,
        request: Request,
        user: AuthenticatedUser = Depends(get_current_user),  # noqa: B008
    ) -> dict[str, Any]:
        rt = get_runtime(request)
        ds = rt.dataset_registry.get_dataset(user.user_id, dataset_id)
        if not ds:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Dataset not found.")
        paths = rt.dataset_registry.paths_for(user.user_id, dataset_id, ds["file_ext"])
        report = rt.dataset_registry.load_json(paths["cleaning_json"])
        if not report:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Cleaning report not ready yet (status: {ds['status']}).",
            )
        return report

    @app.post("/api/v1/datasets/{dataset_id}/cleaning/approve")
    def approve_cleaning_actions(
        dataset_id: str,
        payload: CleaningApproveRequest,
        request: Request,
        user: AuthenticatedUser = Depends(get_current_user),  # noqa: B008
    ) -> dict[str, Any]:
        rt = get_runtime(request)
        ds = rt.dataset_registry.get_dataset(user.user_id, dataset_id)
        if not ds:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Dataset not found.")
        paths = rt.dataset_registry.paths_for(user.user_id, dataset_id, ds["file_ext"])
        if not paths["duckdb"].exists():
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Dataset not ready.")
        cleaning_report = rt.dataset_registry.load_json(paths["cleaning_json"]) or {}

        with get_dataset_lock(paths["duckdb"]):
            conn = duckdb.connect(str(paths["duckdb"]), read_only=True)
            try:
                raw_df = conn.execute('SELECT * FROM "raw_data"').df()
                cur_df = conn.execute('SELECT * FROM "data"').df()
                extras: dict[str, pd.DataFrame] = {}
                for tname in ds.get("tables") or []:
                    if tname not in ("data", "raw_data"):
                        quoted = '"' + tname.replace('"', '""') + '"'
                        extras[tname] = conn.execute(f"SELECT * FROM {quoted}").df()  # nosec B608 - allowlisted table
            finally:
                conn.close()

        updated_df, updated_report, applied = apply_approved_actions(
            cur_df, cleaning_report, payload.action_ids
        )
        if not applied:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="No matching pending cleaning actions were applied.",
            )

        updated_df.to_csv(paths["cleaned_csv"], index=False)
        table_names = rt.dataset_registry.materialize_duckdb(
            paths["duckdb"], raw_df, updated_df, extra_tables=extras
        )
        rt.dataset_registry.save_json(paths["cleaning_json"], updated_report)
        analysis = generate_comprehensive_analysis(
            paths["duckdb"], ds["name"], cleaning_report=updated_report
        )
        rt.dataset_registry.save_json(paths["analysis_json"], analysis)
        rt.dataset_registry.update_status(
            user.user_id,
            dataset_id,
            status="ready",
            progress_pct=100,
            stage_message=f"Applied {len(applied)} approved cleaning action(s) and refreshed analysis.",
            clean_rows=int(len(updated_df)),
            clean_cols=int(len(updated_df.columns)),
            tables=table_names,
            cleaning_version=int(ds.get("cleaning_version", 0)) + 1,
        )
        return {
            "applied_action_ids": applied,
            "cleaning": updated_report,
            "analysis": analysis,
            "dataset": rt.dataset_registry.get_dataset(user.user_id, dataset_id),
        }

    @app.post("/api/v1/datasets/{dataset_id}/cancel")
    def cancel_dataset_job(
        dataset_id: str,
        request: Request,
        user: AuthenticatedUser = Depends(get_current_user),  # noqa: B008
    ) -> dict[str, Any]:
        rt = get_runtime(request)
        ds = rt.dataset_registry.get_dataset(user.user_id, dataset_id)
        if not ds:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Dataset not found.")
        rt.dataset_registry.update_status(
            user.user_id,
            dataset_id,
            cancel_requested=True,
            status="cancelled" if ds["status"] != "ready" else "ready",
            stage_message="Cancellation requested."
            if ds["status"] != "ready"
            else ds["stage_message"],
        )
        return {"dataset": rt.dataset_registry.get_dataset(user.user_id, dataset_id)}

    @app.post("/api/v1/datasets/{dataset_id}/retry", status_code=202)
    @app.post("/api/v1/datasets/{dataset_id}/refresh", status_code=202)
    def refresh_or_retry_dataset(
        dataset_id: str,
        request: Request,
        sync: bool = Query(default=False),
        user: AuthenticatedUser = Depends(get_current_user),  # noqa: B008
    ) -> dict[str, Any]:
        rt = get_runtime(request)
        ds = rt.dataset_registry.get_dataset(user.user_id, dataset_id)
        if not ds:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Dataset not found.")
        rt.dataset_registry.update_status(
            user.user_id,
            dataset_id,
            status="uploading",
            progress_pct=10,
            stage_message="Refreshing dataset analysis…",
            cancel_requested=False,
            clear_error=True,
        )
        if sync:
            _run_dataset_pipeline(rt, user.user_id, dataset_id)
        else:
            _start_pipeline_async(rt, user.user_id, dataset_id)
        return {"dataset": rt.dataset_registry.get_dataset(user.user_id, dataset_id)}

    @app.delete("/api/v1/datasets/{dataset_id}")
    def delete_user_dataset(
        dataset_id: str,
        request: Request,
        user: AuthenticatedUser = Depends(get_current_user),  # noqa: B008
    ) -> dict[str, Any]:
        rt = get_runtime(request)
        deleted = rt.dataset_registry.delete_dataset(user.user_id, dataset_id)
        if not deleted:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Dataset not found.")
        rt.conversation_store.delete_all_user_chats(_ds_chat_scope(user.user_id, dataset_id))
        return {"deleted": True, "dataset_id": dataset_id}

    @app.get("/api/v1/datasets/{dataset_id}/download")
    def download_dataset_file(
        dataset_id: str,
        request: Request,
        version: str = Query(default="cleaned", pattern=r"^(cleaned|original)$"),
        user: AuthenticatedUser = Depends(get_current_user),  # noqa: B008
    ) -> FileResponse:
        rt = get_runtime(request)
        ds = rt.dataset_registry.get_dataset(user.user_id, dataset_id)
        if not ds:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Dataset not found.")
        paths = rt.dataset_registry.paths_for(user.user_id, dataset_id, ds["file_ext"])
        if version == "original":
            if not paths["original"].exists():
                raise HTTPException(status_code=404, detail="Original file not found.")
            return FileResponse(
                path=paths["original"],
                filename=f"original_{ds['original_filename']}",
            )
        if not paths["cleaned_csv"].exists():
            raise HTTPException(status_code=409, detail="Cleaned CSV not ready yet.")
        stem = ds["name"].replace(" ", "_")[:40]
        return FileResponse(
            path=paths["cleaned_csv"],
            media_type="text/csv",
            filename=f"{stem}_cleaned.csv",
        )

    @app.post("/api/v1/datasets/{dataset_id}/chat", response_model=ChatTurnResponse)
    def dataset_chat_turn(
        dataset_id: str,
        payload: ChatRequest,
        request: Request,
        user: AuthenticatedUser = Depends(get_current_user),  # noqa: B008
    ) -> ChatTurnResponse:
        rt = get_runtime(request)
        allowed, _, retry_after = rt.chat_limiter.check(f"chat:{user.user_id}")
        if not allowed:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Chat rate limit exceeded. Please wait before sending another query.",
                headers={"Retry-After": str(retry_after)},
            )
        ds = rt.dataset_registry.get_dataset(user.user_id, dataset_id)
        if not ds:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Dataset not found.")
        if ds["status"] != "ready":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Dataset '{ds['name']}' is not ready yet (status: {ds['status']}).",
            )
        paths = rt.dataset_registry.paths_for(user.user_id, dataset_id, ds["file_ext"])
        analysis = rt.dataset_registry.load_json(paths["analysis_json"]) or {}

        scope_key = _ds_chat_scope(user.user_id, dataset_id)
        chat_id = (payload.chat_id or str(uuid.uuid4())).strip()
        existing_msgs = rt.conversation_store.get_messages(scope_key, chat_id)
        history = [
            {"role": str(m["role"]), "content": str(m["content"])} for m in existing_msgs[-6:]
        ]

        rt.conversation_store.append_message(
            scope_key,
            chat_id,
            "user",
            payload.question,
            title_if_new=payload.question,
            language="English",
        )
        response = answer_dataset_question(
            payload.question,
            dataset=ds,
            duckdb_path=paths["duckdb"],
            analysis=analysis,
            history=history,
            settings=rt.settings,
        )
        reply_meta = {
            "intent": response.intent,
            "language": "English",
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
            "dataset_id": dataset_id,
            "dataset_name": ds["name"],
        }
        rt.conversation_store.append_message(
            scope_key,
            chat_id,
            "assistant",
            response.answer,
            metadata=reply_meta,
            language="English",
        )
        return ChatTurnResponse(chat_id=chat_id, response=response)

    @app.get("/api/v1/datasets/{dataset_id}/chats")
    def list_dataset_chats(
        dataset_id: str,
        request: Request,
        user: AuthenticatedUser = Depends(get_current_user),  # noqa: B008
    ) -> dict[str, list[dict[str, Any]]]:
        rt = get_runtime(request)
        if not rt.dataset_registry.get_dataset(user.user_id, dataset_id):
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Dataset not found.")
        return {"chats": rt.conversation_store.list_chats(_ds_chat_scope(user.user_id, dataset_id))}

    @app.get("/api/v1/datasets/{dataset_id}/chats/{chat_id}")
    def get_dataset_chat(
        dataset_id: str,
        chat_id: str,
        request: Request,
        user: AuthenticatedUser = Depends(get_current_user),  # noqa: B008
    ) -> dict[str, Any]:
        rt = get_runtime(request)
        if not rt.dataset_registry.get_dataset(user.user_id, dataset_id):
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Dataset not found.")
        scope_key = _ds_chat_scope(user.user_id, dataset_id)
        meta = rt.conversation_store.get_chat(scope_key, chat_id)
        if not meta:
            raise HTTPException(status_code=404, detail="Conversation not found.")
        return {"chat": meta, "messages": rt.conversation_store.get_messages(scope_key, chat_id)}

    @app.get("/api/v1/datasets/{dataset_id}/chats/{chat_id}/export")
    def export_dataset_chat(
        dataset_id: str,
        chat_id: str,
        request: Request,
        fmt: str = Query(default="md", alias="format", pattern=r"^(md|json)$"),
        user: AuthenticatedUser = Depends(get_current_user),  # noqa: B008
    ) -> Response:
        rt = get_runtime(request)
        ds = rt.dataset_registry.get_dataset(user.user_id, dataset_id)
        if not ds:
            raise HTTPException(status_code=404, detail="Dataset not found.")
        scope_key = _ds_chat_scope(user.user_id, dataset_id)
        meta = rt.conversation_store.get_chat(scope_key, chat_id)
        if not meta:
            raise HTTPException(status_code=404, detail="Conversation not found.")
        messages = rt.conversation_store.get_messages(scope_key, chat_id)
        if fmt == "json":
            raw = build_json_audit_bytes(meta, messages)
            return Response(
                content=raw,
                media_type="application/json",
                headers={
                    "Content-Disposition": f'attachment; filename="qryvix_{dataset_id}_{chat_id[:8]}.json"'
                },
            )
        paths = rt.dataset_registry.paths_for(user.user_id, dataset_id, ds["file_ext"])
        analysis = rt.dataset_registry.load_json(paths["analysis_json"]) or {}
        kpi_snap = {k["label"]: k["value"] for k in analysis.get("kpis", [])}
        md_text = build_markdown_report(
            f"{ds['name']} — {meta['title']}",
            messages,
            kpi_snapshot=kpi_snap,
        )
        return PlainTextResponse(
            content=md_text,
            media_type="text/markdown; charset=utf-8",
            headers={
                "Content-Disposition": f'attachment; filename="qryvix_{dataset_id}_{chat_id[:8]}.md"'
            },
        )

    # --- Conversational BI Agent & User-Isolated Chat History (Legacy endpoint kept) ---

    @app.post("/api/v1/chat", response_model=ChatTurnResponse)
    def chat_turn(
        payload: ChatRequest,
        request: Request,
        user: AuthenticatedUser = Depends(get_current_user),  # noqa: B008
    ) -> ChatTurnResponse:
        rt = get_runtime(request)
        allowed, _, retry_after = rt.chat_limiter.check(f"chat:{user.user_id}")
        if not allowed:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Chat rate limit exceeded. Please wait before sending another query.",
                headers={"Retry-After": str(retry_after)},
            )

        chat_id = (payload.chat_id or str(uuid.uuid4())).strip()
        rt.conversation_store.append_message(
            user.user_id,
            chat_id,
            "user",
            payload.question,
            title_if_new=payload.question,
            language="English",
        )

        tid = scoped_thread_id(user.user_id, chat_id)
        response = rt.agent.ask(
            payload.question,
            thread_id=tid,
            language=None,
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
        rt.conversation_store.append_message(
            user.user_id,
            chat_id,
            "assistant",
            response.answer,
            metadata=reply_meta,
            language=response.language,
        )
        return ChatTurnResponse(chat_id=chat_id, response=response)

    @app.get("/api/v1/chats")
    def list_user_chats(
        request: Request,
        user: AuthenticatedUser = Depends(get_current_user),  # noqa: B008
    ) -> dict[str, list[dict[str, Any]]]:
        rt = get_runtime(request)
        return {"chats": rt.conversation_store.list_chats(user.user_id)}

    @app.get("/api/v1/chats/{chat_id}")
    def get_user_chat(
        chat_id: str,
        request: Request,
        user: AuthenticatedUser = Depends(get_current_user),  # noqa: B008
    ) -> dict[str, Any]:
        rt = get_runtime(request)
        chat_meta = rt.conversation_store.get_chat(user.user_id, chat_id)
        if not chat_meta:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Conversation not found.",
            )
        messages = rt.conversation_store.get_messages(user.user_id, chat_id)
        return {"chat": chat_meta, "messages": messages}

    @app.delete("/api/v1/chats/{chat_id}")
    def delete_user_chat(
        chat_id: str,
        request: Request,
        user: AuthenticatedUser = Depends(get_current_user),  # noqa: B008
    ) -> dict[str, Any]:
        rt = get_runtime(request)
        deleted = rt.conversation_store.delete_chat(user.user_id, chat_id)
        if not deleted:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Conversation not found.",
            )
        return {"deleted": True, "chat_id": chat_id}

    @app.delete("/api/v1/chats")
    def purge_user_chats(
        request: Request,
        user: AuthenticatedUser = Depends(get_current_user),  # noqa: B008
    ) -> dict[str, int]:
        rt = get_runtime(request)
        count = rt.conversation_store.delete_all_user_chats(user.user_id)
        return {"deleted_count": count}

    @app.get("/api/v1/chats/{chat_id}/export")
    def export_user_chat(
        chat_id: str,
        request: Request,
        fmt: str = Query(default="md", alias="format", pattern=r"^(md|json)$"),
        user: AuthenticatedUser = Depends(get_current_user),  # noqa: B008
    ) -> Response:
        rt = get_runtime(request)
        chat_meta = rt.conversation_store.get_chat(user.user_id, chat_id)
        if not chat_meta:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Conversation not found.",
            )
        messages = rt.conversation_store.get_messages(user.user_id, chat_id)
        if fmt == "json":
            raw = build_json_audit_bytes(chat_meta, messages)
            return Response(
                content=raw,
                media_type="application/json",
                headers={
                    "Content-Disposition": f'attachment; filename="qryvix_audit_{chat_id[:8]}.json"'
                },
            )
        kpis_data = get_executive_kpis(rt.warehouse_path)
        kpi_snapshot = {
            "Delivered Revenue": f"R$ {float(kpis_data.get('total_revenue') or 0):,.2f}",
            "Delivered Orders": f"{int(kpis_data.get('delivered_orders') or 0):,}",
            "Average Order Value": f"R$ {float(kpis_data.get('aov') or 0):,.2f}",
            "Target Attainment (Jan-Aug)": f"{float(kpis_data.get('overall_attainment_pct') or 0):.2f}%",
        }
        dq = [
            i.model_dump()
            for i in get_data_quality_issues(rt.warehouse_path)
            if i.severity != "info"
        ]
        md_text = build_markdown_report(
            str(chat_meta["title"]),
            messages,
            kpi_snapshot=kpi_snapshot,
            dq_summary=dq,
        )
        return PlainTextResponse(
            content=md_text,
            media_type="text/markdown; charset=utf-8",
            headers={
                "Content-Disposition": f'attachment; filename="qryvix_report_{chat_id[:8]}.md"'
            },
        )

    return app


def get_app() -> FastAPI:
    """ASGI factory entrypoint for uvicorn (`uvicorn qryvix.api:get_app --factory`)."""
    return create_app()
