# Spec: Documents

A document is a file imported into a project. `core` stores the original file, has it
converted and cut into fragments by the `ingest` service (docling-serve), and stores
the document and its fragments in the project's database. Fragments are the units
that facts cite, through their `fragment_id`.

## Upload
- Input: a project, a file name and the file content.
- Every format docling-serve accepts can be uploaded; `core` keeps no list of formats.
  A format docling refuses ends as a failed import (see Statuses).
- Only the base name of the file name is kept (`../x/rc.pdf` and `C:\x\rc.pdf` give
  `rc.pdf`). An empty name, `.`, `..`, a name with control characters or longer than
  255 bytes is refused with `Invalid file name: '<file name>'`.
- A file larger than `MAX_UPLOAD_MB` (1 MB = 1024 × 1024 bytes) is refused with
  `File larger than <n> MB`.
- A file name already used in the project, by a document or by a file in `files/`,
  is refused with `Document <file name> already exists`.
- A refused upload writes nothing.
- Otherwise the file is saved as `projects/<name>/files/<file name>`, the document is
  recorded with status `importing`, and the import starts in the background.

## Import
- The file is sent to docling-serve's hierarchical chunker through its async
  endpoints (`/v1/chunk/hierarchical/file/async`, then `/v1/status/poll/{task_id}`
  every second, then `/v1/result/{task_id}`).
- Each chunk becomes one fragment, in docling's order.
- The fragments and the `imported` status are stored in one transaction.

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
- `core` stopped during the import: `Import interrupted`. At startup, every document
  still `importing` in any project is marked failed this way.

A failed document keeps its file and its name: the same file name cannot be uploaded
again (no delete or re-import yet).

## Fragments
| Field       | Content                                                          |
|-------------|------------------------------------------------------------------|
| id          | The `fragment_id`, unique in the project                         |
| document    | The document it comes from                                       |
| position    | Order in the document, from 0                                    |
| text        | docling's chunk text; it starts with the heading path            |
| headings    | Heading path, outermost first (may be empty)                     |
| pages       | Page numbers, from 1; empty for formats without pages (HTML...)  |
| item_refs   | References of docling items (`#/texts/3`, `#/tables/0`...)       |

docling serialises a table as one line of text per fragment; the result can lose
header cells.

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

## Outline
- The outline of a document lists each distinct heading path once, in order of first
  appearance, with the smallest page of its first fragment and its number of
  fragments. Fragments without heading are left out.

These reads are served over MCP (see mcp.md).

## Storage
- `projects/<name>/db.sqlite`, tables `document` and `fragment`.
- The database is created on the first upload of the project, never just to read.
- Schema versioned with `PRAGMA user_version` (ADR 0004). An older database is
  upgraded when it is opened.
- A database newer than `core` is refused with
  `<path> has schema version <n>; this core knows up to <m>`. As every project
  database is opened at startup (see Statuses), `core` then does not start.
