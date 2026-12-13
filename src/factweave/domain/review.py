"""Human review of facts, relations and entities (spec: docs/specs/facts.md, Review).

Only the UI reviews: no MCP tool changes a status (ADR 0001).
"""

from collections.abc import Iterable, Sequence
from enum import StrEnum

from factweave.domain.facts import (
    AttributeFacts,
    EntityAttributes,
    Fact,
    FactStatus,
    StatusChange,
)
from factweave.domain.profiles import Profile


class ReviewDecision(StrEnum):
    """What a person does on one fact or relation."""

    VALIDATE = "validate"
    REJECT = "reject"
    UNDO = "undo"
    """Back to proposed."""


_TARGETS = {
    ReviewDecision.VALIDATE: FactStatus.VALIDATED,
    ReviewDecision.REJECT: FactStatus.REJECTED,
    ReviewDecision.UNDO: FactStatus.PROPOSED,
}


class FactNotFoundError(Exception):
    def __init__(self, fact_id: int) -> None:
        super().__init__(f"Fact {fact_id} not found")
        self.fact_id = fact_id


class RelationNotFoundError(Exception):
    def __init__(self, relation_id: int) -> None:
        super().__init__(f"Relation {relation_id} not found")
        self.relation_id = relation_id


class EntityNotFoundError(Exception):
    def __init__(self, entity_id: int) -> None:
        super().__init__(f"Entity {entity_id} not found")
        self.entity_id = entity_id


class ReviewNotAllowedError(Exception):
    """A status change the rules do not allow."""


def reviewed_status(item: str, current: FactStatus, decision: ReviewDecision) -> FactStatus:
    """The status after a decision: proposed -> validated | rejected, validated | rejected
    -> proposed (undo). `item` names what is reviewed in the error (`Fact 3`)."""
    if decision is ReviewDecision.UNDO:
        if current is FactStatus.PROPOSED:
            raise ReviewNotAllowedError(f"{item} is proposed: nothing to undo")
    elif current is not FactStatus.PROPOSED:
        raise ReviewNotAllowedError(f"{item} is {current.value}: undo it first")
    return _TARGETS[decision]


def entity_status(fact_statuses: Iterable[FactStatus]) -> FactStatus:
    """The status of an entity not rejected as a whole: validated once one of its facts
    is validated and none is proposed; proposed otherwise."""
    statuses = set(fact_statuses)
    if FactStatus.VALIDATED in statuses and FactStatus.PROPOSED not in statuses:
        return FactStatus.VALIDATED
    return FactStatus.PROPOSED


def entity_change(
    entity_id: int, current: FactStatus, facts: Sequence[Fact], changes: Sequence[StatusChange]
) -> tuple[StatusChange, ...]:
    """The entity's new status once `changes` apply to its facts; () when unchanged."""
    changed = {change.id: change.status for change in changes}
    status = entity_status(changed.get(fact.id, fact.status) for fact in facts)
    return () if status is current else (StatusChange(entity_id, status),)


ISSUE_TYPE = "issue"
SEVERITY_ATTRIBUTE = "severity"


def _first_value(attributes: Sequence[AttributeFacts], name: str) -> object:
    """The value of the first fact of an attribute that is not rejected; None if none."""
    for group in attributes:
        if group.attribute != name:
            continue
        facts = [f for value in group.values for f in value.facts]
        for fact in sorted(facts, key=lambda fact: fact.id):
            if fact.status is not FactStatus.REJECTED:
                return fact.value
    return None


def review_order(
    profile: Profile | None, items: Sequence[EntityAttributes]
) -> list[EntityAttributes]:
    """Entities in the order a reviewer goes through them: `issue` first, most severe
    first (the severity vocabulary read from its end, then no severity), then the
    other types in profile order, then unknown types by name; ids within each.
    """
    type_names = [] if profile is None else [t.name for t in profile.entity_types]
    ranks = {name: index for index, name in enumerate(type_names)}
    severities: list[str] = []
    issue = None if profile is None else profile.entity_type(ISSUE_TYPE)
    spec = None if issue is None else issue.attribute(SEVERITY_ATTRIBUTE)
    vocabulary = (
        None
        if spec is None or spec.vocab is None or profile is None
        else profile.vocabulary(spec.vocab)
    )
    if vocabulary is not None:
        severities = list(reversed(vocabulary.values))

    def key(item: EntityAttributes) -> tuple[int, int, str, int, int]:
        entity = item.entity
        if entity.type == ISSUE_TYPE:
            severity = _first_value(item.attributes, SEVERITY_ATTRIBUTE)
            rank = severities.index(severity) if severity in severities else len(severities)
            return (0, 0, "", rank, entity.id)
        if entity.type in ranks:
            return (1, ranks[entity.type], "", 0, entity.id)
        return (2, 0, entity.type, 0, entity.id)

    return sorted(items, key=key)


def type_order(profile: Profile | None, types: Iterable[str]) -> list[str]:
    """Entity types in the order of review_order."""
    type_names = [] if profile is None else [t.name for t in profile.entity_types]
    ranks = {name: index for index, name in enumerate(type_names)}

    def key(name: str) -> tuple[int, int, str]:
        if name == ISSUE_TYPE:
            return (0, 0, "")
        if name in ranks:
            return (1, ranks[name], "")
        return (2, 0, name)

    return sorted(set(types), key=key)
