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
  .env.example, with defaults `./projects` and `http://localhost:5001`.
- Dockerfile for `core`, installing dependencies from requirements.txt with pip (no uv
  in the image), the app listening on `0.0.0.0:9000`; docker-compose with `core` and
  `ingest` (already drafted).
- pyproject.toml tool config (ruff, mypy strict, import-linter, pytest) already drafted.
- Architecture tests in `tests/architecture/` (ADR 0002), parsing sources with `ast`.

Out of scope: storage, import, MCP (next changes).

## Acceptance criteria
1. `docker compose up --build` starts both services; the UI answers on
   http://localhost:9000.
2. Creating a project named `demo` in the UI creates `projects/demo/files/` and the
   project appears in the list.
3. A project name with characters other than lowercase letters, digits and `-` is
   refused with an error message.
4. An empty project name is refused with the same error message; nothing is created.
5. Creating `demo` when it already exists is refused with the error
   `Project demo already exists`; nothing is written.
6. Domain code imports none of the forbidden modules (checked by lint-imports).
7. The architecture tests fail when:
   - a module of `factweave.domain` imports a stdlib I/O module (`sqlite3`, `urllib`,
     `http`, `socket`, `subprocess`);
   - `factweave` contains a top-level module other than `domain`, `application`,
     `infrastructure` and `main`;
   - any module imports `factweave.main`.
8. With PROJECTS_DIR and INGEST_URL unset, `core` starts and uses `./projects` and
   `http://localhost:5001`.
9. `ruff check`, `ruff format --check`, `mypy`, `lint-imports` and `pytest` pass.

## Specs to create
- docs/specs/projects.md
- docs/specs/ui.md
- docs/specs/configuration.md
