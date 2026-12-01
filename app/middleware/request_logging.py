"""Request IDs, latency logs, and low-cardinality HTTP metrics."""
import logging
import time
import uuid

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response

from app.core.logging_config import request_id_ctx_var
from app.core.metrics import HTTP_REQUEST_DURATION, HTTP_REQUESTS

logger = logging.getLogger("integrationhub.requests")


class RequestLoggingMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next) -> Response:
        request_id = str(uuid.uuid4())
        token = request_id_ctx_var.set(request_id)
        started = time.monotonic()
        response: Response | None = None
        try:
            response = await call_next(request)
            return response
        except Exception:
            logger.exception(
                "Unhandled exception during request",
                extra={"extra_fields": {"method": request.method, "path": request.url.path}},
            )
            raise
        finally:
            elapsed = time.monotonic() - started
            route = request.scope.get("route")
            route_label = getattr(route, "path", "unmatched")
            status_code = str(response.status_code if response is not None else 500)
            HTTP_REQUESTS.labels(request.method, route_label, status_code).inc()
            HTTP_REQUEST_DURATION.labels(request.method, route_label).observe(elapsed)
            if response is not None:
                response.headers["X-Request-ID"] = request_id
                logger.info(
                    "request completed",
                    extra={"extra_fields": {
                        "method": request.method,
                        "path": route_label,
                        "status_code": int(status_code),
                        "duration_ms": round(elapsed * 1000),
                    }},
                )
            request_id_ctx_var.reset(token)
