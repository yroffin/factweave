"""Documents imported into a project and their fragments (spec: docs/specs/documents.md)."""

import builtins
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Protocol

from factweave.domain.projects import ProjectName

_MAX_NAME_BYTES = 255


class DocumentStatus(StrEnum):
    IMPORTING = "importing"
    IMPORTED = "imported"
    FAILED = "failed"


class Importer(StrEnum):
    """What imports a document, chosen by the person when uploading it."""

    DOCLING = "docling"
    """Documents (PDF, Word, HTML...), converted by docling in `ingest`."""
    CODE = "code"
    """Code archives (.zip), cut by `code-ingest` (ADR 0013)."""


CODE_ARCHIVE_SUFFIX = ".zip"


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
class ArchiveCounts:
    """What a code archive held."""

    file_count: int
    """Files cut into fragments."""
    error_count: int
    """Files with a syntax error or bytes that could not be decoded."""
    skipped_count: int
    """Entries not read: folders, symbolic links, files the profile does not select."""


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
    importer: Importer = Importer.DOCLING
    archive: ArchiveCounts | None = None
    """For an imported code archive; None otherwise."""


@dataclass(frozen=True)
class CodeLocation:
    """Where a fragment of a code archive sits: its file and lines."""

    language: str
    path: str
    """Path inside the archive."""
    line_start: int
    """From 1."""
    line_end: int
    """Inclusive."""


@dataclass(frozen=True)
class Fragment:
    """A unit of a document that facts cite; its id is given by the store."""

    position: int
    text: str
    headings: tuple[str, ...]
    pages: tuple[int, ...]
    item_refs: tuple[str, ...]
    code: CodeLocation | None = None
    """For a fragment of a code archive; None for a docling fragment."""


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
class FragmentSource:
    """Where a cited fragment comes from, as a reviewer reads it: its document and
    pages."""

    fragment_id: int
    document_id: int
    document_name: str
    pages: tuple[int, ...]
    code: CodeLocation | None = None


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


class NoSearchWordError(ValueError):
    """A search query holds no word to search."""

    def __init__(self) -> None:
        super().__init__("no word to search")


@dataclass(frozen=True)
class SearchTerm:
    """One word, or several words forming a phrase; `prefix` lets the last word start a
    longer one."""

    words: tuple[str, ...]
    prefix: bool = False


def _is_word_char(char: str) -> bool:
    return char.isalnum()


def parse_search_terms(text: str) -> tuple[tuple[SearchTerm, ...], ...]:
    """Parse the query syntax of docs/specs/documents.md (Searching fragments).

    Returns groups that are all required (AND); a group matches when any of its terms
    does (OR). Words are runs of letters and digits; every other character separates
    them. `"..."` is a phrase (an unclosed quote runs to the end), a word directly
    followed by `*` is a prefix, `OR` between two terms joins them. Raise
    NoSearchWordError when no word is left.
    """
    text = unicodedata.normalize("NFC", text)
    tokens: list[SearchTerm | None] = []  # None stands for the OR operator
    index = 0
    while index < len(text):
        char = text[index]
        if char == '"':
            end = text.find('"', index + 1)
            end = len(text) if end == -1 else end
            words = _words(text[index + 1 : end])
            if words:
                tokens.append(SearchTerm(words))
            index = end + 1
        elif _is_word_char(char):
            end = index
            while end < len(text) and _is_word_char(text[end]):
                end += 1
            word = text[index:end]
            prefix = end < len(text) and text[end] == "*"
            tokens.append(None if word == "OR" and not prefix else SearchTerm((word,), prefix))
            index = end + 1 if prefix else end
        else:
            index += 1
    groups: list[list[SearchTerm]] = []
    joining = False
    for token in tokens:
        if token is None:
            joining = bool(groups)  # an OR with no term before it is dropped
        elif joining:
            groups[-1].append(token)
            joining = False
        else:
            groups.append([token])
    if not groups:
        raise NoSearchWordError
    return tuple(tuple(group) for group in groups)


def _words(text: str) -> tuple[str, ...]:
    words: list[str] = []
    current: list[str] = []
    for char in text + " ":
        if _is_word_char(char):
            current.append(char)
        elif current:
            words.append("".join(current))
            current = []
    return tuple(words)


@dataclass(frozen=True)
class FragmentQuery:
    """A full-text search over the fragments of a project, or of one document."""

    text: str
    document_id: int | None = None
    offset: int = 0
    limit: int = 20
    terms: tuple[tuple[SearchTerm, ...], ...] = field(init=False, compare=False)
    """The parsed text: groups all required, terms of a group alternatives."""

    def __post_init__(self) -> None:
        object.__setattr__(self, "terms", parse_search_terms(self.text))


