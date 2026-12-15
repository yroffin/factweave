# ADR 0011: Translated user interface (French and English)

Status: accepted (2026-12-15)

Amends ADR 0001 on one point: "Everything in the codebase is in English".

## Context
The person who reviews the facts reads French tenders and works in French. ADR 0001
put the whole codebase in English, the UI included, so that code, data model, MCP
tools and docs share one language. The UI is the only part a person reads all day:
showing it in French helps, and none of the reasons behind ADR 0001 apply to the
words on screen. The code, the MCP server and the data model must stay in English.

## Decision
- The UI is shown in French or English, chosen per browser tab from a combo box in
  the header. French is the default. The choice is not remembered for now: a new
  tab or a reload shows French.
- Each UI text is looked up by key in one catalogue per language, JSON files under
  `src/factweave/infrastructure/web/i18n/` (`en.json`, `fr.json`). English is the
  reference: a key missing from `fr.json` shows the English text. Placeholders use
  `str.format` names (`{project}`); plural texts hold `one` and `other` forms, with the
  French rule (0 and 1 take `one`) and the English rule (only 1 takes `one`).
- Only the UI is translated. These stay in English:
  - code, identifiers, tables, comments, docs, specs, ADRs, log messages;
  - MCP tools, their descriptions, inputs, outputs and error messages;
  - profile identifiers (entity types, attributes, relation types, check ids) and
    graph labels (`Entity`, `Document`, `Fragment`, `Alert`), which people also type
    in queries;
  - stored data: analysed documents, extracted values, alert messages, import
    errors, and messages from Docling or Grafeo.
- Domain and application errors keep their English message, which MCP returns as
  it is. Each error also carries its parameters as attributes, plus a reason when
  one class covers several cases. The UI translates an error from its class, reason
  and parameters, never by parsing its message. An error the catalogue does not
  know is shown with its English message.
- No i18n library: a small translator in `infrastructure/web` reads the JSON files
  at startup. Text needs are simple (no gender, dates in ISO format), and this adds
  no dependency.

## Consequences
- Every new UI text adds one key to both catalogues. A test checks that the
  catalogues hold the same keys and placeholders, and that every key the code uses
  exists.
- Domain errors gain attributes, but keep their English messages: MCP clients and
  existing tests see no change.
- The UI mixes languages where the data is English: entity types, attributes,
  check ids and alert messages stay as stored.
- Rejected alternatives:
  - gettext or Babel: an extra toolchain (`.po`/`.mo` files, extraction step) for
    about 250 texts;
  - translating by matching English messages: brittle, and it breaks as soon as a
    message is reworded;
  - remembering the language in a cookie or in user storage: left out for now, it
    can be added without changing the catalogues.
