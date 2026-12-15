"""Review rules: status transitions, entity status, review order."""

from dataclasses import replace
from datetime import UTC, datetime

import pytest
from fakes import sample_profile

from factweave.domain.facts import (
    Entity,
    EntityAttributes,
    Fact,
    FactStatus,
    StatusChange,
    group_facts,
)
from factweave.domain.profiles import (
    AttributeKind,
    AttributeSpec,
    EntityType,
    Profile,
    Vocabulary,
)
from factweave.domain.review import (
    ReviewDecision,
    ReviewedItem,
    ReviewNotAllowedError,
    ReviewRefusal,
    entity_change,
    entity_status,
    review_order,
    reviewed_status,
    type_order,
)
from factweave.domain.validation import RawValue

AT = datetime(2026, 12, 13, tzinfo=UTC)
P, V, R = FactStatus.PROPOSED, FactStatus.VALIDATED, FactStatus.REJECTED


@pytest.mark.parametrize(
    ("current", "decision", "after"),
    [
        (P, ReviewDecision.VALIDATE, V),
        (P, ReviewDecision.REJECT, R),
        (V, ReviewDecision.UNDO, P),
        (R, ReviewDecision.UNDO, P),
    ],
)
def test_allowed_transitions(
    current: FactStatus, decision: ReviewDecision, after: FactStatus
) -> None:
    assert reviewed_status(ReviewedItem.FACT, 1, current, decision) is after


@pytest.mark.parametrize(
    ("current", "decision", "message"),
    [
        (V, ReviewDecision.REJECT, "Fact 1 is validated: undo it first"),
        (R, ReviewDecision.VALIDATE, "Fact 1 is rejected: undo it first"),
        (V, ReviewDecision.VALIDATE, "Fact 1 is validated: undo it first"),
        (P, ReviewDecision.UNDO, "Fact 1 is proposed: nothing to undo"),
    ],
)
def test_refused_transitions(current: FactStatus, decision: ReviewDecision, message: str) -> None:
    with pytest.raises(ReviewNotAllowedError, match=message):
        reviewed_status(ReviewedItem.FACT, 1, current, decision)


def test_refusals_keep_what_the_ui_translates() -> None:
    with pytest.raises(ReviewNotAllowedError) as caught:
        reviewed_status(ReviewedItem.RELATION, 4, V, ReviewDecision.REJECT)
    assert str(caught.value) == "Relation 4 is validated: undo it first"
    assert caught.value.reason is ReviewRefusal.RELATION_UNDO_FIRST
    assert (caught.value.item_id, caught.value.status) == (4, V)
    with pytest.raises(ReviewNotAllowedError) as caught:
        reviewed_status(ReviewedItem.RELATION, 4, P, ReviewDecision.UNDO)
    assert str(caught.value) == "Relation 4 is proposed: nothing to undo"
    assert caught.value.reason is ReviewRefusal.RELATION_NOTHING_TO_UNDO


@pytest.mark.parametrize(
    ("statuses", "status"),
    [
        ([], P),
        ([P], P),
        ([V, P], P),
        ([V], V),
        ([V, R], V),
        ([R, R], P),
    ],
)
def test_entity_status_is_computed_from_its_facts(
    statuses: list[FactStatus], status: FactStatus
) -> None:
    assert entity_status(statuses) is status


def fact(fact_id: int, attribute: str, value: RawValue, status: FactStatus = P) -> Fact:
    return Fact(fact_id, 1, attribute, value, None, None, 1, 1, "rc.pdf", 1, status, AT)


def test_entity_change_only_when_the_status_moves() -> None:
    facts = [fact(1, "buyer", "Vigy"), fact(2, "title", "MOE")]
    assert entity_change(9, P, facts, [StatusChange(1, V)]) == ()
    both = [StatusChange(1, V), StatusChange(2, R)]
    assert entity_change(9, P, facts, both) == (StatusChange(9, V),)


def issue(entity_id: int, severity: str | None) -> EntityAttributes:
    facts = () if severity is None else (fact(entity_id, "severity", severity),)
    return EntityAttributes(
        Entity(entity_id, "issue", f"issue {entity_id}", 1, P), group_facts(facts), ()
    )


def other(entity_id: int, entity_type: str) -> EntityAttributes:
    return EntityAttributes(Entity(entity_id, entity_type, "x", 1, P), (), ())


def with_issue(profile: Profile) -> Profile:
    severity = AttributeSpec("severity", AttributeKind.ENUM, vocab="alert_severity")
    return replace(
        profile,
        vocabularies=(
            *profile.vocabularies,
            Vocabulary("alert_severity", ("info", "warning", "error")),
        ),
        entity_types=(*profile.entity_types, EntityType("issue", None, (severity,))),
    )


def test_review_order_puts_issues_first_most_severe_first_then_profile_order() -> None:
    profile = with_issue(sample_profile())
    items = [
        other(1, "lot"),
        issue(2, "info"),
        other(3, "consultation"),
        issue(4, None),
        issue(5, "error"),
        other(6, "unknown"),
        issue(7, "warning"),
        other(8, "consultation"),
    ]
    assert [i.entity.id for i in review_order(profile, items)] == [5, 7, 2, 4, 3, 8, 1, 6]


def test_type_order() -> None:
    profile = with_issue(sample_profile())
    assert type_order(profile, ["zzz", "lot", "issue", "consultation", "lot"]) == [
        "issue",
        "consultation",
        "lot",
        "zzz",
    ]
