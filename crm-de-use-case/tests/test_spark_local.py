"""Runs the generated Bronze parsing, the Silver selects and the generated MERGE code on local Spark with Delta.
Skipped when pyspark/delta-spark or Java is not installed (`uv sync --group spark`, Java 17+).

What this checks that the other tests cannot: that the Spark SQL in the generated columns and the
from_xml schema really work, and that every entity gets the number of rows the XML contains.
What it does not check: Auto Loader (cloudFiles/binaryFile), AUTO CDC (including late messages), the pipeline
itself and the Iceberg table properties, which only run on Databricks. A text file read whole stands in for
binaryFile (same bytes).
"""

import random
import shutil
import sys
import types
import xml.etree.ElementTree as ET
from pathlib import Path

import config
import make_samples
import pytest
import spark_sql
import writer

pyspark = pytest.importorskip("pyspark")
delta = pytest.importorskip("delta")
if shutil.which("java") is None:
    pytest.skip("Java is not installed", allow_module_level=True)

from pyspark.sql import SparkSession  # noqa: E402  (after the skip checks)
from pyspark.sql import functions as F  # noqa: E402

ROOT = Path(__file__).parent.parent


@pytest.fixture(scope="module")
def spark(tmp_path_factory):
    builder = (
        SparkSession.builder.master("local[1]")
        .appName("crm_de_tests")
        .config("spark.ui.enabled", "false")
        .config("spark.sql.session.timeZone", "UTC")
        .config("spark.sql.ansi.enabled", "true")  # strict, like serverless: a bad cast fails the query
        .config("spark.sql.warehouse.dir", str(tmp_path_factory.mktemp("warehouse")))
        .config("spark.sql.extensions", "io.delta.sql.DeltaSparkSessionExtension")
        .config("spark.sql.catalog.spark_catalog", "org.apache.spark.sql.delta.catalog.DeltaCatalog")
    )
    session = delta.configure_spark_with_delta_pip(builder).getOrCreate()
    session.sparkContext.setLogLevel("ERROR")
    yield session
    session.stop()


def local_name(tag):
    return tag.rsplit("}", 1)[-1]


def expected_rows(files, entity):
    """How many rows the XML contains for an entity, counted without Spark."""
    total = 0
    for file in files:
        nodes = [ET.parse(file).getroot()]
        for part in [p for p in entity["path"].split("/") if p != "."]:
            nodes = [child for node in nodes for child in node if local_name(child.tag) == part]
        total += len(nodes)
    return total


def put_files(tmp_path, messages, source):
    """Files in one folder per message (named like its landing volume). Returns {table: [files]}."""
    folders = {m["table"]: tmp_path / m["table"] for m in messages.values()}
    for folder in folders.values():
        folder.mkdir()
    if source == "poc":  # the two real POC samples, put into the folder of their message type
        by_element = {m["element"]: m["table"] for m in messages.values()}
        for sample in (ROOT / "samples" / "xml").glob("*.xml"):
            element = local_name(ET.parse(sample).getroot().tag)
            shutil.copy(sample, folders[by_element[element]] / sample.name)
    else:
        make_samples.write_batch(
            list(messages.values()),
            lambda table: folders[table],
            files_per_message=4,
            invalid_fraction=0.0,
            rng=random.Random(7),
        )
    return {table: sorted(folder.glob("*.xml")) for table, folder in folders.items()}


def bronze(spark, message, files):
    """The same parsing the generated Bronze table does, on files read whole."""
    schema = spark_sql.schema_ddl(message["fields"])
    raw = (
        spark.read.format("text")
        .option("wholetext", "true")
        .load([str(f) for f in files])
        .select(F.col("value").alias("content"), F.col("_metadata.file_path").alias("_source_file"))
    )
    parsed = raw.select(
        F.expr(f"from_xml(content, '{schema}', map('ignoreNamespace', 'true'))").alias("message"), "_source_file"
    )
    return parsed.select("message.*", "_source_file").withColumn("_ingested_at", F.current_timestamp())


def test_generated_bronze_uses_the_same_parsing_expression(tmp_path):
    groups, messages, entities = config.load_config(ROOT / "entities.yml")
    writer.write_outputs(groups, messages, entities, root=tmp_path)
    source = next((tmp_path / "src" / "generated").glob("*/bronze_business_partner.py")).read_text()
    assert "from_xml(CAST(content AS STRING), '{schema}', map('ignoreNamespace', 'true'))" in source
    assert "rowTag" not in source  # a rowTag must include the namespace prefix; a mismatch silently reads no rows


