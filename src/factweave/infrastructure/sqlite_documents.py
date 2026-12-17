"""Documents and fragments in projects/<name>/db.sqlite (ADR 0004 for the schema)."""

import builtins
import json
import sqlite3
from collections.abc import Iterator, Sequence
from contextlib import AbstractContextManager, contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any

from factweave.domain.documents import (
    ArchiveCounts,
    CodeLocation,
    Document,
    DocumentCitedError,
    DocumentFileName,
    DocumentImportingError,
    DocumentIsImportingError,
    DocumentNotFoundError,
    DocumentStatus,
    Fragment,
    FragmentFilter,
    FragmentLocation,
    FragmentQuery,
    FragmentSource,
    ImportDurations,
    Importer,
    SearchHit,
    SearchPage,
    StoredFragment,
)
from factweave.domain.projects import ProjectName
from factweave.infrastructure.fragment_search import MATCH_END, MATCH_START, fts5_query, snippet

DATABASE_FILE = "db.sqlite"


def _bump_graph_source(table: str) -> tuple[str, ...]:
    """Triggers bumping graph_source_version on every insert, update or delete of a
    table. Written out in migration 9: never change them, add a migration instead."""
    return tuple(
        f"""
        CREATE TRIGGER graph_source_{table}_{event.lower()} AFTER {event} ON {table} BEGIN
            UPDATE graph_source_version SET value = value + 1 WHERE id = 1;
        END
        """
        for event in ("INSERT", "UPDATE", "DELETE")
    )


