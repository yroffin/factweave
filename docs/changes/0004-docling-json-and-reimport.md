# Change 0004: Docling JSON, better chunks, re-import

Status: current

## Goal
Keep the full document docling produces (DoclingDocument JSON) next to the fragments,
so later changes can show where each fragment comes from (0005) and read tables and
figures. Improve the fragments of tables and the headings of PDFs. Let a person
re-import a document.

## Scope
- Import asks docling-serve, on the same call as today, for:
  - `include_converted_doc=true`: the converted document (DoclingDocument JSON) comes
    back with the chunks;
  - `chunking_use_markdown_tables=true`: a table is written in Markdown in its
    fragments, with its header row;
  - `convert_do_pdf_heading_hierarchy=true`: docling infers the heading levels of PDF
    files (numbering, bookmarks, styles), so heading paths and the outline improve.
- The JSON is stored in the project's SQLite, table `docling_document`
  (`document_id`, `json`), one row per imported document, through migration 2
  (ADR 0004). It is stored as docling returns it; images stay placeholders
  (default `image_export_mode`).
- The fragments, the JSON and the `imported` status are stored in one transaction.
- Re-import: a `Re-import` action on each `imported` or `failed` document of the
  project page. It sets the document back to `importing` and deletes its fragments and
  its JSON in one transaction, then imports the file kept in `files/` again, in the
  background, as an upload does. The document keeps its id and file name; its
  fragments get new ids.
- Specs: the import options, the JSON and re-import replace the line "a failed
  document cannot be uploaded again (no delete or re-import yet)".

Out of scope: showing fragments or JSON in the UI (change 0005), MCP tools on the JSON
(`figure_read`), figure images, other docling options, deleting a document, re-import
over MCP, keeping old fragments when a re-import fails.

## Acceptance criteria
1. The import request sends `include_converted_doc=true`,
   `chunking_use_markdown_tables=true` and `convert_do_pdf_heading_hierarchy=true`.
2. After an import, `docling_document` holds one row for the document whose JSON
   equals the converted document returned by docling-serve.
3. A table fragment holds the table in Markdown, header row included (recorded
   docling-serve response of a document with a table).
4. If storing the fragments or the JSON fails, nothing is stored and the document is
   not `imported`.
5. A database at schema version 1 is upgraded to version 2 when opened: documents and
   fragments are kept, documents imported before have no JSON and are still listed
   and read.
6. The project page shows `Re-import` on `imported` and `failed` documents, not on
   `importing` ones.
7. Re-importing an `imported` document shows it `importing`, then `imported` with the
   new fragments; its old fragments and JSON are gone; its id and file name are
   unchanged.
8. A re-import that docling cannot convert ends `failed` with docling's message, with
   no fragment and no JSON.
9. Re-importing a document whose file is no longer in `files/` ends `failed` with
   `Original file missing`.
10. While a re-import runs, the UI stays responsive.
11. Use cases are tested with in-memory fakes; the docling-serve client against
    responses recorded from the real `ingest` service.
12. `ruff check`, `ruff format --check`, `mypy`, `lint-imports` and `pytest` pass.

## Specs to update
- docs/specs/documents.md: import options, the docling JSON, re-import, migration 2.
- docs/specs/ui.md: the `Re-import` action.
- docs/specs/mcp.md: nothing (the tools are unchanged; a re-imported document has new
  `fragment_id`s).
