"""Structured logging utilities with secret scrubbing."""

from __future__ import annotations

import json
import logging
import sys
from datetime import UTC, datetime
from typing import Any

from qryvix.config import redact_secrets

_RESERVED_RECORD_ATTRS = frozenset(
    {
        "args",
        "asctime",
        "created",
        "exc_info",
        "exc_text",
        "filename",
        "funcName",
        "levelname",
        "levelno",
        "lineno",
        "module",
        "msecs",
        "message",
        "msg",
        "name",
        "pathname",
        "process",
        "processName",
        "relativeCreated",
        "stack_info",
        "thread",
        "threadName",
        "taskName",
    }
)


class SecretRedactingFilter(logging.Filter):
    """Logging filter that scrubs secrets from formatted log messages and extras."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            rendered = record.getMessage()
            scrubbed = redact_secrets(rendered)
            if scrubbed != rendered:
                record.msg = scrubbed
                record.args = ()
        except Exception:
            record.msg = redact_secrets(str(record.msg))
            record.args = ()
        return True


class JsonLogFormatter(logging.Formatter):
    """Emit structured single-line JSON log records."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "ts": datetime.fromtimestamp(record.created, tz=UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": redact_secrets(record.getMessage()),
        }
        for key, value in record.__dict__.items():
            if key not in _RESERVED_RECORD_ATTRS and not key.startswith("_"):
                try:
                    json.dumps(value)
                    payload[key] = redact_secrets(value) if isinstance(value, str) else value
                except TypeError:
                    payload[key] = redact_secrets(str(value))

        if record.exc_info:
            payload["exception"] = redact_secrets(self.formatException(record.exc_info))
        return json.dumps(payload, ensure_ascii=False)


class TextLogFormatter(logging.Formatter):
    """Human-readable console formatter with secret redaction."""

    def format(self, record: logging.LogRecord) -> str:
        base = super().format(record)
        return redact_secrets(base)


def configure_logging(level: str = "INFO", log_format: str = "json") -> logging.Logger:
    """Configure root QRYVIX logger idempotently."""
    logger = logging.getLogger("qryvix")
    logger.setLevel(getattr(logging, level.upper(), logging.INFO))
    logger.propagate = False

    if logger.handlers:
        return logger

    handler = logging.StreamHandler(sys.stdout)
    handler.setLevel(getattr(logging, level.upper(), logging.INFO))
    handler.addFilter(SecretRedactingFilter())

    if log_format == "json":
        handler.setFormatter(JsonLogFormatter())
    else:
        handler.setFormatter(
            TextLogFormatter("%(asctime)s | %(levelname)s | %(name)s | %(message)s")
        )

    logger.addHandler(handler)
    return logger


def get_logger(name: str) -> logging.Logger:
    """Get a namespaced QRYVIX logger."""
    return logging.getLogger(f"qryvix.{name}")
