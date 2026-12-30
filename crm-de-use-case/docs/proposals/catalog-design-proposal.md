# Catalog Design Proposal — VWFS CRM DE

## 1. Catalogs

One catalog per use case per environment, following `<country>_<department>_<use-case>_<environment>`. The catalog name also shapes the workspace names, so the pattern needs agreeing with the internal team. Platform provisions the catalogs via Terraform, which enforces the naming. The bundle never creates catalogs.

Right now the Silver tables aren't expected to be reused by other use cases, so there's no case for domain catalogs. If that changes, other use cases can read across catalogs with a grant. A shared domain catalog would only be needed if several use cases had to write the same tables and the duplicate workloads became an issue regarding costs.

## 2. Storage

One external location per catalog, set as the catalog's managed location, with managed tables inside it.

The raw landing Volume goes in a sibling path of the same external location (for example `.../managed` and `.../landing`).

## 3. Schemas

Same names in every environment, since the catalog carries the environment. Since we can't know the type of use cases we will have, it's better to have consistent schema naming between use cases.

Platform provisions the catalog; from the schema level down, the use case creates what it needs through its bundle.

| Schema | Purpose |
|---|---|
| `bronze` | Raw files land in the volume, so Bronze would only be an intermediate step if needed and it makes sense. |
| `silver` | The entity tables |
| `gold` | A serving layer for Salesforce so Silver can change without touching the integration. TBD if Salesforce wants to read the entity tables directly or a refined view of them; it might be a waste of computation to create Gold tables if they're fine with the Silver ones. |
| `ops` | Control and support tables |

## 4. Groups and permissions suggestion

VWFS uses four stages: development, test, consolidation and production. Grants go to groups only, and external and internal users are treated the same. Group names follow `<environment>-<country>-<department>-<use-case>-<role>`.

| Principal | development | test / consolidation | production |
|---|---|---|---|
| admin | Full | Full | Full |
| platform | Manage catalog, grants, external locations | Same | Same |
| developer | Write, `CREATE SCHEMA` | Read, run jobs and pipelines | Read, run jobs and pipelines |
| run-as service principal | Write, `CREATE SCHEMA` | Write, `CREATE SCHEMA` | Write, `CREATE SCHEMA` |
| Salesforce service principal | None | None | Read on the schema it consumes (`silver` or `gold`) |

- The run-as service principal is the identity bundle-deployed jobs and pipelines run as. It exists in every stage with identical grants, so permission problems show up before production.
- Developers shouldn't be allowed to write to test, consolidation or production directly; DABs are responsible for that. In development, they deploy and run as themselves.
- Catalog-level grants are applied by platform. Schema and volume grants live in the bundle.
