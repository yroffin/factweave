"""Reading archives and selecting files (spec: docs/specs/documents.md, Code archives)."""

import io
import zipfile

import pytest

from code_ingest.archive import CutError, read_archive
from code_ingest.cutting import CutOptions, cut_archive
from code_ingest.patterns import IncludeRule, Selector

PYTHON_ONLY = [IncludeRule("**/*.py", "python")]
DEFAULT_EXCLUDE = ["**/.*/**", "**/__pycache__/**", "**/venv/**"]


def make_zip(entries: dict[str, bytes], *, deflate: bool = True) -> bytes:
    buffer = io.BytesIO()
    method = zipfile.ZIP_DEFLATED if deflate else zipfile.ZIP_STORED
    with zipfile.ZipFile(buffer, "w", method) as archive:
        for name, content in entries.items():
            archive.writestr(name, content)
    return buffer.getvalue()


def options(
    include: list[IncludeRule] = PYTHON_ONLY,
    exclude: list[str] | None = None,
    max_files: int = 1000,
    max_mb: int = 10,
) -> CutOptions:
    return CutOptions(include, DEFAULT_EXCLUDE if exclude is None else exclude, max_files, max_mb)


def _refusal(data: bytes, cut_options: CutOptions) -> str:
    with pytest.raises(CutError) as error:
        cut_archive(data, cut_options)
    return error.value.message


def test_double_star_matches_any_folder_depth() -> None:
    selector = Selector(PYTHON_ONLY, [])

    assert selector.language("a.py") == "python"
    assert selector.language("x/y/a.py") == "python"
    assert selector.language("a.txt") is None


def test_exclude_wins_and_first_include_gives_the_language() -> None:
    selector = Selector(
        [IncludeRule("tests/*.py", "text"), IncludeRule("**/*.py", "python")],
        ["**/.*/**", "**/venv/**"],
    )

    assert selector.language("tests/a.py") == "text"
    assert selector.language("app/a.py") == "python"
    assert selector.language(".git/hooks/a.py") is None
    assert selector.language("venv/lib/a.py") is None
    assert selector.language("app/.hidden.py") == "python"  # a folder rule, not a file one


def test_question_mark_and_star_stay_inside_one_segment() -> None:
    selector = Selector(
        [IncludeRule("requirements*.txt", "text"), IncludeRule("v?.sql", "sql")], []
    )

    assert selector.language("requirements-dev.txt") == "text"
    assert selector.language("deps/requirements.txt") is None
    assert selector.language("v1.sql") == "sql"
    assert selector.language("v10.sql") is None


def test_common_top_folder_is_dropped_before_matching() -> None:
    data = make_zip({"myapp-main/": b"", "myapp-main/app/a.py": b"", "myapp-main/b.py": b""})

    files = read_archive(data, Selector([IncludeRule("app/*.py", "python")], []), 100, 10)

    assert [f.path for f in files.files] == ["app/a.py"]
    assert files.skipped_count == 1  # b.py; the top folder itself is not counted


def test_skipped_entries_are_counted_and_files_come_in_path_order() -> None:
    data = make_zip(
        {
            "z.py": b"Z = 1\n",
            "a/": b"",
            "a/b.py": b"B = 1\n",
            "README.md": b"# readme\n",
            ".git/config": b"",
            "__pycache__/x.py": b"",
        }
    )

    files = read_archive(data, Selector(PYTHON_ONLY, DEFAULT_EXCLUDE), 100, 10)

    assert [f.path for f in files.files] == ["a/b.py", "z.py"]
    assert files.skipped_count == 4


def test_symbolic_links_are_skipped() -> None:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        link = zipfile.ZipInfo("link.py")
        link.external_attr = (0o120777 << 16) | 0
        archive.writestr(link, "target.py")
        archive.writestr("target.py", "T = 1\n")

    files = read_archive(buffer.getvalue(), Selector(PYTHON_ONLY, []), 100, 10)

    assert [f.path for f in files.files] == ["target.py"]
    assert files.skipped_count == 1


@pytest.mark.parametrize("name", ["../x.py", "/etc/x.py", "C:/x.py", "a/../../x.py"])
def test_unsafe_paths_refuse_the_archive(name: str) -> None:
    data = make_zip({"ok.py": b"", name: b"X = 1\n"})

    assert _refusal(data, options()) == f"Unsafe path in archive: {name}"


def test_backslash_path_refuses_the_archive() -> None:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        info = zipfile.ZipInfo("a.py")
        archive.writestr(info, "")
    data = buffer.getvalue().replace(b"a.py", b"\\.py")

    assert _refusal(data, options()) == "Unsafe path in archive: \\.py"


def test_too_many_entries_refuse_the_archive() -> None:
    data = make_zip({f"f{index}.py": b"" for index in range(4)})

    assert _refusal(data, options(max_files=3)) == "Archive holds more than 3 files"


def test_uncompressed_size_is_counted_while_reading() -> None:
    data = make_zip({"a.py": b"#" + bytes(range(256)) * 4500}, deflate=False)  # about 1.1 MB

    assert _refusal(data, options(max_mb=1)) == "Archive larger than 1 MB once uncompressed"


def test_suspicious_compression_ratio_refuses_the_archive() -> None:
    data = make_zip({"bomb.py": b"#" * 2_000_000})

    assert _refusal(data, options()) == "Suspicious compression ratio: bomb.py"


def test_damaged_archive_cannot_be_read() -> None:
    assert _refusal(b"not a zip", options()).startswith("Cannot read archive: ")


def test_corrupted_entry_cannot_be_read() -> None:
    data = bytearray(make_zip({"a.py": b"VALUE = 1\n" * 200}))
    start = data.index(b"a.py") + len(b"a.py")
    data[start + 5 : start + 15] = b"\x00" * 10

    assert _refusal(bytes(data), options()).startswith("Cannot read archive: ")


def test_encrypted_entry_cannot_be_read() -> None:
    data = bytearray(make_zip({"a.py": b"X = 1\n"}))
    for header in (b"PK\x03\x04", b"PK\x01\x02"):
        offset = data.index(header)
        flag_at = offset + (6 if header == b"PK\x03\x04" else 8)
        data[flag_at] |= 0x1

    assert _refusal(bytes(data), options()) == "Cannot read archive: a.py is encrypted"


def test_archive_without_selected_file_is_refused() -> None:
    data = make_zip({"README.md": b"# readme\n"})

    assert _refusal(data, options()) == "No file in archive matches the profile code sources"


def test_unknown_language_is_refused() -> None:
    data = make_zip({"a.py": b""})

    message = _refusal(data, options([IncludeRule("**/*.py", "cobol")]))

    assert message == "Unknown language: cobol; known: python, sql, text, toml"


def test_archive_is_cut_with_its_counts() -> None:
    data = make_zip(
        {
            "app/a.py": b"def f():\n    pass\n",
            "app/b.py": b"def broken(:\n    pass\n",
            "db/schema.sql": b"CREATE TABLE t (id int);\n",
            "notes.md": b"# notes\n",
        }
    )
    include = [IncludeRule("**/*.py", "python"), IncludeRule("**/*.sql", "sql")]

    result = cut_archive(data, options(include))

    assert [(f.path, f.headings[-1]) for f in result.fragments] == [
        ("app/a.py", "f"),
        ("app/b.py", "broken"),
        ("db/schema.sql", "CREATE TABLE t"),
    ]
    assert (result.file_count, result.error_count, result.skipped_count) == (3, 1, 1)
