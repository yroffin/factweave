"""Alerts and findings of the checks (spec: checks.md)."""

from datetime import UTC, datetime

import pytest

from factweave.domain.checks import (
    Alert,
    AlertFact,
    AlertFinding,
    Severity,
    keep_first_per_key,
)
from factweave.domain.facts import FactStatus


def test_an_alert_cites_at_least_one_fact() -> None:
    with pytest.raises(ValueError, match="at least one fact"):
        AlertFinding("conflicting_values", Severity.WARNING, "No source", frozenset())


def test_the_key_is_the_check_and_the_fact_ids() -> None:
    first = AlertFinding("c", Severity.ERROR, "one", frozenset({2, 1}), frozenset({5}))
    again = AlertFinding("c", Severity.INFO, "other text", frozenset({1, 2}))
    other_check = AlertFinding("d", Severity.ERROR, "one", frozenset({1, 2}))
    assert first.key == again.key != other_check.key
    assert keep_first_per_key([first, again, other_check]) == [first, other_check]


def test_severities_rank_most_severe_first() -> None:
    assert sorted(Severity, key=lambda s: s.rank) == [
        Severity.ERROR,
        Severity.WARNING,
        Severity.INFO,
    ]


def test_an_alert_counts_its_facts_still_proposed() -> None:
    def fact(fact_id: int, status: FactStatus) -> AlertFact:
        return AlertFact(fact_id, 1, "weight", 1, 1, "rc.pdf", status)

    alert = Alert(
        1,
        "weights_sum_to_100",
        Severity.ERROR,
        "Weights sum to 90 %",
        (fact(1, FactStatus.PROPOSED), fact(2, FactStatus.VALIDATED), fact(3, FactStatus.PROPOSED)),
        (1,),
        datetime(2026, 12, 14, tzinfo=UTC),
    )
    assert alert.proposed_count == 2
    assert not alert.dismissed
