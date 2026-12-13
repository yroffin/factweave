"""Original files in projects/<name>/files/."""

from datetime import UTC, datetime
from pathlib import Path

from factweave.domain.documents import (
    DocumentAlreadyExistsError,
    DocumentFileName,
    DocumentFileNotRemovedError,
)
from factweave.domain.projects import ProjectName


class FileSystemDocumentFiles:
    def __init__(self, projects_root: Path) -> None:
        self._root = projects_root

    def _path(self, project: ProjectName, file_name: DocumentFileName) -> Path:
        return self._root / project.value / "files" / file_name.value

    def exists(self, project: ProjectName, file_name: DocumentFileName) -> bool:
        return self._path(project, file_name).exists()

    def save(self, project: ProjectName, file_name: DocumentFileName, content: bytes) -> None:
        path = self._path(project, file_name)
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            with path.open("xb") as file:  # exclusive: never overwrite a document
                file.write(content)
        except FileExistsError as error:
            raise DocumentAlreadyExistsError(file_name) from error

    def read(self, project: ProjectName, file_name: DocumentFileName) -> bytes:
        return self._path(project, file_name).read_bytes()

    def remove(self, project: ProjectName, file_name: DocumentFileName) -> None:
        try:
            self._path(project, file_name).unlink(missing_ok=True)
        except OSError as error:
            raise DocumentFileNotRemovedError(file_name) from error


class SystemClock:
    def now(self) -> datetime:
        return datetime.now(UTC)
