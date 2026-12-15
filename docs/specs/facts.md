# Spec: Facts

What an MCP client extracts from the documents is stored as proposed facts. Each one
cites a fragment and fits the profile of the project. `core` never extracts anything
itself (ADR 0001): facts come in through `facts_propose` (see mcp.md).

## Model
| Item         | Content                                                                    |
|--------------|----------------------------------------------------------------------------|
| **entity**   | A thing of the file (the consultation, a criterion, a penalty, an issue...): an entity type of the profile and a label |
| **fact**     | One attribute value of one entity. It cites one fragment and keeps the wording found there (`raw_text`). A value stated in several places gives one fact per place |
| **relation** | Links a source entity to a target entity with a relation type of the profile. It cites the fragment that states it |
| **run**      | What one `facts_propose` call wrote: when, by which client, with the client's note |

Entities, facts and relations have a status: `proposed`, `validated` or `rejected`.
Everything is written `proposed`. A status is never changed over MCP (ADR 0001).

## Profile of a project
- A project is bound to one profile when it is created, or when a person chooses it
  (projects.md, Profile of a project): the profile's name and version at that moment
  are stored. A project bound to none is bound by its first write, to the profile it
  names.
- A write may name a profile; without one, it uses the project's profile. A write to a
  project bound to none that names no profile is refused with
  `Project <name> has no profile: choose one in the UI or pass profile`, and nothing is
  written.
- A named profile must have the project's profile name. Any other profile is refused
  with `Project <name> uses profile <profile>`, and nothing is written.
