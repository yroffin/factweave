"""Use cases on projects."""

from factweave.application.locks import ProjectLocks
from factweave.domain.documents import DocumentStatus, DocumentStore
from factweave.domain.graph import GraphStore
from factweave.domain.projects import (
    ProjectAlreadyExistsError,
    ProjectImportingError,
    ProjectName,
    ProjectNotFoundError,
    ProjectRepository,
)


class ListProjects:
    """List the projects, sorted by name."""

    def __init__(self, repository: ProjectRepository) -> None:
        self._repository = repository

    def execute(self) -> list[ProjectName]:
        return sorted(self._repository.list_names())


class CreateProject:
    """Create a project from a raw name typed by a person.

    Raises InvalidProjectNameError or ProjectAlreadyExistsError; nothing is written then.
    """

    def __init__(self, repository: ProjectRepository) -> None:
        self._repository = repository

    def execute(self, raw_name: str) -> ProjectName:
        name = ProjectName(raw_name)
        if self._repository.exists(name):
            raise ProjectAlreadyExistsError(name)
        self._repository.create(name)
        return name


class DeleteProject:
    """Delete a project and all its data, its graph included, for good.

    Raises ProjectNotFoundError or ProjectImportingError; nothing changes then.
    """

    def __init__(
        self,
        repository: ProjectRepository,
        store: DocumentStore,
        locks: ProjectLocks | None = None,
        graphs: GraphStore | None = None,
    ) -> None:
        self._repository = repository
        self._store = store
        self._locks = locks or ProjectLocks()
        self._graphs = graphs

    def execute(self, raw_name: str) -> ProjectName:
        try:
            name = ProjectName(raw_name)
        except ValueError as error:
            raise ProjectNotFoundError(raw_name) from error
        with self._locks.hold(name):  # no upload nor re-import can start meanwhile
            if not self._repository.exists(name):
                raise ProjectNotFoundError(raw_name)
            documents = self._store.list(name)
            if any(d.status is DocumentStatus.IMPORTING for d in documents):
                raise ProjectImportingError(name)
            if self._graphs is not None:
                self._graphs.close(name)  # its file goes with the project folder
            self._repository.delete(name)
        return name


class PurgeDeletedProjects:
    """At startup: finish the project deletions a stop interrupted."""

    def __init__(self, repository: ProjectRepository) -> None:
        self._repository = repository

    def execute(self) -> int:
        return self._repository.purge_deleted()
