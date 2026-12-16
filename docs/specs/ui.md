# Spec: UI

The web user interface of `core`, built with NiceGUI. It is where a person manages
projects, their documents, and reviews extracted facts.

## Hosting
- NiceGUI runs inside the FastAPI app of `core`, attached with `ui.run_with(app)`.
  It is not started as a separate server.
- The FastAPI app has a lifespan; NiceGUI is attached after the app and its lifespan
  are created.
- `core` runs with uvicorn (`factweave.main:build_app`, factory mode) and listens on
  port 9000 (http://localhost:9000 with docker compose).
- The UI is shown in French (default) or English, see Language. The texts this spec
  quotes are the English ones.

## Layout
Every page shares:
- a header with the application name `factweave`, linking to the home page, a
  `Tools` link to `/tools` and the language combo box (see Language);
- a content area, routed in the browser (`/`, `/projects/<name>`,
  `/projects/<name>/documents/<id>`, `/projects/<name>/facts`, `/projects/<name>/alerts`,
  `/projects/<name>/graph`, `/profiles/<name>` and `/tools`).

Every project page (project, document, facts, alerts and graph pages) shows, at its
top, the project's profile: `Profile` then `<profile> v<version>`, a link to the
profile page (`/profiles/<profile>`); or `Profile No profile yet` while the project is
bound to none.

## Language
Rules from ADR 0011.

- The header holds a combo box with `Français` and `English`, each name written in
  its own language. French is selected when a page opens.
- The choice holds for the browser tab only and is not remembered: a reload or a new
  tab shows French. Two tabs choose separately.
- Choosing a language redraws the header and the current page in place, at the same
  URL, without a full reload. The page state (filters, pagination, open panel, query
  box) may reset.
- Texts come from two catalogues, `src/factweave/infrastructure/web/i18n/en.json`
  (the reference) and `fr.json`, with the same keys and placeholders.
  - A key missing from `fr.json` shows the English text.
  - Counts take the singular or plural form of their language: French uses the
    singular for 0 and 1 (`0 alerte`), English for 1 only (`0 alerts`).
  - At startup, core stops with a message naming the file and the key when a
    catalogue is malformed, or when `fr.json` holds a key or placeholders `en.json`
    lacks.
- Translated:
  - every fixed text: titles, buttons, labels, placeholders, menus, tabs, dialogs,
    notifications, empty states, counts, pagination ranges, durations and import
    stages;
  - the displayed fact, document and agreement statuses and alert severities. Their
    values and the test markers (`status-imported`, `severity-error`) do not change;
  - the titles of the Graph examples. Their queries do not change;
  - the errors the pages show, from the error's class, reason and parameters (never
    by parsing its English message). An error the catalogues do not know shows its
    English message, and messages coming from Grafeo are shown after a translated
    prefix.
- Kept as stored, in both languages:
  - entity types, attributes, relation types, check ids and the graph labels
    (`Entity`, `Document`, `Fragment`, `Alert`);
  - document texts, extracted values, `raw_text`, alert messages, review notes and
    import errors;
  - on the Tools page, the tool names, descriptions, schemas and JSON responses;
  - dates, in ISO format (`2026-12-15 10:04`).
- MCP, logs and stored data do not depend on the chosen language.

## Home page (`/`)

### Project list
- Under the title `Projects`.
- Shows the projects found in `PROJECTS_DIR`: one entry per sub-folder, sorted
  alphabetically by name. Each entry is a link to the project page.
- When there is no project, shows the message `No project yet.`.

### Create a project
- A text field `Project name`, a required select `Profile` and a `Create` button.
  Pressing Enter in the field submits too.
- The select lists the loaded profiles, sorted by name, each shown as
  `<name> — <description>`. Nothing is selected when the page opens.
- On submit without a profile, nothing is created and the select shows the error
  `Choose a profile`.
- On submit with a valid name, the project is created bound to the profile (see
  projects.md): the list
  is refreshed and shows the new project, the field is cleared, its error removed,
  and a notification `Project <name> created` is shown.
- A valid name contains only lowercase letters, digits and `-`, and is not empty.
- On an invalid name, nothing is created and the field shows the error
  `Use only lowercase letters, digits and -`.
- On a name that already exists, nothing is created and the field shows the error
  `Project <name> already exists`.

