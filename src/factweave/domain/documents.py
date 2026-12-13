"""Documents imported into a project and their fragments (spec: docs/specs/documents.md)."""

import builtins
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
class ImportDurations:
    """How long an import took, in whole seconds."""

    waited_seconds: int
    """From the submission to ingest until docling started converting."""
    converted_seconds: int
    """From the start of the conversion until its result came back."""


@dataclass(frozen=True)
class Document:
    id: int
    file_name: DocumentFileName
    status: DocumentStatus
    error: str | None
    imported_at: datetime
    fragment_count: int
    page_count: int
    """Highest page number of its fragments; 0 for formats without pages."""
    durations: ImportDurations | None = None
    """Set when imported; None before, and for documents imported before they were kept."""


@dataclass(frozen=True)
class Fragment:
    """A unit of a document that facts cite; its id is given by the store."""

    position: int
    text: str
    headings: tuple[str, ...]
    pages: tuple[int, ...]
    item_refs: tuple[str, ...]


@dataclass(frozen=True)
class Conversion:
    """What the converter returns: the fragments and its full converted document."""

    fragments: list[Fragment]
    docling_json: str
    """The converted document (DoclingDocument) as JSON text, kept as docling gives it."""


@dataclass(frozen=True)
class StoredFragment:
    """A fragment as stored, with the `fragment_id` facts cite."""

    id: int
    fragment: Fragment


@dataclass(frozen=True)
class FragmentLocation:
    """Where a fragment sits in its document, without its text."""

    position: int
    headings: tuple[str, ...]
    pages: tuple[int, ...]


@dataclass(frozen=True)
class FragmentFilter:
    """Keeps the fragments on `page` and under the heading `section`; None keeps all."""

    page: int | None = None
    section: str | None = None


class DocumentAlreadyExistsError(Exception):
    def __init__(self, file_name: DocumentFileName) -> None:
        super().__init__(f"Document {file_name} already exists")
        self.file_name = file_name


class FileTooLargeError(Exception):
    def __init__(self, max_mb: int) -> None:
        super().__init__(f"File larger than {max_mb} MB")
        self.max_mb = max_mb


class DocumentNotFoundError(Exception):
    def __init__(self, document_id: int) -> None:
        super().__init__(f"Document {document_id} not found")
        self.document_id = document_id


class DocumentImportingError(Exception):
    """The document is being imported: it cannot be re-imported now."""

    def __init__(self, file_name: DocumentFileName) -> None:
        super().__init__(f"Document {file_name} is already importing")
        self.file_name = file_name


class DocumentIsImportingError(Exception):
    """The document is being imported: it cannot be deleted now."""

    def __init__(self, file_name: DocumentFileName) -> None:
        super().__init__(f"Document {file_name} is importing")
        self.file_name = file_name


class DocumentFileNotRemovedError(Exception):
    """The document is deleted, but its original file could not be removed."""

    def __init__(self, file_name: DocumentFileName) -> None:
        super().__init__(f"Document deleted, but its file could not be removed: {file_name}")
        self.file_name = file_name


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

    def get(self, project: ProjectName, document_id: int) -> Document | None: ...

    def count_fragments(
        self, project: ProjectName, document_id: int, fragment_filter: FragmentFilter
    ) -> int: ...

    def fragments(
        self,
        project: ProjectName,
        document_id: int,
        fragment_filter: FragmentFilter,
        offset: int,
        limit: int,
    ) -> builtins.list[StoredFragment]:
        """Return the matching fragments in document order, from `offset`."""
        ...

    def fragment_locations(
        self, project: ProjectName, document_id: int
    ) -> builtins.list[FragmentLocation]:
        """Return where every fragment of the document sits, in document order."""
        ...

    def complete(
        self,
        project: ProjectName,
        document_id: int,
        fragments: Sequence[Fragment],
        docling_json: str,
        durations: ImportDurations | None = None,
    ) -> None:
        """Store the fragments, the JSON and the durations and set the status to `imported`,
        atomically."""
        ...

    def docling_json(self, project: ProjectName, document_id: int) -> str | None:
        """The stored converted document; None when the document has none."""
        ...

    def docling_json_size(self, project: ProjectName, document_id: int) -> int | None:
        """Size in bytes (UTF-8) of the stored converted document, without reading it."""
        ...

    def restart(self, project: ProjectName, document_id: int) -> Document:
        """Delete the fragments, the JSON and the durations and set the status to
        `importing`, atomically.

        Raise DocumentNotFoundError, or DocumentImportingError if it is already importing
        (checked in the same transaction, so two re-imports cannot both start).
        """
        ...

    def fail(self, project: ProjectName, document_id: int, error: str) -> None:
        """Set the status to `failed` with an error message."""
        ...

    def delete(self, project: ProjectName, document_id: int) -> DocumentFileName:
        """Delete the document, its fragments and its JSON atomically; return its file name.

        Raise DocumentNotFoundError, or DocumentIsImportingError if it is importing
        (checked in the same transaction). Its ids are never given again.
        """
        ...


class DocumentFiles(Protocol):
    """The original files of each project."""

    def exists(self, project: ProjectName, file_name: DocumentFileName) -> bool: ...

    def save(self, project: ProjectName, file_name: DocumentFileName, content: bytes) -> None:
        """Save a new file; raise DocumentAlreadyExistsError if it exists."""
        ...

    def read(self, project: ProjectName, file_name: DocumentFileName) -> bytes: ...

    def remove(self, project: ProjectName, file_name: DocumentFileName) -> None:
        """Remove a file if it is there; raise DocumentFileNotRemovedError if it cannot be."""
        ...


class ConversionProgress(Protocol):
    """Told by a converter where a conversion stands."""

    def waiting(self, queue_position: int | None) -> None:
        """The conversion is queued, at that position when the converter knows it."""
        ...

    def converting(self) -> None:
        """The conversion has started."""
        ...


class DocumentConverter(Protocol):
    """Converts a file and cuts it into fragments."""

    def convert(
        self,
        file_name: DocumentFileName,
        content: bytes,
        progress: ConversionProgress | None = None,
    ) -> Conversion:
        """Raise ConversionFailedError or ConverterUnavailableError on failure."""
        ...


class Clock(Protocol):
    def now(self) -> datetime: ...
