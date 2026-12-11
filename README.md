# factweave
Simple fact analysis system

## Structure

```
AGENTS.md              <- rules for coding agents (single source)
CLAUDE.md              <- only imports AGENTS.md, for Claude Code
pyproject.toml         <- dependencies and tool config (ruff, mypy, import-linter, pytest)
uv.lock                <- locked versions
requirements.txt       <- generated from uv.lock, used by the Dockerfile; never edit by hand
docker-compose.yml     <- services `core` and `ingest`
.env.example           <- every environment variable, with defaults or CHANGE_ME
docs/
  specs/               <- current truth, one spec per domain
    configuration.md
    projects.md
    ui.md
  decisions/           <- short ADRs, never edited, only superseded
    0001-architecture.md
    0002-python-clean-architecture.md
    0003-no-secrets-in-versioned-files.md
  changes/             <- one file per iteration in progress
    0001-skeleton.md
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
