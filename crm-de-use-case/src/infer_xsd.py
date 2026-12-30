"""Infers a schema from sample XML files. Run from the project root, without arguments:  python src/infer_xsd.py

Reads samples/xml/*.xml and writes one file per message type, wsdl/INFERRED_<MessageName>.wsdl, in the
shape generate.py reads (a WSDL whose <types> holds the XSD of that message). Only the <types> part
exists: it is NOT the real WSDL. Delete the outputs and point entities.yml at the real WSDLs as soon as
they are available.

What one sample can and cannot tell us, so what the rules below do:
  - Structure and names: exact.
  - Repeating: an element that occurs more than once under the same parent is repeating. So is the only
    child of a plural wrapper, following the SAP naming pattern (Addresses/Address, Roles/Role,
    Entries/Entry), even when a sample has just one. Anything else that occurs once in every sample
    looks single, even if it can repeat (a wrong guess shows up as values in the rescued data
    column, not as a failure).
  - Required or optional: an element is required if it appears in every sample, optional if it is
    missing from one. With few samples this overstates what is required. It does not affect the
    pipeline (all columns are nullable): it only decides which elements the invented sample data
    always includes. Real data quality rules belong in the expectations in entities.yml.
  - Types: only dates (YYYY-MM-DD) and booleans (true/false) are recognised. Everything else is a
    string, including numbers, because IDs and counters keep their leading zeros (0183464270).
  - Several samples of the same message type are merged, so more samples improve the result.
Assumed: no XML attributes and no mixed text-and-element content. Either one prints a warning.
"""

import xml.etree.ElementTree as ET
from collections import Counter
from datetime import date
from pathlib import Path

ROOT = Path(__file__).parents[1]  # the project folder
XSD = "{http://www.w3.org/2001/XMLSchema}"
WSDL = "{http://schemas.xmlsoap.org/wsdl/}"

HEADER = """\
<!--
  INFERRED from the XML samples in samples/xml/ by infer_xsd.py. This is NOT the real WSDL.
  Only the <types> part exists, and it is a guess: an element is "required" if it is in every sample,
  repeating elements are only those that repeat inside a sample (or are plural wrappers), and only dates
  and booleans are typed (the rest is string).
  Do not edit by hand (rerun infer_xsd.py). Replace it with the real WSDL when it is available.
-->
"""


def infer(samples):
    """Returns ({message name: text of its WSDL file}, warnings) for a list of sample files."""
    messages = {}  # root element name -> {"namespace": ..., "node": ...}
    warnings = []
    for path in samples:
        root = ET.parse(path).getroot()
        name = local(root.tag)
        namespace = root.tag[1:].split("}")[0] if root.tag.startswith("{") else ""
        message = messages.setdefault(name, {"namespace": namespace, "node": new_node()})
        if message["namespace"] != namespace:
            raise ValueError(f"{path.name}: namespace {namespace} differs from the earlier samples of {name}")
        merge(message["node"], root, warnings)

    ET.register_namespace("xsd", XSD[1:-1])
    ET.register_namespace("wsdl", WSDL[1:-1])
    files = {}
    for name, message in messages.items():
        definitions = ET.Element(WSDL + "definitions")
        types = ET.SubElement(definitions, WSDL + "types")
        schema = ET.SubElement(
            types, XSD + "schema", targetNamespace=message["namespace"], elementFormDefault="unqualified"
        )
        add_element(schema, name, message["node"])
        ET.indent(definitions)
        files[name] = (
            '<?xml version="1.0" encoding="utf-8"?>\n' + HEADER + ET.tostring(definitions, encoding="unicode") + "\n"
        )
    return files, sorted(set(warnings))


def local(tag):
    return tag.rsplit("}", 1)[-1]


def new_node():
    # instances: how often this element was merged. parents_with: in how many of its parent's instances it appeared.
    return {"children": {}, "repeated": False, "values": [], "instances": 0, "parents_with": 0}


def merge(node, element, warnings):
    """Adds one sample element, and everything below it, to the description `node`."""
    if element.attrib:
        warnings.append(f"attributes on <{local(element.tag)}> are ignored")
    if len(element) and (element.text or "").strip():
        warnings.append(f"<{local(element.tag)}> mixes text and elements; the text is ignored")
    node["instances"] += 1
    counts = Counter(local(child.tag) for child in element)
    for name in counts:
        node["children"].setdefault(name, new_node())["parents_with"] += 1
    for child in element:
        name = local(child.tag)
        entry = node["children"].setdefault(name, new_node())
        if counts[name] > 1:
            entry["repeated"] = True
        merge(entry, child, warnings)
    if len(element) == 0:
        node["values"].append((element.text or "").strip())


def add_element(parent, name, node, required=True):
    element = ET.SubElement(parent, XSD + "element", name=name)
    if not required:
        element.set("minOccurs", "0")
    if node["repeated"]:
        element.set("maxOccurs", "unbounded")
    if node["children"]:
        sequence = ET.SubElement(ET.SubElement(element, XSD + "complexType"), XSD + "sequence")
        for child_name, child in node["children"].items():
            if len(node["children"]) == 1 and is_list_wrapper(name, child_name):
                child["repeated"] = True
            add_element(sequence, child_name, child, required=child["parents_with"] == node["instances"])
    else:
        element.set("type", leaf_type(node["values"]))


def is_list_wrapper(wrapper, child):
    """True for names like Addresses/Address, Boxes/Box, Entries/Entry (the SAP wrapper pattern)."""
    if child.endswith("y") and wrapper == child[:-1] + "ies":
        return True
    return wrapper in (child + "s", child + "es")


def leaf_type(values):
    """xsd type of a plain element, from every value seen for it. Empty values are ignored."""
    filled = [v for v in values if v]
    if filled and all(is_date(v) for v in filled):
        return "xsd:date"
    if filled and all(v in ("true", "false") for v in filled):
        return "xsd:boolean"
    return "xsd:string"


def is_date(text):
    try:
        date.fromisoformat(text)
        return len(text) == 10
    except ValueError:
        return False


def main():
    samples = sorted((ROOT / "samples" / "xml").glob("*.xml"))
    if not samples:
        raise FileNotFoundError("no XML files in samples/xml/")
    files, warnings = infer(samples)
    for name, text in files.items():
        target = ROOT / "wsdl" / f"INFERRED_{name}.wsdl"
        target.write_text(text)
        print(f"Wrote {target.relative_to(ROOT)}")
    for warning in warnings:
        print(f"  warning: {warning}")


if __name__ == "__main__":
    main()
