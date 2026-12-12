import json
import sqlite3
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fakes import sample_fragments

from factweave.domain.documents import DocumentFileName, DocumentStatus, Fragment
from factweave.domain.projects import ProjectName
from factweave.infrastructure.sqlite_documents import (
    SCHEMA_VERSION,
    SchemaTooNewError,
    SqliteDocumentStore,
)

DEMO = ProjectName("demo")
NOW = datetime(2026, 12, 12, 9, 0, tzinfo=UTC)


@pytest.fixture
def store(tmp_path: Path) -> SqliteDocumentStore:
    (tmp_path / "demo" / "files").mkdir(parents=True)
    return SqliteDocumentStore(tmp_path)


def database(tmp_path: Path) -> sqlite3.Connection:
    return sqlite3.connect(tmp_path / "demo" / "db.sqlite")


def test_reading_never_creates_the_database(store: SqliteDocumentStore, tmp_path: Path) -> None:
    assert store.list(DEMO) == []
    assert not store.exists(DEMO, DocumentFileName("a.pdf"))
    assert not (tmp_path / "demo" / "db.sqlite").exists()


def test_first_write_creates_the_schema_at_the_current_version(
    store: SqliteDocumentStore, tmp_path: Path
) -> None:
    store.add(DEMO, DocumentFileName("a.pdf"), NOW)
    with database(tmp_path) as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION == 1
        tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"document", "fragment"} <= tables


def test_add_list_and_exists(store: SqliteDocumentStore) -> None:
    first = store.add(DEMO, DocumentFileName("a.pdf"), NOW)
    second = store.add(DEMO, DocumentFileName("b.docx"), NOW)
    assert store.list(DEMO) == [first, second]
    assert first.status is DocumentStatus.IMPORTING
    assert store.exists(DEMO, DocumentFileName("b.docx"))
    assert not store.exists(DEMO, DocumentFileName("c.pdf"))


def test_complete_stores_fragments_in_order(store: SqliteDocumentStore, tmp_path: Path) -> None:
    document = store.add(DEMO, DocumentFileName("a.pdf"), NOW)
    fragments = [
        Fragment(0, "Rules\nDeadline", ("Rules",), (1,), ("#/texts/1",)),
        Fragment(1, "Durée\nQuatre ans", ("Durée",), (2, 3), ("#/texts/7", "#/tables/0")),
        Fragment(2, "No page", (), (), ()),
    ]
    store.complete(DEMO, document.id, fragments)

    [stored] = store.list(DEMO)
    assert stored.status is DocumentStatus.IMPORTED
    assert stored.fragment_count == 3
    with database(tmp_path) as db:
        rows = db.execute(
            "SELECT id, document_id, position, text, headings, pages, item_refs"
            " FROM fragment ORDER BY position"
        ).fetchall()
    assert [r[2] for r in rows] == [0, 1, 2]
    assert all(r[1] == document.id for r in rows)
    assert len({r[0] for r in rows}) == 3  # each fragment has its own fragment_id
    assert rows[1][3] == "Durée\nQuatre ans"
    assert json.loads(rows[1][4]) == ["Durée"]
    assert json.loads(rows[1][5]) == [2, 3]
    assert json.loads(rows[1][6]) == ["#/texts/7", "#/tables/0"]
    assert json.loads(rows[2][5]) == []


def test_fail_keeps_the_message(store: SqliteDocumentStore) -> None:
    document = store.add(DEMO, DocumentFileName("a.pdf"), NOW)
    store.fail(DEMO, document.id, "Import interrupted")
    [stored] = store.list(DEMO)
    assert stored.status is DocumentStatus.FAILED
    assert stored.error == "Import interrupted"
    assert stored.fragment_count == 0


def test_complete_is_atomic(store: SqliteDocumentStore) -> None:
    document = store.add(DEMO, DocumentFileName("a.pdf"), NOW)
    duplicate_positions = [*sample_fragments(1), *sample_fragments(1)]
    with pytest.raises(sqlite3.IntegrityError):
        store.complete(DEMO, document.id, duplicate_positions)
    [stored] = store.list(DEMO)
    assert stored.status is DocumentStatus.IMPORTING
    assert stored.fragment_count == 0


def test_imported_at_round_trips(store: SqliteDocumentStore) -> None:
    store.add(DEMO, DocumentFileName("a.pdf"), NOW)
    assert store.list(DEMO)[0].imported_at == NOW


def test_a_newer_schema_is_refused(store: SqliteDocumentStore, tmp_path: Path) -> None:
    store.add(DEMO, DocumentFileName("a.pdf"), NOW)
    with database(tmp_path) as db:
        db.execute(f"PRAGMA user_version = {SCHEMA_VERSION + 1}")
    with pytest.raises(SchemaTooNewError):
        store.list(DEMO)
