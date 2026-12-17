import json
import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fakes import sample_fragments

from factweave.domain.documents import (
    ArchiveCounts,
    CodeLocation,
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
    NoSearchWordError,
)
from factweave.domain.projects import ProjectName
from factweave.infrastructure import sqlite_documents
from factweave.infrastructure.sqlite_documents import (
    MIGRATIONS,
    SCHEMA_VERSION,
    SchemaTooNewError,
    SqliteDocumentStore,
    migrate,
)

DEMO = ProjectName("demo")
NOW = datetime(2026, 12, 12, 9, 0, tzinfo=UTC)


@pytest.fixture
def store(tmp_path: Path) -> SqliteDocumentStore:
    (tmp_path / "demo" / "files").mkdir(parents=True)
    return SqliteDocumentStore(tmp_path)


def database(tmp_path: Path) -> sqlite3.Connection:
    return sqlite3.connect(tmp_path / "demo" / "db.sqlite")


def docling_json(tmp_path: Path, document_id: int) -> str | None:
    with database(tmp_path) as db:
        row = db.execute(
            "SELECT json FROM docling_document WHERE document_id = ?", (document_id,)
        ).fetchone()
    return None if row is None else str(row[0])


def test_reading_never_creates_the_database(store: SqliteDocumentStore, tmp_path: Path) -> None:
    assert store.list(DEMO) == []
    assert not store.exists(DEMO, DocumentFileName("a.pdf"))
    assert not (tmp_path / "demo" / "db.sqlite").exists()


def test_first_write_creates_the_schema_at_the_current_version(
    store: SqliteDocumentStore, tmp_path: Path
) -> None:
    store.add(DEMO, DocumentFileName("a.pdf"), NOW)
    with database(tmp_path) as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION == 10
        tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"document", "fragment", "docling_document", "graph_source_version"} <= tables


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
    store.complete(DEMO, document.id, fragments, '{"name": "Règlement"}')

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
    assert docling_json(tmp_path, document.id) == '{"name": "Règlement"}'


def test_fail_keeps_the_message(store: SqliteDocumentStore) -> None:
    document = store.add(DEMO, DocumentFileName("a.pdf"), NOW)
    store.fail(DEMO, document.id, "Import interrupted")
    [stored] = store.list(DEMO)
    assert stored.status is DocumentStatus.FAILED
    assert stored.error == "Import interrupted"
    assert stored.fragment_count == 0


def test_complete_is_atomic(store: SqliteDocumentStore, tmp_path: Path) -> None:
    document = store.add(DEMO, DocumentFileName("a.pdf"), NOW)
    duplicate_positions = [*sample_fragments(1), *sample_fragments(1)]
    with pytest.raises(sqlite3.IntegrityError):
        store.complete(DEMO, document.id, duplicate_positions, "{}")
    [stored] = store.list(DEMO)
    assert stored.status is DocumentStatus.IMPORTING
    assert stored.fragment_count == 0
    assert docling_json(tmp_path, document.id) is None


def test_complete_with_a_second_json_stores_nothing(
    store: SqliteDocumentStore, tmp_path: Path
) -> None:
    document = store.add(DEMO, DocumentFileName("a.pdf"), NOW)
    with database(tmp_path) as db:  # a JSON row already there makes the insert fail
        db.execute(
            "INSERT INTO docling_document (document_id, json) VALUES (?, ?)", (document.id, "{}")
        )
    with pytest.raises(sqlite3.IntegrityError):
        store.complete(DEMO, document.id, sample_fragments(2), "{}")
    [stored] = store.list(DEMO)
    assert (stored.status, stored.fragment_count) == (DocumentStatus.IMPORTING, 0)