# Migration N brings the schema from version N-1 to N. Never edit a released migration.
MIGRATIONS: tuple[tuple[str, ...], ...] = (
    (
        """
        CREATE TABLE IF NOT EXISTS document (
            id INTEGER PRIMARY KEY,
            file_name TEXT NOT NULL UNIQUE,
            status TEXT NOT NULL CHECK (status IN ('importing', 'imported', 'failed')),
            error TEXT,
            imported_at TEXT NOT NULL
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS fragment (
            id INTEGER PRIMARY KEY,
            document_id INTEGER NOT NULL REFERENCES document (id),
            position INTEGER NOT NULL,
            text TEXT NOT NULL,
            headings TEXT NOT NULL,
            pages TEXT NOT NULL,
            item_refs TEXT NOT NULL,
            UNIQUE (document_id, position)
        )
        """,
    ),
    (
        """
        CREATE TABLE IF NOT EXISTS docling_document (
            document_id INTEGER PRIMARY KEY REFERENCES document (id),
            json TEXT NOT NULL
        )
        """,
        # AUTOINCREMENT: a fragment_id is never given again, even after a re-import
        # deleted the fragments holding the highest ids. SQLite cannot add it to an
        # existing table: the table is rebuilt, ids kept.
        """
        CREATE TABLE fragment_v2 (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            document_id INTEGER NOT NULL REFERENCES document (id),
            position INTEGER NOT NULL,
            text TEXT NOT NULL,
            headings TEXT NOT NULL,
            pages TEXT NOT NULL,
            item_refs TEXT NOT NULL,
            UNIQUE (document_id, position)
        )
        """,
        "INSERT INTO fragment_v2 SELECT id, document_id, position, text, headings, pages,"
        " item_refs FROM fragment",
        "DROP TABLE fragment",
        "ALTER TABLE fragment_v2 RENAME TO fragment",
    ),
    (
        # AUTOINCREMENT: a document id is never given again once the document is
        # deleted. Rebuilt like fragment in version 2; migrations run before foreign
        # keys are enforced, so the old table can be dropped under its references.
        """
        CREATE TABLE document_v3 (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            file_name TEXT NOT NULL UNIQUE,
            status TEXT NOT NULL CHECK (status IN ('importing', 'imported', 'failed')),
            error TEXT,
            imported_at TEXT NOT NULL
        )
        """,
        "INSERT INTO document_v3 SELECT id, file_name, status, error, imported_at FROM document",
        "DROP TABLE document",
        "ALTER TABLE document_v3 RENAME TO document",
    ),
    (
        # How long the import took, in whole seconds; NULL until imported.
        "ALTER TABLE document ADD COLUMN waited_seconds INTEGER",
        "ALTER TABLE document ADD COLUMN converted_seconds INTEGER",
    ),
    (
        # Full-text index of the fragments (spec: Searching fragments). External
        # content: the text stays in fragment only; triggers keep the index in step.
        # remove_diacritics 2: "delai" finds "délai"; case is ignored.
        """
        CREATE VIRTUAL TABLE fragment_fts USING fts5 (
            text, headings, content='fragment', content_rowid='id',
            tokenize='unicode61 remove_diacritics 2'
        )
        """,
        """
        CREATE TRIGGER fragment_fts_insert AFTER INSERT ON fragment BEGIN
            INSERT INTO fragment_fts (rowid, text, headings)
            VALUES (new.id, new.text, new.headings);
        END
        """,
        """
        CREATE TRIGGER fragment_fts_delete AFTER DELETE ON fragment BEGIN
            INSERT INTO fragment_fts (fragment_fts, rowid, text, headings)
            VALUES ('delete', old.id, old.text, old.headings);
        END
        """,
        "INSERT INTO fragment_fts (fragment_fts) VALUES ('rebuild')",
    ),
    (
        # Facts proposed over MCP (spec: facts.md). AUTOINCREMENT: ids never given again.
        # A project is bound to one profile by its first write: one row at most.
        """
        CREATE TABLE project_profile (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            name TEXT NOT NULL,
            version INTEGER NOT NULL
        )
        """,
        """
        CREATE TABLE run (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            created_at TEXT NOT NULL,
            client_name TEXT,
            client_version TEXT,
            note TEXT
        )
        """,
        """
        CREATE TABLE entity (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            type TEXT NOT NULL,
            label TEXT NOT NULL,
            run_id INTEGER NOT NULL REFERENCES run (id),
            status TEXT NOT NULL CHECK (status IN ('proposed', 'validated', 'rejected'))
        )
        """,
        """
        CREATE TABLE fact (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            entity_id INTEGER NOT NULL REFERENCES entity (id),
            attribute TEXT NOT NULL,
            value TEXT NOT NULL,
            unit TEXT,
            raw_text TEXT,
            fragment_id INTEGER NOT NULL REFERENCES fragment (id),
            run_id INTEGER NOT NULL REFERENCES run (id),
            status TEXT NOT NULL CHECK (status IN ('proposed', 'validated', 'rejected')),
            created_at TEXT NOT NULL
        )
        """,
        """
        CREATE TABLE relation (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            type TEXT NOT NULL,
            source_id INTEGER NOT NULL REFERENCES entity (id),
            target_id INTEGER NOT NULL REFERENCES entity (id),
            fragment_id INTEGER NOT NULL REFERENCES fragment (id),
            run_id INTEGER NOT NULL REFERENCES run (id),
            status TEXT NOT NULL CHECK (status IN ('proposed', 'validated', 'rejected'))
        )
        """,
        "CREATE INDEX fact_entity ON fact (entity_id)",
        "CREATE INDEX fact_fragment ON fact (fragment_id)",
        "CREATE INDEX relation_source ON relation (source_id)",
        "CREATE INDEX relation_target ON relation (target_id)",
        "CREATE INDEX relation_fragment ON relation (fragment_id)",
    ),
    (
        # Human review (spec: facts.md, Review): when a person last changed the status,
        # and the note written with it.
        "ALTER TABLE fact ADD COLUMN reviewed_at TEXT",
        "ALTER TABLE fact ADD COLUMN review_note TEXT",
        "ALTER TABLE relation ADD COLUMN reviewed_at TEXT",
        "ALTER TABLE relation ADD COLUMN review_note TEXT",
        "CREATE INDEX fact_run ON fact (run_id)",
    ),
    (
        # Alerts of the deterministic checks (spec: checks.md). An alert is known by its
        # check and its facts: fact_ids is the sorted JSON array of their ids.
        """
        CREATE TABLE alert (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            check_id TEXT NOT NULL,
            severity TEXT NOT NULL CHECK (severity IN ('info', 'warning', 'error')),
            message TEXT NOT NULL,
            fact_ids TEXT NOT NULL,
            entity_ids TEXT NOT NULL,
            created_at TEXT NOT NULL,
            dismissed_at TEXT,
            dismiss_note TEXT,
            UNIQUE (check_id, fact_ids)
        )
        """,
    ),
    (
        # Source of the graph projection (spec: graph.md, Rebuild): a counter bumped by
        # every change to what the graph holds; the graph stores the value it was built
        # from, and is rebuilt when they differ.
        """
        CREATE TABLE graph_source_version (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            value INTEGER NOT NULL
        )
        """,
        "INSERT INTO graph_source_version (id, value) VALUES (1, 0)",
        *_bump_graph_source("document"),
        *_bump_graph_source("entity"),
        *_bump_graph_source("fact"),
        *_bump_graph_source("relation"),
        *_bump_graph_source("alert"),
    ),
    (
        # Code archives (spec: Code archives): what imports a document, what its archive
        # held, and where each fragment of an archive sits. NULL for docling.
        "ALTER TABLE document ADD COLUMN importer TEXT NOT NULL DEFAULT 'docling'"
        " CHECK (importer IN ('docling', 'code'))",
        "ALTER TABLE document ADD COLUMN file_count INTEGER",
        "ALTER TABLE document ADD COLUMN error_count INTEGER",
        "ALTER TABLE document ADD COLUMN skipped_count INTEGER",
        "ALTER TABLE fragment ADD COLUMN language TEXT",
        "ALTER TABLE fragment ADD COLUMN path TEXT",
        "ALTER TABLE fragment ADD COLUMN line_start INTEGER",
        "ALTER TABLE fragment ADD COLUMN line_end INTEGER",
    ),
)
SCHEMA_VERSION = len(MIGRATIONS)

