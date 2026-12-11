# Rules

This file is the single source of rules for every coding agent (Claude Code, opencode,
Copilot...). CLAUDE.md only imports it.

## Before coding
- Read the docs/specs/ files of the domain concerned and the current file in docs/changes/.
- If a request contradicts a spec or an ADR, say so and wait for my answer.
- Ask your questions before implementing if an acceptance criterion is ambiguous.

## While coding
- Only do what the current change asks for, nothing more.
- Every acceptance criterion gives at least one test.

## After coding
- Update docs/specs/ to reflect the actual behaviour, in the same commit.
- Specs describe what the system does, not its history.
- New technical decision -> new ADR in docs/decisions/.

## Product rules (ADR 0001)
- Everything in the codebase is in English: code, identifiers, tables, MCP tools and
  prompts, UI, comments, docs. Analysed documents and French domain terms
  (DC1, DUME, CCTP...) stay as data values only.
- The app calls NO AI and NO model API. AI only comes through the user's MCP client.
- Every fact written cites an existing fragment_id. Otherwise: reject.
- Every MCP write is validated against the YAML profile (profiles/tender.yaml).
  Errors are returned line by line so the client can fix and retry.
- Human validation (validate / reject a fact) is never exposed over MCP.
- SQLite is the source of truth. The Grafeo graph is rebuilt from SQLite; never write
  to it directly.
- One instance per project: projects/<name>/db.sqlite, graph.grafeo, files/.
- Rely on MCP tools only (prompts are optional extras): the analysis method is also
  served by the `method_read` tool, because not every client supports MCP prompts.
- MCP responses stay small: paginate (`fragments_read` by section or page), never
  return a whole document.
- Open source dependencies only.

## Deployment (ADR 0001)
- Everything runs in Docker (compose). Services: `core` (this app, sole owner of the
  projects/ volume) and `ingest` (official docling-serve image, stateless).
- Any new module must be stateless and go through core's API; never let two
  containers write the same SQLite or Grafeo file.

## Stack and conventions
- Python, NiceGUI (UI) and the MCP server (streamable HTTP) in the same FastAPI app
  (`core`). Docling via the `ingest` service. SQLite + Grafeo.
- Package `factweave` under src/, three layers:
  - `domain/`: entities, value objects, ports (Protocol). Pure Python.
  - `application/`: use cases (import a document, propose facts, review a fact,
    run checks, rebuild the graph). Depends on domain only.
  - `infrastructure/`: SQLite, Grafeo, docling-serve client, profile loader,
    MCP server, NiceGUI pages, settings. Depends on application and domain.
  - `main.py`: composition root (wires infrastructure into use cases, starts the app).
- Names:
  - Tables: document, fragment, entity, relation, fact, run, alert
  - Fact status: proposed, validated, rejected
  - MCP tools: project_open, document_import, documents_list, profile_read,
    fragments_read, figure_read, method_read, document_set_type, facts_propose,
    checks_run, graph_query (read-only), facts_list
  - MCP prompts: analyze_project, check_consistency
- Never: call a model API, write to Grafeo directly, return a whole document over
  MCP, expose fact validation over MCP, share a data file between two containers.

### Secrets (ADR 0003)
- Never write a password, key, token or connection string with credentials in a
  file, even for a test or an example.
- Use an environment variable and add its name to .env.example with the value
  CHANGE_ME.
- If you need a real value to test, ask me for it and do not write it anywhere.

### Python (ADR 0002)
- Full typing, the code must pass `mypy --strict`.
- Domain: dataclasses and Protocol only, no import of fastapi, nicegui, mcp,
  sqlalchemy, pydantic, yaml, sqlite3 or any HTTP client.
- Pydantic only in infrastructure/ (API and MCP inputs/outputs, profile validation,
  config).
- No dict as a business object: create a named type.
- A use case receives its dependencies through its constructor.
- New feature: add it to the import-linter contracts in pyproject.toml.
- Before handing back: ruff, mypy, lint-imports and pytest pass.

## Known pitfalls
- The mounted MCP app does not run its own lifespan: enter
  `mcp.session_manager.run()` inside the FastAPI lifespan, then attach NiceGUI with
  `ui.run_with(app)`.
- Mounted on /mcp, the endpoint defaults to /mcp/mcp; set `streamable_http_path="/"`.
- The MCP server only accepts localhost by default (421 otherwise): configure
  allowed hosts if another container calls it by service name.
- Recent MCP Python SDK versions renamed classes (FastMCP -> MCPServer): check the
  installed version before writing code. Same for nicegui and grafeo: check the
  installed API, do not rely on memory.
- Long work (calls to ingest, checks, graph rebuild) must not block the NiceGUI
  event loop: use `run.io_bound` / background tasks and show progress.