@dataclass(frozen=True)
class SearchHit:
    fragment_id: int
    document_id: int
    file_name: DocumentFileName
    position: int
    headings: tuple[str, ...]
    pages: tuple[int, ...]
    snippet: str
    """At most 300 characters of the text around the matches, matches in `[` `]`."""
    code: CodeLocation | None = None


@dataclass(frozen=True)
class SearchPage:
    hits: list[SearchHit]
    total: int
    """Fragments matching the query."""
    next_offset: int | None
    """Offset of the next page; None when the last hit was returned."""


class FragmentNotFoundError(Exception):
    def __init__(self, fragment_id: int) -> None:
        super().__init__(f"Fragment {fragment_id} not found")
        self.fragment_id = fragment_id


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


class DocumentCitedError(Exception):
    """Facts or relations cite fragments of the document: it cannot be deleted or
    re-imported."""

    def __init__(self, file_name: DocumentFileName, count: int) -> None:
        super().__init__(f"Document {file_name} has {count} facts: delete them first")
        self.file_name = file_name
        self.count = count


class DocumentFileNotRemovedError(Exception):
    """The document is deleted, but its original file could not be removed."""

    def __init__(self, file_name: DocumentFileName) -> None:
        super().__init__(f"Document deleted, but its file could not be removed: {file_name}")
        self.file_name = file_name


class NotACodeArchiveError(Exception):
    """A code import of a file that is not a .zip archive."""

    def __init__(self, file_name: DocumentFileName) -> None:
        super().__init__(f"{file_name}: a code import takes a .zip file")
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
        self,
        project: ProjectName,
        file_name: DocumentFileName,
        imported_at: datetime,
        importer: Importer = Importer.DOCLING,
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

    def fragment_offset(
        self, project: ProjectName, document_id: int, fragment_id: int
    ) -> int | None:
        """How many fragments of the document come before this one; None when the
        fragment is not in the document."""
        ...

    def search(self, project: ProjectName, query: FragmentQuery) -> SearchPage:
        """Return the fragments matching the query, best first (bm25, headings weighted
        2, text 1; ties in document order), from `query.offset`."""
        ...

    def fragments_by_id(
        self, project: ProjectName, fragment_ids: Sequence[int]
    ) -> builtins.list[StoredFragment]:
        """Return the stored fragments among these ids, in any order; unknown ids are
        left out."""
        ...

    def fragment_sources(
        self, project: ProjectName, fragment_ids: Sequence[int]
    ) -> builtins.list[FragmentSource]:
        """Return the document and pages of the fragments among these ids, in any
        order; unknown ids are left out."""
        ...

    def complete(
        self,
        project: ProjectName,
        document_id: int,
        fragments: Sequence[Fragment],
        docling_json: str | None,
        durations: ImportDurations | None = None,
        archive: ArchiveCounts | None = None,
    ) -> None:
        """Store the fragments, the JSON (none for a code archive), the durations and the
        archive counts and set the status to `imported`, atomically."""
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

        Raise DocumentNotFoundError, DocumentImportingError if it is already importing
        (checked in the same transaction, so two re-imports cannot both start), or
        DocumentCitedError if facts or relations cite its fragments.
        """
        ...

    def fail(self, project: ProjectName, document_id: int, error: str) -> None:
        """Set the status to `failed` with an error message."""
        ...

    def delete(self, project: ProjectName, document_id: int) -> DocumentFileName:
        """Delete the document, its fragments and its JSON atomically; return its file name.

        Raise DocumentNotFoundError, DocumentIsImportingError if it is importing, or
        DocumentCitedError if facts or relations cite its fragments (checked in the same
        transaction). Its ids are never given again.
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


@dataclass(frozen=True)
class SourceRule:
    """Files of an archive matching `pattern` are read as `language`."""

    pattern: str
    language: str


@dataclass(frozen=True)
class CodeSources:
    """Which files of a code archive are read, and in which language (a profile's
    `code_sources`)."""

    include: tuple[SourceRule, ...]
    exclude: tuple[str, ...] = ()


@dataclass(frozen=True)
class ArchiveCut:
    """What the code cutter returns."""

    fragments: list[Fragment]
    counts: ArchiveCounts


class CodeCutter(Protocol):
    """Cuts a code archive into fragments."""

    def cut(
        self,
        file_name: DocumentFileName,
        content: bytes,
        sources: CodeSources,
        progress: ConversionProgress | None = None,
    ) -> ArchiveCut:
        """Raise ConversionFailedError (the archive is refused: its message) or
        ConverterUnavailableError on failure."""
        ...


class Clock(Protocol):
    def now(self) -> datetime: ...
