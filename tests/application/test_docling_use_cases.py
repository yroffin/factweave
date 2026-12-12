import json

import pytest
from fakes import FIXED_NOW, InMemoryDocumentStore, sample_fragments

from factweave.application.docling import (
    DoclingItem,
    DoclingJsonMissingError,
    DoclingJsonTooLargeError,
    ReadDoclingItems,
    ReadDoclingJson,
)
from factweave.application.documents import GetDocument
from factweave.domain.documents import DocumentFileName, DocumentNotFoundError
from factweave.domain.projects import ProjectName

DEMO = ProjectName("demo")
DOCLING = {
    "schema_name": "DoclingDocument",
    "texts": [
        {"self_ref": "#/texts/0", "label": "section_header", "prov": [{"page_no": 1}]},
        {"self_ref": "#/texts/1", "label": "text", "prov": [{"page_no": 2}, {"page_no": 1}]},
    ],
    "tables": [{"self_ref": "#/tables/0", "label": "table", "prov": []}],
}


def imported(store: InMemoryDocumentStore, docling: object = DOCLING) -> int:
    document = store.add(DEMO, DocumentFileName("rc.pdf"), FIXED_NOW)
    store.complete(DEMO, document.id, sample_fragments(2), json.dumps(docling))
    return document.id


def without_json(store: InMemoryDocumentStore) -> int:
    """A document imported before the converted document was kept."""
    document_id = imported(store)
    del store.stored_json[(DEMO, document_id)]
    return document_id


def test_get_document() -> None:
    store = InMemoryDocumentStore()
    document_id = imported(store)
    assert GetDocument(store).execute(DEMO, document_id).file_name == DocumentFileName("rc.pdf")
    with pytest.raises(DocumentNotFoundError, match="Document 9 not found"):
        GetDocument(store).execute(DEMO, 9)


def test_read_docling_json_returns_the_stored_text() -> None:
    store = InMemoryDocumentStore()
    document_id = imported(store)
    assert json.loads(ReadDoclingJson(store).execute(DEMO, document_id)) == DOCLING


def test_read_docling_json_errors() -> None:
    store = InMemoryDocumentStore()
    with pytest.raises(DocumentNotFoundError):
        ReadDoclingJson(store).execute(DEMO, 9)
    document_id = without_json(store)
    with pytest.raises(DoclingJsonMissingError, match="No docling JSON: re-import the document"):
        ReadDoclingJson(store).execute(DEMO, document_id)


def test_read_docling_json_above_the_limit_is_refused_without_reading_it() -> None:
    store = InMemoryDocumentStore()
    document_id = imported(store)
    size = len(json.dumps(DOCLING).encode())
    assert ReadDoclingJson(store).execute(DEMO, document_id, max_bytes=size)

    def never_read(project: ProjectName, document_id: int) -> str | None:
        raise AssertionError("the JSON must not be read")

    store.docling_json = never_read  # type: ignore[method-assign]
    with pytest.raises(DoclingJsonTooLargeError) as error:
        ReadDoclingJson(store).execute(DEMO, document_id, max_bytes=size - 1)
    assert error.value.size_bytes == size


def test_too_large_message_gives_the_size_in_mb() -> None:
    message = str(DoclingJsonTooLargeError(int(12.34 * 1024 * 1024)))
    assert message == "Docling JSON too large to view (12.3 MB): download it"


def test_read_docling_items_resolves_the_refs() -> None:
    store = InMemoryDocumentStore()
    document_id = imported(store)
    items = ReadDoclingItems(store).execute(
        DEMO, document_id, ("#/texts/1", "#/tables/0", "#/texts/7", "#/nothing/0")
    )
    assert items[0] == DoclingItem(
        "#/texts/1",
        "text",
        (1, 2),
        json.dumps(DOCLING["texts"][1]),  # type: ignore[index]
    )
    assert (items[1].label, items[1].pages) == ("table", ())
    assert items[2] == DoclingItem("#/texts/7", None, (), None)
    assert items[3] == DoclingItem("#/nothing/0", None, (), None)


def test_read_docling_items_errors() -> None:
    store = InMemoryDocumentStore()
    with pytest.raises(DocumentNotFoundError):
        ReadDoclingItems(store).execute(DEMO, 9, ("#/texts/0",))
    document_id = without_json(store)
    with pytest.raises(DoclingJsonMissingError):
        ReadDoclingItems(store).execute(DEMO, document_id, ("#/texts/0",))
