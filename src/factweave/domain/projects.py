"""Projects: isolated workspaces, one per analysis (spec: docs/specs/projects.md)."""

import re
from dataclasses import dataclass
from typing import Protocol

_NAME_PATTERN = re.compile(r"[a-z0-9-]+")


class InvalidProjectNameError(ValueError):
    """The name is empty or contains characters other than a-z, 0-9 and '-'."""

    def __init__(self, name: str) -> None:
        super().__init__(f"Invalid project name: {name!r}")
        self.name = name


@dataclass(frozen=True, order=True)
class ProjectName:
    """A valid project name, also the name of the project folder."""

    value: str

    def __post_init__(self) -> None:
        if not _NAME_PATTERN.fullmatch(self.value):
            raise InvalidProjectNameError(self.value)

    def __str__(self) -> str:
        return self.value


class ProjectAlreadyExistsError(Exception):
    """A project with this name already exists."""

    def __init__(self, name: ProjectName) -> None:
        super().__init__(f"Project {name} already exists")
        self.name = name


class ProjectNotFoundError(Exception):
    """No project with this name."""

    def __init__(self, name: str) -> None:
        super().__init__(f"Project {name} not found")
        self.name = name


class ProjectRepository(Protocol):
    """Where projects are stored."""

    def list_names(self) -> list[ProjectName]:
        """Return the names of all projects, in any order."""
        ...

    def exists(self, name: ProjectName) -> bool:
        """Return whether a project with this name exists."""
        ...

    def create(self, name: ProjectName) -> None:
        """Create the project; raise ProjectAlreadyExistsError if it exists."""
        ...
