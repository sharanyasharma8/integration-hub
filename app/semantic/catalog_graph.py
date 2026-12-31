"""RDF export and SHACL validation for IntegrationHub catalogs."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any
from urllib.parse import quote

ASSET_DIR = Path(__file__).resolve().parent / "ontology"
BASE_IRI = "https://w3id.org/integrationhub/catalog#"


def _dependencies():
    try:
        from rdflib import Graph, Literal, Namespace
        from rdflib.namespace import RDF, RDFS, XSD
        from pyshacl import validate
        from owlrl import DeductiveClosure, OWLRL_Semantics
    except ImportError as exc:
        raise RuntimeError("Install requirements-semantic.txt to use the catalog ontology.") from exc
    return Graph, Literal, Namespace, RDF, RDFS, XSD, validate, DeductiveClosure, OWLRL_Semantics


def _get(record: Any, field: str, default: Any = None) -> Any:
    if isinstance(record, dict):
        return record.get(field, default)
    return getattr(record, field, default)


def _id(value: Any) -> str:
    return quote(str(value), safe="._-")


def load_assets():
    Graph, *_ = _dependencies()
    ontology = Graph().parse(ASSET_DIR / "catalog-ontology.ttl", format="turtle")
    availability = Graph().parse(ASSET_DIR / "availability.skos.ttl", format="turtle")
    shapes = Graph().parse(ASSET_DIR / "catalog-shapes.ttl", format="turtle")
    return ontology, availability, shapes


def build_catalog_graph(records: dict[str, list[Any]]):
    """Build RDF from ORM objects or dictionaries; credentials and owner IDs are excluded."""
    Graph, Literal, Namespace, RDF, RDFS, XSD, *_ = _dependencies()
    ontology, availability, _ = load_assets()
    graph = Graph()
    graph.bind("ih", Namespace(BASE_IRI))
    graph.bind("rdf", RDF)
    graph.bind("xsd", XSD)
    graph.bind("rdfs", RDFS)
    for source in (ontology, availability):
        for triple in source:
            graph.add(triple)

    ih = Namespace(BASE_IRI)
    integrations = {_get(item, "id"): item for item in records.get("integrations", [])}
    merchants = {_get(item, "id"): item for item in records.get("merchants", [])}
    stores = {_get(item, "id"): item for item in records.get("stores", [])}
    categories = {_get(item, "id"): item for item in records.get("categories", [])}
    products = {_get(item, "id"): item for item in records.get("products", [])}

    for key, item in integrations.items():
        node = ih[f"integration/{_id(key)}"]
        graph.add((node, RDF.type, ih.Integration))
        graph.add((node, ih.integrationId, Literal(str(key), datatype=XSD.string)))
        graph.add((node, RDFS.label, Literal(str(_get(item, "name", "")))))
        graph.add((node, ih.isEnabled, Literal(bool(_get(item, "is_enabled", True)), datatype=XSD.boolean)))

    for key in merchants:
        node = ih[f"merchant/{_id(key)}"]
        graph.add((node, RDF.type, ih.Merchant))
        graph.add((node, ih.merchantId, Literal(str(key), datatype=XSD.string)))
        graph.add((node, RDFS.label, Literal(str(_get(merchants[key], "name", "")))))

    for key, item in stores.items():
        node = ih[f"store/{_id(key)}"]
        graph.add((node, RDF.type, ih.Store))
        graph.add((node, ih.storeId, Literal(str(key), datatype=XSD.string)))
        graph.add((node, RDFS.label, Literal(str(_get(item, "name", "")))) )
        graph.add((node, ih.currencyCode, Literal(str(_get(item, "currency_code", "")).upper(), datatype=XSD.string)))
        merchant_id = _get(item, "merchant_id")
        if merchant_id in merchants:
            graph.add((ih[f"merchant/{_id(merchant_id)}"], ih.operatesStore, node))

    for item in records.get("connections", []):
        key = _get(item, "id")
        node = ih[f"connection/{_id(key)}"]
        graph.add((node, RDF.type, ih.CatalogConnection))
        graph.add((node, ih.connectionId, Literal(str(key), datatype=XSD.string)))
        graph.add((node, ih.partnerType, Literal(str(_get(item, "partner_type")), datatype=XSD.string)))
        graph.add((node, ih.partnerSchemaVersion, Literal(str(_get(item, "partner_schema_version")), datatype=XSD.string)))
        graph.add((node, ih.isEnabled, Literal(bool(_get(item, "is_enabled", True)), datatype=XSD.boolean)))
        integration_id = _get(item, "integration_id")
        merchant_id = _get(item, "merchant_id")
        store_id = _get(item, "store_id")
        if integration_id in integrations:
            graph.add((ih[f"integration/{_id(integration_id)}"], ih.hasCatalogConnection, node))
        if merchant_id in merchants:
            graph.add((node, ih.connectsMerchant, ih[f"merchant/{_id(merchant_id)}"]))
        if store_id in stores:
            graph.add((node, ih.connectsStore, ih[f"store/{_id(store_id)}"]))

    for key, item in categories.items():
        node = ih[f"category/{_id(key)}"]
        graph.add((node, RDF.type, ih.CatalogCategory))
        graph.add((node, ih.externalCategoryId, Literal(str(_get(item, "external_category_id")), datatype=XSD.string)))
        graph.add((node, ih.categoryName, Literal(str(_get(item, "name")), datatype=XSD.string)))
        graph.add((node, RDFS.label, Literal(str(_get(item, "name")))))
        graph.add((node, ih.isMapped, Literal(bool(_get(item, "is_mapped", False)), datatype=XSD.boolean)))
        canonical_key = _get(item, "canonical_category_key")
        if canonical_key:
            graph.add((node, ih.canonicalCategoryKey, Literal(str(canonical_key), datatype=XSD.string)))

    for key, item in products.items():
        node = ih[f"product/{_id(key)}"]
        graph.add((node, RDF.type, ih.Product))
        graph.add((node, ih.externalProductId, Literal(str(_get(item, "external_product_id")), datatype=XSD.string)))
        graph.add((node, ih.productName, Literal(str(_get(item, "name")), datatype=XSD.string)))
        graph.add((node, RDFS.label, Literal(str(_get(item, "name")))))
        description = _get(item, "description")
        if description:
            graph.add((node, ih.productDescription, Literal(str(description), datatype=XSD.string)))
        graph.add((node, ih.priceAmount, Literal(Decimal(str(_get(item, "price_amount"))), datatype=XSD.decimal)))
        graph.add((node, ih.currencyCode, Literal(str(_get(item, "currency_code", "")).upper(), datatype=XSD.string)))
        integration_id = _get(item, "integration_id")
        store_id = _get(item, "store_id")
        category_id = _get(item, "category_id")
        if integration_id in integrations:
            graph.add((node, ih.belongsToIntegration, ih[f"integration/{_id(integration_id)}"]))
        if store_id in stores:
            graph.add((ih[f"store/{_id(store_id)}"], ih.hasProduct, node))
        if category_id in categories:
            graph.add((node, ih.inCategory, ih[f"category/{_id(category_id)}"]))
        status = str(_get(item, "availability_status", "unknown")).lower()
        graph.add((node, ih.availabilityStatus, ih[status]))
        source_updated_at = _get(item, "source_updated_at")
        if source_updated_at is not None:
            timestamp = source_updated_at.isoformat() if isinstance(source_updated_at, datetime) else str(source_updated_at)
            graph.add((node, ih.sourceUpdatedAt, Literal(timestamp, datatype=XSD.dateTime)))

    for item in records.get("variants", []):
        key = _get(item, "id")
        node = ih[f"variant/{_id(key)}"]
        graph.add((node, RDF.type, ih.ProductVariant))
        graph.add((node, ih.variantId, Literal(str(_get(item, "external_variant_id")), datatype=XSD.string)))
        graph.add((node, ih.variantName, Literal(str(_get(item, "name")), datatype=XSD.string)))
        sku = _get(item, "sku")
        graph.add((node, RDFS.label, Literal(str(_get(item, "name")))))
        if sku:
            graph.add((node, ih.sku, Literal(str(sku), datatype=XSD.string)))
        price_override = _get(item, "price_override")
        if price_override is not None:
            graph.add((node, ih.priceOverride, Literal(Decimal(str(price_override)), datatype=XSD.decimal)))
        available = _get(item, "is_available")
        if available is not None:
            graph.add((node, ih.isAvailable, Literal(bool(available), datatype=XSD.boolean)))
        product_id = _get(item, "product_id")
        if product_id in products:
            graph.add((ih[f"product/{_id(product_id)}"], ih.hasVariant, node))

    for item in records.get("modifier_groups", []):
        key = _get(item, "id")
        node = ih[f"modifier-group/{_id(key)}"]
        graph.add((node, RDF.type, ih.ModifierGroup))
        graph.add((node, ih.modifierGroupId, Literal(str(_get(item, "external_group_id")), datatype=XSD.string)))
        graph.add((node, ih.modifierGroupName, Literal(str(_get(item, "name")), datatype=XSD.string)))
        graph.add((node, RDFS.label, Literal(str(_get(item, "name")))))
        graph.add((node, ih.isRequired, Literal(bool(_get(item, "is_required", False)), datatype=XSD.boolean)))
        graph.add((node, ih.minimumSelections, Literal(int(_get(item, "minimum_selections", 0)), datatype=XSD.integer)))
        graph.add((node, ih.maximumSelections, Literal(int(_get(item, "maximum_selections", 1)), datatype=XSD.integer)))
        product_id = _get(item, "product_id")
        if product_id in products:
            graph.add((ih[f"product/{_id(product_id)}"], ih.hasModifierGroup, node))

    for item in records.get("modifier_options", []):
        key = _get(item, "id")
        node = ih[f"modifier-option/{_id(key)}"]
        graph.add((node, RDF.type, ih.ModifierOption))
        graph.add((node, ih.modifierOptionId, Literal(str(_get(item, "external_option_id")), datatype=XSD.string)))
        graph.add((node, ih.modifierOptionName, Literal(str(_get(item, "name")), datatype=XSD.string)))
        graph.add((node, RDFS.label, Literal(str(_get(item, "name")))))
        available = _get(item, "is_available")
        if available is not None:
            graph.add((node, ih.isAvailable, Literal(bool(available), datatype=XSD.boolean)))
        graph.add((node, ih.priceAdjustment, Literal(Decimal(str(_get(item, "price_adjustment", 0))), datatype=XSD.decimal)))
        group_id = _get(item, "modifier_group_id")
        if group_id is not None:
            graph.add((node, ih.optionInGroup, ih[f"modifier-group/{_id(group_id)}"]))

    return graph


def validate_catalog_graph(graph):
    _, _, _, _, _, _, validate, *_ = _dependencies()
    ontology, _, shapes = load_assets()
    conforms, report_graph, report_text = validate(
        data_graph=graph,
        shacl_graph=shapes,
        ont_graph=ontology,
        inference="none",
        abort_on_first=False,
        allow_warnings=False,
        meta_shacl=True,
    )
    return bool(conforms), report_graph, report_text


def infer_catalog_graph(graph):
    *_, DeductiveClosure, OWLRL_Semantics = _dependencies()
    inferred = graph.__class__()
    for prefix, namespace in graph.namespaces():
        inferred.bind(prefix, namespace)
    for triple in graph:
        inferred.add(triple)
    DeductiveClosure(OWLRL_Semantics).expand(inferred)
    return inferred


def export_catalog_graph(graph, output_path: str | Path) -> Path:
    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    graph.serialize(destination=str(path), format="turtle")
    return path
