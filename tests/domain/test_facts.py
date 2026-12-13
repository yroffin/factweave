"""validate_proposal, normalise_proposal and group_facts against a profile shaped like
tender.yaml."""

from datetime import UTC, datetime

import pytest

from factweave.domain.facts import (
    Agreement,
    EntityRef,
    Fact,
    FactSource,
    FactStatus,
    Proposal,
    ProposalError,
    ProposalRejectedError,
    ProposedEntity,
    ProposedFactLine,
    ProposedRelation,
    group_facts,
    normalise_proposal,
    validate_proposal,
)
from factweave.domain.profiles import (
    AttributeKind,
    AttributeSpec,
    EntityType,
    Profile,
    RelationType,
    Vocabulary,
)
from factweave.domain.validation import RawValue

k = AttributeKind
PROFILE = Profile(
    name="tender",
    version=2,
    description="Public tenders.",
    vocabularies=(
        Vocabulary("procedure", ("MAPA", "OPEN_TENDER")),
        Vocabulary("tax_basis", ("HT", "TTC")),
        Vocabulary("duration_unit", ("days", "months")),
        Vocabulary("milestone_kind", ("submission_deadline", "questions_deadline")),
        Vocabulary("issue_kind", ("contradiction", "other")),
    ),
    entity_types=(
        EntityType(
            "consultation",
            None,
            (
                AttributeSpec("buyer", k.STRING, required=True),
                AttributeSpec("title", k.TEXT, required=True),
                AttributeSpec("procedure", k.ENUM, vocab="procedure"),
                AttributeSpec("estimated_amount", k.MONEY),
            ),
        ),
        EntityType(
            "milestone",
            None,
            (
                AttributeSpec("kind", k.ENUM, required=True, vocab="milestone_kind"),
                AttributeSpec("at", k.DATETIME),
            ),
        ),
        EntityType(
            "criterion",
            None,
            (AttributeSpec("label", k.TEXT, required=True), AttributeSpec("weight", k.PERCENT)),
        ),
        EntityType(
            "issue",
            None,
            (
                AttributeSpec("kind", k.ENUM, required=True, vocab="issue_kind"),
                AttributeSpec("summary", k.TEXT, required=True),
                AttributeSpec("evidence", k.TEXT, many=True),
            ),
        ),
    ),
    relation_types=(
        RelationType("HAS_MILESTONE", ("consultation",), "milestone"),
        RelationType("HAS_CRITERION", ("consultation",), "criterion"),
    ),
)
FRAGMENTS = {10, 11, 12}


def key(value: str) -> EntityRef:
    return EntityRef(key=value)


def fact(
    entity: EntityRef | str,
    attribute: str,
    value: object,
    fragment_id: int = 10,
    unit: str | None = None,
) -> ProposedFactLine:
    ref = key(entity) if isinstance(entity, str) else entity
    return ProposedFactLine(ref, attribute, value, fragment_id, unit)  # type: ignore[arg-type]


CONSULTATION = ProposedEntity("cons", "consultation", "Vigy")
MILESTONE = ProposedEntity("deadline", "milestone", "Submission deadline")
VIGY = Proposal(
    entities=(CONSULTATION, MILESTONE),
    facts=(
        fact("cons", "buyer", "Commune de Vigy"),
        fact("cons", "title", "Maîtrise d'oeuvre"),
        fact("cons", "procedure", "MAPA"),
        fact("deadline", "kind", "submission_deadline", 11),
        fact("deadline", "at", "2025-04-15T17:00:00+02:00", 11),
    ),
    relations=(ProposedRelation("HAS_MILESTONE", key("cons"), key("deadline"), 11),),
)


def check(
    proposal: Proposal,
    existing: dict[int, str] | None = None,
    sources: set[FactSource] | None = None,
) -> list[str]:
    return [
        str(e)
        for e in validate_proposal(PROFILE, proposal, existing or {}, FRAGMENTS, sources or set())
    ]


def test_a_valid_proposal_has_no_error() -> None:
    assert check(VIGY) == []


