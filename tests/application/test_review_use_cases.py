"""Review use cases, ListFacts filters and the facts overview, with in-memory ports."""

import pytest
from fakes import (
    FIXED_NOW,
    FixedClock,
    InMemoryFactStore,
    InMemoryProfileRepository,
    sample_profile,
)

from factweave.application.facts import (
    EntityOrder,
    ListFacts,
    ProposeFacts,
    ReadFactsOverview,
    TypeCounts,
)
from factweave.application.locks import ProjectLocks
from factweave.application.review import (
    EntityDecision,
    ResolveConflict,
    ReviewEntity,
    ReviewFact,
    ReviewRelation,
)
from factweave.domain.facts import (
    Agreement,
    EntityRef,
    FactFilter,
    FactStatus,
    Proposal,
    ProposedEntity,
    ProposedFactLine,
    ProposedRelation,
)
from factweave.domain.projects import ProjectName
from factweave.domain.review import (
    EntityNotFoundError,
    FactNotFoundError,
    RelationNotFoundError,
    ReviewDecision,
    ReviewNotAllowedError,
)

DEMO = ProjectName("demo")
PROFILES = InMemoryProfileRepository(sample_profile())
P, V, R = FactStatus.PROPOSED, FactStatus.VALIDATED, FactStatus.REJECTED


def line(
    entity: str | int,
    attribute: str,
    value: object,
    fragment_id: int = 1,
    unit: str | None = None,
) -> ProposedFactLine:
    ref = EntityRef(key=entity) if isinstance(entity, str) else EntityRef(entity_id=entity)
    return ProposedFactLine(ref, attribute, value, fragment_id, unit)  # type: ignore[arg-type]


# offer_validity: 12 months in fragments 1 and 2, 10 months in fragment 3: a conflict.
VIGY = Proposal(
    entities=(
        ProposedEntity("cons", "consultation", "Vigy"),
        ProposedEntity("lot", "lot", "Lot 1"),
    ),
    facts=(
        line("cons", "buyer", "Commune de Vigy"),
        line("cons", "title", "Maîtrise d'oeuvre"),
        line("cons", "offer_validity", 12, 1, "months"),
        line("cons", "offer_validity", 12, 2, "months"),
        line("cons", "offer_validity", 10, 3, "months"),
        line("lot", "number", "1", 2),
    ),
    relations=(ProposedRelation("HAS_LOT", EntityRef(key="cons"), EntityRef(key="lot"), 2),),
)


class World:
    def __init__(self) -> None:
        self.store = InMemoryFactStore(fragments={1, 2, 3}, documents={3: "cctp.pdf"})
        self.store.document_ids = {3: 2}
        locks = ProjectLocks()
        self.propose = ProposeFacts(PROFILES, self.store, FixedClock(), locks)
        self.review_fact = ReviewFact(self.store, FixedClock(), locks)
        self.resolve = ResolveConflict(self.store, PROFILES, FixedClock(), locks)
        self.review_entity = ReviewEntity(self.store, FixedClock(), locks)
        self.review_relation = ReviewRelation(self.store, FixedClock(), locks)
        self.list_facts = ListFacts(self.store, PROFILES)
        self.overview = ReadFactsOverview(self.store, PROFILES)
        self.ids = self.propose.execute(DEMO, "tender", VIGY).entity_ids

    def facts(self, key: str, attribute: str | None = None) -> list[tuple[int, object, FactStatus]]:
        item = self.store.entity(DEMO, self.ids[key])
        assert item is not None
        return [
            (f.id, f.value, f.status)
            for f in item.facts
            if attribute is None or f.attribute == attribute
        ]

    def fact_id(self, key: str, attribute: str, index: int = 0) -> int:
        return self.facts(key, attribute)[index][0]

    def entity_status(self, key: str) -> FactStatus:
        item = self.store.entity(DEMO, self.ids[key])
        assert item is not None
        return item.entity.status


@pytest.fixture
def world() -> World:
    return World()