- Versions are compared (see profiles.md, Versions):
  - the loaded version is the bound one: the write goes on;
  - it is higher: the write goes on and binds the project to the loaded version;
  - it is lower: the write is refused with
    `Project <name> uses profile <profile> v<bound>; core has v<loaded>`, and nothing
    is written.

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
   4. an attribute that is not `many` has at most one fact per entity and fragment:
      neither twice in the call, nor in the call when the entity already has a fact of
      that attribute from that fragment that is not rejected. Several facts of one
      attribute citing different fragments are accepted. An attribute marked `many`
      takes any number of facts, from any fragment.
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
facts[6].attribute: entity 'cons' already has 'buyer' from fragment 31
relations[0].target: HAS_CRITERION cannot point to 'milestone' (allowed: criterion)
entities[2].attributes: required attribute 'label' has no fact in this call
```

Errors are listed by section (entities, facts, relations), then by line. Within a line
they come in the order of the checks.

### Writing
- **All or nothing**: when there is any error, nothing is written and every error is
  returned. The client fixes the lines and calls again.
- Otherwise one transaction writes:
  - the binding to the profile, when the project is bound to none or when the loaded
    version is higher;
  - one run;
  - the entities;
  - the facts and relations, all `proposed`.
- It returns the run id and, for each key, the id of its new entity.
- Values are stored as JSON. Strings of `string`, `text`, `url` and `email` attributes
  are trimmed, and so are entity labels.
- Adding a fact to an existing `validated` entity sets that entity back to `proposed`.
- A proposal and a document deletion or re-import of the same project never
  interleave (the project lock, documents.md, Concurrent changes).

## Listing
Entities are listed in id order, each with its facts grouped by attribute and with the
relations it is the source of, in id order.

### Grouping by attribute
The facts of one entity are grouped by attribute, then by value; each group comes in
the order of its first fact, and its facts in id order. Two facts give the same value
when their stored values (strings already trimmed) and units are equal; numbers
compare by value (`12` and `12.0` are one value), `true` and `1` are two values.
Each fact keeps its fragment and the file name of that fragment's document.

Each attribute gets an `agreement`, counting its facts that are not rejected
(rejected facts are listed but not counted):

| Agreement   | When                                                          |
|-------------|---------------------------------------------------------------|
| `single`    | one fact                                                      |
| `confirmed` | several facts, one value                                      |
| `conflict`  | several values                                                |
| `many`      | the attribute is marked `many` in the profile, whatever its facts |
| none        | every fact of the attribute is rejected                       |

The attributes marked `many` are read from the profile the project is bound to;
while it is bound to none, or when that profile is no longer loaded, no attribute is.
The check `conflicting_values` relies on the same grouping, except that it ignores case,
accents and surrounding spaces in `string` and `text` values (checks.md).

Filters:
- `entity_type` keeps the entities of that type.
- `attribute` keeps only the facts of that attribute.
- `status` keeps only the facts and relations with that status. An unknown status
  fails with `status: must be one of proposed, validated, rejected, got '<status>'`.
- `run_id` keeps only the facts and relations from that run.
- `document_id` keeps only the facts and relations citing a fragment of that document.
- `text` keeps the entities whose label or at least one fact value contains it,
  ignoring case and accents.
- `conflict_only` keeps only attributes in `conflict` (and leaves out relations).
- `entity_ids` (Facts page only, from an alert) keeps those entities.
- When `attribute`, `status`, `run_id`, `document_id` or `conflict_only` is given, an
  entity with no matching fact is left out.
- The grouping and the agreement apply to the facts kept by the filters.

Ordering:
- Over MCP, entities come in id order.
- On the Facts page (review order), `issue` entities come first from highest to lowest
  severity (read from the end of the `severity` attribute's vocabulary in the bound
  profile, then missing or unknown severity), then the other entity types in profile
  order, then unknown types by name, and by id within each.

A list is paginated over entities with `offset` and `limit` (1 to 50, default 20). It
gives the number of matching entities and the offset of the next page (none after the
last entity). Listing never creates the project database.

## Review
Human review happens only on the Facts page; no MCP tool changes a status (ADR 0001).
Nothing is ever deleted by review.

- **Status transitions** (fact or relation): `proposed -> validated | rejected`, and
  `validated | rejected -> proposed` (undo). Validating or rejecting an already
  reviewed item fails (`undo it first`); undoing a `proposed` item fails (`nothing to undo`).
- **Date and note**: each review stamps `reviewed_at` and stores an optional trimmed
  `review_note` (cleared on undo) on the changed facts and relations.
- **Resolve conflict**: given one non-rejected fact of an attribute in `conflict`, every
  non-rejected fact of that attribute with the same value is validated and every
  non-rejected fact with another value is rejected, in one step. Already-rejected facts
  stay rejected.
- **Entity review**:
  - `validate`: validates every `proposed` fact of the entity (refused if the entity is
    `rejected`: undo one of its facts first).
  - `reject`: rejects the entity as a whole along with all its non-rejected facts and
    all its non-rejected relations (both as source and as target), storing the optional
    note on them.
- **Entity status**: computed from its facts unless rejected as a whole — `validated`
  once at least one fact is `validated` and none is `proposed`, `proposed` otherwise
  (including when a fact of a `rejected` entity is undone back to `proposed`).
- Review holds the project lock so a concurrent proposal cannot leave an entity status
  stale.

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
  | `fact`            | `id`, `entity_id`, `attribute`, `value`, `unit`, `raw_text`, `fragment_id`, `run_id`, `status`, `created_at`, `reviewed_at`, `review_note` |
  | `relation`        | `id`, `type`, `source_id`, `target_id`, `fragment_id`, `run_id`, `status`, `reviewed_at`, `review_note` |

- Schema version 7 adds `reviewed_at` (`TEXT`) and `review_note` (`TEXT`) on `fact` and
  `relation` and an index on `fact(run_id)`.
- Schema version 8 adds the table `alert` (checks.md, Storage).
- Schema version 9 adds the counter `graph_source_version` and its triggers (graph.md,
  Rebuild).

- Ids are given in increasing order and never given again.
- `fact.fragment_id` and `relation.fragment_id` are foreign keys to `fragment`.
- `client_name` and `client_version` are the name and version the MCP client gives
  for itself, or empty when it gives none.
