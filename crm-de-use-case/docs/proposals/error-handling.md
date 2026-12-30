# Proposal: error handling for files and messages

## Problem

Today a bad input is either invisible or ends up as nulls:

| Input | What happens now |
|---|---|
| Truncated or garbage XML | Bronze gets a row of nulls. It never reaches Silver, and is only counted. |
| Element not in the WSDL | Ignored. |
| Value of the wrong type (`abc` in a date) | The field becomes null, nothing is recorded. |
| Required element missing | Null, unless a hand-written expectation catches it. |
| Message of another type in the wrong volume | Parses as all nulls. It never reaches Silver, and is only counted. |
| Message key or an ordering field missing | Left out of Silver. Counted, but the file is not marked. |
| File that is not `*.xml` | Never read, never visible. |
| Row that breaks a `drop` rule | The row is left out and nothing records which one. If it was already in Silver, it is deleted. |
| Two rows with the same row key in one message | One is kept, nothing is recorded. |

We need a defined outcome for each case, a record of what happened to every file, and a source for error dashboards.

## Strategy

1. **The unit that is accepted or rejected is the whole message (one file).** Every message is a full snapshot of its business object. Accepting part of one would leave Silver half updated, while rejecting it leaves the previous version in place.
2. **Bronze keeps every file and records the verdict.** Bronze already has one row per file and is append-only. The result of checking a file is a fact about that file, known at ingest and never changing, so it is stored as columns of that row. There is no separate tracking table: which files were processed is already held by Auto Loader's checkpoint.
3. **Silver only receives clean messages.** Only messages with `size(_errors) = 0` enter the latest-message table that every entity reads. A rejected message therefore changes nothing: Silver keeps the previous version of its business object, and a good message that arrives later is still applied, even if it is older than the rejected one.
4. **Quarantine is a filter, not a copy.** The rejected messages are the Bronze rows with errors, queried directly. No extra table or view is created.
5. **Each scenario has a configurable policy: `fail`, `quarantine` or `warn`.** Silent dropping is not offered: whatever is tolerated is still recorded.
6. **Entity rules reject the whole message too.** One row that breaks a rule holds back the message for every entity cut out of it. Leaving out only that row would delete its previous version from Silver and leave Silver with part of a message.

## New Bronze columns

Existing columns stay (`_source_file`, `_ingested_at`, and the message fields).

| Column | Type | Content |
|---|---|---|
| `_file_modified_at` | TIMESTAMP | `_metadata.file_modification_time`: when the file landed. With `_ingested_at` it gives arrival-to-Bronze time for time tracking. |
| `_corrupt_record` | STRING | The raw file text when it could not be parsed (from_xml option `columnNameOfCorruptRecord`). NULL otherwise. |
| `_rescued_data` | STRING | JSON of what the parser could not place in the WSDL schema: elements that are not in it and values of the wrong type, with their names and values (from_xml option `rescuedDataColumn`). Keys that start with `_` (the namespace attribute the parser adds to every row) are removed; NULL when nothing is left. |
| `_errors` | ARRAY<STRING> | Issue codes that reject the message. Empty array when the message is clean. |
| `_warnings` | ARRAY<STRING> | Issue codes that are recorded but do not reject the message. Empty array when there are none. |

An issue code is `<scenario>` or `<scenario>:<detail>`. Which of the two arrays a code goes to is decided by the policy of its scenario (see Configuration). Several codes can be present in one row, one entry per field.

## Scenarios

For each: how it is detected, what is written to the new columns, and what happens to the message.

| Scenario | Detected by | Code | Other columns | Default policy | Outcome with the default |
|---|---|---|---|---|---|
| `unexpected_file` | file extension is not `.xml` (Bronze now reads every file in the volume, not only `*.xml`) | `unexpected_file:<extension>` | `_corrupt_record` is set if the content did not parse | quarantine | In Bronze with the code, not in Silver. |
| `wrong_root` | root element name (found with a regex on the file text) differs from the message of the volume | `wrong_root:<found>` | message fields all NULL | quarantine | Same. |
| `unparseable` | `_corrupt_record` is not NULL (truncated XML, not XML) | `unparseable` | raw text in `_corrupt_record`, message fields NULL | quarantine | Same. |
| `missing_required` | a top-level element the WSDL marks as required is NULL | `missing_required:<field>`, one per field | none | quarantine | Same. Nested elements are not checked here; they are left to the entity rules. |
| `bad_value` | `_rescued_data` holds a key that is a field name of the WSDL | `bad_value:<field>`, one per field | the field is NULL in the message columns, the offending value is in `_rescued_data` | quarantine | Same. |
| `unexpected_field` | `_rescued_data` holds a key that is not a field name of the WSDL | `unexpected_field:<name>`, one per name | the name and value are in `_rescued_data` | warn | The message goes to Silver, which ignores the field; the code is in `_warnings`. |
| `missing_key` | the message key or an ordering field is NULL | `missing_key:<field>`, one per field | none | quarantine | Same. `warn` is not allowed: without these fields the message cannot be placed. |
| `missing_row_key` | a row of an entity has an empty row key | `missing_row_key:<entity>` | none | quarantine | Same. |
| `duplicate_row_key` | two rows of an entity have the same row key | `duplicate_row_key:<entity>` | none | quarantine | Same. With `warn`, one of the rows is kept. |
| Entity rule | `expectations` in the configuration YAML, checked on every row of the entity | `rule_failed:<entity>.<rule>` | none | as written on the rule | `quarantine`: same. `warn`: the message goes to Silver, with every row. |

