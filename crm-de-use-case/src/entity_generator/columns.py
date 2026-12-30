"""Works out the columns of an entity: which fields of the message, and their Spark SQL."""

import re

from spark_sql import sql_path


def resolve_path(fields, path, entity):
    """Follows an entity's path through the message. Returns the fields of the row and, for a repeating
    element, the path to explode. Path "." is the whole message."""
    parts = [p for p in path.strip("/").split("/") if p and p != "."]
    current, explode = fields, None
    for number, part in enumerate(parts):
        field = find(current, part, f"entity '{entity}', path '{path}'")
        if field["children"] is None:
            raise ValueError(
                f"entity '{entity}': '{part}' in path '{path}' is a plain value; "
                f"the path must end at an element that contains elements"
            )
        if field["repeated"]:
            if number != len(parts) - 1:
                raise ValueError(
                    f"entity '{entity}': path '{path}' passes the repeating element '{part}' and goes "
                    f"on; lists inside lists are not supported yet"
                )
            explode = parts
        current = field["children"]
    return {"parts": parts, "fields": current, "explode": explode}


def explicit_columns(spec, fields, row, entity):
    """columns: {target name: slash path from the message root | {expr: Spark SQL}}"""
    columns = []
    for target, source in spec.items():
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", target):
            raise ValueError(f"entity '{entity}': '{target}' is not a valid column name")
        if isinstance(source, dict) and set(source) == {"expr"}:
            columns.append((target, source["expr"]))
        elif isinstance(source, str):
            columns.append((target, source_sql(fields, source, row, entity)))
        else:
            raise ValueError(f"entity '{entity}', column '{target}': write a path, or {{expr: ...}}")
    return columns


def default_columns(fields, row, carry, entity):
    """No columns: in the entity's settings: every single-valued field below the path, named by its path.
    A child entity (not the whole message) also gets the `carry` columns from the message level."""
    columns = []
    if row["parts"]:
        columns = [(path.replace("/", "_"), source_sql(fields, path, {"explode": None}, entity)) for path in carry]
    taken = {name for name, _ in columns}
    for name, parts in flatten(row["fields"]):
        if name not in taken:
            columns.append((name, sql_path(row_prefix(row), parts)))
    return columns


def flatten(fields, parents=()):
    """Yields (column name, path below the row) for every single-valued field. Repeating elements are
    skipped: they are entities of their own."""
    for field in fields:
        if field["repeated"]:
            continue
        parts = parents + (field["name"],)
        if field["children"] is None:
            yield "_".join(parts), parts
        else:
            yield from flatten(field["children"], parts)


def row_prefix(row):
    return "_row" if row["explode"] else sql_path("", row["parts"])


def source_sql(fields, path, row, entity):
    """Spark SQL for a column given as a slash path from the message root, checked against the WSDL.
    Inside the entity's own repeating element the path is written from the row (_row)."""
    parts = path.strip("/").split("/")
    current = fields
    for number, part in enumerate(parts):
        field = find(current, part, f"entity '{entity}', column path '{path}'")
        own_list = row["explode"] and parts[: number + 1] == row["explode"]
        if field["repeated"] and not own_list:
            raise ValueError(
                f"entity '{entity}': column path '{path}' passes the repeating element '{part}', "
                f"which is not the entity's own list"
            )
        if number < len(parts) - 1:
            if field["children"] is None:
                raise ValueError(f"entity '{entity}': '{part}' in column path '{path}' is a plain value")
            current = field["children"]
        elif field["children"] is not None:
            raise ValueError(
                f"entity '{entity}': column path '{path}' ends at an element that contains elements; name a plain value"
            )
    if row["explode"] and parts[: len(row["explode"])] == row["explode"]:
        return sql_path("_row", parts[len(row["explode"]) :])
    return sql_path("", parts)


def find(fields, name, where):
    for field in fields:
        if field["name"] == name:
            return field
    raise ValueError(f"{where}: '{name}' is not there (available: {', '.join(f['name'] for f in fields)})")
