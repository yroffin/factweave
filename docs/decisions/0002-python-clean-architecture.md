# ADR 0002: Python: clean architecture enforced by tooling

Status: accepted (2026-12-11)

## Context
Part of the code is written by AI agents. Without an explicit and checked rule, they
put logic wherever it is fastest to write (a FastAPI route, a NiceGUI callback, an MCP
tool handler, a raw SQL query, a script) and couple business rules to frameworks.
Python enforces no boundary between modules: anything can import anything. The code
becomes hard to test and each iteration breaks the previous one.

A rule written only in AGENT.md is not enough: agents forget it, and a human reviewer
misses a single stray import. The boundaries must be checked by tools that fail the
build, so that a violation is caught the moment it is written, by the agent itself.

## Decision

### Layers
The `factweave` package under src/ contains exactly three layers and one composition
root:

| Module           | Contains                                                    | May import                         |
|------------------|-------------------------------------------------------------|------------------------------------|
| `domain`         | entities, value objects, ports (`Protocol`), domain errors  | stdlib only (no I/O modules)       |
| `application`    | use cases, one class per use case                           | `domain`, stdlib                   |
| `infrastructure` | adapters: SQLite, Grafeo, docling-serve client, profile loader, MCP server, NiceGUI pages, settings | `application`, `domain`, frameworks |
| `main`           | composition root: builds adapters, injects them into use cases, starts the app | everything             |

Rules that go with it:
- Dependencies point inwards only: infrastructure -> application -> domain.
- Domain: dataclasses and `Protocol` only. No import of fastapi, starlette, nicegui,
  mcp, pydantic, yaml, httpx, grafeo, sqlite3 or any HTTP client.
- Application: depends on ports, never on an adapter or a framework. A use case
  receives its dependencies through its constructor; it never instantiates an adapter.
- Infrastructure is thin: a route, an MCP tool or a UI callback parses input, calls
  one use case and formats the output. No business rule (validation against the
  profile excepted, which is an adapter concern; the decision to accept or reject a
  fact belongs to the use case).
- Pydantic only in infrastructure (API and MCP inputs/outputs, profile validation,
  config). Use cases take and return domain types.
- No `dict` as a business object: create a named type.
- Nothing imports `factweave.main`.

### Checks
Each rule is backed by an automated check. Together they form the quality gate.

| Rule                                         | Check                                                        |
|----------------------------------------------|--------------------------------------------------------------|
| Dependency direction between layers          | import-linter `layers` contract                              |
| Domain and application free of frameworks    | import-linter `forbidden` contracts (third-party modules)    |
| Domain free of stdlib I/O (`sqlite3`, `urllib`, `http`, `socket`, `subprocess`) | architecture test (stdlib is not tracked by import-linter) |
| No module outside the three layers + `main`  | architecture test listing the top-level subpackages of `factweave` |
| Nothing imports `factweave.main`             | architecture test                                            |
| Full typing, no implicit `Any`               | `mypy --strict`, ruff `ANN`                                  |
| Use cases testable without frameworks        | application tests use in-memory fakes of the ports, no I/O   |

- import-linter contracts live in pyproject.toml. A new top-level module under
  `factweave` must be added to the contracts in the same commit; the architecture test
  fails until it is.
- The architecture tests live in `tests/architecture/` and parse source files with
  `ast` (no import of the code under test), so they run in milliseconds.
- The gate is `ruff check`, `ruff format --check`, `mypy`, `lint-imports`, `pytest`.
  An agent does not hand work back until it passes; CI runs the same commands when
  there is one.
- Weakening a contract (removing a forbidden module, adding an `ignore_imports`
  entry, a `# type: ignore` or a `# noqa` on an architecture rule) requires a new ADR
  or an explicit amendment of this one.

### Tests by layer
- `domain`: plain unit tests, no fakes needed.
- `application`: use cases with in-memory fakes implementing the ports. This is
  where acceptance criteria about business behaviour are tested.
- `infrastructure`: integration tests against the real adapter (temporary SQLite
  file, NiceGUI/FastAPI test client, MCP client), few and focused on wiring.

## Consequences
- An agent that puts a SQL query in a use case or imports pydantic in the domain gets
  an immediate, explicit failure naming the offending import, and fixes it before
  handing back.
- Business logic is testable without Docker, a database or a network.
- Swapping an adapter (Grafeo, docling-serve, the UI framework) does not touch the
  domain or the use cases.
- Cost: more files (port + adapter + fake) and some mapping code between pydantic
  models and domain types. Accepted: it is mechanical and cheap for agents to write.
- Limits: tools check imports and types, not intent. A business rule written inside
  an adapter with no forbidden import passes the gate; review remains needed for
  "thin infrastructure" and "no dict as a business object".
- Rejected alternatives: rules in AGENT.md only (not verified); a single flat package
  (no boundary at all); a separate distribution per layer (heavy packaging for one
  app, same result as import-linter).
