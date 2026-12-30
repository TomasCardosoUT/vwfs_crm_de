"""Generates the landing volumes, the tables and the pipelines from WSDLs and entities.yml.

Run it from the project root, without arguments:   python src/entity_generator/generate.py

Words used here:
  message  one XML message type, the root element of a WSDL type (BusinessPartnerMessage). One file holds
           one message. Every message gets a landing volume and a Bronze table (one row per file).
  entity   one Silver table, cut out of a message: the whole message (path "."), one nested element, or
           one repeating element (one row per item, e.g. Addresses/Address). Several entities can come
           from one message, and from different WSDL files.
  group    one pipeline. All entities of a message must be in the same group.

What it does, top to bottom (main() below), and where the code is:
  1. config.py       reads entities.yml and checks it against the WSDLs. It uses:
       wsdl_reader.py  to describe every message of a WSDL (fields, types, nesting) as plain dicts
       columns.py      to work out every entity's columns
  2. writer.py       writes the generated files from the templates in templates.py.
spark_sql.py holds the small helpers that build Spark SQL text, used by the files above.

Generated files (always rewritten from scratch, never edit them by hand):
  src/generated/<group>/bronze_<message>.py                  Bronze table of a message (pipeline source)
  src/generated/<group>/latest_<message>.py                  newest message per message key (pipeline source)
  src/generated/<group>/<entity>.py                          Silver table of an entity (pipeline source)
  resources/generated/volumes/crm_de.volumes.yml             one landing volume per message
  resources/generated/pipelines/crm_de_<group>.pipeline.yml  one pipeline per group
  resources/generated/jobs/crm_de_<group>.job.yml            one job per group, runs its pipeline
(The schemas are not generated: they are written by hand in resources/crm_de.schemas.yml.)

How a message reaches Silver: every message is the full snapshot of its business object, so Silver must hold
exactly what the newest message says, including the removal of rows it no longer contains.
  Bronze (every message) -> latest table (AUTO CDC, one row per message key) -> per entity: a temporary view
  cuts out the entity's rows and checks them -> a sink MERGEs them into a plain Delta table.
Silver is written by a sink and not as a materialized view because Salesforce file federation needs a Delta
table with IcebergCompatV2 and no deletion vectors (docs/architecture.md, D5).

Assumptions (all unconfirmed, see docs/architecture.md D5):
  - files are XML, one message per file, and the WSDL types describe them directly;
  - an entity's path crosses at most one repeating element (a list inside a list is not supported yet).
"""

from config import ROOT, load_config
from writer import write_outputs


def main():
    groups, messages, entities = load_config(ROOT / "entities.yml")
    write_outputs(groups, messages, entities)

    wsdl_files = {message["wsdl"] for message in messages.values()}
    print(
        f"Generated {len(entities)} entities from {len(messages)} messages "
        f"({len(wsdl_files)} WSDL files) in {len(groups)} groups."
    )
    for message in messages.values():
        for warning in message["warnings"]:
            print(f"  warning, {message['element']}: {warning}")


if __name__ == "__main__":
    main()