def test_restart_deletes_fragments_and_json(store: SqliteDocumentStore, tmp_path: Path) -> None:
    document = store.add(DEMO, DocumentFileName("a.pdf"), NOW)
    store.complete(DEMO, document.id, sample_fragments(3), "{}")
    old_ids = {s.id for s in store.fragments(DEMO, document.id, FragmentFilter(), 0, 20)}
    restarted = store.restart(DEMO, document.id)
    assert (restarted.id, restarted.file_name) == (document.id, document.file_name)
    assert (restarted.status, restarted.error, restarted.fragment_count) == (
        DocumentStatus.IMPORTING,
        None,
        0,
    )
    assert store.list(DEMO) == [restarted]
    assert docling_json(tmp_path, document.id) is None
    store.complete(DEMO, document.id, sample_fragments(2), "{}")  # a new import fits
    assert store.list(DEMO)[0].fragment_count == 2
    new_ids = {s.id for s in store.fragments(DEMO, document.id, FragmentFilter(), 0, 20)}
    assert min(new_ids) > max(old_ids)  # a fragment_id is never given again


def test_restart_clears_the_error(store: SqliteDocumentStore) -> None:
    document = store.add(DEMO, DocumentFileName("a.pdf"), NOW)
    store.fail(DEMO, document.id, "Bad PDF")
    assert store.restart(DEMO, document.id).error is None


def test_a_version_1_database_is_upgraded_and_keeps_its_data(
    store: SqliteDocumentStore, tmp_path: Path
) -> None:
    with database(tmp_path) as db:  # what a core knowing only migration 1 created
        for statement in MIGRATIONS[0]:
            db.execute(statement)
        db.execute(
            "INSERT INTO document (id, file_name, status, imported_at)"
            " VALUES (1, 'old.pdf', 'imported', ?)",
            (NOW.isoformat(),),
        )
        db.execute(
            "INSERT INTO fragment (document_id, position, text, headings, pages, item_refs)"
            " VALUES (1, 0, 'old text', '[\"Old\"]', '[1]', '[]')"
        )
        db.execute("PRAGMA user_version = 1")
    [document] = store.list(DEMO)
    assert (document.file_name.value, document.fragment_count) == ("old.pdf", 1)
    assert store.fragments(DEMO, 1, FragmentFilter(), 0, 20)[0].fragment.text == "old text"
    with database(tmp_path) as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
    assert docling_json(tmp_path, 1) is None
    store.restart(DEMO, 1)
    store.complete(DEMO, 1, sample_fragments(1), "{}")
    [renewed] = store.fragments(DEMO, 1, FragmentFilter(), 0, 20)
    assert renewed.id > 1  # the upgraded table does not give the old id again


def test_imported_at_round_trips(store: SqliteDocumentStore) -> None:
    store.add(DEMO, DocumentFileName("a.pdf"), NOW)
    assert store.list(DEMO)[0].imported_at == NOW


def test_a_newer_schema_is_refused(store: SqliteDocumentStore, tmp_path: Path) -> None:
    store.add(DEMO, DocumentFileName("a.pdf"), NOW)
    with database(tmp_path) as db:
        db.execute(f"PRAGMA user_version = {SCHEMA_VERSION + 1}")
    with pytest.raises(SchemaTooNewError):
        store.list(DEMO)


def imported_document(store: SqliteDocumentStore, fragments: list[Fragment]) -> int:
    document = store.add(DEMO, DocumentFileName("rc.pdf"), NOW)
    store.complete(DEMO, document.id, fragments, "{}")
    return document.id


LOCATED = [
    Fragment(0, "intro", (), (1,), ()),
    Fragment(1, "a", ("Règlement",), (1, 2), ("#/texts/1",)),
    Fragment(2, "b", ("Règlement", "Article 2"), (3,), ()),
    Fragment(3, "c", ("Annexe",), (), ()),
]


