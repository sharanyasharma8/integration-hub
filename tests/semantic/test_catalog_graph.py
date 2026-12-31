from decimal import Decimal

from app.semantic.catalog_graph import (
    BASE_IRI,
    build_catalog_graph,
    infer_catalog_graph,
    validate_catalog_graph,
)


def catalog_records():
    return {
        "integrations": [{"id": "integration-1", "is_enabled": True, "owner_id": "private-owner"}],
        "merchants": [{"id": "merchant-1", "name": "Demo Merchant", "owner_id": "private-owner"}],
        "stores": [
            {
                "id": "store-1",
                "merchant_id": "merchant-1",
                "currency_code": "USD",
                "external_store_id": "external-store-secret-ish",
            }
        ],
        "connections": [
            {
                "id": "connection-1",
                "integration_id": "integration-1",
                "merchant_id": "merchant-1",
                "store_id": "store-1",
                "partner_type": "alpha",
                "partner_schema_version": "v1",
            }
        ],
        "categories": [
            {
                "id": "category-1",
                "external_category_id": "food",
                "name": "Food",
                "is_mapped": True,
                "canonical_category_key": "food",
                "integration_id": "integration-1",
            }
        ],
        "products": [
            {
                "id": "product-1",
                "integration_id": "integration-1",
                "store_id": "store-1",
                "category_id": "category-1",
                "external_product_id": "burger",
                "name": "Burger",
                "price_amount": Decimal("12.50"),
                "currency_code": "USD",
                "availability_status": "in_stock",
            }
        ],
        "variants": [
            {
                "id": "variant-1",
                "product_id": "product-1",
                "external_variant_id": "large",
                "name": "Large",
                "sku": "BURGER-L",
            }
        ],
        "modifier_groups": [
            {
                "id": "group-1",
                "product_id": "product-1",
                "external_group_id": "sides",
                "name": "Side",
                "minimum_selections": 0,
                "maximum_selections": 2,
            }
        ],
        "modifier_options": [
            {
                "id": "option-1",
                "modifier_group_id": "group-1",
                "external_option_id": "fries",
                "name": "Fries",
                "price_adjustment": Decimal("2.00"),
            }
        ],
    }


def test_graph_maps_canonical_entities_and_availability():
    from rdflib import Namespace
    from rdflib.namespace import RDF, RDFS

    graph = build_catalog_graph(catalog_records())
    ih = Namespace(BASE_IRI)

    assert (ih["product/product-1"], RDF.type, ih.Product) in graph
    assert (ih["product/product-1"], ih.availabilityStatus, ih.in_stock) in graph
    assert any(str(value) == "Burger" for value in graph.objects(ih["product/product-1"], RDFS.label))
    assert (ih["store/store-1"], ih.hasProduct, ih["product/product-1"]) in graph
    assert (ih["product/product-1"], ih.inCategory, ih["category/category-1"]) in graph


def test_catalog_graph_passes_shacl_validation():
    graph = build_catalog_graph(catalog_records())
    conforms, _, report = validate_catalog_graph(graph)

    assert conforms, report


def test_shacl_rejects_mapped_category_without_canonical_key():
    records = catalog_records()
    records["categories"][0]["canonical_category_key"] = None
    graph = build_catalog_graph(records)

    conforms, _, report = validate_catalog_graph(graph)

    assert not conforms
    assert "canonical category key" in report.lower()


def test_shacl_rejects_invalid_product_price_and_currency():
    records = catalog_records()
    records["products"][0]["price_amount"] = Decimal("-1")
    records["products"][0]["currency_code"] = "US"
    graph = build_catalog_graph(records)

    conforms, _, _ = validate_catalog_graph(graph)

    assert not conforms


def test_owlrl_infers_inverse_variant_relation():
    from rdflib import Namespace

    graph = build_catalog_graph(catalog_records())
    inferred = infer_catalog_graph(graph)
    ih = Namespace(BASE_IRI)

    assert (ih["variant/variant-1"], ih.variantOf, ih["product/product-1"]) in inferred


def test_graph_does_not_export_owner_identifiers_or_credentials():
    graph = build_catalog_graph(catalog_records())
    serialized = graph.serialize(format="turtle")

    assert "private-owner" not in serialized
    assert "external-store-secret-ish" not in serialized
