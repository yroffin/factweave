# Spec: UI

The web user interface of `core`, built with NiceGUI. It is where a person manages
projects and, later, reviews facts. Human validation of facts happens here only, never
over MCP (ADR 0001).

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
- a content area.

## Home page (`/`)

### Project list
- Under the title `Projects`.
- Shows the projects found in `PROJECTS_DIR`: one entry per sub-folder, sorted
  alphabetically by name.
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

## Responsiveness
- Work that can take time (calls to `ingest`, checks, graph rebuild) never runs on
  the NiceGUI event loop: it runs with `run.io_bound` or as a background task, and the
  page shows its progress.

## Configuration
- `PROJECTS_DIR` (default `./projects`): see configuration.md.
