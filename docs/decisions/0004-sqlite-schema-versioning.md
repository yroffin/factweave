# ADR 0004: SQLite schema: created by core, versioned with user_version

Status: accepted (2026-12-12)

## Context
Each project has its own SQLite database (`projects/<name>/db.sqlite`, ADR 0001), the
source of truth. Its schema starts with the `document` and `fragment` tables and will
grow change after change (entity, relation, fact, run, alert). Databases created by an
older version of `core` must keep working after an upgrade.

## Decision
- The SQLite adapter owns the schema. It opens a project database with the stdlib
  `sqlite3` module, no ORM and no migration tool.
- The schema version is stored in the database itself with `PRAGMA user_version`.
- The adapter holds an ordered list of migrations; migration N brings the schema from
  version N-1 to N. On opening, it applies every migration above the stored version,
  in one transaction each, then sets `user_version`.
- Migration 1 creates the first tables with `CREATE TABLE IF NOT EXISTS`.
- A migration is never edited once released: a schema change is a new migration.
- A database with a version above the one `core` knows is refused with a clear error
  (no downgrade).

## Consequences
- No extra dependency; the schema is plain SQL, readable in one file.
- Every database upgrades itself when a project is opened.
- Tests can open a temporary database and check the schema version.
- Rejected alternatives: Alembic and SQLAlchemy (heavy for one embedded file per
  project, and an ORM would leak into use cases); recreating the database on schema
  change (SQLite is the source of truth, data must not be lost).
