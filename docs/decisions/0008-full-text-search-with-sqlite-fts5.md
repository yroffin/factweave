# ADR 0008: Full-text search over fragments with SQLite FTS5

Status: accepted (2026-12-13)

## Context
The MCP client must find where a subject is treated in a project without reading
every fragment: a 300-page tender file does not fit its context. `core` calls no
model (ADR 0001), so the search runs on the fragments stored in the project's
SQLite database, the source of truth. French documents mix accents and case
inconsistently (`délai`, `DELAI`, `delai`).

## Decision
- An FTS5 virtual table `fragment_fts` indexes `fragment.text` and `fragment.headings`,
  as an external-content table (`content='fragment'`): the text is stored once.
  Triggers on insert and delete of `fragment` keep it in step; fragments are never
  updated. It is added by a schema migration (ADR 0004), which fills it for the
  fragments already stored.
- Tokenizer `unicode61 remove_diacritics 2`: case and accents are ignored. No
  stemming.
- Ranking with FTS5's `bm25`, headings weighted 2, text 1.
- Clients never write FTS5 syntax: the domain parses a small query language (words,
  phrases, prefixes, `OR`) and the adapter quotes every word in the FTS5 expression,
  so no input raises an FTS5 error.
- Snippets are built in Python from FTS5's `highlight()`, to hold a limit in
  characters (FTS5's `snippet()` counts tokens).

## Consequences
- No new dependency or service; the index lives and is deleted with the project
  database, and needs no rebuild step of its own.
- The index roughly doubles the size of the fragment text on disk.
- Without stemming, `délai` does not find `délais`; the client uses a prefix
  (`délai*`).
- Rejected alternatives: `LIKE` scans (no ranking, no accent folding); a search
  engine service (another stateful container); vector search (needs embeddings, out
  of scope).
