# Spec: Documents

A document is a file imported into a project. `core` stores the original file, has it
cut into fragments by an importer, and stores the document and its fragments in the
project's database. Fragments are the units that facts cite, through their
`fragment_id`.

Each document has an importer, chosen when it is uploaded (ADR 0013):
- `docling`: any document (PDF, Word, HTML...), converted and cut by the `ingest`
  service (docling-serve); docling's converted document is stored too. Every
  document imported before importers existed is `docling`.
- `code`: a code archive (`.zip`), cut by the `code-ingest` service with tree-sitter
  (see Code archives). One archive is one document.

## Upload
- Input: a project, a file name, the file content and the importer (`docling` when
  not given).
- Every format docling-serve accepts can be uploaded with `docling`; `core` keeps no
  list of formats. A format docling refuses ends as a failed import (see Statuses).
- Only the base name of the file name is kept (`../x/rc.pdf` and `C:\x\rc.pdf` give
  `rc.pdf`). An empty name, `.`, `..`, a name with control characters or longer than
  255 bytes is refused with `Invalid file name: '<file name>'`.
- A file larger than `MAX_UPLOAD_MB` (1 MB = 1024 × 1024 bytes) is refused with
  `File larger than <n> MB`.
- A file name already used in the project, by a document or by a file in `files/`,
  is refused with `Document <file name> already exists`.
- `code` also requires, after the checks above:
  - a file name ending with `.zip` (any case), otherwise
    `<file name>: a code import takes a .zip file`;
  - a project profile with `code_sources` (profiles.md), otherwise
    `Profile <profile> reads no code`, or `Project <name> has no profile` when the
    project is bound to none.
- A refused upload writes nothing.
- Otherwise the file is saved as `projects/<name>/files/<file name>`, the document is
  recorded with status `importing`, and the import starts in the background.

## Import
The import of a `docling` document is described here; a `code` archive is imported as
described in Code archives.
- A Word document (`.docx`) is normalized first (see Word documents below): docling
  receives a rewritten copy, and the converted document and fragments come from it.
  The original in `files/` is never changed. Other formats are sent byte for byte.
- The file is sent to docling-serve's hybrid chunker through its async endpoints
  (`/v1/chunk/hybrid/file/async`, then `/v1/status/poll/{task_id}` every second, then
  `/v1/result/{task_id}`).
- Every import sends these options:
  - `include_converted_doc=true`: the converted document comes back with the chunks;
  - `chunking_use_markdown_tables=false`: tables are written as triplets (see
    Fragments);
  - `convert_do_pdf_heading_hierarchy=true`: docling infers the heading levels of PDF
    files from their numbering, bookmarks and styles;
  - `chunking_max_tokens=2000`: no chunk is longer than 2 000 tokens of the tokenizer
    `sentence-transformers/all-MiniLM-L6-v2` (about 15 000 characters at most); a
    longer passage or table is split into several chunks;
  - `chunking_merge_peers=false`: small successive chunks under the same headings are
    kept apart, so a fragment stays a precise unit to cite.
  - `convert_document_timeout`: the time limit (below) plus 60 s, in seconds.
- Each chunk becomes one fragment, in docling's order.
- The converted document (DoclingDocument JSON, `json_content`) is stored as docling
  returns it. Figure images are not in it (placeholders). A result without a
  converted document fails with `ingest returned no converted document`.
- The fragments, the converted document, the durations and the `imported` status are
  stored in one transaction.

### Progress
While a document is `importing`, `core` knows its stage, in memory only (never in the
database; after a restart the import is `Import interrupted`, see Statuses):

| Stage        | From                                                          |
|--------------|---------------------------------------------------------------|
| `sending`    | the start of the import: Word normalization, file sent        |
| `waiting`    | docling answers `pending`, with its `task_position` if any     |
| `converting` | docling answers anything else (`started`, or already done)    |
| `cutting`    | a code archive is sent to `code-ingest`, until it answers     |
| `storing`    | the result is read; the fragments are being stored            |

- Each stage has the time elapsed since it started, measured by `core`. A new queue
  position keeps the start of `waiting`.
- The stage is forgotten when the import ends, `imported` or `failed`. A document
  `importing` with no stage known has none.

### Time limit
- `IMPORT_TIMEOUT_MIN` (see configuration.md) limits the time from the submission to
  `ingest` until docling's answer `success` or `failure`; the queue wait counts.
- Past the limit, `core` stops polling, never reads the result, and the import ends
  `failed` with `Import timed out after <n> min`.
