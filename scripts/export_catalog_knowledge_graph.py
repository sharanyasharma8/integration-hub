"""Export one Integration's canonical catalog as RDF/Turtle."""

from __future__ import annotations

import argparse
import json
import sys
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.core.database import SessionLocal
from app.models.catalog import (  # noqa: E402
    CatalogCategory,
    CatalogProduct,
    ModifierGroup,
    ModifierOption,
    ProductVariant,
)
from app.models.catalog_connection import CatalogConnection  # noqa: E402
from app.models.integration import Integration  # noqa: E402
from app.models.merchant import Merchant  # noqa: E402
from app.models.store import Store  # noqa: E402
from app.semantic.catalog_graph import (  # noqa: E402
    build_catalog_graph,
    export_catalog_graph,
    infer_catalog_graph,
    validate_catalog_graph,
)


def collect_catalog_records(db, integration_id: uuid.UUID) -> dict[str, list]:
    integration = db.get(Integration, integration_id)
    if integration is None:
        raise ValueError("Integration was not found.")

    connections = db.query(CatalogConnection).filter(
        CatalogConnection.integration_id == integration_id
    ).all()
    merchant_ids = {item.merchant_id for item in connections}
    store_ids = {item.store_id for item in connections}
    merchants = db.query(Merchant).filter(Merchant.id.in_(merchant_ids)).all() if merchant_ids else []
    stores = db.query(Store).filter(Store.id.in_(store_ids)).all() if store_ids else []
    categories = db.query(CatalogCategory).filter(
        CatalogCategory.integration_id == integration_id
    ).all()
    products = db.query(CatalogProduct).filter(
        CatalogProduct.integration_id == integration_id
    ).all()
    product_ids = {item.id for item in products}
    variants = db.query(ProductVariant).filter(
        ProductVariant.product_id.in_(product_ids)
    ).all() if product_ids else []
    groups = db.query(ModifierGroup).filter(
        ModifierGroup.product_id.in_(product_ids)
    ).all() if product_ids else []
    group_ids = {item.id for item in groups}
    options = db.query(ModifierOption).filter(
        ModifierOption.modifier_group_id.in_(group_ids)
    ).all() if group_ids else []

    return {
        "integrations": [integration],
        "connections": connections,
        "merchants": merchants,
        "stores": stores,
        "categories": categories,
        "products": products,
        "variants": variants,
        "modifier_groups": groups,
        "modifier_options": options,
    }


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Export one Integration's canonical catalog as a validated RDF graph."
    )
    parser.add_argument("--integration-id", required=True, help="Internal Integration UUID.")
    parser.add_argument("--output", type=Path, default=Path("artifacts/catalog-knowledge-graph.ttl"))
    parser.add_argument("--report", type=Path, default=Path("artifacts/catalog-knowledge-graph.json"))
    parser.add_argument("--infer", action="store_true", help="Run OWL 2 RL inference after SHACL validation.")
    args = parser.parse_args()
    try:
        integration_id = uuid.UUID(args.integration_id)
        db = SessionLocal()
        try:
            records = collect_catalog_records(db, integration_id)
        finally:
            db.close()
        graph = build_catalog_graph(records)
        conforms, _, validation_report = validate_catalog_graph(graph)
        if not conforms:
            print(validation_report, file=sys.stderr)
            return 1
        inferred_count = None
        if args.infer:
            inferred_count = len(infer_catalog_graph(graph))
        output_path = export_catalog_graph(graph, args.output)
        report = {
            "integration_id": str(integration_id),
            "triple_count": len(graph),
            "inferred_triple_count": inferred_count,
            "conforms": conforms,
            "output": str(output_path),
            "entities": {
                name: sum(1 for _ in graph.subjects(predicate=None, object=None))
                for name in []
            },
            "note": "Owner IDs, user accounts, API keys, webhook secrets and credentials are not exported.",
        }
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        print(json.dumps(report, indent=2))
        return 0
    except Exception as exc:
        print(f"Catalog ontology export failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
