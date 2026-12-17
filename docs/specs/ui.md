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
  `/projects/<name>/documents`, `/projects/<name>/documents/<id>`,
  `/projects/<name>/facts`, `/projects/<name>/alerts`, `/projects/<name>/graph`,
  `/profiles/<name>` and `/tools`).

### Project header
Every project page (overview, documents, document, review, alerts and graph) starts
with the same header:
- a breadcrumb `Projects › <project>`, each part a link (home page, project overview);
- the project name as title, then its profile: `Profile` then `<profile> v<version>`,
  a link to the profile page (`/profiles/<profile>`), or `Profile No profile yet`
  while the project is bound to none;
- the tabs `Overview` (`/projects/<name>`), `Documents` (`/projects/<name>/documents`),
  `To review (<n>)` (`/projects/<name>/facts`), `Alerts (<n>)`
  (`/projects/<name>/alerts`) and `Graph` (`/projects/<name>/graph`). The count of
  `To review` is the entities `proposed` (the sum of the `<n> to review` of the type
  sections of the Review page), the count of `Alerts` the open
  alerts; a count of 0 is not shown. The current tab is underlined; a document page
  underlines `Documents`. The counts are read again when the page refreshes its own
  data (document list, review actions, checks run), never on a timer of their own;
- a `Project settings` button (gear) at the right of the tabs, see Project settings.

An unknown project shows the breadcrumb `Projects` alone and
`Project <name> not found`.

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
    (`Entity`, `Document`, `Fragment`, `Alert`). Entity types, attributes, relation
    types and issue kinds are displayed with `_` replaced by a space
    (`service level`), the stored name in a tooltip; the Review page shows the
    `issue` type as `Findings`. Graph legends, query results and the Tools page show
    the stored names;
  - document texts, extracted values, `raw_text`, alert messages, review notes and
    import errors;
  - on the Tools page, the tool names, descriptions, schemas and JSON responses;
  - dates, in ISO format (`2026-12-15 10:04`).
- MCP, logs and stored data do not depend on the chosen language.

## Home page (`/`)

### Project list
- Under the title `Projects`.
- Shows the projects found in `PROJECTS_DIR`: one card per sub-folder, sorted
  alphabetically by name. A card shows the project name, its profile
  (`<profile> v<version>`, or `No profile yet`), `<n> document(s)`,
  `<n> to review` (facts and relations `proposed`) and `<n> open alert(s)`; a 0 is
  shown as such. The card links to the project overview.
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

## Project settings
- `Project settings`, in the project header, opens a dialog
  `Settings of <project>` with a close button and two sections.
- `Profile`: a select listing the loaded profiles like the home page, set to the
  project's profile (empty while it has none).
  - While the project has no entity, choosing a profile binds the project to it (see
    projects.md, Profile of a project), shows the notification
    `Profile <name> chosen` and redraws the section and the header.
  - Once the project has an entity, the select is disabled and followed by
    `The profile cannot change once facts are stored.`
- `Danger zone`: what a deletion removes, and a `Delete project` button.
  - It opens a dialog `Delete project <name>?` saying that its documents, fragments
    and files are deleted for good, with a `Project name` field, `Cancel` and
    `Delete`. `Delete` is enabled only when the field holds exactly the project name.
  - `Cancel`, or closing the dialog, changes nothing.
  - On `Delete` (see projects.md, Delete a project): the page goes to the home page
    with the notification `Project <name> deleted`. A refusal (`... has a document
    importing`, `... not found`) is shown as a notification and the page stays.
  - Another page left open on the project shows `Project <name> not found` when it is
    reloaded.

## Overview (`/projects/<name>`)
Four numbered steps, in order, each a card with its title, a one-line explanation,
its state (`Done` with a green check, `In progress` or `To do`), what it counts and
its actions. With no document (none at all), steps 2 to 4 are dimmed, read
`Import documents first`, and their buttons are disabled.
1. `Import the documents`: `<n> imported`, and `<n> importing` / `<n> failed` when
   not 0. `In progress` while a document is importing, else `Done` once one is
   imported, else `To do`. Action `Add documents` (Documents tab).
