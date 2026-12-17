# ADR 0013: Code archives cut by a code-ingest service with tree-sitter

Status: accepted (2026-12-17)

Amends ADR 0001 on its deployment: a third service, `code-ingest`, next to `core` and
`ingest`. Amends ADR 0006 on one point: fragments of a code archive do not come from
docling's hybrid chunker.

## Context
factweave should also map a code base quickly: its processing (functions, HTTP
endpoints), the data each one reads or writes, the services and packages it uses. The
person uploads the code as one zip file. Docling does not read code: it would turn a
zip into nothing, and a source file into paragraphs without functions or lines.
Facts must cite a precise unit, so code needs fragments cut by syntax (a function, a
class, a SQL statement) that say where they sit (file and lines). Python comes first;
Java and JavaScript are expected later.

## Decision
- A new stateless service `code-ingest` (folder `code-ingest/`, its own package
  `code_ingest`, `pyproject.toml`, lock, tests and Dockerfile) cuts a code archive into
  fragments. It reads the zip in memory with limits (paths, entry count, uncompressed
  size counted while reading, compression ratio), keeps nothing between requests and
  holds no volume. `core` sends the archive with the profile's file rules and the
  limits, and stores the fragments; it stays the only writer of the project files.
- Code is parsed with tree-sitter (MIT): one API for many languages, one grammar
  package per language (`tree-sitter-python`, `tree-sitter-sql`, `tree-sitter-toml`
  now), and a tree even for code with syntax errors. One cutter per shape of
  language (definitions, statements, sections, blocks of lines) walks the tree with
  the node names of the language; a new language is a grammar and its rules.
- One archive is one document. Each fragment gives its language, file path and lines,
  and a heading path (file, classes, function) so outline, sections and search work as
  for documents.
- The person chooses the importer when uploading, with one drop zone per importer:
  `docling` (documents) or `code` (archives). The document keeps its importer, and a
  re-import uses it. Importers are named by what they do, not by the library behind
  them.
- The profile says which files of an archive are read and in which language
  (`code_sources`: include patterns with a language, exclude patterns). The code zone
  is shown only for a profile that has them. Languages are checked by `code-ingest` at
  import, so `core` starts while `code-ingest` is down.
- `core` extracts nothing: fragment headers list decorators and called names as hints;
  facts still come from the MCP client (ADR 0001).

## Consequences
- docker compose runs three services; `CODE_INGEST_URL`, `MAX_ARCHIVE_FILES` and
  `MAX_ARCHIVE_MB` configure `core`.
- A new language means a grammar, cutting rules and usually a profile (`code_java`,
  `code_javascript`), without changing `core`.
- A new version of the code is a new archive: the old one cannot be re-imported or
  deleted while facts cite it (documents.md).
- `document_outline` is paginated: a code base has one heading path per function.
- Rejected alternatives: cutting code inside `core` (simplest, but grammars and the
  CPU of parsing would grow inside the service holding the data; a separate service
  scales and evolves on its own); Python's `ast` (Python only); one document per file
  (hundreds of rows and ids for one code base); choosing the importer by file
  extension or by profile rule (hidden; the person knows what they drop).
