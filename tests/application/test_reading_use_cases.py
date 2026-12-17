from typing import Any

import pytest
from fakes import FIXED_NOW, InMemoryDocumentStore

from factweave.application.reading import (
    MAX_TEXT_PER_READ,
    FragmentView,
    GetFragments,
    InvalidArgumentError,
    OutlineDocument,
    OutlineEntry,
    ReadFragments,
    ReadFragmentSources,
    SearchFragments,
)
from factweave.domain.documents import (
    DocumentFileName,
    DocumentNotFoundError,
    Fragment,
    FragmentFilter,
    FragmentNotFoundError,
    FragmentSource,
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


# Searching and getting fragments (change 0001)


def searchable() -> tuple[InMemoryDocumentStore, int, int]:
    store = InMemoryDocumentStore()
    first = imported(store, [fragment(0, (), (), "Le délai"), fragment(1, (), (), "autre")])
    second = store.add(DEMO, DocumentFileName("cctp.pdf"), FIXED_NOW)
    store.complete(DEMO, second.id, [fragment(0, (), (), "délai")], "{}")
    return store, first, second.id


def test_search_finds_the_fragments_of_every_document() -> None:
    store, first, second = searchable()
    page = SearchFragments(store).execute(DEMO, "délai")
    assert [(hit.document_id, hit.position) for hit in page.hits] == [(first, 0), (second, 0)]
    assert (page.total, page.next_offset) == (2, None)


def test_search_in_one_document() -> None:
    store, _, second = searchable()
    page = SearchFragments(store).execute(DEMO, "délai", document_id=second)
    assert [hit.document_id for hit in page.hits] == [second]


def test_search_in_an_unknown_document() -> None:
    store, _, _ = searchable()
    with pytest.raises(DocumentNotFoundError, match="Document 99 not found"):
        SearchFragments(store).execute(DEMO, "délai", document_id=99)


@pytest.mark.parametrize(
    ("arguments", "message"),
    [
        ({"text": ""}, "query: no word to search"),
        ({"text": "( : -"}, "query: no word to search"),
        ({"text": "x", "limit": 51}, "limit: must be between 1 and 50, got 51"),
        ({"text": "x", "limit": 0}, "limit: must be between 1 and 50, got 0"),
        ({"text": "x", "offset": -1}, "offset: must be 0 or more, got -1"),
    ],
)
def test_search_arguments(arguments: dict[str, Any], message: str) -> None:
    store, _, _ = searchable()
    with pytest.raises(InvalidArgumentError) as raised:
        SearchFragments(store).execute(DEMO, **arguments)
    assert str(raised.value) == message


def test_get_returns_the_fragments_in_the_order_asked() -> None:
    store = InMemoryDocumentStore()
    imported(store, numbered(5))
    selection = GetFragments(store).execute(DEMO, [4, 1, 3])
    assert [view.id for view in selection.fragments] == [4, 1, 3]
    assert selection.fragments[1] == FragmentView(
        1, 0, ("Title",), (1,), "text 0", truncated=False, item_refs=()
    )
    assert selection.remaining_ids == []


def test_get_takes_one_to_twenty_ids() -> None:
    store = InMemoryDocumentStore()
    imported(store, numbered(25))
    assert len(GetFragments(store).execute(DEMO, list(range(1, 21))).fragments) == 20
    for ids in ([], list(range(1, 22))):
        with pytest.raises(InvalidArgumentError) as raised:
            GetFragments(store).execute(DEMO, ids)
        assert str(raised.value) == f"fragment_ids: must hold 1 to 20 ids, got {len(ids)}"


def test_get_an_unknown_id_returns_nothing() -> None:
    store = InMemoryDocumentStore()
    imported(store, numbered(2))
    with pytest.raises(FragmentNotFoundError, match="Fragment 9 not found"):
        GetFragments(store).execute(DEMO, [1, 9, 2])


def test_get_keeps_the_text_cap_and_tells_the_ids_left_out() -> None:
    store = InMemoryDocumentStore()
    half = "x" * (MAX_TEXT_PER_READ // 2)
    imported(
        store,
        [
            fragment(0, (), (), half),
            fragment(1, (), (), half),
            fragment(2, (), (), "y"),
            fragment(3, (), (), "z" * (MAX_TEXT_PER_READ + 1)),
        ],
    )
    get = GetFragments(store)
    selection = get.execute(DEMO, [1, 2, 3])
    assert ([v.id for v in selection.fragments], selection.remaining_ids) == ([1, 2], [3])
    [long] = get.execute(DEMO, [4, 3]).fragments
    assert long.truncated and len(long.text) == MAX_TEXT_PER_READ
    assert get.execute(DEMO, [4, 3]).remaining_ids == [3]


def test_fragment_sources_of_cited_fragments() -> None:
    store = InMemoryDocumentStore()
    document_id = imported(store, [fragment(0, (), (2, 3)), fragment(1, (), ())])
    ids = [s.id for s in store.fragments(DEMO, document_id, ALL, 0, 20)]
    read = ReadFragmentSources(store)
    sources = sorted(read.execute(DEMO, [ids[1], ids[0], ids[1]]), key=lambda s: s.fragment_id)
    assert sources == [
        FragmentSource(ids[0], document_id, "rc.pdf", (2, 3)),
        FragmentSource(ids[1], document_id, "rc.pdf", ()),
    ]
    assert read.execute(DEMO, []) == []
