"""Convert the XML samples in samples/xml/ to JSON in samples/json/.

The JSON mirrors the XML structure one to one:
- every element becomes a key; nested elements become nested objects;
- the root element is kept as the top-level key (namespace prefix dropped);
- list elements are always arrays, even with a single item. A child is a list
  if it repeats under its parent, or if the parent is its plural
  (e.g. Roles/Role, Addresses/Address, Entries/Entry), or it is listed in
  EXTRA_LIST_ELEMENTS (irregular plurals). Check this list when adding samples;
- all leaf values stay strings (XML is untyped; IDs keep leading zeros);
- empty elements become null;
- namespace declarations are dropped; any other attributes become "@name" keys.

These are synthetic samples until real SAP JSON samples exist.

Usage: python samples/xml_to_json.py
"""

import json
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path

SAMPLES_DIR = Path(__file__).resolve().parent
XML_DIR = SAMPLES_DIR / "xml"
JSON_DIR = SAMPLES_DIR / "json"

# List elements whose wrapper is an irregular plural, so is_plural_of() cannot detect them.
EXTRA_LIST_ELEMENTS = {
    ("GroupsOfProfession", "ProfessionGroup"),
    ("IndustrySectors", "SectorOfIndustry"),
}


def local_name(tag: str) -> str:
    """Strip the '{namespace}' prefix ElementTree puts on qualified names."""
    return tag.rsplit("}", 1)[-1]


def is_plural_of(parent: str, child: str) -> bool:
    return parent in (child + "s", child + "es") or (child.endswith("y") and parent == child[:-1] + "ies")


def convert(element: ET.Element):
    children = list(element)
    attributes = {f"@{local_name(k)}": v for k, v in element.attrib.items()}

    if not children:
        text = (element.text or "").strip()
        value = text if text else None
        if attributes:
            return {**attributes, "#text": value}
        return value

    parent = local_name(element.tag)
    counts = Counter(local_name(child.tag) for child in children)
    result: dict = dict(attributes)
    for child in children:
        name = local_name(child.tag)
        value = convert(child)
        if counts[name] > 1 or is_plural_of(parent, name) or (parent, name) in EXTRA_LIST_ELEMENTS:
            result.setdefault(name, []).append(value)
        else:
            result[name] = value
    return result


def main() -> None:
    JSON_DIR.mkdir(exist_ok=True)
    xml_files = sorted(p for p in XML_DIR.iterdir() if p.suffix.lower() == ".xml")
    for xml_path in xml_files:
        root = ET.parse(xml_path).getroot()
        document = {local_name(root.tag): convert(root)}
        json_path = JSON_DIR / f"{xml_path.stem}.json"
        json_path.write_text(json.dumps(document, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print(f"{xml_path.relative_to(SAMPLES_DIR)} -> {json_path.relative_to(SAMPLES_DIR)}")


if __name__ == "__main__":
    main()
