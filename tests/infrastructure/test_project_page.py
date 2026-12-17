import asyncio
import sqlite3
import threading
from collections.abc import Callable
from datetime import UTC, datetime

import pytest
from conftest import UiWorld
from fakes import FakeConverter, sample_fragments
from nicegui import ui
from nicegui.elements.upload_files import SmallFileUpload
from nicegui.testing import User, user_simulation

from factweave.domain.documents import (
    ConversionFailedError,
    ConversionProgress,
    ConverterUnavailableError,
    DocumentFileName,
)
from factweave.domain.projects import ProjectName
from factweave.infrastructure.web.i18n import TRANSLATOR, Language, t

pytestmark = pytest.mark.anyio

MakeUi = Callable[..., UiWorld]
DEMO = ProjectName("demo")
NOW = datetime(2026, 12, 12, tzinfo=UTC)


def demo_project(world: UiWorld) -> None:
    (world.root / "demo" / "files").mkdir(parents=True)


async def upload(user: User, name: str, content: bytes) -> None:
    element = next(iter(user.find(kind=ui.upload).elements))
    await element.handle_uploads([SmallFileUpload(name, "application/pdf", content)])


async def wait_for(user: User, text: str, *, marker: str | None = None) -> None:
    """Wait for a background import to show up (the page refreshes every second)."""
    await user.should_see(text, marker=marker, retries=50)


def labels(user: User, marker: str) -> list[str]:
    elements = sorted(user.find(marker=marker).elements, key=lambda e: e.id)
    return [e.text for e in elements if isinstance(e, ui.label)]


async def test_project_link_opens_the_overview_then_the_documents_tab(make_ui: MakeUi) -> None:
    world = make_ui()
    demo_project(world)
    async with user_simulation(root=world.shell.render) as user:
        await user.open("/")
        user.find(marker="project").click()
        await user.should_see("Import the documents")
        await user.should_not_see(marker="document-list")  # not on the overview
        user.find(marker="tab-documents").click()
        await user.should_see(t("project.empty"))
        await user.should_see(marker="upload")
        assert user.back_history[-1] == "/projects/demo/documents"


async def test_unknown_project(make_ui: MakeUi) -> None:
    async with user_simulation(root=make_ui().shell.render) as user:
        await user.open("/projects/missing")
        await user.should_see("Project missing not found", marker="not-found")


async def test_upload_imports_the_document(make_ui: MakeUi) -> None:
    converter = FakeConverter()
    converter.gate.clear()  # hold the conversion to see the importing status
    world = make_ui(converter)
    demo_project(world)
    async with user_simulation(root=world.shell.render) as user:
        await user.open("/projects/demo/documents")
        await upload(user, "sample.pdf", b"%PDF-1.7")
        await wait_for(user, "importing", marker="status-importing")
        assert (world.root / "demo" / "files" / "sample.pdf").read_bytes() == b"%PDF-1.7"

        converter.gate.set()
        await wait_for(user, "imported", marker="status-imported")
        await user.should_see("2 passages", marker="fragment-count")

    with sqlite3.connect(world.root / "demo" / "db.sqlite") as db:
        rows = db.execute("SELECT position, text FROM fragment ORDER BY position").fetchall()
    assert rows == [(0, "Heading\nText 0"), (1, "Heading\nText 1")]


async def test_ui_stays_responsive_during_an_import(make_ui: MakeUi) -> None:
    converter = FakeConverter()
    converter.gate.clear()
    world = make_ui(converter)
    demo_project(world)
    try:
        async with user_simulation(root=world.shell.render) as user:
            await user.open("/projects/demo/documents")
            await upload(user, "sample.pdf", b"%PDF")
            await wait_for(user, "importing", marker="status-importing")
            await user.open("/")  # the import is still blocked in its thread
            await user.should_see("Projects")
            assert not converter.gate.is_set()
    finally:
        converter.gate.set()


async def test_conversion_failure_is_shown(make_ui: MakeUi) -> None:
    world = make_ui(FakeConverter(error=ConversionFailedError("could not load document")))
    demo_project(world)
    async with user_simulation(root=world.shell.render) as user:
        await user.open("/projects/demo/documents")
        await upload(user, "broken.pdf", b"nope")
        await wait_for(user, "failed", marker="status-failed")
        await user.should_see("could not load document", marker="document-error")
    assert (world.root / "demo" / "files" / "broken.pdf").exists()


