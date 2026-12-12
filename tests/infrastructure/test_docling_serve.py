"""docling-serve client against responses recorded from docling-serve v1.42.0.

result_pdf.json was recorded with the import options (IMPORT_OPTIONS) on tender.pdf.

The file hash docling quotes in result_broken_pdf.json is replaced by zeros: gitleaks
takes it for an API key.
"""

import json
from collections.abc import Callable
from pathlib import Path

import httpx
import pytest

from factweave.domain.documents import (
    ConversionFailedError,
    ConverterUnavailableError,
    DocumentFileName,
)
from factweave.infrastructure.docling_serve import (
    IMPORT_OPTIONS,
    SUBMIT_PATH,
    DoclingServeConverter,
)

RESPONSES = Path(__file__).parent / "docling_responses"
TASK_ID = json.loads((RESPONSES / "submit.json").read_text())["task_id"]
NAME = DocumentFileName("tender.pdf")

Handler = Callable[[httpx.Request], httpx.Response]
submitted: list[httpx.Request] = []


def recorded(name: str, status: int = 200) -> httpx.Response:
    return httpx.Response(status, content=(RESPONSES / name).read_bytes())


def docling(result: str, polls: tuple[str, ...] = ("poll_success.json",)) -> Handler:
    """A docling-serve that accepts the task, answers the polls in order, then the result."""
    remaining = list(polls)
    submitted.clear()

    def handle(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if request.method == "POST" and path == SUBMIT_PATH:
            assert b'filename="tender.pdf"' in request.content
            submitted.append(request)
            return recorded("submit.json")
        if path == f"/v1/status/poll/{TASK_ID}":
            return recorded(remaining.pop(0))
        if path == f"/v1/result/{TASK_ID}":
            return recorded(result)
        return httpx.Response(404)

    return handle


def converter(handler: Handler, sleeps: list[float] | None = None) -> DoclingServeConverter:
    return DoclingServeConverter(
        "http://ingest:5001",
        poll_interval=0.25,
        transport=httpx.MockTransport(handler),
        sleep=(sleeps.append if sleeps is not None else lambda _: None),
    )


def test_pdf_gives_one_fragment_per_chunk_with_headings_and_pages() -> None:
    sleeps: list[float] = []
    handler = docling("result_pdf.json", polls=("poll_started.json", "poll_success.json"))
    fragments = converter(handler, sleeps).convert(NAME, b"%PDF").fragments

    assert sleeps == [0.25]  # waited once between the two polls
    assert [f.position for f in fragments] == [0, 1, 2, 3, 4]
    assert (
        fragments[1].text
        == "Rules of the tender\nOffers must be sent before 12 January 2027 at noon."
    )
    assert fragments[1].headings == ("Rules of the tender",)
    assert fragments[1].pages == (1,)
    assert fragments[3].pages == (2,)
    assert fragments[2].item_refs == ("#/texts/3", "#/texts/4", "#/texts/5")
    assert fragments[4].item_refs == ("#/tables/0",)


def test_the_import_asks_for_the_converted_document_markdown_tables_and_pdf_headings() -> None:
    converter(docling("result_pdf.json")).convert(NAME, b"%PDF")
    [request] = submitted
    for name in IMPORT_OPTIONS:
        assert f'name="{name}"\r\n\r\ntrue'.encode() in request.content
    assert set(IMPORT_OPTIONS) == {
        "include_converted_doc",
        "chunking_use_markdown_tables",
        "convert_do_pdf_heading_hierarchy",
    }


def test_the_converted_document_is_returned_as_docling_gave_it() -> None:
    conversion = converter(docling("result_pdf.json")).convert(NAME, b"%PDF")
    recorded_result = json.loads((RESPONSES / "result_pdf.json").read_text())
    expected = recorded_result["documents"][0]["content"]["json_content"]
    assert json.loads(conversion.docling_json) == expected
    assert expected["schema_name"] == "DoclingDocument"


def test_a_table_fragment_is_markdown_with_its_header_row() -> None:
    fragments = converter(docling("result_pdf.json")).convert(NAME, b"%PDF").fragments
    assert fragments[4].text == (
        "3. Duration\n"
        "|   Lot | Amount   |\n"
        "|-------|----------|\n"
        "|     1 | 10 000   |\n"
        "|     2 | 25 000   |"
    )


def test_a_result_without_converted_document_fails() -> None:
    body = json.loads((RESPONSES / "result_pdf.json").read_text())
    body["documents"][0]["content"]["json_content"] = None

    def handle(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            return recorded("submit.json")
        if "/poll/" in request.url.path:
            return recorded("poll_success.json")
        return httpx.Response(200, json=body)

    with pytest.raises(ConversionFailedError, match="no converted document"):
        converter(handle).convert(NAME, b"%PDF")


def test_broken_file_fails_with_docling_message() -> None:
    with pytest.raises(ConversionFailedError) as error:
        converter(docling("result_broken_pdf.json")).convert(NAME, b"nope")
    assert "docling-parse could not load document" in error.value.message


def test_unsupported_format_fails_with_docling_message() -> None:
    with pytest.raises(ConversionFailedError) as error:
        converter(docling("result_unsupported.json")).convert(NAME, b"x")
    assert error.value.message == "File format not allowed: notes.xyz"


def test_failed_task_fails_with_its_message() -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            return recorded("submit.json")
        body = json.loads((RESPONSES / "poll_started.json").read_text())
        body |= {"task_status": "failure", "error_message": "worker crashed"}
        return httpx.Response(200, json=body)

    with pytest.raises(ConversionFailedError, match="worker crashed"):
        converter(handle).convert(NAME, b"%PDF")


def test_unreachable_ingest_is_unavailable() -> None:
    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)

    with pytest.raises(ConverterUnavailableError):
        converter(refuse).convert(NAME, b"%PDF")


def test_server_error_is_unavailable() -> None:
    with pytest.raises(ConverterUnavailableError):
        converter(lambda _: httpx.Response(503)).convert(NAME, b"%PDF")


def test_lost_task_is_unavailable() -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            return recorded("submit.json")
        return httpx.Response(404, json={"detail": "Task not found."})

    with pytest.raises(ConverterUnavailableError):
        converter(handle).convert(NAME, b"%PDF")
