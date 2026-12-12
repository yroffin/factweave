"""In-memory fakes of the ports, shared by application and UI tests."""

import threading
from collections.abc import Sequence
from dataclasses import replace
from datetime import UTC, datetime

from factweave.domain.documents import (
    ConversionFailedError,
    ConverterUnavailableError,
    Document,
    DocumentAlreadyExistsError,
    DocumentFileName,
    DocumentStatus,
    Fragment,
)
from factweave.domain.projects import ProjectName


class InMemoryProjectRepository:
    def __init__(self, *names: str) -> None:
        self.names = [ProjectName(n) for n in names]

    def list_names(self) -> list[ProjectName]:
        return list(self.names)

    def exists(self, name: ProjectName) -> bool:
        return name in self.names

    def create(self, name: ProjectName) -> None:
        self.names.append(name)


FIXED_NOW = datetime(2026, 12, 12, 9, 0, tzinfo=UTC)


class FixedClock:
    def now(self) -> datetime:
        return FIXED_NOW


class InMemoryDocumentStore:
    def __init__(self) -> None:
        self.documents: dict[ProjectName, list[Document]] = {}
        self.fragments: dict[tuple[ProjectName, int], list[Fragment]] = {}
        self._next_id = 1

    def add(
        self, project: ProjectName, file_name: DocumentFileName, imported_at: datetime
    ) -> Document:
        document = Document(
            self._next_id, file_name, DocumentStatus.IMPORTING, None, imported_at, 0
        )
        self._next_id += 1
        self.documents.setdefault(project, []).append(document)
        return document

    def exists(self, project: ProjectName, file_name: DocumentFileName) -> bool:
        return any(d.file_name == file_name for d in self.documents.get(project, []))

    def list(self, project: ProjectName) -> list[Document]:
        return list(self.documents.get(project, []))

    def _update(self, project: ProjectName, document_id: int, **changes: object) -> None:
        documents = self.documents[project]
        index = next(i for i, d in enumerate(documents) if d.id == document_id)
        documents[index] = replace(documents[index], **changes)  # type: ignore[arg-type]

    def complete(
        self, project: ProjectName, document_id: int, fragments: Sequence[Fragment]
    ) -> None:
        self.fragments[(project, document_id)] = list(fragments)
        self._update(
            project,
            document_id,
            status=DocumentStatus.IMPORTED,
            error=None,
            fragment_count=len(fragments),
        )

    def fail(self, project: ProjectName, document_id: int, error: str) -> None:
        self._update(project, document_id, status=DocumentStatus.FAILED, error=error)


class InMemoryDocumentFiles:
    def __init__(self) -> None:
        self.files: dict[tuple[ProjectName, DocumentFileName], bytes] = {}

    def exists(self, project: ProjectName, file_name: DocumentFileName) -> bool:
        return (project, file_name) in self.files

    def save(self, project: ProjectName, file_name: DocumentFileName, content: bytes) -> None:
        if (project, file_name) in self.files:
            raise DocumentAlreadyExistsError(file_name)
        self.files[(project, file_name)] = content

    def read(self, project: ProjectName, file_name: DocumentFileName) -> bytes:
        return self.files[(project, file_name)]


def sample_fragments(count: int = 2) -> list[Fragment]:
    return [
        Fragment(i, f"Heading\nText {i}", ("Heading",), (i + 1,), (f"#/texts/{i}",))
        for i in range(count)
    ]


class FakeConverter:
    """Returns fragments, or raises; `gate` lets a test hold a conversion running."""

    def __init__(
        self,
        fragments: list[Fragment] | None = None,
        error: Exception | None = None,
    ) -> None:
        self.fragments = sample_fragments() if fragments is None else fragments
        self.error = error
        self.gate = threading.Event()
        self.gate.set()
        self.calls: list[tuple[DocumentFileName, bytes]] = []

    def convert(self, file_name: DocumentFileName, content: bytes) -> list[Fragment]:
        self.calls.append((file_name, content))
        self.gate.wait(timeout=10)
        if self.error is not None:
            raise self.error
        return self.fragments


__all__ = [
    "ConversionFailedError",
    "ConverterUnavailableError",
    "FakeConverter",
    "FixedClock",
    "InMemoryDocumentFiles",
    "InMemoryDocumentStore",
    "InMemoryProjectRepository",
    "sample_fragments",
]