async def test_ingest_unavailable_is_shown(make_ui: MakeUi) -> None:
    world = make_ui(FakeConverter(error=ConverterUnavailableError()))
    demo_project(world)
    async with user_simulation(root=world.shell.render) as user:
        await user.open("/projects/demo/documents")
        await upload(user, "sample.pdf", b"%PDF")
        await wait_for(user, "Ingest service unavailable", marker="document-error")


async def test_existing_file_name_is_refused(make_ui: MakeUi) -> None:
    world = make_ui()
    demo_project(world)
    async with user_simulation(root=world.shell.render) as user:
        await user.open("/projects/demo/documents")
        await upload(user, "sample.pdf", b"first")
        await wait_for(user, "imported", marker="status-imported")
        await upload(user, "sample.pdf", b"second")
        await wait_for(user, "Document sample.pdf already exists", marker="upload-error")
        assert len(labels(user, "status-imported")) == 1
    assert (world.root / "demo" / "files" / "sample.pdf").read_bytes() == b"first"


async def test_file_larger_than_the_limit_is_refused(make_ui: MakeUi) -> None:
    world = make_ui(max_upload_mb=1)
    demo_project(world)
    async with user_simulation(root=world.shell.render) as user:
        await user.open("/projects/demo/documents")
        await upload(user, "big.pdf", b"x" * (1024 * 1024 + 1))
        await wait_for(user, "File larger than 1 MB", marker="upload-error")
        assert labels(user, "upload-error") == ["big.pdf: File larger than 1 MB"]
        await user.should_see(t("project.empty"))
    assert list((world.root / "demo" / "files").iterdir()) == []
    assert not (world.root / "demo" / "db.sqlite").exists()


# Change 0011: several documents per pick or drop.


def upload_element(user: User) -> ui.upload:
    element = next(iter(user.find(kind=ui.upload).elements))
    assert isinstance(element, ui.upload)
    return element


async def upload_batch(user: User, *files: tuple[str, bytes]) -> None:
    """Every file of a pick, one request each, as the browser sends them."""
    await upload_element(user).handle_uploads(
        [SmallFileUpload(name, "application/pdf", content) for name, content in files]
    )


def pick(user: User, *, rejected: list[tuple[str, str]] | None = None) -> None:
    """The browser events of a new pick: refused files first, then the accepted ones."""
    if rejected:
        user.find(kind=ui.upload).trigger(
            "rejected", [{"name": name, "reason": reason} for name, reason in rejected]
        )
    user.find(kind=ui.upload).trigger("added", bool(rejected))


def document_names(world: UiWorld) -> list[str]:
    with sqlite3.connect(world.root / "demo" / "db.sqlite") as db:
        return [name for (name,) in db.execute("SELECT file_name FROM document ORDER BY id")]


def shown(user: User, marker: str) -> list[str]:
    """The labels with `marker`, none when there is no such label."""
    try:
        return labels(user, marker)
    except AssertionError:  # user.find asserts at least one element
        return []


async def wait_for_count(user: User, marker: str, count: int) -> None:
    for _ in range(50):
        if len(shown(user, marker)) == count:
            return
        await asyncio.sleep(0.1)
    assert len(shown(user, marker)) == count


async def test_upload_control_takes_several_files(make_ui: MakeUi) -> None:
    world = make_ui()
    demo_project(world)
    async with user_simulation(root=world.shell.render) as user:
        await user.open("/projects/demo/documents")
        assert upload_element(user).props["multiple"] is True


async def test_a_batch_of_valid_files_is_imported_in_order(make_ui: MakeUi) -> None:
    converter = FakeConverter()
    converter.gate.clear()
    world = make_ui(converter)
    demo_project(world)
    async with user_simulation(root=world.shell.render) as user:
        await user.open("/projects/demo/documents")
        pick(user)
        await upload_batch(user, ("rc.pdf", b"1"), ("cctp.pdf", b"2"), ("ccap.pdf", b"3"))
        await wait_for_count(user, "status-importing", 3)
        assert document_names(world) == ["rc.pdf", "cctp.pdf", "ccap.pdf"]
        converter.gate.set()
        await wait_for_count(user, "status-imported", 3)
        assert shown(user, "upload-error") == []


