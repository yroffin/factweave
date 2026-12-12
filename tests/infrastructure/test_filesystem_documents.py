from pathlib import Path

import pytest

from factweave.domain.documents import DocumentAlreadyExistsError, DocumentFileName
from factweave.domain.projects import ProjectName
from factweave.infrastructure.filesystem_documents import FileSystemDocumentFiles

DEMO = ProjectName("demo")
NAME = DocumentFileName("sample.pdf")


def test_save_read_exists(tmp_path: Path) -> None:
    files = FileSystemDocumentFiles(tmp_path)
    assert not files.exists(DEMO, NAME)
    files.save(DEMO, NAME, b"%PDF")
    assert (tmp_path / "demo" / "files" / "sample.pdf").read_bytes() == b"%PDF"
    assert files.exists(DEMO, NAME)
    assert files.read(DEMO, NAME) == b"%PDF"


def test_save_never_overwrites(tmp_path: Path) -> None:
    files = FileSystemDocumentFiles(tmp_path)
    files.save(DEMO, NAME, b"first")
    with pytest.raises(DocumentAlreadyExistsError):
        files.save(DEMO, NAME, b"second")
    assert files.read(DEMO, NAME) == b"first"
