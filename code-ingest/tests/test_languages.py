"""Cutting files into fragments (spec: docs/specs/documents.md, Code archives)."""

import itertools

from code_ingest.fragments import MAX_SOURCE_CHARS, CodeFragment
from code_ingest.languages import LANGUAGES

PYTHON = b'''"""Users."""
import os

LIMIT = 10


@router.post("/users")
async def create(payload):
    def helper():
        hidden_call()

    user = save(payload)
    send_mail(user.email)
    save(user)
    return UserOut.model_validate(user)


class UserService(Base):
    """Service."""

    __tablename__ = "users"

    def get(self, user_id):
        return self.repo.find(user_id)

    @staticmethod
    def count():
        return 0
'''


def _cut(language: str, path: str, content: bytes) -> list[CodeFragment]:
    return LANGUAGES[language].cut_file(path, content).fragments


_HEADER_STARTS = (
    "# file:",
    "# module",
    "# class:",
    "# function:",
    "# decorators:",
    "# calls:",
    "# part ",
    "# syntax errors:",
    "# statement:",
    "# table:",
    "# keys",
)


def _body(fragment: CodeFragment) -> list[str]:
    """The source lines, after the header."""
    lines = fragment.text.split("\n")
    while lines and lines[0].startswith(_HEADER_STARTS):
        lines.pop(0)
    return lines


def test_python_file_gives_module_function_class_and_methods_in_order() -> None:
    fragments = _cut("python", "app/users.py", PYTHON)

    assert [f.headings for f in fragments] == [
        ("app/users.py",),
        ("app/users.py", "create"),
        ("app/users.py", "UserService"),
        ("app/users.py", "UserService", "get"),
        ("app/users.py", "UserService", "count"),
    ]
    assert [(f.line_start, f.line_end) for f in fragments] == [
        (1, 4),
        (7, 15),
        (18, 21),
        (23, 24),
        (26, 28),
    ]
    assert {f.language for f in fragments} == {"python"}
    assert {f.path for f in fragments} == {"app/users.py"}
    assert fragments[0].text.split("\n")[:2] == ["# file: app/users.py, lines 1-4", "# module"]


def test_function_fragment_holds_decorators_and_calls_without_nested_ones() -> None:
    create = _cut("python", "app/users.py", PYTHON)[1]

    header = create.text.split("\n")[:4]
    assert header == [
        "# file: app/users.py, lines 7-15",
        "# function: create, async",
        '# decorators: @router.post("/users")',
        "# calls: save, send_mail, UserOut.model_validate",
    ]
    assert _body(create)[0] == '@router.post("/users")'
    assert "    def helper():" in _body(create)  # a nested function stays inside


def test_class_header_replaces_methods_and_methods_name_their_class() -> None:
    fragments = _cut("python", "app/users.py", PYTHON)
    header, count = fragments[2], fragments[4]

    assert "# ... 2 lines: see get" not in header.text  # methods after the last field
    assert header.text.split("\n")[1] == "# class: UserService"
    assert '    __tablename__ = "users"' in header.text
    assert count.text.split("\n")[1:3] == [
        "# function: count (method of UserService)",
        "# decorators: @staticmethod",
    ]


def test_methods_between_fields_are_replaced_by_one_line() -> None:
    source = b"class A:\n    x = 1\n\n    def m(self):\n        pass\n\n    y = 2\n"

    header = _cut("python", "a.py", source)[0]

    assert _body(header) == ["class A:", "    x = 1", "", "# ... 2 lines: see m", "", "    y = 2"]


def test_nested_class_gets_headings_under_the_outer_class() -> None:
    source = b"class Outer:\n    class Inner:\n        def m(self):\n            pass\n"

    fragments = _cut("python", "a.py", source)

    assert [f.headings for f in fragments] == [
        ("a.py", "Outer"),
        ("a.py", "Outer", "Inner"),
        ("a.py", "Outer", "Inner", "m"),
    ]
    assert fragments[1].text.split("\n")[1] == "# class: Inner (in Outer)"