@pytest.mark.parametrize("source", ["poc", "synthetic"])
def test_every_entity_gets_the_rows_the_xml_contains(spark, tmp_path, source):
    _, messages, entities = config.load_config(ROOT / "entities.yml")
    files = put_files(tmp_path, messages, source)

    bronze_tables = {}
    for key, message in messages.items():
        df = bronze(spark, message, files[message["table"]])
        bronze_tables[key] = df
        rows = df.collect()
        assert len(rows) == len(files[message["table"]])  # one row per file
        assert all(row["BusinessPartnerId"] for row in rows)  # parsed, not a row of nulls

    for name, entity in entities.items():
        message = messages[entity["message"]]
        df = bronze_tables[entity["message"]]
        if entity["explode"]:
            df = df.select("*", F.explode(F.expr(spark_sql.sql_path("", entity["explode"]))).alias("_row"))
        silver = df.select(*[F.expr(sql).alias(column) for column, sql in entity["columns"]])
        assert silver.dropDuplicates(entity["row_key"]).count() == silver.count(), (name, "row_key")
        rows = silver.collect()  # collect, not count: count lets Spark skip evaluating the columns
        assert len(rows) == expected_rows(files[message["table"]], entity), name
        for expectation in entity["expectations"]:  # clean data: nothing is dropped
            assert silver.filter(expectation["condition"]).count() == len(rows), (name, expectation["name"])


def test_the_real_partner_sample_gets_a_modified_timestamp_and_a_status(spark, tmp_path):
    _, messages, entities = config.load_config(ROOT / "entities.yml")
    files = put_files(tmp_path, messages, "poc")
    entity = entities["business_partner"]
    message = messages[entity["message"]]
    silver = bronze(spark, message, files[message["table"]]).select(
        *[F.expr(sql).alias(column) for column, sql in entity["columns"]]
    )
    row = silver.collect()[0]
    assert row["LastModifiedDate"] is not None  # LastChangedDate + LastChangedTime of the real sample
    assert row["Status"] in ("Active", "Inactive") and row["IsNaturalPerson"] is False  # the sample is an organization


def test_a_malformed_time_gives_null_not_a_failed_query(spark):
    df = spark.sql("SELECT DATE'2022-02-01' AS LastChangedDate, 'not a time' AS LastChangedTime")
    expression = dict(config.load_config(ROOT / "entities.yml")[2]["business_partner"]["columns"])["LastModifiedDate"]
    assert df.select(F.expr(expression)).collect()[0][0] is None  # ANSI mode is on: to_timestamp would raise


# --- the generated MERGE code -----------------------------------------------------------------------


def fake_pipelines():
    """Stands in for pyspark.pipelines, so a generated file can be run here. `drop` expectations really
    filter; the other decorators do nothing."""

    def keep(*args, **kwargs):
        return lambda function: function

    def expect_or_drop(name, condition):
        return lambda function: lambda: function().filter(condition)

    module = types.ModuleType("pyspark.pipelines")
    module.temporary_view = module.foreach_batch_sink = module.append_flow = keep
    module.expect = module.expect_or_fail = keep
    module.expect_or_drop = expect_or_drop
    return module


class Silver:
    """One generated Silver file, with a hand-made `latest` table in place of the AUTO CDC one."""

    def __init__(self, spark, tmp_path, name):
        self.spark, self.tmp_path, self.name = spark, tmp_path, name
        groups, messages, entities = config.load_config(ROOT / "entities.yml")
        writer.write_outputs(groups, messages, entities, root=tmp_path)
        self.message = messages[entities[name]["message"]]
        for layer in ("bronze", "silver"):
            spark.conf.set(f"{layer}_schema", f"{layer}_{name}")
            spark.sql(f"CREATE SCHEMA {layer}_{name}")
        spark.conf.set("catalog", "spark_catalog")

        source = tmp_path / "src" / "generated" / entities[name]["group"] / f"{name}.py"
        self.code = {"spark": spark}
        exec(compile(source.read_text(), str(source), "exec"), self.code)  # noqa: S102  (our own generated file)

        self.latest = self.code["latest_table"]
        schema = spark_sql.schema_ddl(self.message["fields"]) + ", `_source_file` STRING, `_ingested_at` TIMESTAMP"
        spark.sql(
            f"CREATE TABLE {self.latest} ({schema}) USING delta TBLPROPERTIES ('delta.enableChangeDataFeed'='true')"
        )
        # The real table is created by the generated code with Iceberg properties, which need Databricks.
        self.table = self.code["silver_table"]
        columns = self.code[f"{name}_changes"]().schema
        fields = ", ".join(f"`{f.name}` {f.dataType.simpleString()}" for f in columns if f.name in self.code["names"])
        spark.sql(f"CREATE TABLE {self.table} ({fields}) USING delta")

    def send(self, partner, body, time="10:00:00"):
        """A new message replaces the partner's row in `latest`, which is what AUTO CDC does."""
        file = self.tmp_path / f"{partner}.xml"
        file.write_text(
            f"<m><BusinessPartnerId>{partner}</BusinessPartnerId><LastChangedDate>2026-01-01</LastChangedDate>"
            f"<LastChangedTime>{time}</LastChangedTime>{body}</m>"
        )
        bronze(self.spark, self.message, [file]).createOrReplaceTempView("message")
        self.spark.sql(
            f"MERGE INTO {self.latest} t USING message s ON t.BusinessPartnerId = s.BusinessPartnerId "
            "WHEN MATCHED THEN UPDATE SET * WHEN NOT MATCHED THEN INSERT *"
        )

    def run(self, *columns):
        """One triggered update: the changes since the last run go through the sink. Returns the table."""
        (
            self.code[f"{self.name}_changes"]()
            .writeStream.foreachBatch(self.code[f"{self.name}_merge"])
            .option("checkpointLocation", str(self.tmp_path / "checkpoint"))
            .trigger(availableNow=True)
            .start()
            .awaitTermination()
        )
        return sorted(tuple(row) for row in self.spark.table(self.table).select(*columns).collect())


