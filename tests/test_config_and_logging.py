"""Tests for OS-agnostic config, secret redaction, and structured logging."""

from __future__ import annotations

import json
import logging
from pathlib import Path

import pytest

from qryvix.config import PROJECT_ROOT, Settings, redact_secrets, resolve_project_path
from qryvix.logging_utils import JsonLogFormatter, SecretRedactingFilter


def test_resolve_project_path_relative_and_absolute(tmp_path: Path) -> None:
    rel = resolve_project_path("data/warehouse.duckdb", base_dir=tmp_path)
    assert rel == (tmp_path / "data" / "warehouse.duckdb").resolve()

    abs_target = (tmp_path / "custom.duckdb").resolve()
    assert resolve_project_path(abs_target, base_dir=PROJECT_ROOT) == abs_target


def test_masked_groq_key_never_exposes_secret() -> None:
    secret = "gsk_superSecretValue1234567890abcd"
    cfg = Settings(GROQ_API_KEY=secret, QRYVIX_LLM_MODE="auto")
    assert cfg.has_groq_key is True
    masked = cfg.masked_groq_key()
    assert "superSecretValue" not in masked
    assert masked.startswith("gsk_")
    assert masked.endswith("abcd")


def test_groq_mode_without_key_raises_clean_error() -> None:
    cfg = Settings(GROQ_API_KEY="", QRYVIX_LLM_MODE="groq")
    with pytest.raises(ValueError, match="GROQ_API_KEY"):
        cfg.active_llm_backend()


def test_auto_mode_falls_back_to_offline_without_key() -> None:
    cfg = Settings(GROQ_API_KEY="", QRYVIX_LLM_MODE="auto")
    assert cfg.active_llm_backend() == "offline"


def test_redact_secrets_scrubs_groq_and_generic_tokens() -> None:
    raw = "Error calling API with gsk_abcdefghijklmnopqrstuvwxyz1234 and api_key=mysecretvalue123"
    scrubbed = redact_secrets(raw)
    assert "abcdefghijklmnopqrstuvwxyz1234" not in scrubbed
    assert "mysecretvalue123" not in scrubbed
    assert "[REDACTED" in scrubbed


def test_json_log_formatter_and_filter_scrub_secrets() -> None:
    record = logging.LogRecord(
        name="qryvix.test",
        level=logging.INFO,
        pathname=__file__,
        lineno=10,
        msg="Token leaked: %s",
        args=("gsk_9876543210abcdefghijklmno",),
        exc_info=None,
    )
    filt = SecretRedactingFilter()
    assert filt.filter(record) is True
    formatted = JsonLogFormatter().format(record)
    parsed = json.loads(formatted)
    assert "9876543210abcdefghijklmno" not in parsed["message"]
    assert parsed["level"] == "INFO"