def test_file_with_only_definitions_has_no_module_fragment_and_empty_file_has_one() -> None:
    assert [f.headings for f in _cut("python", "a.py", b"def f():\n    pass\n")] == [("a.py", "f")]
    [empty] = _cut("python", "e.py", b"")
    assert (empty.headings, empty.line_start, empty.line_end) == (("e.py",), 1, 1)


def test_long_function_is_split_between_lines_into_parts() -> None:
    body = "".join(f"    value_{index} = compute({index})  # {'x' * 60}\n" for index in range(400))
    source = f"def big():\n{body}".encode()

    fragments = _cut("python", "big.py", source)

    assert len(fragments) > 1
    assert all(f.headings == ("big.py", "big") for f in fragments)
    assert fragments[0].line_start == 1
    assert fragments[-1].line_end == 401
    for previous, following in itertools.pairwise(fragments):
        assert following.line_start == previous.line_end + 1
    for index, fragment in enumerate(fragments, start=1):
        assert f"# part {index} of {len(fragments)}" in fragment.text
        assert sum(len(line) + 1 for line in _body(fragment)) <= MAX_SOURCE_CHARS


def test_syntax_error_is_marked_and_the_rest_of_the_file_is_cut() -> None:
    source = b"def ok():\n    return 1\n\n\ndef broken(:\n    pass\n"

    cut = LANGUAGES["python"].cut_file("b.py", source)

    assert cut.has_error
    assert [f.headings for f in cut.fragments] == [("b.py", "ok"), ("b.py", "broken")]
    assert "# syntax errors" not in cut.fragments[0].text
    assert "# syntax errors: lines 5" in cut.fragments[1].text


def test_latin1_file_with_coding_cookie_is_decoded() -> None:
    source = "# -*- coding: latin-1 -*-\nNAME = 'Gérard'\n".encode("latin-1")

    cut = LANGUAGES["python"].cut_file("l.py", source)

    assert not cut.has_error
    assert "NAME = 'Gérard'" in cut.fragments[0].text


def test_undecodable_bytes_are_replaced_and_counted() -> None:
    cut = LANGUAGES["python"].cut_file("u.py", b"X = '\xff'\n")

    assert cut.has_error
    assert "X = '�'" in cut.fragments[0].text


def test_sql_gives_one_fragment_per_statement_with_its_comments() -> None:
    source = (
        b"-- the users\n"
        b"CREATE TABLE users (id int primary key, name text);\n"
        b"CREATE VIEW active_users AS SELECT * FROM users;\n"
        b"INSERT INTO users VALUES (1, 'a');\n"
    )

    fragments = _cut("sql", "db/schema.sql", source)

    assert [f.headings for f in fragments] == [
        ("db/schema.sql", "CREATE TABLE users"),
        ("db/schema.sql", "CREATE VIEW active_users"),
        ("db/schema.sql",),
    ]
    assert _body(fragments[0])[0] == "-- the users"
    assert (fragments[0].line_start, fragments[0].line_end) == (1, 2)
    assert fragments[0].text.split("\n")[1] == "# statement: CREATE TABLE users"
    assert fragments[2].text.split("\n")[1] == "# statement: INSERT users"


def test_toml_gives_one_fragment_per_table_and_one_for_leading_keys() -> None:
    source = b'title = "x"\n[project]\nname = "app"\n\n[tool.ruff]\nline-length = 100\n'

    fragments = _cut("toml", "pyproject.toml", source)

    assert [f.headings for f in fragments] == [
        ("pyproject.toml",),
        ("pyproject.toml", "project"),
        ("pyproject.toml", "tool.ruff"),
    ]
    assert [(f.line_start, f.line_end) for f in fragments] == [(1, 1), (2, 3), (5, 6)]


def test_text_is_cut_in_blocks_of_200_lines() -> None:
    source = "".join(f"package-{index}==1.0\n" for index in range(450)).encode()

    fragments = _cut("text", "requirements.txt", source)

    assert [(f.line_start, f.line_end) for f in fragments] == [(1, 200), (201, 400), (401, 450)]
    assert all(f.headings == ("requirements.txt",) for f in fragments)
