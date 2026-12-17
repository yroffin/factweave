"""HTTP API of code-ingest (spec: docs/specs/documents.md, code-ingest service)."""

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from code_ingest.app import app
from test_archive import make_zip

OPTIONS = {
    "include": [{"pattern": "**/*.py", "language": "python"}],
    "exclude": [],
    "max_files": 100,
    "max_mb": 10,
}


@pytest.fixture
def client() -> TestClient:
    return TestClient(app)


def _post(client: TestClient, data: bytes, options: object = OPTIONS) -> tuple[int, object]:
    response = client.post(
        "/v1/cut",
        files={"archive": ("app.zip", data, "application/zip")},
        data={"options": json.dumps(options)},
    )
    return response.status_code, response.json()


def test_health_and_languages(client: TestClient) -> None:
    assert client.get("/health").json() == {"status": "ok"}
    assert client.get("/v1/languages").json() == ["python", "sql", "text", "toml"]


def test_cut_answers_fragments_and_counts(client: TestClient) -> None:
    status, body = _post(client, make_zip({"a.py": b"X = 1\n", "b.md": b""}))

    assert status == 200
    assert body == {
        "fragments": [
            {
                "language": "python",
                "path": "a.py",
                "line_start": 1,
                "line_end": 1,
                "headings": ["a.py"],
                "text": "# file: a.py, lines 1-1\n# module\nX = 1",
            }
        ],
        "file_count": 1,
        "error_count": 0,
        "skipped_count": 1,
    }


def test_refused_archive_answers_422_with_its_message(client: TestClient) -> None:
    status, body = _post(client, make_zip({"../a.py": b""}))

    assert (status, body) == (422, {"error": "Unsafe path in archive: ../a.py"})


def test_invalid_options_answer_422(client: TestClient) -> None:
    status, body = _post(client, make_zip({"a.py": b""}), {"include": []})

    assert status == 422
    assert isinstance(body, dict)
    assert str(body["error"]).startswith("Invalid options: ")


def test_cut_writes_no_file_and_keeps_nothing(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    first = _post(client, make_zip({"a.py": b"A = 1\n"}))
    second = _post(client, make_zip({"b.py": b"B = 1\n"}))

    assert list(tmp_path.iterdir()) == []
    assert [f["path"] for f in first[1]["fragments"]] == ["a.py"]  # type: ignore[index]
    assert [f["path"] for f in second[1]["fragments"]] == ["b.py"]  # type: ignore[index]