2. `Have them analysed by your AI assistant`: factweave calls no AI, the analysis is
   done by the AI assistant connected to factweave (ADR 0001).
   - `Instruction to give the assistant`: a read-only box holding
     `Analyse the factweave project <name>: follow the method of its profile, check
     the facts already stored, and store what you extract with facts_propose.`
     (translated, the project name inserted), with `Copy`.
   - `Address the assistant connects to`: `<base URL of the page>/mcp`, with `Copy`.
   - `Copy` puts the text in the clipboard and notifies `Copied`.
   - `Done` once a run exists, else `To do`; then shows
     `Last analysis <date time>` (the last run) and `<n> fact(s) proposed` (every
     fact stored, whatever its status).
3. `Review what was found`: `<reviewed> of <total> reviewed` over a progress bar,
   counting facts and relations (reviewed: `validated` or `rejected`). `Done` when at
   least one exists and none is `proposed`, else `To do`. Action `Start reviewing`
   (To review tab).
4. `Check consistency`: the open alerts, `<n> error(s) · <n> warning(s) · <n> info`,
   or `No open alert`. No state. Actions `Run checks` (see Alerts page, Run checks;
   the counts and the `Alerts` tab are redrawn after the run) and `See alerts`
   (Alerts tab).

## Documents (`/projects/<name>/documents`)
The upload first, then the document list.

### Document list
- Under the title `Documents`, one row per document, in import order: file name,
  status (`importing`, `imported`, `failed`), `<n> passage(s)` (its fragments) when
  imported, the error message when failed. A document shows a document icon; a code
  archive a zip icon, and `<n> file(s) · <m> passage(s)` when imported, with the
  tooltip `Files with syntax errors: <n> · entries skipped: <n>`. When the document has durations (see
  documents.md, Durations), the tooltip of its status reads
  `converted in <duration>`. The file name of an `imported` document
  links to its document page.
- After `importing`, the stage of the import when `core` knows it (see documents.md,
  Progress): `sending`, `waiting (position <n>) · <elapsed>` (`waiting · <elapsed>`
  without position), `converting · <elapsed>`, `cutting · <elapsed>` (a code
  archive), `storing`.
- Durations are written `<s> s` under a minute, `<m> min <s> s` under an hour,
  `<h> h <m> min` beyond.
- A `⋯` menu on each document that is not `importing`, holding `Re-import` and
  `Delete`.
- `Re-import`, on each `imported` or `failed` document (see documents.md,
  Re-import). Pressing it shows the document `importing` at once; the import runs in
  the background, like an upload. An error (document already importing, gone, or with
  cited fragments) is shown as a notification.
- `Delete` opens a dialog
  `Delete <file name>?` saying that its fragments and converted document are deleted
  too, with `Cancel` and `Delete`. `Cancel`, or closing the dialog, changes nothing.
  On `Delete` (see documents.md, Delete), the row disappears and the notification
  `Document <file name> deleted` is shown; a refusal is shown as a notification, and
  a file that could not be removed as a warning notification. A document page left
  open on it shows `Document <id> not found` when reloaded.
- Deletions run off the NiceGUI event loop.
- With no document, shows `No document yet.`.
- The list refreshes by itself every second when a row changes (a status, a count,
  a stage or its elapsed time), in every open page; the tab counts are read again
  then.

