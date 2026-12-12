"""Use cases on the converted document docling produced (DoclingDocument JSON)."""

import json
from dataclasses import dataclass

from factweave.domain.documents import DocumentNotFoundError, DocumentStore
from factweave.domain.projects import ProjectName

MAX_VIEWABLE_JSON_BYTES = 10 * 1024 * 1024
"""Above this size, the whole JSON is only downloaded: a browser editor would choke."""
_BYTES_PER_MB = 1024 * 1024


class DoclingJsonMissingError(Exception):
    """The document was imported before its converted document was kept."""

    def __init__(self) -> None:
        super().__init__("No docling JSON: re-import the document")


class DoclingJsonTooLargeError(Exception):
    def __init__(self, size_bytes: int) -> None:
        super().__init__(
            f"Docling JSON too large to view ({size_bytes / _BYTES_PER_MB:.1f} MB): download it"
        )
        self.size_bytes = size_bytes


@dataclass(frozen=True)
class DoclingItem:
    """One docling item a fragment covers, as found in the converted document."""

    ref: str
    """JSON pointer of the item (`#/texts/3`), as in the fragment's item_refs."""
    label: str | None
    """docling's label (`text`, `table`...); None when the reference is not found."""
    pages: tuple[int, ...]
    json: str | None
    """The item as JSON text; None when the reference is not found."""


def _require_json(store: DocumentStore, project: ProjectName, document_id: int) -> str:
    if store.get(project, document_id) is None:
        raise DocumentNotFoundError(document_id)
    docling_json = store.docling_json(project, document_id)
    if docling_json is None:
        raise DoclingJsonMissingError
    return docling_json


class ReadDoclingJson:
    """The stored converted document as JSON text.

    With `max_bytes`, a larger document raises DoclingJsonTooLargeError before it is
    read. Raises DocumentNotFoundError or DoclingJsonMissingError.
    """

    def __init__(self, store: DocumentStore) -> None:
        self._store = store

    def execute(self, project: ProjectName, document_id: int, max_bytes: int | None = None) -> str:
        if max_bytes is not None:
            size = self._store.docling_json_size(project, document_id)
            if size is not None and size > max_bytes:
                raise DoclingJsonTooLargeError(size)
        return _require_json(self._store, project, document_id)


def _resolve(document: object, ref: str) -> object | None:
    """Follow a JSON pointer such as `#/texts/3`; None when it leads nowhere."""
    node = document
    for part in ref.removeprefix("#/").split("/"):
        if isinstance(node, dict) and part in node:
            node = node[part]
        elif isinstance(node, list) and part.isdigit() and int(part) < len(node):
            node = node[int(part)]
        else:
            return None
    return node


def _item(ref: str, node: object | None) -> DoclingItem:
    if not isinstance(node, dict):
        return DoclingItem(ref, None, (), None)
    label = node.get("label")
    provenance = node.get("prov")
    pages = sorted(
        {
            prov["page_no"]
            for prov in (provenance if isinstance(provenance, list) else [])
            if isinstance(prov, dict) and isinstance(prov.get("page_no"), int)
        }
    )
    return DoclingItem(
        ref,
        label if isinstance(label, str) else None,
        tuple(pages),
        json.dumps(node, ensure_ascii=False),
    )


class ReadDoclingItems:
    """The docling items behind a fragment's item_refs.

    Raises DocumentNotFoundError or DoclingJsonMissingError.
    """

    def __init__(self, store: DocumentStore) -> None:
        self._store = store

    def execute(
        self, project: ProjectName, document_id: int, refs: tuple[str, ...]
    ) -> list[DoclingItem]:
        document = json.loads(_require_json(self._store, project, document_id))
        return [_item(ref, _resolve(document, ref)) for ref in refs]
