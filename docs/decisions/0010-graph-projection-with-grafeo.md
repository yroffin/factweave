# ADR 0010: Graph projection rebuilt from SQLite with Grafeo

Status: accepted (2026-12-15)

## Context
Questions on a tender often cross several tables: which criteria evaluate which
required documents, which mission elements disagree between documents, which
fragments support an entity. In SQL each takes several joins; as a graph pattern it is
one line, easy for a person on the Graph page and for the AI client over MCP. ADR 0001
names Grafeo as the graph store and SQLite as the source of truth: the graph must
never become a second place where data is written.

## Decision
- The graph of a project is a projection of its SQLite database, in
  `projects/<name>/graph.grafeo`, owned by `core` only. Nothing writes to it but the
  rebuild; queries run in a Grafeo session that refuses writes and file access.
- Staleness is a counter: a single-row table `graph_source_version` bumped by SQLite
  triggers on every change to `document`, `entity`, `fact`, `relation` and `alert`.
  The graph stores the value it was built from in a `Meta` node. A read rebuilds when
  they differ. Triggers catch every writer (MCP, review, checks, imports) without each
  use case having to remember the graph.
- A rebuild is whole and atomic: build in memory from one read transaction, save to
  `graph.grafeo.tmp`, close the open handle, `os.replace` it over `graph.grafeo`,
  reopen. A stop at any step leaves the old or the new graph; a failure keeps the old
  one.
- Grafeo allows one handle per file per process: `core` keeps at most one per
  project in a `GrafeoGraphStore`, and runs the graph reads of a project one at a time
  behind that project's graph lock (not the `ProjectLocks` of the writes: a graph
  read never waits for an import to start, and the counter makes the rebuild
  consistent with SQLite on its own). Handles are closed at shutdown and before a
  project is deleted.
- Nodes are named by keys stable across rebuilds (`entity:<id>`...) in results, not by
  Grafeo's internal ids, which change at each rebuild.
- `grafeo` is pinned to `0.6.3`: it is still 0.x and its API changes between minor
  versions. It is imported in infrastructure only.

## Consequences
- The graph is always consistent with SQLite at read time, at the cost of a full
  rebuild after any change (milliseconds for a few thousand facts). Incremental updates
  would be faster but would make the graph a second write path.
- Checks runs update every alert row, so a run always rebuilds the graph at the next
  read, even when nothing changed.
- The graph file holds nothing that cannot be rebuilt: it is not backed up, and a
  corrupt or missing file is simply rebuilt.
- Grafeo sessions take no timeout: a heavy query runs until it ends. Acceptable for one
  user per instance and small graphs.
- Rejected alternatives: writing to the graph from each use case (two writes to keep in
  step, and a crash between them leaves them apart); an in-memory graph rebuilt at
  every read (no reuse between reads, no file for the client to rely on); building
  graph queries in SQL (recursive CTEs are far less readable than Cypher patterns).