def test_every_bad_line_gives_an_error_with_its_index() -> None:
    proposal = Proposal(
        entities=VIGY.entities,
        facts=(
            *VIGY.facts[:2],
            fact("cons", "procedure", "AO"),
            *VIGY.facts[3:],
            fact("cons", "estimated_amount", 47500.0),
            fact("cons", "buyer", "x", fragment_id=99),
        ),
        relations=(ProposedRelation("HAS_MILESTONE", key("deadline"), key("cons"), 11),),
    )
    assert check(proposal) == [
        "facts[2].value: 'AO' is not in vocabulary procedure (allowed: MAPA, OPEN_TENDER)",
        "facts[5].unit: money needs a unit from tax_basis, got None (allowed: HT, TTC)",
        "facts[6].fragment_id: fragment 99 not found in the project",
        "relations[0].source: HAS_MILESTONE cannot start from 'milestone' (allowed: consultation)",
        "relations[0].target: HAS_MILESTONE cannot point to 'consultation' (allowed: milestone)",
    ]


def test_a_single_attribute_takes_one_fact_per_fragment() -> None:
    three_sources = Proposal(
        entities=VIGY.entities,
        facts=(*VIGY.facts, fact("cons", "buyer", "Vigy", 11), fact("cons", "buyer", "Vigy", 12)),
    )
    assert check(three_sources) == []
    twice = Proposal(
        entities=VIGY.entities,
        facts=(*VIGY.facts, fact("cons", "buyer", "Mairie de Vigy", 10)),
    )
    assert check(twice) == [
        "facts[5].attribute: entity 'cons' already has 'buyer' from fragment 10"
    ]


def test_a_many_attribute_takes_several_facts_from_one_fragment() -> None:
    issue = ProposedEntity("i1", "issue", "Deadline differs")
    proposal = Proposal(
        entities=(issue,),
        facts=(
            fact("i1", "kind", "contradiction"),
            fact("i1", "summary", "RC and AE differ"),
            fact("i1", "evidence", "RC: 15 April", 10),
            fact("i1", "evidence", "AE: 16 April", 10),
        ),
    )
    assert check(proposal) == []


def test_a_single_attribute_already_stored_from_the_fragment_is_refused() -> None:
    proposal = Proposal(
        facts=(
            fact(EntityRef(entity_id=4), "buyer", "Vigy", 10),
            fact(EntityRef(entity_id=4), "buyer", "Vigy", 11),
        )
    )
    stored = {FactSource(4, "buyer", 10), FactSource(4, "title", 11), FactSource(5, "buyer", 11)}
    assert check(proposal, {4: "consultation"}, stored) == [
        "facts[0].attribute: entity 4 already has 'buyer' from fragment 10"
    ]


def test_a_fact_may_target_an_existing_entity_by_id() -> None:
    proposal = Proposal(facts=(fact(EntityRef(entity_id=4), "estimated_amount", 10, unit="HT"),))
    assert check(proposal, {4: "consultation"}) == []
    assert check(proposal) == ["facts[0].entity: entity 4 not found in the project"]


def test_an_existing_entity_needs_no_required_attribute() -> None:
    proposal = Proposal(facts=(fact(EntityRef(entity_id=4), "weight", 40),))
    assert check(proposal, {4: "criterion"}) == []


def test_a_new_entity_missing_a_required_attribute_is_refused() -> None:
    proposal = Proposal(
        entities=(ProposedEntity("crit:C1", "criterion", "Price"),),
        facts=(fact("crit:C1", "weight", 40),),
    )
    assert check(proposal) == [
        "entities[0].attributes: required attribute 'label' has no fact in this call"
    ]


def test_an_undeclared_key_and_an_unknown_entity_type() -> None:
    proposal = Proposal(
        entities=(ProposedEntity("x", "lot", "Lot 1"), ProposedEntity("x", "criterion", " ")),
        facts=(fact("y", "buyer", "Vigy"), fact("x", "number", "1")),
        relations=(ProposedRelation("HAS_LOT", key("cons"), key("x"), 10),),
    )
    assert check(proposal) == [
        "entities[0].type: unknown entity type 'lot' "
        "(allowed: consultation, milestone, criterion, issue)",
        "entities[1].label: label must be a non-empty string",
        "entities[1].key: key 'x' is declared twice",
        "facts[0].entity: unknown key 'y': declare it in entities or give an entity id",
        "relations[0].type: unknown relation type 'HAS_LOT' (allowed: HAS_MILESTONE, "
        "HAS_CRITERION)",
        "relations[0].source: unknown key 'cons': declare it in entities or give an entity id",
    ]


