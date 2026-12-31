# Catalog ontology and RDF export

IntegrationHub now has a standards-based semantic representation of its
existing catalog model. PostgreSQL and the SQLAlchemy models remain the
operational source of truth. The RDF graph is a read-only, integration-scoped
export for semantic discovery and interoperability.

## Ontology standards

- OWL/RDF ontology: \`app/semantic/ontology/catalog-ontology.ttl\`
- SKOS availability vocabulary: \`app/semantic/ontology/availability.skos.ttl\`
- SHACL constraints: \`app/semantic/ontology/catalog-shapes.ttl\`
- SPARQL examples: \`app/semantic/ontology/catalog-queries.sparql\`

The ontology describes Integration, Merchant, Store, CatalogConnection,
CatalogCategory, Product, ProductVariant, ModifierGroup and ModifierOption.
It maps the existing relationships between an integration, its partner
connection, merchant, store and canonical catalog products.

The SKOS concept scheme contains the seven availability values already
supported by the database constraint: available, unavailable, in_stock,
out_of_stock, preorder, discontinued and unknown. It does not invent a
category taxonomy: partner category keys remain source values until a
reviewed canonical category vocabulary is defined.

## Relational-to-RDF mapping

The exporter maps the repository-owned SQLAlchemy records:

| PostgreSQL model | RDF class | Main relationships and values |
|---|---|---|
| Integration | ih:Integration | hasCatalogConnection |
| Merchant | ih:Merchant | connectsMerchant, operatesStore |
| Store | ih:Store | connectsStore, hasProduct, currencyCode |
| CatalogConnection | ih:CatalogConnection | partnerType, partnerSchemaVersion |
| CatalogCategory | ih:CatalogCategory | categoryName, isMapped, canonicalCategoryKey |
| CatalogProduct | ih:Product | belongsToIntegration, inCategory, availabilityStatus, priceAmount |
| ProductVariant | ih:ProductVariant | hasVariant, variantOf |
| ModifierGroup | ih:ModifierGroup | hasModifierGroup, minimumSelections, maximumSelections |
| ModifierOption | ih:ModifierOption | hasModifierOption, priceAdjustment |

Identifiers use the repository's internal row IDs for graph resources.
External partner identifiers are retained only where they are part of the
canonical product/catalog contract. User IDs, owner identities, API keys,
webhook secrets, tokens and partner credentials are not exported.

## SHACL validation

The shapes validate the exported canonical data before it is written:

- Integration, merchant, store and connection identifiers are present.
- Partner type and schema version are present on catalog connections.
- Product identifiers and names are present.
- Product prices are non-negative decimals.
- Product and store currency codes are three uppercase letters.
- Product availability points to a known SKOS concept.
- A category marked as mapped has a non-empty canonical category key.
- Modifier selection bounds are non-negative and maximum selections are not
  lower than minimum selections.

SHACL checks validate the graph structure; they do not replace the existing
PostgreSQL constraints or ingestion validation service.

## Export one integration

Install the optional semantic dependencies:

\`\`\`bash
pip install -r requirements-semantic.txt
\`\`\`

After the database has been migrated and the API environment is configured,
export one integration:

\`\`\`bash
python scripts/export_catalog_knowledge_graph.py \\
  --integration-id <INTERNAL-INTEGRATION-UUID> \\
  --output artifacts/catalog-knowledge-graph.ttl \\
  --report artifacts/catalog-knowledge-graph.json
\`\`\`

Add \`--infer\` to run an OWL 2 RL closure after SHACL validation. The script
selects the requested integration, its catalog connection, its merchant and
store, and only that integration's categories/products and related variants
and modifier records. It does not export every tenant's catalog in one graph.

The command exits non-zero if the integration is missing or SHACL validation
fails. Turtle and JSON output are written only after the graph conforms.

## SPARQL examples

The queries in \`catalog-queries.sparql\` demonstrate:

- Product discovery with its merchant, store, category and canonical category
  key.
- Category records that still need mapping.
- Product variants and modifier option discovery.

These are semantic queries over the exported snapshot. They do not alter
catalog records or perform partner synchronization.

## CI and evidence

IntegrationHub's normal CI installs the optional semantic dependencies,
compiles the exporter and runs \`tests/semantic\` as part of the full pytest
suite. Unit tests cover canonical relationships, SHACL acceptance and
rejection, inverse-property inference, and exclusion of owner identifiers and
credential-like fields.

CI uses small in-memory records; it does not export real tenant data or create
a production graph store. The exporter is an operator-invoked, integration-
scoped read-only command.
