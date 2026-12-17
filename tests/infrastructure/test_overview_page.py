"""The project header and the Overview (spec: ui.md, Project header, Overview)."""

from collections.abc import Callable
from functools import partial

import pytest
from conftest import UiWorld
from fakes import FakeConverter
from nicegui import ui
from nicegui.testing import User, user_simulation
from test_facts_page import DEMO, fact_ids, seed, tab_text, texts, until
from test_project_page import demo_project, upload, wait_for

from factweave.domain.documents import DocumentFileName
from factweave.domain.facts import FactStatus
from factweave.domain.review import ReviewDecision
from factweave.infrastructure.web.overview_page import mcp_address

pytestmark = pytest.mark.anyio

MakeUi = Callable[..., UiWorld]
PAGES = {
    "overview": "",
    "documents": "/documents",
    "review": "/facts",
    "alerts": "/alerts",
    "graph": "/graph",
}


def state(user: User, step: int) -> str:
    """The state shown by a step: done, in_progress or to_do."""
    [card] = user.find(marker=f"step-{step}").elements
    markers = [m for e in card.descendants() for m in e._markers if m.startswith("state-")]
    [found] = markers
    return found.removeprefix("state-")


def dimmed(user: User, step: int) -> bool:
    [card] = user.find(marker=f"step-{step}").elements
    return "opacity-50" in card.classes


# Criterion 1: the same header on every project page.


@pytest.mark.parametrize("tab", [*PAGES, "document"])
async def test_every_project_page_shows_the_header(make_ui: MakeUi, tab: str) -> None:
    world = make_ui()
    vigy = seed(world)
    path = "/projects/demo" + PAGES.get(tab, f"/documents/{vigy.documents['rc.pdf']}")
    async with user_simulation(root=world.shell.render) as user:
        await user.open(path)
        await user.should_see(marker="tab-current")
        [home] = user.find(marker="breadcrumb-home").elements
        [project] = user.find(marker="breadcrumb-project").elements
        assert isinstance(home, ui.link) and isinstance(project, ui.link)
        assert (home.props["href"], project.props["href"]) == ("/", "/projects/demo")
        await user.should_see("tender v5", marker="project-profile")
        tabs = [
            m.removeprefix("tab-")
            for e in user.find(marker="tab").elements
            for m in e._markers
            if m.startswith("tab-") and m != "tab-current"
        ]
        assert sorted(tabs) == sorted(PAGES)
        [current] = user.find(marker="tab-current").elements
        expected = "documents" if tab == "document" else tab
        assert f"tab-{expected}" in current._markers
        await user.should_see(marker="project-settings")
        await user.should_not_see(marker="back")


# Criterion 4: the settings dialog.


async def test_settings_hold_the_profile_and_the_project_deletion(make_ui: MakeUi) -> None:
    world = make_ui()
    seed(world)
    (world.root / "other").mkdir()
    async with user_simulation(root=world.shell.render) as user:
        await user.open("/projects/demo")
        await user.should_not_see(marker="profile-select")
        await user.should_not_see(marker="delete-project")
        user.find(marker="project-settings").click()
        await user.should_see("Danger zone")
        [select] = user.find(marker="profile-select").elements
        assert not select.enabled
        await user.should_see(
            "The profile cannot change once facts are stored.", marker="profile-locked"
        )
        user.find(marker="delete-project").click()
        await user.should_see("Delete project demo?")
        user.find(marker="confirm-name").type("demo")
        user.find(marker="confirm-delete").click()
        await user.should_see("Project demo deleted")
        await user.should_see("other", marker="project")
    assert not (world.root / "demo").exists()


# Criterion 5: step 1, and steps 2 to 4 dimmed without document.


async def test_without_document_the_import_comes_first(make_ui: MakeUi) -> None:
    world = make_ui()
    demo_project(world)
    async with user_simulation(root=world.shell.render) as user:
        await user.open("/projects/demo")
        await user.should_see("Import the documents")
        assert state(user, 1) == "to_do"
        assert texts(user, "imported-count") == ["0 imported"]
        assert [dimmed(user, step) for step in (1, 2, 3, 4)] == [False, True, True, True]
        assert len(texts(user, "import-first")) == 3
        [add] = user.find(marker="add").elements
        assert isinstance(add, ui.link)
        assert add.props["href"] == "/projects/demo/documents"
        [run_checks] = user.find(marker="run-checks").elements
        assert not run_checks.enabled


async def test_step_one_follows_the_imports(make_ui: MakeUi) -> None:
    converter = FakeConverter()
    world = make_ui(converter)
    demo_project(world)
    world.store.add(DEMO, DocumentFileName("held.pdf"), world.clock.now())  # importing
    async with user_simulation(root=world.shell.render) as user:
        await user.open("/projects/demo")
        await user.should_see("1 importing", marker="importing-count")
        assert state(user, 1) == "in_progress"
    failed = world.store.add(DEMO, DocumentFileName("broken.pdf"), world.clock.now())
    world.store.fail(DEMO, failed.id, "bad")
    async with user_simulation(root=world.shell.render) as user:
        await user.open("/projects/demo/documents")
        await upload(user, "sample.pdf", b"%PDF")
        await wait_for(user, "imported", marker="status-imported")
        await user.open("/projects/demo")
        await user.should_see("1 imported", marker="imported-count")
        assert texts(user, "failed-count") == ["1 failed"]
        assert state(user, 1) == "in_progress"  # held.pdf still importing
    world.store.fail(DEMO, 1, "interrupted")
    async with user_simulation(root=world.shell.render) as user:
        await user.open("/projects/demo")
        await user.should_see("1 imported", marker="imported-count")
        assert state(user, 1) == "done"
        assert not dimmed(user, 2)


