"""
Structured logging setup.

Logs are emitted as single-line JSON rather than free-text, because a
production service's logs are read by log aggregators (Datadog,
CloudWatch, ELK) far more often than by a human staring at a
terminal. A `request_id` contextvar is threaded through every log
line emitted during a request's lifecycle (set by
RequestLoggingMiddleware), so every log line belonging to one request
can be correlated even under concurrent traffic.
"""

import json
import logging
import sys
from contextvars import ContextVar
from datetime import datetime, timezone
from typing import Any

from app.core.config import settings

request_id_ctx_var: ContextVar[str | None] = ContextVar("request_id", default=None)


class JSONFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        log_entry: dict[str, Any] = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }

        request_id = request_id_ctx_var.get()
        if request_id is not None:
            log_entry["request_id"] = request_id

        if record.exc_info:
            log_entry["exception"] = self.formatException(record.exc_info)

        # Allow callers to attach arbitrary structured fields via
        # logger.info("msg", extra={"extra_fields": {...}})
        extra_fields = getattr(record, "extra_fields", None)
        if extra_fields:
            log_entry.update(extra_fields)

        return json.dumps(log_entry)


def configure_logging() -> None:
    """
    Call once, at application startup (see app/main.py), to install
    the JSON formatter on the root logger. All subsequent
    `logging.getLogger(__name__)` calls anywhere in the codebase
    inherit this configuration automatically.
    """
    handler = logging.StreamHandler(stream=sys.stdout)
    handler.setFormatter(JSONFormatter())

    root_logger = logging.getLogger()
    root_logger.handlers = [handler]
    root_logger.setLevel(settings.LOG_LEVEL)

    # Quiet down noisy third-party loggers unless we're debugging.
    logging.getLogger("uvicorn.access").setLevel(logging.WARNING)
    logging.getLogger("sqlalchemy.engine").setLevel(
        logging.INFO if settings.DEBUG else logging.WARNING
    )
