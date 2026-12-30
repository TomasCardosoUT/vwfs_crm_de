# VWFS CRM Data Engineering — Databricks project

This is the real project, following a successful POC that won the client engagement. Client: VWFS. Platform: Databricks, with Salesforce as a downstream consumer. SAP is the upstream system.

## Start here (resuming work)

1. Read this file.
2. Read [docs/architecture.md](docs/architecture.md) — current system design, decisions, assumptions and open questions.
3. Read [CHANGELOG.md](CHANGELOG.md) — history of relevant changes, newest first.

Keep these up to date as part of any task that changes the design or behaviour (see "Documentation upkeep").

## Project context

- **THE POC IS NOT THE BASELINE. Do not continue it, extend it, or assume anything carries over.** It only proved that Databricks + Salesforce works. Its six tables (partner, person, organization, group, address, relations), its Silver design, its keys and its XML format are **not** this project's tables or design. Never build, name or plan anything on them. The project's data model is the Gold model in [docs/proposals/gold-data-model.md](docs/proposals/gold-data-model.md) (six *different* entities: BusinessPartner, PartnerRelation, Address, ExternalIdentifier, BankingAccount, CommunicationChannel). Until a real Silver design exists, Silver is identical to Gold (temporary). The project's input is JSON, not XML.
- For history only, the POC pipeline was: upstream -> Azure APIM -> Databricks App (FastAPI) -> XML/JSON files in a Unity Catalog Volume -> Databricks ingestion (YAML-driven XML parser) -> six Silver Delta tables -> federated to Salesforce.
- **Upstream is SAP.** Delivery is either via the API or by writing directly to storage. **Still unknown**; do not design as if one is settled. Keep ingestion design tolerant of both until told otherwise.
- **The POC built several pipeline variants because SLAs were unknown, so much of it may be discarded.** The likely production shape is Auto Loader + Structured Streaming, continuous or on a very short schedule, depending on the client's cost/latency requirements. This is a hypothesis, not a decision (see [docs/architecture.md](docs/architecture.md)).
- **Working assumption: maximum 1 minute processing window.** Treat this as the latency requirement until the user says it changed. Record the exact meaning (e.g. arrival to Silver) in the architecture doc once confirmed.

## Reference folders (not part of this project's code, git-ignored)

- `vwfs_salesforce_poc_reconstruction/` — the POC, **rebuilt from memory and a ChatGPT conversation, not the original code**. Treat it as a close approximation and a source of ideas, not verified truth. It has its own `CLAUDE.md`, `README.md` and `docs/` (notably `docs/architecture-notes.md`) with lessons learned, including cost findings (a single Auto Loader `foreachBatch` was much cheaper than Auto Loader -> Bronze -> SDP -> Silver) and key gotchas (e.g. `MessageID` comes from the source filename; federation key is `BusinessPartnerId` + `MessageID`). Read those before reusing POC logic. Never edit anything in this folder.
- `databricks-skills/` — Databricks best-practice skills (bundles, jobs, Unity Catalog, SDP, Python SDK, dbsql, apps, etc.). **Consult the relevant skill's `SKILL.md` before writing Databricks code or config** (e.g. `databricks-bundles` for deployment, `databricks-spark-declarative-pipelines` for pipelines, `databricks-unity-catalog` for catalog/volume work). Never edit anything in this folder.
- Reuse POC *code patterns* (parser mechanics, cost lessons) only by copying and adapting them into the project proper, not by importing from or modifying the reference folders. Reusing a technique never means reusing the POC's tables, schemas or entities.

## Way of working

**Ownership.** Claude develops the code; the user oversees. This repo is Claude's to look after. If something is wrong, could be optimized, or is a risk, raise it proactively and fix it (small fixes can go in with the task they relate to; bigger ones go through the plan flow below).

**Task flow — always, no exceptions:**
1. The user gives a task.
2. Claude investigates (code, docs, relevant skills) and produces an **implementation plan**.
3. The user reviews and either authorizes it or gives input. If input is given, revise the plan and present it again.
4. **Only after the user's explicit final go-ahead, implement.** Do not write or change project code before that. Investigation and planning are read-only.

**Documentation upkeep.**
- [docs/architecture.md](docs/architecture.md) is the single source of truth for the system design and decisions. Update it when a decision is made or changed, including the reason. It describes the use case **as it is now**, so a newcomer can understand how it works: the current design, each decision with its reason, and the open questions that are still open. Keep it short: no history, no deliberation, no spike logs, no archived or rejected designs, no answered questions (history goes in the changelog, archived designs in `archive/`). A decision waiting for approval lives in its own `docs/proposals/<topic>.md` until it is decided; then the outcome goes into `architecture.md` in a few lines and the proposal is deleted.
- [CHANGELOG.md](CHANGELOG.md) is versioned release-style, not a commit log: a couple of sentences per entry on what was introduced or changed in the use case or design. Do **not** log small code fixes, refactors, new tests, or typo/doc tweaks. Only relevant changes to behaviour, architecture, or scope.
- Propose the changelog entry and architecture changes as part of the implementation plan, and write them with the implementation.

