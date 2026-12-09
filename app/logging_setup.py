"""Structured JSON logging with secret and PII redaction.

Logs are emitted as one JSON object per line so they can be shipped to any log
aggregator without a parsing rule.  A :class:`RedactingFilter` scrubs API keys,
bearer tokens and Indian mobile numbers from *every* record, including records
produced by third-party libraries, so a stray ``print``-style log can never leak
a credential or a farmer's phone number.
"""

from __future__ import annotations

import json
import logging
import re
import sys
from typing import Any

_REDACTIONS: tuple[tuple[re.Pattern[str], str], ...] = (
    # key=value style secrets in query strings or f-strings
    (re.compile(r"(?i)\b(api[_-]?key|token|secret|password|authorization)\b\s*[=:]\s*\S+"), r"\1=[REDACTED]"),
    # Google API keys
    (re.compile(r"\bAIza[0-9A-Za-z\-_]{10,}"), "[REDACTED_API_KEY]"),
    # Bearer tokens
    (re.compile(r"(?i)\bBearer\s+[A-Za-z0-9\-._~+/]+=*"), "Bearer [REDACTED]"),
    # Indian mobile numbers -> keep last 4 digits only
    (re.compile(r"\b(?:\+91[\-\s]?)?([6-9]\d{5})(\d{4})\b"), r"******\2"),
)


def redact(text: str) -> str:
    """Return ``text`` with secrets and personal identifiers masked."""
    for pattern, replacement in _REDACTIONS:
        text = pattern.sub(replacement, text)
    return text


class RedactingFilter(logging.Filter):
    """Applies :func:`redact` to the rendered message and structured payload."""

    def filter(self, record: logging.LogRecord) -> bool:  # noqa: A003 - logging API
        try:
            record.msg = redact(str(record.msg))
        except Exception:  # pragma: no cover - never break logging
            record.msg = "[unrenderable log message]"
        event = getattr(record, "event", None)
        if isinstance(event, dict):
            record.event = {k: _redact_value(v) for k, v in event.items()}
        return True


def _redact_value(value: Any) -> Any:
    if isinstance(value, str):
        return redact(value)
    if isinstance(value, dict):
        return {k: _redact_value(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_redact_value(v) for v in value]
    return value


class JsonFormatter(logging.Formatter):
    """Render a log record as a single JSON line."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "ts": self.formatTime(record, "%Y-%m-%dT%H:%M:%S%z"),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        event = getattr(record, "event", None)
        if isinstance(event, dict):
            payload.update(event)
        if record.exc_info:
            payload["exception"] = redact(self.formatException(record.exc_info))
        return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))


def configure_logging(level: str = "INFO") -> None:
    """Install the JSON formatter and redaction filter on the root logger."""
    handler = logging.StreamHandler(stream=sys.stdout)
    handler.setFormatter(JsonFormatter())
    handler.addFilter(RedactingFilter())

    root = logging.getLogger()
    for existing in list(root.handlers):
        root.removeHandler(existing)
    root.addHandler(handler)
    root.setLevel(getattr(logging, level.upper(), logging.INFO))

    # Uvicorn ships its own handlers; route them through ours instead.
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        lg = logging.getLogger(name)
        lg.handlers.clear()
        lg.propagate = True

    # The HTTP client logs a line per outbound request, including full URLs.
    # Our own middleware already records what matters, without query strings.
    for name in ("httpx", "httpcore"):
        logging.getLogger(name).setLevel(logging.WARNING)


def get_logger(name: str) -> logging.Logger:
    return logging.getLogger(name)