Rules of precedence, so one problem does not produce a pile of codes:
- `unexpected_file`, `wrong_root` and `unparseable` stop the checking: the other codes are not computed, since a message of nulls would report every required field as missing.
- Otherwise all other codes are computed and can appear together.

### Examples

| File | `_errors` | `_warnings` | `_corrupt_record` | `_rescued_data` | In Silver |
|---|---|---|---|---|---|
| valid | `[]` | `[]` | NULL | NULL | yes |
| valid plus a new element `<Z>9</Z>` | `[]` | `[unexpected_field:Z]` | NULL | `{"Z":9}` | yes |
| `<ValidFrom>abc</ValidFrom>` | `[bad_value:ValidFrom]` | `[]` | NULL | `{"ValidFrom":"abc"}` | no |
| `BusinessPartnerId` missing | `[missing_required:BusinessPartnerId]` | `[]` | NULL | NULL | no |
| cut off in the middle | `[unparseable]` | `[]` | the raw text | NULL | no |
| another message type | `[wrong_root:BuPaRelationsMessage]` | `[]` | NULL | NULL | no |
| `notes.txt` | `[unexpected_file:txt]` | `[]` | the raw text | NULL | no |

A non-XML file records only `unexpected_file:<extension>`: the other checks do not run, even though the content also fails to parse.

## Recovering

- **Quarantined message:** nothing is blocked. The next good message of the same business object brings Silver up to date. A corrected file is delivered under a new name, because Auto Loader does not read a file again.
- **Failed update (`fail`):** the pipeline stops for every entity of the group, and is expected to fail again on the same file at every run. To get it running, set that scenario or rule to `quarantine`, generate, deploy and run.
- **An older message arriving late** is not an error: it is kept in Bronze and does not replace the newer one.

## Configuration

The policy of every scenario is set in the configuration YAML. The defaults are at the top of the file and apply to every message. A message can override any of them in a `messages:` section, keyed by the message's root element name; a scenario left out keeps the default. A typo in a scenario name, a policy or a message name fails at generation:

Entity rules take the same three values in `action`, so `drop` is replaced by `quarantine`:

```yaml
expectations:
  - {name: partners_present, condition: "Partner1 IS NOT NULL AND Partner2 IS NOT NULL", action: quarantine}
```

Scenario policies:

```yaml
defaults:
  on_issue:
    unexpected_file: quarantine
    wrong_root: quarantine
    unparseable: quarantine
    missing_required: quarantine
    bad_value: quarantine
    unexpected_field: warn

messages:
  BuPaRelationsMessage:
    key: BusinessPartnerId
    order_by: [LastChangedDate, LastChangedTime, InOrderControl/Counter]
    on_issue:
      bad_value: warn
```

In the example, every message uses the defaults except `BuPaRelationsMessage`, which accepts messages with a bad value and records them in `_warnings`.

What a policy does:
- `quarantine`: the code is added to `_errors`.
- `warn`: the code is added to `_warnings`.
- `fail`: the code is added to `_errors` and Bronze gets an `expect_or_fail` that no row carries it, so the update fails.

## What the generator writes

- **Bronze, per message:** the parser options, the new columns and the code logic, using the policy of that message (its override, else the default). It is generated from what the generator already knows: the message's root element, key and ordering fields, the required top-level fields, every field name in the WSDL (the list that separates `bad_value` from `unexpected_field`), and the columns, row key and rules of every entity of the message.
- **Entity checks in Bronze:** each is a check over the list of the entity's rows inside one message, written with `exists`. Bronze is a stream, so it cannot use a subquery or aggregation. Each column a rule names is made available under that name, so rules are written against Silver column names, as today.
- **Latest message, per message:** `size(_errors) = 0` replaces the two expectations on the message key and ordering fields.
- **Silver, per entity:** no expectations and no row-key check. The `MERGE` does not change.

The error dashboards read Bronze only: every file, message and rule problem is a code on the file's row. The pipeline event log is not needed for this, so there is no `monitoring` schema. Codes say which rules a message broke, not how many rows broke them.

## Cost and latency (estimates, not measured)

No new tables or compute. Bronze reads files of any extension, which only matters if large unrelated files are dropped in a volume. The checks are column expressions and a regex per file; the entity checks build each entity's rows once more in Bronze. No added pipeline stage, so no added start-up time.

The form of the entity check was tried on a local Spark stream, not on Databricks.