- docling-serve cannot cancel a task: `convert_document_timeout` makes `ingest` stop
  converting 60 s after `core` gave up, so it does not keep its queue busy.

### Durations
- When a document becomes `imported`, two durations are stored with it, in whole
  seconds:
  - the wait: from the submission until docling was first seen converting;
  - the conversion: from then until docling's result was read.
  For a code archive, the wait is 0 and the conversion is the `cutting` stage.
- A stage that was never seen takes no time.
- A re-import clears the durations, and the import that follows stores its own.
- A failed import has none. Documents imported before durations were kept have none.

### Word documents
`core` rewrites `word/document.xml` and `word/styles.xml` of a copy so that docling
sees the numbers and the structure a reader sees (ADR 0007):
- **Headings come from the tables of contents**, when the document has TOC fields:
  - each TOC lists styles with a local level: the level of its entries (styles
    `toc N` / `TMN`) whose page reference points at a bookmark in a paragraph of that
    style, completed by its `\t "Style;level;..."` and `\o "a-b"` switches;
  - a TOC scoped with `\b <bookmark>` covers the paragraphs of that bookmark, otherwise
    the whole document; its levels are shifted below the heading its scope starts on
    or under (given by a TOC enclosing it);
  - a paragraph whose style is listed by a TOC covering it (innermost first) is a
    heading at that TOC's level;
  - otherwise, a style listed by other TOCs, which share no style with the TOCs
    covering the paragraph, is a heading at its smallest level in them, below the last
    heading the covering TOCs gave (a section without a TOC of its own uses the levels
    of the sections that have one);
  - a paragraph is never a heading if it is empty, or if its style numbers it but it
    switches that numbering off or uses another list (templates give heading styles
    to list items);
  - inside a TOC's scope, a paragraph docling would take for a heading (a style named
    "heading", or with an outline level) that is no heading by these rules becomes
    body text, so that its text stays in the fragments;
  - headings get the generated style `FactweaveHeading<level>` and an outline level;
    body text gets `FactweaveBody` and outline level 9.
  Without any TOC field, docling decides the headings alone.
- **Numbering becomes text.** A paragraph numbered through its style, or a numbered
  heading, gets its number written at the start of its text as Word displays it
  (`lvlText`; formats decimal, decimalZero, lower and upper letter, lower and upper
  roman; `start`, `lvlRestart`, `startOverride`), and its numbering is switched off
  (`numId` 0). Counters follow every numbered paragraph of the list. Other numbered
  paragraphs (ordinary lists) keep their numbering: docling writes their markers. An
  empty paragraph is counted but gets no text.
- **Layout tables are unwrapped.** A table with no visible border (its own borders,
  those of its table style, row exceptions and cell borders all absent, `none` or
  `nil`) holding at least one heading is replaced by the content of its cells, row by
  row, left to right. A table with other children than rows and cells (content
  controls...) stays.
- A `.docx` that cannot be read (not a zip, no `word/document.xml`, invalid XML, a
  part above 256 MB) is sent unchanged; docling then reports its own error if any.

## Code archives
- `core` sends the archive to `code-ingest` (`POST /v1/cut`) with the `code_sources`
  of the project's profile at that moment and the limits `MAX_ARCHIVE_FILES` and
  `MAX_ARCHIVE_MB` (configuration.md). A profile without `code_sources` at that
  moment fails the import with `Profile <profile> reads no code` (or
  `Project <name> has no profile`).
- The time limit `IMPORT_TIMEOUT_MIN` applies to the request; past it the import
  fails with `Import timed out after <n> min`.
- The fragments, the counts, the durations and the `imported` status are stored in
  one transaction. No converted document is stored.
- Counts of an archive: `file_count` (files cut), `error_count` (files with a syntax
  error or undecodable bytes) and `skipped_count` (entries not read: folders other
  than the common top folder, symbolic links, files not selected).

### Reading the archive (`code-ingest`)
The archive is read in memory; nothing is written to disk and nothing is kept after
the answer. The import fails with the first of these messages that applies:
- a language of `include` that `code-ingest` does not cut:
  `Unknown language: <language>; known: <languages>` (today `python`, `sql`, `text`,
  `toml`);
- an entry whose path is absolute, holds `..`, a drive letter or a backslash:
  `Unsafe path in archive: <entry>`;
