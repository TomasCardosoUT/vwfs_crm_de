"""Reads entities.yml, checks it against the WSDLs and works out what has to be generated."""

import re
from pathlib import Path

import yaml
from columns import default_columns, explicit_columns, resolve_path, source_sql
from spark_sql import sql_path
from wsdl_reader import read_wsdl

ROOT = Path(__file__).parents[2]  # the project folder
ACTIONS = {"warn": "expect", "drop": "expect_or_drop", "fail": "expect_or_fail"}
NAME = re.compile(r"[a-z][a-z0-9_]*")


def load_config(config_path, root=ROOT):
    """Returns (groups, messages, entities).

    messages: {(wsdl, element): {"table", "group", "wsdl", "element", "namespace", "fields", "warnings",
               "key", "order_by"}}, order_by = [Spark SQL]
    entities: {name: {"message", "group", "path", "columns", "row_key", "expectations"}},
              columns = [(name, Spark SQL)]
    """
    config = yaml.safe_load(Path(config_path).read_text())
    default_carry = (config.get("defaults") or {}).get("carry") or []
    groups = config.get("groups") or {}
    message_settings = config.get("messages") or {}
    wsdls = {}  # WSDL path -> what read_wsdl found, so each file is read once
    messages = {}
    entities = {}

    for name, settings in (config.get("entities") or {}).items():
        settings = settings or {}
        if not NAME.fullmatch(name):
            raise ValueError(f"entity name '{name}' must be lowercase snake_case (it is the table name)")
        for required in ("wsdl", "message"):
            if not settings.get(required):
                raise ValueError(f"entity '{name}' needs '{required}'")

        wsdl_path, element = settings["wsdl"], settings["message"]
        if wsdl_path not in wsdls:
            wsdls[wsdl_path] = read_wsdl(root / wsdl_path)
        if element not in wsdls[wsdl_path]:
            raise ValueError(
                f"entity '{name}': '{element}' is not a top-level element of {wsdl_path} "
                f"(found: {', '.join(sorted(wsdls[wsdl_path]))})"
            )

        group = settings.get("group")
        if not group:
            raise ValueError(f"entity '{name}' needs a 'group': the group is the pipeline it is generated into")
        if not NAME.fullmatch(group):
            raise ValueError(f"group name '{group}' of entity '{name}' must be lowercase snake_case")
        groups.setdefault(group, {})

        key = (wsdl_path, element)
        if key not in messages:
            messages[key] = {
                "table": re.sub(r"_message$", "", snake_case(element)),
                "group": group,
                "wsdl": wsdl_path,
                "element": element,
                **wsdls[wsdl_path][element],
            }
            messages[key]["key"], messages[key]["order_by"] = message_key(
                message_settings.get(element), messages[key]["fields"], element
            )
        message = messages[key]
        if message["group"] != group:
            raise ValueError(
                f"entity '{name}' is in group '{group}', but other entities of {element} are in "
                f"'{message['group']}': all entities of a message must share one pipeline"
            )

        row = resolve_path(message["fields"], settings.get("path") or ".", name)
        if settings.get("columns"):
            columns = explicit_columns(settings["columns"], message["fields"], row, name)
        else:
            columns = default_columns(message["fields"], row, settings.get("carry", default_carry), name)
        columns += [("_source_file", "`_source_file`"), ("_ingested_at", "`_ingested_at`")]  # added by Bronze

        # The MERGE needs the message key on every row: it is how rows that left a message are found.
        key_column = (message["key"], sql_path("", [message["key"]]))
        if key_column not in columns:
            raise ValueError(
                f"entity '{name}' needs the column '{message['key']}' with the message key: add it to "
                f"`columns` (or to `carry`)"
            )
        row_key = settings.get("row_key") or []
        if not row_key:
            raise ValueError(f"entity '{name}' needs a 'row_key': the columns that identify one row of the table")
        unknown = [c for c in row_key if c not in [column for column, _ in columns]]
        if unknown:
            raise ValueError(f"entity '{name}': row_key names unknown columns: {', '.join(unknown)}")

        expectations = settings.get("expectations") or []
        for expectation in expectations:
            if not expectation.get("name") or not expectation.get("condition"):
                raise ValueError(f"every expectation of '{name}' needs a name and a condition")
            if expectation.get("action") not in ACTIONS:
                raise ValueError(
                    f"expectation '{expectation['name']}' of '{name}': action must be one of {', '.join(ACTIONS)}"
                )

        entities[name] = {
            "message": key,
            "group": group,
            "path": "/".join(row["parts"]) or ".",
            "explode": row["explode"],
            "columns": columns,
            "row_key": row_key,
            "expectations": expectations,
        }

    tables = {}
    for message in messages.values():
        if message["table"] in tables:
            raise ValueError(
                f"{message['element']} and {tables[message['table']]} would both use the Bronze "
                f"table / landing volume '{message['table']}'"
            )
        tables[message["table"]] = message["element"]
    unused = [name for name in groups if not any(e["group"] == name for e in entities.values())]
    if unused:
        raise ValueError(f"groups without entities: {', '.join(unused)}")
    return groups, messages, entities


def snake_case(name):
    return re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", name).lower()


def message_key(settings, fields, element):
    """Checks the `messages` entry of a message. Returns the key column and the ordering as Spark SQL."""
    if not settings or not settings.get("key") or not settings.get("order_by"):
        raise ValueError(f"'{element}' needs an entry under `messages` with a 'key' and an 'order_by'")
    key = settings["key"]
    if "/" in key:
        raise ValueError(f"'{element}': the key must be a field directly in the message, not '{key}'")
    message = {"explode": None}
    source_sql(fields, key, message, element)  # fails if the field does not exist
    return key, [source_sql(fields, path, message, element) for path in settings["order_by"]]
