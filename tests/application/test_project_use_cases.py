import threading
import time

import pytest
from fakes import FIXED_NOW, InMemoryDocumentStore, InMemoryProjectRepository

from factweave.application.locks import ProjectLocks
from factweave.application.projects import (
    CreateProject,
    DeleteProject,
    ListProjects,
    PurgeDeletedProjects,
)
from factweave.domain.documents import DocumentFileName
from factweave.domain.projects import (
    InvalidProjectNameError,
    ProjectAlreadyExistsError,
    ProjectImportingError,
    ProjectName,
    ProjectNotFoundError,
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


# ---------------------------------------------------------------- delete (change 0009)

DEMO = ProjectName("demo")


def test_delete_project_removes_it_and_leaves_the_others() -> None:
    repository = InMemoryProjectRepository("demo", "other")
    store = InMemoryDocumentStore()
    document = store.add(DEMO, DocumentFileName("a.pdf"), FIXED_NOW)
    store.fail(DEMO, document.id, "bad")
    assert DeleteProject(repository, store).execute("demo") == DEMO
    assert repository.names == [ProjectName("other")]
    assert repository.deleted == [DEMO]


def test_delete_project_with_a_document_importing_is_refused() -> None:
    repository = InMemoryProjectRepository("demo")
    store = InMemoryDocumentStore()
    store.add(DEMO, DocumentFileName("a.pdf"), FIXED_NOW)
    with pytest.raises(ProjectImportingError, match="Project demo has a document importing"):
        DeleteProject(repository, store).execute("demo")
    assert repository.names == [DEMO]


@pytest.mark.parametrize("raw_name", ["missing", "Not_Valid", ""])
def test_delete_an_unknown_project_is_refused(raw_name: str) -> None:
    repository = InMemoryProjectRepository("demo")
    with pytest.raises(ProjectNotFoundError, match=f"Project {raw_name} not found"):
        DeleteProject(repository, InMemoryDocumentStore()).execute(raw_name)
    assert repository.names == [DEMO]


def test_purge_finishes_interrupted_deletions() -> None:
    repository = InMemoryProjectRepository("demo")
    repository.leftovers = 2
    assert PurgeDeletedProjects(repository).execute() == 2
    assert repository.leftovers == 0


def test_a_project_lock_makes_others_wait_and_leaves_other_projects_free() -> None:
    locks = ProjectLocks()
    order: list[str] = []

    def other_change(project: str) -> None:
        with locks.hold(ProjectName(project)):
            order.append(project)

    with locks.hold(DEMO):
        same = threading.Thread(target=other_change, args=("demo",))
        free = threading.Thread(target=other_change, args=("other",))
        same.start()
        free.start()
        free.join(timeout=5)
        time.sleep(0.05)
        order.append("released")
    same.join(timeout=5)
    assert order == ["other", "released", "demo"]