def test_validate_then_undo_brings_a_fact_back_to_proposed(world: World) -> None:
    fact_id = world.fact_id("cons", "buyer")
    assert world.review_fact.execute(DEMO, fact_id, ReviewDecision.VALIDATE) is V
    fact = world.store.fact(DEMO, fact_id)
    assert fact is not None
    assert (fact.status, fact.reviewed_at) == (V, FIXED_NOW)
    assert world.review_fact.execute(DEMO, fact_id, ReviewDecision.UNDO) is P
    fact = world.store.fact(DEMO, fact_id)
    assert fact is not None
    assert (fact.status, fact.review_note) == (P, None)


def test_reject_keeps_the_note_and_the_fact(world: World) -> None:
    fact_id = world.fact_id("cons", "title")
    world.review_fact.execute(DEMO, fact_id, ReviewDecision.REJECT, "  wrong page ")
    fact = world.store.fact(DEMO, fact_id)
    assert fact is not None
    assert (fact.status, fact.review_note, fact.reviewed_at) == (R, "wrong page", FIXED_NOW)


def test_a_reviewed_fact_must_be_undone_first(world: World) -> None:
    fact_id = world.fact_id("cons", "buyer")
    world.review_fact.execute(DEMO, fact_id, ReviewDecision.VALIDATE)
    with pytest.raises(ReviewNotAllowedError, match=f"Fact {fact_id} is validated: undo"):
        world.review_fact.execute(DEMO, fact_id, ReviewDecision.REJECT)
    with pytest.raises(FactNotFoundError, match="Fact 999 not found"):
        world.review_fact.execute(DEMO, 999, ReviewDecision.VALIDATE)


def test_the_entity_is_validated_once_no_fact_is_proposed(world: World) -> None:
    [(lot_fact, _, _)] = world.facts("lot")
    world.review_fact.execute(DEMO, lot_fact, ReviewDecision.VALIDATE)
    assert world.entity_status("lot") is V
    world.review_fact.execute(DEMO, lot_fact, ReviewDecision.UNDO)
    assert world.entity_status("lot") is P
    world.review_fact.execute(DEMO, lot_fact, ReviewDecision.REJECT)
    assert world.entity_status("lot") is P  # no validated fact


def test_a_new_fact_on_a_validated_entity_makes_it_proposed_again(world: World) -> None:
    world.review_entity.execute(DEMO, world.ids["lot"], EntityDecision.VALIDATE)
    assert world.entity_status("lot") is V
    world.propose.execute(
        DEMO, "tender", Proposal(facts=(line(world.ids["lot"], "number", "1", 1),))
    )
    assert world.entity_status("lot") is P


def test_choosing_a_value_resolves_the_conflict_in_one_step(world: World) -> None:
    def agreement() -> Agreement | None:
        [cons] = world.list_facts.execute(DEMO, FactFilter(attribute="offer_validity")).entities
        return cons.attributes[0].agreement

    assert agreement() is Agreement.CONFLICT
    world.resolve.execute(DEMO, world.fact_id("cons", "offer_validity", 1))
    assert [(v, s) for _, v, s in world.facts("cons", "offer_validity")] == [
        (12, V),
        (12, V),
        (10, R),
    ]
    assert agreement() is Agreement.CONFIRMED


def test_only_an_attribute_in_conflict_can_be_resolved(world: World) -> None:
    with pytest.raises(
        ReviewNotAllowedError, match=r"Attribute buyer of entity .* not in conflict"
    ):
        world.resolve.execute(DEMO, world.fact_id("cons", "buyer"))
    ten = world.fact_id("cons", "offer_validity", 2)
    world.review_fact.execute(DEMO, ten, ReviewDecision.REJECT)
    with pytest.raises(ReviewNotAllowedError, match=f"Fact {ten} is rejected"):
        world.resolve.execute(DEMO, ten)


def test_rejecting_an_entity_rejects_its_facts_and_relations(world: World) -> None:
    world.review_entity.execute(DEMO, world.ids["lot"], EntityDecision.REJECT, "not a lot")
    assert world.entity_status("lot") is R
    assert {s for _, _, s in world.facts("lot")} == {R}
    [relation] = world.store.relations_of(DEMO, world.ids["lot"])  # it is the target
    assert (relation.status, relation.review_note) == (R, "not a lot")
    assert {s for _, _, s in world.facts("cons")} == {P}  # the other entity is untouched
    with pytest.raises(ReviewNotAllowedError, match="is rejected: undo one of its facts"):
        world.review_entity.execute(DEMO, world.ids["lot"], EntityDecision.VALIDATE)
    [(lot_fact, _, _)] = world.facts("lot")
    world.review_fact.execute(DEMO, lot_fact, ReviewDecision.UNDO)
    assert world.entity_status("lot") is P


