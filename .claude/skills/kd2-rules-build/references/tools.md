> Копия справочника из репозитория сервера kd-rules-mcp
> (https://github.com/egordoronchenko/kd-rules-mcp/blob/main/docs/tools.md), собирается вместе со скиллом — правится источник.
> Пути вида `kdbase\…`, `projects.yaml`, `src/…` в тексте — от папки клона сервера.

# MCP tools reference

All tools of `kd-rules-mcp`: groups, purpose, parameter types/defaults and error codes.
Use the `kd2-rules-build` skill for the workflow and [architecture.md](https://github.com/egordoronchenko/kd-rules-mcp/blob/main/docs/architecture.md) for server internals.

Rule abbreviations retain the names used by «Конвертация данных»: ПКО (object conversion rule),
ПКС (property conversion rule), ПВД (data export rule), ПОД (data cleanup rule in KD 2; data processing
rule in EnterpriseData), ПКПД (predefined data conversion rule), ПКЗ (value conversion rule),
ПРО (object registration rule). ПКГС is a property group conversion rule; ПКТЧ is a tabular section
conversion rule. 1C tags, object/procedure names and literal parameter values stay unchanged.

`scripts/dump_tools.py` generates the marked section from tool docstrings and `Field` descriptions
in `src/kd_rules_mcp/server.py`. Run `uv run python scripts/dump_tools.py --write` after editing them;
it also refreshes `.claude/skills/kd2-rules-build/references/tools.md`. `tests/test_tools_doc.py`
checks freshness and the context budget. The manual section below the markers preserves response
details, examples and constraints; update it when the corresponding tool changes.

## Boundaries and safety

- **Where the server writes.** Only to its workspace and to project folders opened for writing: `rules_dir` and
  extension dumps listed in `writable_extensions`. Project sources and dumps are read-only. The tag at the start of
  each description and the `Effect` line below say what a tool may change: `read`, `workspace`, `project`, `sandbox`.
- **MCP annotations.** Clients get the same facts as hints: `readOnlyHint` for `read` tools; `destructiveHint` for
  writers that may delete or replace saved data, even behind `overwrite` or `mode="apply"` (`rule_delete`,
  `rules_save`, `ed_apply`, `live_rules_install` and others; `DESTRUCTIVE_TOOLS` in `server.py`), false for writers
  that only add; `openWorldHint` for `live_*` tools that reach a 1C base through a data server.
- **Hidden tools.** `KD2_DISABLE_TOOLS` (names and masks, comma-separated, e.g. `ed_*,live_*`) removes tools from
  the list; a hidden tool cannot be called. A mask that matches nothing is logged as a warning at start.
- **Read-only server.** `KD2_READ_ONLY=1` (`read_only: true` in `projects.local.yaml`) hides every `project` and
  `sandbox` tool (`READ_ONLY_HIDDEN` in `server.py`); `setup_local.py` also mounts `rules_dir` and extension dumps
  read-only. The workspace stays writable: `rules_open` needs it for the snapshot. Any other value than
  `1/true/yes` or `0/false/no` stops the start.
- **Path refusal.** A write path outside these folders fails with `path_outside_workspace`, which lists `workspace`
  and `writable`. Save inside one of them. Do not widen the allowed folders (`projects.yaml`, container mounts) to
  get around the refusal — ask the human.
- **Someone else's file.** `rules_save` refuses with `file_changed` when the file is no longer the version the project
  opened or saved. Compare with `rules_diff` and move the changes; do not repeat with `expected_sha256` blindly.
- **What survives a restart.** Rules projects (snapshots in `workspace/.projects`, until `rules_close`), manager
  projects (`workspace/.ed-projects`, until `ed_close`) and the structure cache. ED reader, format schema and route
  snapshots live in memory: reopen them. The file of record is the one `rules_save` wrote ([workflow.md](https://github.com/egordoronchenko/kd-rules-mcp/blob/main/docs/workflow.md)).
- **Live tools.** Only bases with the sandbox role and a data server; never a production base. Base writes go
  `preview` → human consent → `apply` with the preview hash. `live_registration_check` writes by default in a
  transaction that is always rolled back, but subscription effects outside the database (files, external calls,
  background jobs) are not rolled back; `write=false` only reads.
- **Deletion.** Physical deletion of data in the receiving base needs a separate explicit «yes» from the human;
  otherwise mark for deletion.
- **A loading change is two files.** The receiver loads with its copy of the sender's rules (correspondent rules,
  `ОбменДаннымиСервер`, lines 10001–10083): change the source's exchange rules and the correspondent rules in the
  receiving project.
- **Logins.** Never ask for base logins or passwords in chat or write them to files; `project_list` only says
  whether a login is set.

## Typical call chains

- **New rules:** `project_list` → `structure_load_project` (both sides) → `rules_create` → `match_objects` →
  `pko_create_from_candidates` → `match_properties` / `rule_update` → `rule_create` (ПВД) → `rules_validate` →
  `rules_save` → `registration_build` → `rules_pack`.
- **Changing existing rules:** `rules_open` → `rules_validate` (baseline) → `rules_get` / `rules_trace` →
  `rule_update` / `rule_create` → `rules_validate` (no new issues) → `handlers_export` + syntax checker →
  `rules_diff` → `rules_save`; a loading change also goes to the correspondent rules.
- **After a configuration update:** `structure_load_project` under a new `structure_id` → `rules_open` →
  `rules_upgrade_check` (sections `new`, `changed`, `affected`, `mentions`) → fixes → `rules_validate` with the new
  structure → `rules_save`; `registration_build` if plan content changed; manager modules — `ed_create(mode="rebind")`.
- **Universal format (EnterpriseData):** `ed_open` → `ed_overview` → `ed_list` / `ed_get` → `ed_schema_open` →
  `ed_validate(schema_id, structure_id)`; own module — `ed_create` → `ed_authoring_candidates(scope="manager")` →
  `ed_apply` preview/apply → `ed_validate` → `ed_authoring_build`.
- **Universal format complaint «not transferred»:** `ed_open` (sender module for send, receiver for receive) →
  `ed_schema_open` → `ed_trace(object, direction, schema_id, property?)` → both modules and schemas →
  `ed_pair_validate` → `live_format_support` in the sender sandbox.
- **Two exchange bases through a profile:** `project_exchanges` → its ready steps (`structure_load_project`,
  `rules_open`, `rules_validate` per side) → `live_base_check(exchange=…)` → `live_status` → `live_rules_check` →
  `live_exchange_run` preview/apply → `live_data_compare`.

<!-- tools:begin — generated by scripts/dump_tools.py; do not edit -->

Tools: 78.

| Group | Effect | Tools |
|---|---|---|
| Projects and configuration structures | `read` | [`project_list`](#project_list), [`project_exchanges`](#project_exchanges), [`structure_load_project`](#structure_load_project), [`structure_list`](#structure_list), [`structure_load_xml`](#structure_load_xml), [`structure_load_md83exp`](#structure_load_md83exp), [`structure_objects`](#structure_objects), [`structure_object`](#structure_object), [`structure_values`](#structure_values), [`structure_plan_content`](#structure_plan_content), [`structure_compare`](#structure_compare) |
| Mapping candidates | `read` | [`match_objects`](#match_objects), [`match_properties`](#match_properties), [`match_values`](#match_values) |
| Rules projects | `read`, `workspace`, `project` | [`rules_open`](#rules_open), [`rules_create`](#rules_create), [`rules_projects`](#rules_projects), [`rules_overview`](#rules_overview), [`rules_list`](#rules_list), [`rules_get`](#rules_get), [`rules_save`](#rules_save), [`rules_close`](#rules_close), [`rules_pack`](#rules_pack) |
| Edits | `workspace` | [`rule_create`](#rule_create), [`rule_update`](#rule_update), [`rule_update_many`](#rule_update_many), [`rule_delete`](#rule_delete), [`pko_create_from_candidates`](#pko_create_from_candidates), [`pko_create_many`](#pko_create_many) |
| Checks | `read`, `workspace`, `project` | [`rules_validate`](#rules_validate), [`rules_diff`](#rules_diff), [`rules_upgrade_check`](#rules_upgrade_check), [`handlers_export`](#handlers_export), [`handlers_extension_build`](#handlers_extension_build), [`handlers_locate`](#handlers_locate), [`rules_trace`](#rules_trace), [`handlers_queries`](#handlers_queries), [`handlers_search`](#handlers_search), [`handlers_read`](#handlers_read), [`handlers_context`](#handlers_context) |
| Reference | `read` | [`reference_get`](#reference_get), [`reference_search`](#reference_search) |
| Workspace files | `read`, `workspace` | [`workspace_list`](#workspace_list), [`download_link`](#download_link), [`upload_link`](#upload_link) |
| Registration and correspondent rules | `workspace`, `project` | [`registration_build`](#registration_build), [`registration_retarget`](#registration_retarget), [`correspondent_draft`](#correspondent_draft) |
| Live sandbox checks | `workspace`, `sandbox` | [`live_base_check`](#live_base_check), [`live_status`](#live_status), [`live_format_support`](#live_format_support), [`live_data_compare`](#live_data_compare), [`live_rules_dump`](#live_rules_dump), [`live_rules_check`](#live_rules_check), [`live_registration_check`](#live_registration_check), [`live_rules_install`](#live_rules_install), [`live_nodes_setup`](#live_nodes_setup), [`live_exchange_run`](#live_exchange_run) |
| EnterpriseData reader | `read`, `workspace` | [`ed_open`](#ed_open), [`ed_overview`](#ed_overview), [`ed_list`](#ed_list), [`ed_get`](#ed_get), [`ed_locate`](#ed_locate), [`ed_validate`](#ed_validate), [`ed_close`](#ed_close) |
| EnterpriseData path and pair | `read` | [`ed_trace`](#ed_trace), [`ed_pair_validate`](#ed_pair_validate) |
| EnterpriseData format schema | `read` | [`ed_schema_open`](#ed_schema_open), [`ed_schema_types`](#ed_schema_types), [`ed_schema_type`](#ed_schema_type), [`ed_schema_close`](#ed_schema_close) |
| EnterpriseData routes | `read` | [`ed_routes`](#ed_routes), [`ed_route_compare`](#ed_route_compare) |
| EnterpriseData authoring | `read`, `workspace`, `project` | [`ed_create`](#ed_create), [`ed_migration_draft`](#ed_migration_draft), [`ed_apply`](#ed_apply), [`ed_authoring_candidates`](#ed_authoring_candidates), [`ed_authoring_build`](#ed_authoring_build) |

## Projects and configuration structures

### `project_list`

List 1C projects, configurations, infobases, MCP names and exchange plans. Call before
structure loading or choosing writable rules_dir. Login is a boolean; connection omits
it.

Effect: `read`.

No parameters.

### `project_exchanges`

List exchange profiles, sides, rule files and ready tool steps without executing them.

Effect: `read`.

| Parameter | Type | Default | Description |
|---|---|---|---|
| `project` | string \| null | `null` | Filter by project ID |
| `exchange` | string \| null | `null` | Filter by exchange profile ID |

### `structure_load_project`

Load configured project metadata and extensions. Reuse unchanged caches; use force
after manual XML edits.

Effect: `read` — structure cache outside the workspace.

| Parameter | Type | Default | Description |
|---|---|---|---|
| `project` | string | required | Project from project_list |
| `configuration` | string | `"full"` | Project configuration |
| `structure_id` | string \| null | `null` | New ID; default <project>-<configuration> |
| `force` | boolean | `false` | Refresh manually edited XML |

### `structure_list`

List cached structures, configuration names, versions and extensions. IDs are used
for queries and matching.

Effect: `read`.

No parameters.

### `structure_load_xml`

Load XML metadata with explicit extensions. Unchanged inputs reuse the cache; manual
edits require force.

Effect: `read` — structure cache outside the workspace.

| Parameter | Type | Default | Description |
|---|---|---|---|
| `structure_id` | string | required | New ID: A-Z, a-z, 0-9, _.- |
| `configuration_path` | string | required | XML dump root with Configuration.xml |
| `extension_paths` | array of string \| null | `null` | Ordered extension dump roots |
| `force` | boolean | `false` | Refresh manually edited XML |

### `structure_load_md83exp`

Load an MD83Exp structure when configuration sources are unavailable. Query the
returned structure ID.

Effect: `read` — structure cache outside the workspace.

| Parameter | Type | Default | Description |
|---|---|---|---|
| `structure_id` | string | required | New ID: A-Z, a-z, 0-9, _.- |
| `path` | string | required | MD83Exp XML file |
| `force` | boolean | `false` | Refresh manually edited XML |

### `structure_objects`

List metadata objects by kind, name or synonym. Expand typed properties with
structure_object.

Effect: `read`.

| Parameter | Type | Default | Description |
|---|---|---|---|
| `structure_id` | string | required | Cached structure ID |
| `kind` | string \| null | `null` | Kind: Справочник, Документ, etc. |
| `text` | string \| null | `null` | Name/synonym substring |
| `offset` | integer ≥ 0 | `0` | Page offset |
| `limit` | integer 1…200 | `50` | Page size |

### `structure_object`

Read an object and paged typed properties, tabular sections and dimensions. Values:
structure_values.

Effect: `read`.

| Parameter | Type | Default | Description |
|---|---|---|---|
| `structure_id` | string | required | Cached structure ID |
| `name` | string | required | Вид.Имя or KD type name |
| `offset` | integer ≥ 0 | `0` | Page offset |
| `limit` | integer 1…200 | `50` | Page size |

### `structure_values`

List enumeration values or predefined items. Use match_values for conversion
candidates.

Effect: `read`.

| Parameter | Type | Default | Description |
|---|---|---|---|
| `structure_id` | string | required | Cached structure ID |
| `name` | string | required | Вид.Имя or KD type name |
| `offset` | integer ≥ 0 | `0` | Page offset |
| `limit` | integer 1…200 | `50` | Page size |

### `structure_plan_content`

List exchange plan objects and automatic registration flags to choose registration
objects. Live node settings are unknown.

Effect: `read`.

| Parameter | Type | Default | Description |
|---|---|---|---|
| `structure_id` | string | required | Cached structure ID |
| `exchange_plan` | string | required | Plan name or ПланОбмена.Имя |
| `offset` | integer ≥ 0 | `0` | Page offset |
| `limit` | integer 1…200 | `50` | Page size |

### `structure_compare`

Compare metadata objects, properties and values. Rule project/XML changes use
rules_diff.

Effect: `read`.

| Parameter | Type | Default | Description |
|---|---|---|---|
| `old_structure` | string | required | Cached structure ID |
| `new_structure` | string | required | Cached structure ID |
| `limit` | integer ≥ 1 | `50` | Maximum items per list |

## Mapping candidates

### `match_objects`

Return ПКО candidates by name/kind plus suggestions; narrow large results with
text/kind. Apply auto=false, по синониму or по составу pairs only after an agent
decision.

Effect: `read`.

| Parameter | Type | Default | Description |
|---|---|---|---|
| `source_structure` | string | required | Cached structure ID |
| `target_structure` | string | required | Cached structure ID |
| `kind` | string \| null | `null` | Object kind, e.g. Справочник |
| `confidence` | string \| null | `null` | Confidence: точно, синоним КД, по синониму, по составу, нет пары |
| `text` | string \| null | `null` | Either side's name/synonym substring |
| `offset` | integer ≥ 0 | `0` | Page offset |
| `limit` | integer 1…200 | `50` | Page size |

### `match_properties`

Find ПКС candidates; auto=false needs an agent decision. Existing coverage requires
rules_project_id and code.

Effect: `read`.

| Parameter | Type | Default | Description |
|---|---|---|---|
| `source_structure` | string | required | Cached structure ID |
| `target_structure` | string | required | Cached structure ID |
| `source_object` | string | required | Вид.Имя or KD type name |
| `target_object` | string | required | Вид.Имя or KD type name |
| `confidence` | string \| null | `null` | Confidence: точно, синоним КД, по синониму, нет пары |
| `offset` | integer ≥ 0 | `0` | Page offset |
| `limit` | integer 1…200 | `50` | Page size |
| `rules_project_id` | string \| null | `null` | Rules project for ПКС coverage |
| `code` | string \| null | `null` | Coverage ПКО code |
| `uncovered` | boolean | `false` | Only uncovered pairs |

### `match_values`

Find enumeration/predefined ПКЗ candidates. Apply auto=false only after an agent
decision.

Effect: `read`.

| Parameter | Type | Default | Description |
|---|---|---|---|
| `source_structure` | string | required | Cached structure ID |
| `target_structure` | string | required | Cached structure ID |
| `source_object` | string | required | Вид.Имя or KD type name |
| `target_object` | string | required | Вид.Имя or KD type name |
| `offset` | integer ≥ 0 | `0` | Page offset |
| `limit` | integer 1…200 | `50` | Page size |

## Rules projects

### `rules_open`

Open rules XML; reuse the path's shared project. private=true creates an isolated
project for independent edits.

Effect: `workspace` — project snapshot in workspace/.projects.

| Parameter | Type | Default | Description |
|---|---|---|---|
| `path` | string | required | Exchange/registration rules XML |
| `private` | boolean | `false` | Isolate edits from other agents; always create a new project |

### `rules_create`

Create empty rules with a KD-style header from two structures. Add explicit rules
through rule_create or pko_create_from_candidates.

Effect: `workspace` — project snapshot in workspace/.projects.

| Parameter | Type | Default | Description |
|---|---|---|---|
| `source_structure` | string | required | Cached structure ID |
| `target_structure` | string | required | Cached structure ID |
| `project_id` | string \| null | `null` | New ID; default new-<source>-<target> |

### `rules_projects`

List open rules projects with summaries. Workspace snapshots survive server restart;
rules_close removes a snapshot.

Effect: `read`.

No parameters.

### `rules_overview`

Read counts, groups, configurations and paths; conversion counts filled events.
Details: rules_list/get.

Effect: `read`.

| Parameter | Type | Default | Description |
|---|---|---|---|
| `project_id` | string | required | Rules project ID |

### `rules_list`

List rule summaries and addresses. pks spans all ПКО; conversion is one row.
Registration projects expose registration.

Effect: `read`.

| Parameter | Type | Default | Description |
|---|---|---|---|
| `project_id` | string | required | Rules project ID |
| `section` | string | required | Section: pko, pvd, pod, algorithms, queries, parameters, pks, conversion, registration |
| `text` | string \| null | `null` | Row substring; pks: source/target |
| `offset` | integer ≥ 0 | `0` | Page offset |
| `limit` | integer 1…200 | `50` | Page size |

### `rules_get`

Read fields/children or conversion header/events. ПКС flags: handlers,
transfer parameter, incoming-data use. Code: handlers_export. Text/children truncate;
addresses support edits.

Effect: `read`.

| Parameter | Type | Default | Description |
|---|---|---|---|
| `project_id` | string | required | Rules project ID |
| `kind` | string | required | Kind: pko, pks, pks_group, pkz, pvd, pod, algorithm, query, parameter, conversion, pro |
| `key` | string | required | ПКО/ПВД/ПОД: code; algorithm/query/parameter: name; ПКС: group/…/target (source if empty, parameter name for parameter ПКС; [поиск], source→target, #N disambiguate); pks_group: group code path; ПКЗ: source value; ПРО: metadata object or code; conversion: empty or Конвертация |
| `owner` | string | `""` | Owner ПКО code for pks/pks_group/pkz; otherwise empty |
| `limit` | integer ≥ 1 | `100` | Maximum ПКС/ПКЗ items |

### `rules_save`

Validate like rules_validate, then save XML to workspace/rules_dir. Errors refuse
the save (code rules_save_errors) unless acknowledge_errors. A file changed by someone
else gives file_changed: compare rules_diff first. Preserve unchanged line endings.

Effect: `project` — path inside a project rules_dir; otherwise workspace.

| Parameter | Type | Default | Description |
|---|---|---|---|
| `project_id` | string | required | Rules project ID |
| `path` | string | required | Workspace path or absolute rules_dir path |
| `overwrite` | boolean | `false` | Replace existing file |
| `acknowledge_errors` | boolean | `false` | Write even if validation finds errors |
| `source_structure` | string \| null | `null` | Source or registration plan structure; default: last rules_validate |
| `target_structure` | string \| null | `null` | Exchange target structure; default: last rules_validate |
| `exchange_project_id` | string \| null | `null` | Paired kit project; default: last rules_validate |
| `expected_sha256` | string \| null | `null` | With overwrite: SHA-256 of the changed version to replace |

### `rules_close`

Close a project and delete its snapshot; saved files remain. Save pending changes
first.

Effect: `workspace` — deletes the snapshot; saved files stay.

| Parameter | Type | Default | Description |
|---|---|---|---|
| `project_id` | string | required | Rules project ID |

### `rules_pack`

Pack a БСП ZIP from a folder or files, preserving bytes and checking kinds. Inspect
warnings for rule/registration mismatches. Writes a sibling provenance .manifest.json.

Effect: `project` — ZIP path inside a project rules_dir; otherwise workspace.

| Parameter | Type | Default | Description |
|---|---|---|---|
| `folder` | string | `""` | Kit directory or explicit file paths |
| `exchange_rules` | string | `""` | Exchange rules file |
| `correspondent_rules` | string | `""` | Correspondent exchange rules file |
| `registration_rules` | string | `""` | Optional registration rules file |
| `path` | string | `""` | ZIP path; default kit/file-stem.zip in workspace |
| `overwrite` | boolean | `false` | Replace existing ZIP |

## Edits

### `rule_create`

Create a rule; reject missing objects/dangling ПКО links. Infer ПКС Код/Порядок.
Conversion events use rule_update.

Effect: `workspace` — updates the project snapshot.

| Parameter | Type | Default | Description |
|---|---|---|---|
| `project_id` | string | required | Rules project ID |
| `kind` | string | required | Kind: pko, pks, pks_group, pkz, pvd, pod, algorithm, query, parameter, conversion |
| `key` | string | required | ПКО/ПВД/ПОД: code; algorithm/query/parameter: name; ПКС: group/…/target (source if empty, parameter name for parameter ПКС; [поиск], source→target, #N disambiguate); pks_group: group code path; ПКЗ: source value; ПРО: metadata object or code; conversion: empty or Конвертация |
| `fields` | object \| null | `null` | Tag/attribute → value map |
| `owner` | string | `""` | Owner ПКО code for pks/pks_group/pkz; otherwise empty |
| `source_structure` | string \| null | `null` | Validation structure |
| `target_structure` | string \| null | `null` | Validation structure |
| `group` | string | `""` | Group codes joined by /; empty = root |

### `rule_update`

Update supplied fields atomically. Conversion accepts event code only; empty code
deletes an event.

Effect: `workspace` — updates the project snapshot.

| Parameter | Type | Default | Description |
|---|---|---|---|
| `project_id` | string | required | Rules project ID |
| `kind` | string | required | Kind: pko, pks, pks_group, pkz, pvd, pod, algorithm, query, parameter, conversion |
| `key` | string | required | ПКО/ПВД/ПОД: code; algorithm/query/parameter: name; ПКС: group/…/target (source if empty, parameter name for parameter ПКС; [поиск], source→target, #N disambiguate); pks_group: group code path; ПКЗ: source value; ПРО: metadata object or code; conversion: empty or Конвертация |
| `fields` | object \| null | `null` | Tag/attribute → value map |
| `owner` | string | `""` | Owner ПКО code for pks/pks_group/pkz; otherwise empty |
| `source_structure` | string \| null | `null` | Validation structure |
| `target_structure` | string \| null | `null` | Validation structure |

### `rule_update_many`

Update the same fields on many rules atomically. pko/pvd: keys or filter; nested: owner.
Preview first.

Effect: `workspace` — project snapshot with mode="apply"; preview writes nothing.

| Parameter | Type | Default | Description |
|---|---|---|---|
| `project_id` | string | required | Rules project ID |
| `kind` | string | required | pks, pks_group, pkz, pko, pvd |
| `fields` | object | required | Fields for all targets |
| `owner` | string | `""` | ПКО code for nested kinds |
| `keys` | array of string \| null | `null` | Addresses or codes |
| `except_keys` | array of string \| null | `null` | Addresses to skip |
| `filter` | object \| null | `null` | pko/pvd: source_kind, target_kind, group |
| `mode` | string | `"apply"` | apply or preview |
| `expected_count` | integer \| null | `null` | Expected selection size |
| `source_structure` | string \| null | `null` | Validation structure |
| `target_structure` | string \| null | `null` | Validation structure |
| `offset` | integer ≥ 0 | `0` | Page offset |
| `limit` | integer 1…200 | `200` | Page size |

### `rule_delete`

Delete a rule after removing its ПКО references. Conversion events are deleted via
rule_update with empty code.

Effect: `workspace` — updates the project snapshot.

| Parameter | Type | Default | Description |
|---|---|---|---|
| `project_id` | string | required | Rules project ID |
| `kind` | string | required | Kind: pko, pks, pks_group, pkz, pvd, pod, algorithm, query, parameter, conversion |
| `key` | string | required | ПКО/ПВД/ПОД: code; algorithm/query/parameter: name; ПКС: group/…/target (source if empty, parameter name for parameter ПКС; [поиск], source→target, #N disambiguate); pks_group: group code path; ПКЗ: source value; ПРО: metadata object or code; conversion: empty or Конвертация |
| `owner` | string | `""` | Owner ПКО code for pks/pks_group/pkz; otherwise empty |
| `source_structure` | string \| null | `null` | Validation structure |
| `target_structure` | string \| null | `null` | Validation structure |

### `pko_create_from_candidates`

Create ПКО/ПКС from auto=true точно/синоним КД pairs; disable unmatched targets.
auto=false requires an agent decision.

Effect: `workspace` — updates the project snapshot.

| Parameter | Type | Default | Description |
|---|---|---|---|
| `project_id` | string | required | Rules project ID |
| `code` | string | required | New ПКО code |
| `source_structure` | string | required | Cached structure ID |
| `target_structure` | string | required | Cached structure ID |
| `source_object` | string | required | Вид.Имя or KD type name |
| `target_object` | string | required | Вид.Имя or KD type name |
| `fields` | object \| null | `null` | Tag/attribute → value map |
| `group` | string | `""` | Group codes joined by /; empty = root |

### `pko_create_many`

Create ПКО/ПКС for many pairs: kind takes auto=true only, pairs are agent choices.
Preview, then apply with expected_preview_hash.

Effect: `workspace` — project snapshot with mode="apply"; preview writes nothing.

| Parameter | Type | Default | Description |
|---|---|---|---|
| `project_id` | string | required | Rules project ID |
| `source_structure` | string | required | Cached structure ID |
| `target_structure` | string | required | Cached structure ID |
| `kind` | string \| null | `null` | Object kind; auto pairs |
| `pairs` | array of object \| null | `null` | [{source, target, code?}] |
| `fields` | object \| null | `null` | Tag/attribute → value map |
| `group` | string | `""` | Group codes joined by /; empty = root |
| `mode` | string | `"preview"` | preview or apply |
| `expected_preview_hash` | string \| null | `null` | Preview hash |
| `offset` | integer ≥ 0 | `0` | Page offset |
| `limit` | integer 1…200 | `50` | Page size |

## Checks

### `rules_validate`

Validate rules against structures; inspect skipped checks. Registration uses
source_structure for the plan and exchange_project_id for ПВД coverage; exchange
rules pass registration rules there for pko_ref_only.

Effect: `workspace` — remembers structures in the project snapshot.

| Parameter | Type | Default | Description |
|---|---|---|---|
| `project_id` | string | required | Rules project ID |
| `source_structure` | string \| null | `null` | Source or registration plan structure |
| `target_structure` | string \| null | `null` | Exchange target structure |
| `level` | string \| null | `null` | Severity: ошибка, предупреждение, error, warning |
| `check_prefix` | string \| null | `null` | Check ID prefix |
| `offset` | integer ≥ 0 | `0` | Page offset |
| `limit` | integer 1…200 | `50` | Page size |
| `exchange_project_id` | string \| null | `null` | Paired kit project: exchange or registration rules |

### `rules_diff`

Compare same-kind rules by address. Counts and paged changes; full includes
field/handler differences.

Effect: `read`.

| Parameter | Type | Default | Description |
|---|---|---|---|
| `left` | string | required | Left project ID or XML path |
| `right` | string | required | Right project ID or XML path |
| `include_header` | boolean | `false` | Compare ДатаВремяСоздания and Ид |
| `order` | boolean | `false` | Include ПКС/ПКЗ reordering |
| `section` | string \| null | `null` | Section: header, pko, pks, pkz, pvd, pod, algorithms, queries, parameters, registration |
| `offset` | integer ≥ 0 | `0` | Page offset |
| `limit` | integer 1…200 | `50` | Page size |
| `detail` | string \| null | `null` | Detail: full/полный, brief/кратко/краткий |

### `rules_upgrade_check`

Compare rules_validate on previous and updated structures: issue diff,
affected rules, removed-name mentions. Read-only.

Effect: `read`.

| Parameter | Type | Default | Description |
|---|---|---|---|
| `project_id` | string | required | Rules project ID |
| `new_source_structure` | string \| null | `null` | Updated source structure |
| `new_target_structure` | string \| null | `null` | Updated target structure |
| `source_structure` | string \| null | `null` | Previous source; default last rules_validate |
| `target_structure` | string \| null | `null` | Previous target; default last rules_validate |
| `exchange_project_id` | string \| null | `null` | Paired kit; default last rules_validate |
| `section` | string | `"new"` | Page: new, changed, gone, affected, mentions |
| `level` | string \| null | `null` | Filter new/changed/gone by severity |
| `offset` | integer ≥ 0 | `0` | Page offset |
| `limit` | integer 1…200 | `50` | Page size |

### `handlers_export`

Export BSL wrappers for a separate syntax checker. Map reported lines back to rules
with handlers_locate.

Effect: `project` — folder inside a project rules_dir; otherwise workspace.

| Parameter | Type | Default | Description |
|---|---|---|---|
| `project_id` | string | required | Rules project ID |
| `folder` | string | required | BSL directory in workspace/rules_dir |
| `limit` | integer ≥ 1 | `50` | Maximum files listed |

### `handlers_extension_build`

Build extension sources that make a BSP running processor modules (handlers.module_*)
execute handlers from these rules. A human installs the kit.

Effect: `project` — folder inside a project rules_dir; otherwise workspace.

| Parameter | Type | Default | Description |
|---|---|---|---|
| `project_id` | string | required | Rules project ID |
| `structure_id` | string | required | Structure of the base that runs the handlers, from XML dump |
| `folder` | string | required | Kit directory in workspace/rules_dir |
| `correspondent_project_id` | string \| null | `null` | Correspondent rules project: import handlers |
| `exchange_plan` | string \| null | `null` | Plan name; default from rules path |
| `prefix` | string \| null | `null` | Name prefix, default кд2о_ |
| `overwrite` | boolean | `false` | Replace a previous kit |

### `handlers_locate`

Map an exported syntax-checker wrapper line to rule/event/handler. Use the filename
from handlers_export.

Effect: `read`.

| Parameter | Type | Default | Description |
|---|---|---|---|
| `project_id` | string | required | Rules project ID |
| `file_name` | string | required | BSL filename from handlers_export |
| `line` | integer ≥ 1 | required | File line, starting at 1 |

### `rules_trace`

Trace an object or rule code. Details: docs/tools.md.

Effect: `read`.

| Parameter | Type | Default | Description |
|---|---|---|---|
| `project_id` | string | required | Project |
| `object` | string | required | Object or code |
| `direction` | string | `"export"` | export/import |
| `depth` | integer | `2` | Depth 0..10 |
| `offset` | integer | `0` | Page offset |
| `limit` | integer | `50` | Page size |

### `handlers_queries`

Inspect queries at an address or wrapper file.

Effect: `read`.

| Parameter | Type | Default | Description |
|---|---|---|---|
| `project_id` | string | required | Project |
| `address` | string | `""` | Address |
| `file` | string | `""` | Wrapper |
| `handler` | string \| null | `null` | Event |
| `offset` | integer | `0` | Page offset |
| `limit` | integer | `50` | Page size |

### `handlers_search`

Search handler lines: substring or regex.

Effect: `read`.

| Parameter | Type | Default | Description |
|---|---|---|---|
| `project_id` | string | required | Project |
| `query` | string | required | Text or regex |
| `kind` | string | `"substring"` | substring/regex |
| `rule` | string \| null | `null` | Address |
| `handler` | string \| null | `null` | Event |
| `offset` | integer | `0` | Page offset |
| `limit` | integer | `50` | Page size |

### `handlers_read`

Read numbered handler lines.

Effect: `read`.

| Parameter | Type | Default | Description |
|---|---|---|---|
| `project_id` | string | required | Project |
| `address` | string | required | Address |
| `handler` | string | required | Event |
| `offset` | integer | `0` | Page offset |
| `limit` | integer | `50` | Page size |

### `handlers_context`

Handler params, globals and BSP notes; no project. Omit handler to list events.

Effect: `read`.

| Parameter | Type | Default | Description |
|---|---|---|---|
| `kind` | string \| null | `null` | Kind |
| `handler` | string \| null | `null` | Event or area |

## Reference

### `reference_get`

BSP reference from skill files: protocol codes, symptoms, phases, handler_params;
rule kinds pko, pks, pvd, pro, search (key picks headings). Omit section to list.

Effect: `read`.

| Parameter | Type | Default | Description |
|---|---|---|---|
| `section` | string \| null | `null` | Section |
| `key` | string \| null | `null` | Table row or heading key |
| `offset` | integer | `0` | Page offset |
| `limit` | integer | `60` | Page size |

### `reference_search`

Full-text search in server skills and references.

Effect: `read`.

| Parameter | Type | Default | Description |
|---|---|---|---|
| `query` | string | required | Words |
| `skill` | string \| null | `null` | Skill prefix: kd2, kd3 |
| `offset` | integer | `0` | Page offset |
| `limit` | integer | `10` | Page size |

## Workspace files

### `workspace_list`

List one level of the workspace: folders, files, their rules projects. Previous
versions: .history/<file path>.

Effect: `read`.

| Parameter | Type | Default | Description |
|---|---|---|---|
| `folder` | string | `""` | Name or agent path; default root |
| `hashes` | boolean | `false` | Add SHA-256 |
| `offset` | integer ≥ 0 | `0` | Page offset |
| `limit` | integer 1…200 | `50` | Page size |

### `download_link`

Signed URL to download one file byte for byte.

Effect: `read`.

| Parameter | Type | Default | Description |
|---|---|---|---|
| `path` | string | required | Agent path of one file in the workspace or rules_dir |
| `ttl_seconds` | integer \| null | `null` | Lifetime in seconds, 1..3600; default KD2_LINK_TTL |

### `upload_link`

Signed URL to upload one file into workspace/inbox.

Effect: `workspace` — file in workspace/inbox.

| Parameter | Type | Default | Description |
|---|---|---|---|
| `name` | string | required | File name without directories |
| `overwrite` | boolean | `false` | Replace an existing inbox file |
| `ttl_seconds` | integer \| null | `null` | Lifetime in seconds, 1..3600; default KD2_LINK_TTL |

## Registration and correspondent rules

### `registration_build`

Build registration from plan content, objects or ПВД. Existing projects replace
selected filters only. Inspect warnings/losses for missing attributes or handlers.

Effect: `workspace` — project snapshot in workspace/.projects.

| Parameter | Type | Default | Description |
|---|---|---|---|
| `structure_id` | string | required | Configuration structure ID |
| `exchange_plan` | string | required | Plan name or ПланОбмена.Имя |
| `rules_project_id` | string \| null | `null` | Exchange project for ПВД object selection |
| `objects` | array of object \| null | `null` | Objects and nested plan/object filters; DTO shapes: docs/tools.md |
| `project_id` | string \| null | `null` | New or existing registration project ID |

### `registration_retarget`

Copy registration rules.

Effect: `project` — workspace with mode="write"; project with delivery.mode="user_extension"; preview writes nothing.

| Parameter | Type | Default | Description |
|---|---|---|---|
| `project_id` | string | required | Project |
| `exchange_plan` | string | required | Plan |
| `node_properties` | object | required | Rename/null/{name,value}/list |
| `source` | object | required | Dump |
| `structure_id` | any | `null` | ID |
| `own_attributes` | any | `null` | name,type,synonym |
| `node_values` | any | `null` | source,target,instruction |
| `extension` | any | `null` | name,prefix |
| `mode` | string | `"preview"` | preview/write |
| `expected_preview_hash` | any | `null` | Hash |
| `acknowledged_notices` | any | `null` | Notices |
| `offset` | integer | `0` | Skip |
| `limit` | integer | `50` | Size |
| `deletion_mark_filter` | boolean | `false` | Marked |
| `delivery` | any | `null` | mode,extension |

### `correspondent_draft`

Draft reverse ПКО; transfer handlers manually. Missing reverse metadata disables
rules; unresolved ПКО links are cleared and reported.

Effect: `workspace` — project snapshot in workspace/.projects.

| Parameter | Type | Default | Description |
|---|---|---|---|
| `project_id` | string | required | Rules project ID |
| `codes` | array of string | required | ПКО codes to mirror |
| `target_structure` | string \| null | `null` | Reverse target structure |
| `limit` | integer ≥ 1 | `50` | Maximum handlers, disabled ПКС and notes |
| `new_project_id` | string \| null | `null` | New ID; default corr-<project_id> |

## Live sandbox checks

### `live_base_check`

Check base identity, session user, versions, universal XML processor,
plans and profile technology. Structure freshness compares configuration
name, version and active extension names; extension versions and edits without a
version change are not detected.

Effect: `workspace` — base is read only (temporary files on the 1C server are removed); protocol in workspace/.live.

| Parameter | Type | Default | Description |
|---|---|---|---|
| `base` | string | required | Sandbox project.base |
| `plan` | string \| null | `null` | Exchange plan; omit for profile or BSP plans |
| `exchange` | string \| null | `null` | Exchange profile ID |

### `live_status`

Read exchange nodes, message numbers, registrations and active rules.

Effect: `workspace` — base is read only (temporary files on the 1C server are removed); protocol in workspace/.live.

| Parameter | Type | Default | Description |
|---|---|---|---|
| `base` | string | required | Sandbox project.base |
| `plan` | string \| null | `null` | Exchange plan; omit for all BSP plans |

### `live_format_support`

Read correspondent format objects known to the base per node: node version,
settings received, send/receive rows.

Effect: `workspace` — base is read only (temporary files on the 1C server are removed); protocol in workspace/.live.

| Parameter | Type | Default | Description |
|---|---|---|---|
| `base` | string | required | Sandbox project.base |
| `plan` | string | required | Plan |
| `node` | string \| null | `null` | Node code |
| `format_object` | string \| null | `null` | Format object |
| `version` | string \| null | `null` | Version |
| `offset` | integer ≥ 0 | `0` | Page offset |
| `limit` | integer 1…200 | `50` | Page size |

### `live_data_compare`

Compare data of two sandboxes by key after an exchange: missing, extra, duplicate,
different. Queries, or rules_id+pko for header properties. Only verdict=match means
proven equality. Full report: report_path.

Effect: `workspace` — protocol and full report with base data in workspace/.live.

| Parameter | Type | Default | Description |
|---|---|---|---|
| `source` | string | required | Source sandbox project.base |
| `target` | string | required | Target sandbox project.base |
| `source_query` | string \| null | `null` | 1C query |
| `target_query` | string \| null | `null` | Same aliases |
| `key` | array of string \| null | `null` | Key aliases |
| `fields` | array of string \| null | `null` | Default: all other |
| `params` | object \| null | `null` | Scalar, {type, value} or list |
| `rules_id` | string \| null | `null` | Instead of queries |
| `pko` | string \| null | `null` | ПКО code |
| `source_where` | string \| null | `null` | Condition on Т |
| `target_where` | string \| null | `null` | Condition on Т |
| `max_rows` | integer | `5000` | Per side, up to 20000 |
| `limit` | integer | `20` | Rows shown per section 1..200 |

### `live_rules_dump`

Download active XML rules in verified chunks to workspace/.live for rules_diff.

Effect: `workspace` — rules files in workspace/.live; open=true also opens projects.

| Parameter | Type | Default | Description |
|---|---|---|---|
| `base` | string | required | Sandbox project.base |
| `plan` | string | required | Exchange plan |
| `open` | boolean | `false` | Also open as projects |

### `live_rules_check`

Test BSP loading without writing rule records; return loading flags and messages.

Effect: `workspace` — base is read only (temporary files on the 1C server are removed); protocol in workspace/.live; BSP loading test without rule records.

| Parameter | Type | Default | Description |
|---|---|---|---|
| `base` | string | required | Sandbox project.base |
| `plan` | string | required | Exchange plan |
| `files` | string \| object | required | ZIP/folder or exchange,correspondent,registration paths |
| `accept_version_mismatch` | boolean | `false` | Human-approved BSP version mismatch; wrong config always fails |

### `live_registration_check`

Registration, recipients, node reasons by ref, number(+date) or code. Writes in a
rolled-back transaction; effects outside the database (files, calls, jobs) are not rolled
back. Selective registration skips unchanged objects: see rule recipients.

Effect: `sandbox` — write=true (default) writes in a rolled-back transaction; write=false only reads the base.

| Parameter | Type | Default | Description |
|---|---|---|---|
| `base` | string | required | Sandbox project.base |
| `object` | string | required | Вид.Имя |
| `ref` | string \| null | `null` | UUID |
| `number` | string \| null | `null` | Document/process/task number |
| `date` | string \| null | `null` | YYYY-MM-DD with number |
| `code` | string \| null | `null` | Catalog/chart code |
| `plan` | string \| null | `null` | One plan |
| `changes` | object \| null | `null` | Scalar or {type, value} |
| `write` | boolean | `true` | false: read only |

### `live_rules_install`

Preview/apply rules or restore a manifest snapshot; backs up full register records.

Effect: `sandbox` — sandbox with mode="apply"; preview only reads the bases.

| Parameter | Type | Default | Description |
|---|---|---|---|
| `base` | string | required | Sandbox project.base |
| `plan` | string | required | Exchange plan |
| `files` | string \| object | required | ZIP/folder or exchange,correspondent,registration paths |
| `mode` | string | `"preview"` | preview/apply; obtain human consent before apply |
| `expected_preview_hash` | string \| null | `null` | Hash from the latest preview |
| `accept_version_mismatch` | boolean | `false` | Human-approved BSP version mismatch; wrong config always fails |

### `live_nodes_setup`

Preview/apply synchronization and correspondent nodes in two distinct sandboxes.

Effect: `sandbox` — sandbox with mode="apply"; preview only reads the bases.

| Parameter | Type | Default | Description |
|---|---|---|---|
| `source` | string | required | Source sandbox project.base |
| `target` | string | required | Target sandbox project.base |
| `plan` | string | required | Exchange plan |
| `source_code` | string | `"KD2S"` | Source code if empty |
| `target_code` | string | `"KD2T"` | Target code if empty |
| `mode` | string | `"preview"` | preview/apply; obtain human consent before apply |
| `expected_preview_hash` | string \| null | `null` | Hash from the latest preview |

### `live_exchange_run`

Preview/apply one-object exchange. Clears registrations; data cannot be rolled back.

Effect: `sandbox` — sandbox with mode="apply"; preview only reads the bases.

| Parameter | Type | Default | Description |
|---|---|---|---|
| `source` | string | required | Source sandbox project.base |
| `target` | string | required | Target sandbox project.base |
| `plan` | string | required | Exchange plan |
| `object` | string | required | Full metadata name |
| `ref` | string | required | Object UUID |
| `query` | string \| null | `null` | Optional target verification query |
| `expect_rows` | integer \| null | `null` | Expected query row count |
| `source_rules` | string \| object \| null | `null` | Optional source rule ZIP/folder/paths |
| `target_rules` | string \| object \| null | `null` | Optional target rule ZIP/folder/paths |
| `mode` | string | `"preview"` | preview/apply; obtain human consent before apply |
| `expected_preview_hash` | string \| null | `null` | Hash from the latest preview |
| `accept_version_mismatch` | boolean | `false` | Human-approved BSP version mismatch; wrong config always fails |

## EnterpriseData reader

### `ed_open`

Open a read-only ED module from path or project/module and ordered layers. Changed
sources require ed_close/open; registration managers are unsupported.

Effect: `read` — snapshot in memory.

| Parameter | Type | Default | Description |
|---|---|---|---|
| `path` | string \| null | `null` | Manager BSL path on agent machine |
| `configuration_path` | string \| null | `null` | Base XML root; required with path + extensions |
| `extensions` | array of string \| null | `null` | Ordered roots; null = settings, [] = none |
| `project` | string \| null | `null` | Project instead of path, with module |
| `module` | string \| null | `null` | Exact manager common module name |
| `configuration` | string | `"full"` | Project configuration |

### `ed_overview`

Return ED counts, coverage, versions and diagnostics. Complete coverage proves static
declarations/bindings were read, not handler behavior.

Effect: `read`.

| Parameter | Type | Default | Description |
|---|---|---|---|
| `project_id` | string | required | ED document/snapshot ID |

### `ed_list`

List ED source/effective entities with AND filters. kind=change gives history.

Effect: `read`.

| Parameter | Type | Default | Description |
|---|---|---|---|
| `project_id` | string | required | ED document/snapshot ID |
| `kind` | string | required | Kind: pko, pks, pktch, pod, pkpd, parameter, algorithm, handler, dispatcher, support, unknown, version, diagnostic, layer, change, hook, layer_unknown |
| `text` | string \| null | `null` | Name/address/side substring |
| `format_object` | string \| null | `null` | Exact format object name |
| `metadata_object` | string \| null | `null` | Exact metadata name (Вид.Имя) |
| `offset` | integer ≥ 0 | `0` | Page offset |
| `limit` | integer 1…200 | `50` | Page size |
| `direction` | string \| null | `null` | Layer direction: send, receive; null = union |
| `headers_only` | boolean | `false` | Header-only context (interface 3) |
| `layer` | string \| null | `null` | Layer ID |
| `entity_id` | string \| null | `null` | History logical_id; kind=change only |
| `name_filter` | string \| null | `null` | Name substring |

### `ed_get`

Read ED fields, paged children/diagnostics and optional text. Layers select effective
direction/headers_only or source revision Слой/<id>/….

Effect: `read`.

| Parameter | Type | Default | Description |
|---|---|---|---|
| `project_id` | string | required | ED document/snapshot ID |
| `address` | string | required | ED address; Код/name also accepts handler methods |
| `children_kind` | string \| null | `null` | Child kind; null = all, reference = code links |
| `offset` | integer ≥ 0 | `0` | Page offset |
| `limit` | integer 1…200 | `50` | Page size |
| `include_text` | boolean | `false` | Include source text page |
| `text_offset` | integer ≥ 0 | `0` | Unicode character offset |
| `text_limit` | integer 1…8000 | `2000` | Unicode character page size |
| `direction` | string \| null | `null` | Layer direction: send, receive; null = variants |
| `headers_only` | boolean | `false` | Header-only context (interface 3) |

### `ed_locate`

Locate a source line: entity, ancestors, associated rules. file_id selects the file.

Effect: `read`.

| Parameter | Type | Default | Description |
|---|---|---|---|
| `project_id` | string | required | ED document/snapshot ID |
| `line` | integer ≥ 1 | required | Selected file line, starting at 1 |
| `offset` | integer ≥ 0 | `0` | Page offset |
| `limit` | integer 1…200 | `50` | Page size |
| `file_id` | string \| null | `null` | Source file ID; null = base |

### `ed_validate`

Validate ED links; schema_id/structure_id add types. Managers add ed.writer.* and
ed.handler.unknown_name. Inspect skipped; runtime unverified.

Effect: `read`.

| Parameter | Type | Default | Description |
|---|---|---|---|
| `project_id` | string | required | ED document/snapshot ID |
| `level` | string \| null | `null` | Severity: ошибка, предупреждение or info |
| `check_prefix` | string \| null | `null` | Check ID prefix |
| `address_prefix` | string \| null | `null` | Address prefix at `/` boundary, case-insensitive |
| `section` | string | `"issues"` | Section: issues or skipped |
| `offset` | integer ≥ 0 | `0` | Page offset |
| `limit` | integer 1…200 | `50` | Page size |
| `schema_id` | string \| null | `null` | Format schema snapshot ID |
| `structure_id` | string \| null | `null` | Configuration structure ID |
| `direction` | string \| null | `"both"` | Direction: send, receive, both; null = both |
| `headers_only` | boolean | `false` | Header-only context (interface 3) |
| `route_profile_id` | string \| null | `null` | Matching layer route profile ID |

### `ed_close`

Close an ED snapshot or delete a durable manager project snapshot. Source files and
published kits remain. Reopen read-only files with ed_open.

Effect: `workspace` — deletes a manager project in workspace/.ed-projects.

| Parameter | Type | Default | Description |
|---|---|---|---|
| `project_id` | string | required | ED snapshot or manager project ID |

## EnterpriseData path and pair

### `ed_trace`

Trace one object through one ED module: links, first break, BSP lines. The
correspondent link is unknown: ed_pair_validate, live_format_support.

Effect: `read`.

| Parameter | Type | Default | Description |
|---|---|---|---|
| `project_id` | string | required | ED ID |
| `object` | string | required | Metadata/type/PKO or ПКО/name |
| `direction` | string | `"send"` | send/receive |
| `schema_id` | string \| null | `null` | Schema ID |
| `version` | string \| null | `null` | Version or schema's |
| `property` | string \| null | `null` | Metadata/format property |
| `depth` | integer | `1` | Cascade depth 0..3 |
| `offset` | integer ≥ 0 | `0` | Page offset |
| `limit` | integer 1…200 | `50` | Page size |

### `ed_pair_validate`

Compare sender send rules with receiver receive rules statically in one version:
intersection, search fields, cleared tables/properties. Details: docs/tools.md.

Effect: `read`.

| Parameter | Type | Default | Description |
|---|---|---|---|
| `source_project_id` | string | required | Sender ED ID |
| `target_project_id` | string | required | Receiver ED ID |
| `version` | string \| null | `null` | Version; null = schemas |
| `source_schema_id` | string \| null | `null` | Sender schema |
| `target_schema_id` | string \| null | `null` | Receiver schema |
| `section` | string | `"issues"` | issues/objects/skipped |
| `level` | string \| null | `null` | Severity |
| `check_prefix` | string \| null | `null` | Check prefix |
| `address_prefix` | string \| null | `null` | Address prefix |
| `format_object` | string \| null | `null` | Format object |
| `offset` | integer ≥ 0 | `0` | Page offset |
| `limit` | integer 1…200 | `50` | Page size |

## EnterpriseData format schema

### `ed_schema_open`

Open XDTO for a version, local imports and explicit extensions. Inspect diagnostics;
XSD and downloads are unsupported.

Effect: `read` — snapshot in memory.

| Parameter | Type | Default | Description |
|---|---|---|---|
| `format_version` | string | required | Format URI version, e.g. 1.8 |
| `path` | string \| null | `null` | XDTO Package.bin or description XML |
| `project` | string \| null | `null` | Project instead of path, with package |
| `configuration` | string | `"full"` | Project configuration |
| `package` | string \| null | `null` | Exact XDTO package name |
| `imports` | object \| null | `null` | Namespace URI → local package path |
| `extensions` | array of string \| null | `null` | Ordered format extension package paths |

### `ed_schema_types`

List named object/value types by namespace, kind and name. Expand types with
ed_schema_type using a qualified name or type ID.

Effect: `read`.

| Parameter | Type | Default | Description |
|---|---|---|---|
| `schema_id` | string | required | Snapshot ID from ed_schema_open |
| `namespace` | string \| null | `null` | Exact namespace URI |
| `kind` | string \| null | `null` | Type kind: object or value |
| `text` | string \| null | `null` | Type name substring, case-insensitive |
| `offset` | integer ≥ 0 | `0` | Page offset |
| `limit` | integer 1…200 | `50` | Page size |

### `ed_schema_type`

Read type properties, values or facets. Ambiguous names need Clark notation/type ID;
include_origin adds provenance.

Effect: `read`.

| Parameter | Type | Default | Description |
|---|---|---|---|
| `schema_id` | string | required | Snapshot ID from ed_schema_open |
| `qname` | string | required | Short/Clark type name or local type ID |
| `section` | string | `"properties"` | Section: properties, values, facets |
| `offset` | integer ≥ 0 | `0` | Page offset |
| `limit` | integer 1…200 | `50` | Page size |
| `include_origin` | boolean | `false` | Include provenance graph |

### `ed_schema_close`

Close a schema snapshot, preserving files; repeat returns closed=false. Reopen to
reread changed packages.

Effect: `read`.

| Parameter | Type | Default | Description |
|---|---|---|---|
| `schema_id` | string | required | Snapshot ID from ed_schema_open |

## EnterpriseData routes

### `ed_routes`

Read routes from project/dump/profile_id. Reuse snapshots; changed sources require
force. Node versions and live settings are unknown.

Effect: `read` — snapshots in memory.

| Parameter | Type | Default | Description |
|---|---|---|---|
| `project` | string \| null | `null` | Project instead of path/profile_id |
| `configuration` | string | `"full"` | Project configuration; path/profile_id: full |
| `path` | string \| null | `null` | XML dump root on agent machine |
| `profile_id` | string \| null | `null` | Existing route snapshot ID |
| `section` | string | `"summary"` | Section: summary, plans, versions, variants, packages, skipped |
| `plan` | string \| null | `null` | Plan name, case-insensitive |
| `offset` | integer ≥ 0 | `0` | Page offset |
| `limit` | integer 1…200 | `50` | Page size |
| `force` | boolean | `false` | Reread source files |
| `extensions` | array of string \| null | `null` | Ordered roots; null = settings, [] = none |

### `ed_route_compare`

Compare route snapshots; select plans if needed. Ready ed_open/ed_schema_open
arguments or null with reason. Live compatibility is unverified.

Effect: `read`.

| Parameter | Type | Default | Description |
|---|---|---|---|
| `left_profile_id` | string | required | Left route snapshot ID |
| `right_profile_id` | string | required | Right route snapshot ID |
| `left_plan` | string \| null | `null` | Left plan; required if several |
| `right_plan` | string \| null | `null` | Right plan; required if several |
| `context` | string | `"plan"` | Context: plan or without_node |
| `section` | string | `"issues"` | Section: issues, versions, schema_diff, skipped |
| `level` | string \| null | `null` | ошибка or предупреждение |
| `check_prefix` | string \| null | `null` | Check ID prefix |
| `offset` | integer ≥ 0 | `0` | Page offset |
| `limit` | integer 1…200 | `50` | Page size |

## EnterpriseData authoring

### `ed_create`

Create/reopen interface-2 manager; import preserves text. Returns revision/counts,
document_id, profile/report, reference_manager/reason. Different arguments refuse;
changed inputs warn. Missing inputs: reopen_calls. Atomic rebind validates and keeps
rules/receipts. Missing plan: plan_candidates.

Effect: `workspace` — manager project in workspace/.ed-projects.

| Parameter | Type | Default | Description |
|---|---|---|---|
| `project_id` | string | required | Durable manager ID |
| `mode` | string | `"new"` | new/import/rebind (fresh inputs) |
| `project` | string \| null | `null` | Host from project_list |
| `configuration` | string | `"full"` | Host configuration |
| `configuration_path` | string \| null | `null` | Host dump path |
| `extensions` | array of string \| null | `null` | Ordered host extensions; null=project settings |
| `plan` | string \| null | `null` | Exchange plan name |
| `format_version` | string \| null | `null` | One exact route version key |
| `interface_version` | integer | `2` | 2 only |
| `identity` | object \| null | `null` | name, prefix, module_name, synonym, version, compatibility_mode; default name includes project_id |
| `document_id` | string \| null | `null` | ed_open snapshot to import |
| `schema_id` | string \| null | `null` | Open XDTO schema |
| `structure_id` | string \| null | `null` | Host structure ID |
| `offset` | integer ≥ 0 | `0` | Page offset |
| `limit` | integer 1…200 | `20` | Page size |
| `section` | string | `"import_report"` | import_report, notices, differences, plan_candidates |

### `ed_migration_draft`

KD2 inventory, manual tasks and ed_apply packets; no writes or bodies.
Top-3 auto=false candidates and candidates_total; blocked dependencies; hashes.
Pages: next_offset.

Effect: `read`.

| Parameter | Type | Default | Description |
|---|---|---|---|
| `project_id` | string | required | Manager project |
| `schema_id` | string | required | Bound format schema |
| `structure_id` | string | required | Host structure |
| `rules` | array of object | required | 1–2 {rules_id,role:send\|receive}; distinct files/roles |
| `reference_document_id` | string \| null | `null` | Typical manager or auto |
| `decisions` | array of object \| null | `null` | {origin,format_type\|format_property\|format_value\|name\|exclude,reason?} |
| `accept_single` | boolean | `false` | Explicitly accept single candidates |
| `section` | string | `"summary"` | summary,coverage,decisions,operations,manual |
| `offset` | integer ≥ 0 | `0` | Page offset |
| `limit` | integer 1…200 | `50` | Page size |

### `ed_apply`

Atomic preview/apply; 8 durable previews. Pages: next_offset,
truncated_by=size. Apply adds document_id; replays return replayed=true,
current revision/document_id.

Effect: `workspace` — preview and apply both write to workspace/.ed-projects.

| Parameter | Type | Default | Description |
|---|---|---|---|
| `project_id` | string | required | Manager project |
| `expected_revision` | string | required | Current revision |
| `operations` | array of object \| null | `null` | 100 manager ops; docs/tools.md. client_id/address refs. after_id: omitted=last,null=first. Omit to reuse preview. pko.extensions; property/table_part namespace; format_package/type/property CRUD (package source=JSON/XDTO) |
| `mode` | string | `"preview"` | preview or apply |
| `expected_preview_hash` | string \| null | `null` | Current preview_hash for apply |
| `confirmations` | array of object \| null | `null` | Preview notices: code, notice_hash |
| `offset` | integer ≥ 0 | `0` | Page offset |
| `limit` | integer 1…200 | `50` | Page size |
| `section` | string | `"summary"` | summary, operations, changes, notices, failures, skipped |

### `ed_authoring_candidates`

Overlay/manager pairs; auto=false. Enums: needs_pkpd/value_pairs.
Typical ПКС: merged references or reference_module conflicts, no code. Use next_offset.

Effect: `read`.

| Parameter | Type | Default | Description |
|---|---|---|---|
| `target` | object | required | Manager: schema_id, structure_id, direction; properties add configuration_object, format_type; reference accepts project_id. Overlay: docs/tools.md |
| `kind` | string | required | Overlay: format/configuration; manager: objects/properties |
| `text` | string | `""` | Name/path substring, case-insensitive |
| `offset` | integer ≥ 0 | `0` | Page offset |
| `limit` | integer 1…200 | `50` | Page size |
| `configuration_attribute` | string \| null | `null` | Selected attribute |
| `format_property` | string \| null | `null` | Selected format property |
| `scope` | string \| null | `null` | overlay (default) or manager |
| `reference_document_id` | string \| null | `null` | Typical manager snapshot or auto (both kinds) |

### `ed_authoring_build`

Preview/write overlay/manager kits. Write needs current build_hash and notice IDs.
Install and verify runtime separately.

Effect: `project` — workspace with mode="write"; project with delivery.mode="user_extension"; preview writes nothing.

| Parameter | Type | Default | Description |
|---|---|---|---|
| `project` | string \| null | `null` | Overlay host |
| `configuration` | string \| null | `null` | Overlay config |
| `extension` | object \| null | `null` | Overlay identity |
| `operations` | array of object \| null | `null` | Overlay packet; fields: docs/tools.md |
| `version_scope` | string \| null | `null` | Manager consent |
| `mode` | string | `"preview"` | preview or write |
| `delivery` | any | `"extension"` | Overlay: extension/manual; manager: {mode,extension} |
| `output_dir` | string \| null | `null` | Kit directory |
| `expected_preview_hash` | string \| null | `null` | build_hash of preview |
| `acknowledged_notices` | array of string \| null | `null` | required_acknowledgements IDs |
| `offset` | integer ≥ 0 | `0` | Page offset |
| `limit` | integer 1…200 | `50` | Page size |
| `section` | string | `"summary"` | summary, operations, issues_before/after, scopes, skipped; manager: notices, files |
| `level` | string \| null | `null` | Severity: ошибка or предупреждение |
| `check_prefix` | string \| null | `null` | Check ID prefix |
| `address_prefix` | string \| null | `null` | Address prefix |
| `drop_operations` | array of string \| null | `null` | Operation IDs to remove |
| `scope` | string \| null | `null` | overlay (default) or manager |
| `project_id` | string \| null | `null` | Manager project |
| `expected_revision` | string \| null | `null` | Manager revision; omitted = current |
| `route` | object \| null | `null` | Manager plan, format_version |
| `registration_objects` | array of string \| null | `null` | Manager: Kind.Name, PRO only |
| `registered_objects` | array of string \| null | `null` | Manager: Kind.Name with PRO |
| `plan_stubs` | boolean | `true` | Manager: sender POD stubs |
| `format_package` | string \| array of string \| null | `null` | Manager: JSON/XDTO path(s), workspace-relative or absolute |

## Error codes

Tool errors contain JSON `{"code", "message", …}` in the MCP error text. The first matching exception class selects the code; subclasses precede base classes.

| Code | Class | When | Extra fields |
|---|---|---|---|
| `live_stage` | `LiveError` | Ошибка живой проверки с безопасными данными протокола. | — |
| `registration.precondition` | `RegistrationToolError` | Registration retargeting preconditions were not met; see code and failures. | — |
| `registration.delivery` | `RegistrationDeliveryError` | Registration kit delivery preconditions were not met. | — |
| `registration.retarget` | `RegistrationRetargetError` | Retargeting registration rules to another exchange plan was rejected. | — |
| `ed_authoring_ack_required` | `EdAuthoringAckRequiredError` | Specific notices need acknowledgement for the current preview_hash. | — |
| `ed_authoring_stale` | `EdAuthoringStaleError` | Input files, preview decisions or the previous manifest changed. | — |
| `ed_authoring_path` | `EdAuthoringPathError` | Directory outside workspace, foreign content, symbolic link or junction. | — |
| `ed_authoring_resource_limit` | `EdAuthoringResourceLimitError` | Operation, manager, profile or kit file limit exceeded. | — |
| `ed_authoring_io` | `EdAuthoringIoError` | Read or atomic write failed; the previous kit is preserved. | — |
| `ed_authoring_precondition` | `EdAuthoringPreconditionError` | Authoring preconditions failed; see failures and summary. | — |
| `ed_schema_not_found` | `EdSchemaNotFoundError` | Format schema is not open. | — |
| `ed_schema_type_not_found` | `EdSchemaTypeNotFoundError` | Type is absent from the open schema. | — |
| `ed_schema_read_error` | `EdSchemaReadError` | XDTO package file is unavailable. | — |
| `ed_schema_format` | `EdSchemaFormatError` | Malformed XML or unsupported package format. | — |
| `ed_schema_conflict` | `EdSchemaConflictError` | One QName has conflicting definitions. | — |
| `ed_schema_ambiguous_import` | `EdSchemaAmbiguousImportError` | Several package descriptions share an import URI. | — |
| `ed_schema_profile_mismatch` | `EdSchemaProfileMismatchError` | Version, package description or extension disagrees with the base package. | — |
| `ed_schema_resource_limit` | `EdSchemaResourceLimitError` | Schema read or storage limit exceeded. | — |
| `ed_resource_limit` | `EdResourceLimitError` | ED manager size or line count limit exceeded. | — |
| `ed_format` | `EdFormatError` | Module is outside the safely readable ED manager subset. | — |
| `ed_read_error` | `EdReadError` | ED manager file is unavailable or has an unsupported encoding. | — |
| `ed_route_profile_not_found` | `EdRouteProfileNotFoundError` | Route snapshot is unknown or evicted. | — |
| `ed_route_read_error` | `EdRouteReadError` | Route dump path or root is unreadable. | — |
| `ed_route_format` | `EdRouteFormatError` | Incomplete configuration XML dump or malformed Configuration.xml. | — |
| `ed_route_resource_limit` | `EdRouteResourceLimitError` | Route dump read or snapshot storage limit exceeded. | — |
| `structure_not_found` | `StructureNotFoundError` | Configuration structure ID is absent from the cache. | `structures` — loaded configuration structures |
| `object_not_found` | `ObjectNotFoundError` | Metadata object is absent from the structure; suggestions lists similar names. | `suggestions` — similar object names |
| `project_not_found` | `ProjectNotFoundError` | Rules project or ED snapshot ID is not open. | — |
| `duplicate_project` | `DuplicateProjectError` | Rules project ID is already in use. | — |
| `path_outside_workspace` | `WorkspacePathError` | Write path outside the workspace and project rules directories. | `workspace` — workspace in agent paths, `writable` — all writable directories in agent paths |
| `file_not_found` | `FileLinkNotFoundError` | File or folder is missing, or the path is of the other kind. | — |
| `file_changed` | `FileChangedError` | File differs from the version the project knows; rules_diff, then expected_sha256. | — |
| `rules_save_errors` | `RulesSaveErrorsError` | Validation found errors; repeat with acknowledge_errors to write anyway. | — |
| `unknown_field` | `UnknownFieldError` | Field is outside the schema for this rule kind. | — |
| `duplicate_rule` | `DuplicateRuleError` | Code or name is already in use in its list. | — |
| `ambiguous_address` | `AmbiguousAddressError` | Address matches several rules or entities; qualify it explicitly. | — |
| `rule_not_found` | `RuleNotFoundError` | No rule was found at the address. | — |
| `dangling_reference` | `DanglingReferenceError` | Reference to a missing rule, object, property or value. | — |
| `count_mismatch` | `CountMismatchError` | Selection size differs from expected_count. | `matched` — rules selected by keys or filter |
| `preview_required` | `PreviewRequiredError` | Apply requires the preview hash of this batch. | `preview_hash` — hash of the current batch; pass it as expected_preview_hash |
| `edit_rejected` | `RuleEditError` | Rule edit was rejected. | — |
| `rules_format` | `RulesFormatError` | Rules file cannot be parsed or is outside the KD 2 format. | — |
| `structure_format` | `StructureFormatError` | Configuration structure cannot be parsed or is not the expected dump. | — |
| `project_config` | `ProjectConfigError` | Invalid projects file or unknown project, configuration or infobase. | — |
| `reference_unavailable` | `ReferenceUnavailableError` | Server skill folder with references was not found; set KD2_REFERENCE_DIR. | — |
| `rejected` | `Kd2Error` | Other server refusal (`Kd2Error`); see `message` for the reason. | — |
| `invalid_argument` | `ValueError` | Invalid argument value, such as an unknown severity or confidence class. | — |

<!-- tools:end — manual reference below; not changed by the generator -->

## Tool responses

Responses are JSON objects in MCP `structuredContent`. The keys below follow `Kd2Service`
(`src/kd_rules_mcp/service/`); nested fields appear here or in the response.

**Live KD 2 checks** (`live_*`): bases are `project.base` references to sandboxes with
`data_mcp` and a login in the project's `.dev.env`. The service does not use machine-local logins.
`data_access: {tool: vcexecutecode, argument: bslcode}` overrides execution tool/argument names.

- `live_status`: `status`, `base`, `plans`. Each plan has `plan`, `enabled`, `nodes`, `rules`.
  Nodes: `code`, `name`, `this`, `sent`, `received`, `ready`, `registrations`,
  `registration_tables` (metadata table name → positive count; zero counts are omitted).
  Rules by `exchange`, `correspondent`, `registration`: `present`; when present,
  `source`, `template`, `file`, `loaded`, `info` (original BSP version/date text),
  `record_hash` (all metadata resources and attributes), `binary`; binary rules add `size`,
  base64 `length`, SHA-256 `hash` in base64.
- `live_rules_dump`: `files` (`kind`, `path`, `size`, `hash`), `archive`, `folder`, `complete`,
  `records`. All chunks are verified before publishing any XML. File paths work with `rules_diff`.
  With `open=true` the stage `ОТКРЫТИЕ ПРАВИЛ` opens each file as a rules project (same path as
  `rules_open`) and adds `projects` (`kind`, `project_id`) for `rules_diff`, `rules_get`, `rules_validate`.
- `live_registration_check`: the object is given by exactly one of `ref` (UUID), `number` with optional
  `date` (`YYYY-MM-DD`; documents, business processes, tasks) or `code` (catalogs, characteristic types, charts
  of accounts, calculation types); another combination is refused before any call. A number or code first
  runs a separate read-only query in privileged mode (stage `ПОИСК`, saved as `lookup.json`): the value is cast
  to the type of the standard attribute and must cast back unchanged — a longer string is not silently cut, and a
  numeric number or code takes its plain form (`7`, not `007`); an object without the attribute (length 0) is
  refused. The query compares strings case-insensitively. One match continues with its reference and adds
  `lookup` (`by`, `value`, `date` as given, `ref`, `match` — `value`, `date`, `presentation` as stored) to the
  response; none fails with «объект не найден»; several fail with up to 20 `candidates` (`ref`, `value`, `date`,
  `presentation`) and `more` — codes unique only within an owner may repeat with the same presentation, `ref`
  tells them apart. Then one data-server call. Under selective registration («согласно правилам XML») an object
  whose conversion properties did not change is not registered on write even if it passes the rules — compare
  `written` with `recipients` and read `only_rules` hints. **By default (`write=true`) the object is written
  (documents in `РежимЗаписиДокумента.Запись`) inside a transaction that is always rolled back; effects of
  subscriptions outside the database (files, external calls, background jobs) are not rolled back.
  Pass `write=false` to only read.** Before the calculation the call refreshes the registration cache of its
  own data-server session: `cache` is `refreshed` (BSP `ОбновитьКэшМеханизмаРегистрацииОбъектов`) or, on older BSP
  without that procedure, `fallback` with `cache_warning` (reusable values reset plus BSP's own cache check; the
  answer may still use old rules after a rules change). Any other cache error fails the call. Response: `object` (`name`, `ref`, `presentation`, `new`, `modified`), `changes`
  (applied XML values), `plans_without_nodes`, `write` (`null` or `{error, rollback_verified}`; a mismatch
  between registration before and after the rollback fails stage `ОТКАТ` with both states), and `plans`:
  `plan`, `bsp`, `autoregistration`, `rules`, `no_rules` (no ПРО: BSP sends to every node), `nodes`,
  `registered` (`code`, `name`, `message`), `recipients` (BSP `ОпределитьПолучателей` on the object in
  memory; `null` with `recipients_skipped` for non-BSP plans and platform autoregistration),
  `recipients_error`, `written`, `only_written` / `only_rules` (`code`, `name`, `hint`) and `explanation`.
  `explanation`: `status` (`ok`, `partial`, `mismatch`, `unavailable`), `reference` (ПРО handlers may
  change the result), `reason`, `rules` with `object_filter` (`result`, `conditions`: `path`, `property`,
  `comparison`, `kind`, `expected`, `actual`, `result`, `dropped`, `algorithm`, `error`), `node_filter`
  (`consistent`, `conditions`: `path`, `op`, `attribute`, `table`, `comparison`, `query_operator`,
  `operand`, `nodes`) and `nodes` (`code`, `name`, `deleted`, `recipient`, `by_rule`, `mode`, `reason`,
  `failed`). Algorithm values in object conditions are executed the way BSP does before the filter;
  under an infobase security profile or after a failed algorithm the condition has no result.
  `recipients` and the write are the verdict; the explanation never changes them.
- `live_rules_check`: `report` with `loaded`, `rules` (`kind`, `loaded`, `info`), `messages`,
  `compatibility` (`null` or `{kind,text}` from BSP, without its picture resource).
  Conversion and correspondent share BSP's conversion-record loading flag/information.
  False flags stop the stage with its report, without writing rule records.
  A platform loading exception adds `report.error`; `report.rules` identifies the attempted
  kinds and `report.messages` preserves messages collected before the exception.
  Full-set loading first checks compatibility. `НекорректнаяКонфигурация` always fails.
  `УстаревшиеПравила` and `УстаревшаяВерсияКонфигурации` fail by default with a hint that a human
  may authorize `accept_version_mismatch=true`, equivalent to BSP's Continue button. With that
  input, the same code execution retries loading, keeps `compatibility` as a warning and succeeds
  only if BSP loads every rule. The two-file BSP loader has no compatibility-description argument.
- `live_rules_install`: preview includes current records and new file sizes/hashes;
  apply returns `backup` (`folder`, `manifest`, `complete`, `reasons`, `files`) and `report`.
  The backup's `manifest.json` stores both register records (`exchange`, `registration`),
  including `present=false` for an absent record. Schema `kd2-live-register/2` stores every actual
  metadata resource in `resources` and attribute in `attributes` as native 1C serialized strings;
  binary storage, source, filenames, debugging settings and BSP loading/filter flags are preserved.
  XML is also downloaded and verified. Installing the snapshot folder or its `manifest.json`
  restores all fields, deletes records that were absent and verifies each restored `record_hash`
  in the same stage. Legacy `/1` snapshots lack attributes: preview reports them as incomplete,
  and apply refuses restoration with a hint to create a new snapshot. An incomplete snapshot makes
  preview effects `irreversible=true` with a `reason`; it cannot be used for restoration.
  An unread current record prevents apply because its state cannot be checked safely.
  `accept_version_mismatch` has the same meaning as in `live_rules_check` and is bound into the
  preview hash. Rule records are written only after successful loading, including any approved retry.
  Apply checks cheap record state and the preview hash before downloading a snapshot. A change in
  backup completeness after a matching hash also requires a new preview.
- `live_nodes_setup`: preview lists required actions or no changes; apply returns `changed`.
- `live_exchange_run`: `message_path`, optional `query` (`count`, `columns`, first 20 `rows`).
  Stages stop after the first error; remaining stages have `status="ПРОПУЩЕНА"`.
  Query mismatch includes `expected`, `actual`, `rows` in the failed stage.
  Preview's registration-removal effect lists the correspondent's nonzero table counts and total.
  `expect_rows` requires `query`, checked before accessing a base. Disabled synchronization or
  an unfinished correspondent node stops execution before installing rules or registering data.
  For supplied rule files, `accept_version_mismatch` has the same meaning as in `live_rules_check`
  and is bound into the preview hash. Rule stages expose their report, including `compatibility`,
  in `data` on success or `report` on failure; later stages are skipped after a refusal.
  The `ЗАГРУЗКА` stage contains `data.messages`, `data.result` and `data.warnings`; BSP warnings
  remain visible and do not turn a successful exchange into an error. A loading exception adds
  `data.error`, preserves user messages in the failed stage and stops the server scenario.

Writing tools accept `mode="preview"` (default) or `"apply"` with `expected_preview_hash`.
The SHA-256 preview hash binds canonical JSON `{tool,inputs,state}`; another tool/input,
changed state, consumed hash or service restart requires a fresh preview. The latest preview is
stored separately per tool and canonical inputs; previewing another base does not replace it. Obtain human consent
before apply. Exchange effects explicitly identify irreversible registration removal,
message-number growth and target data changes.

`files` is a ZIP/folder path or a mapping of `exchange`, `correspondent`, optional `registration`
to XML paths. Both conversion files are required. Archives always travel in independent base64
chunks through a temporary file on the base server (default 48000 characters per chunk;
service attribute `live_chunk_size`, 4..96000, multiple of four). The complete server file's
size and SHA-256 are checked before loading/importing it. Message files use `.xml`, rule archives
use `.zip`. Cleanup runs in `finally`, targets only the path returned by creation and checks
that it is a file before deletion; directories are never deleted.
Cleanup failure is reported in the protocol and preserves the main result.

Execution results include `status`, `run_path`, `protocol_path`, `stages` (`stage`, `status`,
`duration_ms`, optional error details). All artifacts are under workspace `.live/<run>/`,
and paths use the agent's path mapping. Preview has `mode`, `preview_hash`, `effects`, `state`.

Live error codes: `live_base_refused` (role/access/login), `live_connect` (no TCP/TLS connection
after 3 attempts of 10 s; the request was not sent), `live_transport` (HTTP status, or the response
broke after sending — the code may have run), `live_protocol` (JSON-RPC or `isError`), `live_empty`
(code did not execute), `live_parse` (unexpected/truncated platform response), `live_code` (platform
exception), `preview_mismatch` (repeat preview), `live_stage` (stopped scenario; see `stages` and run
paths). Only the connection phase is retried: nothing reaches the base before it succeeds. SSE notifications are skipped until a response with the request ID.
Successful platform text, including JSON/base64, is returned byte-for-byte unchanged. Error texts
hide URLs/headers and whole credential echoes of at least four characters; short credentials
are never searched for in data. Rule writes/restoration reset BSP's registration mechanism cache.

**List page** (`slice_rows`, `page_view`, `src/kd_rules_mcp/service/views.py:54-75`):
`items`, `total`, `offset`, `limit` (up to 200), `has_more`.

**Rules project** (`_project_view`, `src/kd_rules_mcp/service/base.py:188`):
`project_id`, `kind` (`exchange` or `registration`), `source_path`, `saved_path`,
`modified` (changed since open/create/last save), `counts`, `name`.
Exchange rules add `source` and `target`; registration rules add `exchange_plan`.
Counts cover `pko`, `pvd`, `pod`, `algorithms`, `queries`, `parameters` and
`conversion` (filled conversion events), or `registration_rules`.
A private copy adds `private: true` to `rules_open` and its `rules_projects` row;
shared projects omit that key. `rules_open` adds `reused`; reused projects add
`source_changed` (file content differs from the version this project last opened or saved; a new
timestamp alone does not count). Reread with `rules_close` and `rules_open`. Private copies always have `reused: false` and omit `source_changed`.

**Edit result** (`edit_view`, `src/kd_rules_mcp/service/views.py:273`):
`address` and nonempty `warnings`, `skipped`, `not_applied`, `unresolved`, `disabled` lists.
Each list contains up to 200 rows; larger lists add `<key>_total`.

| Tool | Response keys |
|---|---|
| `project_list` | `workspace` in agent paths; `shared_mcp` without project prefixes; `projects` rows with `project`, `name`, `available` (project directory mounted), optional `folder` in agent paths, `configurations` (`structure_id`, `dump`, `extensions`), `bases` (`role`, `configuration`, `connection`, `login`; sandbox adds `data_mcp`/`data_mcp_server`), `code_mcp`, `code_mcp_server`, optional `rules_dir` (`path`, `writable`), `exchanges` (`plan`, `projects`). `login` is a boolean based on `logins` in `projects.local.yaml` or `IB_USER` in `.dev.env`; without the local settings file, only `.dev.env` is used. Login names and passwords are never returned: `connection` is the catalog connection string (`File=…;` or `Srvr=…;Ref=…;`) without `Usr`/`Pwd` pairs, for starting Designer. `code_mcp`/`data_mcp` match project `.mcp.json` names; `*_server` names have project prefixes for calls from the server repository. `structure_id` is the ID used by `structure_load_project`; writable `rules_dir` accepts `rules_save` |
| `structure_load_project` | Same as `structure_load_xml`, plus `project` and `configuration` |
| `structure_list` | `structures`: `structure_id`, `configuration`, `synonym`, `version`, `source`, `source_path` in agent paths, `extensions` as a path list (not a JSON string), `loaded_at` |
| `structure_load_xml`, `structure_load_md83exp` | `structure_id`, `reused`, `counts`, `elapsed_s`, `message`; unresolved types add `unresolved_total` and `unresolved_top` (up to 20). XML dumps with the KD 2 executor add `kd2_handlers`: `mode` (`text` — handler text from the rules file, `module` — configuration data processors, `unknown` with `reason`: a condition or method that cannot be decided from the code), `extension` that returns rule text and a `note`, `problems` (up to 5) and `problems_total` — extension methods whose parameters do not fit the configuration: the platform skips them, the rest of the extension works. After editing `.bsl` by hand use `force` |
| `structure_objects` | List page: `name` (`Вид.Имя`), `type_name`, `synonym` |
| `structure_object` | `name`, `type_name`, `kind`, `synonym`, `attrs`, `properties` page. A bare name (`ФизическиеЛица`) returns its unique match; multiple matches give `object_not_found` with full names. Similarity search uses the bare name. Property qualifier `date_parts` occurs only for `Дата`; `fill_checking` is present when known from XML (`ShowError`/`DontCheck`) |
| `structure_values`, `structure_plan_content` | List page; plan items contain object types and automatic registration flags |
| `structure_compare` | `counts`, `limit`, `added_objects`, `removed_objects`, `added_properties`, `removed_properties`, `changed_properties`, `added_values`, `removed_values`; each list is limited to `limit`. Property key: `Вид.Имя\|path\|kind`; `\|parent kind` is appended only when a table section and a register record set of the document share that key |
| `match_objects` | List page: `confidence`, `auto`, `source`, `target` (`Вид.Имя`), `synonym`, `note`; `по составу` rows add `share` (rounded to 0.01) and `common`; `by_composition` (`pairs`, `ambiguous`) before `text`/`confidence`/page filters, absent when `confidence` selects a name or synonym class |
| `match_properties`, `match_values` | List page: `confidence`, `auto`, `source`, `target` (`name`, `kind`, `path`, `synonym`, up to five `types`), `path` (ПКС path), `note`. With both `rules_project_id` and `code`, `match_properties` adds `covered` and, for covered pairs, `pks` addresses of that ПКО. `uncovered` returns only uncovered pairs. Without both parameters, coverage keys are absent; supplying only one gives `invalid_argument`. `match_values` may add `nearest` on a source row with `нет пары`: up to three similar target values `{name, score, taken}` (`score` rounded to 0.01, `taken` if that target already has a pair in this response). The field is omitted when nothing is similar enough, never an empty list. `nearest` is a hint, not a pair: the row stays `нет пары` with `auto: false`. Paired rows, target-only rows and `match_properties` never include `nearest` |
| `rules_open` | Rules project, `reused`; reused project adds `source_changed`; private copy adds `private: true` and `reused: false` |
| `rules_create` | Rules project |
| `rules_overview` | Rules project; `groups` only for sections containing groups (`pko`, `pvd`, `pod`, `algorithms`, `queries`, registration `registration_rules`): document-ordered `{path, count}` rows, counting rules directly in each group |
| `rules_projects` | `projects` list; private copies add `private: true` |
| `rules_close` | `project_id`, `closed`, `snapshot_removed` |
| `rules_list` | List page: `address`, `code`, optional `group` path separated by `/`, populated row fields, flags `Отключить`/`ИспользуетсяПриЗагрузке`, `pks_count`. `КодПравилаКонвертации` has no trailing spaces. `conversion` returns one row: `address=Конвертация`, filled `events` count and optional event `names`. `registration` rows: `address` (`ПРО «ОбъектМетаданныхИмя»`, repeated objects add `#N`), `ОбъектМетаданныхИмя`, `code`, `disabled`, `filters`, `handlers`, optional `group`. Exchange sections on registration projects are rejected with the available `registration` section. `pks` spans all ПКО: `address`, ПКО `code`, `source`, `target`, `search`, `disabled`; `text` searches source/target names. Other sections search all row values case-insensitively |
| `rules_get` | `kind`, `title`, optional `group`, `attrs` (`ПравилоКонвертации` stripped of trailing spaces), `fields` (texts truncated at 2000 characters, `КодПравилаКонвертации` stripped), `sides` for ПКС, `properties` (`total`, `items`; ПКС `conversion` stripped), `values` (`total`, `items`), `nested`. ПКО always has `address` and `properties`; absent `Свойства` means `total=0`. `conversion`: `address=Конвертация`, `events` (`name`, full `lines` count, `text` truncated at 2000), `header` (format version, configuration names, date and other stored header fields). `pro`: `address`, `code`, `ОбъектМетаданныхИмя`, `disabled`, `Валидное` (ЗПР:289-293), optional `ОбъектНастройки`/`РеквизитРежимаВыгрузки` (node attribute name, ЗПР:309-311), `ОтборПоСвойствамПланаОбмена`/`ОтборПоСвойствамОбъекта` trees (`operator`, `items`; root `И`, ЗПР:1203; leaf comparison/value, group `group`), `handlers` (`name`, `lines`, `text` up to 2000: `ПередОбработкой`, `ПриОбработке`, `ПриОбработкеДополнительный`, `ПослеОбработки`, ЗПР:327-349), nonempty `fields` (name, description, comment, type). Other kinds on registration projects are rejected with `pro` and `registration` guidance |
| `rules_save` | `project_id`, `path`, optional `history_path` (previous version kept in `.history`), optional `replaced` {`sha256`, `known: false`} (the replaced file was never opened or saved by this project), `snapshot_saved: false` only when the project snapshot could not be written, `size_bytes`, `counts`, `validation` (`errors`, `warnings`, optional `info`, `skipped` count, `by_check`, `text`, `structures` {`source`, `target`, `exchange_project`} actually used, optional `dropped` — remembered inputs no longer available, e.g. `source:<id>`), `saved_with_errors`; with `saved_with_errors: true` also `errors` (first 50 issues: `level`, `check`, `address`, `message`) and `errors_total`. Validation is the same as `rules_validate`; without explicit structures it reuses the inputs of the last `rules_validate` of this project; their IDs (not the structures) are kept in the project snapshot and survive a server restart. Path refusals and `file_changed` come before validation. Validation errors without `acknowledge_errors` give `rules_save_errors` with `validation`, `errors`, `errors_total`; nothing is written and the project stays modified |
| `workspace_list` | `workspace`, `folder` (agent paths) and a list page of one level, folders first: `type` (`folder`/`file`), `name`, `path`; files add `size_bytes`, `modified_at` (UTC), `sha256` (hex) with `hashes: true`, `project_ids` (open rules projects that opened or saved this file); `missing: true` instead of size and time when the file disappeared during the call. Dot folders and links leading outside are not listed; `.history` opens by explicit path |
| `rules_pack` | `path`, `manifest` (sibling `.manifest.json`), `size_bytes`, `sha256`, `load_with` (how to load into БСП, old and 3.1.12+), `files` (`file`, `path`, `size_bytes`, `sha256`, `rules`), `warnings` |
| `rule_create`, `rule_update`, `rule_delete`, `pko_create_from_candidates` | Edit result; `warnings` rows are `<check>: <text>`. Absent list keys mean empty lists |
| `rule_update_many` | `owner`, `kind`, `count`, `updated`: one edit result per target |
| `rules_validate` | `summary` (`errors`, `warnings`, `skipped`, `by_check`, `text`), `skipped` (`check`, `reason`), `issues` page (`level`, `check`, `address`, `message`). `level` accepts `ошибка`, `предупреждение`, `error`, `warning` case-insensitively; other values give `invalid_argument` with allowed values before validation |
| `rules_upgrade_check` | `structures` (per side `old`/`new`: `id`, `config_name`, `config_version`), `counts` (`new`, `changed`, `gone`, `same`, `affected`, `affected_used`, `mentions`, `gone_object_removed`, `structure` per side or `null`), `summary` (always names what was not checked), `warnings`, `skipped` (`check`, `reason`, `run`: `old`/`new`/`both`), one page of `section` in `items`. `new`/`gone`: issues as in `rules_validate`, `gone` adds `object_removed`. `changed`: same check and address, `old_*`/`new_*` level and message. `affected`: `address`, `side`, `object`, `object_removed`, `disabled`, lists `removed`, `changed`, `added`, `values_removed`, `values_added` with `*_total` and `*_used_total`; an absent list or number means none. Items: `path`, `kind`, `parent_kind`, `used_by`, `used_by_disabled`, `types_added`/`types_removed` (first 5 plus totals), changed qualifiers; up to 20 used and 5 unused per list. `mentions`: `address`, `event`, `line` within the handler, `name`, `side`, `by` (`full_name` is exact, `name` is a bare property name and often another object), `fragment` |
| `rules_diff` | `left`/`right` (`project_id` or agent `path`), `kind` (`exchange`/`registration`), `detail` (`full`/`brief`), `ignored_fields` (empty with `include_header`, otherwise `ДатаВремяСоздания` and `Ид`), `summary` for nonempty sections (`added`, `removed`, `changed`, optional `moved`), `changes` page. Full rows: `section`, `address`, `change`; field changes add `field`, `old`, `new`, `handler_diff`; added algorithms/queries/parameters add `size` and first body lines in `preview`. Long `handler_diff` keeps added/deleted lines around a truncation marker. Brief rows contain only `section`, `address`, `change`; summary still counts all changes. Registration rules match by metadata object: group transfer is `moved` with `group` old → new; filter change is `changed` with filter text; lost filter/handler is a separate `removed` row. Allowed detail values: `полный`, `кратко`, `краткий`, `full`, `brief`; others give `invalid_argument` |
| `handlers_export` | `folder`, `count`, `removed` (previous wrappers removed), `files` (`file`, `address`, `event`), `has_more` |
| `handlers_extension_build` | `folder`, `instruction` (paths), `extension`, `version` (content hash), `exchange_plan`, `processors` (`direction`: `export`/`import`, `name`, `replaces`: standard processor or `null` when the configuration has none, `handlers`), `algorithms` (count; they stay in the rules file), `warnings` |
| `handlers_locate` | `found`; if found: `address`, `event`, `handler_line`; otherwise `file`, `line` |
| `registration_build` | Rules project plus `warnings`. A missing filter attribute warns but does not prevent creation. Unknown object/filter keys give `invalid_argument` with allowed keys before building. When updating an open registration project, missing previous filters/handlers add per-rule warnings and `losses` (`address`, `filters`, `handlers`). Warnings do not alter the build result |
| `correspondent_draft` | Rules project plus `draft`, `missing`, `notes`, `handlers_total`, `handlers` (`address`, `event`, `note`, `code`), `disabled_total`, `disabled` (`address`, `reason`). Conversion events appear once each, with a note to transfer them manually once for all rules. `reason` identifies a missing mirrored source or reverse-target property/type. A missing ПКО for a type is reported in `notes` and its reference is cleared |

### Configuration structures and candidates

Metadata kinds include `Справочник`, `Документ` and `Перечисление`.

Project paths and extensions come from `projects.yaml`. XML cache fingerprints use
`Configuration.xml` and `ConfigDumpInfo.xml`; load results contain counters and unresolved types.
The earlier MD83Exp estimate was about one minute per 1 GB, not a performance guarantee.
A cached structure ID can be `zup-full`; object names accept `Вид.Имя`, e.g. `Документ.Ведомость`,
or a KD type name.

Confidence values stay `точно` (exact), `синоним КД` (KD alias), `по синониму` (synonym suggestion),
`по составу` (composition suggestion, objects only), `нет пары` (unmatched). `по составу` pairs objects of one
kind left without an exact or synonym pair: header attribute, dimension and resource names (enumeration and
route point value names), case-insensitive, minus names found in at least 15 % of that kind's objects in either
structure with 20 or more such objects; Jaccard share at least 0.7 and at least 5 common names; a pair is returned
only when neither side has another pair above the threshold. Rows carry `share` and `common`; the
`match_objects` response adds `by_composition` (`pairs`, `ambiguous` — withheld pairs above the threshold) unless
`confidence` selects `точно`, `синоним КД` or `по синониму`, in which case the class is not computed (the
`нет пары` filter still computes it, so composition pairs never appear as unmatched). `match_properties` rejects
`по составу`. Two standard configurations may contain hundreds of objects.
Matching follows KD automatic rules.

### Rules projects, addresses and edits

`rules_open(private=true)` always creates `<file-id>-p<N>` with `reused=false`. It neither reuses nor
changes the shared project of the same path; later opening without `private` cannot find that copy.
Private copies also have persistent workspace snapshots.

The default `rules_create` ID is
`new-<source_structure>-<target_structure>`, with `-2`, `-3`, etc. if occupied.
`correspondent_draft` derives a unique ID from `corr-<project_id>`; registration derives one from
`reg-<exchange_plan>`. Unsafe characters in generated labels are normalized or hashed.
Explicit occupied IDs are rejected. See [workflow.md](https://github.com/egordoronchenko/kd-rules-mcp/blob/main/docs/workflow.md) for project lifecycle.

Shared `kind` values are `pko`, `pks`, `pks_group`, `pkz`, `pvd`, `pod`, `algorithm`,
`query`, `parameter`, `conversion`, `pro`. `conversion` is the one set of conversion events per
exchange file; creating/deleting it separately is rejected. `pro` is read with `rules_get` on registration
projects; `rule_create`, `rule_update` and `rule_delete` do not accept it (build registration rules with
`registration_build`). `rule_update` without fields is rejected.

Shared `key` syntax:
- ПКО/ПВД/ПОД: rule code; algorithm/query/parameter: name.
- ПКС: `group/…/target-property`; empty target uses the source name; parameter ПКС uses
  `ИмяПараметраДляПередачи`. Group segments use the same path syntax. Ambiguous siblings add
  `[поиск]`, both names separated by `→`, and only then `#N` as needed. Legacy source-qualified
  and `#N` addresses still identify the same rule.
- ПКЗ: source value name.
- ПРО: metadata object (`ПРО «Справочник.Имя»`, repeats add `#N`) or rule code.
- `conversion`: empty string or `Конвертация`; responses use `Конвертация`.

`owner` is the owning ПКО code for `pks`, `pks_group` and `pkz`; otherwise leave it empty.
`group` is a path of group codes separated by `/`, e.g. `Справочники`; empty means list root.
It applies only to `pko`, `pvd` and `pod`. Supply optional side structures to check objects and
properties; omitting a structure skips its checks.

`fields` maps tags/attributes to values, e.g. `{"Наименование": "…", "ПриВыгрузке": "<code>"}`.
ПКС sides use nested maps: `{"Источник": {"Имя": "…", "Вид": "…", "Тип": "…"}}`.
See the edit tool descriptions above for atomic refusal and conversion-event restrictions.

All targets receive the same nonempty field map, e.g. `{"НеЗамещать": true}`, including nested
side maps above. `keys=null` selects all rules of that kind except `except_keys`; explicit `keys`
select addresses directly. ПКС paths and ПКЗ names use the shared syntax, including `[поиск]`/`#N`
qualifiers.

`rules_overview.counts.conversion` counts filled conversion events; `rules_list` section
`conversion` contains one row, while `pks` lists ПКС across all ПКО.
`rules_get` truncates handler text at 2000 characters; its `limit` caps child ПКС/ПКЗ lists at 200.
Compact child ПКС rows expose nonempty `handlers` (names of `ПередВыгрузкой`, `ПриВыгрузке`,
`ПослеВыгрузки`), nonempty `ИмяПараметраДляПередачи` and true `ПолучитьИзВходящихДанных`.
Absent flags mean empty/false. Standalone ПКС still exposes its stored `fields`/`attrs`;
use `handlers_export` for complete handler code.

### Saving, packing and validation

`rules_save` accepts workspace paths (relative paths start at its root) or absolute paths under
project `rules_dir` from `project_list`. Overwriting preserves line endings of unchanged lines.
Other write paths give `path_outside_workspace` with `workspace` and `writable`; so do the service folders
`.projects` and `.history` of the workspace, in any letter case.

**Someone else's change is not overwritten.** A project remembers the SHA-256 of every file it opened or saved.
With `overwrite: true` the file on disk must still be that version; otherwise the file is not replaced, the project keeps
its edits and the error is `file_changed` with `path`, `sha256` and `modified_at` of the version on disk. Then:
`rules_diff(left=<file>, right=<project_id>, include_header=true, order=true)` → move the foreign changes into the
project (without these flags the diff hides the rules ID, date and order, so zero changes do not mean equal files) →
`rules_save(…, overwrite: true, expected_sha256: <sha256 from the error>)`. `expected_sha256` replaces exactly that
version: another change gives `file_changed` again. If the file is gone, `sha256` is null; save without
`expected_sha256`. `expected_sha256` does not replace `overwrite`. A file the project never saw is replaced with
`overwrite: true`, and the response says so in `replaced` (absent when the bytes were already the same); if it appears or
changes during the call, `file_changed`. Clients sharing one project share its known versions:
there `file_changed` does not appear, use `rules_open` with `private: true`.

**Previous versions.** Before replacing a workspace file with different content, the server copies it to
`.history/<file path>/<UTC time>-<8 hex>.xml` and returns `history_path`; the last 30 versions of each file stay.
If the copy fails, the file is not replaced; the same goes for a link inside `.history` and for a file that is a hard
link to a kept version. A file that already has the same bytes is not rewritten. If writing the file fails halfway (disk full), the previous content is put
back and the call fails with `rejected`; if that fails too, the message names the copy if there is one. `snapshot_saved: false` in a
successful response means the file is written but the project snapshot is not: save again before a server restart.
List the versions with `workspace_list(folder=".history/<file path>")`, open one with `rules_open`. Files in `rules_dir` are not copied: git of that project keeps their history.

`rules_pack` accepts a kit directory (e.g. an exchange plan directory under `rules_dir`) with
`ExchangeRules.xml`, `CorrespondentExchangeRules.xml` and optional `RegistrationRules.xml`,
or explicit files. ZIP entries preserve bytes and use the required БСП names.
Two files load through `Правила конвертации объектов`; adding registration uses
`Загрузить правила синхронизации`; `load_with` names the form. БСП 3.1.12+ forms no longer take a file:
`load_with` then names the `kd2-rules-file-load.cfe` release extension for a three-file kit and
`live_rules_install` or `ЗагрузитьПравила` code for a pair. Each file is checked for its kind.
`warnings` reports mismatched parts: a non-mirrored correspondent or registration for a different
configuration. The default ZIP is `<folder-name>.zip`, or `<exchange-file-stem>.zip` without a folder,
under the workspace. A supplied path may be in workspace or `rules_dir`. `sha256` of the archive and of
each file is base64 SHA-256 of the bytes in the ZIP — the same form as the rules `hash` of `live_status`
and `live_rules_dump`. BSP stores each file of a loaded kit unchanged (`ПравилаДляОбменаДанными`
manager module: kit 678–685 and 794–804, conversion pair 485–491 and 613–618), so equal file hashes
mean the base runs this kit.

Next to the ZIP `rules_pack` writes `<zip-stem>.manifest.json` (never inside: БСП counts every file of the
unpacked archive). It records `format` (`kd2-rules-pack/1`), `server_version`, `created_at`, the archive
(`file`, `size_bytes`, `sha256`) and per file: `role`, `file`, `path`, `size_bytes`, `sha256`, `rules`
(name, sides, `id`, `created_at`, `format_version`, configuration versions from the header) and
`rules_project`. `rules_project` links the file to the rules project whose last `rules_save` wrote exactly
these bytes: `project_id` and `structures` (`source`/`target`: `structure_id`, origin, `input_hash`, and
`project`/`configuration` for a project dump). Otherwise it is `null` with `rules_project_reason`
`not_tracked` (no such project, or a snapshot from before 1.17) or `changed_since_save`. An existing
manifest is replaced only with `overwrite`, like the ZIP. `rules_save` of an unchanged project writes the
same bytes again: `ДатаВремяСоздания` and `Ид` are set when the project is created, not on save.

`rules_validate` returns the result, skipped checks and a page of issues. For registration,
`source_structure` contains the exchange plan. Supplying `exchange_project_id` checks that each
plan-content object has an enabled ПВД; omitting it skips that check. Exchange projects ignore
this parameter. `rules_diff` compares same-kind rules without XML noise, returning section counts
and a page of changes. `detail=null` means full; brief keeps addresses only.
`rules_upgrade_check` runs the `rules_validate` checks on the previous and the updated structures and returns the
difference. Previous structures default to the last `rules_validate`; passing any of `source_structure`,
`target_structure`, `exchange_project_id` replaces all three. At least one new structure is required; the other side
keeps the previous one. `level` applies to `new`, `changed`, `gone`. The project and its remembered structures stay
unchanged, so run `rules_validate` with the new structures before `rules_save`.
`handlers_export` writes handler/algorithm wrappers for a syntax checker, which the agent calls
separately; `handlers_locate` maps its errors back to rule/event/handler lines.
`handlers_extension_build` answers `handlers.module_*`: BSP 3.1.12.381 runs handlers from configuration data
processors, not from the rules file. The kit holds extension sources with processors built from enabled handlers
of the rules: export events of `project_id`, import events of `correspondent_project_id`. `structure_id` is the
configuration that runs them, loaded from an XML dump. Rejected when that BSP runs rule text or the way is unknown;
an extension that returns rule text (1C ships one) also makes the kit unnecessary: see `kd2_handlers` of `structure_load_*`.
The same rules files must also be loaded into the base: algorithms run from there. Installing the kit and turning
off extension safe mode is a human step; in safe mode the interception is silently ignored.

### Registration and reverse rules

Without explicit `objects`, an exchange project's ПВД can select registration objects.
When replacing selected filters, other rules remain unchanged.

The `objects` parameter table above lists object/filter keys and operators.
Filter groups also support node-attribute constants (`constant=true` with a literal `object_property`)
and tabular-section values (`[ТабличнаяЧасть].Реквизит`).
Unknown comparison/group operators give `invalid_argument`.

Disabled ПКС reasons name missing source/property/type in the reverse target structure; missing
ПКО type references are cleared and reported in notes. `target_structure` is the original source,
now the reverse target. `limit` caps handlers, disabled properties and notes.

### Retargeting registration rules

`registration_retarget` copies an open **registration** project to another exchange plan. It never
edits the source document or its file. Handler code remains unchanged; old names in code must be
reviewed by the agent and acknowledged before writing. Tool messages and notices are in Russian.

The required `source` object selects exactly one configuration dump:

- `{"project": "demo", "configuration": "full"}` uses `project_list` settings; configuration defaults
  to `full`. `extensions: null` or omission uses the configured extensions; `extensions: []` disables them.
- `{"configuration_path": "C:/Demo/Configuration", "extensions": []}` uses an explicit dump directory.
  Only the listed extensions are read, in their given order.

`node_properties` maps old node field names to new names. Keys may be `Name`, `[Table]`, or
`[Table].Name`; values are individual new names, without brackets or paths. `structure_id` is optional:
fields are always checked against the selected dump and its explicit extensions, even without it.
A supplied structure must come from that same dump and extensions and have their current fingerprint.
Omitting `structure_id` does not emit `registration.structure_unchecked`: the dump is required
and supplies the same field and type checks. An unreadable dump refuses the build.
Names are matched case-insensitively; `registration.property_case` reports names normalized to
metadata spelling in the output XML, including the linked node-property tables.
Mappings cannot merge two node fields, including through differences in case.
Absent mapping keys are reported in `unused_keys` and do not participate in collision checks.
`[Table]` without a field always blocks writing: BSP cannot build its query condition.
Existing fields are checked against the comparison's declared constant or object-property type
(boolean, date, number, string, or a named reference). Incompatible types emit a blocking
`registration.attribute_type`; unknown types or unresolved reference dereferences emit
`registration.type_unchecked`, require acknowledgement, and head the “Перенос неполон” instruction
block. Primitive fields cannot be dereferenced. `РеквизитРежимаВыгрузки` must be a header field of
type `ПеречислениеСсылка.РежимыВыгрузкиОбъектовОбмена`.
Composite object-property types need at least one type in common with the node field.

`own_attributes` is an optional list of `{name, type, synonym}`; only `type: "Булево"` is supported.
Supply it together with `extension: {name, prefix}`. Existing fields, prefix violations and attributes
owned by another explicit extension are refused. An own attribute supplies only a header field
without dereferencing, used in a comparison with a verified boolean value. It never supplies a
tabular section or its fields (`[Table]`, `[Table].Name`), a dereferenced path (`Name.Field`),
or `РеквизитРежимаВыгрузки` (which requires unload-mode enumeration values). Other comparison types
or unknown value types block writing. A KD2 constant with no `ТипСвойстваОбъекта` cannot prove a
boolean comparison even if its text is `true` or `false`; a missing constant type blocks writing
also for an existing field because BSP cannot load it. `node_values` is an optional instruction table:
`{source, target, instruction?}`. Without own attributes and extension the kit contains exactly the
rules XML and instruction, with no generated extension. Enabling `deletion_mark_filter` also adds
a kit manifest; extension kits always include one.
Empty rules or rules with every rule disabled or invalid refuse with `registration.empty_rules`: this file
replaces registration for the whole plan.

Each `node_properties` value may also be `null` (remove matching plan-filter leaves),
`{"name": "SendBank", "value": true}` (rename and change the boolean comparison constant), or a
nonempty list of those objects (replace one leaf by their AND at the same position; inside OR, use
a nested AND group). Replacements require `ЭтоСтрокаКонстанты=true`, `ТипСвойстваОбъекта=Булево`,
and a verified boolean target header field. Otherwise `registration.attribute_type` blocks write.
These values cannot replace `РеквизитРежимаВыгрузки`. Empty groups created by removal are removed;
an emptied plan filter remains an empty block. String values retain the existing rename behaviour.
Decisions apply to every matching leaf across rules; different decisions per rule require separate
projects/calls. This mapping does not delete a whole registration rule.
Preview `counts` include `replaced_leaves` and `removed_leaves` (per original leaf), and `changes`
is a paginated list of `{address, leaf, before, after, action}`. The instruction has a “Что заменено”
table. All supplied decisions participate in the preview hash.

Plan membership is always read from the selected dump's `ExchangePlans/<plan>/Ext/Content.xml`,
including explicit extension additions. `registration.plan_membership` requires acknowledgement:
the rule cannot run until its object is added to the target plan. The instruction lists those rules
under “Правила для объектов вне состава плана”. Missing or unreadable content emits acknowledged
`registration.plan_content_unchecked`. Content snapshots participate in the hash; checking against
a structure or directly against the dump produces the same result. Old kits with unchecked content
now need a fresh preview and acknowledgement; the registration XML is unchanged by this check.
A project without a source file refuses with `registration.source_required`; save it with `rules_save`
and reopen the file with `rules_open`. `registration.already_targeted` refuses only when the plan
is already targeted, the mapping is empty and `deletion_mark_filter` is false; old fields may be retargeted,
and explicitly supplied absent keys remain unused.

`deletion_mark_filter: true` adds an object filter `ПометкаУдаления = false`, ANDed with existing
filters, to each enabled rule whose object has that standard property in the target configuration.
The default is false. The standard property is read from metadata. BSP checks the filter at unload
only for catalogs, documents, characteristic/account/calculation charts, business processes and tasks.
Other kinds with the property (such as exchange plans) are skipped as `unsupported_kind`.
With no `structure_id`, the same metadata reader supplies standard properties from the selected dump;
read object files and plan content participate in the preview hash. Disabled rules and objects without
the property are skipped silently. Any existing filter on the property is preserved and reported.
The `deletion_mark_filter` response contains `enabled`, `added`, `skipped` and `skipped_by_reason`
(`disabled`, `invalid`, `unsupported_kind`, `no_deletion_mark`, `existing_filter`, `object_unchecked`).
Enabled previews also return `mode_rules`: the number of active eligible rules with a node unload-mode
field. Each has a paginated `registration.deletion_mode` notice and an instruction-table row with its
rule address and field name. Only `Валидное="true"` rules are active; false or absent is inactive,
like disabled rules (BSP ЗПРО:289–292,1065–1085).
The manifest records `deletion_mark_filter: true` only when enabled. When false, kit bytes and hashes
match the version before this option; the manual kit preserves all notices in its incomplete block.
Instructions explain modes once and list rules/fields; missing-rule objects share one explanation
and object list. Tool notices and acknowledgement IDs remain per rule/object.

Deletion notices are paginated with the other notices. These require acknowledgement before write:
`registration.deletion_missing_rule` (plan member without an enabled rule),
`registration.deletion_partial` (some rules gained the filter, another active rule lacks a proven guard),
`registration.deletion_handler` (preserved handlers or value algorithms may alter filters or recipients),
`registration.deletion_mode` (node unload mode cannot be checked statically),
`registration.deletion_unchecked` (object metadata is missing), and `registration.deletion_existing`
when the existing filter cannot be proven to be a root boolean equality to false. A clear existing
root equality only emits an informational notice. The instruction starts with required notices and
explains conditional unload modes, receiver UID matching, initial unload and closed-period limits.
Static checks do not prove deletion delivery; verify an ordinary catalog item and a posted document
in a test exchange.

Node modes have different deletion behaviour. `По условию` or an empty mode uses the filter.
`Выгружать всегда` bypasses it. `При необходимости` sends the mark as deletion even without this
filter, but unmarking does not register the object until its next change: rewrite it or register it
for sending after unmarking. `Вручную` and `Не выгружать` remove marked objects from registration
without sending deletion; initial unload skips marked objects except for nodes with `Выгружать всегда`
(BSP ОДСоб:2958–2972). Mode notices, the instruction
table and test step 2 explicitly explain the additional rewrite for on-demand catalogs.

Example with fictional names (first open the source using `rules_open`):

```json
{
  "project_id": "demo-registration-1234",
  "exchange_plan": "TargetPlan",
  "node_properties": {"OldDate": "DateStart", "OldFlag": "reg_Flag"},
  "source": {"project": "demo", "configuration": "full"},
  "structure_id": "demo-full",
  "deletion_mark_filter": true,
  "own_attributes": [{"name": "reg_Flag", "type": "Булево", "synonym": "Флаг узла"}],
  "extension": {"name": "reg_Registration", "prefix": "reg_"},
  "node_values": [{"source": "OldFlag", "target": "reg_Flag", "instruction": "Перенести значение"}],
  "mode": "preview"
}
```

Preview writes nothing. The response contains `counts` (`rules`, `renamed_leaves`, `untouched_leaves`,
`unused_keys`, `code_mentions`), the `unused_keys` list, `files` (`path`, `sha256`, `bytes`),
`preview_hash`, `output_path`, `status`, `message`, `written`, `runtime_verified: false`, and
`required_acknowledgements`. `notices` uses `items`, `total`, `offset`, `limit`, `has_more`;
repeat preview with `offset` and `limit` (1…200) to page through all notices. Paging does not change
the hash. Each notice has a stable `id`, `check`, `address`, `message`, `blocking`, and
`requires_acknowledgement`; field notices also have `leaf` and the full `reference`, missing-field
notices include `property_name`, and code mentions have
`event`, `line`, and `name`. Line numbers refer to the handler or value algorithm, starting at 1.

For write, send the same inputs with `mode: "write"`, `expected_preview_hash: <preview_hash>`, and
`acknowledged_notices: <required_acknowledgements>`. A missing field blocks writing unless an own
header boolean attribute will provide that exact reference and comparison; acknowledgement cannot
override that block. Incompatible types and bare tabular-section references also block writing.
A blocked extension preview has an empty `files` list because delivery refused
to render an unsafe kit. Code mentions and unsaved project edits require their notice IDs and appear
at the start of the instruction, as do acknowledged unknown-type notices. Status is `ready` or
`blocked` in preview, `written` after publication, and `unchanged`
for repeated identical writes (`message: "Без изменений."`). Installation and live exchange remain
separate steps.

The computed output directory is
`workspace/registration-retarget/reg-<owner-hash>/kit`. An atomic ownership receipt sits beside
`kit`, outside the two-file manual kit. It survives server restarts. The owner includes the source
project and source file path, target dump, ordered extension paths, plan and extension identity.
The manifest hashes `input_hashes.source_rules` from the input model in memory and `source_file`
from disk separately. Semantic differences produce `registration.unsaved_changes`; the source stays intact.
Changed or foreign files, extra directories,
symbolic links and junctions are refused, as for ED authoring kits. Source rules and target input
hashes are checked again before publication.

Errors contain `code` and a Russian `message`. Lower-layer refusals carry `failures` with addresses:
`registration.not_registration`, `registration.invalid_name`, `registration.duplicate_target`,
`registration.property_clash`, `registration.invariant`, `registration.retarget`,
`registration.delivery`, `registration.delivery_profile`, `registration.plan_not_found`,
`registration.attribute_clash`, `registration.attribute_prefix`, `registration.extension_clash`.
Service refusals are `registration.snapshot_mismatch`, `registration.missing_attribute`
(`failures` contains blocking notices), `registration.stale` (current `preview_hash` when available),
`registration.ack_required` (`required_acknowledgements`, `preview_hash`),
`registration.owned_content_changed`, `registration.source_required`, `registration.empty_rules`,
`registration.already_targeted`, `registration.path`, and `registration.io`. Invalid parameter
types or fields use `invalid_argument`; unknown project/structure IDs use the usual project/structure codes.

## KD 2 errors by tool

Derived from `Kd2Service` and lower layers; this is not an exhaustive test enumeration.

| Situation | Code | Tools |
|---|---|---|
| Configuration structure not loaded | `structure_not_found` | All tools taking a structure ID |
| Object absent from structure | `object_not_found` | `structure_object`, `structure_values`, `structure_plan_content`, `match_properties`, `match_values`, `pko_create_from_candidates` |
| Rules project not open or closed | `project_not_found` | Tools taking a rules project ID |
| Explicit new project ID occupied | `duplicate_project` | `rules_create`, `correspondent_draft`; `registration_build` updates existing registration IDs and rejects exchange IDs with `rejected` |
| Write path outside workspace/`rules_dir`, in `.projects`/`.history`, or (handler tools) a link in place of a file or subfolder of the new or previous kit, or any `*.bsl` link in the `handlers_export` folder; listed folder outside the workspace or in `.projects` | `path_outside_workspace` | `rules_save`, `rules_pack`, `handlers_export`, `handlers_extension_build`; `workspace_list` |
| File on disk is not the version the project opened or saved, or not the one in `expected_sha256` | `file_changed` | `rules_save` |
| Listed folder does not exist | `file_not_found` | `workspace_list` |
| Read path unavailable/not found, unconfigured project directory, `handlers_locate` before export, negative offset, mismatched rule kinds, empty batch fields | `rejected` | `structure_load_*`, `rules_open`, `rules_pack`, `rules_diff`, `handlers_locate`, `rule_update_many`, lists. Missing files inside workspace/project/`rules_dir` report file-not-found; paths outside mounted directories report an unmounted path |
| Rules file or project snapshot cannot be parsed, or rules hold a character forbidden in XML and are not written | `rules_format` | `rules_open`, `rules_pack`, `rules_diff`, `rules_save`, access to a corrupt project snapshot |
| Configuration structure cannot be parsed | `structure_format` | `structure_load_xml`, `structure_load_md83exp`, `structure_load_project` |
| Invalid `projects.yaml` or unknown project/configuration/infobase | `project_config` | `project_list`, `structure_load_project` |
| Edit refused | `unknown_field`, `duplicate_rule`, `ambiguous_address`, `rule_not_found`, `dangling_reference`, `edit_rejected` | `rule_create`, `rule_update`, `rule_update_many`, `rule_delete`, `pko_create_from_candidates`; `rules_get` can return `rule_not_found`/`ambiguous_address`. A character forbidden in XML 1.0 (control characters except tab and line breaks) gives `edit_rejected` with the field, line and column, also from `pko_create_many` and `registration_build`; remove it and repeat |
| Unknown severity/detail/confidence or invalid object/filter key; incomplete coverage pair | `invalid_argument` | `rules_validate`: `ошибка`/`предупреждение`/`error`/`warning`; `ed_validate`: `ошибка`/`предупреждение` only; `rules_diff`: `полный`/`кратко`/`краткий`/`full`/`brief`; `registration_build`: keys; `match_*`: confidence; `match_properties`: `rules_project_id` and `code` must be paired |
| Unexpected exception (traceback in server log) | `internal` | All tools |

## EnterpriseData: workflow, addresses and responses

Open a manager with `ed_open`, inspect `ed_overview`, use `ed_list`/`ed_get`/`ed_locate`,
then call `ed_validate`. The reader does not execute BSL, traverse adjacent modules or write sources.
Registration managers are unsupported. Snapshots, address indexes and reference indexes stay in
memory. The reference index is built once at the first validation or code-reference request
and remains until `ed_close`. Reopening returns the old snapshot with `reused=true`;
`source_changed` compares current source bytes with the snapshot hash. Reread with close/open;
after a server restart, open again.

The snapshot ID is `ed-<module-name>-<12-character sha256 of server path>`.
For `Ext/Module.bsl`, the name comes from the directory above `Ext`; otherwise it is the file stem.
A short-ID collision uses the full path hash.

### Opening and composing layers

Use exactly one mode: `path` to a UTF-8 manager file
(`…/CommonModules/<Имя>/Ext/Module.bsl`), or `project` + exact `module` name.
Project `configuration` defaults to `full` and can select another configured configuration.
With `path` and nonempty `extensions`, supply the base dump `configuration_path` containing
`Configuration.xml`. Project mode forbids `configuration_path`. In project mode,
`extensions=null` uses settings, `[]` disables extensions, and an explicit ordered list replaces
settings. Path mode without extensions keeps the base-only response shape.

Layer order is part of the reuse key. `source_changed` does not update an issued snapshot.
`ed_routes` provides ready opening arguments with the same layer kit. The tools do not write
modules or install extensions. Extension activation and infobase connection order are unverified.

Short addresses and `Действующее/<address>` select effective entities; children keep that prefix.
`Слой/<id>/…` selects a source revision; ambiguous addresses require qualification.
With layers, normal `ed_list` kinds show effective entities; `layer` lists layer sources,
`change` lists revisions, `hook` lists hooks, `layer_unknown` lists unread code regions without
source text. `layer` filters a layer; `entity_id` with `kind=change` selects history by
`logical_id`. `direction=null` merges contexts and labels them with `contexts`;
`send`/`receive` selects a direction; `headers_only` selects the header-only pass of
manager interface version 3. If fields differ, `ed_get` returns `requires_context` and a
`variants` page: retry with explicit `direction` and `headers_only`.

`include_text` returns only a source-text page of the chosen revision, hook or operation.
For effective rules, `source_declaration=true` marks the source declaration; fields describe the
effective composition. Bindings use `binding/<id>`, dispatcher branches use `case/<id>`;
the ID segment is escaped and may be prefixed with `Действующее/` or `Слой/<id>/`.
Effective fields are not presented as source BSL. `ed_get` returns `state`, `layer_id`,
`origins`, `changed_fields` and `certainty`.

Handler `contexts` match between short and `Слой/<id>/Обработчик/…` addresses: they describe
effective bindings/calls, including calls to lower-layer handlers. A source declaration alone
does not establish a call context. Inactive directions give `rule_not_found` with the context.
The `handlers` count retains source-manager declaration roles; extension-owned handlers are
added only in effective call contexts. `kind=handler` lists effective roles, so its length can
differ from the source count.

`ed_locate(file_id=…)` chooses a `source_files` entry. Hook lines point to
`Слой/<id>/Перехват/<имя>`. Extension file IDs are `<layer-id>:<path-from-extension-root>`;
the base keeps its original `file_id`. Agent paths remain in `path` and `source_files.path`;
layer lists contain IDs, names and fingerprints.

Unknown `layer` gives `invalid_argument`; unknown `entity_id` gives `rule_not_found`.
Repeated extension paths or duplicate extension names are rejected.
Without layers, `direction=send/receive` and `headers_only=true` give `invalid_argument`;
`headers_only=true` is also unavailable for manager interfaces 1 and 2.

| Tool | Additional layered snapshot fields |
|---|---|
| `ed_open` | `composition_status`, `dropped_layers`, `layers` (`total,items,has_more`, up to 16 rows), `contexts`, per-context `effective_counts`, `changes_summary` (`added,changed,deleted`), `skipped_summary` (`total,by_reason`); no operation text |
| `ed_overview` | `composition`: `status`, `dropped_layers`, `base_parse_status`, `effective_counts`, `changes_summary`, `known_operations`, `unknown_operations`, `coverage` separated into `base` and `layers` |
| `ed_list` | Effective entities: `contexts`, `state`, `layer_id`, `certainty` (+ `uncertain_by` when not `known`); rules add history `entity_id` |
| `ed_get` | `state`, `layer_id`, `logical_id`, `certainty` (+ `uncertain_by` when not `known`), `origins`/`changed_fields` pages; or `requires_context`, `message`, `variants` page |
| `ed_validate` | `composition` (`status`, selected `contexts`, `known_operations`, `unknown_operations`); `references.contexts` counts |
| `ed_routes` | `extension_policy=ordered_layers`, ordered `extensions`; versions `source` has `location`/`layer_id`; comparison opening arguments preserve `configuration_path`/`extensions` |

### Layer validation

`ed_validate` runs existing checks on each selected effective document and adds `ed.layer.*`.
`direction=null` equals `both`; identical issues across contexts appear once.
For layer-route checks, pass an `ed_routes` `route_profile_id` with the same base dump and
ordered extensions. A mismatch gives `invalid_argument`; omitting it puts route checks in
`skipped`. Base-only snapshots reject `route_profile_id`.

Layer validation is cached by snapshot, schema, structure, context and route profile.
Filters/pages reuse the full report. Closing a snapshot or dependency invalidates its reports.
Invalid binding signatures retain `resolution=invalid_signature` and an empty `target_id`
in `ed_get`; layer validation explains the call error.

`complete` means the static composition after filling and resolved event/procedure bindings.
Handler bodies remain opaque; `handler_execution_note` in `ed_overview`/`ed_validate` states
the runtime limitation. `fields.body_changes` on bindings identifies standard-handler hook kind,
layer, file and annotation line. Unmodeled hooks appear in `layer_unknown`/`skipped` with the
target name/class; function dispatchers produce an unknown function chain.

An unmodeled hook lowers only what it can change: a rule builder (`ДобавитьПКО_…`, class
`rule_builder`) lowers the rules it builds; a hook on a handler or helper procedure (classes
`handler`, `base_routine`) lowers the rules that call that procedure. `&ИзменениеИКонтроль`
bodies are not modeled, so such a rule is `unknown` and shows the base declaration. The
exception is a known handler with a matching signature: it is recorded as a body change
(`body_changes`, kind `change_control`) and the rule stays `known`. Unrelated procedures
lower nothing. A non-`known` rule (and its properties and search fields) carries
`uncertain_by` (`items,has_more`, up to 8 `Слой/<id>/Неизвестное/<n>` addresses, numbered as in
`ed_list kind=layer_unknown`).

A layer file read as empty is listed in `dropped_layers` (`items,total,has_more`, up to 16
rows: `layer_id`, `file_id`, `reason`, `detail`, `address`). Reasons: `resource_limit` (methods
> 512, bytes, layers > 16, operations, calls, nested conditions; `detail` such as
`методов 513 > 512`), `bsl_syntax`, `recursion`. Such a file lowers every rule of its manager.
`diagnostics_summary` still describes only the base document.
`ed.layer.handler.touches_rules` is only a lexical hint about rule access in an owned body/helper;
it does not reduce parse status or certainty.

Unsupported code returns success with skips; unavailable layer files give `ed_read_error`.
Authoring against layered snapshots gives `invalid_argument`: reopen the manager with
`extensions=[]`. All lists use `offset≥0`, `1≤limit≤200`; summaries contain counts and bounded
source lists.

### Validation reports

Call `ed_validate(project_id)` after opening. Link checks report inconsistent handlers,
dispatcher branches and local definitions; such errors may prevent a handler call or compilation.
Configuration checks report absent static metadata references. Supply `schema_id` for format names,
paths and values, `structure_id` for configuration objects/attributes/types, and both for type matching.
The open schema supplies the version and active namespaces; BSL is not executed.

`summary` covers the whole report before filters and names unchecked groups.
`level`, `check_prefix` and `address_prefix` filter the `issues` page with
`offset`/`limit`/`has_more`. Address matching is case-insensitive and uses an exact address or
a `/` boundary: `ПКО/Товар` matches `ПКО/Товар/ПКС/Код`, not `ПКО/ТоварПрочее`.
Empty prefixes disable filtering. Default `section=issues` includes `skipped` counts
(`total`/`by_check`) without reason text. `section=skipped` returns a page of unchecked records,
without `issues`; address filtering applies when a skip reason contains an address.
Without filters, repeated `ed.schema.required_unfilled` warnings occupy one row with `count`.
Use `section="issues",check_prefix="ed.schema.required_unfilled"` for all individual details.
Paging totals count displayed rows; `summary.by_check` always counts individual issues.

Code references are available through `ed_get(children_kind=reference)`.
Computed names count as unparsed, not errors. `ed_overview` diagnostics describe parse completeness;
`ed_validate` issues describe links and declarations. Skips include unchecked groups and opaque
conditions/sources, so no issues or a compact skip summary does not establish full coverage;
read reasons in `section=skipped`.

### ED addresses

| Entity | Address |
|---|---|
| Conversion, ПКО, ПОД, ПКПД | `Конвертация`, `ПКО/<Имя>`, `ПОД/<Имя>`, `ПКПД/<Имя>` |
| Header ПКС | `ПКО/<Имя>/ПКС/<Свойство>` |
| ПКТЧ and its ПКС | `ПКО/<Имя>/ПКТЧ/<Группа>`, `ПКО/<Имя>/ПКТЧ/<Группа>/ПКС/<Свойство>` |
| Search and ПКПД values | `ПКО/<Имя>/Поиск/<номер>`, `ПКПД/<Имя>/Значение/<номер>`; numbers start at 1 |
| Code | `Алгоритм/<Имя>`, `Обработчик/<Имя>`, `Служебный/<Имя>`, `Диспетчер/<Имя>`, `Событие/<Имя>`; one method can have several addresses |
| Parameter and unknown fragment | `Параметр/<Имя>`, `Неизвестное/<file_id>/<start-line>-<end-line>-<start-character>` |
| Version mention and diagnostic | `Версия/<entity_id>`, `Диагностика/<entity_id>` |

ПКО/ПОД names come from assigned literals; without one, the procedure name is temporary and a
diagnostic is added. Properties/groups use the nonempty format-side name, then configuration-side
name, then `~empty`. Segment characters `% / # ~` and control characters use UTF-8 percent encoding;
other Unicode stays unchanged. Casefold collisions give every address `#1`, `#2`, etc. in source
order. An unqualified collision gives `ambiguous_address` with `candidates: Page`; no first-match
selection occurs. Suffixes are stable only within an unchanged snapshot. Service children
(bindings/guards) use `<kind>/<entity_id>`; pass returned addresses directly to `ed_get`.

### ED response keys

`Page = {items,total,offset,limit,has_more}`. Defaults: `offset=0`, `limit=50`.
Limits: `1≤limit≤200`, `offset≥0`. Entities follow source order; invalid bounds are rejected,
not clamped.

| Tool | Response keys |
|---|---|
| `ed_open` | `project_id`, `kind: "ed"`, `source_files` (`file_id,path,sha256,lines`; agent paths), `manager_version`, `parse_status`, `counts`, `reused`, `source_changed`, `diagnostics_summary` |
| `ed_overview` | `project_id`, `manager_version`, `format_versions` (`status: "mentions_only",items,total,has_more`; up to 20 `value,span,context` rows), `counts`, `coverage`, `parse_status`, `diagnostics_summary` |
| `ed_list` | Page; row: `address,kind,name,file_id,line_start,line_end,status`; rules add known `configuration_object,format_object`; ПКС/ПКТЧ add `configuration_property,format_property` (owning rule object is in the address); optional `child_count` |
| `ed_get` | `address,kind,fields,span`; `regions,tags,guards,children,diagnostics` pages; `include_text=true` adds `text: TextPage` |
| `ed_locate` | `file_id,line,classification,matches: Page`; match: `address,kind,span,relation` (`innermost`, `ancestor`, `associated`) |
| `ed_validate` | `project_id`; full-report `summary` (`errors,warnings,skipped,by_check,text`). `issues` section: `skipped={total,by_check}` and `issues` page (`level,check,address,message`). `skipped` section: page of `check,reason` without `issues`. `references` (`known,unparsed,unparsed_by_kind` for all seven kinds, `deferred_argument_unparsed`), `profile` (`schema_id,structure_id,format_version,active_namespaces,direction,fingerprints`), `coverage` (`checked,not_applicable,opaque_conditions,handler_may_supply,unresolved_schema`) |
| `ed_close` | `project_id,closed: true` |
| `ed_routes` | `summary`: `profile_id`, `source` (`kind,path,fingerprint`, project adds `project,configuration`), `configuration_name`, `status` (`complete`/`partial` parse completeness), `counts`, `node_state=unknown`, `extension_policy=base_only` without layers, `available_sections`, `reused`, `stale`. Other sections return a page plus `profile_id,reused,stale,section` |
| `ed_route_compare` | `left_profile_id,right_profile_id`, `profile` (`context`, pair `status`: `statically_compatible`/`blocked`/`unknown`, `quality`, plans, `negotiated_candidate`, `actual_node_version` always null, `empty_node_fallback`, `common_versions`, `tied_maxima`, `selected`), full `summary`. `issues`/`versions`/`schema_diff` are pages; `skipped` is a full list, or its page with `section=skipped` |

`counts`: `pko,pod,pkpd,pks,pktch,search_sets,parameters,algorithms,handlers,dispatchers,support,unknown`.
Algorithms/handlers count method roles. `diagnostics_summary` maps `code` and `severity` to counts;
use `ed_list(kind=diagnostic)`/`ed_get` for detail.
Overview `coverage`: `total_lines,declarative_lines,opaque_code_lines,trivia_lines,unknown_lines,
entity_covered_lines,coverage_ratio,classified_ratio`; ratios round to six decimal places.
`complete` means structural coverage of the accepted subset, not successful exchange.

With extension layers, `ed_open`/`ed_overview` also return `unselected_managers` (full manager modules
owned by an extension that no format version routes to; they are not part of the effective rules) and
`executor_overrides` (procedures of the БСП executor modules intercepted by an extension, with the
interception kind) plus `executor_note` when the list is not empty: executor facts are not guaranteed
for such an infobase, and `ed_validate` reports it as skipped check `ed.layer.executor.overridden`.
ПКС rows of `ed_list`/`ed_get` carry `namespace` when the property belongs to a format extension.
`ed_routes` has section `format_extensions` (namespace → format version, with its origin) and the same
key in `summary`/`counts`. `ed_schema_open` returns `missing_imports` (packages that would resolve the
remaining types) or `imports_hint` when the status is `partial` because of unresolved imports.

Base list kinds: `pko,pks,pktch,pod,pkpd,parameter,algorithm,handler,dispatcher,support,unknown,
version,diagnostic`. `text` is a casefold substring in names, addresses and sides, not BSL bodies.
`name_filter` selects entity names by casefold substring, including handlers; entity filters use AND.
`format_object`/`metadata_object` combine with AND and compare exact names after trimming and
casefold. `Метаданные.Справочники.Имя` normalizes to `Справочник.Имя`; other metadata kinds
follow the same pattern. ПКС/ПКТЧ inherit ПКО sides. Unknown sides do not match; algorithms
without rule sides do not pass side filters.

`ed_get` fields are short scalars and children are immediate only.
Handler methods accept both `Код/<name>` and `Обработчик/<name>` in `ed_get` and manager `ed_apply`.
Compact child rows contain `address,kind,name`; use a separate get for their fields and for a
group's ПКС. Child kinds: ПКО `pks,pktch,search,binding,extension`; ПКТЧ `pks`;
ПОД `binding,used_pko`; ПКПД `value`; conversion `binding,entrypoint,version`;
method `formal_parameter`; search set `field`; ПКС `argument,argument_presence`.
Dispatchers also have `case`; rules/methods have their owned `unknown`.
Handler/algorithm/event `reference` rows: `kind,name,form,access,direction,line_start,line_end`;
computed names add `unparsed=true` and `raw` capped at 160 characters.
Other entities reject `reference`; any child kind unavailable for its parent gives `invalid_argument`.
Regions are line ranges; tags are `name,span`; guards/diagnostics are compact entity rows.
All five collections use the same offset/limit.

`span={file_id,line_start,line_end,char_start,char_end}`: lines start at 1, character positions at 0.
Tag text is not expanded automatically with its containing rule.
`TextPage={text,total_chars,offset,limit,has_more}` uses Unicode characters, defaults
`text_offset=0`/`text_limit=2000`, range `1≤text_limit≤8000`. Source text is absent without
`include_text`. Scalars over 2000 characters become `{preview,truncated:true,total_chars}`;
raw expressions also include `span`.

At a ПКС line, `ed_locate` returns the ПКС, group and ПКО; code lines return the method and
`associated` rules. Comments outside entities give an empty page with `classification=trivia`.
The line must lie within the selected file; base-only snapshots need no `file_id`.

ED errors: `ed_read_error` for missing/unavailable files, directories or unsupported encodings;
`ed_format` for empty/unrelated modules or unsafe BSL boundaries; `ed_resource_limit` above
32 MiB or 1,000,000 lines. Common errors: `project_not_found`, `rule_not_found`,
`ambiguous_address`, `invalid_argument`.
Multi-file managers are unsupported; a sign of splitting in a single module gives
`split_module_required` and `parse_status=partial`.

## EnterpriseData format schema

Workflow: `ed_schema_open` → `ed_schema_types` → `ed_schema_type` → `ed_schema_close`.
Use exactly one mode: `path` to `XDTOPackages/<имя>/Ext/Package.bin` or
`XDTOPackages/<имя>.xml`, or `project` + exact `package`.
Project `configuration` defaults to `full`; configuration extensions are not overlaid.
`format_version` is required and checked against the standard ED URI version (e.g. `1.8`).
Package name/revision (e.g. `EnterpriseData_1_8_6`), caption and format URI are separate;
no package/version is selected automatically. XSD is unsupported.

`imports` maps namespace URIs to local paths; project mode adds package descriptions from the
selected configuration. URIs are not downloaded. `extensions` lists ordered active format
extension packages, each importing the selected base. An import alone does not activate an extension.

`ed_schema_open` returns `schema_id,base_namespace,format_version,package` (description name
or null), `counts` for XML constructs across the closure including local types,
`status` (`complete`/`partial`), `diagnostics_summary,reused,source_changed`.
Snapshots stay in memory; edited files do not update an open snapshot. Reread with close/open.
A missing import gives `partial` and `unresolved_import`; malformed supplied XML is rejected.
Unresolved types/imports explain partial status in `diagnostics_summary`.

`ed_schema_types` returns `items,total,offset,limit,has_more` filtered by `namespace`,
`kind` (`object`/`value`) and `text`. Rows: `qname,kind,base,property_count` (including inherited
properties), `enum_count,status`. Named types include format objects (`Справочник.…`,
`Документ.…`), key properties and enumerations.

`ed_schema_type` accepts a short name (`Справочник.Валюты`, searched in base and active extensions),
Clark `{URI}Имя` or a local type ID from a `type` field. Imported types require full names.
It returns type data and a `properties`, `values` or `facets` page.
Properties expand key/common properties, giving the XML path and effective rule name;
rows contain `physical_path,effective_path,type,lower,upper` (null is unbounded),
`nillable,form,explicit_attributes,status,reference,table_row`.
`origin`/`origin_graph` and property `origin` are omitted unless `include_origin=true`.
Property provenance uses node IDs in the page's shared `origin_graph`; nodes contain
`role,namespace,span` (`source_id,line,xpath`), `via`. All physical candidates remain represented.
Pages contain at most `limit` rows (1–200), also capped at 20,000 UTF-8 JSON bytes.
Continue by adding the actual returned row count to `offset` while `has_more=true`.

For profile validation: `ed_open` → `ed_schema_open` → `structure_load_project`
(or `structure_load_xml`/`structure_load_md83exp`) →
`ed_validate(project_id, schema_id, structure_id, direction="both")`.
Schema/structure are optional: their missing groups appear in `skipped`; type matching needs both.
The schema supplies version/active URIs; `ed_validate` has no separate version/URI arguments.
`profile` contains `schema_id,structure_id,format_version,active_namespaces,direction` and
`fingerprints`: SHA-256 of `module`, `schema` (whole closure), `structure` (cache input hash).
Absent inputs are null; repeated calls use the existing snapshots.

`coverage` contains `checked,not_applicable,opaque_conditions,handler_may_supply,unresolved_schema`.
`both` merges identical issues; coverage and skip-reason counters count unique
“check × declaration” instances, without doubling direction passes.
Aggregated `skipped.reason` contains reason code, count and up to five addresses.
Unknown conditions, dynamic expressions and possible handler-supplied values cause skips.
`summary`/`coverage` cover the full report; issues filters affect only the issues page and keep
the complete skip summary without reasons. Facets/values preserve repeats and empty strings;
regular expressions are not executed. `ed_schema_close` returns `schema_id,closed`; repeated close
returns false.

Errors: `ed_schema_not_found`, `ed_schema_type_not_found`, `ed_schema_read_error`,
`ed_schema_format` (including XSD, DTD, entities, XInclude), `ed_schema_conflict`,
`ed_schema_ambiguous_import` (several descriptions of one URI; resolve with explicit `imports`),
`ed_schema_profile_mismatch`, `ed_schema_resource_limit`, `invalid_argument`, `project_config`.
Limits: 32 MiB per file; 128 MiB/128 files per schema; 200,000 types/2,000,000 properties;
XML/resolution depth 128; registry 256 schemas/512 MiB source bytes, without eviction.

The MCP SDK rejects arguments outside the input schema before calling the service
(e.g. `limit>200` or a missing required parameter). Example:
`validation error … Input should be less than or equal to 200`. Its error text has no JSON `code`
(verified via an MCP client on 2026-10-01).
Exceptions inside a tool are wrapped in JSON: `Kd2Error`/`ValueError` use the error table;
others use `internal` with exception text and a traceback in the server log.

## EnterpriseData format version routes

Open base dumps with `ed_routes` and pass their `profile_id` to `ed_route_compare`.
Select plans explicitly when several exist.
`ed_routes` accepts exactly one of `project`, `path`, `profile_id`.
Only `configuration=full` is allowed with path/profile selectors; `profile_id` cannot combine
with `force` or `extensions`. Project configuration supplies extensions unless replaced explicitly;
`null` uses settings, `[]` disables layers. `summary` returns the snapshot header;
`plans`, `versions`, `variants`, `packages`, `skipped` return pages.
`plan` narrows plans/versions/variants case-insensitively; responses preserve configuration spelling.
Omitting the name leaves all plans selected.

Without `force`, reopening reuses the snapshot and marks `stale` if sources changed.
`force` rereads sources; an existing ID remains until eviction, and unchanged bytes keep the same ID.
Snapshots stay in memory; reopen after restart/eviction. There is no close tool.
The registry holds up to 32 snapshots/128 MiB and evicts by age.

`ed_route_compare` context `plan` uses the node's map; `without_node` uses the global map,
forbids plan selectors and leaves the message URI unknown.
Pages: `issues`, `versions`, `schema_diff`, `skipped`. `summary` and skips cover the whole report.
Unknown check prefixes return empty issue pages without changing the summary.
Version pages show map key, manager, package and setting provenance.
`schema_diff` compares schemas sharing one URI, with up to 20 changes per row and full
`added_total,removed_total,changed_total,changes_total` counters.
`ed_open`/`ed_schema_open` fields contain ready arguments when the path/package is unambiguous;
otherwise they are null with a reason. Package name, map key and manager interface are separate.

`ed_routes.status` is parse completeness; `ed_route_compare.profile.status` is
`statically_compatible`, `blocked` or `unknown`. Skipped checks cannot establish compatibility.
Filters and offset/limit affect the requested page only.
Errors: `invalid_argument` (selector/section/context/plan/page), `ed_route_profile_not_found`,
`ed_route_read_error`, `ed_route_format`, `ed_route_resource_limit`,
`rejected` (project/configuration not found). Failure to read the selected URI's schema becomes
`skipped` with pair status `unknown`, rather than a comparison tool error.

## EnterpriseData object path and module pair

`XDTO:N` is a line of the BSP 3.1.12 common module `ОбменДаннымиXDTOСервер`. Both tools are static:
`static: true`, no base is read, handlers are not executed.

### `ed_trace`: one object through one module

Arguments: `project_id`, `object` (metadata object such as `Справочник.Номенклатура`, format type, ПКО name or
`ПКО/<name>`), `direction` `send` (default) or `receive`, optional `schema_id`, `version` (must equal the schema
version), `property` (configuration or format property name, case-insensitive), `depth` 0–3 (default 1) for
property-rule cascades, `offset`, `limit`. On a layered snapshot the effective context of the direction is used.

Paths. Send: `object` → `pod` (send ПОД selecting the metadata object, first table row wins, XDTO:8344) → `use`
(entry of `ИспользуемыеПКО`) → `pko` → `type` (format type in the schema) → `correspondent`. Receive: `format` → `pod`
(receive ПОД by format type, XDTO:4519, 7434–7437) → `use` → `pko` → `type` → `object` → `correspondent`. Link
status is `ok`, `broken`, `partial` or `unknown`; every non-`ok` link has `reasons`, and links carry `evidence`
lines. Path `verdict` is `complete`, `broken`, `partial` or `unknown`, computed without the `correspondent` link;
`break` is the first broken link. `correspondent` is always `unknown`: what the other side declared is answered by
`ed_pair_validate` and `live_format_support`.

| Reason | Meaning |
|---|---|
| `no_pod` | no ПОД of the direction for the object (send: exception, XDTO:8344–8357; receive: silent skip, XDTO:7435–7437) |
| `shadowed_pod` / `shadowed_maybe` | not the first ПОД for the same object or type; the earlier one is certain / uncertain |
| `pko_not_in_pod` | ПКО exists but no ПОД of the direction uses it (send: only as a reference, XDTO:1541–1567) |
| `pod_pko_missing` | `ИспользуемыеПКО` name has no ПКО; names compare exactly (send: silent, XDTO:794–799; receive: error, XDTO:7455–7475) |
| `not_in_direction` | the rule is not added in this direction or version, or the property side is empty (XDTO:1442, 6724) |
| `type_missing` | format type absent in the selected schema: the executor removes the ПКО or ПОД (XDTO:4146–4158, 3939–3950) |
| `pko_type_not_declared` | receive: ПКО type differs from its ПОД type and no receive ПОД declares it (XDTO:7477–7479, 9465–9484) |
| `duplicate_name` | another ПКО with the same name comes first in the table; this one is never used (XDTO:504, 795) |
| `pod_handler_may_switch` | `partial`: the ПОД `ПриОбработке` handler may switch the ПКО off (XDTO:8402–8410; send — deletion is sent, XDTO:804–814; receive — skipped, XDTO:7489–7497) |
| `shadowed_unknown` | `partial`: an earlier ПОД has a key the server did not understand and may shadow this one |
| `opaque_condition`, `reader_partial`, `unknown_fragment`, `layer_conditional` | `partial`: condition, reading or layer not proven |
| `layer_unknown`, `schema_unavailable` | `unknown` |

Sections, paged with the shared `offset`/`limit`: `paths`, `properties` (ПКС of path ПКО: format property in the
schema, `key`, property rule; `property_missing` XDTO:933–954, `rule_missing` XDTO:506–508, `handler_fills` for
algorithmic ПКС; the property rule must act in the direction), `handlers` (event bindings of the direction;
`handler_missing` — no dispatcher branch, the handler is silently not called; on layered snapshots the dispatcher
chain decides: `no_call` → `handler_missing`, `throws` → `handler_throws`; a branch calling another module is
`unknown`), `search` (receive only: identification, search variants, the ПКС and format property filling each
field; `search_field_unfilled` — no ПКС and no conversion handler, the variant is always skipped, XDTO:6863–6887;
`Родитель` (exact key, XDTO:6876) of catalogs and characteristic types is optional; `ЭтоГруппа` is set by the
executor and a boolean is always filled — `ok`, reason `executor_fills`, XDTO:4399–4402), `cascades` (property ПКО up to `depth`) and `breaks` (all
broken links and rows). A ПКО root used by a ПОД of another object or type is traced through that ПОД. With
`property` (a property or table name), no matching ПКС gives
`property_not_in_rules`; a handler of the direction makes it `partial` `handler_may_supply`, a literal
`ДанныеXDTO.<name>` in that handler — `handler_literal`. Layered links carry `origin`: `layer_id`, `state`,
`certainty`, `changed_by`. `found: false`, `status: "not_found"` when nothing matched.

### `ed_pair_validate`: sender and receiver modules

Arguments: `source_project_id` (read in the send context), `target_project_id` (receive context), `version` or
both schemas of the same version (`source_schema_id`, `target_schema_id`; different versions are refused),
`section` `issues` / `objects` / `skipped`, `level`, `check_prefix`, `address_prefix`, `format_object` (objects
section), `offset`, `limit`. Issue addresses start with `Источник/` or `Приемник/`.

The executor sends only the intersection of what the sender can send (types of all its ПКО, XDTO:9443–9463) and
what the receiver declared (types of its receive ПОД, XDTO:9465–9484), by the node version (XDTO:3878–3893); an
object outside it is skipped silently (XDTO:797–803). The receiver searches by fields filled by its own ПКС; a
variant with an empty field is skipped (XDTO:6863–6887), a reference brings only key properties (XDTO:6543–6563).
`objects` rows: `format_object`, `source` (ПОД, ПКО, state), `target` (ПОД, ПКО, state), `status`
`exchanged` / `not_accepted` / `not_sent` / `reference_only` / `not_loaded` (no ПКО of the receive ПОД passes
the filter, XDTO:7477–7479), `certain: false` when a condition, layer or ПОД `ПриОбработке` handler is unproven.
Checks: `ed.pair.not_accepted`, `ed.pair.not_sent`, `ed.pair.property_unsent`, `ed.pair.property_unread`,
`ed.pair.table_column_unsent` (info); `ed.pair.receive_pko_filtered` (warning when the object is not loaded);
`ed.pair.table_unsent`, `ed.pair.property_cleared` (warnings), `ed.pair.search_field_unsent`,
`ed.pair.search_field_not_key` (warning only when no search variant remains, otherwise info) — table in
checks.md. A ПКО handler that may fill or read a property through generic code gives a
skip `handler_may_supply` / `handler_may_read` instead of an issue; receiver conversion, before-write and search
handlers give `receiver_handler`; `coverage` counts skips and handler literals. Table order (first ПОД per type
or object, first ПКО per name) follows the fill calls, also on layered snapshots.
`assumptions` list what the static pair cannot know: correspondent settings (without them the base mirrors its
own list, XDTO:2990–3013), node version, extension activation.

### `live_format_support`: correspondent declarations in a sandbox

Arguments: `base` (`project.base`, sandbox only), `plan`, optional `node` (code), `format_object`, `version`,
`offset`, `limit`. Read only. For each node except this one: `code`, `name`, `format_version` (node attribute),
`settings_received` (correspondent setting «ПоддерживаемыеОбъекты» exists), `setup_complete`, `versions`, `total`,
`node_version_rows` and the page `objects` of `ОбменДаннымиXDTOСервер.ПоддерживаемыеОбъектыФорматаКорреспондента
(Узел, "ОтправкаПолучение")` rows `version`, `object`, `send`, `receive` (XDTO:2971–3013). Without correspondent
settings the base mirrors its own list; with incomplete setup the table is empty. The list updates only when a
message arrives from the correspondent (XDTO:8194–8199). Protocol — `workspace/.live`.

### `live_data_compare`: did the data arrive

Read only; both bases must be different sandboxes. The server runs one 1C query per base, matches rows by `key` and
returns differences; records do not pass through the agent.

Two ways to select data. (1) `source_query` + `target_query` + `key`: columns with equal aliases are compared (letter
case ignored); a column present in only one query is an error unless `fields` lists what to compare; `fields=[]` checks
only presence. (2) `rules_id` (open KD 2 exchange rules whose source is the `source` base) + `pko`: queries over header
properties are built and returned in `queries`; aliases are target names, conditions `source_where` / `target_where`
refer to table alias `Т`. Default key: `Ссылка` when the ПКО synchronizes by identifier, otherwise its search
properties. Tabular sections, movements and registers need queries.

`params`: values of `&Имя` — scalar, `{type, value}` (`{"type":"СправочникСсылка.Валюты","value":"<UUID>"}`,
`{"type":"Дата","value":"2026-01-01T00:00:00"}`) or a list for `В (&Список)`. One value serves both queries.

| `verdict` | Meaning |
|---|---|
| `match` | Both selections are complete and not empty; keys and compared values are equal, nothing is uncertain |
| `differences` | Missing, extra, duplicate or different; uncertain values may be present too |
| `uncertain` | No proven difference, but equality is not proven, see `reasons`: `ПЕРВЫЕ`/`TOP` anywhere in a query, empty keys, uncertain values, a ПКО with no comparable property |
| `incomplete` | More rows than `max_rows`; nothing was compared |
| `empty` | Both selections are empty; nothing was compared |

Sections `only_source`, `only_target`, `duplicates`, `rows` give `items` (first `limit`), `total`, `has_more`; long
strings are cut to 200 characters. The full report is `report_path`. `rows[].fields.<name>`: `status`, `reason`, both
values. Reasons of `different`: `target_empty`, `source_empty`, `type`, `truncated`, `value`, `target_missing` (the
referenced object does not exist in the target base, even if UUIDs are equal). Reasons of `uncertain`: `same_name`
(different UUIDs, equal presentations), `missing_both` (the same reference is broken in both bases), `ambiguous_rule`
(several ПКЗ translations), `not_comparable` (value storage, system enumerations, types, route points).

Comparison rules: empty string, `NULL`, `Неопределено`, empty reference and empty date are equal; 0 and `Ложь` are
values; trailing spaces are ignored, letter case and other invisible characters are not. References are equal by UUID,
enumerations by value name (with `rules_id` — after ПКЗ) even if types differ: the type pairs are in `other_types`.
References in the key are checked for existence too. Rows with a duplicate key are listed but not compared by fields.
Predefined items mapped by ПКЗ in catalogs are compared by UUID and may give a false `value`.

With `rules_id`: `skipped` lists properties outside the comparison (`handler`, `table`, `disabled`, `no_source`,
`no_target`, `complex_name`, `parameter`, `several_rules`); `notes` — handlers and flags that can legitimately explain a
difference, first of all search by fields after search by identifier. Such objects have another UUID, so with the
default key they appear in both `only_source` and `only_target`: pass `key` with target property names; `Ссылка` is then
compared as a field, and an equal presentation gives `same_name`. `match` covers only `key` and `fields`.

## EnterpriseData authoring

`ed_authoring_candidates` lists unused attributes/format properties without automatic choice.
`ed_authoring_build` previews decisions and checks, then writes a validated kit to the workspace.
It updates only unchanged files it owns; manual instructions come from the same model.
MCP does not start the configurator or connect to an infobase for installation.

### Targets and operations

The `target` parameter above lists selectors and open snapshot IDs; choose a schema for the
selected version. Candidates require explicit `project`/`configuration`; build supplies them once per call.
An operation includes `target`, `configuration_attribute`, `format_property` and optional
`new_attribute` (`name,synonym,primitive`: `string`/`boolean`/`number`/`date`,
`qualifiers` within the closed authoring profile).
Omitting `kind` means `add_header_property` and retains legacy v1 IDs, hashes and bytes.
Other operation kinds use the same target:

| `kind` | Additional fields |
|---|---|
| `set_object_handler` | `event`: `ПриОтправкеДанных` / `ПриКонвертацииДанныхXDTO` / `ПередЗаписьюПолученныхДанных`; `body` without a procedure declaration; required `expected_previous` (empty for an empty event); `chain`: `none` / `after_existing` |
| `preserve_missing_header_property` | `property_operation_id` of a direct receive ПКС in this kit; the server generates the preset body |
| `add_algorithmic_header_property` | `configuration_attribute`, `format_property`, `handler_operation_id`, optional `conversion_rule` (default empty); the attribute must exist; receive currently gives `ed.author.not_supported` pending pilot acceptance |

For dependencies, first get the canonical `operation_id` from preview `section=operations`,
then pass the dependent operation in a new preview.
`drop_operations` explicitly removes previous-manifest operations; remove/replace dependent ones
separately. To change a body, drop its previous ID; list order does not establish precedence.
Bodies normalize CRLF/CR to LF and one final LF.
New/mixed kits use manifest v2; v1→v2 migration appears in `summary.migration` and `changes`.
Removing the last handler does not downgrade v2.

With an existing kit, `operations=[]` reloads its manifest decisions and revalidates current inputs,
including after restart. Empty operations may accompany `drop_operations`; dependent decisions
must be removed explicitly. Without a previous kit, operations must be nonempty; the final set
must always remain nonempty.

Candidate compatibility requires `configuration_attribute` or `format_property`;
without a pair, `compatible=null`. Candidate rows contain only `name,path,type,compatible,reason`;
`auto=false` applies to the whole response. `text` is a case-insensitive name/path substring.

### Preview, write and identity

Acknowledge scope explicitly with `version_scope=manager`; null fails core preconditions.
Other versions of that manager generate separate notices; “no new issues” applies to selected profiles.
Delivery forms are `extension` and `manual`; `extension_with_load` is reserved for the loading script.
Preview creates no files. Write requires `expected_preview_hash` equal to current preview
`build_hash`, and all exact `required_acknowledgements` IDs in `acknowledged_notices`.

The preview hash binds input hashes, canonical decisions, delivery form and generated manifest files.
The manifest retains the original core preparation hash.
The `instruction.md` header uses `manifest.build_hash` (shared for several managers), which differs
from the preview hash incorporating the validation report and generated files.

`rebuild=true` means inputs changed since the previous build (`changed_input_groups`:
configuration, structure, routes, schemas, extensions or manager files).
New operations or `drop_operations` with unchanged inputs do not set it.

For manifest v2, `extension/Configuration.xml` extension `Версия`
(`Properties/Version` after `Vendor`) uses the first 12 characters of the final decisions
fingerprint (`decision_hash`, not `build_hash`), also stored as `extension_version`.
For manager kits `decision_hash` covers only what is installed into the infobase: module, route,
host, XML profile, plan/subscription additions, stubs and format packages. The instruction template
(`instruction_template_sha256`) and the data-check section (`data_preflight_sha256`) are recorded in
`inputs` but excluded, so an instruction-only server update keeps the extension version; the
instruction change is visible in the `instruction.md` file hash.
V1 keeps `extension.version`; migration changes only that XML line.
The instruction probe reads `РасширенияКонфигурации.Получить` and `Версия`.

### Build responses and pages

Build returns `status` (`ready`/`written`/`unchanged`), `build_hash`, agent `output_dir`,
`written`, `runtime_verified`, short `runtime_unverified` IDs, `scopes`, `change_counts`,
`validation`, `required_acknowledgements` and an `items` page for the chosen `section`.
For `scope="manager"` the returned directory is fixed
(`workspace/ed-authoring/<manager-name>-<first-8-characters-of-the-base-configuration-UUID>`);
`output_dir` is an overlay parameter and does not choose the manager kit directory.

`changes` is the delta from the previous kit (empty without one):
`schema_version` with `from/to`; `operation_added/operation_removed` with ID/kind/target;
`binding_added/binding_removed` with ПКО/direction/event/procedure/module;
`procedure_added/procedure_removed/procedure_changed` with name/module.
`change_counts` counts the full result, not this delta.

- `summary` (default): authoring notices (`kind=notice`), `issue_new`/`issue_disappeared`,
  operation-relevant `skipped_new` and `file` rows (name, size, SHA-256).
  Unchanged old issues are counts. Skips in unselected profiles collapse to
  `skipped_new_count` (`check,reason,count`); details remain in `skipped`/`validation.json`.
  Required acknowledgements appear first; their complete messages remain in header
  `acknowledgement_notices` regardless of pagination, with IDs in `required_acknowledgements`.
  Scope summary contains manager, directions, plan count and version keys per plan, excluding
  variants, sources and call chains. `validation` contains final before/after errors/warnings/skips,
  selected-profile delta, checked profiles and other-version status counts.
  Other-profile new issues remain in `items`; per-check details are in issue sections.
- `issues_before`/`issues_after`: full stage issue pages with validation profiles.
  Filters: `level` (`ошибка`/`предупреждение`), `check_prefix`, `address_prefix`.
- `scopes`: route rows with manager, plan, variant, version key, state and source location;
  no call chains.
- `skipped`: before/after skip pages with profiles and unchecked runtime conditions.
  Supports `check_prefix`/`address_prefix`.
- `operations`: canonical operations including retained previous ones.
  Rows: `operation_id,kind,target,dependencies`; ПКС adds attribute/property names;
  bindings add `event,handler_name,runtime_verified=false`; bodies add `body,body_sha256`;
  algorithmic ПКС adds `conversion_rule`; new attributes add `new_attribute`;
  `body_origin` is `agent` or `preset`. Inapplicable fields are omitted.
  Several presets for one event show their shared generated body.
  Pagination uses `offset,limit,has_more,next_offset`.

V2 adds compact `summary`: `handlers,presets,algorithmic_properties,runtime_verified`,
`bindings`/`body_unparsed` counts, manifest version/migration, and
`layer={certain,unknown_lines,unresolved_dispatch,new_issues}`.
`template_evidence` describes preset pilot evidence, not execution of this kit.
Bodies appear only in operations pages and kit files, never summaries, refusals or service logs.
Preview composes the generated module with the base manager and explicitly listed project
extensions through the layer reader. New link/layer issues cause `ed.author.new_issues`.

All summary fields cover the full result; filters/pages do not change them.
`summary` does not filter `items`, to keep required notices visible.
`mode=write` permits only `section=summary`.
Precondition refusal remains `ed_authoring_precondition` with `failures`.
Full details in `validation.json`/`instruction.md` do not depend on page/section choices.
Static checks do not verify runtime exchange.

Build/candidate pages stop at whole rows within a soft 4 KB UTF-8 JSON budget with indentation,
matching MCP SDK text output. The budget covers only `items,offset,limit,total,has_more,next_offset`,
not the fixed header. `limit` caps row count; continue with `next_offset`, not `offset+limit`.
Summaries, acknowledgement IDs and individual rows are not truncated; a large indivisible row
or required summary can exceed the budget.

### Limits, output paths and errors

Limits: 100 operations/call, 16 managers, 64 version profiles, 1000 files/32 MiB output;
at most 100 final handler slots; each body ≤64 KiB UTF-8 and ≤2000 lines, all bodies ≤1 MiB.
Exceeding them gives `ed_authoring_resource_limit`.
An operations row may exceed the soft page budget but not body limits.
`offset≥0`, `1≤limit≤200`; at most 200 mixed-kind rows per page.
Input cache: up to 32 entries/128 MiB source text, evicted by age.
Overlay authoring has no persistent project or `draft_id`; manager projects use `ed_create` below.

Build reads the previous manifest from the computed
`workspace/ed-authoring/<name>-<first-8-base-configuration-UUID-characters>/` directory and
preserves decisions, UUIDs and one interceptor per manager.
For `scope="manager"` that directory is fixed
(`workspace/ed-authoring/<manager-name>-<hash>`). `output_dir` is accepted only for overlay;
a manager build that passes another directory is refused with `ed_authoring_path`
(«Разрешён только вычисленный каталог комплекта»).
Foreign/changed content blocks writes. Other `output_dir` values, `rules_dir`, symbolic links and
junctions are forbidden. Publication failure preserves the previous kit.
A human installs it following the instructions.

Errors: `invalid_argument`; `project_not_found`/`ed_schema_not_found`/`structure_not_found`
for snapshot dependencies; `ed_authoring_precondition` with
`failures[{id,address,message,source:{file,line}}]` and `summary`;
`ed_authoring_ack_required` with `required_acknowledgements`/`preview_hash`;
`ed_authoring_stale` for changed inputs, preview hashes or previous kit during writing;
`ed_authoring_path` for foreign files/directories, links or paths outside workspace;
`ed_authoring_resource_limit` with `resource/limit/actual`; `ed_authoring_io` for reading/publication.
An unread other-version schema remains `other_version_unverified`; core failures retain IDs
and origins. JSON shape/enums give `invalid_argument`; handler/dependency preconditions give
`ed_authoring_precondition` (IDs in [checks.md](checks.md)).
Acknowledge exact notice IDs, including `ed.author.preserve_absence_keeps_value` and body notices.
The new hash includes canonical bodies, bindings and the full layer report; an old preview
cannot authorize changed decisions/inputs. Manual edits to owned bodies block rebuild with
`owned_content_changed`; directory changes during publication give `ed_authoring_stale`.

## Writing a manager module

`scope="manager"` writes a complete interface-2 manager. Calls without `scope` retain
the overlay contracts above. Operations cover ПКО, ПОД, direct/reference/algorithmic header ПКС,
identification/search, ПКПД/value pairs, parameters, handlers, conversion events and algorithms.
Reserved kinds refuse with `unsupported_form`.
No BSL executes during authoring; installation and live exchange are separate steps.

Manager validation/build also report two live-exchange risks. `ed.schema.reference_type_partial`
warns when a direct send reference ПКС targets a ПКО covering only part of the configuration
attribute's composite type; key properties are identified explicitly. Use an algorithmic ПКС
to choose the ПКО by the value's type. ПКПД and algorithmic properties are excluded.
`ed.handler.format_enum_as_string` warns when editable receive code compares an XDTO enumeration
structure with a string or passes it to `СтрНайти`/`ВРег` without extracting `.Значение`.
It follows direct reads, literal subscripts, `ДанныеXDTO.Свойство` output variables and arguments
passed to local algorithms. Imported preserved bodies are exempt; without a schema it skips with
`schema_required`. Both warnings require build acknowledgement. See pitfalls 22–23.

The kit's “Проверьте данные перед первым обменом” block is a single section. Subheading
“Обязательные незаполненные свойства” lists count queries for sources whose `FillChecking`
is not `ShowError`. Subheading “Ключевые свойства ссылочных типов” lists read-only queries
for declared sources of mandatory reference-type keys, including attributes with `ShowError`:
data-exchange loading mode can bypass fill checking. The same object and attribute appears
in one query. Unmapped algorithmic sources cannot be inferred.

1. Load the host structure and open its XDTO schema with `ed_schema_open`.
2. Call `ed_create` with an explicit `project_id`, host (`project,configuration` from
   `project_list` or `configuration_path`), `plan`, one `format_version` route key,
   and optional `schema_id,structure_id`. `extensions` is the ordered list of host extensions.
   Catalog extensions apply by default; an explicit empty list excludes them.
   `reference_manager={name,path}` identifies the typical manager for this exact route key.
   If null, adjacent `reference_manager_reason={id,message}` explains the unavailable route/source.
   A missing plan refuses with a paged `plan_candidates` list of ED plans.
3. Query `ed_authoring_candidates(scope="manager",kind="objects")`, then `kind="properties"`
   for a selected pair. Both accept `reference_document_id="auto",target.project_id` to load
   that route's typical manager and reveal semantic renamings. Choose each mapping explicitly.
4. Preview `ed_apply` with the current revision. Read canonical operations, changes and
   notices through pages; apply with its `preview_hash` and confirmations, omitting `operations`.
5. Navigate the returned `document_id` with `ed_overview`, `ed_list`, `ed_get`, `ed_locate`.
   `ed_validate` adds `ed.writer.*`, `ed.handler.unknown_name` and `writer` metadata.
   Pass open schema/structure IDs for the existing schema and metadata checks.
6. Preview `ed_authoring_build(scope="manager")`, review notices/files, then write with
   its `build_hash` and all required acknowledgement IDs.
7. `ed_close(project_id)` deletes the durable manager snapshot and its current read-only
   document; written kits remain. Closing just `document_id` closes only that reader snapshot.

`ed.handler.unknown_name` is an error in editable handler/algorithm/conversion-event bodies:
it reports the code address, body line, unknown name and actual formal parameters.
On a receive ПОД, use `ДанныеXDTO`; `ОбъектОбработки` is an executor-wrapper key, not a local name.
Scope includes parameters, declared/assigned locals, loop variables, module methods, configuration
common modules and platform globals; strings/comments do not count. Assignment introduces a name
after its right-hand side. Without an XML structure's common-module inventory, the check skips with
`structure_required`. Only `authored/editable` bodies are checked; `imported_opaque` and `retained`
bodies are exempt. This lexical check does not execute code
or prove assignment in every control-flow branch. Errors block build and cannot be acknowledged.

The kit instruction's ПКС total and runtime probe both count header properties plus all table-part
properties, including the initialized reference property on each send ПКО.

### Creation, import and recovery

```json
{
  "project_id": "positions",
  "mode": "new",
  "project": "HostProject",
  "configuration": "full",
  "plan": "ПланФормата",
  "format_version": "1.20",
  "interface_version": 2,
  "schema_id": "<open-schema-id>",
  "structure_id": "<loaded-structure-id>",
  "identity": {"name": "кд3м_Менеджер", "prefix": "кд3м_", "module_name": "МенеджерОбмена"}
}
```

An explicit `identity.name` takes precedence and preserves its UUID seed. New projects default
to `кд3м_Менеджер_<project-suffix>`, where the suffix is the first 32 characters of `project_id`
with characters outside Latin/Cyrillic letters, ASCII digits and `_` replaced by `_`,
followed by `_` and a 12-character hash of the full ID. Stored names of existing projects stay unchanged.
The name is at most 59 characters; different project IDs receive different kit directories and
UUID namespaces, including IDs that coincide after sanitizing or truncation.
Other identity defaults are those in this example, with `synonym="Менеджер обмена ED"`,
`version="0.1"`, `compatibility_mode=null` (inherit the host compatibility mode).
For import, use `mode="import",document_id="<ed_open-project-id>"` plus the same host/route
inputs. A standalone module inside the host `CommonModules` can supply its host path.
The source file stays intact. Imported text renders in `preserve` mode;
new managers render from the template. Layered reader snapshots cannot be imported.

Create returns `project_id,revision,existing,document_id,counts,executor_profile,notices,
import_report`. `counts` covers rule kinds; `import_report` includes kind/state counts,
diagnostic count and a page of diagnostics (`kind="diagnostic",code,address`) followed by
entries (`kind,address,logical_id,state,reason`). Repeat creation with `offset,limit` to
read further pages (`limit=20` by default); these controls do not enter project identity.
`section="import_report"` is the default; `notices`, `differences` and error `plan_candidates`
select their continuation pages. Offset applies only to the selected section; sibling pages start at 0.
`executor_profile={profile_id,verified,mismatches}` comes from a fresh comparison of host
executor modules and explicitly selected extensions. A mismatch permits creation but returns
`executor_profile_unverified`; the same live comparison runs on validation and build.
An extension intercepting the executor invalidates confirmation of its profile.

Projects persist in `workspace/.ed-projects/`. Repeating creation with the same inputs,
including resolved identity, schema/structure IDs and import source ID, returns `existing=true`
and the current revision. Omitted identity keeps the stored resolved identity on reopening.
Different arguments (including mode, host/project/configuration, plan, version, interface,
explicit identity and schema/structure IDs) refuse with `creation_arguments_changed` and
`differences[{field,existing,requested}]`.
`extensions` differences distinguish omission (`null`) from an explicit empty list (`[]`);
internal bookkeeping names are not exposed. Windows paths that would exceed the project file limit
refuse with `ed_authoring_path` before writing. Rebind file-write failures use `ed_authoring_io`;
The next request recovers the transaction journal. With the same arguments, changed input contents return
`existing=true` and a `creation_inputs_changed` notice with differences and a rebind hint;
the model keeps its original bindings. Apply/build refuse changed fingerprints until rebind.
Difference pages use `section="differences",offset,limit` and expose `difference_count,next_offset,has_more`.
After restart, reopen bound inputs before repeating `ed_create`. Missing schema/structure
snapshots refuse quickly with `ed_authoring_precondition`, failure `manager_inputs_not_open`,
`missing_inputs[{kind,id}]` and executable `reopen_calls[{tool,arguments}]`.
Saved creation arguments are `workspace/.ed-projects/<project_id>/creation.json`, field
`arguments`. Reopen the schema and structure from `reopen_calls`, then call `ed_create` with
that `project_id` and those arguments except the internal `extensions_checked` flag.
A catalog project stores both `project` and the resolved `configuration_path`; pass both when
they name the same dump. Also pass `extensions`, `plan`, `format_version`, `identity`,
`schema_id` and `structure_id` from that object. Omitting `plan` or a binding id is a different
call and is refused.
For catalog projects these are `ed_schema_open(project,configuration,package,format_version)` and
`structure_load_project(project_id,configuration_id,structure_id)`; dump projects receive
stored package/import paths and `structure_load_xml(configuration_path,extension_paths,structure_id)`.
Rebind refusals include the same calls; missing saved parameters are named explicitly.
No inputs are loaded implicitly. If restored IDs differ, use `ed_create(mode="rebind")`.
Once inputs are open, `ed_create` restores navigation.
The project retains schema source hashes, the host structure fingerprint and the configuration
dump fingerprint (the same export markers used by structure loading) for stale checks.
There is no additional manager-list tool.

Use `ed_create(mode="rebind",project_id=...,schema_id=...,structure_id=...)` to accept fresh
bindings. Reopen changed schemas with `ed_schema_close/open` first. Omitted host, route,
identity and binding IDs keep their previous values. With `project`, omitted `extensions` uses
that catalog configuration's current extension list; `extensions=[]` explicitly disables it.
With a dump path, omitted extensions retain the stored list and its checked status.
Rebind preserves rules, source text,
existing operation decisions and receipt files, adds a service binding decision and changes
revision. It detects the executor again and returns `rebound=true`, validation counts and
validation notices on the new inputs; notices do not discard the model. A successful rebind
does not return `creation_inputs_changed`. Rebind uses a durable journal: after an interrupted
write, the next operation commits the new inputs if their model was saved, or rolls back to
the old inputs otherwise, before allowing another apply. Recovery returns
`rebind_recovered` with `outcome="committed"|"rolled_back"` on reopening; this notice remains
in stored metadata until the next successful rebind. Rules and receipt history survive recovery.
The compact response includes `validation.issue_count` and up to ten validation notices;
read the full report with `ed_validate(document_id,schema_id,structure_id)` and its pages.
Import without a catalog project or an explicit `extensions` list reports
`extensions_unverified`, even if the base executor matches. Pass `extensions=[]` to state
that no extensions apply. Manager IDs have no reserved reader-shaped pattern: creation refuses
an already open reader ID, and `ed_open` refuses a computed ID owned by a durable manager
(`document_id_owned_by_manager`), including after restart. Ordinary reader IDs of any length
can be closed with `ed_close`.
`ed_close` also removes damaged projects and unfinished `creation.json` snapshots;
an unfinished creation with other arguments refuses with `differences`.

### Operation forms

Operation keys: required `client_id` (1–200 characters), `kind,action`; optional
`target_id` **or** `address`, `owner_id,container_id,after_id,patch,clear`.
Omitted/null fields keep values; `clear` removes them. No patch/clear overlap;
delete/move accept neither. Client IDs remain reserved in project history after entity deletion
and snapshot reload. Reusing one for a different operation refuses with `client_id_taken`, the
previous operation hash (its revision) and entity address; choose a new ID. An identical retry
remains idempotent. Deletion does not erase the history needed to distinguish these cases.

<!-- ed-writer-kinds -->
| `kind` | Supported `action` | Owner and placement |
|---|---|---|
| `manager` | `update` | Header; no target/owner/position |
| `pko` | `create`, `update`, `delete`, `move` | Module; no owner |
| `pod` | `create`, `update`, `delete`, `move` | Module; no owner |
| `property` | `create`, `update`, `delete`, `move` | ПКО or table-part owner on create; header/group/conditional container |
| `identification` | `update` | Identification target; inferred/explicit ПКО owner |
| `pkpd` | `create`, `update`, `delete` | Type/direction container; no owner |
| `value_mapping` | `create`, `update`, `delete`, `move` | ПКПД owner on create; direction container |
| `parameter` | `create`, `update`, `delete` | Parameter entrypoint; no owner |
| `handler` | `create`, `update`, `delete` | ПКО/ПОД owner on create; module container for method |
| `conversion_event` | `update` | Event/code-unit target; no owner/position |
| `algorithm` | `create`, `update`, `delete` | Module container on create; no owner |
| `table_part` | `create`, `update`, `delete`, `move` | ПКО owner; header/conditional container. Owns its row properties. |
| `format_package` | `create`, `update`, `delete` | Project format package; no owner. `source` imports a JSON/XDTO file |
| `format_type` | `create`, `update`, `delete`, `move` | Package owner on create; order inside the package |
| `format_property` | `create`, `update`, `delete`, `move` | Type owner on create; order = XDTO property order |
| `routine` | — | Reserved (`unsupported_form`) |
| `write_policy` | — | Reserved (`unsupported_form`) |
<!-- /ed-writer-kinds -->

| Target/position | Contract |
|---|---|
| IDs / addresses | Writer IDs (`result_id`/navigation). Resolve after preceding operations; direction qualifiers work. Legacy top-level `address` refuses positional `~N`/`#N`; address-reference objects accept exact listed addresses against the current revision. |
| Algorithm addresses | `Код/<name>` is canonical in list/get replies; `Алгоритм/<name>` is an accepted alias for read and edit address parameters. |
| Client ID lifetime | IDs persist in the project's decision journal for idempotent apply/restart receipts. Reusing an ID with different content refuses, naming that ID and its entity address; use a new ID for a new decision. Packet reference syntax does not reset this lifetime. |
| Create result | No target/address; client-derived ID. Handler result = binding. |
| `after_id` on create | Omitted: append (import: generator key); null: first. Explicit placement also needs container. |
| `move` | Destination required: `container_id` or explicit `after_id`; omitting both refuses. Container alone: append; null: first. Direction changes recheck references. |
| Position IDs | Layout container; anchor element/entity/container inside. No crossing retained context or owner/direction boundaries. |
| Packet references | `{"client_id":"earlier"}` in `owner_id,container_id,after_id,target_id`, `conversion`, `used_pko[]`, handler `target` or their `target_id`. Unknown/forward/deleted refuses; strings = IDs. |
| Address references | `{"address":"ПКО/Name"}` in the same fields, including `conversion`, `used_pko[]`, handler `target` and nested `target_id`. Resolves against the model after preceding operations. Same-name rules require `ПКО/Name~send` / `~receive`; ambiguity refuses with candidate addresses in `references`. Missing/forward/deleted addresses refuse the packet. Exact listed child/container addresses also work. |

ПКО ID = header container, not module. Handler target references an earlier algorithm or handler's method.

### Patch fields and typed values

`!` = create requirement; defaults = creation only. Identifier = nonempty BSL name.
Directions: `["send"]`, `["receive"]`, `["send","receive"]`, `["both"]`; no duplicates/mixed `both`.

| Value DTO | JSON / constraints |
|---|---|
| Absent (`V?`) | `{"state":"unset"}`; optional Value default |
| String (`S`) | `{"state":"string","value":"text"}`; no CR; LF allowed |
| Boolean (`B`) | `{"state":"boolean","value":false}` |
| Number | `{"state":"number","value":"0.1234567890123456789"}`; finite JSON numbers also work; string preserves precision |
| Date | `{"state":"date","value":"20261005000000"}`; digits only |
| Undefined | `{"state":"undefined"}`; no `value` |
| Reference (`R`) | `{"state":"reference","reference_parts":[...]}`: metadata `["Метаданные",collection,type]`, value `[collection,type,value]` |

<!-- ed-writer-patches -->
| `kind` | `patch` fields: type, defaults and restrictions | `clear` |
|---|---|---|
| `manager` | `manager_name`: Identifier; `title`, `generated_at`: S/V?, single line, date needs title; `text_style`: `{encoding:"utf-8",newline:"\n"/"\r\n"/"mixed",bom:boolean,indent:string}` (defaults UTF-8/CRLF/BOM/tab). Retained text blocks EOL/indent changes. Public `interface_version`, `host`, `format_bindings`, `executor_profile` rejected; rebind for bindings. Interface 2. | None; title/date accept V? |
| `pko` | `name`!: Identifier; `directions`!; `configuration_object`: R/V?; `format_object`: S/V?; `group_flag`: B/V?; `extensions`: unique nonempty URI strings, default `[]`, replace with `[]` or clear to remove init; `identification`: IdentificationPatch, create only; `events`: Event DTO array, default `[]`, unchanged-only (edit via `handler`). Values default unset. | `configuration_object`, `format_object`, `group_flag`, `extensions` |
| `pod` | `name`!: Identifier; `directions`!; `configuration_selection`: R/V?; `format_selection`: S/V?; `clear_data`: B/V?; `used_pko`: references, default `[]`; `events`: unchanged-only as ПКО. Values default unset. | `configuration_selection`, `format_selection`, `clear_data` |
| `property` | `configuration_property`!, `format_property`!: strings, one may be empty; `property_kind`: `direct` (default)/`reference`/`pkpd`/`algorithm`; `algorithm_flag`: integer 0 (default)/1; `conversion`: reference, default empty; `namespace`: string `""`, sixth argument; header supports direct, table rows support all property kinds; `argument_presence`: 3–7 booleans, first three true (default), helper-limited, empty tail trimmed. | None |
| `table_part` | `configuration_property`!, `format_property`!: identifiers (one may be empty); `namespace`: string `""`, fourth argument; `argument_presence`: first three true, URI needs fourth true, empty tail trimmed. Condition and interface 1 unsupported. Create for receive/both requires confirmation of `table_part_replace`: receiving replaces the entire table part; send-only creates need none. Each notice names its full `ПКО/<owner>/ПКТЧ/<group>` address; confirm every group in the packet. Duplicate names ignore case: send format refuses, receive configuration requires confirmation, including rename/move and owner direction changes. Existing imported duplicates stay diagnosed. Invalid imported names stay retained with a reason. Imported groups keep order; new groups use generator keys; preserve never realigns neighbours or adds an imported group's missing separator. | None |
| `identification` | `mode`: S/V?, one of `ПоУникальномуИдентификатору`, `ПоПолямПоиска`, `СначалаПоУникальномуИдентификаторуПотомПоПолямПоиска`; `search_sets`: nonempty string arrays, default `[]`; `not_found_policy`: V? only. Receive required; field-search modes need search sets. No "no search" enum. | `mode`, `search_sets`, `not_found_policy` |
| `pkpd` | `name`!: Identifier; `directions`!; `configuration_type`!: R; `format_type`!: S; `data_kind`: `enumeration` (default)/`predefined`. R path: `["Метаданные","Перечисления",name]` / `["Метаданные","Справочники",name]` respectively. | None |
| `value_mapping` | `direction`!: `send`/`receive`, allowed by owner; `configuration_value`!: R `["Перечисления" or "Справочники",ownerType,value]`; `format_value`!: S. Unique send key = configuration value; receive key = format string. | None |
| `parameter` | `name`!: Identifier; `default`: Value above, default unset/implicit; `unknown` rejected. | `default` |
| `handler` | `event`!: name below, create only; new `body`!: string, or `target`: existing editable code-unit reference with exact event signature (without body). `restore_dispatcher`: boolean false, update only. Update accepts body/target/restore; deferred event requires a procedure algorithm target. | `body`; deferred body via `algorithm` |
| `conversion_event` | `body`: exact string, required on update unless cleared. | `body` |
| `algorithm` | `name`!: Identifier; `body`!: string; `routine_kind`: `procedure` (default)/`function`; `parameters`: formal-parameter text `""` (supports `Знач`, defaults, commas); `exported`: boolean false. Entrypoints, dispatchers/events, `ДобавитьПКО_…`/`ДобавитьПОД_…` and handler-template names reserved. | `body` |
| `format_package` | `metadata_name`: Identifier; `namespace`: own URI ≠ base; `base_version`, `base_namespace`: default from the single binding; `imports`: URI list; `types`: full types, create only; `origin`: `authored`/`imported`; `source_sha256`: import file hash. Create may pass `source` (path) instead: the service expands it into these fields. | `imports` |
| `format_type` | `name`: local name; `role`: `object`/`key`/`reference`/`row`/`table`/`enumeration`/`value`; `properties` (create only): `name` local, `type` QName, `lower`, `upper`, `nillable`, `form`, `inline_type`; `base`, `key_property`: QName; `facets`; `open`, `abstract`, `ordered`, `sequenced`: B; `variety`; `exported`: B. | `base`, `facets`, `open`, `abstract`, `ordered`, `sequenced`, `variety`, `key_property` |
| `format_property` | `name`: local name; `type`: QName `{"namespace","local"}`; `lower` (default 1); `upper` (default 1, null unlimited); `nillable`; `form`: `element`/`attribute`/`text`; `inline_type`: full type. | `upper`, `form`, `inline_type` |
<!-- /ed-writer-patches -->

| ПКС form | Required combination |
|---|---|
| `direct` | Flag 0, no conversion |
| `reference` | Flag 0, ПКО conversion |
| `pkpd` | Flag 0, ПКПД conversion |
| `algorithm` | Flag 1; optional conversion rule; logic in handler/algorithm |

Kind changes require explicit flag **and** conversion (`{"kind":"conversion"}` clears).
Targets must exist per owner/guard direction, including retained references. ПКО/ПКПД names
share a space; same-name send/receive targets used in both directions require joint rename.
ПКО conversion is always interpreted by the property's owner/guard direction. An explicit
address or ID must cover every such direction; selecting `ПКО/Twin~send` for a receive
or bidirectional property refuses. Use the matching address, or a name reference to let
each direction select its same-name ПКО. The generated call stores the name only.
Case mismatches stay diagnosed (`ed.writer.reference_case_mismatch`).
`dangling_reference` reports the target kind/name and missing direction; create that target
earlier or in the same packet. Table separators accept blank or whitespace-only lines;
preserve retains them exactly. Table/column trailing comments survive edits and canonical rendering.

| Reference field | Accepted shape |
|---|---|
| `conversion` | `{"kind":"pko","target_id":"<id>","resolution":"resolved"}` (or kind `pkpd`); alternatively `{ "kind":"pko", "name":"ExactName" }`, resolved by direction. Name defaults empty/inferred. Also client/address references (e.g. `{"address":"ПКО/Target"}`) or nested target-ID reference. Empty: `{"kind":"conversion"}`. |
| `used_pko` | Array of `{"kind":"pko","target_id":"<id>","resolution":"resolved"}`, client or address references; kind defaults `pko`, name empty/inferred. Name alone insufficient; `[]` removes all. |
| Handler `target` | `{"kind":"code_unit","target_id":"<method-id>","resolution":"resolved"}`; optional name. Also client/address references (e.g. `{"address":"Код/Search"}`) or nested target-ID reference; a binding address selects its method. |

### Code frames, bodies and dependencies

| New handler event | Owner / parameters in generated frame |
|---|---|
| `ПриОбработке` | ПОД: ДанныеИБ (receive-only: ДанныеXDTO), ИспользованиеПКО, КомпонентыОбмена |
| `ВыборкаДанных` | ПОД send function: КомпонентыОбмена |
| `ПриОтправкеДанных` | ПКО send: ДанныеИБ, ДанныеXDTO, КомпонентыОбмена, СтекВыгрузки |
| `ПриКонвертацииДанныхXDTO` | ПКО receive: ДанныеXDTO, ПолученныеДанные, КомпонентыОбмена |
| `АлгоритмПоиска` | ПКО receive procedure: ДанныеИБ, ПолученныеДанные, КомпонентыОбмена; dispatcher uses these same parameter keys. Runs after field search; ДанныеXDTO is not passed (XDTO:1911–1916,8697–8730). |
| `ПередЗаписьюПолученныхДанных` | ПКО receive: ПолученныеДанные, ДанныеИБ, КонвертацияСвойств, КомпонентыОбмена |
| `ПослеЗагрузкиВсехДанных` | ПКО: existing procedure algorithm target, no new frame/body |

| Code operation | Text and frame contract |
|---|---|
| Create | Generates binding/frame/branch. No frame in body; CRLF → module EOL, LF-delimited lines gain a tab. Region/adjacent-rule placement. |
| Update/clear body | Exact heading-to-closing text including first LF/CRLF and final newline/indent, e.g. `"\n\tX=1;\n"`. Clear keeps frame; semantics not parsed/executed. |
| Body restrictions | Lone CR/VT/FF/U+0085/U+2028/U+2029/U+001C–U+001E rejected with position; balanced regions, intact method boundaries. |
| Dispatcher | Only changed bindings affect branches; imported defects/aliases remain. Identifiers: case-insensitive; literals: exact. |
| Old projects | Snapshot format 5 reads published formats 3/4. Imported W1/W2/W3 snapshots are reread from preserve text including applied edits, with entity IDs and decision history transferred. Own empty dispatchers/helpers retain their provenance checks. Text and opaque bodies remain; reads do not write disk. Next successful apply writes format 5. Unsafe migration refuses on load with a reason and recovery guidance; importing a new project loses prior decisions. |
| Unsupported event | `handler create` returns `unsupported_form` and names the unsupported event. Generator extension fields are retained without guessing executor behavior. |
| Restore | `handler update` + `restore_dispatcher:true`, confirm execution change. Occupied literal calling another method refuses with callee/line; retained branch cannot change. |
| Conversion events | Update/clear existing `ПередКонвертацией`, `ПослеКонвертации`, `ПередОтложеннымЗаполнением`, `ПередОбработкойУдаляемогоОбъекта`; event/code ID or `Событие/<name>`. No create. |
| Algorithm update | Rename updates local direct calls/bindings/branches, not strings. Signature change with calls needs review of locations/visible mismatches; deferred algorithms remain procedures. |
| Rule rename | Updates declaration/bindings/frames/branches/ПКС/used-ПКО; lists unchanged body mentions. |
| Delete | Non-cascading; references refuse. Own bindings/branches/handlers removed; ambiguous retained copies require confirmation. Edit dependencies explicitly. |
| Parameter uses | Indexed `ПараметрыКонвертации.Name` (also via components) blocks rename/delete; computed string/index/variable/iteration access needs confirmation. |

### Error codes and confirmations

Outer codes: `invalid_argument`, `ed_authoring_precondition`, `ed_authoring_stale`,
`ed_authoring_ack_required`. Below: preview `failures.reason` (apply errors: `failures.id`) and notices.

| ID | Where / effect |
|---|---|
| `unsupported_form` | Unsupported kind/action/form/policy |
| `model_invalid` | Invalid target/client/fields/body/signature; occupied literal |
| `dangling_reference` | Broken references; locations in `references` |
| `opaque_context_changed` | Retained context would change |
| `unstable_address`, `unreachable_group` | Positional address / unreachable direction guard |
| `manager_binding_requires_rebind` | Precondition `failures.id`: public binding/interface edit |
| `confirmation_required` | Layer apply only; service uses `ed_authoring_ack_required` |
| `code_name_literals`, `code_handler_references` | Notice: unchanged body name mentions |
| `computed_dependencies`, `computed_algorithm_calls` | Notice: computed targets; algorithm rename/delete conservatively warns if bodies exist |
| `algorithm_signature_calls` | Notice: signature changes with calls/branches |
| `handler_execution_changed` | Notice: restored branch changes execution |
| `orphan_handler` | Notice: rebinding/rule deletion leaves unbound methods/branches |
| `table_part_replace` | Group create for receive/both only: required confirmation that receiving replaces the whole table part; full owner/group address. Send-only groups produce no such notice. |

Confirm every notice with `confirmations:[{"code":"…","notice_hash":"<exact-hash>"}]`.
Read `section="notices"` for locations. Validation `ed.writer.*` IDs: [checks.md](checks.md).

### Executable packet examples

Each array is `operations` for a fresh interface-2 manager; preview then apply with hash/confirmations.

Two-property catalog, inline identification and send/receive ПОД:

<!-- ed-writer-example: catalog -->
```json
[
  {"client_id":"positions-pko","kind":"pko","action":"create","patch":{"name":"Должности","directions":["send","receive"],"configuration_object":{"state":"reference","reference_parts":["Метаданные","Справочники","Должности"]},"format_object":{"state":"string","value":"Справочник.Должности"},"identification":{"mode":{"state":"string","value":"СначалаПоУникальномуИдентификаторуПотомПоПолямПоиска"},"search_sets":[["Наименование"]]}}},
  {"client_id":"positions-name","kind":"property","action":"create","owner_id":{"client_id":"positions-pko"},"after_id":null,"patch":{"configuration_property":"Наименование","format_property":"Наименование"}},
  {"client_id":"positions-short","kind":"property","action":"create","owner_id":{"client_id":"positions-pko"},"container_id":{"client_id":"positions-pko"},"after_id":{"client_id":"positions-name"},"patch":{"configuration_property":"НаименованиеКраткое","format_property":"НаименованиеКраткое"}},
  {"client_id":"positions-send","kind":"pod","action":"create","patch":{"name":"Должности_Отправка","directions":["send"],"configuration_selection":{"state":"reference","reference_parts":["Метаданные","Справочники","Должности"]},"clear_data":{"state":"boolean","value":false},"used_pko":[{"client_id":"positions-pko"}]}},
  {"client_id":"positions-receive","kind":"pod","action":"create","patch":{"name":"Должности_Получение","directions":["receive"],"format_selection":{"state":"string","value":"Справочник.Должности"},"used_pko":[{"client_id":"positions-pko"}]}}
]
```

Reference ПКС through another ПКО:

<!-- ed-writer-example: reference -->
```json
[
  {"client_id":"ref-owner","kind":"pko","action":"create","patch":{"name":"ReferenceOwner","directions":["send","receive"]}},
  {"client_id":"ref-target","kind":"pko","action":"create","patch":{"name":"ReferenceTarget","directions":["send","receive"]}},
  {"client_id":"ref-property","kind":"property","action":"create","owner_id":{"client_id":"ref-owner"},"patch":{"configuration_property":"Родитель","format_property":"Parent","property_kind":"reference","conversion":{"client_id":"ref-target"}}}
]
```

ПКПД pair and ПКС (catalog data: `data_kind="predefined"`, `Справочники` replaces `Перечисления`):

<!-- ed-writer-example: predefined -->
```json
[
  {"client_id":"status-owner","kind":"pko","action":"create","patch":{"name":"StatusOwner","directions":["send"]}},
  {"client_id":"status-rule","kind":"pkpd","action":"create","patch":{"name":"StatusValues","directions":["send"],"configuration_type":{"state":"reference","reference_parts":["Метаданные","Перечисления","Статусы"]},"format_type":{"state":"string","value":"Status"}}},
  {"client_id":"status-pair","kind":"value_mapping","action":"create","owner_id":{"client_id":"status-rule"},"patch":{"direction":"send","configuration_value":{"state":"reference","reference_parts":["Перечисления","Статусы","Активен"]},"format_value":{"state":"string","value":"Active"}}},
  {"client_id":"status-property","kind":"property","action":"create","owner_id":{"client_id":"status-owner"},"patch":{"configuration_property":"Статус","format_property":"Status","property_kind":"pkpd","conversion":{"client_id":"status-rule"}}}
]
```

Conversion parameter:

<!-- ed-writer-example: parameter -->
```json
[{"client_id":"timeout","kind":"parameter","action":"create","patch":{"name":"Timeout","default":{"state":"number","value":"30.125"}}}]
```

Event binding/frame and conversion-event body update:

<!-- ed-writer-example: handler -->
```json
[
  {"client_id":"handler-owner","kind":"pko","action":"create","patch":{"name":"HandledOwner","directions":["send"]}},
  {"client_id":"send-handler","kind":"handler","action":"create","owner_id":{"client_id":"handler-owner"},"patch":{"event":"ПриОтправкеДанных","body":"ДанныеXDTO.Вставить(\"Комментарий\", \"Example\");"}},
  {"client_id":"shared-owner","kind":"pko","action":"create","patch":{"name":"SharedHandlerOwner","directions":["send"]}},
  {"client_id":"shared-handler","kind":"handler","action":"create","owner_id":{"client_id":"shared-owner"},"patch":{"event":"ПриОтправкеДанных","target":{"client_id":"send-handler"}}},
  {"client_id":"before-conversion","kind":"conversion_event","action":"update","address":"Событие/ПередКонвертацией","patch":{"body":"\n\t// Agent-owned conversion body.\n"}}
]
```

Function algorithm with a defaulted parameter:

<!-- ed-writer-example: algorithm -->
```json
[{"client_id":"normalize","kind":"algorithm","action":"create","patch":{"name":"Normalize","routine_kind":"function","parameters":"Знач Text, Suffix = \"\"","exported":false,"body":"Возврат Text + Suffix;"}}]
```

Table-part group and a direct row property (the property owner is the group):

<!-- ed-writer-example: table_part -->
```json
[
  {"client_id":"row-owner","kind":"pko","action":"create","patch":{"name":"RowOwner","directions":["send","receive"]}},
  {"client_id":"rows","kind":"table_part","action":"create","owner_id":{"client_id":"row-owner"},"patch":{"configuration_property":"Строки","format_property":"Rows"}},
  {"client_id":"quantity","kind":"property","action":"create","owner_id":{"client_id":"rows"},"patch":{"configuration_property":"Количество","format_property":"Quantity"}}
]
```

Search handler attached by address to a rule from the preceding operation (the same form
works for rules from earlier packets):

<!-- ed-writer-example: search_address -->
```json
[
  {"client_id":"address-bank","kind":"pko","action":"create","patch":{"name":"Bank","directions":["receive"]}},
  {"client_id":"address-search","kind":"handler","action":"create","owner_id":{"address":"ПКО/Bank"},"patch":{"event":"АлгоритмПоиска","body":"ДанныеИБ = Неопределено;"}},
  {"client_id":"address-code","kind":"property","action":"create","owner_id":{"address":"ПКО/Bank"},"patch":{"configuration_property":"Code","format_property":"Code"}}
]
```

### Preview and apply responses

`ed_apply` preview returns `project_id,revision,future_revision,preview_hash,applied=false,
counts,operation_count,change_count,failures,skipped,required_confirmations,confirmation_count` and a page.
W2 changes operations/changes/notices; top-level keys stay.

| Response | Contract |
|---|---|
| `operation_count` | Includes failures; failed resolution/application has empty `result_id`. |
| `failures`, `skipped` | Page objects; rows respectively `reason,address,message,references` and repeated `client_id`. |
| `section` | `summary`: notices, changes, compact operations; `operations`: `operation,operation_hash,result_id`; `changes`: before/after; `notices`: code, locations, `notice_hash`. |
| Confirmations | Header holds ten; `confirmation_count,confirmations_has_more,confirmations_next_offset` cover the rest. Read notice pages. |
| Paging | `offset,limit,total,has_more,next_offset`; continue by `next_offset`, even below limit. `truncated_by="size"`: whole rows shortened to budget. Offset applies only to the requested `section` (also `failures`, `skipped`); sibling pages start at 0. Applies to build/import pages. |
| Creation notices | `notice_count,notices_offset,notices_has_more,notices_next_offset`, optional `notices_truncated_by`; repeat creation with `section="notices"` and the next offset. |
| Preview | Saves packet; model/reader unchanged; no `document_id`. |
| Apply | Atomic, `section="summary"` only; saved revision + live `document_id`. Changed model: `applied=true`, former document closes. |
| No change | `applied=false,reason="no_operations"` (empty) / `"already_applied"` (all decisions repeated); current revision in both modes. |
| Receipt replay | `replayed=true,applied=false,reason="already_applied"`; paged summary/skipped, current revision/counts/document; survives restarts/later packets. |

Apply: omit `operations`; pass `expected_revision,expected_preview_hash,confirmations`.
Last eight previews persist across restarts; input/revision/hash/confirmation checks apply.
Explicit unchanged packets also work.

| Recovery code | Action |
|---|---|
| `preview_packet_missing`, `preview_packet_corrupt` | Resend operations; preview again if inputs changed. |
| `receipt_page_unavailable` | One-page receipt; navigate current document. |
| `ed_authoring_stale` | Snapshot superseded; reopen current project/document. |
| `ed_authoring_precondition` + `project_busy` | Preview while another process holds the project lock; retry. |

### Manager candidates and delivery

Candidate target:
`{schema_id,structure_id,direction:"send"|"receive"}`; property queries add
`configuration_object,format_type`. Object pages contain `candidate_id,configuration,format_type,
namespace,direction,confidence,reason,auto=false`. Property responses have separate pages for
matched properties, unmatched format/configuration properties and table parts, as produced by
the manager candidate library. IDs bind the input contents; requery after input changes.
Both plain and reference object pages expose `offset,limit,total,has_more,next_offset`.
Add `target.project_id` to check that the structure comes from the manager's configuration
dump and exactly its selected extensions; this applies to both candidate kinds, even when
the manager has no bound structure ID. An unknown project ID refuses.
With `target.project_id`, the project's format packages are read over the opened schema as
extension namespaces, the same way as in the `ed_validate` profile, for both kinds and for
reference rows; the opened `schema_id` is not changed. An own object type gives a row with the
package URI in `namespace`. An extension type with a base type's name is not a separate object
row (it adds properties to the base type): its properties appear in the base type's property
candidates with the package URI; the ПКО keeps the base name and adds the URI to `extensions`
(init). An own type paired by name leaves the synonym contest, so other synonym pairs may appear.
Use `{URI}Name` in `format_type` for an own type. IDs also bind the packages: requery after a
`format_*` operation. A schema whose version or base URI differs from the packages refuses with
`format_schema_mismatch`; an unreadable package refuses with `format_package_invalid`.

Property class `needs_pkpd` means a configuration enumeration meets a format enumeration:
create a predefined-data rule explicitly. These rows have `needs_rule=true`, `auto=false`,
`value_pairs[{configuration,format}]` for equal value names and
`unmatched_configuration_values,unmatched_format_values` for values still needing a decision.
No value mapping is chosen automatically.

For object candidates, optional `reference_document_id` adds semantic pairs from a typical
manager's ПКО with `confidence="reference",reason="так в типовом модуле",auto=false`
and `origin={document_id,address}`. The XML structure source establishes the host configuration;
Manager projects require XML structures; a foreign structure refuses with `ed.author.snapshot_mismatch`.
The reference snapshot must be inside that host's `CommonModules`. Pairs already suggested by names stay single rows;
rules definitely inapplicable to the selected version/direction are excluded.
For property candidates, the same parameter adds separate `class="reference_module"` rows
only for pairs not already suggested by names, with `confidence="reference"`, the same
reason/origin and `auto=false`. Equal configuration names (case-insensitive), physical XDTO
paths and namespaces merge into one name-based row with `references`:
`[{property_kind,rule_name,origin:{document_id,address},applicability}]`.
Multiple typical declarations remain separate entries in this evidence list.
`property_kind` is `direct`, `reference`, `pkpd`, `algorithm` (or `unresolved` for a missing target);
`rule_name` is the conversion target's name or null. Handler bodies are excluded.
Name-based pairs remain visible beside different pairs declared by the typical manager.
Manager property responses fit 8 KB by reducing the common window of all four sections.
Follow the response's top-level `next_offset` while `has_more=true`; `limit` is an upper bound,
and `truncated_by="size"` explains reduction. Each section also gives its total and continuation.
An indivisible oversized response refuses with `candidate_row_too_large`.
Use `reference_document_id="auto"` with `target.project_id` to resolve the exact plan/version
map and open its typical manager automatically; the returned `origin.document_id` is an
ordinary reader snapshot. Without a project, auto requires XML provenance and a unique ED
plan serving the schema version and extension paths stored in its source metadata. Extension
names alone cannot recover paths: `structure_extension_paths_unavailable` asks for
`target.project_id` or an explicit `reference_document_id`. An empty page without a reference
includes a hint to use auto.
If a previously opened typical snapshot changed, auto refuses with `ed_authoring_stale` and
its `reference_document_id`: close that snapshot with `ed_close`, then repeat auto.
An unavailable or ambiguous route refuses with `reference_manager_unavailable`; inspect
`ed_routes` and pass an explicit snapshot. Any own common-property group beneath root `КлючевыеСвойства`
is expanded, including `ДанныеКлассификатораБанков`; group names are unrestricted.
Groups that are references or another object's key-properties type stop expansion of their
whole subtree. Fields outside the own-key subtree retain the reference/classifier filter.
Manager-project primitive ПКС validation uses candidate compatibility, including string facets.
Ordinary snapshots and overlay reports retain their previous atomic type-check boundary.
Owner handlers no longer suppress declared direct ПКС type/range checks in either direction.
An obligatory format property without a rule remains a warning with a sending handler:
the handler may fill it, so verify its code. Manager builds require acknowledging this warning.
For manager-project snapshots, `ed.schema.value_range` warns when a sending string attribute
can exceed the format's `maxLength` (including unlimited strings) or cannot guarantee `minLength`:
the value will not export (XDTO:6103–6109). Build requires acknowledging these warnings.
Sending numeric limits remain `level="info"`, specifying which values will not export.
Receiving wider format values gives `info` about truncation, precision loss or failed writes;
fixed-length/date-part risks remain `info`. Messages name direction, both limits and the ПКС address.
`summary.info` counts information; filter by `level="info"`. Incompatible primitive types remain
warnings. Build checks bound types, ranges and required sources again, including after restart.
Review values or supply an algorithm.
Manager skipped pages retain machine-readable reasons and add a `hint` with the next action:
`non_atomic_type` requires a reference ПКО or algorithm, `qualifiers_unavailable` requires
updated structure/schema qualifiers, and `handler_may_supply` requires reviewing handler code.
For a table part with no format side, children report `empty_format_side`:
there is no format side to check. Configuration columns are still checked against the structure;
reopening the schema does not resolve this case.

```json
{
  "scope": "manager", "project_id": "positions", "expected_revision": "<current-revision>",
  "mode": "preview", "route": {"plan": "ПланФормата", "format_version": "1.20"}
}
```

Call this as `ed_authoring_build`; omit `route` to use the project's plan/version.
Omit `expected_revision` to build the project's current revision; a different revision
refuses with `ed_authoring_stale`.
Manager delivery defaults to a new extension (`"extension"` or `{"mode":"new_extension"}`).
Use `{"mode":"user_extension","extension":"Name"}` to merge into an existing dump listed in
the host configuration's `extensions` and `writable_extensions` in projects.yaml.
`extension` matches the dump's configuration name or final directory name; ambiguous names refuse.
Passing overlay `operations`, host/extension fields,
`version_scope` or `drop_operations` with manager scope refuses.
The response contains `scope,project_id,revision,document_id,build_hash,status,written,output_dir,
counts,runtime_verified=false,validation,required_acknowledgements,acknowledgement_count` and a page.
Sections: `summary,operations,notices,files,issues_after,skipped`. No section contains module text.
Summary shows notices and file sizes/hashes; operation pages show recorded decision IDs/hashes.
`level,check_prefix,address_prefix` filter notices and issues; acknowledgement IDs stay complete.
The header exposes up to twenty acknowledgement IDs. `section="notices"` pages the rest
with `offset` and `limit` (default 50, maximum 200). That page uses a 64 KiB JSON budget
so a default page holds 50 typical acknowledgements; other build sections stay at 4 KiB.
Continue with `next_offset`. `truncated_by="size"` means a row was dropped to stay in budget.
Writer errors and delivery failures refuse. Profile mismatch and writer warnings require
acknowledgements before writing. With `mode="write"`, pass current `expected_preview_hash=build_hash`
and `acknowledged_notices` containing all required IDs. Only `section="summary"` is accepted.
Input hashes, current profile, host XML, model revision and previous kit enter the hash and
are checked again before atomic publication. Owned files/UUIDs follow `render_manager_kit`;
foreign or edited kit contents block overwriting. Writes stay under `workspace/ed-authoring`.
Manager manifest schema v1 includes `project_id` and `creation_fingerprint`.
Every ПКО configuration object is checked against the bound exchange-plan content.
`ed.plan.content_missing` requires acknowledgement: the kit adds each missing object to
the adopted plan's `Ext/Content.xml` with `AutoRecord=Deny` and adopts the object unchanged.
`plan_content_additions` lists additions in the manifest; the instruction asks to check
the extension mark in the Configurator plan content. Registration remains the ПРО's job.
No additions preserve previous kit bytes. Unavailable content yields `ed.plan.content_unchecked`.
`registration_objects` (manager only) accepts structure names `Вид.Имя` without any ПКО
for that object. Unknown objects, unsupported event types and objects with a ПКО refuse.
The list is deduplicated and must be supplied in both preview and write. These objects enter
the plan content and registration event sources; they do not create conversion rules.
Existing plan members are also checked for registration coverage. Each missing object/event
produces `ed.plan.registration_unsubscribed` with a required acknowledgement. The kit adopts
the relevant standard event subscriptions and extends `Source` using `cfg:*Object.Name`
or `cfg:*RecordSet.Name`; the original handler remains inherited. Missing suitable standard
subscriptions refuse delivery. MD83Exp has no subscriptions: `ed.plan.registration_unchecked`.
The manifest exposes `registration_subscription_additions` (subscription name, base UUID,
event, added source types) and `registration_objects`; instructions list both and runtime checks.
Every added source type must be adopted by the extension: existing plan members whose types are
added to `Source` are adopted (object file and `ChildObjects` entry) without changing the plan
content and listed in `subscription_adopted_objects`; an unadopted source type refuses.
`structure_object` for a plan exposes compact `registration_subscriptions` descriptions;
each `structure_plan_content` item maps required events to covering subscription names.
`null` means subscription data is unavailable. `registration_retarget` adds acknowledged
`registration.plan_registration_unsubscribed` notices for active rules whose objects belong
to the plan but lack event coverage, with the same registration-only object advice as membership notices.
`ed.schema.required_unfilled` warns when a mandatory send property (including reference keys)
has a non-algorithmic source without `FillChecking=ShowError`; declarative ПКПД/ПКО conversion
does not protect empty values. Writing requires acknowledgement. The instruction includes
source-data count queries to run before exchange; the server does not execute them. Missing
structure yields an explicit skip. Missing `FillChecking` is a skip only when the check
found no warnings; otherwise `ed.schema.required_unfilled.partial` (`info`) names the skipped
objects (at most ten, then “и ещё N”) and the check is not listed as skipped. Reload old XML
structures, then rebind affected
manager projects to refresh input fingerprints. MD83Exp lacks this field.
Common validators retain data preflight on direct, cached and layered paths.
Overlay delivery reports omit it; the data-check instruction belongs to manager kits.
Schema/structure absence returns `reopen_calls` with saved source parameters, as with
`manager_inputs_not_open`; missing source parameters appear in `missing_reopen_parameters`.
`ed_validate` and manager build share the semantic readback check: `ed.writer.read`
reports the first differing entity address and field. Delivery additionally uses
`ed.author.model_invalid` for readback and required-frame/report preconditions.
Opaque bodies are compared as exact text. Existing authored snapshots recover generated
frames and derived dependency indexes on load; rule IDs and body text remain intact.
A kit owned by another project refuses with `kit_owned_by_other_project`, naming both owners
and suggesting `identity.name`; acknowledgements cannot bypass ownership. An unreadable
manifest also refuses. The same project ID with changed creation inputs requires the
`kit_creation_inputs_changed` acknowledgement. Updates to the project's own kit remain supported.

Errors retain JSON `code`: `invalid_argument` for shape/enums; `project_not_found`,
`ed_schema_not_found`, `structure_not_found` for dependencies; `ed_authoring_precondition`
with `failures` for `unsupported_form`, `model_invalid`, `creation_arguments_changed`,
`manager_binding_requires_rebind`, `document_id_owned_by_manager`, `route_scope_conflict` and delivery
failures (including `receipt_corrupt` for a damaged applied-packet receipt);
`ed_authoring_stale` with current `revision`/`preview_hash` or `build_hash` for stale
revisions/hashes, changed input hashes or concurrent modifications; `ed_authoring_ack_required`
for unconfirmed notices; `ed_authoring_path`, `ed_authoring_resource_limit`, `ed_authoring_io`
for workspace safety, bounds and I/O failures. An unsupported interface never creates a project.

### Format packages in the project

A manager project stores its own format packages in the model and snapshot; they survive restart,
`ed_close` is the only way to drop them, and `ed_create(mode="rebind")` keeps them. Edit them with
`ed_apply` like rules (preview → apply):

| Operation | Patch | Notes |
|---|---|---|
| `format_package` create | `metadata_name`, `namespace`, `imports`; `base_version`, `base_namespace` default to the single format binding | Or `source`: JSON/XDTO path (workspace-relative or absolute). The file is expanded into the operation; later file edits do not change the project. `origin="imported"`, `source_sha256` = file hash |
| `format_package` update | same fields | Renaming `metadata_name` is free. A new `namespace` rewrites the package's own QNames; refused with `format_in_use` while rules use the URI |
| `format_type` create | full type: `name` (local), `role`, `properties` (each `name` local, `type` QName, bounds, `nillable`, `form`, `inline_type`), `base`, `facets`, flags, `exported`, `key_property` | Object types are created with their properties |
| `format_type` update | any field except `properties` | Rename with consumers → `format_in_use` |
| `format_property` create/update | `name` (local), `type` (QName), `lower`, `upper`, `nillable`, `form`, `inline_type` | URI is always the package URI |
| delete / move | — | Delete with consumers → `format_in_use`; move keeps the owner |

Addresses: `Пакет/<metadata_name>`, `Пакет/<metadata_name>/Тип/<local>`,
`Пакет/<metadata_name>/Тип/<local>/Свойство/<local>`; target IDs are derived from the package ID and
are listed in preview `changes`. After every operation the package is checked against the bound schema
(`format_package_invalid` with the reason); without a bound schema in memory or on saved paths —
`format_schema_required`. Consumers (`references` of `format_in_use`): ПКО with the package URI in
`extensions`; ПКС, table parts and row ПКС with that URI — or without a URI on a ПКО of the package's
own type — and the property name; ПКО/ПОД/ПКПД whose format object is a package type; other package
types referring to the QName. Nothing cascades.

Preview and apply return `format_packages` (`address`, `namespace`, `package_hash`) and a
`validation` block with the `ed.format.*` contract (`errors`, `warnings`, first issues and skipped
rows; docs/checks.md). `package_hash` equals the package `model_sha256` in the kit manifest. The
same package from the project and from a file yields byte-identical `XDTOPackages/…` files and
UUIDs; `decision_hash` differs because the package is part of the model. `ed_validate` of a manager
document with `schema_id` reads the project packages over that schema (a package with the same URI
in the schema is replaced), so own types, keys and enumeration values are checked by `ed.schema.*`.
`ed_pair_validate` of two manager documents compares packages of one URI by `Package.bin`
(`ed.format.package_hash_mismatch`; `metadata_name` may differ).

### Format package file

`ed_authoring_build(scope="manager", project_id="positions", format_package="format-package.json")`
reads a package on every preview/write. Relative paths start at the server workspace; absolute paths
use the ordinary path map. Write also requires the current `build_hash` and notice acknowledgements.
`format_package` also accepts a nonempty list, e.g. `["first.json", "second-dump"]`; each item is
a JSON file or a single-package dump folder. Duplicate URI or `metadata_name` (case-insensitive)
refuses with `format_package_invalid` and both source paths. List order does not affect kit bytes.
Overlay scope refuses with `format_package_unsupported`; unreadable/invalid sources refuse with
`format_package_invalid` and a reason. File packages are added to the project's packages (see
"Format packages in the project"); the same URI or `metadata_name` in both refuses with
`format_package_conflict`.

The package model is read from a UTF-8 JSON file or a dump folder containing exactly one
`XDTOPackages/<Name>.xml` and `XDTOPackages/<Name>/Ext/Package.bin` pair. The base schema resolves imports
locally. The JSON fields mirror `FormatPackage`, excluding the internal `base_schema`:
`metadata_name`, `namespace`, `base_version`, `base_namespace`, `imports` (default `[]`), `types`.
QName fields are objects with `namespace` and `local`, never guessed from a local name.

```json
{
  "metadata_name": "fmt_Package",
  "namespace": "urn:example:ed-extension",
  "base_version": "1.20",
  "base_namespace": "http://v8.1c.ru/edi/edi_stnd/EnterpriseData/1.20",
  "imports": [],
  "types": [
    {
      "name": {"namespace": "urn:example:ed-extension", "local": "Справочник.Контрагенты"},
      "role": "object",
      "properties": [
        {
          "name": {"namespace": "urn:example:ed-extension", "local": "ВнешнийКод"},
          "type": {"namespace": "http://www.w3.org/2001/XMLSchema", "local": "string"},
          "lower": 0
        }
      ]
    }
  ]
}
```

Type roles: `object`, `key`, `reference`, `row`, `table`, `enumeration`, `value`. Optional type
fields: `base` (QName), `facets` (`kind`, `lexical`, optional `value_type`, `fixed`, `attribute`),
`open`, `abstract`, `ordered`, `sequenced`, `variety`, `members`, `exported`, `key_property`.
Exported objects require `key_property` pointing to an object key type. Property fields:
`name`, `type`, `lower` (default 1), `upper` (default 1, null means unlimited), `nillable`
(default false), `form` (`element`, `attribute`, `text`), optional `inline_type`,
`explicit_attributes`. Namespace and base version must match the selected binding exactly;
the metadata name must start with the extension prefix. Unknown fields, duplicate names,
unresolved QName/imports and incompatible shapes are rejected as `format_package_invalid`
(`ed.author.format_package_invalid` in the core renderer).

The manager kit renderer delivers one extension containing the manager, all XDTO packages,
borrowed `ОбменДаннымиПереопределяемый` and a single `ПриПолученииНастроек` hook for both maps.
Both hooks insert each URI exactly once. ChildObjects follow platform kind order.
The manifest records package/model/import hashes in `format_packages` for multiple packages
(`format_package` for one, preserving the existing bytes) and `format_extensions` (URI → base version).
Changing the package or imported bytes changes `decision_hash`. A property/group URI absent from
all supplied packages and the bound correspondent schema refuses with `format_uri_unknown`
(`ed.author.format_uri_unknown` in the core renderer). Without a package, delivery bytes
are unchanged.
`ed_validate(schema_id=...)` warns with `ed.schema.namespace_unknown` for a URI absent from the
opened schema, including its explicitly loaded extensions; a build file is not an implicit schema.

Install compatible kits on both sides before exchange, disable extension safe mode, and verify
that each node's negotiated format version equals the package binding version. If the peer lacks
the extension, stop the pair until package installation and URI declaration are verified.
The generated instruction describes installation, the version check and rollback; live exchange
and installation remain separate checks.

Build warnings require their IDs in `acknowledged_notices`; missing confirmation refuses write:

- `ed.format.receive_unconfirmed`: each namespaced property/table-part rule on receive/both.
  Until the peer has the package, an empty/missing property clears the receiver attribute;
  confirm installation on both sides. A send-only PKO can be used until installation is confirmed.
- `ed.format.single_property_type`: an object type has one simple property. BSP exchange accepts
  this shape; only loading the package into KD 3 fails. Add a second property or make the property
  object-typed. Reported for JSON and dump inputs.

URI collision scanning caches extension modules in service memory (LRU: 4096 modules, 16 MiB of
URI literals). Each entry records path, size, mtime, SHA-256 of text and URI-like string literals.
Unchanged files need only stat across preview/write; changed files alone are read and parsed again.
Entries are evicted at the limits; restarting the service clears the cache.

### Delivery into a user extension

`ed_authoring_build(scope="manager")` and `registration_retarget` accept
`delivery={"mode":"new_extension"}` (default) or
`delivery={"mode":"user_extension","extension":"Name"}`. For registration, the existing
`own_attributes` and `extension={name,prefix}` decisions remain required; the delivery name
selects the destination dump rather than the generated kit identity. The destination must be
listed in the host configuration's `extensions` and `writable_extensions` in projects.yaml.

Preview returns `delivery.files`: relative `path`, `action` (`create`, `change`, `unchanged`),
`size`, `sha256_before` (null for new files), `sha256_after`, and `changes` (added entries).
It writes nothing. Write requires the current preview hash and all ordinary acknowledgements.
The manifest, `instruction.md` and copies remain in `workspace/ed-authoring/<kit>`.
The manifest's `delivery` records the destination and file hashes before/after; original writer
decisions remain available. Rebuilds preserve prior entities and refuse changed own modules.
The extension's UTF-8 BOM and newline style come from its `Configuration.xml`.

The merger adds missing ChildObjects, PropertyState, plan content, Source types and node attributes;
it preserves existing entries and shared code. A foreign manager route for the same format version,
an occupied common module or an edited owned file causes `delivery_conflict`.
Other refusal codes: `delivery_unknown_extension`, `delivery_not_writable`,
`delivery_invalid_extension`, `delivery_compatibility`, `delivery_missing_object`, `delivery_stale`.
All files are staged before replacement; an exception rolls back replacements, including kit copies.
Installation and runtime verification follow the team's normal repository/storage workflow.

When the target is also an input layer of the manager or registration project, `delivery_inputs` records the
exact input fingerprint after writing. Only that recorded state is accepted without rebind;
later input changes retain the normal stale-input refusal. The receipt is published with the
same rollback transaction. It does not refresh the structure cache or prove runtime behavior.

### Migration draft from KD 2 rules (`ed_migration_draft`)

`ed_migration_draft` reads one or two open KD 2 rules projects (`rules_open`) and returns an inventory of every
rule of the files, manual tasks and ready `ed_apply` packets for an existing manager project. It writes nothing:
the agent previews and applies the packets. `rules[].role` is the host's side: `send` for the file whose source is
the host configuration, `receive` for the file whose target is the host. Export handlers run in the source base of
a KD 2 file, load handlers (including `ПоследовательностьПолейПоиска`) in its target base; a handler of the other
side is `excluded/opposite_role`. A side name of the file that differs from the host configuration adds the
`side_mismatch` notice; `reference_document_id="auto"` without a typical manager for the route adds
`reference_manager_unavailable`.

Sections (`section`): `summary` (default) — counts by `states` and `kinds`, `packet_count`, `operation_count`,
`operation_kinds`, `accepted_single`, applied `decisions`, `notices`, `input_hash`, `decision_hash`, `revision`,
`draft: true`, `runtime_verified: false`; `coverage` — every entity; `decisions` — entities in `needs_decision` or
`blocked`; `manual` — manual tasks; `operations` — packets. List sections are pages (`items`, `total`, `offset`,
`limit`, `has_more`, `next_offset`).

Entity: `origin` (`<role>:<kind> «<code>»` with the parent path; same-name siblings get `/ #N`), `kind` (`pko`,
`pks`, `pks_group`, `pkz`, `pvd`, `pod_receive`, `parameter`, `handler`, `algorithm`, `policy`, containers),
`role`, `state`, `reason`, `message`, `parent`, `blocked_by`, `candidates`. States:

| State | Reasons | Meaning |
|---|---|---|
| `ready` | `resolved` | Its operations are in the packets; only `ready` entities have operations |
| `needs_decision` | `single_candidate`, `several_candidates`, `no_candidate`, `name_conflict`, `invalid_name`, `decision_invalid` | Pass a decision or `accept_single=true` |
| `manual` | `handler`, `unsupported` | A manual task: code, a flag or a policy the draft does not transfer |
| `excluded` | `disabled`, `excluded_by_agent`, `host_object_missing`, `already_in_manager`, `opposite_role`, `not_applicable`, `parent_excluded`, `unreachable`, `container`, `identification`, `duplicate_code` | No operation; `already_in_manager` matches by content (direction, configuration object, format type) under any name |
| `blocked` | `dependency` | Waits for the entity in `blocked_by` |

Decisions: `{origin, format_type | format_property | format_value | name | exclude, reason?}`. A candidate with
`auto=false` enters a packet only through a decision or `accept_single=true` (listed in `accepted_single`). A
decision of the wrong kind or for an unknown origin is `decision_invalid`; `format_type` on an `unreachable` ПКО
transfers it (the agent states that code calls it). `name` is accepted only for `invalid_name` or `name_conflict`.
A ПОД name is unique in the module for both directions: the generator writes the procedure
`ДобавитьПОД_<name>` without a direction.

Manual task: `origin`, `event`, `proposed_location` (where to put the code in the manager), `body_sha256`,
`line_count`, `reason`, `message`; read the body with `handlers_read`. Flags and attributes the draft does not
understand become `policy` entities and manual tasks; they do not stop the rule skeleton.

Flags have sides too, by where they act: export flags (`ИмяПараметраДляПередачи`, `ПолучитьИзВходящихДанных`,
ПВД attributes) in the source base, load flags (`НеЗамещать`, `ПоискПоДатеНаРавенство`, `НеСоздаватьЕслиНеНайден`)
in the target base. A flag of the other side is a `policy` with `excluded/opposite_role` and does not make its ПКС
manual.

Reachability: a ПКО is reachable from a ПВД, a ПКС reference, or a string literal with its code in an export
handler of a reachable rule (or a global export handler, or an algorithm such a handler calls). Literals in load
handlers or in handlers of unreachable rules do not count. A ПКО reachable only through code says so in `message`.
Duplicate ПКО codes: the last copy in the file is active, as in the KD 2 executor; earlier copies are
`excluded/duplicate_code`. A reference attribute without a conversion rule takes the last ПКО of its type.

Receive search: the search set is the header ПКС with `Поиск` or `Обязательное`; table part columns are never
search fields. A `Ссылка` search ПКС is part of UUID identification (`excluded/identification`) only when the ПКО has
`СинхронизироватьПоИдентификатору`; without it the KD 2 executor searches it by query, so the ПКС is a manual task and
blocks its ПКО. A receive ПКО whose search field is not
transferred is `blocked` by that ПКС, except in the `ПоУникальномуИдентификатору` mode, which uses no fields. Receive
ПОД is the derived entity `receive:ПОД «<format type>»`: one receive ПКО for the type gives a `ready` ПОД, several give
a `manual` ПОД (choosing the ПКО by data is `ПриОбработке` code) and all those ПКО stay `ready`. An existing receive
ПОД counts as `already_in_manager` only when its `used_pko` contains the ПКО; otherwise adding the ПКО to it is a
manual task — the executor picks the ПОД by format type, and a ПКО outside it is silently not loaded.

Repeat the call after each apply: entities already in the project become `already_in_manager` and the next packets
continue from the new revision. Stop when there are no packets; then do the manual tasks, `ed_validate`, and move
registration rules with `registration_retarget`. Hashes are deterministic for the same inputs and decisions.

## KD 2 review: object traces and handler code

All four tools inspect the current rules snapshot, including unsaved edits. They write no files.
`offset` starts at zero; `limit` is positive and capped at 200. Pages contain `items`, `total`,
`offset`, `limit`, `has_more`. An exported `line` starts at one and matches `handlers_export`;
`handler_line` starts at one within the body. Re-export after edits before using an old wrapper.
The same numbering is computed without export, and covers algorithms and conversion events.
Registration projects support handler search, reading, query inspection and export too.

### `rules_trace`: static object path

Arguments: `project_id`, `object` (source full name such as `Документ.Пример`, KD reference type,
or ПКО/ПВД code), optional `direction="export"`, `depth=2`, `offset=0`, `limit=50`.
`direction="import"` selects by target type within the same file; it does not reverse rules.
`depth` ranges from 0 to 10 and bounds cascades. `depth_limited` reports omitted outgoing links.

The response pages `registration`, `branches`, `pko`, `calls`, `cascades`, `events` using the
same `offset` and `limit` for every section. Sections do not have independent cursors.
Register record types and metadata names, and constant aliases, share one object key;
rule codes are case-insensitive. Unknown objects return `found=false`, `status="not_found"`.
`static=true` means conditional execution and live node settings are unknown.
Branches retain document order. `first_for_type=true` identifies the first enabled branch,
conditional on plan membership (`plan_membership="unknown"` without structures).
This follows БСП:6768, БСП:17931, БСП:18361–18367. Branch `checks` reuse existing validation
findings, including `handlers.pvd_arbitrary` and `handlers.pvd_selection` (БСП:18173,
БСП:18210–18236); this tool adds no validation identifiers.

Registration uses open snapshots from the same kit directory, then adjacent
`RegistrationRules.xml` / `ПравилаРегистрации.xml`, or the sibling registration template.
Unreadable adjacent rules are reported in `read_errors`. Registration rules whose `Конфигурация`
differs from the exchange rules source are skipped and listed in `skipped`: registration runs in the
source configuration, so a correspondent copy next to its own base's `RegistrationRules.xml` gets no
foreign PRO. A file without `Конфигурация` is kept. `available=false` means unavailable,
not that registration is disabled. PRO filters, `disabled`, `Валидное` and the node mode
attribute are shown; `node_mode_value="unknown"` requires live node inspection
(РЕГ:282–293, РЕГ:309–311; notation in checks.md).

Calls contain `target`, `address`, `kind`, `whole`, `callers` and `chain`. The chain is a flat DAG
of call sites with `id`, `role` and `next`; shared algorithm paths are merged, with one edge
per algorithm and target. It retains wrapper file, handler and line at every hop.
The trace keeps algorithm paths rooted in the handlers of its current objects and branches;
other callers of a shared algorithm are omitted. An incoming algorithm call with no such root
retains its source call site without unrelated caller paths.
Literal conditional targets are candidates;
dynamic target names remain unknown. Comments, ordinary string messages and disabled properties
are excluded. A `field` edge has no BSL line; `branch_properties` labels implicit default selection
(БСП:6977–6997). The default is the last ПКО of that source type in file order, including ПКО
with `Отключить`: loading overwrites the type manager without reading this attribute
(БСП:5845, БСП:6947). ПКО/ПВД group disable flags are not inherited
(БСП:6768, БСП:6868–6882). Cycles are guarded. Standalone algorithm calls are possible sites, not proof
that an algorithm runs for the selected object.
`type_lookup` labels an enabled property without a conversion code: its source `Тип` attribute
selects the last ПКО of that source type (БСП:12908, БСП:12985–12991, БСП:13131–13158).
These edges appear in both calls and property cascades, including reference-only evidence.
`pko_assignment` marks literal targets of an `ИмяПКО` assignment, including ternary alternatives;
`dynamic_call` has an empty target
and the unevaluated `target_expression` at its call site. Neither claims a resolved runtime target.

`pko.unreachable`, `pko.reference_only`, `pko.checks` and `cascades.validation_mode` use the same
call graph as validation. The actual existing identifier is `structure.pko_unreachable`.
`validation_evidence` contains graph call sites and complete property addresses;
an unrelated mention of a rule code does not establish reachability or whole-object export.
Reference cascades show target search fields and `НеВыгружатьОбъектыСвойствПоСсылкам` as stored.
`validation_mode="reference"` corresponds to reference-only property export by default
(БСП:12784, БСП:12822); `whole` reflects the existing explicit whole-object heuristic
(БСП:12924–12949). An explicit `ВыгрузитьПоПравилу` call defaults to `whole=true` even inside
a property handler; literal `ТолькоПолучитьУзелСсылки=Истина` selects reference mode (БСП:321–330).
Live registration may promote a reference to a full object
(БСП:3393–3437), hence `registration_override="unknown"`.

Example, abbreviated synthetic response to `rules_trace(project_id="demo", object="Документ.Пример")`:

```json
{"static":true,"branches":{"items":[{"address":"ПВД «Первая»","order":1,"first_for_type":true,"plan_membership":"unknown"}],"has_more":false},"calls":{"items":[{"target":"Вызванный","kind":"call","chain":[{"address":"ПВД «Первая»","handler":"ПередОбработкойПравила","handler_line":2},{"address":"алгоритм «Первый»","handler":"Текст","handler_line":2}]}]}}
```

### `handlers_queries`: conservative query inspection

Supply exactly one of `address` or `file` (wrapper basename, never an arbitrary file read).
`handler` optionally selects an event at that address; absent means all its handlers.
`offset` / `limit` page batches and diagnostics. Unknown handlers, ambiguous argument combinations,
invalid regex and invalid pages are ordinary tool errors (`rejected`), not parser exceptions.

A batch has `variable`, assignment `line`, `expression`, `complete`, `queries`, `parameters`,
`executions`, `results`. Queries have zero-based `index`, `text`, `temporary_tables`,
`dependencies` (`name`, producer `query_index`). Semicolons inside literals, comments or nested
parentheses do not split a batch. BSL doubled quotes and `|` continuations are decoded.
`УстановитьПараметр` yields `name`, unevaluated `expression` and wrapper `line`.
`Выполнить()` / `Execute()` map to the last query; batch methods map to all indices, including
`ВыполнитьПакетСПромежуточнымиДанными` / `ExecuteBatchWithIntermediateData`.
`Запросы.<Name>` reads the named query from the rules model and adds `query_name`.
Changing its text preserves that name, with the same completeness rules as a local query.
Alternative text assignments across branches share subsequent parameters and executions;
they are marked `complete=false`, `reason="branching_text"`, with undefined result indices.
This applies only to multiple distinct text variants. A single literal text defined inside
an `If` remains complete. `If`/`Else` and `Try`/`Except` merge result-variable bindings too:
a result access after the join belongs to every possible preceding execution.
Region directives are statement boundaries and preserve source line numbering.
An arbitrary `.Текст` assignment is a query only for a constructed/executed query receiver
or text beginning with `ВЫБРАТЬ` / `SELECT`.
`Результат[n]` uses the latest result assignment on each branch; reassignment breaks that branch's link.
This is syntax inspection, not BSL control-flow or alias analysis.

Dynamic expressions have `complete=false` and `reason`: `concatenation`, `СтрЗаменить`,
`СтрШаблон`, `dynamic_expression`, or `unterminated_literal`. Dynamic builders retain their
`expression` and an empty `queries` list; builder arguments are not query parts.
Missing text is never reconstructed. Query/result indices are `"undefined"` for incomplete text,
computed indices, string indices or out-of-range indices. Malformed calls produce diagnostics.

Example, abbreviated output for a static two-query batch:

```json
{"items":[{"variable":"Запрос","complete":true,"queries":[{"index":0,"temporary_tables":["ВТОбъекты"],"dependencies":[]},{"index":1,"temporary_tables":[],"dependencies":[{"name":"ВТОбъекты","query_index":0}]}],"parameters":[{"name":"Начало","expression":"НачалоДня(ДатаНачала)","line":18}],"executions":[{"method":"ВыполнитьПакет","query_indices":[0,1]}],"results":[{"query_index":1},{"query_index":"undefined"}]}],"total":1,"offset":0,"limit":50,"has_more":false}
```

### `handlers_search` and `handlers_read`

`handlers_search(project_id, query, kind="substring", rule=null, handler=null, offset=0, limit=50)`
is case-insensitive line search. `kind="regex"` enables Python regular expressions with
case-insensitive matching. Search expressions are limited to 256 characters; there is no hard
regex execution timeout. `rule` is an
exact address and includes child property handlers. All rules, including disabled handlers and
comments, are searchable: a hit is text evidence, not a call-graph edge.

```json
{"items":[{"address":"ПВД «Первая»","handler":"ПередОбработкойПравила","file":"ПВД_Первая_ПередОбработкойПравила.bsl","line":9,"handler_line":2,"text":"Выполнить(Алгоритмы.Первый);"}],"total":1,"offset":0,"limit":50,"has_more":false}
```

`handlers_read(project_id, address, handler, offset=0, limit=50)` returns the full selected body
in numbered pages, without the wrapper declarations or common helper procedures. `params` lists
the wrapper parameters: the template area for an event, the `Параметры` field split by commas for
an algorithm, empty for a registration rule (ПРО):

```json
{"address":"ПВД «Первая»","handler":"ПередОбработкойПравила","file":"ПВД_Первая_ПередОбработкойПравила.bsl","params":["Отказ","ИмяПКО","Правило","ИсходящиеДанные","ВыборкаДанных"],"items":[{"line":8,"handler_line":1,"text":"// ВыгрузитьПоПравилу(Объект,,,, \"Скрытый\");"}],"total":2,"offset":0,"limit":1,"has_more":true}
```

### `handlers_context`

`handlers_context(kind=null, handler=null)` needs no open project. It answers what a KD 2 handler
sees:

- no arguments — all 39 events in one answer, `{items, total}`; an item is `{kind, handler, area,
  params}`, `params` is the count;
- `kind` only — the events of that kind (`exchange_rules`, `pko`, `pks`, `pks_group`, `pvd`, `pod`,
  `parameter`);
- `kind` and `handler` (the event tag, as in `handlers_read`) — one event. Without `kind`,
  `handler` may be the template area name (`ПКО_ПослеЗагрузкиОбъекта`, the last part of a
  `handlers_export` procedure name) or a tag that no other kind has and no other area ends with
  (`ПослеЗагрузкиОбъекта` is rejected: conversion event and `ПКО_ПослеЗагрузкиОбъекта`). Case is
  ignored.

One event returns the parameters in the order of the KD template `ПараметрыОбработчиков`
(`template_lines` — its lines), `globals` — module variables every handler sees, with sources
(`БСП:N` — lines of the BSP rules reader `КонвертацияОбъектовИнформационныхБаз`; `макет КД` — the
KD debug module template), and `notes` — where the BSP executor in normal mode differs from the
template. `ОбщиеПроцедурыФункции` exists only in the KD debug module; the BSP reader has no such
variable. Algorithms and registration rules are not covered: an algorithm runs in the caller's
context, and ПРО handlers are executed by another reader. Unknown `kind` or `handler` — code
`rejected` with allowed values.

```json
{"kind":"pvd","handler":"ПередОбработкойПравила","area":"ПВД_ПередОбработкойПравила","template_lines":"50–51","params":["Отказ","ИмяПКО","Правило","ИсходящиеДанные","ВыборкаДанных"],"globals":[{"name":"Параметры","description":"структура параметров правил по имени (раздел «Параметры»)","source":"БСП:14668, БСП:6629; макет КД ОбщиеПроцедурыФункции:23"}],"notes":["В обмене через план (ВыполнитьВыгрузкуЗарегистрированныхДанных, БСП:18170) переменной «Правило» нет: …"]}
```

## Reference: BSP sections and search

Both tools need no open project and read the server skill files (`KD2_REFERENCE_DIR`, in the image
`/app/.claude/skills`); the text lives only there. A missing folder is code `reference_unavailable`.

`reference_get(section=null, key=null, offset=0, limit=60)` without `section` lists the sections:
`protocol` — exchange protocol error code → which rule is at fault
(`kd2-exchange-pitfalls/references/protocol.md`), `symptoms` — a complaint in words → what to check
first (`…/symptoms.md`), `phases` — where each handler is called and what `Отказ` does, and how an
exception stops the exchange (`kd2-rules-build/references/handlers.md`, two `##` sections),
`handler_params` — what the handler variables mean (same file; the exact parameter set of an event
is `handlers_context`, named in `see`). A section returns its lines in pages; `parts` are runs of
consecutive file lines with the first line number. References `стр. N` are lines of the BSP rules
reader `КонвертацияОбъектовИнформационныхБаз` (BSP 3.1.12), other modules are named in the file
header. Unknown section — code `rejected` with allowed values.

```json
{"section":"protocol","title":"Протокол обмена БСП: где лежит и как от строки дойти до правила","file":"kd2-exchange-pitfalls/references/protocol.md","parts":[{"line":1,"text":"# Протокол обмена БСП: …"}],"total":78,"offset":0,"limit":3,"has_more":true}
```

`key` returns the table rows of the section that match it, grouped under the table header, in
pages (`offset`, `limit`, `total`). The first cell is compared (in `phases` also the second, the
rule kind: `ПКО` lists ПКО events). In `protocol` a key with one number matches error codes
exactly, including lists and ranges (`33` and `код 33` find `31–34`, `17` finds `16, 17` but not
`174`). Other keys are words, ignoring case, backticks, quotes, `ё`/`е` and their order: first rows
where every word is a whole word of the cell (`ПослеЗагрузки` does not find `ПослеЗагрузкиОбъекта`),
otherwise rows where every word stem starts a word of the cell (`задвоение` finds «Задвоились»). No
row — empty `tables` and a `hint`:

```json
{"section":"protocol","key":"33","tables":[{"header":"| Код | Что случилось | Где пишется | Что смотреть |","rows":[{"line":53,"text":"| 31–34 | обработчики ПВД | стр. 1456, 1585, … |"}]}],"total":1,"offset":0,"limit":60,"has_more":false}
```

Rule kind sections `pko`, `pks`, `pvd`, `pro`, `search` are the whole files of the same name in
`kd2-rules-build/references/`. Their `key` selects `##`/`###` headings instead of table rows: every
key word is a whole word of the heading or, if its stem has at least three letters, starts one (both kinds
of match are returned together — `флаг` finds «Как флаг…» and «Флаги»). Each heading comes with its text up
to the next heading of the same or higher level (`#` included); a matching nested `###` is named in
`headings` but its lines come once, inside its `##`; lines are paged as above. Headings inside code blocks
(``` or ~~~) are ignored. No heading — empty `parts` and `headings`, `outline` with the file's headings
(`###` indented) and a `hint`:

```json
{"section":"pko","key":"флаги","headings":["Флаги"],"parts":[{"line":37,"text":"## Флаги\n\n**`СинхронизироватьПоИдентификатору`** …"}],"total":100,"offset":0,"limit":3,"has_more":true}
```

`reference_search(query, skill=null, offset=0, limit=10)` searches `SKILL.md` and `references/` of
the server skills (`kd-*`, `kd2-*`, `kd3-*`; `skill` keeps files whose skill folder starts with it —
`kd2` for KD 2, `kd3` for the universal format, where KD 3 references otherwise outrank KD 2 on
common words; `docs/checks.md`, `tools.md`, `glossary.md` and
`docs/rules/mcp-1c.md` through their copies in `kd2-rules-build/references/`; JSON response
examples are not indexed). A block is a paragraph, list item, table row or heading, searched with
its nearest heading. The query is words, not index syntax: quotes, `*` and brackets are dropped,
`AND`/`OR`/`NOT`/`NEAR` are plain words; a query without words is `rejected`. An identifier with
`.`, `_`, `:` or `-` is one phrase (`search.continue_without_fields`, `БСП:15040`,
`kd2-rules-build`); a 1C identifier with an inner capital (`ПослеЗагрузки`) and numbers are exact.
A Russian word longer than four letters loses a common ending and is searched by stem prefix
(`задвоение` → `задво*` finds «Задвоились»); other words of three letters or more are prefixes;
`ё` equals `е`, Latin look-alike letters in a Cyrillic word are read as Cyrillic. Service words
(`не`, `для`, `при`, …) are not searched — `ignored_terms`. Stem alternations (`найти` / `нашёл`,
`узел` / `узлы`) and synonyms (`дубль` / `задвоение`) are not found. Order: number of matched words
(`matched` in each item), then bm25, then file and line; `complete` — how many blocks have every
word. `missing_terms` — words found nowhere; `terms` — the index expressions used. `limit` is capped
at 50; the index is built in memory on first use (about 3 300 blocks, under 0.1 s) and rebuilt when
a skill file changes size or modification time.

```json
{"query":"задвоение контрагента","terms":["\"задво\"*","\"контрагент\"*"],"complete":1,"items":[{"file":"kd2-exchange-pitfalls/references/symptoms.md","heading":"Поиск и загрузка","line":29,"matched":2,"snippet":"| «[Задвоились] [контрагенты]» | На каком шаге поиска объект не нашёлся … …"}],"total":21,"offset":0,"limit":10,"has_more":true}
```
