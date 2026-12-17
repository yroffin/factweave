# Spec: MCP server

`core` serves the Model Context Protocol so the user's MCP client (Claude Desktop,
Claude Code...) can read the projects, store the facts it extracts and run the checks.
The AI runs in the client; `core` never calls a model (ADR 0001). Every tool is
read-only except `facts_propose`, which writes facts, and `checks_run`, which writes
alerts. `graph_query` runs read-only queries on the graph projection (graph.md).

## Endpoint
- Streamable HTTP on `/mcp` of the `core` app: `http://localhost:9000/mcp` with docker
  compose. `/mcp/` answers too.
- Only requests with a localhost `Host` header (`localhost:<port>`, `127.0.0.1:<port>`,
  `[::1]:<port>`) are accepted; any other host gets HTTP 421.
- No authentication.
- Stateless (ADR 0005): no MCP session state; every tool but `projects_list`,
  `profiles_list` and `profile_read` names its project in a `project` argument
  (`profile_read` takes one optionally).
- No server-to-client stream: `subscriptions/listen` answers `Method not found`. The
  tool list never changes and nothing is pushed, so no response stays open and `core`
  stops (or reloads) without waiting for connected clients.

## Errors
A failed call is an MCP tool error (`isError: true`) whose text is
`Error executing tool <tool>: <message>`. Messages:
- `Project <name> not found`: no project with that name, or an invalid name;
- `Document <id> not found`: no document with that id in the project;
- `Fragment <id> not found`: no fragment with that id in the project;
- `Profile <name> not found`: no profile with that name;
- `Project <name> has no profile: choose one in the UI or pass profile`: the project is
  bound to no profile (`profile_read`, `facts_propose`);
- `limit: must be between 1 and 50, got <n>`, `offset: must be 0 or more, got <n>`;
- `query: no word to search`, `fragment_ids: must hold 1 to 20 ids, got <n>`;
- `Project <name> uses profile <profile>`, a refused proposal and the other errors of
  `facts_propose`, `facts_list`, `alerts_list` and `graph_query` (see below);
- `Graph rebuild failed: <reason>`: the graph could not be rebuilt (graph.md).

## Reading strategy
The server instructions and the tool descriptions tell the client to start with
`projects_list`, then `profile_read(project=...)` to learn what may be extracted from
that project and how. They tell it how to read a project without reading every
fragment: `document_outline` first, then
`fragments_search` to find where a subject is treated, then `fragments_get` on the
hits or `fragments_read` on a section. Reading a whole document page by page is the
last resort. They also tell the client to store what it extracts with
`facts_propose`, every fact citing a `fragment_id`, after checking `facts_list`.

## Tools
Each tool returns structured content; a list is returned as `{"result": [...]}`.

The annotations of every tool say it is read-only, idempotent and closed-world, except:
- `facts_propose`: not read-only, not destructive, not idempotent, closed-world;
- `checks_run`: not read-only, not destructive, idempotent, closed-world.

### `projects_list()`
The projects, sorted by name (see projects.md), each with `name`, `profile` and
`profile_version`: the profile the project is bound to, both `null` while it is bound
to none. `[]` when there is none.

### `documents_list(project)`
The documents of the project, in import order (see documents.md):

| Field            | Content                                              |
|------------------|------------------------------------------------------|
| `id`             | Document id, used by the other tools                 |
| `file_name`      | File name                                            |
| `status`         | `importing`, `imported` or `failed`                  |
| `fragment_count` | Number of fragments                                  |
| `page_count`     | Highest page number of its fragments; 0 without pages |
| `error`          | Why the import failed; `null` otherwise              |
| `importer`       | `docling` (documents) or `code` (code archives)      |
| `file_count`     | Code archive: files cut; `null` otherwise            |
| `error_count`    | Code archive: files with syntax errors; `null` otherwise |
| `skipped_count`  | Code archive: entries not read; `null` otherwise     |

`[]` when the project has no document. Listing never creates the project database.

### `document_outline(project, document_id, offset?, limit?)`
The headings of a document, one entry per distinct heading path, in order of first
appearance, read in pages (a code archive has one heading path per function):

| Argument | Default | Meaning                                    |
|----------|---------|--------------------------------------------|
| `offset` | `0`     | Skip that many entries                     |
| `limit`  | `500`   | At most that many entries, from 1 to 500   |

Response:
- `entries`: each with the fields below;
- `total`: number of entries in the whole outline;
- `next_offset`: the `offset` of the next page; `null` after the last entry.

| Field            | Content                                                  |
|------------------|----------------------------------------------------------|
| `headings`       | Heading path, outermost first                            |
| `first_page`     | Smallest page of the first fragment under it; `null` without pages |
| `fragment_count` | Fragments with exactly this heading path                 |

Fragments without heading are left out. `entries` is `[]` and `total` 0 for a
document without headings or not imported.

