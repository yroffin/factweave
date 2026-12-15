# Spec: Graph

The graph of a project is a read-only projection of its SQLite database, kept with
Grafeo in `projects/<name>/graph.grafeo` (ADR 0010). It answers questions that need
several joins in SQL with one pattern: which criteria evaluate which documents, which
mission elements disagree, which fragments support an entity. A person queries it on
the Graph page (ui.md); the MCP client queries it with `graph_schema` and `graph_query`
(mcp.md).

SQLite stays the source of truth (ADR 0001): the graph is rebuilt from it and never
written to directly. Writing through the graph, vector or text search in the graph,
graphs across projects and graph export are not offered.

## Projection
### Nodes
- `Entity:<entity type>` (e.g. `Entity:mission_element`): one per entity that is not
  rejected. Properties:
  - `entity_id`, `label`, `type`, `status`;
  - one property per attribute of its facts that are not rejected:
    - one distinct value: the value (string, number, bool, or list for a list
      attribute); for money and duration, the number, with the unit in
      `<attribute>_unit`;
    - several distinct values: the list of the values, in order of their first fact,
      and `<attribute>_conflict: true`; units, when any, in the list
      `<attribute>_unit`;
    - an attribute marked `many` in the project's profile: always the list of its
      distinct values, never a conflict;
    - two values are the same when their value and unit are (12 and 12.0 are one
      value);
  - an attribute named like one of the four properties above (for example the `label`
    attribute of `criterion` or `mission_element`) is stored as `attr_<attribute>`:
    `label` stays the entity label.
- `Document`: every document of the project, with `document_id` and `file_name`.
- `Fragment`: only the fragments cited by a fact or a relation that is not rejected
  (of entities not rejected), with `fragment_id`, `position`, `pages` (list),
  `headings` (list) and `excerpt` (the first 200 characters of its text).
- `Alert`: open alerts only (not dismissed), with `alert_id`, `check_id`, `severity`
  and `message`.
- `Meta`: one node holding what the graph was built from (`source_version`,
  `built_at`, `nodes`, `edges`); not counted as a node of the projection.

### Edges
- Every relation that is not rejected, between entities not rejected, with its profile
  type (`HAS_MISSION`, `EVALUATES`...) and `relation_id`, `fragment_id`, `status`.
- `(Entity)-[:SOURCED_FROM {attribute, fact_id, status}]->(Fragment)`: one per fact
  that is not rejected.
- `(Fragment)-[:PART_OF]->(Document)`.
- `(Alert)-[:FLAGS]->(Entity)`: one per entity of an open alert that is in the graph.

### Node keys
Node and edge summaries name a node by a key that stays the same across rebuilds:
`entity:<id>`, `document:<id>`, `fragment:<id>`, `alert:<id>`.

## Rebuild
- The project database holds a counter `graph_source_version`, bumped by triggers on
  every insert, update or delete of a `document`, `entity`, `fact`, `relation` or
  `alert` row (schema version 9, ADR 0004). Fragments are not tracked: a cited
  fragment cannot change (its document cannot be re-imported or deleted).
- Before every graph read (page, `graph_schema`, `graph_query`), `core` compares the
  counter with the `source_version` of the graph. The graph is rebuilt when they
  differ, or when `graph.grafeo` is missing or cannot be opened (not a Grafeo file, no
  `Meta` node). Two reads with no change in between do not rebuild.
- A rebuild:
  1. reads every table the projection needs, and the counter, in one SQLite read
     transaction;
  2. builds the whole graph in memory;
  3. removes `graph.grafeo.tmp` if a stopped rebuild left one, and saves the graph
     there;
  4. closes the open graph of the project, then puts `graph.grafeo.tmp` in place of
     `graph.grafeo` in one step (`os.replace`) and opens it.
- A rebuild never leaves a half-written graph: stopping `core` at any step leaves the
  previous `graph.grafeo` or the new one, and the `.tmp` file is removed by the next
  rebuild. A failure keeps the previous file and fails the read with
  `Graph rebuild failed: <reason>`.
- `core` holds at most one open graph per project (Grafeo allows one handle per file
  per process). Graph reads of one project run one at a time, behind a lock of that
  project's graph. The open graphs are closed at shutdown, and a project's graph before
  the project is deleted.
- The graph file is never backed up: it can always be rebuilt. Deleting the project
  deletes it (projects.md).

## Queries
- Cypher (default) or GQL, run in a Grafeo session that refuses writes and any access
  outside the graph (`LOAD CSV`, `LOAD DATA`, load procedures).
- `limit`: 1 to 500 rows, default 100. When the query returns more rows, the first
  `limit` are kept and `truncated` is true.
- A row value is a string, number, bool, null, a list or a map of values, or a summary:
  - node: its key, its labels and its key properties (`entity_id`, `label`, `type`,
    `status` for an entity; `document_id`, `file_name` for a document; `fragment_id`,
    `position`, `pages` for a fragment; `alert_id`, `check_id`, `severity` for an
    alert); other properties are returned by naming them (`m.code`);
  - edge: its type, the keys of its source and target, and its key properties
    (`relation_id`, `fact_id`, `attribute`, `fragment_id`, `status`);
  - a path is a map of its `nodes` and `edges`.
- A string longer than 2 000 characters is cut, with `…` added.
- Errors:
  - a write (`CREATE`, `SET`, `DELETE`...): `graph_query is read-only`;
  - an access outside the graph: Grafeo's message (`... this session has no external
    access ...`);
  - any other failure: Grafeo's message (syntax error, unknown function...);
  - `limit: must be between 1 and 500, got <n>`,
    `language: must be one of cypher, gql, got '<language>'`,
    `query: must not be empty`.
- An unknown label or property is not an error: it matches nothing (`null`).
- A query has no time limit (Grafeo sessions take none).

## Schema
Node labels with their counts and every property name of their nodes, edge types with
their counts, the size of the graph and when it was built, and 5 example Cypher
queries:
1. Mission elements in disagreement (codes whose elements differ on `included`, or are
   both `already_done` and `remunerated`, or are excluded in one place and `optional`
   in another; `optional` is a Cypher keyword, written `` m.`optional` ``):
   ``MATCH (m:mission_element) WITH m.code AS code, collect(DISTINCT m.included) AS inc, collect(DISTINCT m.already_done) AS done, collect(DISTINCT m.remunerated) AS rem, collect(DISTINCT m.`optional`) AS opt WHERE size(inc) > 1 OR (true IN done AND true IN rem) OR (false IN inc AND true IN opt) RETURN code, inc, done, rem, opt``
2. What each criterion evaluates:
   `MATCH (c:criterion)-[:EVALUATES]->(d:required_document) RETURN c.label, c.weight, c.points, d.name`
3. Documents behind the issues:
   `MATCH (i:issue)-[:SOURCED_FROM]->(:Fragment)-[:PART_OF]->(d:Document) RETURN d.file_name, count(DISTINCT i) AS issues ORDER BY issues DESC`
4. Entities flagged by error alerts:
   `MATCH (a:Alert {severity: 'error'})-[:FLAGS]->(e:Entity) RETURN a.check_id, e.type, e.label`
5. Sources of the submission deadline:
   `MATCH (m:milestone {kind: 'submission_deadline'})-[s:SOURCED_FROM]->(f:Fragment)-[:PART_OF]->(d:Document) RETURN m.at, d.file_name, f.pages`

## Dependency
- `grafeo==0.6.3` (Apache-2.0), pinned: still 0.x. Imported in infrastructure only;
  the import-linter contracts and the architecture tests refuse it in the domain and
  the application.