async def test_a_refused_file_does_not_stop_the_batch(make_ui: MakeUi) -> None:
    world = make_ui()
    demo_project(world)
    async with user_simulation(root=world.shell.render) as user:
        await user.open("/projects/demo/documents")
        await upload(user, "rc.pdf", b"first")
        await wait_for(user, "imported", marker="status-imported")
        pick(user)
        await upload_batch(user, ("cctp.pdf", b"1"), ("rc.pdf", b"2"), ("ccap.pdf", b"3"))
        await wait_for_count(user, "status-imported", 3)
        assert shown(user, "upload-error") == ["Document rc.pdf already exists"]
    assert document_names(world) == ["rc.pdf", "cctp.pdf", "ccap.pdf"]
    assert (world.root / "demo" / "files" / "rc.pdf").read_bytes() == b"first"


async def test_each_refused_file_has_its_own_error_line(make_ui: MakeUi) -> None:
    world = make_ui()
    demo_project(world)
    async with user_simulation(root=world.shell.render) as user:
        await user.open("/projects/demo/documents")
        await upload(user, "rc.pdf", b"first")
        await wait_for(user, "imported", marker="status-imported")
        pick(user)
        await upload_batch(user, ("rc.pdf", b"2"), ("..", b"3"), ("cctp.pdf", b"4"))
        await wait_for_count(user, "status-imported", 2)
        await wait_for_count(user, "upload-error", 2)
        assert shown(user, "upload-error") == [
            "Document rc.pdf already exists",
            "Invalid file name: ..",  # the UI catalogue drops the quotes
        ]


async def test_two_files_of_the_same_name_in_a_batch(make_ui: MakeUi) -> None:
    world = make_ui()
    demo_project(world)
    async with user_simulation(root=world.shell.render) as user:
        await user.open("/projects/demo/documents")
        pick(user)
        await upload_batch(user, ("rc.pdf", b"first"), ("rc.pdf", b"second"))
        await wait_for_count(user, "upload-error", 1)
        await wait_for_count(user, "status-imported", 1)
        assert shown(user, "upload-error") == ["Document rc.pdf already exists"]
    assert document_names(world) == ["rc.pdf"]
    assert (world.root / "demo" / "files" / "rc.pdf").read_bytes() == b"first"


async def test_a_file_the_browser_refuses_leaves_the_others(make_ui: MakeUi) -> None:
    world = make_ui(max_upload_mb=1)
    demo_project(world)
    async with user_simulation(root=world.shell.render) as user:
        await user.open("/projects/demo/documents")
        pick(user, rejected=[("big.pdf", "max-file-size")])
        await upload_batch(user, ("rc.pdf", b"1"), ("cctp.pdf", b"2"))
        await wait_for_count(user, "status-imported", 2)
        assert shown(user, "upload-error") == ["big.pdf: File larger than 1 MB"]
    assert document_names(world) == ["rc.pdf", "cctp.pdf"]


async def test_a_file_picked_twice_is_refused_by_name(make_ui: MakeUi) -> None:
    world = make_ui()
    demo_project(world)
    async with user_simulation(root=world.shell.render) as user:
        await user.open("/projects/demo/documents")
        pick(user, rejected=[("rc.pdf", "duplicate")])
        assert shown(user, "upload-error") == ["Document rc.pdf already exists"]


async def test_a_new_pick_clears_the_previous_errors(make_ui: MakeUi) -> None:
    world = make_ui(max_upload_mb=1)
    demo_project(world)
    async with user_simulation(root=world.shell.render) as user:
        await user.open("/projects/demo/documents")
        pick(user, rejected=[("big.pdf", "max-file-size"), ("huge.pdf", "max-file-size")])
        assert len(shown(user, "upload-error")) == 2
        pick(user, rejected=[("other.pdf", "max-file-size")])  # refused files only
        assert shown(user, "upload-error") == ["other.pdf: File larger than 1 MB"]
        pick(user)  # accepted files only
        assert shown(user, "upload-error") == []
        await upload_batch(user, ("rc.pdf", b"1"))
        await wait_for(user, "imported", marker="status-imported")
        assert shown(user, "upload-error") == []


async def test_the_control_is_cleared_when_the_batch_finishes(
    make_ui: MakeUi, monkeypatch: pytest.MonkeyPatch
) -> None:
    world = make_ui()
    demo_project(world)
    async with user_simulation(root=world.shell.render) as user:
        await user.open("/projects/demo/documents")
        element = upload_element(user)
        resets: list[str] = []
        monkeypatch.setattr(element, "run_method", lambda name, *_: resets.append(name))
        pick(user)
        await upload_batch(user, ("rc.pdf", b"1"), ("cctp.pdf", b"2"))
        await wait_for_count(user, "status-imported", 2)
        assert resets == []  # never after one file: it would abort the others
        user.find(kind=ui.upload).trigger("finish")
        assert resets == ["reset"]


