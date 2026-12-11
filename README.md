# factweave
Simple fact analysys system

## Structure

```
AGENT.md               <- rules for coding agents (always loaded; CLAUDE.md only imports it)
docs/
  specs/               <- current truth, one spec per domain
    projects.md
    ui.md
  decisions/           <- short ADRs, never edited, only superseded
    0001-architecture.md
  changes/             <- one file per iteration in progress
    0001-skeleton.md
```

## Iteration loop

1. You write the change in `docs/changes/`: the goal, what changes in which spec, the
   acceptance criteria and what is out of scope. Ten lines are enough.
2. The agent reads it and asks its questions before coding. This is where you correct
   course, and it costs nothing.
3. The agent implements, with tests derived from the acceptance criteria.
4. The agent updates `docs/specs/` in the same commit as the code. The file in
   `docs/changes/` is then deleted or archived.
5. If an architecture decision was made, it adds an ADR in `docs/decisions/`.

If an iteration goes wrong, go back to the previous commit: spec and code come back
together, since they are in the same commit.

[AGENT.md](AGENT.md) is what makes agents follow this loop.
