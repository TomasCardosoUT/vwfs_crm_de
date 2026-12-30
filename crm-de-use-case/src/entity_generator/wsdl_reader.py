"""Reads a WSDL and describes every message (fields, types, nesting) as plain dicts."""

import xml.etree.ElementTree as ET
from pathlib import Path

XSD = "{http://www.w3.org/2001/XMLSchema}"

# XSD built-in type -> Spark SQL type. Anything not listed here (time, anyURI, base64Binary, ...)
# is read as STRING, which is the safe choice.
SPARK_TYPES = {
    "string": "STRING",
    "normalizedString": "STRING",
    "token": "STRING",
    "date": "DATE",
    "dateTime": "TIMESTAMP",
    "boolean": "BOOLEAN",
    "int": "INT",
    "integer": "BIGINT",
    "long": "BIGINT",
    "short": "INT",
    "decimal": "DECIMAL(38,10)",  # precision is not in the WSDL; wide on purpose
    "double": "DOUBLE",
    "float": "FLOAT",
}
MAX_DEPTH = 30  # protects against types that contain themselves
# Other XSD built-ins that are read as STRING. Listed so a typo in a type name still fails loudly.
BUILT_IN_OTHER = {
    "time",
    "anyURI",
    "base64Binary",
    "hexBinary",
    "anyType",
    "language",
    "ID",
    "IDREF",
    "gYear",
    "gYearMonth",
    "duration",
    "unsignedInt",
    "unsignedLong",
    "unsignedShort",
    "nonNegativeInteger",
    "positiveInteger",
    "negativeInteger",
    "nonPositiveInteger",
    "byte",
}


def read_wsdl(path):
    """Returns {element name: {"fields": [...], "warnings": [...], "namespace": ...}} for every top-level element.

    A field is {"name", "type", "children", "required", "repeated"}. "type" is a Spark SQL type
    for a plain value. "children" is a list of fields for an element that contains elements.
    Exactly one of the two is set.
    """
    schemas = []
    load_schemas(Path(path), schemas, seen=set())

    index = {"element": {}, "complex": {}, "simple": {}}
    namespaces = {}  # top-level element name -> target namespace of the schema that declares it
    for schema in schemas:
        for node in schema:
            kind = {"element": "element", "complexType": "complex", "simpleType": "simple"}.get(local(node.tag))
            if kind and node.get("name"):
                # Types are looked up by their local name. Two types with the same name in
                # different namespaces would collide; the first one wins.
                index[kind].setdefault(node.get("name"), node)
                if kind == "element":
                    namespaces.setdefault(node.get("name"), schema.get("targetNamespace", ""))

    result = {}
    for name, element in index["element"].items():
        warnings = []
        field = read_element(element, index, warnings, depth=0, in_choice=False)
        result[name] = {"fields": field["children"] or [], "warnings": warnings, "namespace": namespaces[name]}
        if field["children"] is None:
            raise ValueError(f"WSDL element '{name}' has no child elements, so it cannot be an entity")
    return result


def load_schemas(path, schemas, seen):
    """Collects every xsd:schema of the WSDL, following imports/includes that are local files."""
    path = path.resolve()
    if path in seen:
        return
    seen.add(path)
    root = ET.parse(path).getroot()
    found = [root] if root.tag == XSD + "schema" else list(root.iter(XSD + "schema"))
    for schema in found:
        schemas.append(schema)
        for node in schema:
            if local(node.tag) in ("import", "include") and node.get("schemaLocation"):
                target = path.parent / node.get("schemaLocation")
                if not target.exists():
                    raise FileNotFoundError(
                        f"{path.name} imports {node.get('schemaLocation')}, which is not next to it"
                    )
                load_schemas(target, schemas, seen)


def local(name):
    """'{namespace}tag' -> 'tag', and 'prefix:name' -> 'name'."""
    return name.rsplit("}", 1)[-1].rsplit(":", 1)[-1]