_DOCUMENT_COLUMNS = """
    d.id, d.file_name, d.status, d.error, d.imported_at, d.waited_seconds,
    d.converted_seconds,
    (SELECT COUNT(*) FROM fragment f WHERE f.document_id = d.id),
    (SELECT COALESCE(MAX(p.value), 0) FROM fragment f, json_each(f.pages) p
     WHERE f.document_id = d.id),
    d.importer, d.file_count, d.error_count, d.skipped_count
"""
_FRAGMENT_COLUMNS = (
    "f.id, f.position, f.text, f.headings, f.pages, f.item_refs, f.language, f.path,"
    " f.line_start, f.line_end"
)


def _document(row: tuple[Any, ...]) -> Document:
    return Document(
        id=row[0],
        file_name=DocumentFileName(row[1]),
        status=DocumentStatus(row[2]),
        error=row[3],
        imported_at=datetime.fromisoformat(row[4]),
        fragment_count=row[7],
        page_count=row[8],
        durations=None if row[5] is None or row[6] is None else ImportDurations(row[5], row[6]),
        importer=Importer(row[9]),
        archive=None if row[10] is None else ArchiveCounts(row[10], row[11], row[12]),
    )


def _code(row: Sequence[Any]) -> CodeLocation | None:
    """A code location from the columns language, path, line_start, line_end."""
    if row[0] is None:
        return None
    return CodeLocation(row[0], row[1], row[2], row[3])


def _stored_fragment(row: tuple[Any, ...]) -> StoredFragment:
    """A fragment from the columns of _FRAGMENT_COLUMNS."""
    return StoredFragment(
        id=row[0],
        fragment=Fragment(
            position=row[1],
            text=row[2],
            headings=tuple(json.loads(row[3])),
            pages=tuple(json.loads(row[4])),
            item_refs=tuple(json.loads(row[5])),
            code=_code(row[6:10]),
        ),
    )


