# Spec: Business profiles

A profile says what an MCP client may write for one kind of document file: the
vocabularies, the entity types with their attributes, the relation types and the
checks, and for code which files of an archive are read. `profiles/tender.yaml` (French public tenders, version 5: 17 entity types, 19
relation types, 11 checks, 13 method rules) and `profiles/architecture.yaml` (IT
architecture files, version 4: 11 entity types, 30 relation types, 11 checks, 17
method rules) are loaded. Version 2 of `architecture` adds the links between
entities: issues and decisions to what they concern (`CONCERNS_*`), people to
decisions and documents (`CARRIED_BY`, `AUTHORED_BY`, `APPROVED_BY`, `ATTENDED`), and
`SAME_*_AS` between the entities of two documents describing the same server,
component, environment, flow or service level. Version 4 adds the vocabulary
`decision_action` (decommission, add, upgrade, resize, replace, move, other) and the
attribute `decision.action`, and three method rules so that the checks can compare:
a server's `environment` is the environment kind (`PROD` is `production`, `Recette` is
`test`), its wording in `raw_text`, with `IN_ENVIRONMENT` to the environment of its own
document; a zone's `allowed_targets` lists zone names as the flow matrix writes them;
each decision gets its `action` and its effective date as `due_date`. In the three profiles every entity
type names its icon (see Icons). `profiles/code_python.yaml` (Python
code bases uploaded as `.zip` archives, version 2: 10 entity types, 25 relation types,
2 checks, 12 method rules) is loaded too; see Profile code_python. Keys are English; French domain terms appear only as
vocabulary values (ADR 0001).

Each project uses one profile, chosen when it is created (projects.md, Profile of a
project).

## Storage and loading
- Profiles are the `*.yaml` files of the folder `PROFILES_DIR` (see configuration.md);
  other files are ignored. The Docker image holds `profiles/` in `/app/profiles`;
  docker compose mounts the host's `profiles/` there instead (configuration.md), so
  adding or editing a profile needs a restart of `core`, not a rebuild.
- Every profile is loaded once, when `core` starts. `core` refuses to start when:
  - `PROFILES_DIR` is not a folder;
  - a file cannot be read or is not valid YAML;
  - a profile breaks one of the rules below;
  - two files define the same profile name.
  The error names the file and, one per line, each faulty key as a dotted path
  (`entity_types.lot.attributes.number.type: unknown attribute type 'strin', ...`).
- A profile is named by its `profile` key.

## Versions
`version` grows with each change of a profile. A new version only adds to the
previous one (entity types, attributes, vocabulary values, relation types, sources of
a relation, checks, method rules); nothing is removed or renamed. So a project bound
to an older version of a profile accepts writes with the loaded one, and its first
such write binds it to the loaded version. A project bound to a version higher than
the loaded one refuses writes (facts.md, Profile of a project). The `icon` of an entity
type only changes how the Graph page draws it: a new version may add, change or drop
one.

Tests keep a copy of the previous version of each profile
(`tests/support/profiles/<profile>-v<version>.yaml`) and check that the loaded version
only adds to it.

## File format
| Key              | Content                                                          |
|------------------|------------------------------------------------------------------|
| `profile`        | Profile name (required)                                          |
| `version`        | Integer (required)                                               |
| `description`    | Text (required)                                                  |
| `method`         | List of extraction rules, non-empty strings (optional)           |
| `vocabularies`   | Name -> list of allowed values (at least one)                    |
| `entity_types`   | Name -> `description` (optional), `icon` (optional, see Icons) and `attributes` (required) |
| `relation_types` | Name -> `source` (one entity type or a list) and `target` (one)  |
| `checks`         | List of `id`, `severity` (`info`, `warning`, `error`), `description` |
| `code_sources`   | Which files of a code archive are read, in which language (optional, see Code sources) |

An attribute is `{type, required (default false), vocab, many (default false)}`.
`many: true` means an entity may have several values for the attribute, one fact
each, from any fragment; otherwise it has one value, which several fragments may each
state (one fact per fragment, see facts.md, Checks). `many` is `true` or `false`, nothing else (a string
such as `"yes"` is refused). Unknown keys are refused at every level.

`checks` are run by `checks_run` when `core` implements them for that profile
(checks.md, Checks of a profile); a check without implementation is logged at startup
and skipped. A check's `severity` is the
severity of its alerts, unless its rule says otherwise (checks.md).

`method` holds the rules the client follows to turn the documents' wording into values
(time zone, number format, when to create an entity...). The server serves them with
the profile (`profile_read`, see mcp.md) and does not enforce them; the validator
enforces what it can.

Rules checked at load:
- every `method` rule is a string that is not empty or blank;
- `type` is one of the attribute types below;
- an `enum` attribute has a `vocab` naming an existing vocabulary; no other type takes
  a `vocab`;
- a profile using `money` defines the vocabulary `tax_basis`; one using `duration`
  defines `duration_unit`;
- a relation's sources and target are declared entity types;
- an entity type's `icon` names an icon of the catalogue (see Icons), otherwise
  `entity_types.<type>.icon: unknown icon '<name>'`;
- check ids are unique.

## Icons
An entity type may name the icon the Graph page draws its entities with (ui.md, Graph
page, View):

```yaml
entity_types:
  rule:
    icon: gavel
```

- The name is one of a fixed catalogue of Material Symbols icons (Outlined style,
  Apache 2.0) held in core (`factweave/infrastructure/icons.py`, ADR 0014). Adding an
  icon to the catalogue is a code change.
