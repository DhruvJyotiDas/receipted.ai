"""Structured, redacted JSON logging with correlation (request) ids."""

from __future__ import annotations

import contextvars
import json
import logging
import re
import sys
from datetime import UTC, datetime
from typing import Any

request_id: contextvars.ContextVar[str | None] = contextvars.ContextVar("request_id", default=None)

_REDACT_KEYS = {"password", "token", "secret", "authorization", "cookie", "api_key", "key", "text", "transcript", "email"}
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")
_CARD = re.compile(r"\b(?:\d[ -]?){13,19}\b")
_logger = logging.getLogger("troi")


def redact(value: Any, key: str = "") -> Any:
    if key.lower() in _REDACT_KEYS:
        return "[redacted]"
    if isinstance(value, dict):
        return {k: redact(v, str(k)) for k, v in value.items()}
    if isinstance(value, list):
        return [redact(v) for v in value]
    if isinstance(value, str):
        return _CARD.sub("[redacted-number]", _EMAIL.sub("[redacted-email]", value))
    return value


def configure_logging(level: int = logging.INFO) -> None:
    if _logger.handlers:
        return
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(logging.Formatter("%(message)s"))
    _logger.addHandler(handler)
    _logger.setLevel(level)
    _logger.propagate = False


def log(event: str, level: int = logging.INFO, **fields: Any) -> None:
    record = {"ts": datetime.now(UTC).isoformat(), "event": event, "request_id": request_id.get(), **redact(fields)}
    _logger.log(level, json.dumps(record, default=str))
