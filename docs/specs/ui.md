# Spec: UI

The web user interface of `core`, built with NiceGUI. It is where a person manages
projects and their documents.

## Hosting
- NiceGUI runs inside the FastAPI app of `core`, attached with `ui.run_with(app)`.
  It is not started as a separate server.
- The FastAPI app has a lifespan; NiceGUI is attached after the app and its lifespan
  are created.
- `core` runs with uvicorn (`factweave.main:build_app`, factory mode) and listens on
  port 9000 (http://localhost:9000 with docker compose).
- All UI text is in English.

## Layout
Every page shares:
- a header with the application name `factweave`, linking to the home page;
- a content area, routed in the browser (`/`, `/projects/<name>` and
  `/projects/<name>/documents/<id>`).

## Home page (`/`)

### Project list
- Under the title `Projects`.
- Shows the projects found in `PROJECTS_DIR`: one entry per sub-folder, sorted
  alphabetically by name. Each entry is a link to the project page.
- When there is no project, shows the message `No project yet.`.

### Create a project
- A text field `Project name` and a `Create` button. Pressing Enter in the field
  submits too.
- On submit with a valid name, the project is created (see projects.md): the list
  is refreshed and shows the new project, the field is cleared, its error removed,
  and a notification `Project <name> created` is shown.
- A valid name contains only lowercase letters, digits and `-`, and is not empty.
- On an invalid name, nothing is created and the field shows the error
  `Use only lowercase letters, digits and -`.
- On a name that already exists, nothing is created and the field shows the error
  `Project <name> already exists`.

## Project page (`/projects/<name>`)
- A link `← Projects` back to the home page, then the project name as title, with a
  `Delete project` button.
- An unknown project shows `Project <name> not found`.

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
  `imported`, `failed`), `<n> fragments` when imported, followed by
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
- An upload control `Add a document`; the upload starts as soon as a file is chosen.
- A refused upload shows its message under the control (see documents.md):
  `Document <file name> already exists`, `File larger than <n> MB`,
  `Invalid file name: '<file name>'`. The browser also
  refuses a file larger than `MAX_UPLOAD_MB` before sending it, with the same message.
- An accepted file appears at once as `importing`; the import runs in the background
  and never blocks the UI: other pages stay usable, and leaving the page does not stop
  the import.

## Document page (`/projects/<name>/documents/<id>`)
- A link `← <project>` back to the project page.
- An unknown project shows `Project <name> not found`; an unknown or invalid
  document id shows `Document <id> not found`.
- Header: the file name as title, then `<n> fragments`, followed by `· <n> pages`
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

## Configuration
- `PROJECTS_DIR` (default `./projects`), `MAX_UPLOAD_MB` (default `100`) and
  `IMPORT_TIMEOUT_MIN` (default `30`): see configuration.md.
