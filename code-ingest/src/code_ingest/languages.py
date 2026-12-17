"""The languages code-ingest cuts, each with its grammar and its cutting rules (spec:
docs/specs/documents.md, Code archives; ADR 0013).

Four cutters, chosen by a language's rules: definitions (functions, classes, methods:
Python now, Java and JavaScript later with their own node names), statements (SQL),
sections (TOML tables) and blocks of lines (plain text).
"""

import re
from collections.abc import Callable
from dataclasses import dataclass

import tree_sitter_python
import tree_sitter_sql
import tree_sitter_toml
from tree_sitter import Language, Node, Parser

from code_ingest.fragments import (
    CodeFragment,
    Line,
    Piece,
    SourceText,
    decode_python,
    decode_utf8,
    error_rows,
    fragments_of,
    last_row,
    text_lines,
    whole_lines,
)

TEXT_BLOCK_LINES = 200
_SPACES = re.compile(r"\s+")


@dataclass(frozen=True)
class FileCut:
    fragments: list[CodeFragment]
    has_error: bool
    """A syntax error, or bytes that could not be decoded."""


def _text(node: Node) -> str:
    return (node.text or b"").decode(errors="replace")


def _one_line(node: Node) -> str:
    return _SPACES.sub(" ", _text(node)).strip()


def _with_placeholders(
    source: SourceText, first: int, last: int, replaced: list[tuple[int, int, str]]
) -> list[Line]:
    """Rows first..last, each range of `replaced` (first row, last row, name) shown as
    one line `# ... <n> lines: see <name>`."""
    starts = {start: (end, name) for start, end, name in replaced}
    lines: list[Line] = []
    row = first
    while row <= last:
        if row in starts:
            end, name = starts[row]
            lines.append(Line(None, f"# ... {end - row + 1} lines: see {name}"))
            row = end + 1
        else:
            lines.append(Line(row + 1, source.lines[row]))
            row += 1
    return lines


# ------------------------------------------------------------------ definitions


@dataclass(frozen=True)
class DefinitionRules:
    """Node names of a language with functions, classes and methods."""

    function_types: frozenset[str]
    class_types: frozenset[str]
    decorated_type: str | None
    """A node wrapping a definition with its decorators; its field `definition`."""
    decorator_type: str
    call_type: str
    call_function_field: str
    callee_types: frozenset[str]
    """Callee nodes written as a name (`save`, `self.repo.save`)."""
    async_token: str | None


@dataclass(frozen=True)
class _Definition:
    outer: Node
    """The definition with its decorators."""
    inner: Node
    is_class: bool
    name: str


