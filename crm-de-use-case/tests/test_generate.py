"""Tests for generate.py, infer_xsd.py and make_samples.py.

Nothing here runs Spark or Databricks. It checks that WSDLs are read correctly, that entities.yml is
checked and turned into the right columns, and that the generated files are valid Python/YAML, which is
all that can be checked locally. The Spark SQL in the generated columns is NOT executed here.
"""

import ast
import random
import re
import xml.etree.ElementTree as ET
from datetime import date, datetime
from pathlib import Path

import config
import make_samples
import pytest
import spark_sql
import writer
import wsdl_reader
import yaml

import infer_xsd

ROOT = Path(__file__).parent.parent
SYNTHETIC = (
    "tests/data/SYNTHETIC_crm.wsdl"  # invented, three messages: CustomerMessage, ContractMessage, PaymentMessage
)
WSDL = ROOT / SYNTHETIC
XSD_HEADER = '<xsd:schema xmlns:xsd="http://www.w3.org/2001/XMLSchema">'


def schema_file(tmp_path, body, name="test.xsd"):
    path = tmp_path / name
    path.write_text(f"{XSD_HEADER}{body}</xsd:schema>")
    return path


# --- reading a WSDL -------------------------------------------------------------------------


def test_reads_the_three_messages():
    wsdl = wsdl_reader.read_wsdl(WSDL)
    assert set(wsdl) == {"CustomerMessage", "ContractMessage", "PaymentMessage"}
    assert wsdl["CustomerMessage"]["namespace"] == "http://example.invalid/crm/asynchronous"


def test_types_nesting_and_repeating():
    fields = {f["name"]: f for f in wsdl_reader.read_wsdl(WSDL)["CustomerMessage"]["fields"]}
    assert fields["IsActive"]["type"] == "BOOLEAN"
    assert fields["BirthDate"]["type"] == "DATE" and not fields["BirthDate"]["required"]
    assert [c["name"] for c in fields["Address"]["children"]] == ["Street", "City", "PostalCode", "Country"]
    # Country uses a restricted simple type and is read as the type it restricts.
    assert fields["Address"]["children"][3]["type"] == "STRING"
    contact = fields["Contacts"]["children"][0]
    assert contact["name"] == "Contact" and contact["repeated"]


def test_extension_puts_base_fields_first():
    names = [f["name"] for f in wsdl_reader.read_wsdl(WSDL)["PaymentMessage"]["fields"]]
    assert names == ["PaymentId", "ContractId", "Amount", "PaidOn", "Header"]


def test_schema_ddl():
    ddl = spark_sql.schema_ddl(wsdl_reader.read_wsdl(WSDL)["CustomerMessage"]["fields"])
    assert "`Contacts` STRUCT<`Contact`: ARRAY<STRUCT<`Kind`: STRING, `Value`: STRING>>>" in ddl
    assert "`BirthDate` DATE" in ddl


def test_unknown_type_fails_loudly(tmp_path):
    path = schema_file(
        tmp_path,
        '<xsd:element name="Msg"><xsd:complexType><xsd:sequence>'
        '<xsd:element name="A" type="tns:Missing"/></xsd:sequence></xsd:complexType></xsd:element>',
    )
    with pytest.raises(ValueError, match="unknown type"):
        wsdl_reader.read_wsdl(path)


def test_recursive_type_fails_loudly(tmp_path):
    path = schema_file(
        tmp_path,
        '<xsd:complexType name="Node"><xsd:sequence>'
        '<xsd:element name="Child" type="Node" minOccurs="0"/></xsd:sequence></xsd:complexType>'
        '<xsd:element name="Msg" type="Node"/>',
    )
    with pytest.raises(ValueError, match="nested more than"):
        wsdl_reader.read_wsdl(path)


def test_attributes_are_ignored_with_a_warning(tmp_path):
    path = schema_file(
        tmp_path,
        '<xsd:element name="Msg"><xsd:complexType><xsd:sequence>'
        '<xsd:element name="A" type="xsd:string"/></xsd:sequence>'
        '<xsd:attribute name="Version" type="xsd:string"/></xsd:complexType></xsd:element>',
    )
    assert any("Version" in w for w in wsdl_reader.read_wsdl(path)["Msg"]["warnings"])


