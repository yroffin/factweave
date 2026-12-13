# ADR 0006: Bounded fragments: hybrid chunker, table triplets, ingest image with tokenizer

Status: accepted (2026-12-13). Amends ADR 0001 on one point: `ingest` is built from
the official docling-serve image instead of using it as is.

## Context
Fragments are the units facts cite and the AI client reads over MCP. docling's
hierarchical chunker makes one fragment per table whatever its size: in the sample
tender, the whole Instructions to Bidders table was one fragment of more than
100 000 characters, cut by `fragments_read`, so its end could not be read over MCP and
a fact citing it would point to a whole section.

Measured on the sample tender docx (docling-serve v1.42):
- hybrid chunker, 2 000 tokens, peers not merged: largest fragment 15 563 characters
  with Markdown tables, 6 866 with table triplets; median about 420 characters, as
  with the hierarchical chunker;
- with peers merged (docling's default): median 5 778 characters, too coarse to cite;
- Markdown tables split by the hybrid chunker lose their columns when a header row
  spans all columns (7 of the 14 split tables, the Instructions to Bidders and the Data
  Sheet among them): cells are written column by column, so an article title and its
  text end up in different fragments. Triplets keep each cell with its row and column
  headers.

The hybrid chunker needs the tokenizer `sentence-transformers/all-MiniLM-L6-v2`. The
official docling-serve image does not contain it: docling-serve downloads it from
Hugging Face on first use and loses it when the container is recreated.

## Decision
- Import uses docling-serve's hybrid chunker with `chunking_max_tokens=2000` and
  `chunking_merge_peers=false`.
- Tables are written as triplets (`chunking_use_markdown_tables=false`), replacing
  the Markdown tables chosen in change 0004.
- `ingest` is built by compose from `ingest/Dockerfile`: the official, pinned
  docling-serve image, plus the tokenizer downloaded at build time, plus
  `HF_HUB_OFFLINE=1` so that it never downloads anything at runtime. It stays
  stateless and keeps the official image's behaviour otherwise.

## Consequences
- No fragment is cut by MCP in the sample tender; the 100 000 character cap of
  `fragments_read` stays as a safety net.
- A cell cut at the end of a fragment goes on in the next one without its headers.
- Tables are less readable in the UI than in Markdown, but every cell says what it
  belongs to, which matters more for citing.
- `docker compose build ingest` is needed after a docling-serve upgrade; building
  needs access to Hugging Face, running does not.
- Documents imported before keep their fragments until they are re-imported; their
  `fragment_id`s then change.
- Rejected: keeping the official image and downloading on first use (needs Internet
  from `ingest`, again after each recreation); mounting a Hugging Face cache volume
  (could hide the models baked in the image); reading the rest of a truncated fragment
  (a fragment that large stays an imprecise unit to cite).