async def test_upload_texts_in_english_and_french(make_ui: MakeUi) -> None:
    world = make_ui()
    demo_project(world)
    async with user_simulation(root=world.shell.render) as user:
        await user.open("/projects/demo/documents")
        await user.should_see(
            "Drop your documents here (PDF, Word, HTML...) or click to choose them"
        )
        await user.should_see("Up to 100 MB per file", marker="max-size")
        element = upload_element(user)
        assert not element.props["label"]
        assert element.props["multiple"] is True
        # The header slot replaces Quasar's (file count and 0.0B / 0.00%).
        assert "header" in element.slots
    assert TRANSLATOR.entry(Language.FR, "documents.drop") == (
        "Déposez vos documents ici (PDF, Word, HTML…) ou cliquez pour les choisir"
    )
    assert TRANSLATOR.entry(Language.FR, "documents.max_size") == "Jusqu'à {max_mb} Mo par fichier"


def reimport_buttons(user: User) -> int:
    """Number of Re-import buttons on the page (find raises when there is none)."""
    try:
        elements = user.find(marker="reimport").elements
    except AssertionError:
        return 0
    return len([e for e in elements if isinstance(e, ui.menu_item)])


async def test_reimport_is_offered_on_imported_and_failed_documents_only(
    make_ui: MakeUi,
) -> None:
    converter = FakeConverter()
    world = make_ui(converter)
    demo_project(world)
    async with user_simulation(root=world.shell.render) as user:
        await user.open("/projects/demo/documents")
        converter.gate.clear()
        await upload(user, "held.pdf", b"%PDF")
        await wait_for(user, "importing", marker="status-importing")
        assert reimport_buttons(user) == 0
        converter.gate.set()
        await wait_for(user, "imported", marker="status-imported")
        assert reimport_buttons(user) == 1

        converter.error = ConversionFailedError("bad")
        await upload(user, "broken.pdf", b"x")
        await wait_for(user, "failed", marker="status-failed")
        assert reimport_buttons(user) == 2


async def test_reimport_replaces_the_fragments(make_ui: MakeUi) -> None:
    converter = FakeConverter(fragments=sample_fragments(3))
    world = make_ui(converter)
    demo_project(world)
    async with user_simulation(root=world.shell.render) as user:
        await user.open("/projects/demo/documents")
        await upload(user, "sample.pdf", b"%PDF")
        await wait_for(user, "3 passages", marker="fragment-count")
        with sqlite3.connect(world.root / "demo" / "db.sqlite") as db:
            old_ids = {row[0] for row in db.execute("SELECT id FROM fragment")}

        converter.fragments = sample_fragments(2)
        converter.gate.clear()  # hold the re-import to see it importing
        user.find(marker="reimport").click()
        await wait_for(user, "importing", marker="status-importing")
        await user.open("/")  # the UI stays responsive during a re-import
        await user.should_see("Projects")
        converter.gate.set()
        await user.open("/projects/demo/documents")
        await wait_for(user, "2 passages", marker="fragment-count")

    with sqlite3.connect(world.root / "demo" / "db.sqlite") as db:
        rows = db.execute("SELECT id, document_id FROM fragment").fetchall()
        documents = db.execute("SELECT id, file_name FROM document").fetchall()
        json_rows = db.execute("SELECT document_id FROM docling_document").fetchall()
    assert documents == [(1, "sample.pdf")]
    assert len(rows) == 2 and not old_ids & {row[0] for row in rows}
    assert json_rows == [(1,)]


async def test_reimport_without_the_original_file_fails(make_ui: MakeUi) -> None:
    world = make_ui()
    demo_project(world)
    async with user_simulation(root=world.shell.render) as user:
        await user.open("/projects/demo/documents")
        await upload(user, "sample.pdf", b"%PDF")
        await wait_for(user, "imported", marker="status-imported")
        (world.root / "demo" / "files" / "sample.pdf").unlink()
        user.find(marker="reimport").click()
        await wait_for(user, "Original file missing", marker="document-error")


# ---------------------------------------------------------------- delete (change 0009)


