"""Low-cardinality Prometheus metrics shared by API and worker."""
from prometheus_client import Counter, Gauge, Histogram

HTTP_REQUESTS = Counter(
    "integrationhub_http_requests_total", "HTTP requests.", ("method", "route", "status")
)
HTTP_REQUEST_DURATION = Histogram(
    "integrationhub_http_request_duration_seconds", "HTTP request duration.", ("method", "route")
)
QUEUE_DEPTH = Gauge(
    "integrationhub_webhook_queue_depth", "Jobs waiting in the RQ webhook queue."
)