- an encrypted entry: `Cannot read archive: <entry> is encrypted`;
- more entries than `MAX_ARCHIVE_FILES`: `Archive holds more than <n> files`;
- the selected files, read in path order, adding up past `MAX_ARCHIVE_MB` once
  uncompressed (sizes counted while reading, never taken from the archive's
  headers): `Archive larger than <n> MB once uncompressed`;
- a selected entry more than 100 times larger uncompressed than compressed:
  `Suspicious compression ratio: <entry>`;
- no file selected: `No file in archive matches the profile code sources`;
- a damaged archive: `Cannot read archive: <reason>`.

A common top folder shared by every entry (`myapp-main/` in a GitHub download) is
dropped from paths before matching the `code_sources` patterns (profiles.md).

### Cutting
Each selected file is cut with the rules of its language, files in path order. Text is
decoded as UTF-8 (for Python, a coding cookie is honoured); undecodable bytes are
replaced and the file counts in `error_count`.

Every code fragment has a language, a path and lines (from 1, inclusive), headings
starting with the path, no pages and no `item_refs`. Its text is a header of comment
lines, then the source lines as they are in the file. The header lines are, in this
order, those that apply:
- `# file: <path>, lines <a>-<b>` (always);
- what the piece is: `# module`, `# class: <name>` (`(in <Outer>)` for a nested
  class), `# function: <name>` (`(method of <Class>)`, `, async`), `# statement:
  <KIND> <name>`, `# table: <name>`, `# keys`, `# comments`;
- `# decorators: <decorator>, ...` and `# calls: <name>, ...` for Python;
- `# part <i> of <n>` for a split piece;
- `# syntax errors: lines <a>, <b>...` when the piece holds a syntax error node; its
  file counts in `error_count`, and the rest of the file is cut as usual.

A piece holds at most 15 000 characters of source; a longer one is split between
lines into parts with the same headings, each with its own lines. Trailing blank lines
are left out.

**python**, in source order:
- **module**: every top-level statement that is not a function or a class
  (docstring, imports, constants, `app = FastAPI()`...), as one fragment, headings
  `[path]`. The lines of a function or a class between two such statements are
  replaced by one line `# ... <n> lines: see <name>`. A file holding only functions
  and classes has no module fragment; an empty file has one.
- **function**: each top-level function, decorators included. A nested function
  stays inside its enclosing function.
- **class**: each class header: decorators, `class` line, docstring and class-level
  statements, its methods and nested classes replaced as for the module.
- **method**: each function defined directly in a class body, decorators included.
- A class nested in a class is cut like a top-level class, its headings under the
  outer class.
- Headings: path, then the classes, then the function
  (`["app/api/users.py", "UserService", "create"]`).
- `calls` lists the called names as written (`db.add`, `send_mail`), each once, in
  order of first appearance, without those of nested functions; calls of anything
  else than a name or an attribute are left out. It is a hint, not a fact.

**sql**: one fragment per statement, the `;` and the comments right above it
included. Headings `[path, "<KIND> <name>"]` when the statement creates, alters or
drops a named object (`"CREATE TABLE users"`, `"ALTER TABLE orders"`), `[path]`
otherwise. Header line `# statement: <KIND>` with the object's name when there is
one (`# statement: CREATE TABLE users`, `# statement: INSERT`); text tree-sitter
cannot parse as a statement is one fragment `# statement: UNPARSED`. Comments after
the last statement are one fragment `# comments`.

**toml**: the keys before the first table as one fragment (`# keys`, headings
`[path]`), then one fragment per table and per `[[x]]` entry, headings
`[path, "<table name>"]`.

**text**: blocks of at most 200 lines, headings `[path]`.

## Re-import
- An `imported` or `failed` document can be re-imported. Two cases are refused, and
  nothing changes:
  - a document `importing`: `Document <file name> is already importing`;
  - a document with a fragment cited by facts or relations:
    `Document <file name> has <n> facts: delete them first`, where `n` counts the
    facts and the relations citing its fragments (see facts.md).
- In one transaction, the document goes back to `importing`, without error, and its
  fragments, converted document, durations and archive counts are deleted. The file kept in `files/` is then
  imported again in the background, as after an upload.
- The re-import uses the document's importer; a code archive is cut with the
  profile's `code_sources` at that moment.
- The document keeps its id and file name. Its new fragments get new `fragment_id`s;
  the deleted ones are never given again.
- A re-import that fails ends `failed` like any import, with no fragment.