def delete_buttons(user: User) -> int:
    """Number of document Delete buttons on the page (find raises when there is none)."""
    try:
        elements = user.find(marker="delete").elements
    except AssertionError:
        return 0
    return len([e for e in elements if isinstance(e, ui.menu_item)])


async def test_delete_is_offered_except_while_importing(make_ui: MakeUi) -> None:
    converter = FakeConverter()
    world = make_ui(converter)
    demo_project(world)
    async with user_simulation(root=world.shell.render) as user:
        await user.open("/projects/demo/documents")
        converter.gate.clear()
        await upload(user, "held.pdf", b"%PDF")
        await wait_for(user, "importing", marker="status-importing")
        assert delete_buttons(user) == 0
        converter.gate.set()
        await wait_for(user, "imported", marker="status-imported")
        assert delete_buttons(user) == 1


async def test_cancel_keeps_the_document(make_ui: MakeUi) -> None:
    world = make_ui()
    demo_project(world)
    async with user_simulation(root=world.shell.render) as user:
        await user.open("/projects/demo/documents")
        await upload(user, "sample.pdf", b"%PDF")
        await wait_for(user, "imported", marker="status-imported")
        user.find(marker="delete").click()
        await user.should_see("Delete sample.pdf?", marker="confirm-title")
        user.find(marker="cancel-delete").click()
        await user.should_not_see("Delete sample.pdf?")
        await user.should_see("imported", marker="status-imported")
    assert (world.root / "demo" / "files" / "sample.pdf").exists()


async def test_delete_removes_the_document_its_fragments_and_file(make_ui: MakeUi) -> None:
    world = make_ui()
    demo_project(world)
    async with user_simulation(root=world.shell.render) as user:
        await user.open("/projects/demo/documents")
        await upload(user, "sample.pdf", b"%PDF")
        await wait_for(user, "imported", marker="status-imported")
        user.find(marker="delete").click()
        await user.should_see("Delete sample.pdf?", marker="confirm-title")
        user.find(marker="confirm-delete").click()
        await user.should_see("Document sample.pdf deleted")
        await user.should_see(t("project.empty"))
        await user.open("/projects/demo/documents/1")
        await user.should_see("Document 1 not found")

    assert not (world.root / "demo" / "files" / "sample.pdf").exists()
    with sqlite3.connect(world.root / "demo" / "db.sqlite") as db:
        counts = [
            db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            for table in ("document", "fragment", "docling_document")
        ]
    assert counts == [0, 0, 0]


def cite_first_fragment(world: UiWorld) -> None:
    """Store a fact citing the first fragment of the project, as facts_propose would."""
    with sqlite3.connect(world.root / "demo" / "db.sqlite") as db:
        db.execute("INSERT INTO run (id, created_at) VALUES (1, ?)", (NOW.isoformat(),))
        db.execute(
            "INSERT INTO entity (id, type, label, run_id, status)"
            " VALUES (1, 'consultation', 'Vigy', 1, 'proposed')"
        )
        db.execute(
            "INSERT INTO fact (entity_id, attribute, value, fragment_id, run_id, status,"
            " created_at) VALUES (1, 'buyer', '\"Vigy\"', (SELECT MIN(id) FROM fragment), 1,"
            " 'proposed', ?)",
            (NOW.isoformat(),),
        )


async def test_a_cited_document_is_neither_deleted_nor_reimported(make_ui: MakeUi) -> None:
    world = make_ui()
    demo_project(world)
    async with user_simulation(root=world.shell.render) as user:
        await user.open("/projects/demo/documents")
        await upload(user, "sample.pdf", b"%PDF")
        await wait_for(user, "imported", marker="status-imported")
        cite_first_fragment(world)
        user.find(marker="delete").click()
        await user.should_see("Delete sample.pdf?", marker="confirm-title")
        user.find(marker="confirm-delete").click()
        await user.should_see("Document sample.pdf has 1 facts: delete them first")
        user.find(marker="reimport").click()
        await user.should_see("Document sample.pdf has 1 facts: delete them first")
        await user.should_see("imported", marker="status-imported")
    assert (world.root / "demo" / "files" / "sample.pdf").exists()