def test_imported_schema_file_is_followed(tmp_path):
    (tmp_path / "types.xsd").write_text(
        f'{XSD_HEADER}<xsd:complexType name="T"><xsd:sequence>'
        '<xsd:element name="X" type="xsd:int"/></xsd:sequence></xsd:complexType></xsd:schema>'
    )
    main = tmp_path / "main.xsd"
    main.write_text(
        f'{XSD_HEADER}<xsd:import schemaLocation="types.xsd"/><xsd:element name="Msg" type="T"/></xsd:schema>'
    )
    assert wsdl_reader.read_wsdl(main)["Msg"]["fields"][0]["type"] == "INT"


# --- entities.yml: checks and columns -------------------------------------------------------


def config_file(tmp_path, entities, extra=""):
    """Writes an entities.yml. `entities` is YAML text that goes under `entities:`."""
    path = tmp_path / "entities.yml"
    path.write_text(f"{MESSAGES}\n{extra}\nentities:\n{entities}")
    return path


MESSAGES = """\
messages:
  CustomerMessage: {key: CustomerId, order_by: [Header/LastChangedDate]}
  ContractMessage: {key: ContractId, order_by: [ContractId]}
  PaymentMessage: {key: PaymentId, order_by: [PaymentId]}
  Msg: {key: K, order_by: [K]}
"""


BASE = f"    wsdl: {SYNTHETIC}\n    message: CustomerMessage\n    row_key: [CustomerId]\n"  # an entity without a group (group is required)
CUSTOMER = BASE + "    group: crm\n"


def load(tmp_path, entities, extra=""):
    return config.load_config(config_file(tmp_path, entities, extra))


def column_names(entity):
    return [name for name, _ in entity["columns"]]


def test_whole_message_entity_flattens_single_values_and_skips_lists(tmp_path):
    _, messages, entities = load(tmp_path, f"  customer:\n{CUSTOMER}")
    names = column_names(entities["customer"])
    assert "Address_Street" in names and "Header_LastChangedDate" in names and "CustomerId" in names
    assert not any(n.startswith("Contacts") for n in names)  # the list is an entity of its own
    assert names[-2:] == ["_source_file", "_ingested_at"]
    assert entities["customer"]["explode"] is None
    assert list(messages.values())[0]["table"] == "customer"  # CustomerMessage -> customer


def test_list_entity_explodes_and_carries_message_columns(tmp_path):
    _, _, entities = load(
        tmp_path,
        f"  customer_contact:\n{CUSTOMER}    path: Contacts/Contact\n",
        extra="defaults:\n  carry: [CustomerId, Header/LastChangedDate]",
    )
    entity = entities["customer_contact"]
    assert entity["explode"] == ["Contacts", "Contact"]
    assert entity["columns"][:4] == [
        ("CustomerId", "`CustomerId`"),
        ("Header_LastChangedDate", "`Header`.`LastChangedDate`"),
        ("Kind", "_row.`Kind`"),
        ("Value", "_row.`Value`"),
    ]


def test_struct_entity_is_one_row_per_message(tmp_path):
    _, _, entities = load(tmp_path, f"  customer_address:\n{CUSTOMER}    path: Address\n    carry: [CustomerId]\n")
    entity = entities["customer_address"]
    assert entity["explode"] is None
    assert ("Street", "`Address`.`Street`") in entity["columns"]
    assert entity["columns"][0] == ("CustomerId", "`CustomerId`")


def test_explicit_columns_use_paths_and_expressions(tmp_path):
    _, _, entities = load(
        tmp_path,
        f"""  customer_contact:
{CUSTOMER}    path: Contacts/Contact
    columns:
      CustomerId: CustomerId
      Kind: Contacts/Contact/Kind
      IsEmail: {{expr: "_row.Kind = 'Email'"}}
""",
    )
    assert entities["customer_contact"]["columns"][:3] == [
        ("CustomerId", "`CustomerId`"),
        ("Kind", "_row.`Kind`"),
        ("IsEmail", "_row.Kind = 'Email'"),
    ]