## Delete
- Input: a project and a document id. Offered in the UI only, never over MCP.
- Refused, and nothing changes, when:
  - the document does not exist: `Document <id> not found`;
  - it is `importing`: `Document <file name> is importing`;
  - facts or relations cite its fragments:
    `Document <file name> has <n> facts: delete them first`, counted as in Re-import.
- Otherwise, in one transaction, the document, its fragments and its converted
  document are deleted; then its original file is removed from `files/` (a file
  already gone is fine).
- The document id and the `fragment_id`s of a deleted document are never given again
  in the project.
- If the file cannot be removed, the deletion stands and fails with
  `Document deleted, but its file could not be removed: <file name>`; the file name
  stays taken (see Upload) until the file is removed by hand.

## Concurrent changes
`core` is one process. Upload, re-import, deleting a document and deleting a project
take a lock per project, so a deletion never interleaves with an upload or a
re-import starting in the same project. Proposing facts takes it too (see facts.md).
Reads take no lock.

## Statuses
| Status      | Meaning                                                     |
|-------------|-------------------------------------------------------------|
| `importing` | Saved, conversion running                                   |
| `imported`  | Fragments stored                                            |
| `failed`    | No fragment stored; the error message says why              |

Error messages of a failed import:
- docling could not convert the file (damaged file, format not allowed...): docling's
  own message, several messages joined with `; `. When docling gives no message:
  `Conversion failed` if the task failed, `Conversion <docling status>` if the
  document was not converted;
- `ingest` refused the request (HTTP 4xx): `ingest answered <HTTP status code>`;
- `ingest` could not be reached, answered with a server error (HTTP 5xx), or lost the
  task: `Ingest service unavailable`;
- `code-ingest` refused the archive (HTTP 422): its message (see Code archives);
  another HTTP 4xx: `code-ingest answered <HTTP status code>`; unreachable, HTTP 5xx
  or an unreadable answer: `Code ingest service unavailable`;
- the original file is no longer in `files/`: `Original file missing`;
- the import went past the time limit: `Import timed out after <n> min`;
- `core` stopped during the import: `Import interrupted`. At startup, every document
  still `importing` in any project is marked failed this way.

A failed document keeps its file and its name: the same file name cannot be uploaded
again, but the document can be re-imported.

## Fragments
| Field       | Content                                                          |
|-------------|------------------------------------------------------------------|
| id          | The `fragment_id`, unique in the project and never given again   |
| document    | The document it comes from                                       |
| position    | Order in the document, from 0                                    |
| text        | docling's chunk text, starting with the heading path; for code, the header and the source lines |
| headings    | Heading path, outermost first (may be empty)                     |
| pages       | Page numbers, from 1; empty for formats without pages (HTML, code) |
| item_refs   | References of docling items (`#/texts/3`, `#/tables/0`...)       |
| language    | Code only: `python`, `sql`, `toml`, `text`; empty otherwise      |
| path        | Code only: the file path inside the archive                      |
| line_start, line_end | Code only: the lines of the file, from 1, inclusive     |

A table is written as triplets after the heading path: each cell as
`<row header>, <column header> = <cell>`, cells separated by `. `. A table longer than
the token limit is split into several fragments, all referencing it (`#/tables/<n>`).
A cell cut at the end of a fragment goes on at the start of the next one without its
headers; docling may also start a part with a stray `| - |` line.

## Reading fragments
- A document's page count is the highest page number of its fragments; 0 for formats
  without pages.
- Fragments are read in document order (position), optionally filtered:
  - by page: fragments whose pages contain that page;
  - by section: fragments whose heading path contains that exact heading, at any
    level;
  - both filters combine.
- A read is paginated with `offset` and `limit` (1 to 50, default 20) and gives the
  number of matching fragments and the offset of the next read.
- A read holds at most 100 000 characters of text; a longer fragment is returned
  alone and cut, marked truncated.
- Reading an unknown document fails with `Document <id> not found`.

## Searching fragments
- A full-text search looks for fragments of a project, or of one document, by the
  words of their text and of their heading path.
- Query syntax; no query can cause an error other than the one below:
  - words are runs of letters and digits; every other character separates words;
  - every word is required (AND), in any order;
  - `"two words"` is a phrase: the words in that order, next to each other (an
    unclosed quote runs to the end of the query; inside a phrase, `*` separates
    words);
  - a word directly followed by `*` is a prefix: `pénalit*` finds pénalité,
    pénalités;
  - `OR`, in capitals, between two words or phrases finds either; it binds tighter
    than AND (`visite lycée OR caserne` is `visite AND (lycée OR caserne)`). An `OR`
    with no word or phrase on one side is ignored; `or` in lower case is a word.
  - Case and accents are ignored: `delai`, `DÉLAI` and `délai` find the same
    fragments. No stemming: `délai` does not find `délais`.
