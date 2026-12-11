# ADR 0001: Architecture: no AI in the app, MCP-first, SQLite as source of truth

Status: accepted (2026-12-11)

## Context
We want to analyse input documents (first use case: French public tenders) into
structured, sourced data that a person can query, cross-check and explore. The heavy
reading is done by an AI, but the person wants to bring their own AI client
(Claude Desktop, opencode, Copilot) rather than embed a model API in the app.

## Decision
- The app contains no AI and calls no model API. It exposes its capabilities as an
  MCP server (streamable HTTP); the user's MCP client does the analysis.
- The MCP server is the guardian of the data model: every write is validated against
  a YAML profile and must cite a source fragment.
- SQLite (one file per project) is the source of truth. Grafeo (embedded, Rust,
  Apache 2.0, Cypher/GQL) is a graph view rebuilt from SQLite.
- Human validation of facts happens in the UI (NiceGUI), never over MCP.
- Deployment with Docker compose: `core` (UI + MCP + storage, sole owner of the data
  volume) and `ingest` (official docling-serve image, stateless). Future modules are
  stateless and go through core's API.
- Everything in the codebase is in English.

## Consequences
- No API key or AI cost in the app; extraction quality depends on the client's model,
  hence strict server-side validation and deterministic checks.
- MCP responses must be paginated to fit client context windows.
- Only MCP tools are relied upon; prompts are optional because client support varies.
- Rejected alternatives: Neo4j (server to run, two stores to sync), Kùzu (abandoned
  in October 2025), SurrealDB (BSL licence), calling a model API from the app.