@pytest.mark.parametrize(
    "entity, message",
    [
        (f"  e:\n    wsdl: {SYNTHETIC}\n    message: NoSuchMessage\n", "not a top-level element"),
        (f"  e:\n{CUSTOMER}    path: Nope\n", "is not there"),
        (f"  e:\n{CUSTOMER}    path: CustomerId\n", "plain value"),
        (f"  e:\n{CUSTOMER}    columns:\n      X: Contacts/Contact/Kind\n", "repeating element"),
        (f"  e:\n{CUSTOMER}    columns:\n      X: Address\n", "contains elements"),
        (f"  e:\n{CUSTOMER}    columns:\n      X: Nope\n", "is not there"),
        (f"  e:\n{CUSTOMER}    columns:\n      'bad name': CustomerId\n", "not a valid column name"),
        (f"  Bad-Name:\n{CUSTOMER}", "snake_case"),
        ("  e:\n    message: CustomerMessage\n", "needs 'wsdl'"),
        (f"  e:\n{BASE}", "needs a 'group'"),
        (
            f"  e:\n{CUSTOMER}    expectations: [{{name: a, condition: 'x > 1', action: explode}}]\n",
            "action must be one of",
        ),
        (f"  e:\n{CUSTOMER}    expectations: [{{name: a, action: drop}}]\n", "needs a name and a condition"),
    ],
)
def test_config_errors_are_loud(tmp_path, entity, message):
    with pytest.raises(ValueError, match=message):
        load(tmp_path, entity)


@pytest.mark.parametrize(
    "messages, entity, message",
    [
        ("", CUSTOMER, "needs an entry under `messages`"),
        ("messages:\n  CustomerMessage: {key: CustomerId}\n", CUSTOMER, "'key' and an 'order_by'"),
        ("messages:\n  CustomerMessage: {key: Nope, order_by: [CustomerId]}\n", CUSTOMER, "is not there"),
        (MESSAGES, CUSTOMER.replace("    row_key: [CustomerId]\n", ""), "needs a 'row_key'"),
        (MESSAGES, CUSTOMER.replace("[CustomerId]", "[Nope]"), "unknown columns"),
        (MESSAGES, CUSTOMER + "    path: Contacts/Contact\n", "with the message key"),
    ],
)
def test_key_errors_are_loud(tmp_path, messages, entity, message):
    path = tmp_path / "entities.yml"
    path.write_text(f"{messages}entities:\n  e:\n{entity}")
    with pytest.raises(ValueError, match=message):
        config.load_config(path)


def test_list_inside_list_is_not_supported_yet(tmp_path):
    (tmp_path / "nested.xsd").write_text(
        f'{XSD_HEADER}<xsd:element name="Msg"><xsd:complexType><xsd:sequence>'
        '<xsd:element name="K" type="xsd:string"/>'
        '<xsd:element name="Outer" maxOccurs="unbounded"><xsd:complexType><xsd:sequence>'
        '<xsd:element name="Inner" maxOccurs="unbounded"><xsd:complexType><xsd:sequence>'
        '<xsd:element name="V" type="xsd:string"/></xsd:sequence></xsd:complexType></xsd:element>'
        "</xsd:sequence></xsd:complexType></xsd:element></xsd:sequence></xsd:complexType></xsd:element></xsd:schema>"
    )
    entity = f"  e:\n    wsdl: {tmp_path / 'nested.xsd'}\n    message: Msg\n    group: crm\n    path: Outer/Inner\n    carry: [K]\n    row_key: [K]\n"
    with pytest.raises(ValueError, match="lists inside lists"):
        load(tmp_path, entity)
    assert load(tmp_path, entity.replace("Outer/Inner", "Outer"))  # the outer list alone is fine


def test_entities_of_one_message_must_share_a_group(tmp_path):
    with pytest.raises(ValueError, match="share one pipeline"):
        load(tmp_path, f"  a:\n{BASE}    group: one\n  b:\n{BASE}    group: two\n")


def test_two_messages_with_the_same_bronze_name_are_an_error(tmp_path):
    other = tmp_path / "other.wsdl"
    other.write_text(WSDL.read_text())
    with pytest.raises(ValueError, match="would both use"):
        load(
            tmp_path,
            f"  a:\n{CUSTOMER}  b:\n    wsdl: {other}\n    message: CustomerMessage\n    group: crm\n    row_key: [CustomerId]\n",
        )


def test_group_without_entities_is_an_error(tmp_path):
    with pytest.raises(ValueError, match="groups without entities"):
        load(tmp_path, f"  a:\n{CUSTOMER}", extra="groups:\n  unused: {}")


def test_entities_from_two_wsdl_files(tmp_path):
    other = tmp_path / "other.wsdl"
    other.write_text(WSDL.read_text())
    _, messages, _ = load(
        tmp_path,
        f"  a:\n{CUSTOMER}  b:\n    wsdl: {other}\n    message: ContractMessage\n    group: crm\n    row_key: [ContractId]\n",
    )
    assert {m["wsdl"] for m in messages.values()} == {SYNTHETIC, str(other)}
    assert {m["table"] for m in messages.values()} == {"customer", "contract"}


