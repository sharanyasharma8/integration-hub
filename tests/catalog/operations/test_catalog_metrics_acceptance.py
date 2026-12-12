"""Prometheus exposition and PostgreSQL reconciliation for catalog operations."""

from __future__ import annotations

from collections import Counter
from hashlib import sha256

from prometheus_client.parser import text_string_to_metric_families
from sqlalchemy import select

from app.core.database import SessionLocal
from app.models.catalog import CatalogProduct
from app.models.catalog_ingestion import CatalogIngestionRecord, CatalogIngestionRun
from app.models.webhook import Webhook
from app.models.webhook_delivery import DeliveryStatus, WebhookDelivery
from tests.catalog.integration.support import (
    PartnerReply,
    PartnerReplyQueue,
    _alpha_item,
    _alpha_payload,
    catalog_api_client,
    configure_catalog_connection,
    create_catalog_context,
    delete_owner,
    trigger_catalog_sync,
)


def _sample_value(samples, name: str, labels: dict[str, str]) -> float:
    expected_labels = dict(labels)
    for sample in samples:
        if sample.name == name and dict(sample.labels) == expected_labels:
            return float(sample.value)
    raise AssertionError(f"Prometheus sample {name}{expected_labels!r} was not present.")


def test_metrics_endpoint_parses_and_reconciles_database_derived_catalog_and_webhook_series(
    monkeypatch,
):
    owner_id = None
    db = SessionLocal()
    try:
        context = create_catalog_context(
            db,
            external_merchant_id="merchant-metrics",
            external_store_id="store-metrics",
        )
        owner_id = context.owner.id
        webhook = Webhook(
            integration_id=context.integration.id,
            target_url="https://receiver.example.test/metrics",
            event_type="catalog.sync.completed",
            signing_secret="test-encrypted-placeholder",
            is_active=True,
        )
        db.add(webhook)
        db.commit()

        initial = _alpha_payload(
            "merchant-metrics",
            "store-metrics",
            [
                _alpha_item(
                    "metric-item",
                    "Metric item",
                    updated_at="2026-12-11T10:00:00Z",
                )
            ],
        )
        updated = _alpha_payload(
            "merchant-metrics",
            "store-metrics",
            [
                _alpha_item(
                    "metric-item",
                    "Metric item updated",
                    updated_at="2026-12-11T10:05:00Z",
                )
            ],
            "2026-12-11T10:05:00Z",
        )
        unchanged = updated
        stale = _alpha_payload(
            "merchant-metrics",
            "store-metrics",
            [
                _alpha_item(
                    "metric-item",
                    "Older metric item",
                    updated_at="2026-12-11T10:04:00Z",
                )
            ],
            "2026-12-11T10:04:00Z",
        )
        rejected = _alpha_payload(
            "merchant-metrics",
            "store-metrics",
            [
                _alpha_item(
                    "rejected-metric-item",
                    "Rejected metric item",
                    price="NaN",
                    updated_at="2026-12-11T10:06:00Z",
                )
            ],
            "2026-12-11T10:06:00Z",
        )
        retry_success = _alpha_payload(
            "merchant-metrics",
            "store-metrics",
            [
                _alpha_item(
                    "retry-metric-item",
                    "Retry metric item",
                    price="12.00",
                    updated_at="2026-12-11T10:07:00Z",
                )
            ],
            "2026-12-11T10:07:00Z",
        )
        replies = PartnerReplyQueue(
            [
                PartnerReply(payload=initial),
                PartnerReply(payload=updated),
                PartnerReply(payload=unchanged),
                PartnerReply(payload=stale),
                PartnerReply(payload=rejected),
                PartnerReply(status_code=401, payload={"error": "credentials"}),
                PartnerReply(status_code=503, payload={"error": "transient"}),
                PartnerReply(payload=retry_success),
            ]
        )

        with catalog_api_client(monkeypatch, db, context.owner, replies) as client:
            configure_catalog_connection(client, context, "alpha")
            run_results = []
            for key in (
                "metrics-created",
                "metrics-updated",
                "metrics-unchanged",
                "metrics-stale",
                "metrics-rejected",
                "metrics-auth-failed",
                "metrics-retry",
            ):
                run_results.append(
                    trigger_catalog_sync(client, context.integration.id, key)
                )

            assert [result["status"] for result in run_results] == [
                "completed",
                "completed",
                "completed",
                "completed",
                "completed_with_errors",
                "failed",
                "completed",
            ]
            assert run_results[5]["error_info"]["error"]["code"] == "partner_authentication_failure"
            assert run_results[6]["error_info"]["retry_count"] == 1

            db.add(
                WebhookDelivery(
                    webhook_id=webhook.id,
                    event_type="metrics.controlled.delivery",
                    payload={"event": "metrics.controlled.delivery"},
                    payload_body=b'{"event":"metrics.controlled.delivery"}',
                    idempotency_key="metrics-controlled-failed-delivery",
                    status=DeliveryStatus.FAILED,
                    attempt_number=2,
                    duration_ms=125,
                )
            )
            db.commit()

            # Seed a terminal recovered run so the recovery gauge is tested with a non-zero value.
            db.add(
                CatalogIngestionRun(
                    integration_id=context.integration.id,
                    request_idempotency_key="metrics-abandoned-recovered",
                    partner_schema_version="alpha-v1",
                    raw_catalog_snapshot={},
                    payload_hash=sha256(b"").hexdigest(),
                    status="failed",
                    error_info={
                        "partner_type": "alpha",
                        "retry_count": 0,
                        "error": {"code": "abandoned_run_recovered"},
                    },
                )
            )
            db.commit()

            response = client.get("/api/v1/metrics")
            assert response.status_code == 200
            # This parser-level assertion detects literal backslash-n separators
            # in custom database-derived metric lines.
            families = list(text_string_to_metric_families(response.text))
            samples = [sample for family in families for sample in family.samples]
            abandoned_metric_name = "integrationhub_catalog_abandoned_runs_recovered_total"
            abandoned_samples = [
                sample for sample in samples if sample.name == abandoned_metric_name
            ]
            assert len(abandoned_samples) == 1
            assert abandoned_samples[0].value == 1
            abandoned_families = [
                family
                for family in families
                if any(sample.name == abandoned_metric_name for sample in family.samples)
            ]
            assert len(abandoned_families) == 1
            assert abandoned_families[0].type == "gauge"
            assert abandoned_families[0].documentation == (
                "Catalog ingestion runs terminalized after their execution lease expired."
            )

            persisted_runs = db.scalars(
                select(CatalogIngestionRun).where(
                    CatalogIngestionRun.integration_id == context.integration.id
                )
            ).all()
            persisted_records = db.scalars(
                select(CatalogIngestionRecord)
                .join(CatalogIngestionRun)
                .where(CatalogIngestionRun.integration_id == context.integration.id)
            ).all()

            expected_runs = Counter(
                (
                    (run.error_info or {}).get("partner_type", "unknown"),
                    run.status,
                )
                for run in persisted_runs
            )
            expected_records = Counter(
                (
                    (db.get(CatalogIngestionRun, record.run_id).error_info or {}).get(
                        "partner_type", "unknown"
                    ),
                    record.outcome_status,
                )
                for record in persisted_records
            )
            for (partner_type, status), count in expected_runs.items():
                assert _sample_value(
                    samples,
                    "integrationhub_catalog_ingestion_runs_total",
                    {"partner_type": partner_type, "status": status},
                ) == count
            for (partner_type, outcome), count in expected_records.items():
                assert _sample_value(
                    samples,
                    "integrationhub_catalog_ingestion_records_total",
                    {"partner_type": partner_type, "outcome": outcome},
                ) == count

            retries_by_partner = Counter()
            for run in persisted_runs:
                retries_by_partner[(run.error_info or {}).get("partner_type", "unknown")] += int(
                    (run.error_info or {}).get("retry_count", 0)
                )
            assert retries_by_partner["alpha"] == 1
            assert _sample_value(
                samples,
                "integrationhub_catalog_sync_retries_total",
                {"partner_type": "alpha"},
            ) == 1

            rejected_count = sum(
                record.outcome_status == "rejected" for record in persisted_records
            )
            assert rejected_count == 1
            assert _sample_value(
                samples,
                "integrationhub_catalog_rejected_records_total",
                {"partner_type": "alpha"},
            ) == rejected_count
            assert _sample_value(
                samples,
                "integrationhub_catalog_unmapped_categories_total",
                {"partner_type": "alpha"},
            ) >= 1

            assert _sample_value(
                samples,
                "integrationhub_webhook_deliveries_by_status",
                {"status": "failed"},
            ) == 1
            assert _sample_value(
                samples,
                "integrationhub_webhook_retry_attempts_total",
                {},
            ) == 1
            assert _sample_value(
                samples,
                "integrationhub_webhook_delivery_duration_average_milliseconds",
                {},
            ) == 125

            # Database series expose bounded partner/status/outcome labels only.
            for sample in samples:
                if sample.name.startswith("integrationhub_catalog_"):
                    # Histogram samples add the reserved Prometheus "le"
                    # bucket label; it is not a user-provided high-cardinality label.
                    assert set(sample.labels).issubset(
                        {"partner_type", "status", "outcome", "classification", "le"}
                    )
                    assert not {
                        "integration_id",
                        "run_id",
                        "merchant_id",
                        "store_id",
                        "product_id",
                    }.intersection(sample.labels)

            assert db.scalar(
                select(CatalogProduct.id).where(
                    CatalogProduct.integration_id == context.integration.id,
                    CatalogProduct.external_product_id == "metric-item",
                )
            ) is not None
            assert db.scalar(
                select(CatalogProduct.id).where(
                    CatalogProduct.integration_id == context.integration.id,
                    CatalogProduct.external_product_id == "retry-metric-item",
                )
            ) is not None
    finally:
        db.rollback()
        db.close()
        delete_owner(owner_id)
