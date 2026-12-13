"""validate_fact and validate_relation against a profile shaped like tender.yaml."""

import pytest
from fakes import sample_profile

from factweave.domain.validation import (
    ProposedFact,
    RawValue,
    ValidationError,
    validate_fact,
    validate_relation,
)

PROFILE = sample_profile()


def errors(
    entity_type: str, attribute: str, value: RawValue, unit: str | None = None
) -> list[ValidationError]:
    return validate_fact(PROFILE, ProposedFact(entity_type, attribute, value, unit))


def test_enum_value_in_vocabulary_is_accepted() -> None:
    assert errors("consultation", "procedure", "MAPA") == []


def test_enum_value_outside_vocabulary_lists_the_allowed_values() -> None:
    assert errors("consultation", "procedure", "appel d'offres ouvert") == [
        ValidationError(
            "value",
            '"appel d\'offres ouvert" is not in vocabulary procedure',
            ("MAPA", "OPEN_TENDER", "OTHER"),
        )
    ]


def test_enum_is_case_sensitive() -> None:
    assert [e.field for e in errors("consultation", "procedure", "mapa")] == ["value"]


def test_unknown_entity_type_is_rejected() -> None:
    [error] = errors("bidder", "name", "ACME")
    assert error.field == "entity_type"
    assert error.message == "unknown entity type 'bidder'"
    assert "consultation" in error.allowed


def test_attribute_not_declared_for_the_type_is_rejected() -> None:
    [error] = errors("lot", "buyer", "City of Lyon")
    assert error.field == "attribute"
    assert error.message == "attribute 'buyer' is not declared for lot"
    assert error.allowed == ("number",)


def test_money_needs_a_tax_basis() -> None:
    assert errors("consultation", "estimated_amount", 150000, "HT") == []
    assert errors("consultation", "estimated_amount", 150000.5, "TTC") == []
    assert errors("consultation", "estimated_amount", 150000) == [
        ValidationError("unit", "money needs a unit from tax_basis, got None", ("HT", "TTC"))
    ]
    [error] = errors("consultation", "estimated_amount", 150000, "EUR")
    assert error.field == "unit"


def test_money_must_be_a_number() -> None:
    [error] = errors("consultation", "estimated_amount", "150 k€", "HT")
    assert error == ValidationError("value", "money must be a number, 0 or more")


def test_percent_must_be_between_0_and_100() -> None:
    assert errors("criterion", "weight", 0) == []
    assert errors("criterion", "weight", 100) == []
    assert errors("criterion", "weight", 120) == [
        ValidationError("value", "percent must be a number between 0 and 100, got 120")
    ]


def test_datetime_needs_an_offset() -> None:
    assert errors("milestone", "at", "2026-03-15T12:00:00+01:00") == []
    assert errors("milestone", "at", "2026-03-15T12:00:00Z") == []
    assert errors("milestone", "at", "2026-03-15T12:00:00") == [
        ValidationError(
            "value",
            "datetime needs a UTC offset (e.g. 2026-01-15T12:00:00+01:00), "
            "got '2026-03-15T12:00:00'",
        )
    ]


def test_money_percent_and_datetime_errors_have_their_own_message() -> None:
    messages = {
        errors("consultation", "estimated_amount", 1)[0].message,
        errors("criterion", "weight", 120)[0].message,
        errors("milestone", "at", "2026-03-15T12:00:00")[0].message,
    }
    assert len(messages) == 3


@pytest.mark.parametrize("value", ["2026-03-15"])
def test_valid_date(value: str) -> None:
    assert errors("milestone", "date", value) == []


@pytest.mark.parametrize("value", ["15/03/2026", "2026-02-30", "2026-3-5", 20260315])
def test_invalid_date(value: RawValue) -> None:
    [error] = errors("milestone", "date", value)
    assert error.message.startswith("date must be YYYY-MM-DD")


def test_duration_needs_a_unit_from_duration_unit() -> None:
    assert errors("consultation", "offer_validity", 120, "days") == []
    [error] = errors("consultation", "offer_validity", 120, "jours")
    assert error.field == "unit"
    assert error.allowed == ("days", "months")


def test_unit_on_a_kind_without_unit_is_rejected() -> None:
    assert errors("lot", "number", "1", "HT") == [ValidationError("unit", "string takes no unit")]


@pytest.mark.parametrize(
    ("entity_type", "attribute", "good", "bad"),
    [
        ("consultation", "buyer", "City of Lyon", ""),
        ("consultation", "title", "Works", 3),
        ("criterion", "points", 40, True),
        ("consultation", "is_split_into_lots", False, "yes"),
        ("consultation", "cpv_codes", ["45000000-7"], "45000000-7"),
        ("submission", "platform_url", "https://marches.example.org/x", "marches.example.org"),
        ("submission", "email", "buyer@example.org", "buyer"),
    ],
)
def test_other_kinds(entity_type: str, attribute: str, good: RawValue, bad: RawValue) -> None:
    assert errors(entity_type, attribute, good) == []
    assert [e.field for e in errors(entity_type, attribute, bad)] == ["value"]


def test_missing_value_is_rejected() -> None:
    assert errors("lot", "number", None) == [ValidationError("value", "value is required")]


def test_relation_allowed_by_the_profile() -> None:
    assert validate_relation(PROFILE, "EVALUATES", "criterion", "required_document") == []
    assert validate_relation(PROFILE, "HAS_MILESTONE", "lot", "milestone") == []


def test_relation_with_wrong_source_and_target() -> None:
    assert validate_relation(PROFILE, "EVALUATES", "milestone", "lot") == [
        ValidationError("source_type", "EVALUATES cannot start from 'milestone'", ("criterion",)),
        ValidationError("target_type", "EVALUATES cannot point to 'lot'", ("required_document",)),
    ]


def test_unknown_relation_type() -> None:
    [error] = validate_relation(PROFILE, "OWNS", "consultation", "lot")
    assert error.field == "relation_type"
    assert error.allowed == ("HAS_LOT", "HAS_MILESTONE", "EVALUATES")