## Project page (`/projects/<name>`)
- A link `← Projects` back to the home page, then the project name as title, a `Facts`
  link to `/projects/<name>/facts`, a `Graph` link to `/projects/<name>/graph`, and a
  `Delete project` button.
- An unknown project shows `Project <name> not found`.

### Profile
- Under the title, the project's profile (see Layout) and a select `Profile` listing
  the loaded profiles like the home page, set to the project's profile (empty while it
  has none).
- While the project has no entity, choosing a profile binds the project to it (see
  projects.md, Profile of a project), shows the notification `Profile <name> chosen`
  and redraws the section.
- Once the project has an entity, the select is disabled and followed by the reason
  `Project <name> has <n> entities: its profile cannot change`.

### Delete project
- `Delete project` opens a dialog `Delete project <name>?` saying that its documents,
  fragments and files are deleted for good, with a `Project name` field, `Cancel` and
  `Delete`. `Delete` is enabled only when the field holds exactly the project name.
- `Cancel`, or closing the dialog, changes nothing.
- On `Delete` (see projects.md, Delete a project): the page goes to the home page with
  the notification `Project <name> deleted`. A refusal (`... has a document
  importing`, `... not found`) is shown as a notification and the page stays.
- Another page left open on the project shows `Project <name> not found` when it is
  reloaded.

### Document list
- One row per document, in import order: file name, status (`importing`,
  `imported`, `failed`), `<n> fragment(s)` when imported, followed by
  ` · <conversion duration>` when the document has durations (see documents.md,
  Durations), the error message when failed. The file name of an `imported` document
  links to its document page.
- After `importing`, the stage of the import when `core` knows it (see documents.md,
  Progress): `sending`, `waiting (position <n>) · <elapsed>` (`waiting · <elapsed>`
  without position), `converting · <elapsed>`, `storing`.
- Durations are written `<s> s` under a minute, `<m> min <s> s` under an hour,
  `<h> h <m> min` beyond.
- A `Re-import` button on each `imported` or `failed` document (see documents.md,
  Re-import). Pressing it shows the document `importing` at once; the import runs in
  the background, like an upload. An error (document already importing, gone, or with
  cited fragments) is shown as a notification.
- A `Delete` button on each document that is not `importing`. It opens a dialog
  `Delete <file name>?` saying that its fragments and converted document are deleted
  too, with `Cancel` and `Delete`. `Cancel`, or closing the dialog, changes nothing.
  On `Delete` (see documents.md, Delete), the row disappears and the notification
  `Document <file name> deleted` is shown; a refusal is shown as a notification, and
  a file that could not be removed as a warning notification. A document page left
  open on it shows `Document <id> not found` when reloaded.
- Deletions run off the NiceGUI event loop.
- With no document, shows `No document yet.`.
- The list refreshes by itself every second when a row changes (a status, a count,
  a stage or its elapsed time), in every open page.

### Upload
- Under the title `Import documents`, an upload control `Add documents` that takes
  several files at once, from the file picker (multi-selection) or by dropping them on
  it. The upload starts as soon as files are chosen.
- The browser sends each file on its own request; `core` uploads them one by one, in
  the order they reach it (see documents.md, Upload), so a batch adds its rows in that
  order. Files are independent: a refused file does not stop the others.
- Each refused file shows one line under the control, naming the file:
  `Document <file name> already exists` (also for the second of two files with the
  same name, or a file picked twice), `Invalid file name: <file name>`,
  `<file name>: File larger than <n> MB`. The browser refuses a file larger than
  `MAX_UPLOAD_MB` before sending it, with the same line; the other files are sent.
- A new pick clears the lines of the previous one.
- The control is cleared once every file of the batch has been sent.
- An accepted file appears at once as `importing`; its import runs in the background
  and never blocks the UI: other pages stay usable, and leaving the page does not stop
  the import. The imports of a batch run concurrently, each with its own stage and
  time limit (see documents.md, Progress and Time limit).

## Document page (`/projects/<name>/documents/<id>`)
- A link `← <project>` back to the project page.
- An optional `fragment=<id>` query parameter opens the page of fragments starting at
  that fragment when it belongs to the document, with its card highlighted; `Previous`
  then steps back by 20 fragments.
