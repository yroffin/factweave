from collections.abc import Callable

import pytest
from conftest import UiWorld
from nicegui import ui
from nicegui.testing import User, user_simulation

from factweave.domain.facts import ProfileBinding
from factweave.domain.projects import ProjectName
from factweave.infrastructure.web.i18n import t

pytestmark = pytest.mark.anyio

MakeUi = Callable[..., UiWorld]


def name_input(user: User) -> ui.input:
    element = next(iter(user.find(marker="project-name").elements))
    assert isinstance(element, ui.input)
    return element


def profile_select(user: User) -> ui.select:
    element = next(iter(user.find(marker="profile-select").elements))
    assert isinstance(element, ui.select)
    return element


async def test_empty_state(make_ui: MakeUi) -> None:
    async with user_simulation(root=make_ui().shell.render) as user:
        await user.open("/")
        await user.should_see("factweave")
        await user.should_see(t("home.empty"))


async def test_lists_existing_projects_sorted(make_ui: MakeUi) -> None:
    world = make_ui()
    (world.root / "zeta").mkdir()
    (world.root / "alpha").mkdir()
    async with user_simulation(root=world.shell.render) as user:
        await user.open("/")
        elements = sorted(user.find(marker="project").elements, key=lambda e: e.id)  # display order
        labels = [e.text for e in elements if isinstance(e, ui.link)]
        assert labels == ["alpha", "zeta"]


async def test_profile_select_offers_every_loaded_profile(make_ui: MakeUi) -> None:
    async with user_simulation(root=make_ui().shell.render) as user:
        await user.open("/")
        options = profile_select(user).options
        assert isinstance(options, dict)
        assert list(options) == ["architecture", "code_python", "tender"]
        assert str(options["tender"]).startswith("tender — French public procurement files")
        assert profile_select(user).value is None


async def test_create_project_binds_it_to_the_chosen_profile(make_ui: MakeUi) -> None:
    world = make_ui()
    async with user_simulation(root=world.shell.render) as user:
        await user.open("/")
        user.find(marker="project-name").type("odyssee")
        profile_select(user).value = "architecture"
        user.find(marker="create").click()
        await user.should_see("Project odyssee created")
    assert (world.root / "odyssee" / "db.sqlite").exists()  # before any upload
    assert world.facts.bound_profile(ProjectName("odyssee")) == ProfileBinding("architecture", 3)


async def test_a_profile_is_required(make_ui: MakeUi) -> None:
    world = make_ui()
    async with user_simulation(root=world.shell.render) as user:
        await user.open("/")
        user.find(marker="project-name").type("demo")
        user.find(marker="create").click()
        assert profile_select(user).error == t("home.profile_required")
    assert list(world.root.iterdir()) == []


async def test_create_project(make_ui: MakeUi) -> None:
    world = make_ui()
    async with user_simulation(root=world.shell.render) as user:
        await user.open("/")
        user.find(marker="project-name").type("demo")
        profile_select(user).value = "tender"
        user.find(marker="create").click()
        await user.should_see("Project demo created")
        await user.should_see("demo", marker="project")
        await user.should_not_see(t("home.empty"))
        assert name_input(user).value == ""
    assert (world.root / "demo" / "files").is_dir()


@pytest.mark.parametrize("raw_name", ["Demo", "my_project", ""])
async def test_invalid_name_is_refused(make_ui: MakeUi, raw_name: str) -> None:
    world = make_ui()
    async with user_simulation(root=world.shell.render) as user:
        await user.open("/")
        if raw_name:
            user.find(marker="project-name").type(raw_name)
        profile_select(user).value = "tender"
        user.find(marker="create").click()
        assert name_input(user).error == t("home.invalid_name")
    assert list(world.root.iterdir()) == []


async def test_existing_name_is_refused(make_ui: MakeUi) -> None:
    world = make_ui()
    (world.root / "demo" / "files").mkdir(parents=True)
    async with user_simulation(root=world.shell.render) as user:
        await user.open("/")
        user.find(marker="project-name").type("demo")
        profile_select(user).value = "tender"
        user.find(marker="create").click()
        assert name_input(user).error == "Project demo already exists"
    assert [p.name for p in world.root.iterdir()] == ["demo"]


async def test_enter_in_the_field_submits(make_ui: MakeUi) -> None:
    world = make_ui()
    async with user_simulation(root=world.shell.render) as user:
        await user.open("/")
        profile_select(user).value = "tender"
        user.find(marker="project-name").type("demo").trigger("keydown.enter")
        await user.should_see("Project demo created")
    assert (world.root / "demo" / "files").is_dir()