class _DefinitionCutter:
    def __init__(self, rules: DefinitionRules, source: SourceText, path: str) -> None:
        self._rules = rules
        self._source = source
        self._path = path
        self.pieces: list[Piece] = []

    def _definition(self, node: Node) -> _Definition | None:
        inner = node
        if node.type == self._rules.decorated_type:
            found = node.child_by_field_name("definition")
            if found is None:
                return None
            inner = found
        if inner.type in self._rules.function_types:
            is_class = False
        elif inner.type in self._rules.class_types:
            is_class = True
        else:
            return None
        name_node = inner.child_by_field_name("name")
        name = _text(name_node) if name_node is not None else "?"
        return _Definition(node, inner, is_class, name)

    def _decorators(self, definition: _Definition) -> list[str]:
        decorators = [
            _one_line(child)
            for child in definition.outer.children
            if child.type == self._rules.decorator_type
        ]
        return [f"# decorators: {', '.join(decorators)}"] if decorators else []

    def _calls(self, body: Node | None) -> list[str]:
        """Called names in order of first appearance, outside nested definitions."""
        if body is None:
            return []
        rules = self._rules
        nested = rules.function_types | rules.class_types
        names: dict[str, None] = {}
        stack = [body]
        while stack:
            node = stack.pop()
            if node is not body and node.type in nested:
                continue
            if node.type == rules.call_type:
                callee = node.child_by_field_name(rules.call_function_field)
                if callee is not None and callee.type in rules.callee_types:
                    name = _one_line(callee)
                    if "(" not in name and "[" not in name:
                        names.setdefault(name, None)
            stack.extend(reversed(node.children))
        return [f"# calls: {', '.join(names)}"] if names else []

    def _is_async(self, inner: Node) -> bool:
        token = self._rules.async_token
        return token is not None and any(child.type == token for child in inner.children)

    def cut_module(self, root: Node) -> None:
        kept: list[Node] = []
        replaced: list[tuple[int, int, str]] = []
        for child in root.children:
            definition = self._definition(child)
            if definition is None:
                kept.append(child)
                continue
            replaced.append((child.start_point[0], last_row(child), definition.name))
            self._cut_definition(definition, (self._path,), None)
        if kept:
            first = min(node.start_point[0] for node in kept)
            last = max(last_row(node) for node in kept)
            lines = _with_placeholders(self._source, first, last, replaced)
        elif not replaced:  # an empty file
            lines = whole_lines(self._source, 0, len(text_lines(self._source)) - 1)
        else:
            return
        self.pieces.append(Piece((self._path,), lines, ["# module"]))

    def _cut_definition(
        self, definition: _Definition, headings: tuple[str, ...], owner: str | None
    ) -> None:
        if definition.is_class:
            self._cut_class(definition, headings, owner)
            return
        outer = definition.outer
        kind = f"# function: {definition.name}"
        if owner is not None:
            kind += f" (method of {owner})"
        if self._is_async(definition.inner):
            kind += ", async"
        header = [
            kind,
            *self._decorators(definition),
            *self._calls(definition.inner.child_by_field_name("body")),
        ]
        lines = whole_lines(self._source, outer.start_point[0], last_row(outer))
        self.pieces.append(Piece((*headings, definition.name), lines, header))

    def _cut_class(
        self, definition: _Definition, headings: tuple[str, ...], owner: str | None
    ) -> None:
        own_headings = (*headings, definition.name)
        body = definition.inner.child_by_field_name("body")
        members = body.children if body is not None else []
        replaced: list[tuple[int, int, str]] = []
        last = (body.start_point[0] - 1) if body is not None else last_row(definition.inner)
        last = max(last, definition.inner.start_point[0])
        for member in members:
            nested = self._definition(member)
            if nested is None:
                last = max(last, last_row(member))
                continue
            replaced.append((member.start_point[0], last_row(member), nested.name))
            self._cut_definition(nested, own_headings, definition.name)
        first = definition.outer.start_point[0]
        kind = f"# class: {definition.name}" + (f" (in {owner})" if owner else "")
        lines = _with_placeholders(self._source, first, last, replaced)
        self.pieces.append(Piece(own_headings, lines, [kind, *self._decorators(definition)]))


def _cut_definitions(
    rules: DefinitionRules, root: Node, source: SourceText, path: str
) -> list[Piece]:
    cutter = _DefinitionCutter(rules, source, path)
    cutter.cut_module(root)
    return cutter.pieces


# ------------------------------------------------------------------ statements (SQL)

_COMMENT_TYPES = frozenset({"comment", "marginalia"})
_NAMED_KINDS = ("CREATE", "ALTER", "DROP")


def _statement_kind(statement: Node) -> tuple[str, str | None]:
    """`CREATE TABLE` and `users` for a statement; the name is None when it names no
    object."""
    if statement.type == "ERROR":
        return "UNPARSED", None
    body = next((child for child in statement.named_children), statement)
    kind = body.type.replace("_", " ").upper()
    reference = next(
        (child for child in body.named_children if child.type == "object_reference"), None
    )
    return kind, None if reference is None else _one_line(reference)


def _cut_statements(root: Node, source: SourceText, path: str) -> list[Piece]:
    pieces: list[Piece] = []
    comments: list[Node] = []
    previous: Piece | None = None
    for child in root.children:
        if child.type in _COMMENT_TYPES:
            comments.append(child)
            continue
        if child.type == ";":  # the statement's end, maybe on a line of its own
            if previous is not None and last_row(child) + 1 > len(previous.lines) + (
                previous.first_line - 1
            ):
                previous.lines = whole_lines(source, previous.first_line - 1, last_row(child))
            continue
        first = (comments[0] if comments else child).start_point[0]
        kind, name = _statement_kind(child)
        headings: tuple[str, ...] = (path,)
        if name is not None and kind.startswith(_NAMED_KINDS):
            headings = (path, f"{kind} {name}")
        label = kind if name is None else f"{kind} {name}"
        previous = Piece(
            headings, whole_lines(source, first, last_row(child)), [f"# statement: {label}"]
        )
        pieces.append(previous)
        comments = []
    if comments:
        first, last = comments[0].start_point[0], last_row(comments[-1])
        pieces.append(Piece((path,), whole_lines(source, first, last), ["# comments"]))
    return pieces


