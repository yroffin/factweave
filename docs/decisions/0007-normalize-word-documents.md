# ADR 0007: Normalize Word documents in core before docling

Status: accepted (2026-12-13).

## Context
Fragments must keep what a reader sees: the clause numbers that facts and analyses
quote ("IS 11.1"), and a heading path that places each fragment in the document.
docling's Word backend (docling-serve v1.42) loses both on the sample tender, an AFD
works template:
- the Instructions to Bidders are a borderless two-column layout table (article title
  left, clauses right); docling reads it as a table, the chunker writes it as triplets
  with no heading path;
- clauses are numbered by their styles (`%1`, `%1.%2`); the article title sits alone
  in a cell, which docling does not take for a heading, so it never counts level 1 and
  numbers the 118 clauses 1 to 118;
- part and section titles use custom styles with no outline level; docling labels
  them as plain text, so every fragment from Section IV onwards stayed under the last
  heading of Section III.
No docling option changes this. The document itself says which styles are headings:
its tables of contents.

## Decision
`core` rewrites a copy of every `.docx` before sending it to `ingest`, in the
infrastructure layer, with the Python standard library only (`zipfile`,
`xml.etree.ElementTree`; Expat refuses entity expansion attacks, no external entity is
fetched). Rules, in the documents spec:
1. headings and their levels come from the TOC fields (entries, `\t`, `\o`, `\b`
   scopes); heading-named styles a TOC scope does not list become body text;
2. style numbering and heading numbering are written as text, the way Word displays
   them, and switched off;
3. borderless tables holding headings are unwrapped.
The original file in `files/` is never changed; the converted document and fragments
come from the normalized copy. A file that cannot be read is sent unchanged.

## Alternatives rejected
- **Convert every docx to PDF in `ingest` (LibreOffice) and use docling's PDF
  pipeline**: numbering would become text and headings would be inferred from the
  layout, but the image grows a lot, imports get slower, docx tables lose the
  structure docling reads natively, and headings become a guess from fonts.
- **Wait for docling upstream**: no control over when, and fragments of the documents
  imported meanwhile stay wrong.
- **Post-process docling's output in core**: the numbers are already lost in docling's
  JSON, and the IS are a table there; rebuilding the structure would mean redoing the
  chunking.

## Consequences
- The sample tender's fragments read "11.1 L'Offre comprendra..." under
  "PREMIERE PARTIE > Section I > C. Préparation des Offres > 11 Documents constitutifs
  de l'Offre"; no IS fragment is written as triplets; there are more, smaller fragments
  (about 2 100, median about 350 characters) because each clause is now its own unit.
- The rules are heuristics built on Word conventions (TOCs, style numbering, layout
  tables). A document without TOC keeps docling's own headings; a document whose TOCs
  are stale or misleading can get wrong levels. The normalized copy is not stored: a
  re-import computes it again.
- Documents imported before keep their fragments until re-imported.
