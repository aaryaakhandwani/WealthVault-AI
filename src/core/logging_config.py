"""Safe structured logging configuration (`text` or single-line `json`) for WealthVault-AI.

Uses only stdlib logging with an explicit allowlist of non-PII correlation attributes so
financial payloads, headers, tokens, and secrets are never serialized into log records.
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from typing import Any, Literal

_MANAGED_HANDLER_ATTR = "_wealthvault_managed"

_ALLOWED_EXTRA_FIELDS: tuple[str, ...] = (
    "method",
    "path",
    "status_code",
    "duration_ms",
    "request_id",
    "tenant_id",
    "audit_id",
    "engine",
    "operation",
    "error_type",
)


class JsonLogFormatter(logging.Formatter):
    """Single-line JSON formatter emitting timestamp, level, logger, message, and safe metadata."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp_utc": datetime.fromtimestamp(record.created, tz=timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        for key in _ALLOWED_EXTRA_FIELDS:
            val = getattr(record, key, None)
            if val is not None:
                payload[key] = val
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, separators=(",", ":"), ensure_ascii=True, default=str)


def configure_logging(
    *,
    log_format: Literal["text", "json"] = "text",
    log_level: str = "INFO",
) -> logging.Logger:
    """Idempotently configure level and optional JSON formatter on the `wealthvault` logger."""
    pkg_logger = logging.getLogger("wealthvault")
    resolved_level = getattr(logging, log_level.strip().upper(), logging.INFO)
    pkg_logger.setLevel(resolved_level)
    pkg_logger.disabled = False

    # Re-enable any `wealthvault.*` child loggers in case an external tool (e.g., Alembic fileConfig) disabled them.
    for name, existing_logger in list(logging.Logger.manager.loggerDict.items()):
        if (name == "wealthvault" or name.startswith("wealthvault.")) and isinstance(
            existing_logger, logging.Logger
        ):
            existing_logger.disabled = False

    for existing in list(pkg_logger.handlers):
        if getattr(existing, _MANAGED_HANDLER_ATTR, False):
            pkg_logger.removeHandler(existing)
            existing.close()

    if log_format == "json":
        handler = logging.StreamHandler()
        handler.setFormatter(JsonLogFormatter())
        setattr(handler, _MANAGED_HANDLER_ATTR, True)
        pkg_logger.addHandler(handler)

    return pkg_logger


__all__ = ["JsonLogFormatter", "configure_logging"]
