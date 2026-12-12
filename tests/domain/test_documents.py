import pytest

from factweave.domain.documents import (
    DocumentAlreadyExistsError,
    DocumentFileName,
    FileTooLargeError,
    InvalidDocumentNameError,
)


@pytest.mark.parametrize("value", ["sample.pdf", "CCTP lot 1.docx", "été.xlsx", "a"])
def test_valid_file_names(value: str) -> None:
    assert str(DocumentFileName(value)) == value


@pytest.mark.parametrize("value", ["", ".", "..", "a/b.pdf", "a\\b.pdf", "x\x00.pdf", "a" * 256])
def test_invalid_file_names(value: str) -> None:
    with pytest.raises(InvalidDocumentNameError):
        DocumentFileName(value)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("sample.pdf", "sample.pdf"),
        ("../../etc/passwd", "passwd"),
        ("C:\\Users\\me\\rc.pdf", "rc.pdf"),
        ("dir/sub/file.docx", "file.docx"),
    ],
)
def test_from_upload_keeps_the_base_name_only(raw: str, expected: str) -> None:
    assert DocumentFileName.from_upload(raw) == DocumentFileName(expected)


@pytest.mark.parametrize("raw", ["", "dir/", "../.."])
def test_from_upload_refuses_names_without_a_base_name(raw: str) -> None:
    with pytest.raises(InvalidDocumentNameError):
        DocumentFileName.from_upload(raw)


def test_error_messages() -> None:
    assert (
        str(DocumentAlreadyExistsError(DocumentFileName("a.pdf")))
        == "Document a.pdf already exists"
    )
    assert str(FileTooLargeError(100)) == "File larger than 100 MB"