### `fragments_read(project, document_id, page?, section?, offset?, limit?)`
The fragments of a document, in document order (see documents.md, Reading fragments).

| Argument  | Default | Meaning                                                    |
|-----------|---------|------------------------------------------------------------|
| `page`    | none    | Keep fragments on that page                                |
| `section` | none    | Keep fragments whose heading path contains this exact heading |
| `offset`  | `0`     | Skip that many matching fragments                          |
| `limit`   | `20`    | At most that many fragments, from 1 to 50                  |

Response:
- `fragments`: each with `fragment_id`, `position`, `headings`, `pages`, `language`,
  `path`, `line_start`, `line_end` (the code location; `null` for a fragment of a
  docling document), `text`, `truncated`;
- `total`: number of fragments matching the filters in the whole document;
- `next_offset`: the `offset` of the next read; `null` when the last matching fragment
  was returned.

Size cap: the texts of one response hold at most 100 000 characters. The response
stops before the fragment that would cross it, and `next_offset` points to that
fragment. A response always holds at least one fragment when one remains: a fragment
longer than 100 000 characters is returned alone, its text cut at 100 000 characters,
with `truncated: true`. The rest of a cut text cannot be read over MCP.

A document `importing` or `failed` has no fragment: `total` is 0.

### `fragments_search(project, query, document_id?, offset?, limit?)`
The fragments of the project matching a full-text query, best first (see
documents.md, Searching fragments, for the query syntax and the ranking).

| Argument      | Default | Meaning                                         |
|---------------|---------|-------------------------------------------------|
| `query`       |         | Words, `"phrases"`, `prefix*`, `OR`             |
| `document_id` | none    | Search only that document                       |
| `offset`      | `0`     | Skip that many hits                             |
| `limit`       | `20`    | At most that many hits, from 1 to 50            |

Response:
- `hits`: each with `fragment_id`, `document_id`, `file_name`, `position`,
  `headings`, `pages`, `language`, `path`, `line_start`, `line_end`, `snippet` (at most 300 characters, matches in `[` `]`, `…`
  where cut);
- `total`: number of hits;
- `next_offset`: the `offset` of the next page; `null` after the last hit.

### `fragments_get(project, fragment_ids)`
The fragments with these ids (1 to 20), in the order asked:
- `fragments`: each like in `fragments_read`;
- `remaining_ids`: the ids left out by the 100 000 character cap, in the order asked;
  `[]` when every fragment was returned. As in `fragments_read`, the first fragment
  is always returned, cut with `truncated: true` if longer than the cap.

An unknown id fails with `Fragment <id> not found` and returns nothing.

### `profiles_list()`
The profiles (see profiles.md), sorted by name: each with `name` and `description`.

### `profile_read(name?, project?)`
One profile, to know what may be extracted and how: the profile named `name`, or the
profile the project `project` is bound to. Exactly one of them is given, otherwise the
call fails with `Give exactly one of name and project`. The tool description tells the
client to start with `projects_list` then `profile_read(project=...)`, and to follow
every rule of `method`.

Errors: `Profile <name> not found`, `Project <name> not found`,
`Project <name> has no profile: choose one in the UI or pass profile`.

| Field            | Content                                                        |
|------------------|----------------------------------------------------------------|
| `method`         | The extraction rules (list of strings, `[]` if none); first field |
| `name`, `version`, `description` | As in the profile file                         |
| `vocabularies`   | Vocabulary name -> its values                                  |
| `entity_types`   | Each with `name`, `description` (`null` if none), `icon` only when the profile names one (absent otherwise, see profiles.md, Icons) and `attributes`: `name`, `type` (attribute type of profiles.md, `list_of_strings` for `list[string]`), `required`, `vocab` (`null` unless enum), and `many: true` only on an attribute that may hold several values (absent otherwise) |
| `relation_types` | Each with `name`, `sources` (list) and `target`                |
| `checks`         | Each with `id` and `description`                               |

Everything is in file order.

### `facts_propose(project, profile?, entities?, facts?, relations?, note?)`
Stores a proposal as proposed facts, all or nothing (see facts.md for the checks and
the error format).

| Argument    | Content                                                                 |
|-------------|-------------------------------------------------------------------------|
| `profile`   | Optional profile name; it must be the project's profile. Without it, the project's profile is used. A project bound to no profile is bound to the named one |
| `entities`  | `[{key, type, label}]`                                                  |
| `facts`     | `[{entity, attribute, value, unit?, fragment_id, raw_text?}]`; `entity` is a key of `entities` (string) or an existing entity id (integer) |
| `relations` | `[{type, source, target, fragment_id}]`; `source` and `target` like `entity` |
| `note`      | Free text kept with the run                                             |

1 to 500 lines in all. Response: `run_id` and `entity_ids`, the id of each new entity
by key.

Errors:
- `Profile <name> not found`;
- `Project <name> has no profile: choose one in the UI or pass profile` (no profile
  given, none bound);
