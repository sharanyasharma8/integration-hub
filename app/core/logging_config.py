"""Structured JSON logging with recursive credential redaction."""
import json
import logging
import re
import sys
from contextvars import ContextVar
from datetime import datetime, timezone
from typing import Any

from app.core.config import settings

request_id_ctx_var: ContextVar[str | None] = ContextVar("request_id", default=None)
_SECRET_KEYS = ("secret", "password", "token", "api_key", "authorization", "cookie", "credential")
_SENSITIVE_TEXT = re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._~+/=-]+|(x-api-key\s*[:=]\s*)[^\s,]+")


def _redact(value: Any, key: str = "") -> Any:
    if any(part in key.lower() for part in _SECRET_KEYS):
        return "[REDACTED]"
    if isinstance(value, dict):
        return {str(k): _redact(v, str(k)) for k, v in value.items()}
    if isinstance(value, list):
        return [_redact(item) for item in value]
    if isinstance(value, str):
        return _SENSITIVE_TEXT.sub(lambda match: (match.group(1) or match.group(2) or "") + "[REDACTED]", value)
    return value


class JSONFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        entry: dict[str, Any] = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": _redact(record.getMessage()),
        }
        request_id = request_id_ctx_var.get()
        if request_id:
            entry["request_id"] = request_id
        if record.exc_info:
            # Never serialize exception text or traceback: upstream libraries may
            # embed URLs, credentials, or request payload fragments in them.
            entry["exception_type"] = record.exc_info[0].__name__
        extra_fields = getattr(record, "extra_fields", None)
        if extra_fields:
            entry.update(_redact(extra_fields))
        return json.dumps(entry, default=str)


def configure_logging() -> None:
    handler = logging.StreamHandler(stream=sys.stdout)
    handler.setFormatter(JSONFormatter())
    root = logging.getLogger()
    root.handlers = [handler]
    root.setLevel(settings.LOG_LEVEL)
    logging.getLogger("uvicorn.access").setLevel(logging.WARNING)
    logging.getLogger("sqlalchemy.engine").setLevel(logging.INFO if settings.DEBUG else logging.WARNING)