# ------------------------------------------------------------------ sections (TOML)

_TABLE_TYPES = frozenset({"table", "table_array_element"})
_KEY_TYPES = frozenset({"bare_key", "dotted_key", "quoted_key"})


def _cut_sections(root: Node, source: SourceText, path: str) -> list[Piece]:
    pieces: list[Piece] = []
    leading: list[Node] = []
    for child in root.children:
        if child.type not in _TABLE_TYPES:
            if not pieces:
                leading.append(child)
            continue
        key = next((part for part in child.children if part.type in _KEY_TYPES), None)
        name = "?" if key is None else _one_line(key)
        lines = whole_lines(source, child.start_point[0], last_row(child))
        pieces.append(Piece((path, name), lines, [f"# table: {name}"]))
    if leading:
        first, last = leading[0].start_point[0], max(last_row(node) for node in leading)
        pieces.insert(0, Piece((path,), whole_lines(source, first, last), ["# keys"]))
    return pieces


# ------------------------------------------------------------------ lines (text)


def _cut_lines(source: SourceText, path: str) -> list[Piece]:
    lines = text_lines(source)
    return [
        Piece((path,), whole_lines(source, start, min(start + TEXT_BLOCK_LINES, len(lines)) - 1))
        for start in range(0, len(lines), TEXT_BLOCK_LINES)
    ]


# ------------------------------------------------------------------ registry


@dataclass(frozen=True)
class CodeLanguage:
    name: str
    decode: Callable[[bytes], SourceText]
    grammar: Language | None
    cut: Callable[[Node | None, SourceText, str], list[Piece]]

    def cut_file(self, path: str, content: bytes) -> FileCut:
        source = self.decode(content)
        root = None
        errors: set[int] = set()
        if self.grammar is not None:
            root = Parser(self.grammar).parse(source.utf8).root_node
            errors = error_rows(root)
        pieces = self.cut(root, source, path) or [
            Piece((path,), whole_lines(source, 0, len(text_lines(source)) - 1))
        ]
        pieces.sort(key=lambda piece: piece.first_line)
        fragments = [
            fragment
            for piece in pieces
            for fragment in fragments_of(piece, self.name, path, errors)
        ]
        return FileCut(fragments, bool(errors) or source.replaced)


PYTHON_RULES = DefinitionRules(
    function_types=frozenset({"function_definition"}),
    class_types=frozenset({"class_definition"}),
    decorated_type="decorated_definition",
    decorator_type="decorator",
    call_type="call",
    call_function_field="function",
    callee_types=frozenset({"identifier", "attribute"}),
    async_token="async",
)


def _with_root(
    cut: Callable[[Node, SourceText, str], list[Piece]],
) -> Callable[[Node | None, SourceText, str], list[Piece]]:
    def run(root: Node | None, source: SourceText, path: str) -> list[Piece]:
        assert root is not None
        return cut(root, source, path)

    return run


LANGUAGES: dict[str, CodeLanguage] = {
    language.name: language
    for language in (
        CodeLanguage(
            "python",
            decode_python,
            Language(tree_sitter_python.language()),
            _with_root(
                lambda root, source, path: _cut_definitions(PYTHON_RULES, root, source, path)
            ),
        ),
        CodeLanguage(
            "sql", decode_utf8, Language(tree_sitter_sql.language()), _with_root(_cut_statements)
        ),
        CodeLanguage(
            "toml", decode_utf8, Language(tree_sitter_toml.language()), _with_root(_cut_sections)
        ),
        CodeLanguage(
            "text", decode_utf8, None, lambda _root, source, path: _cut_lines(source, path)
        ),
    )
}