- The catalogue holds: `api`, `apps`, `article`, `assignment`, `balance`, `campaign`,
  `category`, `checklist`, `cloud`, `code_blocks`, `contact_mail`, `data_object`,
  `deployed_code`, `description`, `dns`, `event`, `extension`, `fact_check`,
  `file_present`, `flag`, `folder`, `folder_open`, `function`, `gavel`, `groups`,
  `inventory_2`, `label`, `lan`, `layers`, `link`, `menu_book`, `money_off`, `notes`,
  `package_2`, `person`, `report`, `send`, `speed`, `star`, `swap_horiz`, `table`,
  `task_alt`, `token`, `warning`, `widgets`.
- An entity type with no `icon` is drawn with `category`.

## Code sources
`code_sources` says which files of a code archive (documents.md, Code archives) are
read, and in which language. A project whose profile has none takes no code upload.

```yaml
code_sources:
  include:
    - {pattern: "**/*.py", language: python}
    - {pattern: "**/pyproject.toml", language: toml}
  exclude:
    - "**/__pycache__/**"
```

- `include`: a non-empty list of `pattern` and `language`; `exclude`: a list of
  patterns (optional, default empty).
- Patterns match a path inside the archive, after its common top folder is dropped,
  `/` separated and case-sensitive:
  - `*` matches any characters inside one path segment, `?` one character other than
    `/`;
  - `**/` matches any number of whole segments, none included (`**/*.py` selects
    `a.py` and `x/y/a.py`);
  - a trailing `/**` matches everything under that folder, never the folder name
    alone (`**/build/**` selects `build/a.py` and `x/build/y/a.py`);
  - any other `**` matches any characters, `/` included.
- A file is read when it matches no `exclude` pattern and at least one `include`
  pattern; the first matching `include` gives its language.
- Checked at load: every pattern and language is a non-empty, non-blank string, and
  there are at most 100 patterns in all (`include` and `exclude`). Languages are
  checked by `code-ingest` when an archive is imported (`python`, `sql`, `toml`,
  `text` today), so `core` starts while `code-ingest` is down.

## Profile code_python
Maps a Python code base: its processing (functions, HTTP endpoints), the data each
one reads or writes (models, SQL tables), the services and packages it uses.
- `code_sources`: reads `**/*.py` (python), `**/*.sql` (sql), `**/pyproject.toml`
  (toml) and `**/requirements*.txt` (text); excludes hidden folders, `__pycache__`,
  `venv`, `env`, `node_modules`, `site-packages`, `build` and `dist`.
- Entity types: `codebase`, `dependency`, `module`, `class`, `function`, `endpoint`,
  `data_entity`, `table`, `external_service`, `issue`.
- Relation types: `DEPENDS_ON`, `IMPORTS_DEPENDENCY`, `IMPORTS`, `DEFINED_IN`,
  `METHOD_OF`, `INHERITS`, `HANDLED_BY` (endpoint to function), `CALLS`, `READS`,
  `CREATES`, `UPDATES`, `DELETES`, `ACCEPTS`, `RETURNS`, `MAPS_TO` (data entity to
  table), `READS_TABLE`, `WRITES_TABLE`, `REFERENCES`, `SELECTS_FROM`,
  `USES_SERVICE`, and `CONCERNS_FUNCTION`, `CONCERNS_ENDPOINT`,
  `CONCERNS_DATA_ENTITY`, `CONCERNS_TABLE`, `CONCERNS_MODULE` from an issue.
- Checks: `endpoint_without_handler` and `duplicate_route` (checks.md).
- Its method rules tell the client to map first and detail later, to use the outline
  and search to find routes, models, SQL and clients, to treat the `calls` header line
  of a fragment as a hint only, never to guess and never to copy a secret into a
  fact.

## Attribute types
| Type              | A valid value                                                  |
|-------------------|----------------------------------------------------------------|
| `string`, `text`  | A non-empty string                                             |
| `int`             | An integer (not a boolean)                                     |
| `bool`            | `true` or `false`                                              |
| `date`            | A string `YYYY-MM-DD` naming a real date                       |
| `datetime`        | An ISO 8601 string with a UTC offset (`+01:00` or `Z`)         |
| `money`           | A number, 0 or more, with a unit from the vocabulary `tax_basis` (in tender: HT, TTC, NET_OF_VAT, NOT_STATED) |
| `percent`         | A number from 0 to 100                                         |
| `duration`        | A number, 0 or more, with a unit from the vocabulary `duration_unit` |
| `enum`            | A value of its vocabulary, case-sensitive                      |
| `list_of_strings` | A list of strings; written `list[string]` in the YAML file     |
| `url`             | A string starting with `http://` or `https://`                 |
| `email`           | A string `name@domain.tld`                                     |

## Validating a fact
A proposed fact names an entity type, an attribute, a value and an optional unit.
Validation returns every error found, each with the faulty `field`, a `message` and,
when the accepted values form a closed list, the `allowed` values:

| Field         | Error                                                          |
|---------------|----------------------------------------------------------------|
| `entity_type` | Unknown entity type; allowed: the profile's entity types. Nothing else is checked. |
| `attribute`   | Attribute not declared for that type; allowed: its attributes. Nothing else is checked. |
| `value`       | Missing value, or a value not valid for the type (table above); for an enum, allowed: its vocabulary |
| `unit`        | `money` or `duration` without a unit of its vocabulary (allowed: that vocabulary); a unit given for another type |

## Validating a relation
A relation names a relation type, a source entity type and a target entity type.
Errors: `relation_type` unknown (allowed: the profile's relation types) and nothing
else checked; `source_type` not among the relation's sources; `target_type` not its
target.

`facts_propose` applies both validations to every line it receives (see facts.md).

## Profile view
The UI shows each loaded profile, read only (ui.md, Profile page): its method, entity
types with their attributes, relation types, checks, each check marked
`implemented` or `not implemented` for that profile, and its code sources when it has
some.
