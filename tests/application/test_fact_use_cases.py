"""ProposeFacts and ListFacts with in-memory ports."""

from dataclasses import replace

import pytest
from fakes import (
    FIXED_NOW,
    FixedClock,
    InMemoryFactStore,
    InMemoryProfileRepository,
    sample_profile,
)

from factweave.application.facts import (
    ClientInfo,
    ListFacts,
    ProposeFacts,
    parse_status,
)
from factweave.application.reading import InvalidArgumentError
from factweave.domain.facts import (
    Agreement,
    EntityRef,
    FactFilter,
    FactStatus,
    ProfileBinding,
    ProfileMismatchError,
    ProfileVersionError,
    ProjectUnboundError,
    Proposal,
    ProposalRejectedError,
    ProposedEntity,
    ProposedFactLine,
    ProposedRelation,
    RunInfo,
)
from factweave.domain.profiles import ProfileNotFoundError
from factweave.domain.projects import ProjectName

DEMO = ProjectName("demo")
PROFILES = InMemoryProfileRepository(sample_profile(), sample_profile("audit", "Audits."))


def line(
    entity: str | int, attribute: str, value: object, fragment_id: int = 1
) -> ProposedFactLine:
    ref = EntityRef(key=entity) if isinstance(entity, str) else EntityRef(entity_id=entity)
    return ProposedFactLine(ref, attribute, value, fragment_id)  # type: ignore[arg-type]


VIGY = Proposal(
    entities=(
        ProposedEntity("cons", "consultation", "Vigy"),
        ProposedEntity("deadline", "milestone", "Submission deadline"),
    ),
    facts=(
        line("cons", "buyer", " Commune de Vigy "),
        line("cons", "title", "Maîtrise d'oeuvre"),
        line("cons", "procedure", "MAPA"),
        line("deadline", "kind", "submission_deadline", 2),
        line("deadline", "at", "2025-04-15T17:00:00+02:00", 2),
    ),
    relations=(
        ProposedRelation("HAS_MILESTONE", EntityRef(key="cons"), EntityRef(key="deadline"), 2),
    ),
)


@pytest.fixture
def store() -> InMemoryFactStore:
    return InMemoryFactStore(fragments={1, 2})


def propose(store: InMemoryFactStore) -> ProposeFacts:
    return ProposeFacts(PROFILES, store, FixedClock())


def test_a_valid_proposal_is_written_as_one_run(store: InMemoryFactStore) -> None:
    result = propose(store).execute(DEMO, "tender", VIGY, ClientInfo("claude", "1.0"), "first")
    assert result.run_id == 1
    assert set(result.entity_ids) == {"cons", "deadline"}
    assert store.runs_written == [(DEMO, RunInfo(FIXED_NOW, "claude", "1.0", "first"))]
    assert store.bindings[DEMO] == ProfileBinding("tender", 1)
    [consultation, milestone] = store.stored[DEMO]
    assert consultation.facts[0].value == "Commune de Vigy"  # normalised
    assert [r.type for r in consultation.relations] == ["HAS_MILESTONE"]
    assert consultation.relations[0].target_id == result.entity_ids["deadline"]
    assert {f.status for item in store.stored[DEMO] for f in item.facts} == {FactStatus.PROPOSED}
    assert len(milestone.facts) == 2


def test_a_bad_proposal_writes_nothing_and_lists_every_error(store: InMemoryFactStore) -> None:
    bad = Proposal(
        VIGY.entities, (*VIGY.facts[:2], line("cons", "procedure", "AO"), *VIGY.facts[3:])
    )
    with pytest.raises(ProposalRejectedError) as raised:
        propose(store).execute(DEMO, "tender", bad)
    assert [str(e) for e in raised.value.errors] == [
        "facts[2].value: 'AO' is not in vocabulary procedure (allowed: MAPA, OPEN_TENDER, OTHER)"
    ]
    assert store.runs_written == []
    assert DEMO not in store.bindings


def test_a_fact_may_target_an_entity_of_an_earlier_run(store: InMemoryFactStore) -> None:
    first = propose(store).execute(DEMO, "tender", VIGY)
    later = Proposal(facts=(line(first.entity_ids["cons"], "is_split_into_lots", False),))
    assert propose(store).execute(DEMO, "tender", later).run_id == 2
    assert [f.attribute for f in store.stored[DEMO][0].facts][-1] == "is_split_into_lots"


def test_a_project_bound_to_a_profile_refuses_another(store: InMemoryFactStore) -> None:
    propose(store).execute(DEMO, "tender", VIGY)
    with pytest.raises(ProfileMismatchError, match="Project demo uses profile tender"):
        propose(store).execute(DEMO, "audit", VIGY)
    assert len(store.runs_written) == 1


def test_without_profile_the_project_profile_is_used(store: InMemoryFactStore) -> None:
    store.bind_profile(DEMO, ProfileBinding("audit", 1))
    propose(store).execute(DEMO, None, VIGY)
    assert store.bound_profile(DEMO) == ProfileBinding("audit", 1)
    assert len(store.runs_written) == 1


def test_a_named_profile_must_be_the_project_profile(store: InMemoryFactStore) -> None:
    store.bind_profile(DEMO, ProfileBinding("audit", 1))
    with pytest.raises(ProfileMismatchError, match="Project demo uses profile audit"):
        propose(store).execute(DEMO, "tender", VIGY)
    assert store.runs_written == []


def test_an_unbound_project_needs_a_profile(store: InMemoryFactStore) -> None:
    with pytest.raises(
        ProjectUnboundError,
        match="Project demo has no profile: choose one in the UI or pass profile",
    ):
        propose(store).execute(DEMO, None, VIGY)
    assert store.runs_written == []
    assert store.bindings == {}