def test_reading_fragments_never_creates_the_database(
    store: SqliteDocumentStore, tmp_path: Path
) -> None:
    assert store.get(DEMO, 1) is None
    assert store.count_fragments(DEMO, 1, FragmentFilter()) == 0
    assert store.fragments(DEMO, 1, FragmentFilter(), 0, 20) == []
    assert store.fragment_locations(DEMO, 1) == []
    assert not (tmp_path / "demo" / "db.sqlite").exists()


def test_get_and_page_count(store: SqliteDocumentStore) -> None:
    document_id = imported_document(store, LOCATED)
    document = store.get(DEMO, document_id)
    assert document is not None
    assert (document.fragment_count, document.page_count) == (4, 3)
    assert store.list(DEMO) == [document]
    assert store.get(DEMO, document_id + 1) is None


def test_page_count_is_zero_without_pages(store: SqliteDocumentStore) -> None:
    document_id = imported_document(store, [Fragment(0, "html", (), (), ())])
    document = store.get(DEMO, document_id)
    assert document is not None
    assert document.page_count == 0


def test_fragments_keep_their_ids_order_and_fields(store: SqliteDocumentStore) -> None:
    document_id = imported_document(store, LOCATED)
    stored = store.fragments(DEMO, document_id, FragmentFilter(), 0, 20)
    assert [s.fragment for s in stored] == LOCATED
    assert len({s.id for s in stored}) == 4
    assert [
        s.fragment.position for s in store.fragments(DEMO, document_id, FragmentFilter(), 1, 2)
    ] == [1, 2]


@pytest.mark.parametrize(
    ("fragment_filter", "positions"),
    [
        (FragmentFilter(page=1), [0, 1]),
        (FragmentFilter(section="Règlement"), [1, 2]),
        (FragmentFilter(section="Article 2"), [2]),
        (FragmentFilter(page=3, section="Règlement"), [2]),
        (FragmentFilter(page=9), []),
    ],
)
def test_fragment_filters(
    store: SqliteDocumentStore, fragment_filter: FragmentFilter, positions: list[int]
) -> None:
    document_id = imported_document(store, LOCATED)
    stored = store.fragments(DEMO, document_id, fragment_filter, 0, 20)
    assert [s.fragment.position for s in stored] == positions
    assert store.count_fragments(DEMO, document_id, fragment_filter) == len(positions)


def test_fragment_locations(store: SqliteDocumentStore) -> None:
    document_id = imported_document(store, LOCATED)
    assert store.fragment_locations(DEMO, document_id) == [
        FragmentLocation(f.position, f.headings, f.pages) for f in LOCATED
    ]


def test_restart_refuses_a_document_importing_or_unknown(store: SqliteDocumentStore) -> None:
    document = store.add(DEMO, DocumentFileName("a.pdf"), NOW)
    with pytest.raises(DocumentImportingError):
        store.restart(DEMO, document.id)
    with pytest.raises(DocumentNotFoundError):
        store.restart(DEMO, document.id + 1)


def test_docling_json_and_its_size_in_utf8_bytes(store: SqliteDocumentStore) -> None:
    assert store.docling_json(DEMO, 1) is None  # no database yet
    assert store.docling_json_size(DEMO, 1) is None
    document = store.add(DEMO, DocumentFileName("a.pdf"), NOW)
    assert store.docling_json(DEMO, document.id) is None
    assert store.docling_json_size(DEMO, document.id) is None
    store.complete(DEMO, document.id, sample_fragments(1), '{"name": "Règlement"}')
    assert store.docling_json(DEMO, document.id) == '{"name": "Règlement"}'
    assert store.docling_json_size(DEMO, document.id) == len('{"name": "Règlement"}'.encode())


# ---------------------------------------------------------------- delete (change 0009)


