"""docling-serve client against responses recorded from docling-serve v1.42.0.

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
from factweave.infrastructure.docling_serve import SUBMIT_PATH, DoclingServeConverter

RESPONSES = Path(__file__).parent / "docling_responses"
TASK_ID = json.loads((RESPONSES / "submit.json").read_text())["task_id"]
NAME = DocumentFileName("tender.pdf")

Handler = Callable[[httpx.Request], httpx.Response]


def recorded(name: str, status: int = 200) -> httpx.Response:
    return httpx.Response(status, content=(RESPONSES / name).read_bytes())


def docling(result: str, polls: tuple[str, ...] = ("poll_success.json",)) -> Handler:
    """A docling-serve that accepts the task, answers the polls in order, then the result."""
    remaining = list(polls)

    def handle(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if request.method == "POST" and path == SUBMIT_PATH:
            assert b'filename="tender.pdf"' in request.content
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
    fragments = converter(handler, sleeps).convert(NAME, b"%PDF")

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