def test_validate_all_validates_the_proposed_facts_only(world: World) -> None:
    title = world.fact_id("cons", "title")
    world.review_fact.execute(DEMO, title, ReviewDecision.REJECT)
    world.review_entity.execute(DEMO, world.ids["cons"], EntityDecision.VALIDATE)
    statuses = {fact_id: status for fact_id, _, status in world.facts("cons")}
    assert statuses.pop(title) is R
    assert set(statuses.values()) == {V}
    assert world.entity_status("cons") is V
    with pytest.raises(EntityNotFoundError, match="Entity 999 not found"):
        world.review_entity.execute(DEMO, 999, EntityDecision.VALIDATE)


def test_review_a_relation(world: World) -> None:
    [relation] = world.store.relations_of(DEMO, world.ids["cons"])
    assert world.review_relation.execute(DEMO, relation.id, ReviewDecision.REJECT, "no") is R
    assert world.review_relation.execute(DEMO, relation.id, ReviewDecision.UNDO) is P
    assert world.review_relation.execute(DEMO, relation.id, ReviewDecision.VALIDATE) is V
    with pytest.raises(RelationNotFoundError):
        world.review_relation.execute(DEMO, 999, ReviewDecision.VALIDATE)


def test_filters_combine(world: World) -> None:
    second = world.propose.execute(
        DEMO,
        "tender",
        Proposal(
            entities=(ProposedEntity("lot2", "lot", "Lot 2"),),
            facts=(line("lot2", "number", "2", 3),),
        ),
    )

    def ids(**filters: object) -> list[int]:
        page = world.list_facts.execute(DEMO, FactFilter(**filters))  # type: ignore[arg-type]
        return [item.entity.id for item in page.entities]

    cons, lot, lot2 = world.ids["cons"], world.ids["lot"], second.entity_ids["lot2"]
    assert ids(entity_type="lot") == [lot, lot2]
    assert ids(run_id=second.run_id) == [lot2]
    assert ids(document_id=2) == [cons, lot2]
    assert ids(entity_type="lot", document_id=2) == [lot2]
    assert ids(text="vigy") == [cons]
    assert ids(text="lot") == [lot, lot2]
    assert ids(conflict_only=True) == [cons]
    world.review_fact.execute(DEMO, world.fact_id("lot", "number"), ReviewDecision.VALIDATE)
    assert ids(entity_type="lot", status=V) == [lot]
    assert ids(entity_type="lot", status=V, run_id=second.run_id) == []
    [conflict] = world.list_facts.execute(DEMO, FactFilter(conflict_only=True)).entities
    assert [a.attribute for a in conflict.attributes] == ["offer_validity"]


def test_review_order_and_pagination_in_memory(world: World) -> None:
    world.propose.execute(
        DEMO,
        "tender",
        Proposal(
            entities=(ProposedEntity("crit", "criterion", "Price"),),
            facts=(line("crit", "weight", 40),),
        ),
    )
    page = world.list_facts.execute(DEMO, FactFilter(), 0, 2, EntityOrder.REVIEW)
    assert [i.entity.type for i in page.entities] == ["consultation", "lot"]
    assert (page.total, page.next_offset) == (3, 2)
    last = world.list_facts.execute(DEMO, FactFilter(), 2, 2, EntityOrder.REVIEW)
    assert ([i.entity.type for i in last.entities], last.next_offset) == (["criterion"], None)


def test_overview_counts_entities_by_type_and_status(world: World) -> None:
    world.review_entity.execute(DEMO, world.ids["lot"], EntityDecision.REJECT)
    overview = world.overview.execute(DEMO)
    assert overview.types == (
        TypeCounts("consultation", proposed=1),
        TypeCounts("lot", rejected=1),
    )
    assert overview.latest_run_id == 1
    assert world.overview.execute(ProjectName("empty")).latest_run_id is None
