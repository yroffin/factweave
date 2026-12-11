# Change 0001: Skeleton

Status: current

## Goal
A runnable, empty app in Docker with the quality gate in place, so every later
change starts from green.

## Scope
- uv project with the `factweave` package under src/ and the three layers
  (domain, application, infrastructure) + `main.py`.
- FastAPI app with a lifespan, NiceGUI attached with `ui.run_with(app)`.
- Home page listing projects (folders under PROJECTS_DIR) and a form to create one
  (creates `projects/<name>/files/`).
- Settings from environment variables (PROJECTS_DIR, INGEST_URL), listed in
  .env.example.
- Dockerfile for `core`; docker-compose with `core` and `ingest` (already drafted).
- pyproject.toml tool config (ruff, mypy strict, import-linter, pytest) already drafted.

Out of scope: storage, import, MCP (next changes).

## Acceptance criteria
1. `docker compose up --build` starts both services; the UI answers on
   http://localhost:8080.
2. Creating a project named `demo` in the UI creates `projects/demo/files/` and the
   project appears in the list.
3. A project name with characters other than lowercase letters, digits and `-` is
   refused with an error message.
4. Domain code imports none of the forbidden modules (checked by lint-imports).
5. `ruff check`, `mypy`, `lint-imports` and `pytest` pass.

## Specs to create
- docs/specs/projects.md
- docs/specs/ui.md
