# Spec: Business profiles

A profile says what an MCP client may write for one kind of document file: the
vocabularies, the entity types with their attributes, the relation types and the
checks. `profiles/tender.yaml` (French public tenders, version 4: 17 entity types, 19
relation types, 11 checks, 13 method rules) and `profiles/architecture.yaml` (IT
architecture files, version 2: 11 entity types, 30 relation types, 11 checks, 14
method rules) are loaded. Version 2 of `architecture` adds the links between
entities: issues and decisions to what they concern (`CONCERNS_*`), people to
decisions and documents (`CARRIED_BY`, `AUTHORED_BY`, `APPROVED_BY`, `ATTENDED`), and
`SAME_*_AS` between the entities of two documents describing the same server,
component, environment, flow or service level. Keys are English; French domain terms appear only as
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
the loaded one refuses writes (facts.md, Profile of a project).

A test keeps a copy of the previous version of a profile (for `architecture`,
`tests/support/profiles/architecture-v1.yaml`) and checks that the loaded version
only adds to it.

## File format
| Key              | Content                                                          |
|------------------|------------------------------------------------------------------|
| `profile`        | Profile name (required)                                          |
| `version`        | Integer (required)                                               |
| `description`    | Text (required)                                                  |
| `method`         | List of extraction rules, non-empty strings (optional)           |
| `vocabularies`   | Name -> list of allowed values (at least one)                    |
| `entity_types`   | Name -> `description` (optional) and `attributes` (required)     |
| `relation_types` | Name -> `source` (one entity type or a list) and `target` (one)  |
| `checks`         | List of `id`, `severity` (`info`, `warning`, `error`), `description` |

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
- check ids are unique.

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
types with their attributes, relation types and checks, each check marked
`implemented` or `not implemented` for that profile.
