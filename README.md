# factweave
Simple fact analysis system

## Run locally

Requirements: [uv](https://docs.astral.sh/uv/) and Docker (compose).

### Everything in Docker

```sh
docker compose up --build
```

The UI answers on http://localhost:9000; projects are stored in `./projects`.
`docker compose down` stops the three services.

### core on the host, for development

```sh
uv sync                                  # creates .venv with every dependency
cp .env.example .env                     # optional: defaults are fine
docker compose up -d --build ingest      # docling-serve on http://localhost:5001
docker compose up -d --build code-ingest # code archives on http://localhost:5002
uv run uvicorn factweave.main:build_app --factory --reload --port 9000
```

`--reload` restarts core when a file under `src/` changes.

### Connect an MCP client

`core` serves its MCP tools on http://localhost:9000/mcp (streamable HTTP, no
authentication, localhost only; see `docs/specs/mcp.md`). Every tool is read-only
except `facts_propose`, which writes `proposed` facts.

For example with Claude Code:

```sh
claude mcp add --transport http factweave http://localhost:9000/mcp
```

Or with Antigravity in `~/.gemini/config/mcp_config.json`:

```json
{
  "mcpServers": {
    "factweave": {
      "url": "http://localhost:9000/mcp"
    }
  }
}
```

You can also inspect and test every MCP tool interactively from the UI at
http://localhost:9000/tools.

### Example: extract facts with an MCP agent

1. Open http://localhost:9000, create a project (e.g. `vigy`) with its profile (e.g.
   `tender`), and upload its documents until their status is `imported`.
2. Ask your MCP-connected agent (Antigravity, Claude Code, etc.) to run the analysis:

   > Analyze project `vigy` using the `factweave` MCP tools and the project's profile.
   > Follow the profile `method`, check already stored facts and any rejection notes,
   > locate relevant fragments via outlines and search, and store the extracted
   > entities, facts and relations with `facts_propose` (each citing its `fragment_id`).

3. Behind the scenes, the agent calls the MCP tools in sequence:
   - `projects_list()`, `profile_read(project="vigy")` and `documents_list(project="vigy")`
     to learn the project's profile, its extraction rules and the imported files;
   - `facts_list(project="vigy")` to see what is already stored (and any `review_note`
     from previous rejections);
   - `document_outline`, `fragments_search`, and `fragments_get` / `fragments_read` to
     read only the relevant sections;
   - `facts_propose(project="vigy", ...)` to store everything as
     `proposed` (all-or-nothing, returning line-by-line errors if anything violates the
     profile).
4. Review and validate the proposed facts in the UI on
   http://localhost:9000/projects/vigy/facts (human validation is never exposed over
   MCP).

### Quality gate and hooks

```sh
uv run ruff check && uv run ruff format --check && uv run mypy \
  && uv run lint-imports && uv run pytest
pre-commit install                       # once, after uv sync: runs gitleaks and the gate on commit
```

## Structure

```
AGENTS.md              <- rules for coding agents (single source)
CLAUDE.md              <- only imports AGENTS.md, for Claude Code
pyproject.toml         <- dependencies and tool config (ruff, mypy, import-linter, pytest)
uv.lock                <- locked versions
requirements.txt       <- generated from uv.lock, used by the Dockerfile; never edit by hand
docker-compose.yml     <- services `core`, `ingest` and `code-ingest`
ingest/Dockerfile      <- official docling-serve image plus the chunker's tokenizer
code-ingest/           <- stateless service cutting code archives with tree-sitter
                          (own pyproject, lock, tests and Dockerfile; ADR 0013)
Dockerfile             <- image of `core` (pip install -r requirements.txt)
profiles/              <- business profiles (tender, architecture, code_python), loaded at
                          startup; mounted into `core` by compose (restart, no rebuild)
src/factweave/         <- domain, application, infrastructure, main.py (ADR 0002)
tests/                 <- one folder per layer, plus architecture/ and support/ (fakes)
.env.example           <- every environment variable, with defaults or CHANGE_ME
docs/
  specs/               <- current truth, one spec per domain
    configuration.md
    documents.md
    mcp.md
    profiles.md
    projects.md
    ui.md
  decisions/           <- short ADRs, never edited, only superseded
    0001-architecture.md
    0002-python-clean-architecture.md
    0003-no-secrets-in-versioned-files.md
    0004-sqlite-schema-versioning.md
    0005-stateless-mcp-tools.md
    0006-bounded-fragments-and-ingest-image.md
    0007-normalize-word-documents.md
  changes/             <- one file per iteration in progress
    NNNN-<short-name>.md
```

## Iteration loop

1. You write the change in `docs/changes/`: the goal, what changes in which spec, the
   acceptance criteria and what is out of scope. Ten lines are enough.
2. The agent reads it and asks its questions before coding. This is where you correct
   course, and it costs nothing.
3. The agent implements, with tests derived from the acceptance criteria.
4. The agent updates `docs/specs/` together with the code. You review and commit both
   in the same commit; the file in `docs/changes/` is then deleted or archived.
5. If an architecture decision was made, it adds an ADR in `docs/decisions/`.

If an iteration goes wrong, go back to the previous commit: spec and code come back
together, since they are in the same commit.

[AGENTS.md](AGENTS.md) is what makes agents follow this loop.