# --- generated files ------------------------------------------------------------------------

SYNTHETIC_ENTITIES = f"""\
  customer:
{BASE}    group: crm
    expectations:
      - {{name: customer_id_present, condition: "CustomerId IS NOT NULL", action: drop}}
      - {{name: name_present, condition: "Name IS NOT NULL", action: warn}}
  customer_contact:
{BASE}    group: crm
    path: Contacts/Contact
    carry: [CustomerId]
  contract:
    wsdl: {SYNTHETIC}
    message: ContractMessage
    group: contracts
    row_key: [ContractId]
    expectations:
      - {{name: amount_not_negative, condition: "MonthlyAmount >= 0", action: fail}}
  payment:
    wsdl: {SYNTHETIC}
    message: PaymentMessage
    group: contracts
    row_key: [PaymentId]
"""


@pytest.fixture(scope="module")
def generated(tmp_path_factory):
    """Generates the SYNTHETIC entities into a temporary project folder (nothing in the repo changes)."""
    root = tmp_path_factory.mktemp("project")
    config_path = root / "entities.yml"
    config_path.write_text(f"{MESSAGES}\ngroups:\n  crm: {{}}\n  contracts: {{}}\nentities:\n{SYNTHETIC_ENTITIES}")
    groups, messages, entities = config.load_config(config_path)
    writer.write_outputs(groups, messages, entities, root=root)
    return root


def test_all_generated_python_is_valid(generated):
    sources = list((generated / "src" / "generated").glob("*/*.py"))
    assert len(sources) == 3 + 3 + 4  # Bronze and latest per message, one Silver per entity
    for source in sources:
        ast.parse(source.read_text(), filename=str(source))  # raises SyntaxError if a template is broken


def test_bronze_per_message_and_silver_per_entity(generated):
    folder = generated / "src" / "generated"
    for group, names in {
        "crm": ["bronze_customer", "latest_customer", "customer", "customer_contact"],
        "contracts": ["bronze_contract", "bronze_payment", "latest_contract", "latest_payment", "contract", "payment"],
    }.items():
        assert sorted(p.stem for p in (folder / group).glob("*.py")) == sorted(names)
    volumes = yaml.safe_load((generated / "resources" / "generated" / "volumes" / "crm_de.volumes.yml").read_text())
    assert set(volumes["resources"]["volumes"]) == {"landing_customer", "landing_contract", "landing_payment"}


def test_silver_code_has_expectations_columns_and_explode(generated):
    folder = generated / "src" / "generated"
    customer = (folder / "crm" / "customer.py").read_text()
    assert "@dp.expect_or_drop('customer_id_present', '_is_marker OR (CustomerId IS NOT NULL)')" in customer
    assert "@dp.expect('name_present', '_is_marker OR (Name IS NOT NULL)')" in customer
    assert "@dp.expect_or_drop('row_key_present'" in customer and 'alias("_row")' not in customer
    contact = (folder / "crm" / "customer_contact.py").read_text()
    assert "concat(array(NULL), coalesce(`Contacts`.`Contact`, array()))" in contact
    assert "('Kind', '_row.`Kind`')" in contact
    assert (
        "@dp.expect_or_fail('amount_not_negative', '_is_marker OR (MonthlyAmount >= 0)')"
        in (folder / "contracts" / "contract.py").read_text()
    )


def test_bronze_code_reads_the_volume_of_its_message(generated):
    bronze = (generated / "src" / "generated" / "crm" / "bronze_customer.py").read_text()
    assert "from_xml(CAST(content AS STRING)" in bronze and "rowTag" not in bronze
    assert "/customer/" in bronze and "`Contacts` STRUCT<" in bronze


def test_one_pipeline_and_one_job_per_group(generated):
    resources = generated / "resources" / "generated"
    for group in ("crm", "contracts"):
        pipeline_file = resources / "pipelines" / f"crm_de_{group}.pipeline.yml"
        pipeline = yaml.safe_load(pipeline_file.read_text())["resources"]["pipelines"][f"crm_de_{group}_pipeline"]
        assert "continuous" not in pipeline
        assert pipeline["environment"]["environment_version"] == "5"
        assert pipeline["libraries"][0]["glob"]["include"] == f"../../../src/generated/{group}/**"
        job_file = resources / "jobs" / f"crm_de_{group}.job.yml"
        job = yaml.safe_load(job_file.read_text())["resources"]["jobs"][f"crm_de_{group}_job"]
        assert job["tasks"][0]["pipeline_task"]["pipeline_id"] == f"${{resources.pipelines.crm_de_{group}_pipeline.id}}"
        assert not {"schedule", "trigger", "continuous"} & set(job)  # run by hand for now