### Upload
- One drop zone per importer (documents.md), each a dashed box with an icon:
  - `Documents`: `Drop your documents here (PDF, Word, HTML...) or click to choose
    them` and `Up to <n> MB per file` (`MAX_UPLOAD_MB`); importer `docling`. Always
    shown.
  - `Code`: `Drop your code archive (.zip) here or click to choose it`,
    `Up to <n> MB per file` and `Reads <languages>` (`Python, SQL, TOML, text`, from
    the profile's `code_sources`, each language once, in order); importer `code`. The
    file picker offers `.zip` files only. Shown only when the project's profile has
    `code_sources`.
- With both zones, they sit side by side on a wide screen and stacked on a narrow
  one, each under its title.
- A zone takes several files at once, dropped on it or chosen in the file picker
  (multi-selection) a click on it opens. The upload starts as soon as files are
  chosen. The file count and `0.0B / 0.00%` header of the raw control are not shown;
  the files being sent are listed under the text.
- Everything below applies to each zone on its own.
- The browser sends each file on its own request; `core` uploads them one by one, in
  the order they reach it (see documents.md, Upload), so a batch adds its rows in that
  order. Files are independent: a refused file does not stop the others.
- Each refused file shows one line under the drop zone, naming the file:
  `Document <file name> already exists` (also for the second of two files with the
  same name, or a file picked twice), `Invalid file name: <file name>`,
  `<file name>: File larger than <n> MB`, and for the Code zone
  `<file name>: a code import takes a .zip file`, `Profile <profile> reads no code`.
  The browser refuses a file larger than `MAX_UPLOAD_MB`, or a non-zip file on the
  Code zone, before sending it, with the same line; the other files are sent.
- A new pick clears the lines of the previous one.
- The control is cleared once every file of the batch has been sent.
- An accepted file appears at once as `importing`; its import runs in the background
  and never blocks the UI: other pages stay usable, and leaving the page does not stop
  the import. The imports of a batch run concurrently, each with its own stage and
  time limit (see documents.md, Progress and Time limit).

## Document page (`/projects/<name>/documents/<id>`)
- The project header, with the `Documents` tab underlined.
- An optional `fragment=<id>` query parameter opens the page of fragments starting at
  that fragment when it belongs to the document, with its card highlighted; `Previous`
  then steps back by 20 fragments.
- An unknown project shows `Project <name> not found`; an unknown or invalid
  document id shows `Document <id> not found`.
- Header: the file name as title, then `<n> fragment(s)`, followed by `· <n> page(s)`
  when the document has pages, then `· converted in <duration>` when it has durations,
  with `, waited <duration>` when the wait is 1 s or more.
  A code archive shows `<n> file(s) · ` before its fragments.
- A document not `imported` shows its status and its error message, and nothing else.
- A code archive shows no `Docling JSON` buttons, no `Rendered` / `Source` switch (its
  fragments are shown as plain monospace text, as stored), and no `Docling items`
  panel; each fragment shows its lines `<path>:<start>-<end>`.

### Docling JSON
- `View docling JSON` opens a full-screen dialog with a read-only JSON editor (tree
  view) on the whole converted document. The JSON is read and sent to the browser
  only when the button is pressed. Above 10 MB (UTF-8), the dialog shows
  `Docling JSON too large to view (<n> MB): download it` instead.
- `Download docling JSON` downloads it as `<file name>.docling.json`.
- Shown for a `docling` document only. For one without converted document (imported
  before it was kept), both show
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

## Review page (`/projects/<name>/facts`)
Human validation of the facts proposed over MCP (ADR 0001); the `To review` tab.
- The project header, then `Review` as title, a `?` button and a progress bar
  `<reviewed> of <total> reviewed` (same counts as the Overview, step 3).
- An optional `entities=<id>,<id>` query parameter (from an alert's `Facts involved`)
  shows only those entities, with `Entities <ids>` and a `Show all` button that drops
  this filter; the other filters combine with it.
- A banner `An MCP run wrote new facts since the page was opened.` with a `Refresh`
  button appears when a newer run is written after the page opens (polled every 5 s).
- An entity cited by open alerts shows a badge `<n> alert` / `<n> alerts`, linking to
  the Alerts page.

### Types and filters
- Left column, `Entity types`: `All types`, then each entity type present in the
  project in review order: `issue` first, shown as `Findings`, then profile order,
  then unknown types. Each shows `<n> to review` (entities `proposed`), or a green
  check when none is; its tooltip reads
  `<type>: <n> proposed / <n> validated / <n> rejected`. Clicking an entry filters by
  that type.
- Filters on one line: `Show` (`To review` when the page opens, `Validated`,
  `Rejected`, `Everything`: the status of the facts and relations kept, see
  facts.md, Listing), `Document` (`All documents`, or an `imported` document) and
  `Search labels and values` (debounced, ignoring case and accents).
- A `More filters` panel, closed when the page opens, holds `Run` (`All runs`, or a
  run with its id, timestamp and client name) and `Conflicts only`.
- 20 entities per page in review order (see facts.md, Listing), with `Previous`,
  `<first>–<last> of <total>` and `Next`.
- With `To review`, an entity reviewed on the page stays shown, with its new
  statuses, until the page, a filter or the type changes, or `Refresh` is pressed:
  the list never moves under the cursor. `Next` then goes on from the first entity
  still to review.
- Empty states:
  - no fact stored: `Nothing to review yet. Ask your AI assistant to analyse the
    project.` and a link `See how in the overview`;
  - `To review` with no other filter and nothing left: `Everything is reviewed.`
    with `See alerts` and `Run checks` (see Alerts page, Run checks);
  - otherwise `No entity matches the filters.`

### Finding cards (entities of type `issue`)
- Title: the `summary` value; under it the entity label, then a severity chip
  (`error` red, `warning` amber, `info` blue, translated) and the `kind` value
  displayed like a type name (`end of life`), its stored value in a tooltip.
- Then each other attribute of the issue (not `summary`, `kind`, `severity`,
  `evidence`), in profile order, under its displayed name: `recommendation` for
  architecture, `question` for tender.
- `Evidence`: one line per evidence fact, its text then its source (see Sources).
- `Concerns`: the targets of the relations the issue is the source of, as chips, the
  relation type displayed in the tooltip.
- At the bottom, while one of its facts or relations is `proposed` and it is not
  rejected: `Confirm the finding` (validates every `proposed` fact and relation of
  the issue) and `Reject the finding` (rejects the entity as a whole, after the note
  dialog). Otherwise its status and `Undo` (every reviewed fact and relation of the
  issue back to `proposed`).
- `Show details`, closed, opens the compact table of the issue (see Other entity
  cards) with the actions of each value and link.

### Other entity cards
- Header: label, displayed type (stored type in the tooltip), the status chip only
  when not `proposed`, the alerts badge, and (when not `rejected`) `Validate all` and
  `Reject entity`.
- Body, a compact table: one row per distinct value of an attribute, showing the
  attribute's displayed name (first row of the attribute only), the value with its
  unit, and the sources of every fact giving it (see Sources).
  - A reviewed value shows a green check (`validated`) or a red cross (`rejected`)
    whose tooltip holds the status and `Note: <note>` when there is one.
  - Its actions, `Validate` / `Reject` (while a fact giving the value is `proposed`)
    or `Undo`, apply to every fact giving the value; they show on hover of the row and
    on the selected row.
  - An attribute in conflict shows its rows with an amber left border, the label
    `Different values`, and `Choose this value` on each value.
- `Links`: one row per relation the entity is the source of,
  `<relation type displayed> → <target label>` (stored type in the tooltip), its
  source, its status icon and the same row actions.
- Rejecting by button opens a dialog with `Note (optional)`, `Cancel` and `Reject`.
- Actions run off the NiceGUI event loop; then the types, the progress bar and the
  tab counts are read again.
- Not shown outside tooltips: run ids, fragment ids and the agreement of an
  attribute.

### Sources
- A source reads `<file name>, p. <pages>` (the file name alone when the fragment has
  no page), or `<file name> · <path>:<start>-<end>` for a fragment of a code archive;
  its tooltip holds `run <id> · #<fragment_id>` and the raw text.
- Clicking it opens the source panel: the document name, `Close`, `#<fragment_id>`,
  `p. <pages>` or the code lines `<path>:<start>-<end>`, headings, the fragment text with the raw text highlighted (exact match
  first, else ignoring case and runs of whitespace; `Raw text not found in the
  fragment` when missing), and `Open in the document` linking to
  `/projects/<name>/documents/<id>?fragment=<fragment_id>`. The panel is shared with
  the Alerts and Graph pages.

### Keyboard
Outside `input`, `select` and `textarea` fields; `?` shows this help:
- `j` / `k`: select the next / previous row (a finding card, a value row or a link
  row; the rows inside `Show details` are left out), crossing pages when needed;
- `v`: validate the selected row (`Confirm the finding` on a finding);
- `r`: reject the selected row without the note dialog (with it on a finding).
- Pressing `v` or `r` on a row with nothing left to review notifies
  `Already reviewed: undo it first`.

## Alerts page (`/projects/<name>/alerts`)
What the checks found (checks.md); dismissing an alert happens only here (never over
MCP).
- The project header, then `Alerts of <project>` as title and a `Run checks` button.
- An unknown project shows `Project <name> not found`.
- Run checks: runs the checks of the project (checks.md) off the NiceGUI event loop,
  the button disabled meanwhile, then notifies
  `Checks run: <n> error(s), <n> warning(s), <n> info` (open alerts after the run);
  the list goes back to its first alerts and the tab counts are read again. A failure
  (`Profile <name> not found`) is a notification. The Overview (step 4) and the
  `Everything is reviewed.` state of the Review page offer the same button.
- Under the title: `<n> error(s) · <n> warning(s) · <n> info · <n> dismissed`, a
  `Show dismissed` checkbox (off when the page opens), and `Previous`,
  `<first>–<last> of <total>`, `Next` over 50 alerts at a time.
- Alerts come grouped by severity, `error (<n>)`, `warning (<n>)`, `info (<n>)`, most
  severe first (empty groups are not shown), then by id. With none:
  `No open alert. Run the checks to compare the facts.`
- Each alert shows its severity badge, its check id, a `dismissed` badge when
  dismissed, its message, `<n> of <m> facts still proposed` when some are, the
  dismissal note (`Note: <note>`) if any, one source button `<file_name> #<fragment_id>`
  (`<file_name> · <path>:<start>-<end>` for a code fragment) per fact opening the source panel of the Review page (raw text highlighted), and a
  link `Facts involved` to `/projects/<name>/facts?entities=<entity ids>`.
- `Dismiss` (open alert) opens a dialog `Dismiss alert <id>?` with `Note (optional)`,
  `Cancel` and `Dismiss`; `Cancel` or closing changes nothing. `Undo` (dismissed alert)
  makes it open again and clears the note. A refusal is shown as a notification.
- Actions run off the NiceGUI event loop.

## Graph page (`/projects/<name>/graph`)
The project as a graph (graph.md), filtered, with a query box. Every graph read runs
off the NiceGUI event loop, with a spinner next to the title: it may rebuild the graph
first. A failed rebuild shows `Graph rebuild failed: <reason>`.
- The project header, then `Graph of <project>` as title,
  `Rebuilt <date time> · <n> nodes · <n> edges`, `Back to the findings` (when the
  project has an `issue`) and `Show everything`.
- An unknown project shows `Project <name> not found`.
- When the page opens, it shows the findings: every type and `Alert` checked, and
  among the nodes the filters keep, only the `issue` entities and the nodes one edge
  from one of them (a selected node's neighbourhood, see Filters, replaces this
  limit). A project with no `issue` opens on every type.
  - `Show everything` checks every type and `Alert` and drops that limit.
  - `Back to the findings` restores the opening view.
  - Both keep the statuses chosen and drop the selected node's neighbourhood.

### Filters (right of the drawing)
- `Layout`: `Force` (default) or `Hierarchical` (see View). Under it, `Direction`,
  shown only with `Hierarchical`: `Left to right` (default) or `Top to bottom`; then
  `Spacing`, a slider from 50 % to 200 % by 25 % (default 100 %), its value shown
  next to its name. Changing any of them redraws the nodes already drawn without
  reading the graph again; the selected node, its panel and the filters stay. They
  hold while the page is open; a reload opens on the defaults.
- `Entity types`: one checkbox per entity type present in the graph (displayed
  name), then `Alert` (open alerts).
- `Status`: `proposed` and `validated`, both checked.
- `Only with alerts or conflicts`: keeps the entities an open alert flags or with an
  attribute in conflict.
- `Show fragments and documents` (off): adds the fragments cited by the entities
  shown, and their documents.
- `Around the selected node`: `whole graph` (default), `1 step`, `2 steps` or
  `3 steps`: keeps the nodes at most that many edges away from the selected node,
  among those the other filters keep. Disabled, with the tooltip
  `Click an element to see its links`, until a node is selected.
- Every other change reads the graph again and redraws the view.

### View (left)
- The drawing takes the width left of the filters, at least 600 px high. Until a
  node is selected, `Click an element to see its links` shows above it.
- A force-directed graph (ECharts, series `graph`) with one category per entity type,
  and for `Alert`, `Fragment` and `Document`. Each node is drawn as the icon of its
  category, in white, in a disc of its category's colour:
  - an entity takes the `icon` its type names in the loaded profile the project is
    bound to (profiles.md, Icons), or `category` when the type has none, the profile
    does not know the type, or the project has no profile;
  - `Alert`, `Fragment` and `Document` take `warning`, `notes` and `description`;
  - colours come from a fixed palette of 12, given to the categories in legend order
    (alphabetical), cycling past the last one;
  - entities are drawn larger than alerts, fragments and documents.
  A legend above the drawing shows each category with the same disc and icon, square
  and as large as an entity node, on one or more lines, never paginated; nodes are captioned with their label (file name for a
  document, check id for an alert, `#<id>` for a fragment), cut at 30 characters with
  `…`, the whole caption on hover; edges are arrows whose type shows on hover. Only
  the edges between nodes shown are drawn.
- `Force`: ECharts' force-directed layout. Its repulsion is 140 at 100 % spacing. Each
  edge aims at a length set by its kind: 50 between entities, 95 for `FLAGS` (an alert
  to what it flags), 140 for `SOURCED_FROM` and `PART_OF` (towards fragments and
  documents), so entities stay grouped and sources sit outside. `Spacing` scales the
  repulsion and the lengths.
- `Hierarchical`: positions computed by core (ADR 0015), the edges read along the
  direction:
  - each connected component is laid out on its own; edges closing a cycle are
    reversed for the layout (depth-first walk in key order);
  - a node's layer is 0 when no edge points to it, otherwise one more than the
    highest layer of the nodes pointing to it; so the source of an edge outside a
    cycle is always in a layer before its target;
  - inside a layer, nodes are ordered by the mean position of their neighbours in the
    layer before, then after, over 4 rounds, and a last pass from the first layer
    on, so children sit next to their parent;
  - at 100 % spacing, layers are 220 px apart and the nodes of a layer 60 px apart
    from left to right; from top to bottom, layers are 120 px apart and nodes 180 px
    (room for a caption). Components are stacked across the direction, largest
    first, 80 px apart; nodes with no edge form a last block below, 10 per row.
    `Spacing` scales every distance;
  - the drawing keeps its size in pixels instead of being fitted to the chart: a big
    graph overflows, zoom out or pan to see it. The same graph always gives the same
    positions.
- Both layouts allow dragging a node, zooming and panning; edges are straight arrows.
- Above 60 nodes, captions overlapping others are hidden; zooming in shows them.
- With no node: `No node matches the filters.` Above 300 nodes, nothing is drawn and
  the page says `<n> nodes match: more than 300. Filter first.`

### Node panel (right, under the filters)
Clicking a node selects it (centre of `Around the selected node`) and opens a panel:
its caption, kind and `Close`;
- for an entity: its status, then each attribute with its values, each value with one
  source button `<file_name> #<fragment_id>` per fact opening the source panel (as on
  the Review page), and a link `Open in the Facts page` to
  `/projects/<name>/facts?entities=<id>`;
- for another node: its properties; for a fragment, `Open the fragment` opens it in
  the source panel;
- `Alerts`: `<severity> · <message>` for each open alert flagging it.

### Query box (bottom)
- `Advanced query (Cypher)`: a panel closed when the page opens. Opened: a text area, `Examples` (a menu of the 5 example queries of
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
    (checks.md, Checks of a profile);
  - `Code sources`, when the profile has some: under `Read`, each include as
    `<pattern> → <language>`; under `Ignored`, each exclude pattern.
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
