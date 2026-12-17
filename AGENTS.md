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
- Update docs/specs/ to reflect the actual behaviour, together with the code, so both
  land in the same commit.
- Specs describe what the system does, not its history.
- New technical decision -> new ADR in docs/decisions/.
- When dependencies change in pyproject.toml, run `uv lock` and regenerate
  requirements.txt with the command written at its top. Never edit it by hand.

## Git
- Never commit, push, create or switch branches, open a PR, or rewrite history: I do
  it. Leave changes in the working tree and tell me what is ready to commit.
- When you tell me what is ready to commit, always add a proposed commit message in a
  code block, ready to paste:
  - Conventional Commits with a gitmoji: `<type>(<scope>): :<gitmoji>: <summary>`
    (e.g. `feat(documents): :sparkles: ...`, `fix(mcp): :bug: ...`,
    `docs(specs): :memo: ...`); summary in English, imperative, lowercase, no period.
  - Body: one line naming the change (`Change 0005.`) and what it brings, then one
    bullet per notable point (domain, application, infrastructure, ADR, specs, tests).
  - End with the attribution trailer the agent is configured to add, if any.
  - Remind me to delete the file in docs/changes/ before committing.
- Read-only git commands (status, diff, log) are fine.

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
  projects/ volume), `ingest` (official docling-serve image plus the tokenizer of
  the hybrid chunker, built from ingest/Dockerfile, ADR 0006; stateless) and
  `code-ingest` (cuts code archives into fragments with tree-sitter, built from
  code-ingest/Dockerfile, ADR 0013; stateless, no volume).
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
  - MCP tools: projects_list, document_import, documents_list, document_outline,
    profile_read, fragments_read, figure_read, method_read, document_set_type,
    facts_propose,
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
- Never bypass the gitleaks pre-commit hook (`--no-verify`, disabling it). A false
  positive goes into the allowlist of `.gitleaks.toml`, never a whole file.
- Read settings from environment variables only. When a required variable is missing,
  the app stops at startup with a message naming it; never a default holding a real
  secret.

### Python (ADR 0002)
- Full typing, the code must pass `mypy --strict`.
- Domain: dataclasses and Protocol only. No framework or library import (fastapi,
  starlette, nicegui, mcp, pydantic, yaml, httpx, grafeo) and no stdlib I/O module
  (sqlite3, urllib, http, socket, subprocess). The import-linter contracts and the
  architecture tests hold the exact lists.
- Pydantic only in infrastructure/ (API and MCP inputs/outputs, profile validation,
  config).
- No dict as a business object: create a named type.
- A use case receives its dependencies through its constructor.
- New code goes into one of the three layers: the import-linter contracts cover whole
  layers, so a new feature needs no contract change. Never add a top-level module
  under `factweave` (the architecture tests refuse it).
- Before handing back: `ruff check`, `ruff format --check`, `mypy`, `lint-imports` and
  `pytest` pass.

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
