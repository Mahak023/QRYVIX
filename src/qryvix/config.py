"""Centralized, OS-agnostic configuration and secret handling for QRYVIX."""

from __future__ import annotations

import os
import secrets
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Resolve repository root reliably on Windows, Linux, and macOS regardless of CWD.
PROJECT_ROOT: Path = Path(__file__).resolve().parents[2]
_EPHEMERAL_JWT_SECRET: str = secrets.token_urlsafe(48)


def resolve_project_path(raw_path: str | Path, base_dir: Path = PROJECT_ROOT) -> Path:
    """Resolve a path relative to *base_dir* unless it is already absolute."""
    path = Path(raw_path)
    if path.is_absolute():
        return path.resolve()
    return (base_dir / path).resolve()


class Settings(BaseSettings):
    """Typed application settings loaded from environment variables / .env."""

    model_config = SettingsConfigDict(
        env_file=str(PROJECT_ROOT / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # Secrets & LLM configuration
    groq_api_key: SecretStr | None = Field(default=None, alias="GROQ_API_KEY")
    llm_model: str = Field(default="openai/gpt-oss-120b", alias="QRYVIX_LLM_MODEL")
    llm_mode: Literal["auto", "groq", "offline"] = Field(default="auto", alias="QRYVIX_LLM_MODE")
    llm_temperature: float = Field(default=0.0, ge=0.0, le=1.0)
    llm_timeout_seconds: float = Field(default=30.0, gt=0.0, le=120.0)

    # Data & runtime paths (cross-platform Path resolution)
    data_dir: Path = Field(default=Path("data"), alias="QRYVIX_DATA_DIR")
    warehouse_path: Path = Field(
        default=Path("data/warehouse.duckdb"), alias="QRYVIX_WAREHOUSE_PATH"
    )
    state_dir: Path = Field(default=Path("data/runtime"), alias="QRYVIX_STATE_DIR")

    # SQL security & execution limits
    max_rows: int = Field(default=500, ge=1, le=5000, alias="QRYVIX_MAX_ROWS")
    default_limit: int = Field(default=100, ge=1, le=500, alias="QRYVIX_DEFAULT_LIMIT")
    query_timeout_seconds: float = Field(
        default=5.0, gt=0.1, le=60.0, alias="QRYVIX_QUERY_TIMEOUT_SECONDS"
    )
    max_sql_retries: int = Field(default=3, ge=1, le=5, alias="QRYVIX_MAX_SQL_RETRIES")

    # Logging
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = Field(
        default="INFO", alias="QRYVIX_LOG_LEVEL"
    )
    log_format: Literal["json", "text"] = Field(default="json", alias="QRYVIX_LOG_FORMAT")

    # API, Auth, CORS & Rate Limiting
    environment: Literal["development", "test", "production"] = Field(
        default="development", alias="QRYVIX_ENV"
    )
    jwt_secret: SecretStr | None = Field(default=None, alias="QRYVIX_JWT_SECRET")
    jwt_expire_minutes: int = Field(default=720, ge=5, le=10080, alias="QRYVIX_JWT_EXPIRE_MINUTES")
    cors_origins: str = Field(
        default="http://localhost:3000,http://127.0.0.1:3000",
        alias="QRYVIX_CORS_ORIGINS",
    )
    rate_limit_chat_per_min: int = Field(
        default=30, ge=1, le=600, alias="QRYVIX_RATE_LIMIT_CHAT_PER_MIN"
    )
    rate_limit_api_per_min: int = Field(
        default=120, ge=10, le=3000, alias="QRYVIX_RATE_LIMIT_API_PER_MIN"
    )
    max_datasets_per_user: int = Field(
        default=20, ge=1, le=500, alias="QRYVIX_MAX_DATASETS_PER_USER"
    )
    max_user_storage_mb: int = Field(
        default=200, ge=10, le=10240, alias="QRYVIX_MAX_USER_STORAGE_MB"
    )
    auth_db_path: Path = Field(default=Path("data/runtime/auth.db"), alias="QRYVIX_AUTH_DB_PATH")

    @field_validator("data_dir", "warehouse_path", "state_dir", "auth_db_path", mode="after")
    @classmethod
    def _resolve_paths(cls, value: Path) -> Path:
        return resolve_project_path(value)

    @property
    def parsed_cors_origins(self) -> list[str]:
        """Parse comma-separated CORS origins cleanly (reject wildcard in production)."""
        origins = [o.strip().rstrip("/") for o in self.cors_origins.split(",") if o.strip()]
        if self.environment == "production":
            origins = [o for o in origins if o != "*"]
        return origins

    def resolve_jwt_secret(self) -> str:
        """Return configured JWT secret or generate a transient process-local secret."""
        if self.jwt_secret is not None:
            raw = self.jwt_secret.get_secret_value().strip()
            if len(raw) >= 16:
                return raw
        if self.environment == "production":
            raise ValueError(
                "QRYVIX_JWT_SECRET (>= 16 chars) must be set when QRYVIX_ENV=production."
            )
        return _EPHEMERAL_JWT_SECRET

    @property
    def sales_db_path(self) -> Path:
        return (self.data_dir / "sql_database" / "sales.db").resolve()

    @property
    def targets_excel_path(self) -> Path:
        return (self.data_dir / "excel" / "targets_2018.xlsx").resolve()

    @property
    def promos_csv_path(self) -> Path:
        return (self.data_dir / "google_sheets" / "promo_calendar.csv").resolve()

    @property
    def reviews_csv_path(self) -> Path:
        return (self.data_dir / "csv" / "order_reviews.csv").resolve()

    @property
    def conversation_db_path(self) -> Path:
        return (self.state_dir / "conversations.db").resolve()

    @property
    def checkpoint_db_path(self) -> Path:
        return (self.state_dir / "agent_memory.db").resolve()

    @property
    def data_notes_path(self) -> Path:
        return (PROJECT_ROOT / "docs" / "data_notes.md").resolve()

    @property
    def logo_path(self) -> Path:
        return (PROJECT_ROOT / "assets" / "qryvix-logo-dark.png").resolve()

    @property
    def has_groq_key(self) -> bool:
        if self.groq_api_key is None:
            return False
        raw = self.groq_api_key.get_secret_value().strip()
        return bool(raw)

    def masked_groq_key(self) -> str:
        """Return a safe, redacted representation of the Groq API key."""
        if not self.has_groq_key or self.groq_api_key is None:
            return "<not set>"
        raw = self.groq_api_key.get_secret_value().strip()
        if len(raw) <= 8:
            return "***"
        return f"{raw[:4]}...{raw[-4:]}"

    def active_llm_backend(self) -> Literal["groq", "offline"]:
        """Determine whether to use live Groq API or deterministic offline engine."""
        if self.llm_mode == "offline":
            return "offline"
        if self.llm_mode == "groq":
            if not self.has_groq_key:
                raise ValueError(
                    "QRYVIX_LLM_MODE=groq requires GROQ_API_KEY to be set in the environment."
                )
            return "groq"
        return "groq" if self.has_groq_key else "offline"

    def ensure_directories(self) -> None:
        """Ensure runtime and warehouse parent directories exist."""
        self.warehouse_path.parent.mkdir(parents=True, exist_ok=True)
        self.state_dir.mkdir(parents=True, exist_ok=True)


def redact_secrets(text: str, extra_secrets: tuple[str, ...] = ()) -> str:
    """Scrub likely API keys or sensitive tokens from log or error messages."""
    redacted = text
    candidates = list(extra_secrets)
    env_key = os.getenv("GROQ_API_KEY", "").strip()
    if len(env_key) >= 6:
        candidates.append(env_key)

    for secret in candidates:
        if secret and secret in redacted:
            redacted = redacted.replace(secret, "[REDACTED]")

    # Redact Groq-style prefixes (gsk_...) defensively even if not in env.
    import re

    redacted = re.sub(r"\bgsk_[A-Za-z0-9_\-]{10,}\b", "[REDACTED_GROQ_KEY]", redacted)
    redacted = re.sub(r"\bsk-[A-Za-z0-9_\-]{16,}\b", "[REDACTED_API_KEY]", redacted)
    redacted = re.sub(
        r"(?i)(api[_-]?key|authorization|bearer|token)\s*[:=]\s*['\"]?[^\s'\";,]{8,}",
        r"\1=[REDACTED]",
        redacted,
    )
    return redacted


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached application settings."""
    return Settings()
