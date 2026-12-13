"""docling-serve client: hybrid chunking through the async endpoints."""

import json
import time
from collections.abc import Callable
from typing import Any

import httpx
from pydantic import BaseModel

from factweave.domain.documents import (
    Conversion,
    ConversionFailedError,
    ConverterUnavailableError,
    DocumentFileName,
    Fragment,
)

# Hybrid chunker: splits any chunk above the token limit, tables by rows with their
# header repeated, so no fragment is too large to read or cite (ADR 0006).
SUBMIT_PATH = "/v1/chunk/hybrid/file/async"
# Options of every import (spec: docs/specs/documents.md, Import).
IMPORT_OPTIONS = {
    "include_converted_doc": "true",  # the DoclingDocument JSON comes with the chunks
    # Tables as triplets ("<row header>, <column header> = <cell>"): every cell keeps
    # its headers when the hybrid chunker splits a table. Markdown tables lose their
    # columns when split under a header spanning all columns (ADR 0006).
    "chunking_use_markdown_tables": "false",
    "convert_do_pdf_heading_hierarchy": "true",  # heading levels of PDF files
    "chunking_max_tokens": "2000",  # upper bound of a fragment (about 15 000 characters)
    "chunking_merge_peers": "false",  # keep small fragments apart: precise citations
}
# docling reports these document statuses; anything else means no usable chunks.
_USABLE_STATUSES = {"success", "partial_success"}


class _Task(BaseModel):
    task_id: str
    task_status: str
    error_message: str | None = None


class _Error(BaseModel):
    error_message: str


class _Content(BaseModel):
    json_content: dict[str, Any] | None = None


class _DocumentResult(BaseModel):
    status: str
    errors: list[_Error] = []
    content: _Content | None = None


class _Chunk(BaseModel):
    chunk_index: int
    text: str
    headings: list[str] | None = None
    page_numbers: list[int] | None = None
    doc_items: list[str] | None = None


class _ChunkResult(BaseModel):
    chunks: list[_Chunk]
    documents: list[_DocumentResult]


class DoclingServeConverter:
    def __init__(
        self,
        base_url: str,
        *,
        poll_interval: float = 1.0,
        transport: httpx.BaseTransport | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._client = httpx.Client(base_url=base_url, timeout=60, transport=transport)
        self._poll_interval = poll_interval
        self._sleep = sleep

    def convert(self, file_name: DocumentFileName, content: bytes) -> Conversion:
        try:
            task = self._submit(file_name, content)
            self._wait(task)
            result = self._result(task)
        except httpx.TransportError as error:
            raise ConverterUnavailableError from error
        return Conversion(self._fragments(result), self._docling_json(result))

    def _submit(self, file_name: DocumentFileName, content: bytes) -> _Task:
        response = self._client.post(
            SUBMIT_PATH, files={"files": (file_name.value, content)}, data=IMPORT_OPTIONS
        )
        self._raise_for_status(response)
        return _Task.model_validate_json(response.content)

    def _wait(self, task: _Task) -> None:
        while True:
            response = self._client.get(f"/v1/status/poll/{task.task_id}")
            if response.status_code == httpx.codes.NOT_FOUND:
                raise ConverterUnavailableError  # ingest restarted and lost the task
            self._raise_for_status(response)
            status = _Task.model_validate_json(response.content)
            if status.task_status == "success":
                return
            if status.task_status == "failure":
                raise ConversionFailedError(status.error_message or "Conversion failed")
            self._sleep(self._poll_interval)

    def _result(self, task: _Task) -> _ChunkResult:
        response = self._client.get(f"/v1/result/{task.task_id}")
        self._raise_for_status(response)
        return _ChunkResult.model_validate_json(response.content)

    @staticmethod
    def _raise_for_status(response: httpx.Response) -> None:
        if response.is_server_error:
            raise ConverterUnavailableError
        if response.is_client_error:
            raise ConversionFailedError(f"ingest answered {response.status_code}")

    @staticmethod
    def _docling_json(result: _ChunkResult) -> str:
        """The converted document of the single file sent."""
        contents = [d.content.json_content for d in result.documents if d.content]
        if len(contents) != 1 or contents[0] is None:
            raise ConversionFailedError("ingest returned no converted document")
        return json.dumps(contents[0], ensure_ascii=False)

    @staticmethod
    def _fragments(result: _ChunkResult) -> list[Fragment]:
        for document in result.documents:
            if document.status not in _USABLE_STATUSES:
                messages = [error.error_message for error in document.errors]
                raise ConversionFailedError("; ".join(messages) or f"Conversion {document.status}")
        return [
            Fragment(
                position=chunk.chunk_index,
                text=chunk.text,
                headings=tuple(chunk.headings or ()),
                pages=tuple(chunk.page_numbers or ()),
                item_refs=tuple(chunk.doc_items or ()),
            )
            for chunk in result.chunks
        ]
