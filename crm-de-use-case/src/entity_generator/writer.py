"""Writes the generated files: pipeline sources, landing volumes, pipelines and jobs."""

import shutil

from config import ACTIONS, ROOT
from spark_sql import schema_ddl, sql_path
from templates import (
    BRONZE_TEMPLATE,
    JOB_TEMPLATE,
    LATEST_TEMPLATE,
    PIPELINE_TEMPLATE,
    SILVER_TEMPLATE,
    VOLUME_TEMPLATE,
    VOLUMES_HEADER,
)


def write_outputs(groups, messages, entities, root=ROOT):
    # Start from empty folders so an entity removed from entities.yml also disappears.
    # `root` is the project folder; tests pass a temporary one.
    resources = root / "resources" / "generated"
    for folder in (root / "src" / "generated", resources):
        shutil.rmtree(folder, ignore_errors=True)
        folder.mkdir(parents=True)
    for kind in ("volumes", "pipelines", "jobs"):
        (resources / kind).mkdir()

    volumes = VOLUMES_HEADER
    for message in messages.values():
        folder = root / "src" / "generated" / message["group"]
        folder.mkdir(exist_ok=True)
        (folder / f"bronze_{message['table']}.py").write_text(
            BRONZE_TEMPLATE.substitute(
                wsdl=message["wsdl"],
                group=message["group"],
                table=message["table"],
                element=message["element"],
                schema=schema_ddl(message["fields"]),
            )
        )
        (folder / f"latest_{message['table']}.py").write_text(
            LATEST_TEMPLATE.substitute(
                wsdl=message["wsdl"],
                table=message["table"],
                element=message["element"],
                key=message["key"],
                required=repr(required_fields(message)),
                order_by=", ".join(f"F.expr({sql!r})" for sql in message["order_by"]),
            )
        )
        volumes += VOLUME_TEMPLATE.substitute(table=message["table"], element=message["element"])
    (resources / "volumes" / "crm_de.volumes.yml").write_text(volumes)

    for name, entity in entities.items():
        message = messages[entity["message"]]
        # One pass over the changed messages gives both the rows and the marker (see SILVER_TEMPLATE).
        if entity["explode"]:
            # A list gets an empty first item: that is the marker.
            list_sql = f"concat(array(NULL), coalesce({sql_path('', entity['explode'])}, array()))"
            explode = f'        .select("*", F.explode(F.expr({list_sql!r})).alias("_row"))\n'
            is_marker = "_row IS NULL"
        else:
            explode = '        .select("*", F.explode(F.expr("array(true, false)")).alias("_marker"))\n'
            is_marker = "_marker"
        not_null = " AND ".join(f"{column} IS NOT NULL" for column in entity["row_key"])
        checks = [{"name": "row_key_present", "condition": not_null, "action": "drop"}] + entity["expectations"]
        (root / "src" / "generated" / entity["group"] / f"{name}.py").write_text(
            SILVER_TEMPLATE.substitute(
                wsdl=message["wsdl"],
                name=name,
                message_table=message["table"],
                message_key=message["key"],
                row_key=repr(entity["row_key"]),
                columns="".join(f"    ({column!r}, {sql!r}),\n" for column, sql in entity["columns"]),
                expectations="".join(
                    f"@dp.{ACTIONS[e['action']]}({e['name']!r}, {'_is_marker OR (' + e['condition'] + ')'!r})\n"
                    for e in checks
                ),
                explode=explode,
                is_marker=is_marker,
            )
        )

    for group in groups:
        members = [name for name, e in entities.items() if e["group"] == group]
        (resources / "pipelines" / f"crm_de_{group}.pipeline.yml").write_text(
            PIPELINE_TEMPLATE.substitute(group=group, entity_list=", ".join(members))
        )
        (resources / "jobs" / f"crm_de_{group}.job.yml").write_text(JOB_TEMPLATE.substitute(group=group))


def required_fields(message):
    """Expectations on Bronze for what AUTO CDC cannot do without: the message key and the ordering fields."""
    checks = {"message_key_present": f"`{message['key']}` IS NOT NULL"}
    checks["message_order_present"] = " AND ".join(f"{sql} IS NOT NULL" for sql in message["order_by"])
    return checks
