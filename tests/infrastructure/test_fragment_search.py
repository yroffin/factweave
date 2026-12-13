import pytest

from factweave.domain.documents import parse_search_terms
from factweave.infrastructure.fragment_search import (
    MATCH_END,
    MATCH_START,
    SNIPPET_CHARS,
    fts5_query,
    snippet,
)


def marked(word: str) -> str:
    return f"{MATCH_START}{word}{MATCH_END}"


@pytest.mark.parametrize(
    ("query", "expression"),
    [
        ("délai visite", '("délai") AND ("visite")'),
        ('"visite obligatoire"', '("visite obligatoire")'),
        ("pénalit*", '("pénalit" *)'),
        ("a OR b c", '("a" OR "b") AND ("c")'),
        ("NEAR(x", '("NEAR") AND ("x")'),
    ],
)
def test_every_word_is_quoted(query: str, expression: str) -> None:
    assert fts5_query(parse_search_terms(query)) == expression


def test_a_short_text_is_kept_whole_with_its_matches_marked() -> None:
    text = f"Le {marked('délai')} de  {marked('visite')}\nest fixé."
    assert snippet(text) == "Le [délai] de [visite] est fixé."


def test_a_text_without_match_gives_its_start() -> None:
    result = snippet("word " * 200)
    assert result.startswith("word word")
    assert result.endswith("word…")
    assert len(result) <= SNIPPET_CHARS


def test_a_long_text_is_cut_around_the_matches() -> None:
    text = "before " * 100 + marked("pénalités") + " middle " + marked("retard") + " after" * 100
    result = snippet(text)
    assert len(result) <= SNIPPET_CHARS
    assert result.startswith("…before")
    assert result.endswith("…")
    assert "[pénalités] middle [retard] after" in result


def test_the_window_goes_where_the_matches_are_densest() -> None:
    text = marked("lone") + " filler" * 100 + (" " + marked("dense")) * 5
    assert snippet(text).count("[dense]") == 5


@pytest.mark.parametrize("count", [1, 10, 60, 200])
def test_a_snippet_never_exceeds_the_limit(count: int) -> None:
    text = " ".join(marked(f"m{i}") + " x" for i in range(count))
    result = snippet(text)
    assert len(result) <= SNIPPET_CHARS
    assert "[m" in result
    assert result.count("[") == result.count("]")  # a match is never cut


def test_a_word_longer_than_the_snippet_is_cut() -> None:
    result = snippet("y" * 1000)
    assert result == "y" * (SNIPPET_CHARS - 1) + "…"
