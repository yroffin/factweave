import pytest
from fakes import InMemoryProjectRepository

from factweave.application.projects import CreateProject, ListProjects
from factweave.domain.projects import (
    InvalidProjectNameError,
    ProjectAlreadyExistsError,
    ProjectName,
)


def test_list_projects_is_sorted_by_name() -> None:
    repository = InMemoryProjectRepository("zeta", "alpha", "mid")
    assert [str(n) for n in ListProjects(repository).execute()] == ["alpha", "mid", "zeta"]


def test_list_projects_is_empty_without_projects() -> None:
    assert ListProjects(InMemoryProjectRepository()).execute() == []


def test_create_project_creates_it() -> None:
    repository = InMemoryProjectRepository()
    name = CreateProject(repository).execute("demo")
    assert name == ProjectName("demo")
    assert repository.names == [ProjectName("demo")]


@pytest.mark.parametrize("raw_name", ["Demo", "my_project", ""])
def test_create_project_refuses_invalid_name_and_writes_nothing(raw_name: str) -> None:
    repository = InMemoryProjectRepository()
    with pytest.raises(InvalidProjectNameError):
        CreateProject(repository).execute(raw_name)
    assert repository.names == []


def test_create_project_refuses_existing_name_and_writes_nothing() -> None:
    repository = InMemoryProjectRepository("demo")
    with pytest.raises(ProjectAlreadyExistsError, match="Project demo already exists"):
        CreateProject(repository).execute("demo")
    assert repository.names == [ProjectName("demo")]
