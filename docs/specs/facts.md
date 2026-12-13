# Spec: Facts

What an MCP client extracts from the documents is stored as proposed facts. Each one
cites a fragment and fits the profile of the project. `core` never extracts anything
itself (ADR 0001): facts come in through `facts_propose` (see mcp.md).

## Model
| Item         | Content                                                                    |
|--------------|----------------------------------------------------------------------------|
| **entity**   | A thing of the file (the consultation, a criterion, a penalty, an issue...): an entity type of the profile and a label |
| **fact**     | One attribute value of one entity. It cites one fragment and keeps the wording found there (`raw_text`) |
| **relation** | Links a source entity to a target entity with a relation type of the profile. It cites the fragment that states it |
| **run**      | What one `facts_propose` call wrote: when, by which client, with the client's note |

Entities, facts and relations have a status: `proposed`, `validated` or `rejected`.
Everything is written `proposed`. A status is never changed over MCP (ADR 0001).

## Profile of a project
- A project is bound to one profile by its first write: the profile's name and
  version at that moment are stored.
- Later writes must name a profile with the same name; the version is not compared,
  and the stored version stays. Any other profile is refused with
  `Project <name> uses profile <profile>`, and nothing is written.

## Proposal
A proposal holds three lists, 1 to 500 lines in all (otherwise
`proposal: must hold 1 to 500 lines (entities, facts and relations), got <n>`):
- **entities**: `key`, `type`, `label`. The key is chosen by the client and is local
  to the call (e.g. `crit:C1`).
- **facts**: `entity`, `attribute`, `value`, `unit` (optional), `fragment_id`,
  `raw_text` (optional). `entity` is a key of `entities` (a string) or the id of an
  entity already stored in the project (an integer).
- **relations**: `type`, `source`, `target`, `fragment_id`. `source` and `target` name
  entities in the same way as `entity`.

### Checks
The whole proposal is checked before anything is written. Each line is checked in this
order:
1. **Entities**: the type exists in the profile (allowed: its entity types), the label
   and the key are not blank, and no key is declared twice.
2. **Facts**:
   1. the profile rules (profiles.md, Validating a fact), on the type of the entity;
   2. the entity is a declared key or an existing entity id;
   3. the `fragment_id` exists in the project;
   4. an attribute that is not `many` appears at most once per entity in the call.
3. **Relations**:
   1. the profile rules (profiles.md, Validating a relation), on the types of the
      source and the target;
   2. the source and the target are declared keys or existing entity ids;
   3. the `fragment_id` exists in the project.
4. **Required attributes**: each new entity has a fact for every required attribute
   of its type in the call. An existing entity is not checked.

A rule that needs an entity type is skipped when that type is unknown: the error is
reported on the line that declares the entity, or on the reference to it.

Each error names its line and its field, and lists the allowed values when they form a
closed list:

```
facts[12].value: 'AO' is not in vocabulary procedure (allowed: MAPA, OPEN_TENDER, ...)
facts[6].attribute: 'buyer' holds one value per entity, already given by facts[0]
relations[0].target: HAS_CRITERION cannot point to 'milestone' (allowed: criterion)
entities[2].attributes: required attribute 'label' has no fact in this call
```

Errors are listed by section (entities, facts, relations), then by line. Within a line
they come in the order of the checks.

### Writing
- **All or nothing**: when there is any error, nothing is written and every error is
  returned. The client fixes the lines and calls again.
- Otherwise one transaction writes:
  - the binding to the profile, on the project's first write;
  - one run;
  - the entities;
  - the facts and relations, all `proposed`.
- It returns the run id and, for each key, the id of its new entity.
- Values are stored as JSON. Strings of `string`, `text`, `url` and `email` attributes
  are trimmed, and so are entity labels.
- A proposal and a document deletion or re-import of the same project never
  interleave (the project lock, documents.md, Concurrent changes).

## Listing
Entities are listed in id order, each with its facts and with the relations it is the
source of, in id order.

Filters:
- `entity_type` keeps the entities of that type.
- `attribute` keeps only the facts of that attribute.
- `status` keeps only the facts and relations with that status. An unknown status
  fails with `status: must be one of proposed, validated, rejected, got '<status>'`.
- When `attribute` or `status` is given, an entity with no matching fact is left out.

A list is paginated over entities with `offset` and `limit` (1 to 50, default 20). It
gives the number of matching entities and the offset of the next page (none after the
last entity). Listing never creates the project database.

## Cited fragments
A fragment cited by a fact or a relation cannot be deleted. A document with cited
fragments can be neither deleted nor re-imported (see documents.md).

## Storage
- Tables of `projects/<name>/db.sqlite`, added by schema version 6 (documents.md,
  Storage):

  | Table             | Columns                                                         |
  |-------------------|-----------------------------------------------------------------|
  | `project_profile` | `name`, `version` (one row at most)                             |
  | `run`             | `id`, `created_at`, `client_name`, `client_version`, `note`     |
  | `entity`          | `id`, `type`, `label`, `run_id`, `status`                       |
  | `fact`            | `id`, `entity_id`, `attribute`, `value`, `unit`, `raw_text`, `fragment_id`, `run_id`, `status`, `created_at` |
  | `relation`        | `id`, `type`, `source_id`, `target_id`, `fragment_id`, `run_id`, `status` |

- Ids are given in increasing order and never given again.
- `fact.fragment_id` and `relation.fragment_id` are foreign keys to `fragment`.
- `client_name` and `client_version` are the name and version the MCP client gives
  for itself, or empty when it gives none.
