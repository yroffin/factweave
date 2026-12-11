"""Use cases on projects."""

from factweave.domain.projects import (
    ProjectAlreadyExistsError,
    ProjectName,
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