# --- the real entities.yml ------------------------------------------------------------------


def test_real_entities_generate_valid_files(tmp_path):
    groups, messages, entities = config.load_config(ROOT / "entities.yml")
    writer.write_outputs(groups, messages, entities, root=tmp_path)
    for source in (tmp_path / "src" / "generated").glob("*/*.py"):
        ast.parse(source.read_text(), filename=str(source))
    assert set(entities) == {
        "business_partner",
        "business_partner_header",
        "business_partner_address",
        "business_partner_external_identifier",
        "partner_relation",
    }
    assert len(messages) == 2
    assert {e["group"] for e in entities.values()} == {"business_partner", "partner_relation"}
    assert len({m["wsdl"] for m in messages.values()}) == 2  # two WSDL files
    assert len({m["namespace"] for m in messages.values()}) == 2  # each message keeps its own namespace
    address = dict(entities["business_partner_address"]["columns"])
    assert (
        address["ValidFrom"] == "_row.`ValidityPeriod`.`FromDate`"
        and address["BusinessPartnerId"] == "`BusinessPartnerId`"
    )


# --- schema inferred from the POC samples ---------------------------------------------------


def write_xml(folder, name, body):
    path = folder / name
    path.write_text(f'<n0:Msg xmlns:n0="http://example.invalid/ns">{body}</n0:Msg>')
    return path


def infer_fields(tmp_path, *bodies):
    samples = [write_xml(tmp_path, f"s{i}.xml", body) for i, body in enumerate(bodies)]
    files, _ = infer_xsd.infer(samples)
    assert list(files) == ["Msg"]
    wsdl_file = tmp_path / "inferred.wsdl"
    wsdl_file.write_text(files["Msg"])
    return {f["name"]: f for f in wsdl_reader.read_wsdl(wsdl_file)["Msg"]["fields"]}


def test_inference_types_keep_ids_as_strings(tmp_path):
    fields = infer_fields(
        tmp_path,
        "<Id>0183464270</Id><Counter>000000003</Counter><Day>2022-02-01</Day>"
        "<Flag>true</Flag><Time>13:00:22</Time><Nothing/>",
    )
    assert fields["Id"]["type"] == "STRING" and fields["Counter"]["type"] == "STRING"  # leading zeros survive
    assert fields["Day"]["type"] == "DATE" and fields["Flag"]["type"] == "BOOLEAN"
    assert fields["Time"]["type"] == "STRING" and fields["Nothing"]["type"] == "STRING"


def test_inference_repeating_and_plural_wrappers(tmp_path):
    fields = infer_fields(
        tmp_path,
        "<Roles><Role><Type>A</Type></Role></Roles>"
        "<Items><Item>1</Item><Item>2</Item></Items><Header><Flag>true</Flag></Header>",
    )
    assert fields["Roles"]["children"][0]["repeated"]  # plural wrapper with one child: a list although seen once
    assert fields["Items"]["children"][0]["repeated"]  # seen twice
    assert not fields["Header"]["children"][0]["repeated"]  # single child that is not a plural wrapper


def test_inference_required_means_present_in_every_sample(tmp_path):
    fields = infer_fields(tmp_path, "<A>x</A><B>y</B>", "<A>x</A>")
    assert fields["A"]["required"] and not fields["B"]["required"]


def test_inference_ignores_the_empty_value_when_typing(tmp_path):
    assert infer_fields(tmp_path, "<Day>2022-02-01</Day>", "<Day/>")["Day"]["type"] == "DATE"


def test_inference_writes_one_wsdl_per_message():
    files, _ = infer_xsd.infer(sorted((ROOT / "samples" / "xml").glob("*.xml")))
    assert set(files) == {"BusinessPartnerMessage", "BuPaRelationsMessage"}


def test_committed_inferred_wsdls_are_up_to_date():
    """If this fails, run `python src/infer_xsd.py` (samples/xml changed or the rules did)."""
    files, _ = infer_xsd.infer(sorted((ROOT / "samples" / "xml").glob("*.xml")))
    for name, text in files.items():
        assert (ROOT / "wsdl" / f"INFERRED_{name}.wsdl").read_text() == text


