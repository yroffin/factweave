"""Code archives in the UI (spec: docs/specs/ui.md, Documents; docs/specs/documents.md,
Code archives)."""

from collections.abc import Callable
from datetime import UTC, datetime

import pytest
from conftest import UiWorld
from fakes import FakeCodeCutter
from nicegui import ui
from nicegui.elements.upload_files import SmallFileUpload
from nicegui.testing import User, user_simulation

from factweave.domain.documents import (
    ArchiveCounts,
    CodeLocation,
    DocumentFileName,
    Fragment,
    FragmentFilter,
    Importer,
)
from factweave.domain.facts import (
    EntityRef,
    ProfileBinding,
    Proposal,
    ProposedEntity,
    ProposedFactLine,
)
from factweave.domain.projects import ProjectName

pytestmark = pytest.mark.anyio

MakeUi = Callable[..., UiWorld]
DEMO = ProjectName("demo")
NOW = datetime(2026, 12, 17, tzinfo=UTC)
CODE = Fragment(
    0,
    "# file: app/api.py, lines 3-8\n# function: create\ndef create():\n    return save()",
    ("app/api.py", "create"),
    (),
    (),
    CodeLocation("python", "app/api.py", 3, 8),
)


def project(world: UiWorld, profile: str | None) -> None:
    (world.root / "demo" / "files").mkdir(parents=True)
    if profile is not None:
        world.facts.bind_profile(DEMO, ProfileBinding(profile, 1))


def zone(user: User, marker: str) -> ui.upload:
    element = next(iter(user.find(marker=marker).elements))
    assert isinstance(element, ui.upload)
    return element


async def drop(user: User, marker: str, name: str, content: bytes = b"PK") -> None:
    await zone(user, marker).handle_uploads([SmallFileUpload(name, "application/zip", content)])


def code_archive(world: UiWorld) -> tuple[int, int]:
    """An imported code archive; its id and its fragment id."""
    document = world.store.add(DEMO, DocumentFileName("app.zip"), NOW, Importer.CODE)
    world.store.complete(DEMO, document.id, [CODE], None, None, ArchiveCounts(1, 1, 4))
    [stored] = world.store.fragments(DEMO, document.id, FragmentFilter(), 0, 10)
    return document.id, stored.id


async def test_a_code_python_project_has_a_documents_zone_and_a_code_zone(
    make_ui: MakeUi,
) -> None:
    world = make_ui()
    project(world, "code_python")
    async with user_simulation(root=world.shell.render) as user:
        await user.open("/projects/demo/documents")
        await user.should_see(
            "Drop your documents here (PDF, Word, HTML...) or click to choose them"
        )
        await user.should_see("Drop your code archive (.zip) here or click to choose it")
        await user.should_see("Reads Python, SQL, TOML, text", marker="code-languages")
        assert zone(user, "code-upload").props["accept"] == ".zip"
        assert "accept" not in zone(user, "upload").props


@pytest.mark.parametrize("profile", ["tender", None])
async def test_other_projects_only_have_the_documents_zone(
    make_ui: MakeUi, profile: str | None
) -> None:
    world = make_ui()
    project(world, profile)
    async with user_simulation(root=world.shell.render) as user:
        await user.open("/projects/demo/documents")
        await user.should_see(marker="upload")
        await user.should_not_see(marker="code-upload")


async def test_a_zip_dropped_on_the_code_zone_is_cut_by_code_ingest(make_ui: MakeUi) -> None:
    cutter = FakeCodeCutter([CODE], ArchiveCounts(1, 1, 4))
    world = make_ui(code_cutter=cutter)
    project(world, "code_python")
    async with user_simulation(root=world.shell.render) as user:
        await user.open("/projects/demo/documents")
        await drop(user, "code-upload", "app.zip")
        await user.should_see("1 file · 1 passage", marker="fragment-count", retries=50)
        await user.should_see(marker="code-archive-icon")
        tooltip = next(iter(user.find(marker="archive-details").elements))
        assert isinstance(tooltip, ui.tooltip)
        assert tooltip.text == "Files with syntax errors: 1 · entries skipped: 4"
    assert [name for name, _ in cutter.calls] == [DocumentFileName("app.zip")]
    assert world.converter.calls == []
    [document] = world.store.list(DEMO)
    assert document.importer is Importer.CODE


