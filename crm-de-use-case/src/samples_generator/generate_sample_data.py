# Databricks notebook source
# MAGIC %md
# MAGIC # Generate sample data
# MAGIC
# MAGIC Writes invented XML messages into the landing volume of every message type, so the pipelines have
# MAGIC something to read. Development tool: run it on demand (job `sample_data`), never on a schedule.
# MAGIC
# MAGIC The messages are built from the WSDLs and `entities.yml` by `make_samples.py`.
# MAGIC All values are random but reproducible with a `seed`.
# MAGIC
# MAGIC The volumes must exist: deploy the bundle first.

# COMMAND ----------

# These are the job parameters (resources/crm_de_sample_data.job.yml). Override them per run, for example:
#   databricks bundle run sample_data --params files_per_message=20,batches=3,seconds_between_batches=30
dbutils.widgets.text("project_root", "")
dbutils.widgets.text("catalog", "")
dbutils.widgets.text("landing_schema", "")
dbutils.widgets.text("messages", "all")  # "all" or volume names separated by commas, e.g. "business_partner"
dbutils.widgets.text("files_per_message", "5")
dbutils.widgets.text("batches", "1")  # more than 1 = drip mode: write a batch, wait, write the next
dbutils.widgets.text("seconds_between_batches", "0")
dbutils.widgets.text("invalid_fraction", "0")  # share of messages missing a required element, 0 to 1
dbutils.widgets.text("seed", "")  # empty = different every run

project_root = dbutils.widgets.get("project_root")
catalog = dbutils.widgets.get("catalog")
landing_schema = dbutils.widgets.get("landing_schema")
wanted = [t.strip() for t in dbutils.widgets.get("messages").split(",") if t.strip()]
files_per_message = int(dbutils.widgets.get("files_per_message"))
batches = int(dbutils.widgets.get("batches"))
seconds_between_batches = float(dbutils.widgets.get("seconds_between_batches"))
invalid_fraction = float(dbutils.widgets.get("invalid_fraction"))
seed = dbutils.widgets.get("seed")

# COMMAND ----------

# make_samples.py and the generator it reads entities.yml with are in the project, which the bundle syncs.
import random
import sys
import time
from pathlib import Path

sys.path.insert(0, f"{project_root}/src/samples_generator")
sys.path.insert(0, f"{project_root}/src/entity_generator")
import make_samples

messages = make_samples.load_messages()
if wanted != ["all"]:
    unknown = set(wanted) - {m["table"] for m in messages}
    if unknown:
        raise ValueError(f"unknown messages: {sorted(unknown)}; known: {sorted(m['table'] for m in messages)}")
    messages = [m for m in messages if m["table"] in wanted]


def volume_folder(table):
    return Path(f"/Volumes/{catalog}/{landing_schema}/{table}")


missing = [m["table"] for m in messages if not volume_folder(m["table"]).exists()]
if missing:
    raise FileNotFoundError(
        f"landing volumes not found for {missing}: deploy the bundle first "
        f"(looked in /Volumes/{catalog}/{landing_schema}/)"
    )

# COMMAND ----------

rng = random.Random(int(seed)) if seed else random.Random()
total = 0
for batch in range(1, batches + 1):
    written = make_samples.write_batch(messages, volume_folder, files_per_message, invalid_fraction, rng)
    total += written
    print(f"batch {batch}/{batches}: wrote {written} files for {len(messages)} message types")
    if batch < batches:
        time.sleep(seconds_between_batches)
print(f"Done: {total} files written to /Volumes/{catalog}/{landing_schema}/<message>/")
