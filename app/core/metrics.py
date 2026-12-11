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

CATALOG_INGESTION_DURATION = Histogram(
    "integrationhub_catalog_ingestion_duration_seconds",
    "End-to-end catalog ingestion run duration.",
    ("partner_type", "status"),
)
CATALOG_PARTNER_REQUEST_DURATION = Histogram(
    "integrationhub_catalog_partner_request_duration_seconds",
    "Partner catalog HTTP request duration, including individual retries.",
    ("partner_type", "outcome"),
)
CATALOG_RETRIES = Counter(
    "integrationhub_catalog_partner_retries_total",
    "Partner HTTP retries issued by catalog ingestion.",
    ("partner_type", "classification"),
)
