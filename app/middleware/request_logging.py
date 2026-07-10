"""
Request logging middleware.

Every single request gets: a generated request id (propagated via a
contextvar so any log line emitted deeper in the call stack — in a
service, in a repository — automatically carries it), a latency
measurement, and one structured log line at the end summarizing
method, path, status code, and duration. This is the difference
between "grep-able production logs" and "print statements."
"""

import logging
import time
import uuid

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response

from app.core.logging_config import request_id_ctx_var

logger = logging.getLogger("integrationhub.requests")


class RequestLoggingMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next) -> Response:
        request_id = str(uuid.uuid4())
        token = request_id_ctx_var.set(request_id)

        start_time = time.monotonic()
        try:
            response = await call_next(request)
        except Exception:
            duration_ms = int((time.monotonic() - start_time) * 1000)
            logger.exception(
                "Unhandled exception during request",
                extra={
                    "extra_fields": {
                        "method": request.method,
                        "path": request.url.path,
                        "duration_ms": duration_ms,
                    }
                },
            )
            raise
        else:
            duration_ms = int((time.monotonic() - start_time) * 1000)
            logger.info(
                "request completed",
                extra={
                    "extra_fields": {
                        "method": request.method,
                        "path": request.url.path,
                        "status_code": response.status_code,
                        "duration_ms": duration_ms,
                    }
                },
            )
            response.headers["X-Request-ID"] = request_id
            return response
        finally:
            request_id_ctx_var.reset(token)