- An unknown project shows `Project <name> not found`; an unknown or invalid
  document id shows `Document <id> not found`.
- Header: the file name as title, then `<n> fragment(s)`, followed by `· <n> page(s)`
  when the document has pages, then `· converted in <duration>` when it has durations,
  with `, waited <duration>` when the wait is 1 s or more.
- A document not `imported` shows its status and its error message, and nothing else.

### Docling JSON
- `View docling JSON` opens a full-screen dialog with a read-only JSON editor (tree
  view) on the whole converted document. The JSON is read and sent to the browser
  only when the button is pressed. Above 10 MB (UTF-8), the dialog shows
  `Docling JSON too large to view (<n> MB): download it` instead.
- `Download docling JSON` downloads it as `<file name>.docling.json`.
- For a document without converted document (imported before it was kept), both show
  `No docling JSON: re-import the document`.

### Outline
- On the left: `All fragments`, then one entry per heading path of the outline (see
  documents.md, Outline), indented by depth, as `<last heading> (<n>)`.
- Clicking an entry shows the fragments whose heading path contains its last heading,
  from the first one; `All fragments` shows every fragment. The selected entry is
  highlighted; `All fragments` is selected when the page opens.

### Fragments
- A `Page` number field filters the fragments on that page, combined with the
  outline entry; it is hidden when the document has no pages.
- 20 fragments at a time, with `Previous`, `Next` and the counter
  `<first>–<last> of <total>` (`0–0 of 0` when none matches). `Previous` is disabled
  on the first fragments, `Next` on the last ones. A page can hold fewer than 20
  fragments when the text cap of a read is reached (see documents.md).
- Each fragment shows `#<fragment_id>`, its heading path joined with ` > `,
  `p. <pages>`, a `truncated` badge when its text is cut, and its text.
- A `Rendered` / `Source` switch above the fragments, on `Rendered` when the page
  opens. Switching keeps the filters and the fragments shown.
  - `Rendered`: the text is rendered as Markdown (docling writes bold, italics, lists
    and links in Markdown; tables come as triplets, see documents.md). Every line break is kept; a number starting a line
    (`3. `, `3) `) is shown as written, never as a list renumbered from 1; tables,
    bullet lists and text are separated so a table right under a line still renders
    as a table. HTML in the text is sanitised by the browser before display, never
    run.
  - `Source`: the stored text as plain text, line breaks kept: what the AI client
    reads.
- A closed `Docling items` panel under each fragment. Opened, it shows each item of
  the fragment as `<ref> · <label> · p. <pages>` with the item's JSON in a read-only
  JSON editor; a reference missing from the converted document shows
  `not found in docling JSON` and no editor. Without converted document, the panel
  shows `No docling JSON: re-import the document`.
- Reading the converted document never runs on the NiceGUI event loop.

## Facts page (`/projects/<name>/facts`)
Human validation of the facts proposed over MCP (ADR 0001).
- A link `← <project>` back to the project page, then `Facts of <project>` as title,
  an `Alerts` link to `/projects/<name>/alerts` and a `Run checks` button.
