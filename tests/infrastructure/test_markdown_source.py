import pytest

from factweave.infrastructure.web.document_page import markdown_source


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("plain text", "plain text"),
        ("2. DC1 form\n3) DUME", "2\\. DC1 form\n3\\) DUME"),
        ("  12. indented", "  12\\. indented"),
        ("Article 2. stays", "Article 2. stays"),  # only a number starting a line
        ("2.5 million", "2.5 million"),  # no space after the dot: not a list
        (
            "3. Duration\n| Lot |\n|-----|\n| 1 |\nafter",
            "3\\. Duration\n\n| Lot |\n|-----|\n| 1 |\n\nafter",
        ),
        ("Intro\n- a\n- b\nafter", "Intro\n\n- a\n- b\n\nafter"),
        ("- a\n| t |", "- a\n\n| t |"),
        ("**bold** and *it*", "**bold** and *it*"),
    ],
)
def test_markdown_source(text: str, expected: str) -> None:
    assert markdown_source(text) == expected
