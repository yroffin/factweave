import sqlite3
from collections.abc import Callable

import pytest
from conftest import UiWorld
from fakes import FakeConverter
from nicegui import ui
from nicegui.elements.upload_files import SmallFileUpload
from nicegui.testing import User, user_simulation

from factweave.domain.documents import ConversionFailedError, ConverterUnavailableError
from factweave.infrastructure.web.project_page import NO_DOCUMENT_MESSAGE

pytestmark = pytest.mark.anyio

MakeUi = Callable[..., UiWorld]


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


async def test_project_link_opens_the_project_page(make_ui: MakeUi) -> None:
    world = make_ui()
    demo_project(world)
    async with user_simulation(root=world.shell.render) as user:
        await user.open("/")
        user.find(marker="project").click()
        await user.should_see(NO_DOCUMENT_MESSAGE)
        await user.should_see("demo")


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
        await user.open("/projects/demo")
        await upload(user, "sample.pdf", b"%PDF-1.7")
        await wait_for(user, "importing", marker="status-importing")
        assert (world.root / "demo" / "files" / "sample.pdf").read_bytes() == b"%PDF-1.7"

        converter.gate.set()
        await wait_for(user, "imported", marker="status-imported")
        await user.should_see("2 fragments", marker="fragment-count")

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
            await user.open("/projects/demo")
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
        await user.open("/projects/demo")
        await upload(user, "broken.pdf", b"nope")
        await wait_for(user, "failed", marker="status-failed")
        await user.should_see("could not load document", marker="document-error")
    assert (world.root / "demo" / "files" / "broken.pdf").exists()


async def test_ingest_unavailable_is_shown(make_ui: MakeUi) -> None:
    world = make_ui(FakeConverter(error=ConverterUnavailableError()))
    demo_project(world)
    async with user_simulation(root=world.shell.render) as user:
        await user.open("/projects/demo")
        await upload(user, "sample.pdf", b"%PDF")
        await wait_for(user, "Ingest service unavailable", marker="document-error")


async def test_existing_file_name_is_refused(make_ui: MakeUi) -> None:
    world = make_ui()
    demo_project(world)
    async with user_simulation(root=world.shell.render) as user:
        await user.open("/projects/demo")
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
        await user.open("/projects/demo")
        await upload(user, "big.pdf", b"x" * (1024 * 1024 + 1))
        await wait_for(user, "File larger than 1 MB", marker="upload-error")
        await user.should_see(NO_DOCUMENT_MESSAGE)
    assert list((world.root / "demo" / "files").iterdir()) == []
    assert not (world.root / "demo" / "db.sqlite").exists()
