"""docling-serve client against responses recorded from docling-serve v1.42.0.

result_pdf.json (tender.pdf) and result_big_table.json (big_table.html, a 40-row
table) were recorded with the import options (IMPORT_OPTIONS).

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


Poll = str | dict[str, object]  # a recorded response file, or a body built by a test


def docling(result: str, polls: tuple[Poll, ...] = ("poll_success.json",)) -> Handler:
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
            answer = remaining.pop(0)
            return recorded(answer) if isinstance(answer, str) else httpx.Response(200, json=answer)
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


def test_the_import_uses_the_hybrid_chunker_with_the_import_options() -> None:
    converter(docling("result_pdf.json")).convert(NAME, b"%PDF")
    [request] = submitted
    assert request.url.path == "/v1/chunk/hybrid/file/async"
    expected = {
        "include_converted_doc": "true",
        "chunking_use_markdown_tables": "false",
        "convert_do_pdf_heading_hierarchy": "true",
        "chunking_max_tokens": "2000",
        "chunking_merge_peers": "false",
    }
    assert expected == IMPORT_OPTIONS
    for name, value in expected.items():
        assert f'name="{name}"\r\n\r\n{value}\r\n'.encode() in request.content


def test_a_large_table_is_split_into_bounded_fragments() -> None:
    """big_table.html: a 40-row table, recorded with the import options."""
    fragments = converter(docling("result_big_table.json")).convert(NAME, b"<html>").fragments

    table_parts = [f for f in fragments if f.item_refs == ("#/tables/0",)]
    assert len(table_parts) > 1  # the table is split
    assert [f.position for f in fragments] == list(range(len(fragments)))
    assert max(len(f.text) for f in fragments) < 20_000
    for part in table_parts:
        assert part.text.split("\n")[0] == "Instructions to Bidders"  # heading path first
        assert part.headings == ("Instructions to Bidders",)
    text = "\n".join(part.text for part in table_parts)
    for row in range(1, 41):  # every row once, its cell written with its headers
        assert text.count(f"Article {row}, Requirement = ") == 1


def test_the_converted_document_is_returned_as_docling_gave_it() -> None:
    conversion = converter(docling("result_pdf.json")).convert(NAME, b"%PDF")
    recorded_result = json.loads((RESPONSES / "result_pdf.json").read_text())
    expected = recorded_result["documents"][0]["content"]["json_content"]
    assert json.loads(conversion.docling_json) == expected
    assert expected["schema_name"] == "DoclingDocument"


def test_a_table_fragment_writes_each_cell_with_its_headers() -> None:
    fragments = converter(docling("result_pdf.json")).convert(NAME, b"%PDF").fragments
    assert fragments[4].text == "3. Duration\nLot, 1 = Amount. 1, 1 = 10 000. 2, 1 = 25 000"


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


class Steps:
    """Records what the converter reports, as a ConversionProgress."""

    def __init__(self) -> None:
        self.seen: list[str] = []

    def waiting(self, queue_position: int | None) -> None:
        self.seen.append(f"waiting {queue_position}")

    def converting(self) -> None:
        self.seen.append("converting")


def poll(status: str, position: int | None = None) -> dict[str, object]:
    """A poll response built from the recorded one."""
    body: dict[str, object] = json.loads((RESPONSES / "poll_started.json").read_text())
    return body | {"task_status": status, "task_position": position}


def test_the_converter_reports_the_wait_then_the_conversion() -> None:
    steps = Steps()
    polls = (
        "submit.json",  # recorded: pending at position 1
        poll("pending", None),
        "poll_started.json",
        "poll_started.json",
        "poll_success.json",
    )
    converter(docling("result_pdf.json", polls)).convert(NAME, b"%PDF", steps)
    assert steps.seen == ["waiting 1", "waiting None", "converting"]


def test_a_task_done_at_the_first_poll_is_reported_converting() -> None:
    steps = Steps()
    converter(docling("result_pdf.json")).convert(NAME, b"%PDF", steps)
    assert steps.seen == ["converting"]


def test_every_submission_gives_ingest_the_limit_plus_a_minute() -> None:
    converter(docling("result_pdf.json")).convert(NAME, b"%PDF")
    [request] = submitted
    assert b'name="convert_document_timeout"\r\n\r\n1860\r\n' in request.content  # 30 min

    limited = DoclingServeConverter(
        "http://ingest:5001",
        timeout_minutes=5,
        transport=httpx.MockTransport(docling("result_pdf.json")),
        sleep=lambda _: None,
    )
    limited.convert(NAME, b"%PDF")
    [request] = submitted
    assert b'name="convert_document_timeout"\r\n\r\n360\r\n' in request.content


@pytest.mark.parametrize("stuck", ["submit.json", "poll_started.json"])
def test_an_import_past_the_limit_fails_without_reading_the_result(stuck: str) -> None:
    now = [0.0]
    requests: list[str] = []
    handler = docling("result_pdf.json", polls=(stuck,) * 1000)

    def handle(request: httpx.Request) -> httpx.Response:
        requests.append(request.url.path)
        return handler(request)

    def sleep(seconds: float) -> None:
        now[0] += seconds

    timed = DoclingServeConverter(
        "http://ingest:5001",
        poll_interval=1.0,
        timeout_minutes=2,
        transport=httpx.MockTransport(handle),
        sleep=sleep,
        clock=lambda: now[0],
    )
    with pytest.raises(ConversionFailedError) as error:
        timed.convert(NAME, b"%PDF")
    assert error.value.message == "Import timed out after 2 min"
    assert now[0] == 120  # gave up at the limit, no real waiting
    assert not any(path.startswith("/v1/result/") for path in requests)
