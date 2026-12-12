# ADR 0005: Stateless MCP tools, a project argument on every tool

Status: accepted (2026-12-12)

## Context
The first list of MCP tools had `project_open`: the client would open a project once,
and later tools would work on the project kept in the MCP session. That needs state per
MCP session in `core`, kept alive across requests, lost when `core` restarts, and not
supported the same way by every client and protocol version.

## Decision
- MCP tools keep no state between calls. Every tool working on a project takes a
  `project` argument; `project_open` is dropped. `projects_list` tells the client the
  project names.
- The streamable HTTP transport runs in stateless mode (`stateless_http=True`): each
  request stands alone.

## Consequences
- A call can be understood and retried alone; a restart of `core` breaks no client.
- Two clients, or two conversations of one client, can work on different projects
  without interfering.
- Every call repeats the project name: a few more tokens per call.
- Features needing server-to-client requests within a session (sampling, elicitation)
  would need this decision revisited; the app does not use them (ADR 0001: no AI in
  `core`).
