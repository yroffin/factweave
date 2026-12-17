"""Use cases reading what docling produced: fragments and outline of a document."""

from collections.abc import Iterable
from dataclasses import dataclass
from enum import StrEnum

from factweave.domain.documents import (
    CodeLocation,
    DocumentNotFoundError,
    DocumentStore,
    FragmentFilter,
    FragmentNotFoundError,
    FragmentQuery,
    FragmentSource,
    NoSearchWordError,
    SearchPage,
    StoredFragment,
)
from factweave.domain.projects import ProjectName

DEFAULT_FRAGMENTS_PER_READ = 20
MAX_FRAGMENTS_PER_READ = 50
MAX_TEXT_PER_READ = 100_000
"""Characters of fragment text in one read; keeps responses to the AI client small."""
DEFAULT_HITS_PER_SEARCH = 20
MAX_HITS_PER_SEARCH = 50
MAX_FRAGMENTS_PER_GET = 20
MAX_OUTLINE_ENTRIES = 500
"""Entries in one outline read: a code base has one heading path per function."""


class ArgumentProblem(StrEnum):
    """What is wrong with an argument, when the UI may show it translated."""

    OUT_OF_RANGE = "out_of_range"
    NOT_ONE_OF = "not_one_of"
    EMPTY = "empty"


class InvalidArgumentError(ValueError):
    """`argument: message`; built with `out_of_range`, `not_one_of` or `empty`, it also
    keeps a `reason` and the values of its message."""

    def __init__(  # noqa: PLR0913: the values a translated message needs
        self,
        argument: str,
        message: str,
        reason: ArgumentProblem | None = None,
        *,
        low: int | None = None,
        high: int | None = None,
        value: str | int | None = None,
        allowed: str | None = None,
    ) -> None:
        super().__init__(f"{argument}: {message}")
        self.argument = argument
        self.reason = reason
        self.low = low
        self.high = high
        self.value = value
        self.allowed = allowed

    @classmethod
    def out_of_range(cls, argument: str, low: int, high: int, value: int) -> "InvalidArgumentError":
        message = f"must be between {low} and {high}, got {value}"
        return cls(argument, message, ArgumentProblem.OUT_OF_RANGE, low=low, high=high, value=value)

    @classmethod
    def not_one_of(cls, argument: str, allowed: str, raw: str) -> "InvalidArgumentError":
        message = f"must be one of {allowed}, got {raw!r}"
        return cls(argument, message, ArgumentProblem.NOT_ONE_OF, value=repr(raw), allowed=allowed)

    @classmethod
    def empty(cls, argument: str) -> "InvalidArgumentError":
        return cls(argument, "must not be empty", ArgumentProblem.EMPTY)


@dataclass(frozen=True)
class FragmentView:
    id: int
    position: int
    headings: tuple[str, ...]
    pages: tuple[int, ...]
    text: str
    truncated: bool
    item_refs: tuple[str, ...]
    code: CodeLocation | None = None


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


@dataclass(frozen=True)
class OutlinePage:
    entries: list[OutlineEntry]
    total: int
    """Entries of the whole outline."""
    next_offset: int | None
    """Offset of the next read; None when the last entry was returned."""


def check_page(offset: int, limit: int, max_limit: int) -> None:
    if not 1 <= limit <= max_limit:
        raise InvalidArgumentError.out_of_range("limit", 1, max_limit, limit)
    if offset < 0:
        raise InvalidArgumentError("offset", f"must be 0 or more, got {offset}")


def _capped_views(candidates: list[StoredFragment]) -> list[FragmentView]:
    """The fragments in order while their texts hold MAX_TEXT_PER_READ characters; the
    first one always, cut and marked truncated when longer."""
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
                code=stored.fragment.code,
            )
        )
    return views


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
        check_page(offset, limit, MAX_FRAGMENTS_PER_READ)
        _require_document(self._store, project, document_id)
        total = self._store.count_fragments(project, document_id, fragment_filter)
        candidates = self._store.fragments(project, document_id, fragment_filter, offset, limit)
        views = _capped_views(candidates)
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

    def page(
        self,
        project: ProjectName,
        document_id: int,
        offset: int = 0,
        limit: int = MAX_OUTLINE_ENTRIES,
    ) -> OutlinePage:
        """The outline from `offset`, at most `limit` entries.

        Raises DocumentNotFoundError or InvalidArgumentError.
        """
        check_page(offset, limit, MAX_OUTLINE_ENTRIES)
        entries = self.execute(project, document_id)
        chosen = entries[offset : offset + limit]
        next_offset = offset + len(chosen)
        return OutlinePage(
            chosen, len(entries), next_offset if chosen and next_offset < len(entries) else None
        )


class SearchFragments:
    """Fragments of a project, or of one document, matching a full-text query, best
    first and paginated.

    Raises DocumentNotFoundError or InvalidArgumentError.
    """

    def __init__(self, store: DocumentStore) -> None:
        self._store = store

    def execute(
        self,
        project: ProjectName,
        text: str,
        document_id: int | None = None,
        offset: int = 0,
        limit: int = DEFAULT_HITS_PER_SEARCH,
    ) -> SearchPage:
        check_page(offset, limit, MAX_HITS_PER_SEARCH)
        try:
            query = FragmentQuery(text, document_id, offset, limit)
        except NoSearchWordError as error:
            raise InvalidArgumentError("query", str(error)) from error
        if document_id is not None:
            _require_document(self._store, project, document_id)
        return self._store.search(project, query)


@dataclass(frozen=True)
class FragmentSelection:
    fragments: list[FragmentView]
    """The fragments asked, in the order asked, within MAX_TEXT_PER_READ characters."""
    remaining_ids: list[int]
    """Ids asked but left out by the character cap, in the order asked; ask them again."""


class GetFragments:
    """Fragments of a project by their ids, in the order asked, capped in characters.

    Raises FragmentNotFoundError or InvalidArgumentError.
    """

    def __init__(self, store: DocumentStore) -> None:
        self._store = store

    def execute(self, project: ProjectName, fragment_ids: list[int]) -> FragmentSelection:
        if not 1 <= len(fragment_ids) <= MAX_FRAGMENTS_PER_GET:
            raise InvalidArgumentError(
                "fragment_ids",
                f"must hold 1 to {MAX_FRAGMENTS_PER_GET} ids, got {len(fragment_ids)}",
            )
        found = {s.id: s for s in self._store.fragments_by_id(project, fragment_ids)}
        for fragment_id in fragment_ids:
            if fragment_id not in found:
                raise FragmentNotFoundError(fragment_id)
        views = _capped_views([found[fragment_id] for fragment_id in fragment_ids])
        return FragmentSelection(views, fragment_ids[len(views) :])


class LocateFragment:
    """The offset of a fragment in its document, to read the document from it; None
    when the fragment is not in that document."""

    def __init__(self, store: DocumentStore) -> None:
        self._store = store

    def execute(self, project: ProjectName, document_id: int, fragment_id: int) -> int | None:
        return self._store.fragment_offset(project, document_id, fragment_id)


class ReadFragmentSources:
    """The document and pages of cited fragments, as a reviewer reads a source;
    unknown ids are left out."""

    def __init__(self, store: DocumentStore) -> None:
        self._store = store

    def execute(self, project: ProjectName, fragment_ids: Iterable[int]) -> list[FragmentSource]:
        ids = sorted(set(fragment_ids))
        return self._store.fragment_sources(project, ids) if ids else []