async def test_a_pdf_dropped_on_the_documents_zone_goes_to_docling(make_ui: MakeUi) -> None:
    world = make_ui()
    project(world, "code_python")
    async with user_simulation(root=world.shell.render) as user:
        await user.open("/projects/demo/documents")
        await drop(user, "upload", "design.pdf", b"%PDF")
        await user.should_see(marker="status-imported", retries=50)
    assert [name for name, _ in world.converter.calls] == [DocumentFileName("design.pdf")]
    assert world.code_cutter.calls == []


async def test_a_non_zip_file_on_the_code_zone_is_refused_under_it(make_ui: MakeUi) -> None:
    world = make_ui()
    project(world, "code_python")
    async with user_simulation(root=world.shell.render) as user:
        await user.open("/projects/demo/documents")
        await drop(user, "code-upload", "app.tar.gz")
        await user.should_see(
            "app.tar.gz: a code import takes a .zip file", marker="code-upload-error"
        )
        await user.should_not_see(marker="upload-error")
        user.find(marker="code-upload").trigger(
            "rejected", [{"name": "notes.txt", "reason": "accept"}]
        )
        await user.should_see(
            "notes.txt: a code import takes a .zip file", marker="code-upload-error"
        )
    assert world.store.list(DEMO) == []
    assert not (world.root / "demo" / "files" / "app.tar.gz").exists()


async def test_the_document_page_of_a_code_archive_shows_files_and_lines(
    make_ui: MakeUi,
) -> None:
    world = make_ui()
    project(world, "code_python")
    document_id, _ = code_archive(world)
    async with user_simulation(root=world.shell.render) as user:
        await user.open(f"/projects/demo/documents/{document_id}")
        await user.should_see("1 file · 1 fragment", marker="document-facts")
        await user.should_see("app/api.py:3-8", marker="fragment-lines")
        await user.should_see(marker="fragment-text")  # code reads as written
        await user.should_not_see(marker="view-json")
        await user.should_not_see(marker="docling-items")
        await user.should_not_see(marker="text-mode")


async def test_review_cards_and_alerts_show_a_code_source_as_file_and_lines(
    make_ui: MakeUi,
) -> None:
    world = make_ui()
    project(world, "code_python")
    _, fragment_id = code_archive(world)
    world.propose.execute(
        DEMO,
        "code_python",
        Proposal(
            entities=(ProposedEntity("ep", "endpoint", "POST /users"),),
            facts=(
                ProposedFactLine(EntityRef(key="ep"), "method", "POST", fragment_id),
                ProposedFactLine(EntityRef(key="ep"), "route", "/users", fragment_id),
            ),
        ),
    )
    world.run_checks.execute(DEMO)
    async with user_simulation(root=world.shell.render) as user:
        await user.open("/projects/demo/facts?show=all")
        await user.should_see("app.zip · app/api.py:3-8")
        await user.open("/projects/demo/alerts")
        await user.should_see("Endpoint POST /users has no handler")
        await user.should_see("app.zip · app/api.py:3-8")


async def test_the_profile_page_shows_the_code_sources(make_ui: MakeUi) -> None:
    async with user_simulation(root=make_ui().shell.render) as user:
        await user.open("/profiles/code_python")
        await user.should_see("Code sources")
        await user.should_see("**/*.py → python", marker="code-include")
        await user.should_see("**/__pycache__/**", marker="code-exclude")
        await user.open("/profiles/tender")
        await user.should_not_see(marker="profile-code-sources")
