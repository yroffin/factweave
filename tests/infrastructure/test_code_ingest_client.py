"""The code-ingest client (spec: docs/specs/documents.md, Import of a code archive)."""

import json

import httpx
import pytest

from factweave.domain.documents import (
    ArchiveCounts,
    CodeLocation,
    CodeSources,
    ConversionFailedError,
    ConverterUnavailableError,
    DocumentFileName,
    SourceRule,
)
from factweave.infrastructure.code_ingest_client import CodeIngestCutter

SOURCES = CodeSources((SourceRule("**/*.py", "python"),), ("**/venv/**",))
APP = DocumentFileName("app.zip")
ANSWER = {
    "fragments": [
        {
            "language": "python",
            "path": "app/a.py",
            "line_start": 1,
            "line_end": 2,
            "headings": ["app/a.py", "f"],
            "text": "# file: app/a.py, lines 1-2\ndef f():\n    pass",
        },
        {
            "language": "sql",
            "path": "db/s.sql",
            "line_start": 4,
            "line_end": 4,
            "headings": ["db/s.sql"],
            "text": "# file: db/s.sql, lines 4-4\nSELECT 1;",
        },
    ],
    "file_count": 2,
    "error_count": 1,
    "skipped_count": 7,
}


def cutter(handler: object) -> CodeIngestCutter:
    return CodeIngestCutter(
        "http://code-ingest",
        max_files=300,
        max_mb=20,
        transport=httpx.MockTransport(handler),  # type: ignore[arg-type]
    )


def test_the_archive_is_sent_with_the_sources_and_the_limits() -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json=ANSWER)

    cutter(handler).cut(APP, b"PK-bytes", SOURCES)

    [request] = requests
    assert request.url.path == "/v1/cut"
    body = request.content.decode(errors="replace")
    assert 'filename="app.zip"' in body
    assert "PK-bytes" in body
    options = json.dumps(
        {
            "include": [{"pattern": "**/*.py", "language": "python"}],
            "exclude": ["**/venv/**"],
            "max_files": 300,
            "max_mb": 20,
        }
    )
    assert options in body


def test_fragments_come_in_order_with_their_location_and_the_counts() -> None:
    cut = cutter(lambda request: httpx.Response(200, json=ANSWER)).cut(APP, b"PK", SOURCES)

    assert [f.position for f in cut.fragments] == [0, 1]
    first = cut.fragments[0]
    assert first.code == CodeLocation("python", "app/a.py", 1, 2)
    assert first.headings == ("app/a.py", "f")
    assert (first.pages, first.item_refs) == ((), ())
    assert cut.counts == ArchiveCounts(2, 1, 7)


def test_cutting_is_reported_to_the_progress() -> None:
    calls: list[str] = []

    class Progress:
        def waiting(self, queue_position: int | None) -> None:
            calls.append("waiting")

        def converting(self) -> None:
            calls.append("converting")

    cutter(lambda request: httpx.Response(200, json=ANSWER)).cut(APP, b"PK", SOURCES, Progress())
    assert calls == ["converting"]


def test_a_refused_archive_fails_with_the_message_of_code_ingest() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(422, json={"error": "Unsafe path in archive: ../a.py"})

    with pytest.raises(ConversionFailedError, match=r"^Unsafe path in archive: \.\./a\.py$"):
        cutter(handler).cut(APP, b"PK", SOURCES)


def test_another_client_error_names_its_status() -> None:
    with pytest.raises(ConversionFailedError, match=r"^code-ingest answered 413$"):
        cutter(lambda request: httpx.Response(413)).cut(APP, b"PK", SOURCES)


@pytest.mark.parametrize("status", [500, 503])
def test_a_server_error_means_unavailable(status: int) -> None:
    with pytest.raises(ConverterUnavailableError):
        cutter(lambda request: httpx.Response(status)).cut(APP, b"PK", SOURCES)


def test_an_unreachable_service_means_unavailable() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    with pytest.raises(ConverterUnavailableError):
        cutter(handler).cut(APP, b"PK", SOURCES)


def test_the_time_limit_fails_the_import() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow", request=request)

    with pytest.raises(ConversionFailedError, match=r"^Import timed out after 30 min$"):
        cutter(handler).cut(APP, b"PK", SOURCES)