def test_delete_removes_the_document_its_fragments_and_json(
    store: SqliteDocumentStore, tmp_path: Path
) -> None:
    kept = imported_document(store, sample_fragments(1))
    document = store.add(DEMO, DocumentFileName("gone.pdf"), NOW)
    store.complete(DEMO, document.id, sample_fragments(2), "{}")

    assert store.delete(DEMO, document.id) == DocumentFileName("gone.pdf")

    assert [d.id for d in store.list(DEMO)] == [kept]
    assert store.fragments(DEMO, document.id, FragmentFilter(), 0, 20) == []
    assert docling_json(tmp_path, document.id) is None
    assert not store.exists(DEMO, DocumentFileName("gone.pdf"))
    assert store.count_fragments(DEMO, kept, FragmentFilter()) == 1


def test_delete_refuses_an_unknown_or_importing_document(store: SqliteDocumentStore) -> None:
    document = store.add(DEMO, DocumentFileName("a.pdf"), NOW)
    with pytest.raises(DocumentNotFoundError):
        store.delete(DEMO, document.id + 1)
    with pytest.raises(DocumentIsImportingError, match=r"Document a\.pdf is importing"):
        store.delete(DEMO, document.id)
    assert [d.id for d in store.list(DEMO)] == [document.id]


def test_delete_in_a_project_without_database_creates_none(
    store: SqliteDocumentStore, tmp_path: Path
) -> None:
    with pytest.raises(DocumentNotFoundError):
        store.delete(DEMO, 1)
    assert not (tmp_path / "demo" / "db.sqlite").exists()


def test_ids_of_a_deleted_document_are_never_given_again(store: SqliteDocumentStore) -> None:
    store.add(DEMO, DocumentFileName("a.pdf"), NOW)
    last = store.add(DEMO, DocumentFileName("b.pdf"), NOW)
    store.complete(DEMO, last.id, sample_fragments(2), "{}")
    old_fragments = {s.id for s in store.fragments(DEMO, last.id, FragmentFilter(), 0, 20)}
    store.delete(DEMO, last.id)

    renewed = store.add(DEMO, DocumentFileName("b.pdf"), NOW)
    store.complete(DEMO, renewed.id, sample_fragments(2), "{}")

    assert renewed.id > last.id
    new_fragments = {s.id for s in store.fragments(DEMO, renewed.id, FragmentFilter(), 0, 20)}
    assert min(new_fragments) > max(old_fragments)


def test_a_version_2_database_is_upgraded_and_never_gives_a_deleted_id_again(
    store: SqliteDocumentStore, tmp_path: Path
) -> None:
    with database(tmp_path) as db:  # what a core knowing migrations 1 and 2 created
        for migration in MIGRATIONS[:2]:
            for statement in migration:
                db.execute(statement)
        for document_id, name in [(1, "a.pdf"), (2, "b.pdf")]:
            db.execute(
                "INSERT INTO document (id, file_name, status, imported_at)"
                " VALUES (?, ?, 'imported', ?)",
                (document_id, name, NOW.isoformat()),
            )
            db.execute(
                "INSERT INTO fragment (document_id, position, text, headings, pages, item_refs)"
                " VALUES (?, 0, 'text', '[]', '[]', '[]')",
                (document_id,),
            )
        db.execute("INSERT INTO docling_document (document_id, json) VALUES (2, '{}')")
        db.execute("PRAGMA user_version = 2")

    assert [(d.id, d.fragment_count) for d in store.list(DEMO)] == [(1, 1), (2, 1)]
    store.delete(DEMO, 2)
    assert store.add(DEMO, DocumentFileName("c.pdf"), NOW).id == 3
    with database(tmp_path) as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []


def test_the_durations_are_stored_with_the_fragments(store: SqliteDocumentStore) -> None:
    document = store.add(DEMO, DocumentFileName("a.pdf"), NOW)
    assert document.durations is None
    store.complete(DEMO, document.id, sample_fragments(1), "{}", ImportDurations(12, 313))
    stored = store.get(DEMO, document.id)
    assert stored is not None
    assert stored.durations == ImportDurations(waited_seconds=12, converted_seconds=313)
    assert store.list(DEMO)[0].durations == ImportDurations(12, 313)