@pytest.fixture
def pipelines(monkeypatch):
    module = fake_pipelines()
    monkeypatch.setitem(sys.modules, "pyspark.pipelines", module)
    monkeypatch.setattr(pyspark, "pipelines", module, raising=False)


def addresses(*pairs):
    items = "".join(
        f"<Address>{f'<AddressId>{i}</AddressId>' if i else ''}<City>{city}</City></Address>" for i, city in pairs
    )
    return f"<Addresses>{items}</Addresses>"


def test_the_table_follows_the_newest_message(spark, tmp_path, pipelines):
    silver = Silver(spark, tmp_path, "business_partner_address")
    columns = ("BusinessPartnerId", "AddressId", "City")

    silver.send("P1", addresses(("A1", "x"), ("A2", "x"), ("A3", "x")))
    silver.send("P2", addresses(("B1", "x")))
    silver.send("P3", addresses(("C1", "x")))
    silver.send("P4", addresses(("D1", "x")))
    assert len(silver.run(*columns)) == 6

    silver.send("P1", addresses(("A1", "y"), ("A2", "x")))  # one changed, one removed
    silver.send("P2", "<Addresses/>")  # empty list
    silver.send("P3", "")  # no list at all
    silver.send("P4", addresses((None, "x")))  # its only row has no row key and is dropped
    assert silver.run(*columns) == [("P1", "A1", "y"), ("P1", "A2", "x")]

    silver.send("P1", addresses(("A1", "older")), time="11:00:00")  # two versions before one run
    silver.send("P1", addresses(("A9", "newest")), time="12:00:00")
    assert silver.run(*columns) == [("P1", "A9", "newest")]


def relations(*ids):
    items = "".join(
        f"<Relation><RelationId>{i}</RelationId><Partner1>P1</Partner1><Partner2>P2</Partner2></Relation>" for i in ids
    )
    return f"<Relations>{items}</Relations>"


def test_a_relation_sent_by_both_partners_belongs_to_the_last_one(spark, tmp_path, pipelines):
    silver = Silver(spark, tmp_path, "partner_relation")
    columns = ("PartnerRelationId", "BusinessPartnerId")

    silver.send("P1", relations("R1", "R2"))
    silver.send("P2", relations("R1"))  # the same relation from both partners in one run: one row
    assert [row[0] for row in silver.run(*columns)] == ["R1", "R2"]

    silver.send("P2", relations("R1"), time="11:00:00")
    assert silver.run(*columns) == [("R1", "P2"), ("R2", "P1")]

    silver.send("P1", relations("R2"), time="12:00:00")  # P1 no longer lists R1, which P2 sent last: it stays
    assert silver.run(*columns) == [("R1", "P2"), ("R2", "P1")]

    silver.send("P2", relations(), time="13:00:00")
    assert silver.run(*columns) == [("R2", "P1")]


def test_a_table_with_one_row_per_message_is_updated_in_place(spark, tmp_path, pipelines):
    silver = Silver(spark, tmp_path, "business_partner_header")
    columns = ("BusinessPartnerId", "IsRestricted")

    def header(restricted):
        return f"<BusinessPartnerHeader><IsRestricted>{restricted}</IsRestricted></BusinessPartnerHeader>"

    silver.send("P1", header("false"))
    silver.send("P2", header("false"))
    assert len(silver.run(*columns)) == 2

    silver.send("P1", header("true"), time="11:00:00")
    assert silver.run(*columns) == [("P1", True), ("P2", False)]