def test_inferred_schema_of_the_real_samples():
    relations = wsdl_reader.read_wsdl(ROOT / "wsdl" / "INFERRED_BuPaRelationsMessage.wsdl")["BuPaRelationsMessage"]
    fields = {f["name"]: f for f in relations["fields"]}
    assert fields["ExternalIdentifiers"]["children"][0]["repeated"]
    assert fields["Relations"]["children"][0]["repeated"]
    assert fields["BusinessPartnerId"]["type"] == "STRING"
    assert fields["LastChangedDate"]["type"] == "DATE"
    partner = wsdl_reader.read_wsdl(ROOT / "wsdl" / "INFERRED_BusinessPartnerMessage.wsdl")["BusinessPartnerMessage"]
    assert partner["namespace"] != relations["namespace"]


# --- synthetic sample data ------------------------------------------------------------------

NAMESPACE = "http://example.invalid/crm/asynchronous"


def message(element, seed=1, **options):
    fields = wsdl_reader.read_wsdl(WSDL)[element]["fields"]
    return make_samples.make_message(element, fields, NAMESPACE, random.Random(seed), **options)


def test_optional_elements_can_be_all_in_or_all_out():
    fields = wsdl_reader.read_wsdl(WSDL)["CustomerMessage"]["fields"]
    minimal = ET.fromstring(message("CustomerMessage", optional_chance=0))
    full = ET.fromstring(message("CustomerMessage", optional_chance=1))
    assert minimal.tag == f"{{{NAMESPACE}}}CustomerMessage"
    assert [c.tag for c in minimal] == ["CustomerId", "Name", "IsActive", "Header"]
    assert [c.tag for c in full] == [f["name"] for f in fields]
    assert 1 <= len(full.findall("Contacts/Contact")) <= 3  # repeating elements appear a few times


def test_same_seed_gives_the_same_message_and_another_seed_does_not():
    assert message("CustomerMessage", seed=7) == message("CustomerMessage", seed=7)
    assert message("CustomerMessage", seed=7) != message("CustomerMessage", seed=8)


def test_values_fit_their_types():
    root = ET.fromstring(message("ContractMessage", optional_chance=1))
    date.fromisoformat(root.findtext("StartDate"))
    datetime.strptime(root.findtext("SignedAt"), "%Y-%m-%dT%H:%M:%S")
    float(root.findtext("MonthlyAmount"))
    int(root.findtext("TermMonths"))


def test_ids_differ_between_messages():
    ids = {ET.fromstring(message("CustomerMessage", seed=n)).findtext("CustomerId") for n in range(50)}
    assert len(ids) == 50


def test_invalid_message_misses_one_required_element():
    required = {"CustomerId", "Name", "IsActive", "Header"}
    for seed in range(20):
        present = {c.tag for c in ET.fromstring(message("CustomerMessage", seed=seed, optional_chance=0, invalid=True))}
        assert len(required - present) == 1


def test_write_batch_writes_valid_uniquely_named_files_per_message(tmp_path):
    messages = make_samples.load_messages()
    for m in messages:
        (tmp_path / m["table"]).mkdir()
    written = make_samples.write_batch(
        messages, lambda table: tmp_path / table, files_per_message=3, invalid_fraction=0.0, rng=random.Random(1)
    )
    files = list(tmp_path.glob("*/*"))
    assert written == len(files) == 3 * len(messages)
    assert len({f.name for f in files}) == len(files)
    assert all(f.suffix == ".xml" and not f.name.startswith(".") for f in files)  # no temporary files left
    for f in files:
        ET.parse(f)  # raises if the file is not valid XML
    assert all(f.name.startswith(f.parent.name + "_") for f in files)


# --- sample data job ------------------------------------------------------------------------


def test_job_parameters_match_the_notebook_widgets():
    notebook = (ROOT / "src" / "samples_generator" / "generate_sample_data.py").read_text()
    ast.parse(notebook)  # Databricks source format is plain Python
    widgets = set(re.findall(r'dbutils\.widgets\.text\("(\w+)"', notebook))
    job = yaml.safe_load((ROOT / "resources" / "crm_de_sample_data.job.yml").read_text())
    parameters = {p["name"] for p in job["resources"]["jobs"]["sample_data"]["parameters"]}
    assert widgets == parameters