- A query with no word left fails with `query: no word to search`.
- Searching in an unknown document fails with `Document <id> not found`.
- Hits are ranked by relevance (bm25, the heading path weighing twice the text);
  equal ranks follow the document order (document id, then position).
- Each hit gives the `fragment_id`, the document id and file name, the position,
  the heading path, the pages, the code location (language, path, lines) and a
  snippet.
- The snippet is at most 300 characters of the fragment text, whitespace runs made one
  space. It starts a little before the match followed by the most matches, matches
  are wrapped in `[` `]`, and `…` marks where the text is cut. A match is never cut.
  A fragment matching only by its heading path gives the start of its text.
- A search is paginated with `offset` and `limit` (1 to 50, default 20) and gives the
  number of hits and the offset of the next page (none after the last hit).
- Fragments can be read by their ids: 1 to 20 ids, returned in the order asked, with
  the same 100 000 character cap as a read. The fragments past the cap are left out
  and their ids returned, to be asked again; the first fragment is always returned,
  cut and marked truncated if longer. An unknown id fails with
  `Fragment <id> not found` and returns nothing; more than 20 ids, or none, fail with
  `fragment_ids: must hold 1 to 20 ids, got <n>`.
- A project without a database has no hit; searching never creates it.

## Outline
- The outline of a document lists each distinct heading path once, in order of first
  appearance, with the smallest page of its first fragment and its number of
  fragments. Fragments without heading are left out.
- The outline is read in pages with `offset` and `limit` (1 to 500, default 500); a
  page gives its entries, the number of entries in all and the offset of the next
  page (none after the last entry).

## Converted document
- The stored converted document is read as docling returned it (JSON text). A code
  archive, or a document imported before it was kept, has none: reading it fails with
  `No docling JSON: re-import the document`.
- Its size in bytes (UTF-8) can be known without reading it; a reader can set a
  limit, above which it fails with
  `Docling JSON too large to view (<n> MB): download it` (n with one decimal).
- The docling items of a fragment are found by following each of its `item_refs`, a
  JSON pointer such as `#/texts/3`, in the converted document. Each item gives its
  reference, docling's `label`, its pages (the `page_no` of its provenance, sorted,
  without duplicates) and its JSON. A reference that leads nowhere gives no label
  and no JSON.

Fragments, their search and the outline are served over MCP (see mcp.md); the
converted document is not.

## Storage
- `projects/<name>/db.sqlite`, tables `document`, `fragment` and `docling_document`
  (one converted document per imported document), and the tables of facts.
- The database is created with the project (projects.md), or on the first upload of a
  project created without it; never just to read.
- Schema versioned with `PRAGMA user_version` (ADR 0004). An older database is
  upgraded when it is opened, before foreign keys are enforced. Each migration takes
  the write lock and reads the version again under it, so two connections opening the
  database together apply it once. Version 2 adds `docling_document`; documents
  imported before have no converted document until they are re-imported. Versions 2
  and 3 rebuild `fragment` and `document` with AUTOINCREMENT, keeping their ids: an id
  is never given again. Version 4 adds the durations to `document`
  (`waited_seconds`, `converted_seconds`, empty until imported). Version 5 adds the
  full-text index `fragment_fts` (SQLite FTS5, ADR 0008) over the `text` and
  `headings` of `fragment`, tokenizer `unicode61 remove_diacritics 2`, filled with the
  fragments already stored; triggers update it whenever fragments are inserted or
  deleted (import, re-import, document deletion). Version 6 adds the tables of facts
  (`project_profile`, `run`, `entity`, `fact`, `relation`, see facts.md); documents and
  fragments are left as they are. Version 9 adds the counter `graph_source_version`
  and the triggers bumping it (graph.md, Rebuild). Version 10 adds
  `document.importer` (`docling` for every existing document), the archive counts
  `file_count`, `error_count`, `skipped_count` (empty for docling documents), and
  `language`, `path`, `line_start`, `line_end` to `fragment` (empty for existing
  fragments).
- A database newer than `core` is refused with
  `<path> has schema version <n>; this core knows up to <m>`. As every project
  database is opened at startup (see Statuses), `core` then does not start.
