import pytest

from factweave.domain.projects import InvalidProjectNameError, ProjectName


@pytest.mark.parametrize("value", ["demo", "a", "tender-2026", "0-9", "-"])
def test_valid_names_are_accepted(value: str) -> None:
    assert str(ProjectName(value)) == value


@pytest.mark.parametrize(
    "value", ["Demo", "my_project", "my project", "été", "a/b", "../x", "demo\n"]
)
def test_names_with_other_characters_are_refused(value: str) -> None:
    with pytest.raises(InvalidProjectNameError):
        ProjectName(value)


def test_empty_name_is_refused() -> None:
    with pytest.raises(InvalidProjectNameError):
        ProjectName("")


def test_names_sort_alphabetically() -> None:
    names = [ProjectName("b"), ProjectName("a"), ProjectName("c")]
    assert [str(n) for n in sorted(names)] == ["a", "b", "c"]