**Git.**
- Not connected to a remote yet; do not set one up or push anything unless asked.
- **Never co-sign commits.** Commits are authored by the user and only the user. Do not add `Co-Authored-By` trailers or any Claude/AI attribution to commit messages.

## Documentation scope

Documentation written for others (Confluence pages, standards, guides, conventions) is **general by default**: it describes how things should be done for **any** use case going forward, not what this project does. Do not base it on this project folder, and do not mention this project, its client, its data sources, its tables or its design in it; use placeholders such as `<use_case>`. Write project-specific content only when the user explicitly asks for it. Project-specific design stays in `docs/architecture.md` and `CHANGELOG.md`.

How to write it:
- **Official team voice.** Write as the finished standard, as if it came out of team discussions. No meta commentary about the page itself ("this is general on purpose", "proposed standard", "to be verified"), no notes addressed to the reader about who wrote it or why.
- **A guide, not a decision log.** Explain how things should look, in prose with short examples, do not add "Open points" or "References" sections unless the user asks.
- **Official documentation is not a status page.** It describes how things work and stays true until the design changes on purpose. Do not put project status in it: no unsettled decisions, current limitations or gaps ("not defined yet", "still being discussed", "until X arrives"), temporary stand-ins, or caveats about what is pending. That belongs in `docs/architecture.md` (decisions, assumptions, open questions) and `CHANGELOG.md`. If something is undecided, leave it out of the page entirely and do not write a placeholder sentence saying so. Before publishing, read each sentence and ask whether it would still be true and useful a year from now; if not, cut it.
- **One topic per page.** Keep concerns apart (for example bundle structure vs repository structure). Leave out what belongs to a neighbouring topic.

## Working agreements

- Do not claim something works on Databricks unless it was run there.
- Never commit or print secrets or workspace-specific config (e.g. `.databricks/.databricks.env`).
- Cost is a design constraint: prefer the simplest, cheapest design that meets the requirement, give a rough cost direction (marked as an estimate unless measured) when proposing options, and ask before adding anything that runs continuously or on a schedule. Note the 1-minute window may conflict with the POC's cheapest designs; flag the trade-off explicitly in plans.
- **Code style.** The code is written for engineers new to Python who will maintain it. It must read top to bottom in as few files as possible. No classes, factories, registries or plug-in frameworks without a concrete present need, and no production code that exists only for tests. Comments explain why. Notebooks over argument-parsing scripts.

## Project layout

- **Current work is the entity generator (D5 in the architecture doc).** `src/entity_generator/generate.py` (run from the project root, no arguments; its docstring says which file does what) reads `entities.yml` and the WSDLs it names and writes a landing volume and Bronze table per message, a Silver table per entity (columns from the WSDL structure or from `columns:` in the YAML), a pipeline per group and a job per pipeline (the job is where scheduling goes; none is set yet, run it with `databricks bundle run crm_de_<group>_job`). To add an entity: add an entry to `entities.yml` (and its WSDL to `wsdl/` if new), then run `python src/entity_generator/generate.py`. There is no real WSDL yet: `src/infer_xsd.py` derives `wsdl/INFERRED_<Message>.wsdl` from the XML samples in `samples/xml/` (the partner and partner relations messages), and `entities.yml` points at them; `tests/data/SYNTHETIC_crm.wsdl` is invented and used only by the tests. Replace the inferred files with the real WSDLs when available. `src/samples_generator/make_samples.py` builds invented XML messages from the WSDLs, and the job `sample_data` writes them into the landing volumes (notebook `src/samples_generator/generate_sample_data.py`, `resources/crm_de_sample_data.job.yml`).
- `databricks.yml` + `resources/*.yml`: the single bundle `crm_de` and its hand-written resources (schemas). `resources/generated/{volumes,pipelines,jobs}/` and `src/generated/` are written by `generate.py`: never edit them by hand, change `entities.yml` or the WSDL and run it again. File names follow `<use_case>_<purpose>.<resource>.yml` (e.g. `crm_de_<group>.pipeline.yml`, `crm_de.schemas.yml`).
- `tests/`: pytest (`uv sync && uv run pytest`; Python 3.12, see `pyproject.toml`), covering the WSDL reader, the config checks and column derivation, the generated files, the schema inference and the sample data. `tests/test_spark_local.py` also runs the XML parsing and every Silver select on local Spark against the real POC samples; it needs `uv sync --group spark` and Java 17+ and is skipped without them (run it before deploying; it catches what the other tests cannot, e.g. a read that silently returns no rows). `samples/` holds the POC samples (`xml/` is what `infer_xsd.py` reads; `json/` is converted, archived use) and the generated synthetic ones.
- `archive/`: the earlier JSON -> Silver -> Gold ingestion (notebooks, parser, its tests, mapping, jobs). Not deployed, not tested, kept for reference only (see `archive/README.md`). Do not extend it unless asked.
- Naming: tables snake_case (`business_partner`), columns as in the Gold model (PascalCase).

## To be defined

- Testing approach beyond local unit tests, and environments (dev/test/prod)
- Deployment path beyond manual `databricks bundle deploy` (CI, run-as service principals)
