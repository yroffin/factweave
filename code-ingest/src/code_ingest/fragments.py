"""Fragments of a source file: whole lines, a header, bounded in size (spec:
docs/specs/documents.md, Code archives)."""

import codecs
import io
import tokenize
from collections.abc import Iterator
from dataclasses import dataclass, field

from tree_sitter import Node

MAX_SOURCE_CHARS = 15_000
"""Characters of source in one fragment, about the bound of docling fragments (ADR 0006)."""


@dataclass(frozen=True)
class CodeFragment:
    language: str
    path: str
    line_start: int
    line_end: int
    headings: tuple[str, ...]
    text: str


@dataclass(frozen=True)
class Line:
    number: int | None
    """Line number in the file, from 1; None for a line standing for others."""
    text: str


@dataclass
class Piece:
    """A part of a file to cut: its lines, headings and the header lines after the
    first (`# file: ...`)."""

    headings: tuple[str, ...]
    lines: list[Line]
    header: list[str] = field(default_factory=list)

    @property
    def first_line(self) -> int:
        return min(line.number for line in self.lines if line.number is not None)


@dataclass(frozen=True)
class SourceText:
    lines: list[str]
    """The lines of the file, without their line breaks."""
    replaced: bool
    """Bytes could not be decoded and were replaced."""

    @property
    def utf8(self) -> bytes:
        return "\n".join(self.lines).encode()


def _decode(content: bytes, encoding: str) -> SourceText:
    try:
        text, replaced = codecs.decode(content, encoding), False
    except (UnicodeDecodeError, LookupError):
        text, replaced = content.decode("utf-8", errors="replace"), True
    text = text.removeprefix("﻿")
    lines = [line.removesuffix("\r") for line in text.split("\n")]
    return SourceText(lines, replaced)


def decode_utf8(content: bytes) -> SourceText:
    return _decode(content, "utf-8")


def decode_python(content: bytes) -> SourceText:
    """Decoded as Python does: UTF-8 unless a coding cookie says otherwise."""
    try:
        encoding, _ = tokenize.detect_encoding(io.BytesIO(content).readline)
    except SyntaxError:
        encoding = "utf-8"
    return _decode(content, encoding)


def last_row(node: Node) -> int:
    """The last row (from 0) holding part of the node."""
    end_row, end_column = node.end_point
    return end_row - 1 if end_column == 0 and end_row > node.start_point[0] else end_row


def error_rows(root: Node) -> set[int]:
    """Rows (from 0) where a syntax error or a missing token starts."""
    rows: set[int] = set()
    if not root.has_error:
        return rows
    stack = [root]
    while stack:
        node = stack.pop()
        if node.is_error or node.is_missing:
            rows.add(node.start_point[0])
        stack.extend(child for child in node.children if child.has_error or child.is_missing)
    return rows


def whole_lines(source: SourceText, first_row: int, last: int) -> list[Line]:
    return [Line(row + 1, source.lines[row]) for row in range(first_row, last + 1)]


def text_lines(source: SourceText) -> list[str]:
    """The lines of a file, without the empty one after its last line break."""
    lines = source.lines
    if len(lines) > 1 and lines[-1] == "":
        lines = lines[:-1]
    return lines


def _parts(lines: list[Line]) -> Iterator[list[Line]]:
    part: list[Line] = []
    size = 0
    for line in lines:
        length = len(line.text) + 1
        if part and size + length > MAX_SOURCE_CHARS:
            yield part
            part, size = [], 0
        part.append(line)
        size += length
    yield part


def fragments_of(piece: Piece, language: str, path: str, errors: set[int]) -> list[CodeFragment]:
    """The piece as fragments of at most MAX_SOURCE_CHARS characters of source, split
    between lines; `errors` holds the rows (from 0) of syntax errors in the file."""
    lines = list(piece.lines)
    while len(lines) > 1 and not lines[-1].text.strip():  # blank lines before the next piece
        lines.pop()
    parts = list(_parts(lines))
    fragments: list[CodeFragment] = []
    for index, part in enumerate(parts):
        numbers = [line.number for line in part if line.number is not None]
        start, end = min(numbers), max(numbers)
        header = [f"# file: {path}, lines {start}-{end}", *piece.header]
        if len(parts) > 1:
            header.append(f"# part {index + 1} of {len(parts)}")
        present = set(numbers)
        in_part = sorted(row + 1 for row in errors if row + 1 in present)
        if in_part:
            header.append("# syntax errors: lines " + ", ".join(str(row) for row in in_part))
        text = "\n".join([*header, *(line.text for line in part)])
        fragments.append(CodeFragment(language, path, start, end, piece.headings, text))
    return fragments