def read_element(element, index, warnings, depth, in_choice):
    if depth > MAX_DEPTH:
        raise ValueError(f"element '{element.get('name')}' is nested more than {MAX_DEPTH} levels (recursive type?)")

    if element.get("ref"):  # <element ref="tns:Other"/> points to a top-level element
        target = index["element"].get(local(element.get("ref")))
        if target is None:
            raise ValueError(f"unknown element reference '{element.get('ref')}'")
        field = read_element(target, index, warnings, depth + 1, in_choice)
        field["required"] = field["required"] and element.get("minOccurs", "1") != "0"
        field["repeated"] = is_repeated(element) or field["repeated"]
        return field

    field = {
        "name": element.get("name"),
        "type": None,
        "children": None,
        "required": element.get("minOccurs", "1") != "0" and not in_choice,
        "repeated": is_repeated(element),
    }

    # Where is the type: a type="..." attribute, or a complexType/simpleType written inline?
    type_name = element.get("type")
    complex_type = None
    if type_name:
        base = local(type_name)
        if base in index["complex"]:
            complex_type = index["complex"][base]
        elif base in index["simple"]:
            field["type"] = simple_type(index["simple"][base], index)
        elif type_name.split(":")[0] in ("xsd", "xs") or base in SPARK_TYPES or base in BUILT_IN_OTHER:
            field["type"] = SPARK_TYPES.get(base, "STRING")
        else:
            raise ValueError(f"element '{field['name']}' uses the unknown type '{type_name}'")
    else:
        complex_type = element.find(XSD + "complexType")
        inline_simple = element.find(XSD + "simpleType")
        if inline_simple is not None:
            field["type"] = simple_type(inline_simple, index)
        elif complex_type is None:
            field["type"] = "STRING"  # <element name="x"/> without a type is anyType

    if complex_type is not None:
        children, text_type = read_complex(complex_type, index, warnings, depth + 1)
        if children:
            field["children"] = children
        elif text_type:
            field["type"] = text_type  # text with attributes only: keep the text
        else:
            warnings.append(f"'{field['name']}' is an empty complex type, read as STRING")
            field["type"] = "STRING"
    return field


def is_repeated(element):
    return element.get("maxOccurs", "1") == "unbounded" or int(element.get("maxOccurs", "1")) > 1


def simple_type(node, index):
    """A named or inline simpleType is read as the built-in type it restricts."""
    restriction = node.find(XSD + "restriction")
    if restriction is None:  # list or union: not supported, read as text
        return "STRING"
    base = local(restriction.get("base", "string"))
    if base in index["simple"]:
        return simple_type(index["simple"][base], index)
    return SPARK_TYPES.get(base, "STRING")


def read_complex(complex_type, index, warnings, depth):
    """Returns (child fields, text type). The text type is only set for simpleContent."""
    children = []
    text_type = None
    for node in complex_type:
        tag = local(node.tag)
        if tag in ("sequence", "all", "choice"):
            children += read_group(node, index, warnings, depth, in_choice=(tag == "choice"))
        elif tag == "complexContent":
            extension = node.find(XSD + "extension")
            if extension is None:
                raise ValueError("complexContent with restriction is not supported")
            base_name = local(extension.get("base"))
            if base_name not in index["complex"]:
                raise ValueError(f"extension base '{extension.get('base')}' is not a complex type in the WSDL")
            base_children, _ = read_complex(index["complex"][base_name], index, warnings, depth + 1)
            own_children, _ = read_complex(extension, index, warnings, depth + 1)
            children += base_children + own_children
        elif tag == "simpleContent":
            extension = node.find(XSD + "extension")
            text_type = SPARK_TYPES.get(local(extension.get("base", "string")), "STRING")
            if extension.findall(XSD + "attribute"):
                warnings.append("attributes on a text element are ignored")
        elif tag == "attribute":
            warnings.append(f"attribute '{node.get('name')}' is ignored (attributes are not supported yet)")
    return children, text_type


def read_group(group, index, warnings, depth, in_choice):
    fields = []
    for node in group:
        tag = local(node.tag)
        if tag == "element":
            fields.append(read_element(node, index, warnings, depth + 1, in_choice))
        elif tag in ("sequence", "all", "choice"):
            fields += read_group(node, index, warnings, depth + 1, in_choice or tag == "choice")
    return fields
