"""Structured application logging.

Important: AI API keys and full dataset contents are NEVER logged.
"""

from __future__ import annotations

import logging
import sys
from logging.handlers import RotatingFileHandler

from backend.config import settings

_REDACTED = "<redacted>"

SENSITIVE_HEADERS = {"x-groq-api-key", "authorization", "api-key"}


def _redact_headers(headers: dict) -> dict:
    """Return a copy of headers with sensitive values redacted."""
    redacted = dict(headers)
    for key in redacted:
        if key.lower() in SENSITIVE_HEADERS:
            redacted[key] = _REDACTED
    return redacted


class RedactFilter(logging.Filter):
    """Logging filter that redacts any mention of plausible API keys."""

    def filter(self, record: logging.LogRecord) -> bool:
        message = record.getMessage()
        if any(name in message.lower() for name in ("groq_api_key", "x-groq-api-key")):
            record.msg = _REDACTED
            record.args = None
        return True


def setup_logging(level: str | None = None) -> logging.Logger:
    """Configure root-level application logging with a rotating file handler."""
    log_level = (level or settings.log_level).upper()
    root = logging.getLogger()
    root.setLevel(getattr(logging, log_level, logging.INFO))

    formatter = logging.Formatter(
        "%(asctime)s | %(levelname)-7s | %(name)s | %(message)s",
        datefmt="%Y-%m-%dT%H:%M:%S%z",
    )

    # Always ensure handlers are not duplicated on reload.
    for handler in list(root.handlers):
        root.removeHandler(handler)
        handler.close()

    console = logging.StreamHandler(sys.stdout)
    console.setFormatter(formatter)
    console.addFilter(RedactFilter())
    root.addHandler(console)

    if settings.log_file:
        file_handler = RotatingFileHandler(
            settings.log_file, maxBytes=5_000_000, backupCount=3, encoding="utf-8"
        )
        file_handler.setFormatter(formatter)
        file_handler.addFilter(RedactFilter())
        root.addHandler(file_handler)

    return logging.getLogger("ai_csv_analyzer")


def get_logger(name: str) -> logging.Logger:
    """Return a namespaced logger."""
    return logging.getLogger(f"ai_csv_analyzer.{name}")
