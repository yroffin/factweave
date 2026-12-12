"""Documents and fragments in projects/<name>/db.sqlite (ADR 0004 for the schema)."""

import json
import sqlite3
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

from factweave.domain.documents import (
    Document,
    DocumentFileName,
    DocumentStatus,
    Fragment,
)
from factweave.domain.projects import ProjectName

DATABASE_FILE = "db.sqlite"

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
)
SCHEMA_VERSION = len(MIGRATIONS)


class SchemaTooNewError(Exception):
    def __init__(self, path: Path, version: int) -> None:
        super().__init__(
            f"{path} has schema version {version}; this core knows up to {SCHEMA_VERSION}"
        )


def migrate(connection: sqlite3.Connection, path: Path) -> None:
    """Apply every migration above the stored version, one transaction each."""
    version: int = connection.execute("PRAGMA user_version").fetchone()[0]
    if version > SCHEMA_VERSION:
        raise SchemaTooNewError(path, version)
    for number in range(version + 1, SCHEMA_VERSION + 1):
        connection.execute("BEGIN")
        try:
            for statement in MIGRATIONS[number - 1]:
                connection.execute(statement)
            connection.execute(f"PRAGMA user_version = {number}")
        except BaseException:
            connection.execute("ROLLBACK")
            raise
        connection.execute("COMMIT")


class SqliteDocumentStore:
    def __init__(self, projects_root: Path) -> None:
        self._root = projects_root

    def _path(self, project: ProjectName) -> Path:
        return self._root / project.value / DATABASE_FILE

    @contextmanager
    def _connect(self, project: ProjectName) -> Iterator[sqlite3.Connection]:
        path = self._path(project)
        connection = sqlite3.connect(path, timeout=10, isolation_level=None)
        try:
            connection.execute("PRAGMA foreign_keys = ON")
            migrate(connection, path)
            yield connection
        finally:
            connection.close()

    @contextmanager
    def _transaction(self, project: ProjectName) -> Iterator[sqlite3.Connection]:
        with self._connect(project) as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                yield connection
            except BaseException:
                connection.execute("ROLLBACK")
                raise
            connection.execute("COMMIT")

    def add(
        self, project: ProjectName, file_name: DocumentFileName, imported_at: datetime
    ) -> Document:
        with self._transaction(project) as connection:
            cursor = connection.execute(
                "INSERT INTO document (file_name, status, imported_at) VALUES (?, ?, ?)",
                (file_name.value, DocumentStatus.IMPORTING.value, imported_at.isoformat()),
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
                """
                SELECT d.id, d.file_name, d.status, d.error, d.imported_at,
                       (SELECT COUNT(*) FROM fragment f WHERE f.document_id = d.id)
                FROM document d ORDER BY d.id
                """
            ).fetchall()
        return [
            Document(
                id=row[0],
                file_name=DocumentFileName(row[1]),
                status=DocumentStatus(row[2]),
                error=row[3],
                imported_at=datetime.fromisoformat(row[4]),
                fragment_count=row[5],
            )
            for row in rows
        ]

    def complete(
        self, project: ProjectName, document_id: int, fragments: Sequence[Fragment]
    ) -> None:
        with self._transaction(project) as connection:
            connection.executemany(
                """
                INSERT INTO fragment (document_id, position, text, headings, pages, item_refs)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        document_id,
                        fragment.position,
                        fragment.text,
                        json.dumps(list(fragment.headings), ensure_ascii=False),
                        json.dumps(list(fragment.pages)),
                        json.dumps(list(fragment.item_refs)),
                    )
                    for fragment in fragments
                ],
            )
            connection.execute(
                "UPDATE document SET status = ?, error = NULL WHERE id = ?",
                (DocumentStatus.IMPORTED.value, document_id),
            )

    def fail(self, project: ProjectName, document_id: int, error: str) -> None:
        with self._transaction(project) as connection:
            connection.execute(
                "UPDATE document SET status = ?, error = ? WHERE id = ?",
                (DocumentStatus.FAILED.value, error, document_id),
            )
