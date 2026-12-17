import json
import sqlite3
from collections.abc import Callable
from datetime import UTC, datetime

import pytest
from conftest import UiWorld
from nicegui import ui
from nicegui.testing import User, user_simulation

import factweave.infrastructure.web.document_page as document_page
from factweave.domain.documents import DocumentFileName, Fragment
from factweave.domain.projects import ProjectName
from factweave.infrastructure.web.document_page import markdown_source

pytestmark = pytest.mark.anyio

MakeUi = Callable[..., UiWorld]
DEMO = ProjectName("demo")
NOW = datetime(2026, 12, 12, tzinfo=UTC)
DOCLING = {
    "schema_name": "DoclingDocument",
    "texts": [
        {"self_ref": f"#/texts/{i}", "label": "text", "prov": [{"page_no": i // 10 + 1}]}
        for i in range(45)
    ],
}


def fragments(count: int = 45) -> list[Fragment]:
    """Fragments 0-9 under Rules, the others under Rules > Duration; 10 per page."""
    return [
        Fragment(
            i,
            f"text {i}",
            ("Rules",) if i < 10 else ("Rules", "Duration"),
            (i // 10 + 1,),
            (f"#/texts/{i}",),
        )
        for i in range(count)
    ]


def seed(
    world: UiWorld,
    name: str = "rc.pdf",
    content: list[Fragment] | None = None,
    docling: str | None = json.dumps(DOCLING),
) -> int:
    """An imported document; docling=None for one imported before the JSON was kept."""
    (world.root / "demo" / "files").mkdir(parents=True, exist_ok=True)
    document = world.store.add(DEMO, DocumentFileName(name), NOW)
    world.store.complete(DEMO, document.id, fragments() if content is None else content, "{}")
    with sqlite3.connect(world.root / "demo" / "db.sqlite") as db:
        if docling is None:
            db.execute("DELETE FROM docling_document WHERE document_id = ?", (document.id,))
        else:
            db.execute(
                "UPDATE docling_document SET json = ? WHERE document_id = ?",
                (docling, document.id),
            )
    return document.id


def shown(first: int, last: int, total: int) -> str:
    """The counter text: an en dash between the first and the last fragment shown."""
    return f"{first}\u2013{last} of {total}"


def count(user: User, marker: str) -> int:
    try:
        return len(user.find(marker=marker).elements)
    except AssertionError:
        return 0


def texts(user: User, marker: str) -> list[str]:
    elements = sorted(user.find(marker=marker).elements, key=lambda e: e.id)
    return [e.text for e in elements if isinstance(e, ui.label)]


def rendered_texts(user: User) -> list[str]:
    """Markdown sources of the fragments shown, in page order."""
    elements = sorted(user.find(marker="fragment-markdown").elements, key=lambda e: e.id)
    return [e.content for e in elements if isinstance(e, ui.markdown)]


def json_editors(user: User) -> list[ui.json_editor]:
    try:
        return [e for e in user.find(kind=ui.json_editor).elements]  # type: ignore[misc]
    except AssertionError:
        return []


async def open_document(user: User, document_id: int) -> None:
    await user.open(f"/projects/demo/documents/{document_id}")


async def test_only_imported_documents_link_to_their_page(make_ui: MakeUi) -> None:
    world = make_ui()
    document_id = seed(world)
    failed = world.store.add(DEMO, DocumentFileName("broken.pdf"), NOW)
    world.store.fail(DEMO, failed.id, "Bad PDF")
    async with user_simulation(root=world.shell.render) as user:
        await user.open("/projects/demo/documents")
        assert count(user, "document-link") == 1
        user.find(marker="document-link").click()
        await user.should_see("rc.pdf", marker="file-name")
        await user.should_see(f"#{document_id}", marker="fragment-id")


async def test_header_and_first_fragments(make_ui: MakeUi) -> None:
    world = make_ui()
    document_id = seed(world)
    async with user_simulation(root=world.shell.render) as user:
        await open_document(user, document_id)
        await user.should_see("rc.pdf", marker="file-name")
        await user.should_see("45 fragments · 5 pages", marker="document-facts")
        await user.should_see(shown(1, 20, 45), marker="counter")
        assert count(user, "fragment") == 20
        assert rendered_texts(user)[:2] == ["text 0", "text 1"]
        assert texts(user, "fragment-headings")[0] == "Rules"
        assert texts(user, "fragment-pages")[0] == "p. 1"


async def test_next_and_previous(make_ui: MakeUi) -> None:
    world = make_ui()
    document_id = seed(world)
    async with user_simulation(root=world.shell.render) as user:
        await open_document(user, document_id)
        previous = next(iter(user.find(marker="previous").elements))
        following = next(iter(user.find(marker="next").elements))
        assert not previous.enabled and following.enabled
        user.find(marker="next").click()
        await user.should_see(shown(21, 40, 45), marker="counter")
        user.find(marker="next").click()
        await user.should_see(shown(41, 45, 45), marker="counter")
        assert previous.enabled and not following.enabled
        user.find(marker="previous").click()
        await user.should_see(shown(21, 40, 45), marker="counter")
        assert rendered_texts(user)[0] == "text 20"


async def test_outline_filters_by_section(make_ui: MakeUi) -> None:
    world = make_ui()
    document_id = seed(world)
    async with user_simulation(root=world.shell.render) as user:
        await open_document(user, document_id)
        user.find(marker="next").click()
        await user.should_see(shown(21, 40, 45), marker="counter")
        user.find(marker="outline-entry", content="Duration (35)").click()
        await user.should_see(shown(1, 20, 35), marker="counter")  # back to the first one
        assert rendered_texts(user)[0] == "text 10"
        user.find(marker="outline-all").click()
        await user.should_see(shown(1, 20, 45), marker="counter")


async def test_page_filter_combines_with_the_section(make_ui: MakeUi) -> None:
    world = make_ui()
    document_id = seed(world)
    async with user_simulation(root=world.shell.render) as user:
        await open_document(user, document_id)
        page_input = next(iter(user.find(marker="page-filter").elements))
        assert isinstance(page_input, ui.number)
        page_input.value = 2
        await user.should_see(shown(1, 10, 10), marker="counter")
        user.find(marker="outline-entry", content="Rules (10)").click()
        await user.should_see(shown(1, 10, 10), marker="counter")  # page 2 is all under Rules
        user.find(marker="outline-entry", content="Duration (35)").click()
        await user.should_see(shown(1, 10, 10), marker="counter")
        page_input.value = 1
        await user.should_see(shown(0, 0, 0), marker="counter")


async def test_no_page_filter_without_pages(make_ui: MakeUi) -> None:
    world = make_ui()
    document_id = seed(world, content=[Fragment(0, "html", (), (), ())])
    async with user_simulation(root=world.shell.render) as user:
        await open_document(user, document_id)
        await user.should_see("1 fragment", marker="document-facts")
        await user.should_not_see(marker="page-filter")  # hidden without pages


async def test_a_cut_fragment_is_marked_truncated(make_ui: MakeUi) -> None:
    world = make_ui()
    long_text = "x" * 100_001
    document_id = seed(world, content=[Fragment(0, long_text, (), (), ())])
    async with user_simulation(root=world.shell.render) as user:
        await open_document(user, document_id)
        await user.should_see(marker="truncated")


async def test_docling_items_of_a_fragment(make_ui: MakeUi) -> None:
    world = make_ui()
    document_id = seed(world)
    async with user_simulation(root=world.shell.render) as user:
        await open_document(user, document_id)
        assert json_editors(user) == []
        panel = sorted(user.find(marker="docling-items").elements, key=lambda e: e.id)[1]
        assert isinstance(panel, ui.expansion)
        panel.value = True
        await user.should_see("#/texts/1 · text · p. 1", marker="docling-item")
        [editor] = json_editors(user)
        assert json.loads(editor.properties["content"]["text"]) == DOCLING["texts"][1]  # type: ignore[index]
        assert editor.properties["readOnly"] is True


async def test_view_docling_json(make_ui: MakeUi) -> None:
    world = make_ui()
    document_id = seed(world)
    async with user_simulation(root=world.shell.render) as user:
        await open_document(user, document_id)
        assert json_editors(user) == []  # nothing sent before the button is pressed
        user.find(marker="view-json").click()
        await user.should_see(marker="document-json")
        [editor] = json_editors(user)
        assert json.loads(editor.properties["content"]["text"]) == DOCLING
        assert editor.properties["readOnly"] is True
        assert editor.properties["mode"] == "tree"


async def test_view_docling_json_above_the_limit(
    make_ui: MakeUi, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(document_page, "MAX_VIEWABLE_JSON_BYTES", 100)
    world = make_ui()
    document_id = seed(world)
    async with user_simulation(root=world.shell.render) as user:
        await open_document(user, document_id)
        user.find(marker="view-json").click()
        await user.should_see("Docling JSON too large to view", marker="json-dialog-message")
        assert json_editors(user) == []


async def test_download_docling_json(make_ui: MakeUi, monkeypatch: pytest.MonkeyPatch) -> None:
    downloads: list[tuple[bytes | str, str | None]] = []
    original = ui.download.content

    def spy(content: bytes | str, filename: str | None = None, media_type: str = "") -> None:
        downloads.append((content, filename))
        original(content, filename, media_type)

    monkeypatch.setattr(ui.download, "content", spy)
    world = make_ui()
    document_id = seed(world)
    async with user_simulation(root=world.shell.render) as user:
        await open_document(user, document_id)
        user.find(marker="download-json").click()
        response = await user.download.next()
    assert json.loads(response.content) == DOCLING
    assert downloads[0][1] == "rc.pdf.docling.json"


async def test_a_document_without_docling_json(make_ui: MakeUi) -> None:
    world = make_ui()
    document_id = seed(world, docling=None)
    async with user_simulation(root=world.shell.render) as user:
        await open_document(user, document_id)
        panel = next(iter(user.find(marker="docling-items").elements))
        panel.value = True  # type: ignore[attr-defined]
        await user.should_see(
            "No docling JSON: re-import the document", marker="docling-items-message"
        )
        user.find(marker="view-json").click()
        await user.should_see(
            "No docling JSON: re-import the document", marker="json-dialog-message"
        )
        user.find(marker="download-json").click()
        await user.should_see("No docling JSON: re-import the document")


@pytest.mark.parametrize(
    ("path", "message"),
    [
        ("/projects/missing/documents/1", "Project missing not found"),
        ("/projects/demo/documents/99", "Document 99 not found"),
        ("/projects/demo/documents/abc", "Document abc not found"),
    ],
)
async def test_not_found(make_ui: MakeUi, path: str, message: str) -> None:
    world = make_ui()
    seed(world)
    async with user_simulation(root=world.shell.render) as user:
        await user.open(path)
        await user.should_see(message, marker="not-found")


async def test_a_document_not_imported_shows_its_status(make_ui: MakeUi) -> None:
    world = make_ui()
    (world.root / "demo" / "files").mkdir(parents=True)
    failed = world.store.add(DEMO, DocumentFileName("broken.pdf"), NOW)
    world.store.fail(DEMO, failed.id, "Bad PDF")
    async with user_simulation(root=world.shell.render) as user:
        await open_document(user, failed.id)
        await user.should_see("failed", marker="status-failed")
        await user.should_see("Bad PDF", marker="document-error")
        assert count(user, "fragment") == 0
        assert count(user, "view-json") == 0


async def test_fragments_are_rendered_as_markdown_by_default(make_ui: MakeUi) -> None:
    world = make_ui()
    text = (
        "3. Duration\n"
        "**Lots** are:\n"
        "|   Lot | Amount   |\n"
        "|-------|----------|\n"
        "|     1 | 10 000   |\n"
        "2. DC1 form\n"
        "3) DUME"
    )
    document_id = seed(world, content=[Fragment(0, text, (), (), ())])
    async with user_simulation(root=world.shell.render) as user:
        await open_document(user, document_id)
        mode = next(iter(user.find(marker="text-mode").elements))
        assert isinstance(mode, ui.toggle)
        assert mode.value == "rendered"
        [element] = [
            e for e in user.find(marker="fragment-markdown").elements if isinstance(e, ui.markdown)
        ]
        assert element.content == markdown_source(text)
        assert element.extras == ["tables", "break-on-newline"]
        assert element.props["sanitize"] is True
        html = element.props["innerHTML"]
        assert "<strong>Lots</strong>" in html
        assert "<th>Lot</th>" in html and "<td>10 000</td>" in html
        assert "<ol" not in html  # 2. and 3) are shown as written
        assert "2. DC1 form<br />" in html and "3) DUME" in html


async def test_line_breaks_are_kept(make_ui: MakeUi) -> None:
    world = make_ui()
    document_id = seed(world, content=[Fragment(0, "Rules\nOffers are due", (), (), ())])
    async with user_simulation(root=world.shell.render) as user:
        await open_document(user, document_id)
        [element] = [
            e for e in user.find(marker="fragment-markdown").elements if isinstance(e, ui.markdown)
        ]
        assert "Rules<br />\nOffers are due" in element.props["innerHTML"]


async def test_html_in_a_document_stays_sanitised(make_ui: MakeUi) -> None:
    world = make_ui()
    text = "Note <img src=x onerror=alert(1)> <script>alert(2)</script>"
    document_id = seed(world, content=[Fragment(0, text, (), (), ())])
    async with user_simulation(root=world.shell.render) as user:
        await open_document(user, document_id)
        [element] = [
            e for e in user.find(marker="fragment-markdown").elements if isinstance(e, ui.markdown)
        ]
        assert element.props["sanitize"] is True  # the browser strips it before display


async def test_source_shows_the_stored_text_and_keeps_the_position(make_ui: MakeUi) -> None:
    world = make_ui()
    document_id = seed(world)
    async with user_simulation(root=world.shell.render) as user:
        await open_document(user, document_id)
        user.find(marker="next").click()
        await user.should_see(shown(21, 40, 45), marker="counter")
        mode = next(iter(user.find(marker="text-mode").elements))
        mode.value = "source"  # type: ignore[attr-defined]
        await user.should_see("text 20", marker="fragment-text")
        await user.should_see(shown(21, 40, 45), marker="counter")
        await user.should_not_see(marker="fragment-markdown")
        mode.value = "rendered"  # type: ignore[attr-defined]
        await user.should_see(marker="fragment-markdown")
        await user.should_not_see(marker="fragment-text")
        assert rendered_texts(user)[0] == "text 20"


async def test_the_header_shows_how_long_the_import_took(make_ui: MakeUi) -> None:
    world = make_ui()
    document_id = seed(world)
    with sqlite3.connect(world.root / "demo" / "db.sqlite") as db:
        db.execute(
            "UPDATE document SET waited_seconds = 12, converted_seconds = 313 WHERE id = ?",
            (document_id,),
        )
    async with user_simulation(root=world.shell.render) as user:
        await user.open(f"/projects/demo/documents/{document_id}")
        await user.should_see(
            "45 fragments · 5 pages · converted in 5 min 13 s, waited 12 s",
            marker="document-facts",
        )


async def test_a_wait_under_a_second_is_not_shown(make_ui: MakeUi) -> None:
    world = make_ui()
    document_id = seed(world)
    with sqlite3.connect(world.root / "demo" / "db.sqlite") as db:
        db.execute(
            "UPDATE document SET waited_seconds = 0, converted_seconds = 45 WHERE id = ?",
            (document_id,),
        )
    async with user_simulation(root=world.shell.render) as user:
        await user.open(f"/projects/demo/documents/{document_id}")
        assert texts(user, "document-facts") == ["45 fragments · 5 pages · converted in 45 s"]


async def test_a_document_without_durations_shows_none_in_the_header(make_ui: MakeUi) -> None:
    world = make_ui()
    document_id = seed(world)
    async with user_simulation(root=world.shell.render) as user:
        await user.open(f"/projects/demo/documents/{document_id}")
        await user.should_see("45 fragments", marker="document-facts")
        assert texts(user, "document-facts") == ["45 fragments · 5 pages"]