- An unknown project shows `Project <name> not found`.
- An optional `entities=<id>,<id>` query parameter (from an alert's `Facts involved`)
  shows only those entities, with `Entities <ids>` and a `Show all` button that drops
  this filter; the other filters combine with it.

### Run checks
- `Run checks` runs the checks of the project (checks.md) off the NiceGUI event loop,
  the button disabled meanwhile, then notifies
  `Checks run: <n> error(s), <n> warning(s), <n> info` (open alerts after the run) and
  redraws the entities. A failure (`Profile <name> not found`) is a notification.
- An entity cited by open alerts shows a badge `<n> alert` / `<n> alerts` next to its
  run, linking to the Alerts page.
- A banner `An MCP run wrote new facts since the page was opened.` with a `Refresh`
  button appears when a newer run is written after the page opens (polled every 5 s).

### Types and filters
- Left column: `All types`, then each entity type present in the project in review
  order (`issue` first, then profile order, then unknown types), with counts
  `proposed / validated / rejected`. Clicking an entry filters by that type.
- Combined filters: `Status` (`All statuses`, `proposed`, `validated`, `rejected`),
  `Run` (`All runs`, or a run with its id, timestamp and client name), `Document`
  (`All documents`, or an `imported` document), `Conflicts only`, and `Search labels
  and values` (debounced text search ignoring case and accents).
- 20 entities per page in review order (see facts.md, Listing), with `Previous`,
  `<first>–<last> of <total>` and `Next`. Shows `No fact yet.` when the project has
  no run, or `No entity matches the filters.` when nothing matches.

### Entity cards and actions
- Each entity card shows its label, type badge, status badge, `run <id>`, and (when not
  `rejected`) `Validate all` and `Reject entity`.
- Each attribute lists its name, agreement badge (`single`, `confirmed`, `conflict`,
  `many`), distinct values with unit (and `Choose this value` when in `conflict`), and
  each fact row: status badge, source button `<file_name> #<fragment_id>`, raw text,
  `run <id>`, review note if any, and `Validate` / `Reject` (when `proposed`) or
  `Undo` (when reviewed).
- Each relation the entity is the source of shows `<type> → <target_label>`, status
  badge, `#<fragment_id> · run <id>`, review note if any, and `Validate` / `Reject` or
  `Undo`.
- Rejecting a fact, relation or entity via button opens a dialog with `Note (optional)`,
  `Cancel` and `Reject`.
- Actions run off the NiceGUI event loop.

### Source panel
- Clicking a fact's source button selects the fact and opens a side panel (shared with
  the Alerts page) showing the
  document name, `Close`, `#<fragment_id>`, `p. <pages>`, headings, the fragment text
  with the raw text highlighted (exact match first, else ignoring case and runs of
  whitespace; `Raw text not found in the fragment` when missing), and `Open in the
  document` linking to `/projects/<name>/documents/<id>?fragment=<fragment_id>`.

### Keyboard
Outside `input`, `select` and `textarea` fields:
- `j` / `k`: move selection to the next / previous fact (crossing pages when needed);
- `v`: validate the selected `proposed` fact;
- `r`: reject the selected `proposed` fact without opening the note dialog.
- Pressing `v` or `r` on a fact already reviewed notifies to undo it first.

## Alerts page (`/projects/<name>/alerts`)
What the checks found (checks.md); dismissing an alert happens only here (never over
MCP).
- A link `← <project>` back to the project page, then `Alerts of <project>` as title,
  a `Facts` link to the Facts page and a `Run checks` button (same behaviour as on the
  Facts page; the list goes back to its first alerts).
- An unknown project shows `Project <name> not found`.
- Under the title: `<n> error(s) · <n> warning(s) · <n> info · <n> dismissed`, a
  `Show dismissed` checkbox (off when the page opens), and `Previous`,
  `<first>–<last> of <total>`, `Next` over 50 alerts at a time.
- Alerts come grouped by severity, `error (<n>)`, `warning (<n>)`, `info (<n>)`, most
  severe first (empty groups are not shown), then by id. With none:
  `No open alert. Run the checks to compare the facts.`
- Each alert shows its severity badge, its check id, a `dismissed` badge when
  dismissed, its message, `<n> of <m> facts still proposed` when some are, the
  dismissal note (`Note: <note>`) if any, one source button `<file_name> #<fragment_id>`
  per fact opening the source panel of the Facts page (raw text highlighted), and a
  link `Facts involved` to `/projects/<name>/facts?entities=<entity ids>`.
- `Dismiss` (open alert) opens a dialog `Dismiss alert <id>?` with `Note (optional)`,
  `Cancel` and `Dismiss`; `Cancel` or closing changes nothing. `Undo` (dismissed alert)
  makes it open again and clears the note. A refusal is shown as a notification.
- Actions run off the NiceGUI event loop.

## Graph page (`/projects/<name>/graph`)
The project as a graph (graph.md), filtered, with a query box. Every graph read runs
off the NiceGUI event loop, with a spinner next to the title: it may rebuild the graph
first. A failed rebuild shows `Graph rebuild failed: <reason>`.
- A link `← <project>` back to the project page, then `Graph of <project>` as title,
  `Rebuilt <date time> · <n> nodes · <n> edges`, and `Facts` and `Alerts` links.
- An unknown project shows `Project <name> not found`.

### Filters (left)
- `Entity types`: one checkbox per entity type present in the graph, then `Alert`
  (open alerts). Only `issue` and `Alert` are checked when the page opens.