def _filter_sql(fragment_filter: FragmentFilter) -> tuple[str, list[object]]:
    """WHERE clauses (on fragment alias f) and parameters for a fragment filter."""
    clauses: list[str] = []
    parameters: list[object] = []
    if fragment_filter.page is not None:
        clauses.append("EXISTS (SELECT 1 FROM json_each(f.pages) WHERE value = ?)")
        parameters.append(fragment_filter.page)
    if fragment_filter.section is not None:
        clauses.append("EXISTS (SELECT 1 FROM json_each(f.headings) WHERE value = ?)")
        parameters.append(fragment_filter.section)
    return "".join(f" AND {clause}" for clause in clauses), parameters


class SchemaTooNewError(Exception):
    def __init__(self, path: Path, version: int) -> None:
        super().__init__(
            f"{path} has schema version {version}; this core knows up to {SCHEMA_VERSION}"
        )


def _version(connection: sqlite3.Connection) -> int:
    return int(connection.execute("PRAGMA user_version").fetchone()[0])


def migrate(connection: sqlite3.Connection, path: Path) -> None:
    """Apply every migration above the stored version, one transaction each.

    Each migration takes the write lock and reads the version again under it: another
    connection (a page reading while an upload creates the database) may have applied
    it meanwhile.
    """
    version = _version(connection)
    if version > SCHEMA_VERSION:
        raise SchemaTooNewError(path, version)
    while version < SCHEMA_VERSION:
        connection.execute("BEGIN IMMEDIATE")
        try:
            version = _version(connection)
            if version < SCHEMA_VERSION:
                for statement in MIGRATIONS[version]:
                    connection.execute(statement)
                version += 1
                connection.execute(f"PRAGMA user_version = {version}")
        except BaseException:
            connection.execute("ROLLBACK")
            raise
        connection.execute("COMMIT")


@contextmanager
def connect(path: Path) -> Iterator[sqlite3.Connection]:
    """A connection to a project database, its schema up to date, foreign keys on."""
    connection = sqlite3.connect(path, timeout=10, isolation_level=None)
    try:
        migrate(connection, path)  # before foreign keys: tables may be rebuilt
        connection.execute("PRAGMA foreign_keys = ON")
        yield connection
    finally:
        connection.close()


@contextmanager
def write_transaction(path: Path) -> Iterator[sqlite3.Connection]:
    """A connection in a transaction holding the write lock (BEGIN IMMEDIATE)."""
    with connect(path) as connection:
        connection.execute("BEGIN IMMEDIATE")
        try:
            yield connection
        except BaseException:
            connection.execute("ROLLBACK")
            raise
        connection.execute("COMMIT")


def database_path(projects_root: Path, project: ProjectName) -> Path:
    return projects_root / project.value / DATABASE_FILE


def _citation_count(connection: sqlite3.Connection, document_id: int) -> int:
    """Facts and relations citing a fragment of the document."""
    row = connection.execute(
        """
        SELECT (SELECT COUNT(*) FROM fact WHERE fragment_id IN
                   (SELECT id FROM fragment WHERE document_id = :document))
             + (SELECT COUNT(*) FROM relation WHERE fragment_id IN
                   (SELECT id FROM fragment WHERE document_id = :document))
        """,
        {"document": document_id},
    ).fetchone()
    return int(row[0])


