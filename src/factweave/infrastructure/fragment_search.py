"""Full-text search helpers of the SQLite store: FTS5 queries and snippets.

Spec: docs/specs/documents.md (Searching fragments).
"""

from factweave.domain.documents import SearchTerm

MATCH_START = "\x02"
"""Marks the start of a match in FTS5 highlight(); never in fragment text sent by docling."""
MATCH_END = "\x03"
SNIPPET_CHARS = 300
_CONTEXT_BEFORE = 60
"""Characters of text kept before the first match of a snippet."""


def fts5_query(terms: tuple[tuple[SearchTerm, ...], ...]) -> str:
    """The FTS5 MATCH expression of parsed terms.

    Every word is quoted, so no input reaches FTS5 as an operator or a column filter:
    the expression never raises a syntax error.
    """

    def term(search_term: SearchTerm) -> str:
        phrase = '"' + " ".join(search_term.words) + '"'
        return f"{phrase} *" if search_term.prefix else phrase

    return " AND ".join("(" + " OR ".join(term(t) for t in group) + ")" for group in terms)


def snippet(highlighted: str) -> str:
    """At most SNIPPET_CHARS characters of a text highlighted with MATCH_START/END.

    Whitespace runs become one space. The window starts a little before the match that
    has the most matches after it within the limit; matches are wrapped in `[` `]`, `…`
    marks where the text is cut. A match is never cut: one that does not fit is left
    out of the window. Without a match, the snippet is the start of the text.
    """
    plain, spans = _unmark(" ".join(highlighted.split()))
    start = _window_start(plain, spans)
    budget = SNIPPET_CHARS - (1 if start > 0 else 0)
    parts: list[str] = []
    used = 0
    index = start
    cut = False
    pending = [span for span in spans if span[0] >= start]
    while index < len(plain):
        if pending and pending[0][0] == index:
            match_start, match_end = pending.pop(0)
            piece = "[" + plain[match_start:match_end] + "]"
            next_index = match_end
        else:
            next_match = pending[0][0] if pending else len(plain)
            next_index = next_match
            piece = plain[index:next_index]
        room = budget - used - 1  # keep one character for a closing "…"
        if len(piece) > room and not (next_index == len(plain) and len(piece) <= room + 1):
            if not piece.startswith("["):
                parts.append(_cut_at_word(piece[: max(room, 0)]))
            cut = True
            break
        parts.append(piece)
        used += len(piece)
        index = next_index
    text = "".join(parts).rstrip() if cut else "".join(parts)
    return ("…" if start > 0 else "") + text + ("…" if cut else "")


def _unmark(highlighted: str) -> tuple[str, list[tuple[int, int]]]:
    """The text without marks, and the (start, end) of each match in it."""
    plain: list[str] = []
    spans: list[tuple[int, int]] = []
    length = 0
    match_start: int | None = None
    for char in highlighted:
        if char == MATCH_START:
            match_start = length
        elif char == MATCH_END:
            if match_start is not None and length > match_start:
                spans.append((match_start, length))
            match_start = None
        else:
            plain.append(char)
            length += 1
    return "".join(plain), spans


def _window_start(plain: str, spans: list[tuple[int, int]]) -> int:
    """Where the snippet starts: before the match followed by the most matches."""
    best_start, best_count = 0, -1
    for match_start, _ in spans:
        start = max(0, match_start - _CONTEXT_BEFORE)
        if start > 0:  # start on a word boundary, never past the match
            space = plain.find(" ", start, match_start)
            start = match_start if space == -1 else space + 1
        end = start + SNIPPET_CHARS - 2  # room for the two "…"
        count = sum(1 for s, e in spans if s >= start and e <= end)
        if count > best_count:
            best_start, best_count = start, count
    return best_start


def _cut_at_word(text: str) -> str:
    """Drop a word cut at the end of the text, unless it is the only one."""
    space = text.rfind(" ")
    return text if space <= 0 else text[:space]
