"""Projects stored as folders under PROJECTS_DIR (spec: docs/specs/projects.md)."""

from pathlib import Path

from factweave.domain.projects import (
    InvalidProjectNameError,
    ProjectAlreadyExistsError,
    ProjectName,
)


class FileSystemProjectRepository:
    """One sub-folder per project: <root>/<name>/files/."""

    def __init__(self, root: Path) -> None:
        self._root = root

    def list_names(self) -> list[ProjectName]:
        self._root.mkdir(parents=True, exist_ok=True)
        names: list[ProjectName] = []
        for entry in self._root.iterdir():
            if not entry.is_dir():
                continue
            try:
                names.append(ProjectName(entry.name))
            except InvalidProjectNameError:
                continue  # not a project folder (e.g. created by hand)
        return names

    def exists(self, name: ProjectName) -> bool:
        return (self._root / name.value).exists()

    def create(self, name: ProjectName) -> None:
        self._root.mkdir(parents=True, exist_ok=True)
        project_dir = self._root / name.value
        try:
            project_dir.mkdir()
        except FileExistsError as error:
            raise ProjectAlreadyExistsError(name) from error
        (project_dir / "files").mkdir()