- `Project <name> uses profile <profile>`;
- `Project <name> uses profile <profile> v<bound>; core has v<loaded>`;
- `proposal: must hold 1 to 500 lines (entities, facts and relations), got <n>`;
- `Nothing written; fix these lines and call again:` followed by one line per error
  (`facts[12].value: ... (allowed: ...)`).

The run keeps the name and version the client gives in its MCP client info, if any.

### `facts_list(project, entity_type?, attribute?, status?, offset?, limit?)`
The entities of the project with their facts and relations, filtered and paginated as
in facts.md, Listing (`limit` 1 to 50, default 20).

Response:
- `entities`: each with `id`, `type`, `label`, `status`, `run_id`, then:
  - `attributes`: its facts grouped by attribute (facts.md, Grouping by attribute),
    each with `attribute`, `agreement` (`single`, `confirmed`, `conflict`, `many`, or
    `null` when every fact is rejected) and `values`: each distinct value with
    `value`, `unit` and `facts`: each with `fact_id`, `fragment_id`, `document` (file
    name of the fragment's document), `raw_text`, `status`, `run_id`, `reviewed_at`,
    `review_note`;
  - `relations` (those it is the source of): each with `relation_id`, `type`,
    `target_id`, `fragment_id`, `status`, `run_id`, `reviewed_at`, `review_note`;
- `total`: number of matching entities;
- `next_offset`: the `offset` of the next page; `null` after the last entity.

`status` is changed only by a person in the UI; `review_note` lets the client see why
facts or relations were rejected in earlier runs.

### `checks_run(project)`
Runs every check of the project's profile that `core` implements for that profile and
stores their alerts (see checks.md). Writes alerts only, never facts. A project bound
to no profile runs nothing.

Response:
- `checks`: the check ids run, in profile order;
- `skipped`: the check ids of the profile that `core` does not implement for it, in
  profile order (`[]` for a project bound to no profile);
- `counts`: `error`, `warning`, `info` (open alerts after the run, every check) and
  `dismissed`;
- `alerts`, `total`, `next_offset`: the first 20 open alerts, as in `alerts_list`;
  continue with `alerts_list(offset=next_offset)`.

Errors: `Project <name> not found`, `Profile <name> not found` (the project's profile is
no longer loaded).

The tool description tells the client that when it judges an alert real, it records it
as an `issue` with `facts_propose`, one evidence fact per fragment; dismissing an alert
is done by a person in the app.

### `alerts_list(project, severity?, check_id?, include_dismissed?, offset?, limit?)`
The alerts of the project, most severe first, then by id (see checks.md, Alerts).

| Argument            | Default | Meaning                                        |
|---------------------|---------|------------------------------------------------|
| `severity`          | none    | `info`, `warning` or `error`                   |
| `check_id`          | none    | Keep the alerts of that check                  |
| `include_dismissed` | `false` | Also list the alerts a person dismissed        |
| `offset`            | `0`     | Skip that many alerts                          |
| `limit`             | `20`    | At most that many alerts, from 1 to 50         |

Response:
- `alerts`: each with `alert_id`, `check_id`, `severity`, `message`, `facts` (each with
  `fact_id`, `entity_id`, `attribute`, `fragment_id`, `document` (file name),
  `status`), `entity_ids`, `proposed_facts` (how many of its facts are still
  `proposed`), `dismissed_at` and `dismiss_note` (`null` while open);
- `total`: number of matching alerts;
- `next_offset`: the `offset` of the next page; `null` after the last alert.

An unknown severity fails with
`severity: must be one of info, warning, error, got '<severity>'`. Listing never
creates the project database.

### `graph_schema(project)`
Describes the graph of the project (graph.md), rebuilt first if its source changed.
The tool description explains the projection (labels, properties, edges) so the client
can write queries.

Response:
- `built_at`, `source_version`: when and from which counter value the graph was built;
- `nodes`, `edges`: its size (the `Meta` node not counted);
- `labels`: each node label, by name, with `count` and `properties` (every property
  name of its nodes, sorted);
- `edge_types`: each edge type, by name, with `count`;
- `examples`: the 5 example queries of graph.md, each with `title` and `query`.

### `graph_query(project, query, language?, limit?)`
Runs a read-only query on the graph of the project (graph.md, Queries), rebuilt first
if its source changed.

| Argument   | Default  | Meaning                                  |
|------------|----------|------------------------------------------|
| `query`    |          | The query text                           |
| `language` | `cypher` | `cypher` or `gql`                        |
| `limit`    | `100`    | At most that many rows, from 1 to 500    |

Response:
- `columns`: the column names, in order;
- `rows`: one list of values per row, in column order; a node is
  `{key, labels, <key properties>}`, an edge `{type, source, target, <key properties>}`
  (source and target are node keys);
- `truncated`: true when the query returned more rows than `limit`.

Errors: `graph_query is read-only` for a write; Grafeo's message for an access outside
the graph or any other failure (syntax...); the argument errors of graph.md.