- `Status`: `proposed` and `validated`, both checked.
- `Only with alerts or conflicts`: keeps the entities an open alert flags or with an
  attribute in conflict.
- `Show fragments and documents` (off): adds the fragments cited by the entities
  shown, and their documents.
- `Around the selected node`: `whole graph` (default), `1 step`, `2 steps` or
  `3 steps`: keeps the nodes at most that many edges away from the selected node,
  among those the other filters keep.
- Every change redraws the view.

### View (centre)
- A force-directed graph (ECharts, series `graph`): one colour per entity type, and
  for `Alert`, `Fragment` and `Document`, with a legend; nodes are captioned with
  their label (file name for a document, check id for an alert, `#<id>` for a
  fragment); edges are arrows whose type shows on hover. Only the edges between nodes
  shown are drawn.
- With no node: `No node matches the filters.` Above 300 nodes, nothing is drawn and
  the page says `<n> nodes match: more than 300. Filter first.`

### Node panel (right)
Clicking a node selects it (centre of `Around the selected node`) and opens a panel:
its caption, kind and `Close`;
- for an entity: its status, then each attribute with its values, each value with one
  source button `<file_name> #<fragment_id>` per fact opening the source panel (as on
  the Facts page), and a link `Open in the Facts page` to
  `/projects/<name>/facts?entities=<id>`;
- for another node: its properties; for a fragment, `Open the fragment` opens it in
  the source panel;
- `Alerts`: `<severity> · <message>` for each open alert flagging it.

### Query box (bottom)
- `Query (Cypher)`: a text area, `Examples` (a menu of the 5 example queries of
  graph.md, choosing one fills the text area) and `Run`.
- The result shows `<n> row(s)`, `(truncated)` when cut at 100 rows, and a table of
  the columns: a node as `(:<labels>) <caption>`, an edge as
  `[:<type>] <source key> → <target key>`, lists in `[...]`.
- When the result holds nodes, `Show in the view` draws exactly those nodes (and the
  ends of its edges) with the edges between them; `Back to the filters` returns to the
  filtered view.
- An error shows its message under the text area: `The graph is read-only: writes are
  refused` for a write, `Query refused by the graph engine: ` followed by Grafeo's
  message otherwise. Over MCP the same errors keep their English message
  (`graph_query is read-only`, see mcp.md).

## Profile page (`/profiles/<name>`)
- A link `← Projects` back to the home page, then `<name> v<version>` as title and the
  profile's description.
- Read only, in file order:
  - `Method`: the extraction rules, numbered (`No extraction rule.` when there is
    none);
  - `<n> entity types`: each with its name, description and a table of its attributes
    (`Attribute`, `Type` with the vocabulary of an enum and `many` when marked,
    `Required`);
  - `<n> relation types`: `<sources> —<RELATION>→ <target>`, several sources joined by
    ` | `;
  - `<n> checks`: id, severity, description, and `implemented` or `not implemented`
    (checks.md, Checks of a profile).
- An unknown profile shows `Profile <name> not found`.

## Tools page (`/tools`)
A Swagger-like explorer over the MCP tools exposed by `core`, running every call
through an in-memory MCP client session (`factweave-explorer`) with no AI involved
(ADR 0001).
- Left sidebar: every tool returned by `MCPServer.list_tools()`, with a `read-only` or
  `writes` badge from its annotations.
- Right workspace for the selected tool:
  - tool name, `read-only` / `writes` badge, exact tool description, and a write warning
    when the tool is not read-only: for `facts_propose`, that it writes a real run and
    proposed facts (review stays on the Facts page); for `checks_run`, that it replaces
    the project's alerts and never writes facts (dismissing stays on the Alerts page);
  - arguments in `Form` mode (fields generated from `input_schema`, with existing
    project names offered for `project`) or `JSON` mode (raw JSON arguments);
  - `Execute` runs the call without blocking the NiceGUI event loop and displays `OK` or
    `Error`, the duration in ms, and the structured JSON tree (or error text);
  - a closed `Schemas` panel showing `input_schema` and `output_schema`.

## Configuration
- `PROJECTS_DIR` (default `./projects`), `MAX_UPLOAD_MB` (default `100`) and
  `IMPORT_TIMEOUT_MIN` (default `30`): see configuration.md.
