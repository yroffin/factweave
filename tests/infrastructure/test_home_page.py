from pathlib import Path

import pytest
from nicegui import ui
from nicegui.testing import User, user_simulation

from factweave.application.projects import CreateProject, ListProjects
from factweave.infrastructure.filesystem_projects import FileSystemProjectRepository
from factweave.infrastructure.web.home_page import (
    INVALID_NAME_MESSAGE,
    NO_PROJECT_MESSAGE,
    HomePage,
)

pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def make_page(root: Path) -> HomePage:
    repository = FileSystemProjectRepository(root)
    return HomePage(ListProjects(repository), CreateProject(repository))


def name_input(user: User) -> ui.input:
    element = next(iter(user.find(marker="project-name").elements))
    assert isinstance(element, ui.input)
    return element


async def test_empty_state(tmp_path: Path) -> None:
    async with user_simulation(root=make_page(tmp_path).render) as user:
        await user.open("/")
        await user.should_see("factweave")
        await user.should_see(NO_PROJECT_MESSAGE)


async def test_lists_existing_projects_sorted(tmp_path: Path) -> None:
    (tmp_path / "zeta").mkdir()
    (tmp_path / "alpha").mkdir()
    async with user_simulation(root=make_page(tmp_path).render) as user:
        await user.open("/")
        elements = sorted(user.find(marker="project").elements, key=lambda e: e.id)  # display order
        labels = [e.text for e in elements if isinstance(e, ui.label)]
        assert labels == ["alpha", "zeta"]


async def test_create_project(tmp_path: Path) -> None:
    async with user_simulation(root=make_page(tmp_path).render) as user:
        await user.open("/")
        user.find(marker="project-name").type("demo")
        user.find(marker="create").click()
        await user.should_see("Project demo created")
        await user.should_see("demo", marker="project")
        await user.should_not_see(NO_PROJECT_MESSAGE)
        assert name_input(user).value == ""
    assert (tmp_path / "demo" / "files").is_dir()


@pytest.mark.parametrize("raw_name", ["Demo", "my_project", ""])
async def test_invalid_name_is_refused(tmp_path: Path, raw_name: str) -> None:
    async with user_simulation(root=make_page(tmp_path).render) as user:
        await user.open("/")
        if raw_name:
            user.find(marker="project-name").type(raw_name)
        user.find(marker="create").click()
        assert name_input(user).error == INVALID_NAME_MESSAGE
    assert list(tmp_path.iterdir()) == []


async def test_existing_name_is_refused(tmp_path: Path) -> None:
    (tmp_path / "demo" / "files").mkdir(parents=True)
    async with user_simulation(root=make_page(tmp_path).render) as user:
        await user.open("/")
        user.find(marker="project-name").type("demo")
        user.find(marker="create").click()
        assert name_input(user).error == "Project demo already exists"
    assert [p.name for p in tmp_path.iterdir()] == ["demo"]


async def test_enter_in_the_field_submits(tmp_path: Path) -> None:
    async with user_simulation(root=make_page(tmp_path).render) as user:
        await user.open("/")
        user.find(marker="project-name").type("demo").trigger("keydown.enter")
        await user.should_see("Project demo created")
    assert (tmp_path / "demo" / "files").is_dir()
