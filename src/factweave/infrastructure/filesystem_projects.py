"""Projects stored as folders under PROJECTS_DIR (spec: docs/specs/projects.md)."""

import logging
import shutil
from datetime import UTC, datetime
from pathlib import Path

from factweave.domain.projects import (
    InvalidProjectNameError,
    ProjectAlreadyExistsError,
    ProjectName,
    ProjectNotFoundError,
)

# A project being deleted is first renamed to this prefix: not a valid project name,
# so it is gone for every reader and writer at once (spec: docs/specs/projects.md).
DELETED_PREFIX = ".deleted-"

_log = logging.getLogger(__name__)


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

    def delete(self, name: ProjectName) -> None:
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
        hidden = self._root / f"{DELETED_PREFIX}{name.value}-{stamp}"
        try:
            (self._root / name.value).rename(hidden)  # atomic on one file system
        except FileNotFoundError as error:
            raise ProjectNotFoundError(name.value) from error
        self._remove(hidden)

    def purge_deleted(self) -> int:
        if not self._root.exists():
            return 0
        leftovers = [
            entry
            for entry in self._root.iterdir()
            if entry.is_dir() and entry.name.startswith(DELETED_PREFIX)
        ]
        for entry in leftovers:
            self._remove(entry)
        return len(leftovers)

    @staticmethod
    def _remove(folder: Path) -> None:
        try:
            shutil.rmtree(folder)
        except OSError:  # hidden already; removed again at the next startup
            _log.warning("Could not remove %s", folder, exc_info=True)