class SqliteDocumentStore:
    def __init__(self, projects_root: Path) -> None:
        self._root = projects_root

    def _path(self, project: ProjectName) -> Path:
        return database_path(self._root, project)

    def _connect(self, project: ProjectName) -> AbstractContextManager[sqlite3.Connection]:
        return connect(self._path(project))

    def _transaction(self, project: ProjectName) -> AbstractContextManager[sqlite3.Connection]:
        return write_transaction(self._path(project))

    def add(
        self,
        project: ProjectName,
        file_name: DocumentFileName,
        imported_at: datetime,
        importer: Importer = Importer.DOCLING,
    ) -> Document:
        with self._transaction(project) as connection:
            cursor = connection.execute(
                "INSERT INTO document (file_name, status, imported_at, importer)"
                " VALUES (?, ?, ?, ?)",
                (
                    file_name.value,
                    DocumentStatus.IMPORTING.value,
                    imported_at.isoformat(),
                    importer.value,
                ),
            )
            document_id = cursor.lastrowid
        assert document_id is not None
        return Document(
            id=document_id,
            file_name=file_name,
            status=DocumentStatus.IMPORTING,
            error=None,
            imported_at=imported_at,
            fragment_count=0,
            page_count=0,
            importer=importer,
        )

    def exists(self, project: ProjectName, file_name: DocumentFileName) -> bool:
        if not self._path(project).exists():
            return False
        with self._connect(project) as connection:
            row = connection.execute(
                "SELECT 1 FROM document WHERE file_name = ?", (file_name.value,)
            ).fetchone()
        return row is not None

    def list(self, project: ProjectName) -> list[Document]:
        if not self._path(project).exists():
            return []  # never create a database just to read it
        with self._connect(project) as connection:
            rows = connection.execute(
                f"SELECT {_DOCUMENT_COLUMNS} FROM document d ORDER BY d.id"
            ).fetchall()
        return [_document(row) for row in rows]

    def get(self, project: ProjectName, document_id: int) -> Document | None:
        if not self._path(project).exists():
            return None
        with self._connect(project) as connection:
            row = connection.execute(
                f"SELECT {_DOCUMENT_COLUMNS} FROM document d WHERE d.id = ?", (document_id,)
            ).fetchone()
        return None if row is None else _document(row)

    def count_fragments(
        self, project: ProjectName, document_id: int, fragment_filter: FragmentFilter
    ) -> int:
        if not self._path(project).exists():
            return 0
        where, parameters = _filter_sql(fragment_filter)
        with self._connect(project) as connection:
            row = connection.execute(
                f"SELECT COUNT(*) FROM fragment f WHERE f.document_id = ?{where}",
                [document_id, *parameters],
            ).fetchone()
        return int(row[0])

    def fragments(
        self,
        project: ProjectName,
        document_id: int,
        fragment_filter: FragmentFilter,
        offset: int,
        limit: int,
    ) -> builtins.list[StoredFragment]:
        if not self._path(project).exists():
            return []
        where, parameters = _filter_sql(fragment_filter)
        with self._connect(project) as connection:
            rows = connection.execute(
                f"""
                SELECT {_FRAGMENT_COLUMNS}
                FROM fragment f WHERE f.document_id = ?{where}
                ORDER BY f.position LIMIT ? OFFSET ?
                """,
                [document_id, *parameters, limit, offset],
            ).fetchall()
        return [_stored_fragment(row) for row in rows]

    def fragment_locations(
        self, project: ProjectName, document_id: int
    ) -> builtins.list[FragmentLocation]:
        if not self._path(project).exists():
            return []
        with self._connect(project) as connection:
            rows = connection.execute(
                """
                SELECT f.position, f.headings, f.pages FROM fragment f
                WHERE f.document_id = ? ORDER BY f.position
                """,
                (document_id,),
            ).fetchall()
        return [
            FragmentLocation(row[0], tuple(json.loads(row[1])), tuple(json.loads(row[2])))
            for row in rows
        ]

    def fragment_offset(
        self, project: ProjectName, document_id: int, fragment_id: int
    ) -> int | None:
        if not self._path(project).exists():
            return None
        with self._connect(project) as connection:
            row = connection.execute(
                """
                SELECT (SELECT COUNT(*) FROM fragment o
                        WHERE o.document_id = f.document_id AND o.position < f.position)
                FROM fragment f WHERE f.id = ? AND f.document_id = ?
                """,
                (fragment_id, document_id),
            ).fetchone()
        return None if row is None else int(row[0])

    def search(self, project: ProjectName, query: FragmentQuery) -> SearchPage:
        if not self._path(project).exists():
            return SearchPage([], 0, None)
        where = "fragment_fts MATCH ?"
        parameters: list[object] = [fts5_query(query.terms)]
        if query.document_id is not None:
            where += " AND f.document_id = ?"
            parameters.append(query.document_id)
        tables = "fragment_fts JOIN fragment f ON f.id = fragment_fts.rowid"
        with self._connect(project) as connection:
            total = int(
                connection.execute(
                    f"SELECT COUNT(*) FROM {tables} WHERE {where}", parameters
                ).fetchone()[0]
            )
            rows = connection.execute(
                f"""
                SELECT f.id, f.document_id, d.file_name, f.position, f.headings, f.pages,
                    highlight(fragment_fts, 0, ?, ?), f.language, f.path, f.line_start,
                    f.line_end
                FROM {tables} JOIN document d ON d.id = f.document_id
                WHERE {where}
                ORDER BY bm25(fragment_fts, 1.0, 2.0), f.document_id, f.position
                LIMIT ? OFFSET ?
                """,
                [MATCH_START, MATCH_END, *parameters, query.limit, query.offset],
            ).fetchall()
        hits = [
            SearchHit(
                fragment_id=row[0],
                document_id=row[1],
                file_name=DocumentFileName(row[2]),
                position=row[3],
                headings=tuple(json.loads(row[4])),
                pages=tuple(json.loads(row[5])),
                snippet=snippet(row[6]),
                code=_code(row[7:11]),
            )
            for row in rows
        ]
        next_offset = query.offset + len(hits)
        return SearchPage(hits, total, next_offset if hits and next_offset < total else None)

    def fragments_by_id(
        self, project: ProjectName, fragment_ids: Sequence[int]
    ) -> builtins.list[StoredFragment]:
        if not self._path(project).exists() or not fragment_ids:
            return []
        with self._connect(project) as connection:
            rows = connection.execute(
                f"""
                SELECT {_FRAGMENT_COLUMNS}
                FROM fragment f WHERE f.id IN ({", ".join("?" * len(fragment_ids))})
                """,
                list(fragment_ids),
            ).fetchall()
        return [_stored_fragment(row) for row in rows]

    def fragment_sources(
        self, project: ProjectName, fragment_ids: Sequence[int]
    ) -> builtins.list[FragmentSource]:
        if not self._path(project).exists() or not fragment_ids:
            return []
        with self._connect(project) as connection:
            rows = connection.execute(
                f"""
                SELECT f.id, d.id, d.file_name, f.pages, f.language, f.path, f.line_start,
                    f.line_end
                FROM fragment f JOIN document d ON d.id = f.document_id
                WHERE f.id IN ({", ".join("?" * len(fragment_ids))})
                """,
                list(fragment_ids),
            ).fetchall()
        return [
            FragmentSource(row[0], row[1], row[2], tuple(json.loads(row[3])), _code(row[4:8]))
            for row in rows
        ]

    def complete(
        self,
        project: ProjectName,
        document_id: int,
        fragments: Sequence[Fragment],
        docling_json: str | None,
        durations: ImportDurations | None = None,
        archive: ArchiveCounts | None = None,
    ) -> None:
        with self._transaction(project) as connection:
            connection.executemany(
                """
                INSERT INTO fragment (document_id, position, text, headings, pages, item_refs,
                    language, path, line_start, line_end)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        document_id,
                        fragment.position,
                        fragment.text,
                        json.dumps(list(fragment.headings), ensure_ascii=False),
                        json.dumps(list(fragment.pages)),
                        json.dumps(list(fragment.item_refs)),
                        *(
                            (None, None, None, None)
                            if fragment.code is None
                            else (
                                fragment.code.language,
                                fragment.code.path,
                                fragment.code.line_start,
                                fragment.code.line_end,
                            )
                        ),
                    )
                    for fragment in fragments
                ],
            )
            if docling_json is not None:
                connection.execute(
                    "INSERT INTO docling_document (document_id, json) VALUES (?, ?)",
                    (document_id, docling_json),
                )
            connection.execute(
                """
                UPDATE document SET status = ?, error = NULL, waited_seconds = ?,
                    converted_seconds = ?, file_count = ?, error_count = ?, skipped_count = ?
                WHERE id = ?
                """,
                (
                    DocumentStatus.IMPORTED.value,
                    None if durations is None else durations.waited_seconds,
                    None if durations is None else durations.converted_seconds,
                    None if archive is None else archive.file_count,
                    None if archive is None else archive.error_count,
                    None if archive is None else archive.skipped_count,
                    document_id,
                ),
            )

    def docling_json(self, project: ProjectName, document_id: int) -> str | None:
        if not self._path(project).exists():
            return None
        with self._connect(project) as connection:
            row = connection.execute(
                "SELECT json FROM docling_document WHERE document_id = ?", (document_id,)
            ).fetchone()
        return None if row is None else str(row[0])

    def docling_json_size(self, project: ProjectName, document_id: int) -> int | None:
        if not self._path(project).exists():
            return None
        with self._connect(project) as connection:
            row = connection.execute(
                "SELECT length(CAST(json AS BLOB)) FROM docling_document WHERE document_id = ?",
                (document_id,),
            ).fetchone()
        return None if row is None else int(row[0])

    def restart(self, project: ProjectName, document_id: int) -> Document:
        with self._transaction(project) as connection:  # BEGIN IMMEDIATE: one writer
            row = connection.execute(
                "SELECT file_name, status FROM document WHERE id = ?", (document_id,)
            ).fetchone()
            if row is None:
                raise DocumentNotFoundError(document_id)
            if row[1] == DocumentStatus.IMPORTING.value:
                raise DocumentImportingError(DocumentFileName(row[0]))
            citations = _citation_count(connection, document_id)
            if citations:
                raise DocumentCitedError(DocumentFileName(row[0]), citations)
            connection.execute("DELETE FROM fragment WHERE document_id = ?", (document_id,))
            connection.execute("DELETE FROM docling_document WHERE document_id = ?", (document_id,))
            connection.execute(
                """
                UPDATE document SET status = ?, error = NULL, waited_seconds = NULL,
                    converted_seconds = NULL, file_count = NULL, error_count = NULL,
                    skipped_count = NULL
                WHERE id = ?
                """,
                (DocumentStatus.IMPORTING.value, document_id),
            )
            row = connection.execute(
                f"SELECT {_DOCUMENT_COLUMNS} FROM document d WHERE d.id = ?", (document_id,)
            ).fetchone()
        return _document(row)

    def fail(self, project: ProjectName, document_id: int, error: str) -> None:
        with self._transaction(project) as connection:
            connection.execute(
                "UPDATE document SET status = ?, error = ? WHERE id = ?",
                (DocumentStatus.FAILED.value, error, document_id),
            )

    def delete(self, project: ProjectName, document_id: int) -> DocumentFileName:
        if not self._path(project).exists():
            raise DocumentNotFoundError(document_id)  # never create a database for it
        with self._transaction(project) as connection:  # BEGIN IMMEDIATE: one writer
            row = connection.execute(
                "SELECT file_name, status FROM document WHERE id = ?", (document_id,)
            ).fetchone()
            if row is None:
                raise DocumentNotFoundError(document_id)
            file_name = DocumentFileName(row[0])
            if row[1] == DocumentStatus.IMPORTING.value:
                raise DocumentIsImportingError(file_name)
            citations = _citation_count(connection, document_id)
            if citations:
                raise DocumentCitedError(file_name, citations)
            connection.execute("DELETE FROM fragment WHERE document_id = ?", (document_id,))
            connection.execute("DELETE FROM docling_document WHERE document_id = ?", (document_id,))
            connection.execute("DELETE FROM document WHERE id = ?", (document_id,))
        return file_name