async def test_delete_project_needs_its_exact_name(make_ui: MakeUi) -> None:
    world = make_ui()
    demo_project(world)
    (world.root / "other").mkdir()
    async with user_simulation(root=world.shell.render) as user:
        await user.open("/projects/demo/documents")
        await upload(user, "sample.pdf", b"%PDF")
        await wait_for(user, "imported", marker="status-imported")
        user.find(marker="project-settings").click()
        user.find(marker="delete-project").click()
        await user.should_see("Delete project demo?")
        [confirm] = user.find(marker="confirm-delete").elements
        assert not confirm.enabled
        user.find(marker="confirm-name").type("dem")
        assert not confirm.enabled
        user.find(marker="confirm-name").type("o")
        assert confirm.enabled
        user.find(marker="confirm-delete").click()
        await user.should_see("Project demo deleted")
        await user.should_see("Projects")
        await user.should_see("other")
        await user.open("/projects/demo/documents")
        await user.should_see("Project demo not found", marker="not-found")

    assert sorted(p.name for p in world.root.iterdir()) == ["other"]


async def test_delete_project_with_a_document_importing_is_refused(make_ui: MakeUi) -> None:
    converter = FakeConverter()
    world = make_ui(converter)
    demo_project(world)
    try:
        async with user_simulation(root=world.shell.render) as user:
            await user.open("/projects/demo/documents")
            converter.gate.clear()
            await upload(user, "held.pdf", b"%PDF")
            await wait_for(user, "importing", marker="status-importing")
            user.find(marker="project-settings").click()
            user.find(marker="delete-project").click()
            await user.should_see("Delete project demo?")
            user.find(marker="confirm-name").type("demo")
            user.find(marker="confirm-delete").click()
            await user.should_see("Project demo has a document importing")
    finally:
        converter.gate.set()
    assert (world.root / "demo" / "files" / "held.pdf").exists()


async def test_an_importing_row_shows_its_stage_and_elapsed_time(make_ui: MakeUi) -> None:
    converter = FakeConverter()
    converter.gate.clear()
    world = make_ui(converter)
    demo_project(world)
    async with user_simulation(root=world.shell.render) as user:
        await user.open("/projects/demo/documents")
        await upload(user, "sample.pdf", b"%PDF-1.7")
        await wait_for(user, "sending", marker="import-stage")
        assert labels(user, "status-importing") == ["importing"]
        converter.gate.set()
        await wait_for(user, "imported", marker="status-imported")


async def test_the_stage_updates_while_the_import_runs(make_ui: MakeUi) -> None:
    converter = FakeConverter()
    world = make_ui(converter)
    started = threading.Event()

    def wait_then_convert(progress: ConversionProgress) -> None:
        progress.waiting(2)
        started.wait(timeout=10)
        progress.converting()

    converter.steps.append(wait_then_convert)
    converter.gate.clear()
    demo_project(world)
    async with user_simulation(root=world.shell.render) as user:
        await user.open("/projects/demo/documents")
        await upload(user, "sample.pdf", b"%PDF-1.7")
        await wait_for(user, "waiting (position 2) · 0 s", marker="import-stage")
        world.clock.advance(12)
        await wait_for(user, "waiting (position 2) · 12 s", marker="import-stage")
        started.set()
        await wait_for(user, "converting · 0 s", marker="import-stage")
        world.clock.advance(192)
        await wait_for(user, "converting · 3 min 12 s", marker="import-stage")
        world.clock.advance(1)
        converter.gate.set()
        await wait_for(user, "imported", marker="status-imported")
        await user.should_see("2 passages", marker="fragment-count")
        assert [e.text for e in user.find(marker="import-duration").elements] == [
            "converted in 3 min 13 s"
        ]
        await user.should_not_see(marker="import-stage")


async def test_an_importing_document_without_known_stage_shows_importing(
    make_ui: MakeUi,
) -> None:
    world = make_ui()
    demo_project(world)
    world.store.add(DEMO, DocumentFileName("other.pdf"), NOW)  # importing elsewhere
    async with user_simulation(root=world.shell.render) as user:
        await user.open("/projects/demo/documents")
        await user.should_see("importing", marker="status-importing")
        await user.should_not_see(marker="import-stage")


async def test_a_document_imported_without_durations_shows_none(make_ui: MakeUi) -> None:
    world = make_ui()
    demo_project(world)
    document = world.store.add(DEMO, DocumentFileName("old.pdf"), NOW)
    world.store.complete(DEMO, document.id, sample_fragments(2), "{}")
    async with user_simulation(root=world.shell.render) as user:
        await user.open("/projects/demo/documents")
        await user.should_see("imported", marker="status-imported")
        assert labels(user, "fragment-count") == ["2 passages"]
        await user.should_not_see(marker="import-duration")
