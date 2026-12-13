import pytest

from factweave.domain.documents import (
    FragmentQuery,
    NoSearchWordError,
    SearchTerm,
    parse_search_terms,
)


def word(text: str, prefix: bool = False) -> SearchTerm:
    return SearchTerm((text,), prefix)


@pytest.mark.parametrize(
    ("query", "groups"),
    [
        ("délai visite", ((word("délai"),), (word("visite"),))),
        ('"visite obligatoire"', ((SearchTerm(("visite", "obligatoire")),),)),
        ("pénalit*", ((word("pénalit", prefix=True),),)),
        ("lycée OR gendarmerie", ((word("lycée"), word("gendarmerie")),)),
        (
            'visite lycée OR "la gendarmerie" OR caserne',
            (
                (word("visite"),),
                (word("lycée"), SearchTerm(("la", "gendarmerie")), word("caserne")),
            ),
        ),
        ("or gold", ((word("or"),), (word("gold"),))),  # only OR in capitals joins
        ("OR lycée OR", ((word("lycée"),),)),  # an OR not between two terms is dropped
        ("a:b -x", ((word("a"),), (word("b"),), (word("x"),))),
        ("NEAR(x, y)", ((word("NEAR"),), (word("x"),), (word("y"),))),
        ('"unclosed phrase', ((SearchTerm(("unclosed", "phrase")),),)),
        ('"a*b" c_d', ((SearchTerm(("a", "b")),), (word("c"),), (word("d"),))),
        ("de\u0301lai", ((word("d\u00e9lai"),),)),  # decomposed accents are composed
        ("art. 12", ((word("art"),), (word("12"),))),
    ],
)
def test_query_syntax(query: str, groups: tuple[tuple[SearchTerm, ...], ...]) -> None:
    assert parse_search_terms(query) == groups


@pytest.mark.parametrize("query", ["", "   ", '"', '""', "(", "*", "OR", "-:-", "( OR )"])
def test_a_query_without_word_is_refused(query: str) -> None:
    with pytest.raises(NoSearchWordError, match=r"^no word to search$"):
        parse_search_terms(query)


def test_a_fragment_query_holds_its_parsed_terms() -> None:
    query = FragmentQuery("délai*", document_id=3)
    assert query.terms == ((word("délai", prefix=True),),)
    assert (query.offset, query.limit) == (0, 20)
    with pytest.raises(NoSearchWordError):
        FragmentQuery("()")
