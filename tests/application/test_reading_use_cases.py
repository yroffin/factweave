import pytest
from fakes import FIXED_NOW, InMemoryDocumentStore

from factweave.application.reading import (
    MAX_TEXT_PER_READ,
    FragmentView,
    InvalidArgumentError,
    OutlineDocument,
    OutlineEntry,
    ReadFragments,
)
from factweave.domain.documents import (
    DocumentFileName,
    DocumentNotFoundError,
    Fragment,
    FragmentFilter,
)
from factweave.domain.projects import ProjectName

DEMO = ProjectName("demo")
ALL = FragmentFilter()


def fragment(
    position: int, headings: tuple[str, ...], pages: tuple[int, ...], text: str = ""
) -> Fragment:
    return Fragment(position, text or f"text {position}", headings, pages, ())


def imported(store: InMemoryDocumentStore, fragments: list[Fragment]) -> int:
    document = store.add(DEMO, DocumentFileName("rc.pdf"), FIXED_NOW)
    store.complete(DEMO, document.id, fragments, "{}")
    return document.id


def numbered(count: int) -> list[Fragment]:
    return [fragment(i, ("Title",), (i // 10 + 1,)) for i in range(count)]


def test_first_read_returns_twenty_fragments_and_the_next_offset() -> None:
    store = InMemoryDocumentStore()
    document_id = imported(store, numbered(45))
    page = ReadFragments(store).execute(DEMO, document_id, ALL)
    assert [f.position for f in page.fragments] == list(range(20))
    assert page.total == 45
    assert page.next_offset == 20
    assert page.fragments[0] == FragmentView(
        1, 0, ("Title",), (1,), "text 0", truncated=False, item_refs=()
    )


def test_following_next_offset_returns_every_fragment_once() -> None:
    store = InMemoryDocumentStore()
    document_id = imported(store, numbered(45))
    read = ReadFragments(store)
    positions: list[int] = []
    offset: int | None = 0
    while offset is not None:
        page = read.execute(DEMO, document_id, ALL, offset)
        positions += [f.position for f in page.fragments]
        offset = page.next_offset
    assert positions == list(range(45))


def test_filters_by_page_and_section_and_both() -> None:
    store = InMemoryDocumentStore()
    document_id = imported(
        store,
        [
            fragment(0, ("A",), (1,)),
            fragment(1, ("A", "A.1"), (1, 2)),
            fragment(2, ("B",), (2,)),
        ],
    )
    read = ReadFragments(store)

    def positions(fragment_filter: FragmentFilter) -> list[int]:
        return [f.position for f in read.execute(DEMO, document_id, fragment_filter).fragments]

    assert positions(FragmentFilter(page=2)) == [1, 2]
    assert positions(FragmentFilter(section="A")) == [0, 1]
    assert positions(FragmentFilter(page=2, section="A")) == [1]
    assert read.execute(DEMO, document_id, FragmentFilter(page=2)).total == 2


def test_a_read_stops_before_the_fragment_crossing_the_text_cap() -> None:
    store = InMemoryDocumentStore()
    half = "x" * (MAX_TEXT_PER_READ // 2)
    document_id = imported(store, [fragment(i, (), (), half) for i in range(3)])
    page = ReadFragments(store).execute(DEMO, document_id, ALL)
    assert [f.position for f in page.fragments] == [0, 1]
    assert page.next_offset == 2


def test_a_fragment_over_the_cap_is_returned_alone_and_cut() -> None:
    store = InMemoryDocumentStore()
    document_id = imported(
        store, [fragment(0, (), (), "y" * (MAX_TEXT_PER_READ + 10)), fragment(1, (), ())]
    )
    page = ReadFragments(store).execute(DEMO, document_id, ALL)
    assert len(page.fragments) == 1
    assert page.fragments[0].truncated
    assert len(page.fragments[0].text) == MAX_TEXT_PER_READ
    assert page.next_offset == 1


@pytest.mark.parametrize(
    ("offset", "limit", "argument"), [(0, 0, "limit"), (0, 51, "limit"), (-1, 20, "offset")]
)
def test_invalid_offset_or_limit_names_the_argument(offset: int, limit: int, argument: str) -> None:
    store = InMemoryDocumentStore()
    document_id = imported(store, numbered(1))
    with pytest.raises(InvalidArgumentError) as error:
        ReadFragments(store).execute(DEMO, document_id, ALL, offset, limit)
    assert str(error.value).startswith(f"{argument}:")


def test_unknown_document() -> None:
    store = InMemoryDocumentStore()
    with pytest.raises(DocumentNotFoundError, match="Document 7 not found"):
        ReadFragments(store).execute(DEMO, 7, ALL)
    with pytest.raises(DocumentNotFoundError, match="Document 7 not found"):
        OutlineDocument(store).execute(DEMO, 7)


def test_a_document_not_imported_has_no_fragment() -> None:
    store = InMemoryDocumentStore()
    importing = store.add(DEMO, DocumentFileName("a.pdf"), FIXED_NOW)
    failed = store.add(DEMO, DocumentFileName("b.pdf"), FIXED_NOW)
    store.fail(DEMO, failed.id, "broken")
    for document in (importing, failed):
        page = ReadFragments(store).execute(DEMO, document.id, ALL)
        assert (page.fragments, page.total, page.next_offset) == ([], 0, None)
        assert OutlineDocument(store).execute(DEMO, document.id) == []


def test_outline_lists_each_heading_path_once_in_order() -> None:
    store = InMemoryDocumentStore()
    document_id = imported(
        store,
        [
            fragment(0, (), (1,)),
            fragment(1, ("A",), (1,)),
            fragment(2, ("A", "A.1"), (2,)),
            fragment(3, ("A", "A.1"), (2, 3)),
            fragment(4, ("B",), ()),
            fragment(5, ("A",), (4,)),
        ],
    )
    assert OutlineDocument(store).execute(DEMO, document_id) == [
        OutlineEntry(("A",), 1, 2),
        OutlineEntry(("A", "A.1"), 2, 2),
        OutlineEntry(("B",), None, 1),
    ]
