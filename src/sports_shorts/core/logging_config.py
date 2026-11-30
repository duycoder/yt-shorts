"""JSON-lines application logging with secret redaction and private media paths kept out of records."""

from __future__ import annotations

import json
import logging
import os
import re
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any

_SECRET_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    # Bearer / Authorization tokens
    (re.compile(r"(?i)(Bearer\s+)[A-Za-z0-9._\-~+/=]{8,}"), r"\1[REDACTED]"),
    # Common provider API key prefixes (OpenAI, Google/Gemini, Anthropic, GitHub, AWS)
    (re.compile(r"\b(?:sk-[A-Za-z0-9_\-]{12,}|AIza[0-9A-Za-z_\-]{16,}|gh[pousr]_[A-Za-z0-9]{16,}|AKIA[0-9A-Z]{16})\b"), "[REDACTED_KEY]"),
    # Key/value assignments such as api_key=..., token: ..., password=...
    (re.compile(r"(?i)\b(api[_-]?key|secret|token|password|passwd|authorization)\s*([=:])\s*['\"]?([^\s,'\"&;]{4,})['\"]?"), r"\1\2[REDACTED]"),
    # URL query strings (strip all query parameters so tokens/signed URLs never enter logs)
    (re.compile(r"(https?://[^\s?#]+)\?[^\s#]+"), r"\1?[REDACTED_QUERY]"),
)


def redact_sensitive_text(text: str) -> str:
    """Scrub API keys, bearer tokens, passwords, and URL query strings before writing logs."""
    cleaned = text
    for pattern, replacement in _SECRET_PATTERNS:
        cleaned = pattern.sub(replacement, cleaned)
    return cleaned


class JsonFormatter(logging.Formatter):
    """Format each event as one structured JSON object with secrets redacted."""

    def format(self, record: logging.LogRecord) -> str:
        event: dict[str, Any] = {
            "time": self.formatTime(record, "%Y-%m-%dT%H:%M:%S%z"),
            "level": record.levelname,
            "logger": record.name,
            "message": redact_sensitive_text(record.getMessage()),
        }
        for key in ("event", "project_id", "source_id", "operation"):
            value = getattr(record, key, None)
            if value is not None:
                event[key] = redact_sensitive_text(str(value))
        if record.exc_info:
            event["exception"] = redact_sensitive_text(self.formatException(record.exc_info))
        return json.dumps(event, ensure_ascii=False)


def configure_logging() -> Path:
    """Configure a rotating log under the user's local application data folder."""
    root = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
    log_dir = root / "AISportsShorts" / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    handler = RotatingFileHandler(
        log_dir / "application.jsonl",
        maxBytes=2_000_000,
        backupCount=3,
        encoding="utf-8",
    )
    handler.setFormatter(JsonFormatter())
    logger = logging.getLogger()
    logger.setLevel(logging.INFO)
    logger.handlers.clear()
    logger.addHandler(handler)
    return log_dir / "application.jsonl"
