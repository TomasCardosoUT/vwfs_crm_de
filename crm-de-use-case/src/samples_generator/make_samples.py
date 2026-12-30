"""Builds invented XML messages from the WSDLs and writes them to folders.

Used by the notebook of the sample data job (generate_sample_data.py, next to this file), which writes into the landing
volumes, and by the tests.

Every value is made up and random (but reproducible with a seed). There are no real samples yet, so
these only prove the pipeline mechanics, never the real format.
"""

import os
import uuid
import xml.etree.ElementTree as ET
from datetime import date, datetime, timedelta

from config import ROOT, load_config


def load_messages():
    """Reads entities.yml and the WSDLs. Returns the message types (one landing volume each) as a list."""
    _, messages, _ = load_config(ROOT / "entities.yml")
    return list(messages.values())


def write_batch(messages, folder_of, files_per_message, invalid_fraction, rng):
    """Writes `files_per_message` files for every message type. folder_of(table) gives the target folder
    (the landing volume of the message), which must exist. Returns the number of files written.

    A file is written under a hidden temporary name and then renamed, so a reader (Auto Loader) never
    picks up a half-written file.
    """
    stamp = datetime.now().strftime("%Y%m%dT%H%M%S")
    written = 0
    for message in messages:
        for _ in range(files_per_message):
            text = make_message(
                message["element"],
                message["fields"],
                message["namespace"],
                rng,
                invalid=rng.random() < invalid_fraction,
            )
            name = f"{message['table']}_{stamp}_{uuid.UUID(int=rng.getrandbits(128))}.xml"
            folder = folder_of(message["table"])
            temporary = folder / f".{name}.tmp"
            temporary.write_text(text)
            os.replace(temporary, folder / name)
            written += 1
    return written


def make_message(element, fields, namespace, rng, optional_chance=0.5, invalid=False):
    """One message as XML text. The root element carries a namespace prefix like SAP messages do.

    optional_chance: 1 fills every optional element, 0 leaves them all out.
    invalid: leaves out one random required element, so the data quality expectations have something to catch.
    """
    root = ET.Element(f"{{{namespace}}}{element}")
    skip = None
    required = [f["name"] for f in fields if f["required"]]
    if invalid and required:
        skip = rng.choice(required)
    add_fields(root, fields, rng, optional_chance, skip)
    ET.register_namespace("n0", namespace)
    ET.indent(root)
    return '<?xml version="1.0" encoding="utf-8"?>\n' + ET.tostring(root, encoding="unicode") + "\n"


def add_fields(parent, fields, rng, optional_chance, skip=None):
    """Adds the elements of `fields` below `parent`. `skip` is the name of one element to leave out."""
    for field in fields:
        if field["name"] == skip:
            continue
        if not field["required"] and rng.random() >= optional_chance:
            continue
        for _ in range(rng.randint(1, 3) if field["repeated"] else 1):
            node = ET.SubElement(parent, field["name"])
            if field["children"] is None:
                node.text = make_value(field, rng)
            else:
                add_fields(node, field["children"], rng, optional_chance)


def make_value(field, rng):
    """One made-up value for a plain field, by its Spark type (see wsdl_reader.SPARK_TYPES)."""
    kind = field["type"]
    if kind == "DATE":
        return (date(2020, 1, 1) + timedelta(days=rng.randrange(2000))).isoformat()
    if kind == "TIMESTAMP":
        return (datetime(2020, 1, 1) + timedelta(seconds=rng.randrange(200_000_000))).strftime("%Y-%m-%dT%H:%M:%S")
    if kind == "BOOLEAN":
        return rng.choice(["true", "false"])
    if kind in ("INT", "BIGINT"):
        return str(rng.randrange(1, 120 if kind == "INT" else 10**10))
    if kind.startswith("DECIMAL") or kind in ("DOUBLE", "FLOAT"):
        return f"{rng.uniform(1, 5000):.2f}"
    if field["name"].endswith("Time"):  # SAP sends the time of day as text, e.g. LastChangedTime 13:00:22
        return f"{rng.randrange(24):02d}:{rng.randrange(60):02d}:{rng.randrange(60):02d}"
    # STRING and anything else: unique enough to work as an id.
    return f"{field['name']}-{rng.getrandbits(40):010x}"
