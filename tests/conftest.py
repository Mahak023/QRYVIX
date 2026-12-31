"""Shared pytest fixtures for QRYVIX BI Agent tests."""

from __future__ import annotations

from pathlib import Path

import pytest

from qryvix.agent import QRYVIXAgent
from qryvix.config import Settings
from qryvix.etl import build_warehouse
from qryvix.llm import OfflineSemanticLLM
from qryvix.storage import ConversationStore


@pytest.fixture(scope="session")
def test_settings(tmp_path_factory: pytest.TempPathFactory) -> Settings:
    """Create isolated Settings pointing at real source data and temp output warehouse."""
    tmp_dir = tmp_path_factory.mktemp("qryvix_warehouse")
    return Settings(
        GROQ_API_KEY="",
        QRYVIX_LLM_MODE="offline",
        QRYVIX_WAREHOUSE_PATH=tmp_dir / "warehouse.duckdb",
        QRYVIX_STATE_DIR=tmp_dir / "runtime",
        QRYVIX_MAX_ROWS=500,
        QRYVIX_DEFAULT_LIMIT=100,
        QRYVIX_QUERY_TIMEOUT_SECONDS=3.0,
        QRYVIX_MAX_SQL_RETRIES=3,
    )


@pytest.fixture(scope="session")
def warehouse_path(test_settings: Settings) -> Path:
    """Build a fresh temporary DuckDB warehouse once per pytest session."""
    build_warehouse(test_settings)
    return test_settings.warehouse_path


@pytest.fixture
def conversation_store(tmp_path: Path) -> ConversationStore:
    """Provide an isolated SQLite conversation store per test."""
    return ConversationStore(tmp_path / "conversations.db")


@pytest.fixture
def offline_agent(test_settings: Settings, warehouse_path: Path) -> QRYVIXAgent:
    """Provide a LangGraph agent using deterministic offline backend (no API key needed)."""
    return QRYVIXAgent(
        settings=test_settings,
        db_path=warehouse_path,
        llm_backend=OfflineSemanticLLM(),
        use_sqlite_checkpointer=False,
    )
