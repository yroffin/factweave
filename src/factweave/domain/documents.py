"""Documents imported into a project and their fragments (spec: docs/specs/documents.md)."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Protocol

from factweave.domain.projects import ProjectName

_MAX_NAME_BYTES = 255


class DocumentStatus(StrEnum):
    IMPORTING = "importing"
    IMPORTED = "imported"
    FAILED = "failed"


class InvalidDocumentNameError(ValueError):
    """The file name is empty, '.', '..', too long or contains control characters."""

    def __init__(self, name: str) -> None:
        super().__init__(f"Invalid file name: {name!r}")
        self.name = name


@dataclass(frozen=True, order=True)
class DocumentFileName:
    """A file name without any folder part, safe to use inside the files/ folder."""

    value: str

    def __post_init__(self) -> None:
        value = self.value
        if (
            value in {"", ".", ".."}
            or "/" in value
            or "\\" in value
            or any(ord(char) < 32 or ord(char) == 127 for char in value)
            or len(value.encode()) > _MAX_NAME_BYTES
        ):
            raise InvalidDocumentNameError(value)

    @classmethod
    def from_upload(cls, raw_name: str) -> "DocumentFileName":
        """Keep only the base name of a name sent by a browser (any path separator)."""
        return cls(raw_name.replace("\\", "/").rsplit("/", 1)[-1])

    def __str__(self) -> str:
        return self.value


@dataclass(frozen=True)
class Document:
    id: int
    file_name: DocumentFileName
    status: DocumentStatus
    error: str | None
    imported_at: datetime
    fragment_count: int


@dataclass(frozen=True)
class Fragment:
    """A unit of a document that facts cite; its id is given by the store."""

    position: int
    text: str
    headings: tuple[str, ...]
    pages: tuple[int, ...]
    item_refs: tuple[str, ...]


class DocumentAlreadyExistsError(Exception):
    def __init__(self, file_name: DocumentFileName) -> None:
        super().__init__(f"Document {file_name} already exists")
        self.file_name = file_name


class FileTooLargeError(Exception):
    def __init__(self, max_mb: int) -> None:
        super().__init__(f"File larger than {max_mb} MB")
        self.max_mb = max_mb


class ConversionFailedError(Exception):
    """The converter could not convert the document; the message comes from it."""

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


class ConverterUnavailableError(Exception):
    """The converter could not be reached or lost the task."""


class DocumentStore(Protocol):
    """Documents and fragments of each project."""

    def add(
        self, project: ProjectName, file_name: DocumentFileName, imported_at: datetime
    ) -> Document:
        """Record a new document with status `importing`."""
        ...

    def exists(self, project: ProjectName, file_name: DocumentFileName) -> bool: ...

    def list(self, project: ProjectName) -> list[Document]:
        """Return the documents in import order."""
        ...

    def complete(
        self, project: ProjectName, document_id: int, fragments: Sequence[Fragment]
    ) -> None:
        """Store the fragments and set the status to `imported`, atomically."""
        ...

    def fail(self, project: ProjectName, document_id: int, error: str) -> None:
        """Set the status to `failed` with an error message."""
        ...


class DocumentFiles(Protocol):
    """The original files of each project."""

    def exists(self, project: ProjectName, file_name: DocumentFileName) -> bool: ...

    def save(self, project: ProjectName, file_name: DocumentFileName, content: bytes) -> None:
        """Save a new file; raise DocumentAlreadyExistsError if it exists."""
        ...

    def read(self, project: ProjectName, file_name: DocumentFileName) -> bytes: ...


class DocumentConverter(Protocol):
    """Converts a file and cuts it into fragments."""

    def convert(self, file_name: DocumentFileName, content: bytes) -> list[Fragment]:
        """Raise ConversionFailedError or ConverterUnavailableError on failure."""
        ...


class Clock(Protocol):
    def now(self) -> datetime: ...