def test_a_relation_to_an_existing_entity_of_the_wrong_type() -> None:
    proposal = Proposal(
        relations=(
            ProposedRelation("HAS_CRITERION", EntityRef(entity_id=1), EntityRef(entity_id=2), 10),
        )
    )
    assert check(proposal, {1: "consultation", 2: "milestone"}) == [
        "relations[0].target: HAS_CRITERION cannot point to 'milestone' (allowed: criterion)"
    ]


def test_the_rejection_lists_one_line_per_error() -> None:
    errors = [
        ProposalError("facts", 2, "value", "bad", ("A", "B")),
        ProposalError("relations", 0, "type", "unknown"),
    ]
    assert str(ProposalRejectedError(errors)) == (
        "Nothing written; fix these lines and call again:\n"
        "facts[2].value: bad (allowed: A, B)\n"
        "relations[0].type: unknown"
    )


def test_normalising_trims_strings_only() -> None:
    proposal = Proposal(
        entities=(CONSULTATION,),
        facts=(fact("cons", "buyer", "  Vigy "), fact("cons", "procedure", "MAPA")),
    )
    normalised = normalise_proposal(PROFILE, proposal, {})
    assert [f.value for f in normalised.facts] == ["Vigy", "MAPA"]


def test_an_entity_ref_has_a_key_or_an_id() -> None:
    with pytest.raises(ValueError, match="either a key or an entity id"):
        EntityRef()
    with pytest.raises(ValueError, match="either a key or an entity id"):
        EntityRef(key="a", entity_id=1)


AT = datetime(2026, 1, 1, tzinfo=UTC)


def stored_fact(
    fact_id: int,
    attribute: str,
    value: RawValue,
    fragment_id: int,
    unit: str | None = None,
    status: FactStatus = FactStatus.PROPOSED,
) -> Fact:
    return Fact(
        fact_id,
        1,
        attribute,
        value,
        unit,
        None,
        fragment_id,
        fragment_id,
        f"doc{fragment_id}.pdf",
        1,
        status,
        AT,
    )


def test_grouping_by_attribute_and_value_gives_the_agreement() -> None:
    facts = [
        stored_fact(1, "reference", "2025-MOE-01", 10),
        stored_fact(2, "duration", 12, 10, "months"),
        stored_fact(3, "reference", "2025-MOE-01", 11),
        stored_fact(4, "duration", 10, 11, "months"),
        stored_fact(5, "buyer", "Vigy", 10),
        stored_fact(6, "duration", 12.0, 12, "months"),
    ]
    reference, duration, buyer = group_facts(facts)
    assert (reference.attribute, reference.agreement) == ("reference", Agreement.CONFIRMED)
    [value] = reference.values
    assert [f.id for f in value.facts] == [1, 3]
    assert duration.agreement is Agreement.CONFLICT
    assert [(v.value, v.unit, [f.id for f in v.facts]) for v in duration.values] == [
        (12, "months", [2, 6]),
        (10, "months", [4]),
    ]
    assert buyer.agreement is Agreement.SINGLE


def test_grouping_tells_units_and_booleans_apart() -> None:
    [amount] = group_facts(
        [stored_fact(1, "a", 150, 10, "HT"), stored_fact(2, "a", 150, 11, "TTC")]
    )
    assert amount.agreement is Agreement.CONFLICT
    [flag] = group_facts([stored_fact(1, "a", True, 10), stored_fact(2, "a", 1, 11)])
    assert len(flag.values) == 2


def test_rejected_facts_are_listed_but_not_counted() -> None:
    rejected = FactStatus.REJECTED
    [duration] = group_facts(
        [stored_fact(1, "d", 12, 10, "months"), stored_fact(2, "d", 10, 11, "months", rejected)]
    )
    assert duration.agreement is Agreement.SINGLE
    assert len(duration.values) == 2
    [gone] = group_facts([stored_fact(1, "d", 12, 10, "months", rejected)])
    assert gone.agreement is None


def test_a_many_attribute_has_no_conflict() -> None:
    [evidence] = group_facts(
        [stored_fact(1, "evidence", "RC", 10), stored_fact(2, "evidence", "AE", 11)], {"evidence"}
    )
    assert evidence.agreement is Agreement.MANY