def test_an_unknown_profile(store: InMemoryFactStore) -> None:
    with pytest.raises(ProfileNotFoundError, match="Profile nope not found"):
        propose(store).execute(DEMO, "nope", VIGY)


@pytest.mark.parametrize("count", [0, 501])
def test_a_proposal_holds_1_to_500_lines(store: InMemoryFactStore, count: int) -> None:
    facts = tuple(line(1, "buyer", "x") for _ in range(count))
    with pytest.raises(InvalidArgumentError, match=f"must hold 1 to 500 lines.*got {count}"):
        propose(store).execute(DEMO, "tender", Proposal(facts=facts))


def test_500_lines_are_accepted_for_checking(store: InMemoryFactStore) -> None:
    facts = tuple(line("cons", "cpv_codes", ["x"]) for _ in range(498))
    with pytest.raises(ProposalRejectedError):  # past the size check: the lines are checked
        propose(store).execute(DEMO, "tender", Proposal(VIGY.entities[:1], facts + VIGY.facts[:1]))


def test_list_facts_filters_and_paginates(store: InMemoryFactStore) -> None:
    propose(store).execute(DEMO, "tender", VIGY)
    list_facts = ListFacts(store, PROFILES)
    page = list_facts.execute(DEMO, FactFilter(), 0, 1)
    assert (len(page.entities), page.total, page.next_offset) == (1, 2, 1)
    assert list_facts.execute(DEMO, FactFilter(), 1, 1).next_offset is None
    [milestone] = list_facts.execute(DEMO, FactFilter(entity_type="milestone")).entities
    assert milestone.entity.label == "Submission deadline"
    [only] = list_facts.execute(DEMO, FactFilter(attribute="buyer")).entities
    assert [group.attribute for group in only.attributes] == ["buyer"]
    assert list_facts.execute(DEMO, FactFilter(status=FactStatus.VALIDATED)).total == 0


def test_a_single_attribute_takes_one_fact_per_fragment_across_calls(
    store: InMemoryFactStore,
) -> None:
    cons = propose(store).execute(DEMO, "tender", VIGY).entity_ids["cons"]
    again = Proposal(facts=(line(cons, "buyer", "Mairie de Vigy", 1),))
    with pytest.raises(ProposalRejectedError) as raised:
        propose(store).execute(DEMO, "tender", again)
    assert [str(e) for e in raised.value.errors] == [
        f"facts[0].attribute: entity {cons} already has 'buyer' from fragment 1"
    ]
    assert len(store.runs_written) == 1
    from_another = Proposal(facts=(line(cons, "buyer", "Mairie de Vigy", 2),))
    assert propose(store).execute(DEMO, "tender", from_another).run_id == 2


def test_a_rejected_fact_frees_its_fragment(store: InMemoryFactStore) -> None:
    cons = propose(store).execute(DEMO, "tender", VIGY).entity_ids["cons"]
    [buyer] = [f for f in store.stored[DEMO][0].facts if f.attribute == "buyer"]
    again = Proposal(facts=(line(cons, "buyer", "Mairie de Vigy", 1),))
    with pytest.raises(ProposalRejectedError):
        propose(store).execute(DEMO, "tender", again)
    store.set_fact_status(DEMO, buyer.id, FactStatus.REJECTED)  # what the UI will do
    assert propose(store).execute(DEMO, "tender", again).run_id == 2


def test_a_project_bound_to_an_older_version_is_bound_to_the_newer(
    store: InMemoryFactStore,
) -> None:
    propose(store).execute(DEMO, "tender", VIGY)
    assert store.bindings[DEMO] == ProfileBinding("tender", 1)
    newer = InMemoryProfileRepository(replace(sample_profile(), version=3))
    ProposeFacts(newer, store, FixedClock()).execute(DEMO, "tender", VIGY)
    assert store.bindings[DEMO] == ProfileBinding("tender", 3)
    with pytest.raises(
        ProfileVersionError, match="Project demo uses profile tender v3; core has v1"
    ):
        propose(store).execute(DEMO, "tender", VIGY)
    assert len(store.runs_written) == 2


def test_list_facts_groups_the_facts_of_an_attribute(store: InMemoryFactStore) -> None:
    cons = propose(store).execute(DEMO, "tender", VIGY).entity_ids["cons"]
    more = Proposal(
        facts=(
            line(cons, "buyer", "Commune de Vigy", 2),
            line(cons, "cpv_codes", ["71000000"], 1),
            line(cons, "cpv_codes", ["71200000"], 2),
        )
    )
    propose(store).execute(DEMO, "tender", more)
    [consultation] = ListFacts(store, PROFILES).execute(DEMO, FactFilter("consultation")).entities
    groups = {group.attribute: group for group in consultation.attributes}
    assert groups["buyer"].agreement is Agreement.CONFIRMED
    assert [f.fragment_id for f in groups["buyer"].values[0].facts] == [1, 2]
    assert groups["title"].agreement is Agreement.SINGLE
    assert groups["cpv_codes"].agreement is Agreement.MANY  # many: true in the profile


def test_list_facts_checks_its_page(store: InMemoryFactStore) -> None:
    with pytest.raises(InvalidArgumentError, match="limit: must be between 1 and 50, got 51"):
        ListFacts(store, PROFILES).execute(DEMO, FactFilter(), 0, 51)


def test_parse_status() -> None:
    assert parse_status(None) is None
    assert parse_status("rejected") is FactStatus.REJECTED
    with pytest.raises(InvalidArgumentError, match="status: must be one of proposed, validated"):
        parse_status("done")
