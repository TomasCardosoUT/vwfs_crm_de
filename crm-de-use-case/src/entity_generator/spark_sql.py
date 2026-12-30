"""Builds Spark SQL text: the schema of a message and quoted field paths."""


def schema_ddl(fields):
    """The column list of a table, as a DDL string that Spark accepts for .schema(...)."""
    return ", ".join(f"`{f['name']}` {spark_type(f)}" for f in fields)


def spark_type(field):
    """Field -> Spark SQL type text, e.g. ARRAY<STRUCT<`a`: STRING>>."""
    if field["children"] is None:
        text = field["type"]
    else:
        text = "STRUCT<" + ", ".join(f"`{c['name']}`: {spark_type(c)}" for c in field["children"]) + ">"
    return f"ARRAY<{text}>" if field["repeated"] else text


def sql_path(prefix, parts):
    """Spark SQL for a nested field: `A`.`B`. The prefix is already SQL (empty, or _row for an exploded list)."""
    return ".".join(([prefix] if prefix else []) + [f"`{p}`" for p in parts])