def test_failed_durations_leave_nothing_stored(store: SqliteDocumentStore) -> None:
    document = store.add(DEMO, DocumentFileName("a.pdf"), NOW)
    duplicate_positions = [*sample_fragments(1), *sample_fragments(1)]
    with pytest.raises(sqlite3.IntegrityError):
        store.complete(DEMO, document.id, duplicate_positions, "{}", ImportDurations(1, 2))
    stored = store.get(DEMO, document.id)
    assert stored is not None
    assert stored.durations is None
    assert stored.status is DocumentStatus.IMPORTING


def test_a_restart_clears_the_durations(store: SqliteDocumentStore) -> None:
    document = store.add(DEMO, DocumentFileName("a.pdf"), NOW)
    store.complete(DEMO, document.id, sample_fragments(1), "{}", ImportDurations(1, 2))
    assert store.restart(DEMO, document.id).durations is None
    store.complete(DEMO, document.id, sample_fragments(1), "{}", ImportDurations(3, 4))
    stored = store.get(DEMO, document.id)
    assert stored is not None
    assert stored.durations == ImportDurations(3, 4)


def test_a_version_3_database_is_upgraded_without_durations(
    store: SqliteDocumentStore, tmp_path: Path
) -> None:
    with database(tmp_path) as db:  # what a core knowing migrations 1 to 3 created
        for migration in MIGRATIONS[:3]:
            for statement in migration:
                db.execute(statement)
        db.execute(
            "INSERT INTO document (id, file_name, status, imported_at)"
            " VALUES (1, 'a.pdf', 'imported', ?)",
            (NOW.isoformat(),),
        )
        db.execute(
            "INSERT INTO fragment (document_id, position, text, headings, pages, item_refs)"
            " VALUES (1, 0, 'text', '[]', '[1]', '[]')"
        )
        db.execute("PRAGMA user_version = 3")

    [document] = store.list(DEMO)
    assert (document.id, document.fragment_count, document.page_count) == (1, 1, 1)
    assert document.durations is None
    assert store.fragments(DEMO, 1, FragmentFilter(), 0, 20)[0].fragment.text == "text"
    with database(tmp_path) as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION


def test_a_migration_applied_meanwhile_by_another_connection_is_not_applied_again(
    store: SqliteDocumentStore, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A page reads the database while an upload creates it: each migration runs once."""
    path = tmp_path / "demo" / "db.sqlite"
    real_version = sqlite_documents._version
    reads: list[int] = []

    def read_before_the_other_migrated(connection: sqlite3.Connection) -> int:
        reads.append(1)
        return SCHEMA_VERSION - 1 if len(reads) == 1 else real_version(connection)

    with closing(sqlite3.connect(path, isolation_level=None)) as other:
        migrate(other, path)
    monkeypatch.setattr(sqlite_documents, "_version", read_before_the_other_migrated)
    with closing(sqlite3.connect(path, isolation_level=None)) as late:
        migrate(late, path)  # saw the version before, finds the schema done under the lock
        assert real_version(late) == SCHEMA_VERSION


# Searching fragments (change 0001)


def search_ids(store: SqliteDocumentStore, text: str, document_id: int | None = None) -> list[int]:
    return [hit.fragment_id for hit in store.search(DEMO, FragmentQuery(text, document_id)).hits]


def imported_named(store: SqliteDocumentStore, name: str, fragments: list[Fragment]) -> list[int]:
    document = store.add(DEMO, DocumentFileName(name), NOW)
    store.complete(DEMO, document.id, fragments, "{}")
    return [s.id for s in store.fragments(DEMO, document.id, FragmentFilter(), 0, 50)]


def test_a_version_4_database_is_upgraded_and_its_fragments_are_searchable(
    store: SqliteDocumentStore, tmp_path: Path
) -> None:
    with database(tmp_path) as db:  # what a core knowing migrations 1 to 4 created
        for migration in MIGRATIONS[:4]:
            for statement in migration:
                db.execute(statement)
        db.execute(
            "INSERT INTO document (id, file_name, status, imported_at)"
            " VALUES (1, 'rc.pdf', 'imported', ?)",
            (NOW.isoformat(),),
        )
        db.execute(
            "INSERT INTO fragment (id, document_id, position, text, headings, pages, item_refs)"
            " VALUES (7, 1, 0, 'Le délai de remise', '[\"Règlement\"]', '[2]', '[]'),"
            " (8, 1, 1, 'Autre chose', '[]', '[3]', '[]')"
        )
        db.execute("PRAGMA user_version = 4")

    page = store.search(DEMO, FragmentQuery("délai"))
    assert (page.total, page.next_offset) == (1, None)
    [hit] = page.hits
    assert (hit.fragment_id, hit.document_id, hit.file_name.value) == (7, 1, "rc.pdf")
    assert (hit.position, hit.headings, hit.pages) == (0, ("Règlement",), (2,))
    assert hit.snippet == "Le [délai] de remise"
    with database(tmp_path) as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION == 10


def test_searching_never_creates_the_database(store: SqliteDocumentStore, tmp_path: Path) -> None:
    assert store.search(DEMO, FragmentQuery("délai")).total == 0
    assert store.fragments_by_id(DEMO, [1]) == []
    assert not (tmp_path / "demo" / "db.sqlite").exists()


@pytest.mark.parametrize("query", ["delai", "DÉLAI", "délai", "Délai", "de\u0301lai"])
def test_case_and_accents_are_ignored(store: SqliteDocumentStore, query: str) -> None:
    ids = imported_named(
        store,
        "rc.pdf",
        [
            Fragment(0, "Le délai", (), (), ()),
            Fragment(1, "Le DELAI", (), (), ()),
            Fragment(2, "Autre", (), (), ()),
        ],
    )
    assert sorted(search_ids(store, query)) == ids[:2]


def test_a_prefix_finds_longer_words(store: SqliteDocumentStore) -> None:
    ids = imported_named(
        store,
        "rc.pdf",
        [Fragment(0, "Les pénalités de retard", (), (), ()), Fragment(1, "pénal", (), (), ())],
    )
    assert search_ids(store, "pénalit*") == ids[:1]
    assert search_ids(store, "pénalit") == []


def test_a_phrase_needs_its_words_together(store: SqliteDocumentStore) -> None:
    ids = imported_named(
        store,
        "rc.pdf",
        [
            Fragment(0, "La visite obligatoire du site", (), (), ()),
            Fragment(1, "La visite du site est obligatoire", (), (), ()),
        ],
    )
    assert search_ids(store, '"visite obligatoire"') == ids[:1]
    assert sorted(search_ids(store, "obligatoire visite")) == ids  # words in any order


def test_or_finds_either_word(store: SqliteDocumentStore) -> None:
    ids = imported_named(
        store,
        "rc.pdf",
        [
            Fragment(0, "Le lycée", (), (), ()),
            Fragment(1, "La gendarmerie", (), (), ()),
            Fragment(2, "La mairie", (), (), ()),
        ],
    )
    assert sorted(search_ids(store, "lycée OR gendarmerie")) == ids[:2]
    assert search_ids(store, "lycée gendarmerie") == []  # without OR, all words are needed


@pytest.mark.parametrize(
    "query",
    ['"', "(", "NEAR(", "a:b", "-x", "text:x", "x AND", "NOT x", "^x", "x OR OR", '"x" *', "{x}"],
)
def test_no_query_raises_an_fts5_error(store: SqliteDocumentStore, query: str) -> None:
    imported_named(store, "rc.pdf", [Fragment(0, "a b x near text", (), (), ())])
    try:
        page = store.search(DEMO, FragmentQuery(query))
    except NoSearchWordError:
        return
    assert page.total == len(page.hits)


def test_a_word_in_the_headings_ranks_above_the_same_word_in_the_text(
    store: SqliteDocumentStore,
) -> None:
    in_text, in_headings = imported_named(
        store,
        "rc.pdf",
        [
            Fragment(0, "lycée", ("bâtiment",), (), ()),
            Fragment(1, "bâtiment", ("lycée",), (), ()),
        ],
    )
    assert search_ids(store, "lycée") == [in_headings, in_text]


def test_equal_ranks_follow_the_document_order(store: SqliteDocumentStore) -> None:
    first = imported_named(store, "a.pdf", [Fragment(i, "délai", (), (), ()) for i in range(3)])
    second = imported_named(store, "b.pdf", [Fragment(0, "délai", (), (), ())])
    assert search_ids(store, "délai") == first + second


def test_reimport_and_deletion_keep_the_index_in_step(store: SqliteDocumentStore) -> None:
    old = imported_named(store, "rc.pdf", [Fragment(0, "délai", (), (), ())])
    kept = imported_named(store, "cctp.pdf", [Fragment(0, "délai", (), (), ())])
    [document, other] = store.list(DEMO)
    store.restart(DEMO, document.id)
    assert search_ids(store, "délai") == kept
    store.complete(DEMO, document.id, [Fragment(0, "nouveau délai", (), (), ())], "{}")
    [new] = search_ids(store, "nouveau")
    assert new not in old
    assert sorted(search_ids(store, "délai")) == sorted([new, *kept])
    store.delete(DEMO, other.id)
    assert search_ids(store, "délai") == [new]


def test_document_id_restricts_the_hits(store: SqliteDocumentStore) -> None:
    first = imported_named(store, "a.pdf", [Fragment(0, "délai", (), (), ())])
    second = imported_named(store, "b.pdf", [Fragment(0, "délai", (), (), ())])
    [a, b] = store.list(DEMO)
    assert search_ids(store, "délai", a.id) == first
    assert search_ids(store, "délai", b.id) == second


def test_search_is_paginated(store: SqliteDocumentStore) -> None:
    ids = imported_named(store, "rc.pdf", [Fragment(i, "délai", (), (), ()) for i in range(5)])
    first = store.search(DEMO, FragmentQuery("délai", limit=2))
    last = store.search(DEMO, FragmentQuery("délai", offset=4, limit=2))
    beyond = store.search(DEMO, FragmentQuery("délai", offset=9, limit=2))
    assert ([h.fragment_id for h in first.hits], first.total, first.next_offset) == (ids[:2], 5, 2)
    assert ([h.fragment_id for h in last.hits], last.next_offset) == (ids[4:], None)
    assert (beyond.hits, beyond.total, beyond.next_offset) == ([], 5, None)


def test_snippets_are_short_and_mark_the_matches(store: SqliteDocumentStore) -> None:
    text = "Préambule. " * 100 + "Le délai de remise des offres. " + "Suite. " * 100
    imported_named(store, "rc.pdf", [Fragment(0, text, ("Règlement",), (1,), ())])
    [hit] = store.search(DEMO, FragmentQuery("délai remise")).hits
    assert len(hit.snippet) <= 300
    assert "Le [délai] de [remise] des offres." in hit.snippet
    assert hit.snippet.startswith("…") and hit.snippet.endswith("…")


def test_fragments_by_id(store: SqliteDocumentStore) -> None:
    ids = imported_named(store, "rc.pdf", LOCATED)
    found = store.fragments_by_id(DEMO, [ids[2], ids[0], 999])
    assert sorted((s.id, s.fragment) for s in found) == [(ids[0], LOCATED[0]), (ids[2], LOCATED[2])]


def test_fragment_sources_give_the_document_and_pages(store: SqliteDocumentStore) -> None:
    assert store.fragment_sources(DEMO, [1]) == []  # no database yet
    document_id = imported_document(store, LOCATED)
    ids = [s.id for s in store.fragments(DEMO, document_id, FragmentFilter(), 0, 20)]
    sources = sorted(
        store.fragment_sources(DEMO, [ids[1], ids[3], 999]), key=lambda s: s.fragment_id
    )
    assert sources == [
        FragmentSource(ids[1], document_id, "rc.pdf", (1, 2)),
        FragmentSource(ids[3], document_id, "rc.pdf", ()),
    ]
    assert store.fragment_sources(DEMO, []) == []


def test_a_version_9_database_gets_importers_and_code_locations(
    store: SqliteDocumentStore, tmp_path: Path
) -> None:
    with database(tmp_path) as db:  # what a core knowing migrations 1 to 9 created
        for migration in MIGRATIONS[:9]:
            for statement in migration:
                db.execute(statement)
        db.execute(
            "INSERT INTO document (id, file_name, status, imported_at)"
            " VALUES (1, 'rc.pdf', 'imported', ?)",
            (NOW.isoformat(),),
        )
        db.execute(
            "INSERT INTO fragment (id, document_id, position, text, headings, pages, item_refs)"
            " VALUES (7, 1, 0, 'Le délai', '[]', '[2]', '[]')"
        )
        db.execute("PRAGMA user_version = 9")

    [document] = store.list(DEMO)
    assert (document.importer, document.archive) == (Importer.DOCLING, None)
    [fragment] = store.fragments_by_id(DEMO, [7])
    assert fragment.fragment.code is None
    [source] = store.fragment_sources(DEMO, [7])
    assert source.code is None


CODE = [
    Fragment(
        0,
        "# file: app/a.py, lines 3-9\ndef create(): pass",
        ("app/a.py", "create"),
        (),
        (),
        CodeLocation("python", "app/a.py", 3, 9),
    ),
    Fragment(
        1,
        "# file: db/s.sql, lines 1-1\nCREATE TABLE users (id int);",
        ("db/s.sql", "CREATE TABLE users"),
        (),
        (),
        CodeLocation("sql", "db/s.sql", 1, 1),
    ),
]


def test_a_code_archive_keeps_its_importer_counts_and_code_locations(
    store: SqliteDocumentStore,
) -> None:
    document = store.add(DEMO, DocumentFileName("app.zip"), NOW, Importer.CODE)
    assert document.importer is Importer.CODE
    store.complete(DEMO, document.id, CODE, None, ImportDurations(0, 2), ArchiveCounts(2, 1, 5))

    stored = store.get(DEMO, document.id)
    assert stored is not None
    assert (stored.importer, stored.archive, stored.page_count) == (
        Importer.CODE,
        ArchiveCounts(2, 1, 5),
        0,
    )
    assert store.docling_json(DEMO, document.id) is None
    fragments = store.fragments(DEMO, document.id, FragmentFilter(), 0, 10)
    assert [s.fragment.code for s in fragments] == [f.code for f in CODE]
    ids = [s.id for s in fragments]
    assert {s.fragment_id: s.code for s in store.fragment_sources(DEMO, ids)} == {
        ids[0]: CODE[0].code,
        ids[1]: CODE[1].code,
    }
    [hit] = store.search(DEMO, FragmentQuery("def")).hits
    assert hit.code == CODE[0].code
    assert (
        store.fragments(DEMO, document.id, FragmentFilter(section="create"), 0, 10)[0].id
        == (ids[0])
    )


def test_reimporting_a_code_archive_clears_its_counts(store: SqliteDocumentStore) -> None:
    document = store.add(DEMO, DocumentFileName("app.zip"), NOW, Importer.CODE)
    store.complete(DEMO, document.id, CODE, None, None, ArchiveCounts(2, 0, 0))

    restarted = store.restart(DEMO, document.id)

    assert (restarted.importer, restarted.archive, restarted.fragment_count) == (
        Importer.CODE,
        None,
        0,
    )
