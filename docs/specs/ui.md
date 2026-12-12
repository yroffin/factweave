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
- a content area, routed in the browser (`/` and `/projects/<name>`).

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
- A link `← Projects` back to the home page, then the project name as title.
- An unknown project shows `Project <name> not found`.

### Document list
- One row per document, in import order: file name, status (`importing`,
  `imported`, `failed`), `<n> fragments` when imported, the error message when
  failed.
- A `Re-import` button on each `imported` or `failed` document (see documents.md,
  Re-import). Pressing it shows the document `importing` at once; the import runs in
  the background, like an upload. An error (document already importing or gone) is
  shown as a notification.
- With no document, shows `No document yet.`.
- The list refreshes by itself every second when a document changes, in every open
  page.

### Upload
- An upload control `Add a document`; the upload starts as soon as a file is chosen.
- A refused upload shows its message under the control (see documents.md):
  `Document <file name> already exists`, `File larger than <n> MB`,
  `Invalid file name: '<file name>'`. The browser also
  refuses a file larger than `MAX_UPLOAD_MB` before sending it, with the same message.
- An accepted file appears at once as `importing`; the import runs in the background
  and never blocks the UI: other pages stay usable, and leaving the page does not stop
  the import.

## Configuration
- `PROJECTS_DIR` (default `./projects`) and `MAX_UPLOAD_MB` (default `100`): see
  configuration.md.