# Criterion 6: step 2.


async def test_step_two_gives_the_instruction_and_the_address_to_copy(
    make_ui: MakeUi, monkeypatch: pytest.MonkeyPatch
) -> None:
    copied: list[str] = []
    monkeypatch.setattr(ui.clipboard, "write", copied.append)
    world = make_ui()
    vigy = seed(world)
    async with user_simulation(root=world.shell.render) as user:
        await user.open("/projects/demo")
        instruction = (
            "Analyse the factweave project demo: follow the method of its profile, check the "
            "facts already stored, and store what you extract with facts_propose."
        )
        await user.should_see(instruction, marker="instruction")
        [address] = texts(user, "mcp-address")
        assert address.endswith("/mcp")
        user.find(marker="copy-instruction").click()
        await user.should_see("Copied")
        user.find(marker="copy-mcp-address").click()
        assert copied == [instruction, address]
        assert state(user, 2) == "done"
        run = world.facts.runs(DEMO)[-1]
        assert texts(user, "last-analysis") == [
            f"Last analysis {run.info.created_at:%Y-%m-%d %H:%M}"
        ]
        assert texts(user, "facts-proposed") == ["15 facts proposed"]
        assert vigy.run_id == run.id


def test_the_mcp_address_without_a_request() -> None:
    assert mcp_address() == "http://localhost:9000/mcp"


async def test_step_two_is_to_do_before_any_analysis(make_ui: MakeUi) -> None:
    world = make_ui()
    demo_project(world)
    async with user_simulation(root=world.shell.render) as user:
        await user.open("/projects/demo/documents")
        await upload(user, "sample.pdf", b"%PDF")
        await wait_for(user, "imported", marker="status-imported")
        await user.open("/projects/demo")
        await user.should_see(marker="step-2")
        assert state(user, 2) == "to_do"
        await user.should_not_see(marker="last-analysis")


# Criterion 7: step 3.


async def test_step_three_shows_the_review_progress(make_ui: MakeUi) -> None:
    world = make_ui()
    vigy = seed(world)
    [buyer] = fact_ids(world, vigy.entities["cons"], "buyer")
    world.review.execute(DEMO, buyer, ReviewDecision.VALIDATE, None)
    async with user_simulation(root=world.shell.render) as user:
        await user.open("/projects/demo")
        await user.should_see("1 of 18 reviewed", marker="reviewed-count")
        assert state(user, 3) == "to_do"
        [start] = user.find(marker="start-review").elements
        assert isinstance(start, ui.link)
        assert start.props["href"] == "/projects/demo/facts"


async def test_step_three_is_done_once_nothing_is_proposed(make_ui: MakeUi) -> None:
    world = make_ui()
    vigy = seed(world)
    async with user_simulation(root=world.shell.render) as user:
        await user.open("/projects/demo/facts")
        await user.should_see(marker="review-title")
        for key in ("dpgf", "duration", "cons", "lot", "price", "value"):
            entity = vigy.entities[key]
            user.find(marker=f"reject-entity entity-{entity}").click()
            await user.should_see(marker="confirm-reject")
            user.find(marker="confirm-reject").click()
            await until(partial(rejected, world, entity), user)
        await user.open("/projects/demo")
        await user.should_see("18 of 18 reviewed", marker="reviewed-count")
        assert state(user, 3) == "done"
        assert tab_text(user, "review") == "To review"


def rejected(world: UiWorld, entity_id: int) -> bool:
    stored = world.facts.entity(DEMO, entity_id)
    return stored is not None and stored.entity.status is FactStatus.REJECTED


# Criterion 8: step 4.


async def test_step_four_runs_the_checks_and_updates_the_alerts_tab(make_ui: MakeUi) -> None:
    world = make_ui()
    seed(world)
    async with user_simulation(root=world.shell.render) as user:
        await user.open("/projects/demo")
        await user.should_see("No open alert", marker="overview-alerts")
        assert tab_text(user, "alerts") == "Alerts"
        user.find(marker="run-checks").click()
        await user.should_see("Checks run: 0 errors, 1 warning, 0 info")
        await until(
            lambda: texts(user, "overview-alerts") == ["0 errors · 1 warning · 0 info"], user
        )
        assert tab_text(user, "alerts") == "Alerts (1)"
        [see] = user.find(marker="see-alerts").elements
        assert isinstance(see, ui.link)
        assert see.props["href"] == "/projects/demo/alerts"


# Criterion 15: the home cards.


async def test_home_cards_show_the_profile_and_counts(make_ui: MakeUi) -> None:
    world = make_ui()
    seed(world)
    world.run_checks.execute(DEMO)
    (world.root / "empty" / "files").mkdir(parents=True)
    async with user_simulation(root=world.shell.render) as user:
        await user.open("/")
        await user.should_see("demo", marker="project")
        assert texts(user, "project-profile") == ["tender v5", "No profile yet"]  # demo, empty
        assert texts(user, "project-documents") == ["2 documents", "0 documents"]
        assert texts(user, "project-to-review") == ["18 to review", "0 to review"]
        assert texts(user, "project-alerts") == ["1 open alert", "0 open alerts"]
        user.find(marker="project-card project-demo").click()
        await user.should_see("Import the documents")
