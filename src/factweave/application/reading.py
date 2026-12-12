"""Use cases reading what docling produced: fragments and outline of a document."""

from dataclasses import dataclass

from factweave.domain.documents import (
    DocumentNotFoundError,
    DocumentStore,
    FragmentFilter,
)
from factweave.domain.projects import ProjectName

DEFAULT_FRAGMENTS_PER_READ = 20
MAX_FRAGMENTS_PER_READ = 50
MAX_TEXT_PER_READ = 100_000
"""Characters of fragment text in one read; keeps responses to the AI client small."""


class InvalidArgumentError(ValueError):
    def __init__(self, argument: str, message: str) -> None:
        super().__init__(f"{argument}: {message}")
        self.argument = argument


@dataclass(frozen=True)
class FragmentView:
    id: int
    position: int
    headings: tuple[str, ...]
    pages: tuple[int, ...]
    text: str
    truncated: bool
    item_refs: tuple[str, ...]


@dataclass(frozen=True)
class FragmentPage:
    fragments: list[FragmentView]
    total: int
    """Fragments matching the filter, in the whole document."""
    next_offset: int | None
    """Offset of the next read; None when every matching fragment was returned."""


@dataclass(frozen=True)
class OutlineEntry:
    headings: tuple[str, ...]
    first_page: int | None
    fragment_count: int


def _require_document(store: DocumentStore, project: ProjectName, document_id: int) -> None:
    if store.get(project, document_id) is None:
        raise DocumentNotFoundError(document_id)


class ReadFragments:
    """Fragments of one document in order, paginated and capped in characters.

    Raises DocumentNotFoundError or InvalidArgumentError.
    """

    def __init__(self, store: DocumentStore) -> None:
        self._store = store

    def execute(
        self,
        project: ProjectName,
        document_id: int,
        fragment_filter: FragmentFilter,
        offset: int = 0,
        limit: int = DEFAULT_FRAGMENTS_PER_READ,
    ) -> FragmentPage:
        if not 1 <= limit <= MAX_FRAGMENTS_PER_READ:
            raise InvalidArgumentError(
                "limit", f"must be between 1 and {MAX_FRAGMENTS_PER_READ}, got {limit}"
            )
        if offset < 0:
            raise InvalidArgumentError("offset", f"must be 0 or more, got {offset}")
        _require_document(self._store, project, document_id)
        total = self._store.count_fragments(project, document_id, fragment_filter)
        candidates = self._store.fragments(project, document_id, fragment_filter, offset, limit)
        views: list[FragmentView] = []
        used = 0
        for stored in candidates:
            text = stored.fragment.text
            if views and used + len(text) > MAX_TEXT_PER_READ:
                break  # the next read starts with this fragment
            truncated = len(text) > MAX_TEXT_PER_READ
            text = text[:MAX_TEXT_PER_READ]
            used += len(text)
            views.append(
                FragmentView(
                    id=stored.id,
                    position=stored.fragment.position,
                    headings=stored.fragment.headings,
                    pages=stored.fragment.pages,
                    text=text,
                    truncated=truncated,
                    item_refs=stored.fragment.item_refs,
                )
            )
        next_offset = offset + len(views)
        return FragmentPage(views, total, next_offset if next_offset < total else None)


class OutlineDocument:
    """Distinct heading paths of a document, in order of first appearance.

    Raises DocumentNotFoundError.
    """

    def __init__(self, store: DocumentStore) -> None:
        self._store = store

    def execute(self, project: ProjectName, document_id: int) -> list[OutlineEntry]:
        _require_document(self._store, project, document_id)
        first_pages: dict[tuple[str, ...], int | None] = {}
        counts: dict[tuple[str, ...], int] = {}
        for location in self._store.fragment_locations(project, document_id):
            if not location.headings:
                continue
            if location.headings not in counts:
                first_pages[location.headings] = min(location.pages, default=None)
                counts[location.headings] = 0
            counts[location.headings] += 1
        return [OutlineEntry(path, first_pages[path], count) for path, count in counts.items()]
