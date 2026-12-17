"""The Review page: review of the facts proposed over MCP (spec: ui.md, Review page)."""

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime

import pytest
from conftest import UiWorld
from nicegui import ui
from nicegui.events import GenericEventArguments
from nicegui.testing import User, user_simulation

import factweave.infrastructure.web.facts_page as facts_page
from factweave.domain.documents import DocumentFileName, Fragment, FragmentFilter
from factweave.domain.facts import (
    EntityRef,
    FactStatus,
    Proposal,
    ProposedEntity,
    ProposedFactLine,
    ProposedRelation,
)
from factweave.domain.projects import ProjectName
from factweave.domain.review import ReviewDecision
from factweave.infrastructure.web.facts_page import format_value, highlighted
from factweave.infrastructure.web.i18n import t

pytestmark = pytest.mark.anyio

MakeUi = Callable[..., UiWorld]
DEMO = ProjectName("demo")
NOW = datetime(2026, 12, 13, tzinfo=UTC)
RC = [
    "La commune de Vigy lance une consultation de maîtrise d'oeuvre.",
    "Délai d'exécution :  12 MOIS à compter de l'ordre de service.",
]
CCTP = ["Durée de la mission : 12 mois.", "La mission dure 10 mois."]


@dataclass
class Vigy:
    """Ids of what seed() wrote."""

    entities: dict[str, int]
    fragments: dict[str, list[int]]
    """Fragment ids by file name."""
    documents: dict[str, int]
    run_id: int


def document(world: UiWorld, name: str, texts: list[str]) -> tuple[int, list[int]]:
    (world.root / "demo" / "files").mkdir(parents=True, exist_ok=True)
    added = world.store.add(DEMO, DocumentFileName(name), NOW)
    content = [Fragment(i, text, ("Rules",), (i + 1,), ()) for i, text in enumerate(texts)]
    world.store.complete(DEMO, added.id, content, "{}")
    stored = world.store.fragments(DEMO, added.id, FragmentFilter(), 0, 50)
    return added.id, [s.id for s in stored]


def seed(world: UiWorld) -> Vigy:
    """The Vigy project: two issues, the consultation (execution_duration 12 months in
    rc.pdf and cctp.pdf, 10 months in cctp.pdf), a lot and two criteria."""
    rc_id, rc = document(world, "rc.pdf", RC)
    cctp_id, cctp = document(world, "cctp.pdf", CCTP)

    def fact(
        key: str,
        attribute: str,
        value: object,
        fragment: int,
        unit: str | None = None,
        raw: str | None = None,
    ) -> ProposedFactLine:
        return ProposedFactLine(EntityRef(key=key), attribute, value, fragment, unit, raw)  # type: ignore[arg-type]

    def relation(kind: str, source: str, target: str) -> ProposedRelation:
        return ProposedRelation(kind, EntityRef(key=source), EntityRef(key=target), rc[0])

    proposal = Proposal(
        entities=(
            ProposedEntity("cons", "consultation", "Vigy"),
            ProposedEntity("lot", "lot", "Lot 1"),
            ProposedEntity("price", "criterion", "Price"),
            ProposedEntity("value", "criterion", "Technical value"),
            ProposedEntity("duration", "issue", "Duration mismatch"),
            ProposedEntity("dpgf", "issue", "Missing DPGF"),
        ),
        facts=(
            fact("cons", "buyer", "Commune de Vigy", rc[0], raw="commune de Vigy"),
            fact("cons", "title", "Maîtrise d'oeuvre", rc[0]),
            fact("cons", "execution_duration", 12, rc[1], "months", "12 mois"),
            fact("cons", "execution_duration", 12, cctp[0], "months", "12 mois"),
            fact("cons", "execution_duration", 10, cctp[1], "months", "10 mois"),
            fact("lot", "number", "1", rc[0]),
            fact("lot", "title", "MOE", rc[0]),
            fact("price", "label", "Prix", rc[0]),
            fact("value", "label", "Valeur technique", rc[0]),
            fact("duration", "kind", "contradiction", cctp[1]),
            fact("duration", "summary", "12 or 10 months", cctp[1]),
            fact("duration", "severity", "warning", cctp[1]),
            fact("dpgf", "kind", "missing_document", rc[0]),
            fact("dpgf", "summary", "No DPGF", rc[0]),
            fact("dpgf", "severity", "error", rc[0]),
        ),
        relations=(
            relation("HAS_LOT", "cons", "lot"),
            relation("HAS_CRITERION", "cons", "price"),
            relation("HAS_ISSUE", "cons", "duration"),
        ),
    )
    result = world.propose.execute(DEMO, "tender", proposal)
    return Vigy(
        dict(result.entity_ids),
        {"rc.pdf": rc, "cctp.pdf": cctp},
        {"rc.pdf": rc_id, "cctp.pdf": cctp_id},
        result.run_id,
    )


def fact_ids(world: UiWorld, entity_id: int, attribute: str) -> list[int]:
    entity = world.facts.entity(DEMO, entity_id)
    assert entity is not None
    return [f.id for f in entity.facts if f.attribute == attribute]


def status(world: UiWorld, fact_id: int) -> FactStatus:
    fact = world.facts.fact(DEMO, fact_id)
    assert fact is not None
    return fact.status


def texts(user: User, marker: str) -> list[str]:
    try:
        elements = user.find(marker=marker).elements
    except AssertionError:
        return []
    return [e.text for e in sorted(elements, key=lambda e: e.id) if isinstance(e, ui.label)]


def count(user: User, marker: str) -> int:
    try:
        return len(user.find(marker=marker).elements)
    except AssertionError:
        return 0


def badge(user: User, marker: str) -> str:
    [element] = user.find(marker=marker).elements
    assert isinstance(element, ui.badge)
    return element.text


async def open_facts(user: User) -> None:
    await user.open("/projects/demo/facts")
    await user.should_see(marker="review-title")


async def until(check: Callable[[], bool], _user: User) -> None:
    """Wait for background work (actions run off the event loop) to show."""
    for _ in range(100):
        try:
            if check():
                return
        except AssertionError:  # an element not shown yet
            pass
        await asyncio.sleep(0.02)
    assert check()


async def press(user: User, key: str) -> None:
    [keyboard] = user.find(kind=ui.keyboard).elements
    keyboard._handle_key(  # what the browser sends on a key press
        GenericEventArguments(
            sender=keyboard,
            client=keyboard.client,
            args={
                "action": "keydown",
                "repeat": False,
                "altKey": False,
                "ctrlKey": False,
                "metaKey": False,
                "shiftKey": False,
                "key": key,
                "code": f"Key{key.upper()}",
                "location": 0,
            },
        )
    )
    await asyncio.sleep(0)


GENERIC_MARKERS = {"row", "value", "relation", "entity-card", "finding"}


def selected(user: User) -> list[str]:
    """Markers of the selected row: `fact-<id>`, `relation-<id>` or `entity-<id>` (a
    finding)."""
    rows = [*user.find(marker="row").elements]
    return [
        m
        for row in rows
        if facts_page.SELECTED_FACT in " ".join(row.classes)
        for m in row._markers
        if m not in GENERIC_MARKERS
    ]


def tooltips(user: User, marker: str) -> list[str]:
    """Texts of the tooltips inside the elements with this marker."""
    found = []
    for element in user.find(marker=marker).elements:
        found += [c.text for c in element.descendants() if isinstance(c, ui.tooltip)]
    return found


def select_value(user: User, marker: str, value: object) -> None:
    [element] = user.find(marker=marker).elements
    assert isinstance(element, ui.select)
    element.value = value


def tab_text(user: User, tab: str) -> str:
    [link] = user.find(marker=f"tab-{tab}").elements
    assert isinstance(link, ui.link)
    return link.text


async def test_the_review_tab_counts_what_is_left_to_review(make_ui: MakeUi) -> None:
    world = make_ui()
    vigy = seed(world)
    [buyer] = fact_ids(world, vigy.entities["cons"], "buyer")
    price = vigy.entities["price"]
    async with user_simulation(root=world.shell.render) as user:
        await user.open("/projects/demo")
        assert tab_text(user, "review") == "To review (6)"  # 6 entities, not 15 facts + 3 relations
        assert tab_text(user, "alerts") == "Alerts"  # no open alert: no count
        user.find(marker="tab-review").click()
        await user.should_see(marker="review-title")
        assert user.find(marker="tab-review").elements.pop()._markers.count("tab-current") == 1
        assert texts(user, "reviewed-count") == ["0 of 18 reviewed"]
        user.find(marker=f"validate-fact fact-{buyer}").click()
        await until(lambda: texts(user, "reviewed-count") == ["1 of 18 reviewed"], user)
        assert tab_text(user, "review") == "To review (6)"  # Vigy still has facts to review
        user.find(marker=f"validate-entity entity-{price}").click()
        await until(lambda: tab_text(user, "review") == "To review (5)", user)


async def test_unknown_project(make_ui: MakeUi) -> None:
    world = make_ui()
    async with user_simulation(root=world.shell.render) as user:
        await user.open("/projects/missing/facts")
        await user.should_see("Project missing not found", marker="not-found")


async def test_a_project_without_facts_invites_to_ask_the_assistant(make_ui: MakeUi) -> None:
    world = make_ui()
    (world.root / "demo" / "files").mkdir(parents=True)
    async with user_simulation(root=world.shell.render) as user:
        await open_facts(user)
        await user.should_see(t("review.nothing_yet"), marker="no-entity")
        [link] = user.find(marker="go-overview").elements
        assert isinstance(link, ui.link)
        assert link.props["href"] == "/projects/demo"


async def test_everything_reviewed(make_ui: MakeUi) -> None:
    world = make_ui()
    _, rc = document(world, "rc.pdf", RC)
    result = world.propose.execute(
        DEMO,
        "tender",
        Proposal(
            entities=(ProposedEntity("lot", "lot", "Lot 1"),),
            facts=(
                ProposedFactLine(EntityRef(key="lot"), "number", "1", rc[0]),
                ProposedFactLine(EntityRef(key="lot"), "title", "MOE", rc[0]),
            ),
        ),
    )
    for attribute in ("number", "title"):
        [fact_id] = fact_ids(world, result.entity_ids["lot"], attribute)
        world.review.execute(DEMO, fact_id, ReviewDecision.VALIDATE, None)
    async with user_simulation(root=world.shell.render) as user:
        await open_facts(user)
        await user.should_see("Everything is reviewed.", marker="no-entity")
        await user.should_see(marker="see-alerts")
        user.find(marker="run-checks").click()
        await user.should_see("Checks run: 0 errors, 0 warnings, 0 info")
        select_value(user, "status-filter", "validated")
        await until(lambda: texts(user, "entity-label") == ["Lot 1"], user)


async def test_types_findings_first_with_what_is_left(make_ui: MakeUi) -> None:
    world = make_ui()
    vigy = seed(world)
    async with user_simulation(root=world.shell.render) as user:
        await open_facts(user)
        names = [e.text for e in sorted(user.find(marker="type-name").elements, key=lambda e: e.id)]
        assert names == ["All types", "Findings", "consultation", "lot", "criterion"]
        assert texts(user, "type-count") == [
            "2 to review",
            "1 to review",
            "1 to review",
            "2 to review",
        ]
        assert tooltips(user, "type-issue") == ["issue: 2 proposed / 0 validated / 0 rejected"]
        assert texts(user, "entity-label") == [
            "Missing DPGF",  # error
            "Duration mismatch",  # warning
            "Vigy",
            "Lot 1",
            "Price",
            "Technical value",
        ]
        assert texts(user, "counter") == ["1\u20136 of 6"]
        lot = vigy.entities["lot"]
        user.find(marker=f"reject-entity entity-{lot}").click()
        await user.should_see(marker="confirm-reject")
        user.find(marker="confirm-reject").click()
        await until(lambda: count(user, "type-done") == 1, user)  # lot: nothing left
        assert badge(user, f"entity-status entity-{lot}") == "rejected"
        assert "Lot 1" in texts(user, "entity-label")  # kept on the page
        user.find(marker="type-criterion").click()
        await until(lambda: texts(user, "entity-label") == ["Price", "Technical value"], user)


async def test_names_are_displayed_without_underscores(make_ui: MakeUi) -> None:
    world = make_ui()
    seed(world)
    async with user_simulation(root=world.shell.render) as user:
        await open_facts(user)
        assert "execution duration" in texts(user, "attribute-name")
        [label] = [
            e
            for e in user.find(marker="attribute-name").elements
            if isinstance(e, ui.label) and e.text == "execution duration"
        ]
        assert [c.text for c in label.descendants() if isinstance(c, ui.tooltip)] == [
            "execution_duration"
        ]
        assert "HAS LOT \u2192 Lot 1" in texts(user, "relation-text")


async def test_a_source_reads_file_and_page_and_opens_the_fragment(make_ui: MakeUi) -> None:
    world = make_ui()
    vigy = seed(world)
    [twelve, *_] = fact_ids(world, vigy.entities["cons"], "execution_duration")
    async with user_simulation(root=world.shell.render) as user:
        await open_facts(user)
        [source] = user.find(marker=f"source fact-{twelve}").elements
        assert isinstance(source, ui.button)
        assert source.text == "rc.pdf, p. 2"
        fragment = vigy.fragments["rc.pdf"][1]
        assert tooltips(user, f"source fact-{twelve}") == [
            f"run {vigy.run_id} \u00b7 #{fragment} \u00b7 \u201c12 mois\u201d"
        ]
        user.find(marker=f"source fact-{twelve}").click()
        await user.should_see(marker="source-document")
        assert texts(user, "source-document") == ["rc.pdf"]
        [text] = user.find(marker="source-text").elements
        assert isinstance(text, ui.html)
        # found ignoring case and runs of white space
        assert "<mark>12 MOIS</mark>" in text.content
        assert texts(user, "source-pages") == ["p. 2"]
        assert texts(user, "source-headings") == ["Rules"]
        [link] = user.find(marker="source-link").elements
        assert isinstance(link, ui.link)
        assert link.props["href"] == (
            f"/projects/demo/documents/{vigy.documents['rc.pdf']}?fragment={fragment}"
        )
        user.find(marker="source-link").click()
        await user.should_see(f"#{fragment}", marker="fragment-target")


async def test_no_technical_text_outside_tooltips(make_ui: MakeUi) -> None:
    world = make_ui()
    vigy = seed(world)
    async with user_simulation(root=world.shell.render) as user:
        await open_facts(user)
        shown = [
            e.text
            for e in user.find(marker="entities").elements.pop().descendants()
            if isinstance(e, ui.label | ui.button | ui.badge)
            and not any(isinstance(a, ui.tooltip) for a in e.ancestors())
        ]
        page = " ".join(shown)
        assert f"run {vigy.run_id}" not in page
        assert "#" not in page
        for word in ("single", "confirmed", "many"):
            assert word not in shown


async def test_validate_then_undo_a_value(make_ui: MakeUi) -> None:
    world = make_ui()
    vigy = seed(world)
    [buyer] = fact_ids(world, vigy.entities["cons"], "buyer")
    async with user_simulation(root=world.shell.render) as user:
        await open_facts(user)
        await user.should_not_see(marker=f"row-status fact-{buyer}")
        user.find(marker=f"validate-fact fact-{buyer}").click()
        await until(lambda: count(user, f"undo-fact fact-{buyer}") == 1, user)
        assert status(world, buyer) is FactStatus.VALIDATED
        assert tooltips(user, f"row-status fact-{buyer}") == ["validated"]
        user.find(marker=f"undo-fact fact-{buyer}").click()
        await until(lambda: count(user, f"validate-fact fact-{buyer}") == 1, user)
        assert status(world, buyer) is FactStatus.PROPOSED


async def test_reject_a_value_with_a_note(make_ui: MakeUi) -> None:
    world = make_ui()
    vigy = seed(world)
    [title] = fact_ids(world, vigy.entities["cons"], "title")
    async with user_simulation(root=world.shell.render) as user:
        await open_facts(user)
        user.find(marker=f"reject-fact fact-{title}").click()
        await user.should_see(marker="reject-note")
        user.find(marker="reject-note").type("not the title")
        user.find(marker="confirm-reject").click()
        await until(
            lambda: (
                tooltips(user, f"row-status fact-{title}")
                == ["rejected \u00b7 Note: not the title"]
            ),
            user,
        )
        fact = world.facts.fact(DEMO, title)
        assert fact is not None
        assert (fact.status, fact.review_note) == (FactStatus.REJECTED, "not the title")


async def test_one_row_per_value_and_choosing_a_value_resolves_the_conflict(
    make_ui: MakeUi,
) -> None:
    world = make_ui()
    vigy = seed(world)
    twelve, twelve_too, ten = fact_ids(world, vigy.entities["cons"], "execution_duration")
    async with user_simulation(root=world.shell.render) as user:
        await open_facts(user)
        assert count(user, "conflict") == 1
        await user.should_see("Different values")
        # 12 months twice: one row listing both sources
        assert count(user, f"row value fact-{twelve}") == 1
        assert count(user, f"row value fact-{twelve_too}") == 0
        assert count(user, f"source fact-{twelve_too}") == 1
        user.find(marker=f"choose-value fact-{twelve}").click()
        await until(lambda: count(user, "conflict") == 0, user)
        assert [status(world, i) for i in (twelve, twelve_too, ten)] == [
            FactStatus.VALIDATED,
            FactStatus.VALIDATED,
            FactStatus.REJECTED,
        ]


async def test_rejecting_an_entity_rejects_its_facts_and_relations(make_ui: MakeUi) -> None:
    world = make_ui()
    vigy = seed(world)
    lot = vigy.entities["lot"]
    async with user_simulation(root=world.shell.render) as user:
        await open_facts(user)
        user.find(marker=f"reject-entity entity-{lot}").click()
        await user.should_see(marker="confirm-reject")
        user.find(marker="confirm-reject").click()
        await until(lambda: badge(user, f"entity-status entity-{lot}") == "rejected", user)
    entity = world.facts.entity(DEMO, lot)
    assert entity is not None
    assert {f.status for f in entity.facts} == {FactStatus.REJECTED}
    [has_lot] = world.facts.relations_of(DEMO, lot)
    assert has_lot.status is FactStatus.REJECTED


async def test_validate_all_keeps_the_entity_until_the_page_changes(make_ui: MakeUi) -> None:
    world = make_ui()
    vigy = seed(world)
    price = vigy.entities["price"]
    [has_criterion] = [
        r for r in world.facts.relations_of(DEMO, price) if r.type == "HAS_CRITERION"
    ]
    async with user_simulation(root=world.shell.render) as user:
        await open_facts(user)
        await user.should_not_see(marker=f"entity-status entity-{price}")  # proposed
        user.find(marker=f"validate-entity entity-{price}").click()
        await until(lambda: badge(user, f"entity-status entity-{price}") == "validated", user)
        assert "Price" in texts(user, "entity-label")
        user.find(marker=f"validate-relation relation-{has_criterion.id}").click()
        await until(lambda: count(user, f"undo-relation relation-{has_criterion.id}") == 1, user)
        assert world.facts.relations_of(DEMO, price)[0].status is FactStatus.VALIDATED
        user.find(marker="type-criterion").click()  # the type changes: the list is read again
        await until(lambda: texts(user, "entity-label") == ["Technical value"], user)


async def test_filters_combine_and_more_filters_start_closed(make_ui: MakeUi) -> None:
    world = make_ui()
    vigy = seed(world)
    later = world.propose.execute(
        DEMO,
        "tender",
        Proposal(
            facts=(
                ProposedFactLine(
                    EntityRef(entity_id=vigy.entities["lot"]),
                    "number",
                    "2",
                    vigy.fragments["cctp.pdf"][0],
                ),
            )
        ),
    )
    [buyer] = fact_ids(world, vigy.entities["cons"], "buyer")
    async with user_simulation(root=world.shell.render) as user:
        await open_facts(user)
        [more] = user.find(marker="more-filters").elements
        assert isinstance(more, ui.expansion)
        assert more.value is False
        [show] = user.find(marker="status-filter").elements
        assert isinstance(show, ui.select)
        assert show.value == "proposed"
        assert list(show.options.values()) == ["To review", "Validated", "Rejected", "Everything"]
        user.find(marker=f"validate-fact fact-{buyer}").click()
        await until(lambda: status(world, buyer) is FactStatus.VALIDATED, user)

        select_value(user, "document-filter", vigy.documents["cctp.pdf"])
        await until(
            lambda: texts(user, "entity-label") == ["Duration mismatch", "Vigy", "Lot 1"], user
        )
        select_value(user, "run-filter", later.run_id)
        await until(lambda: texts(user, "entity-label") == ["Lot 1"], user)
        select_value(user, "run-filter", 0)
        user.find(marker="conflict-filter").click()
        await until(lambda: texts(user, "entity-label") == ["Vigy"], user)
        assert texts(user, "attribute-name") == ["execution duration"]
        user.find(marker="conflict-filter").click()
        select_value(user, "document-filter", 0)
        select_value(user, "status-filter", "validated")
        await until(lambda: texts(user, "entity-label") == ["Vigy"], user)
        select_value(user, "status-filter", "")
        user.find(marker="text-filter").type("technical")
        await until(lambda: texts(user, "entity-label") == ["Technical value"], user)
        user.find(marker="text-filter").clear()
        user.find(marker="type-issue").click()
        select_value(user, "document-filter", vigy.documents["rc.pdf"])
        await until(lambda: texts(user, "entity-label") == ["Missing DPGF"], user)


async def test_keys_move_validate_and_reject(make_ui: MakeUi) -> None:
    world = make_ui()
    vigy = seed(world)
    dpgf, duration, cons = (vigy.entities[k] for k in ("dpgf", "duration", "cons"))
    [buyer] = fact_ids(world, cons, "buyer")
    [title] = fact_ids(world, cons, "title")
    async with user_simulation(root=world.shell.render) as user:
        await open_facts(user)
        assert selected(user) == [f"entity-{dpgf}"]  # the first finding
        await press(user, "j")
        assert selected(user) == [f"entity-{duration}"]
        await press(user, "v")  # confirms the finding
        await until(lambda: count(user, f"undo-entity entity-{duration}") == 1, user)
        await press(user, "j")
        assert selected(user) == [f"fact-{buyer}"]
        await press(user, "j")
        await press(user, "r")
        await until(lambda: status(world, title) is FactStatus.REJECTED, user)
        await press(user, "k")
        await press(user, "k")
        assert selected(user) == [f"entity-{duration}"]
        await press(user, "v")
        await user.should_see("Already reviewed: undo it first")
        user.find(marker="keyboard-help").click()
        await user.should_see("Keyboard shortcuts", marker="keyboard-hints")
    duration_entity = world.facts.entity(DEMO, duration)
    assert duration_entity is not None
    assert {f.status for f in duration_entity.facts} == {FactStatus.VALIDATED}
    assert status(world, buyer) is FactStatus.PROPOSED


async def test_a_new_run_shows_the_banner(make_ui: MakeUi, monkeypatch: pytest.MonkeyPatch) -> None:
    assert facts_page.POLL_SECONDS <= 10
    monkeypatch.setattr(facts_page, "POLL_SECONDS", 0.1)
    world = make_ui()
    vigy = seed(world)
    async with user_simulation(root=world.shell.render) as user:
        await open_facts(user)
        await user.should_not_see(t("facts.new_facts"))
        world.propose.execute(
            DEMO,
            "tender",
            Proposal(
                entities=(ProposedEntity("lot2", "lot", "Lot 2"),),
                facts=(
                    ProposedFactLine(
                        EntityRef(key="lot2"), "number", "2", vigy.fragments["rc.pdf"][0]
                    ),
                    ProposedFactLine(
                        EntityRef(key="lot2"), "title", "OPC", vigy.fragments["rc.pdf"][0]
                    ),
                ),
            ),
        )
        await user.should_see(t("facts.new_facts"), retries=50)
        assert "Lot 2" not in texts(user, "entity-label")
        user.find(marker="refresh").click()
        await user.should_see("Lot 2", marker="entity-label")
        await user.should_not_see(t("facts.new_facts"))


ARCHITECTURE = ProjectName("archi")


@dataclass
class Archi:
    issue: int
    server: int
    level: int
    evidence: list[int]
    fragments: list[int]
    documents: int


def seed_architecture(world: UiWorld) -> Archi:
    """An architecture project: an end-of-life finding concerning a server, and a
    service level."""
    (world.root / "archi" / "files").mkdir(parents=True, exist_ok=True)
    added = world.store.add(ARCHITECTURE, DocumentFileName("dat.docx"), NOW)
    texts_ = ["srv-web-01 runs CentOS 7.", "CentOS 7 is out of support.", "Availability 99.9 %."]
    content = [Fragment(i, text, ("Servers",), (i + 1,), ()) for i, text in enumerate(texts_)]
    world.store.complete(ARCHITECTURE, added.id, content, "{}")
    fragments = [
        s.id for s in world.store.fragments(ARCHITECTURE, added.id, FragmentFilter(), 0, 50)
    ]

    def fact(key: str, attribute: str, value: object, fragment: int) -> ProposedFactLine:
        return ProposedFactLine(EntityRef(key=key), attribute, value, fragment)  # type: ignore[arg-type]

    result = world.propose.execute(
        ARCHITECTURE,
        "architecture",
        Proposal(
            entities=(
                ProposedEntity("eol", "issue", "CentOS 7 end of life"),
                ProposedEntity("srv", "server", "srv-web-01"),
                ProposedEntity("sla", "service_level", "Availability"),
            ),
            facts=(
                fact("eol", "kind", "end_of_life", fragments[1]),
                fact("eol", "summary", "srv-web-01 runs an unsupported OS", fragments[0]),
                fact("eol", "severity", "error", fragments[1]),
                fact("eol", "evidence", "srv-web-01 runs CentOS 7", fragments[0]),
                fact("eol", "evidence", "CentOS 7 is out of support", fragments[1]),
                fact("eol", "recommendation", "Upgrade to a supported OS", fragments[1]),
                fact("srv", "hostname", "srv-web-01", fragments[0]),
                fact("sla", "kind", "availability", fragments[2]),
            ),
            relations=(
                ProposedRelation(
                    "CONCERNS_SERVER", EntityRef(key="eol"), EntityRef(key="srv"), fragments[0]
                ),
            ),
        ),
    )
    issue = result.entity_ids["eol"]
    evidence = [
        f.id
        for f in world.facts.entity(ARCHITECTURE, issue).facts  # type: ignore[union-attr]
        if f.attribute == "evidence"
    ]
    return Archi(
        issue,
        result.entity_ids["srv"],
        result.entity_ids["sla"],
        evidence,
        fragments,
        added.id,
    )


async def test_a_finding_card_reads_like_a_finding(make_ui: MakeUi) -> None:
    world = make_ui()
    archi = seed_architecture(world)
    async with user_simulation(root=world.shell.render) as user:
        await user.open("/projects/archi/facts")
        await user.should_see("srv-web-01 runs an unsupported OS", marker="finding-summary")
        [severity] = user.find(marker="finding-severity").elements
        assert isinstance(severity, ui.badge)
        assert (severity.text, severity.props["color"]) == ("error", "negative")
        assert texts(user, "finding-kind") == ["end of life"]
        assert tooltips(user, "finding-kind") == ["end_of_life"]
        assert texts(user, "finding-text") == ["Upgrade to a supported OS"]
        assert texts(user, "evidence-text") == [
            "srv-web-01 runs CentOS 7",
            "CentOS 7 is out of support",
        ]
        sources = [
            {e.text for e in user.find(marker=f"source fact-{i}").elements} for i in archi.evidence
        ]  # once on the card, once in its details
        assert sources == [{"dat.docx, p. 1"}, {"dat.docx, p. 2"}]
        concerns = user.find(marker="concern").elements
        assert [e.text for e in concerns] == ["srv-web-01"]
        assert tooltips(user, "concern") == ["CONCERNS SERVER"]
        # per-fact actions only in the details
        [details] = user.find(marker=f"finding-details entity-{archi.issue}").elements
        assert isinstance(details, ui.expansion)
        assert details.value is False
        names = [e.text for e in sorted(user.find(marker="type-name").elements, key=lambda e: e.id)]
        assert names == ["All types", "Findings", "server", "service level"]
        assert tooltips(user, "type-service_level") == [
            "service_level: 1 proposed / 0 validated / 0 rejected"
        ]
        user.find(marker=f"source fact-{archi.evidence[1]}").click()
        await user.should_see(marker="source-document")
        assert texts(user, "source-pages") == ["p. 2"]


async def test_confirm_reject_and_undo_a_finding(make_ui: MakeUi) -> None:
    world = make_ui()
    archi = seed_architecture(world)
    async with user_simulation(root=world.shell.render) as user:
        await user.open("/projects/archi/facts")
        await user.should_see(marker=f"validate-entity entity-{archi.issue}")
        user.find(marker=f"validate-entity entity-{archi.issue}").click()
        await until(lambda: count(user, f"undo-entity entity-{archi.issue}") == 1, user)
        issue = world.facts.entity(ARCHITECTURE, archi.issue)
        assert issue is not None
        assert {f.status for f in issue.facts} == {FactStatus.VALIDATED}
        [concerns] = world.facts.relations_of(ARCHITECTURE, archi.issue)
        assert concerns.status is FactStatus.VALIDATED
        assert badge(user, f"entity-status entity-{archi.issue}") == "validated"

        user.find(marker=f"undo-entity entity-{archi.issue}").click()
        await until(lambda: count(user, f"reject-entity entity-{archi.issue}") == 1, user)
        assert world.facts.relations_of(ARCHITECTURE, archi.issue)[0].status is (
            FactStatus.PROPOSED
        )
        user.find(marker=f"reject-entity entity-{archi.issue}").click()
        await user.should_see(marker="reject-note")
        user.find(marker="reject-note").type("supported until 2027")
        user.find(marker="confirm-reject").click()
        await until(lambda: badge(user, f"entity-status entity-{archi.issue}") == "rejected", user)
        issue = world.facts.entity(ARCHITECTURE, archi.issue)
        assert issue is not None
        assert issue.entity.status is FactStatus.REJECTED
        # Show details: today's per-fact actions
        [evidence, *_] = archi.evidence
        assert count(user, f"undo-fact fact-{evidence}") == 1
        user.find(marker=f"undo-fact fact-{evidence}").click()
        await until(lambda: status_of(world, evidence) is FactStatus.PROPOSED, user)


def status_of(world: UiWorld, fact_id: int) -> FactStatus:
    fact = world.facts.fact(ARCHITECTURE, fact_id)
    assert fact is not None
    return fact.status


def test_highlighted() -> None:
    assert highlighted("a <b> 12  mois", "12 MOIS") == ("a &lt;b&gt; <mark>12  mois</mark>", True)
    assert highlighted("a <b>", "nothing") == ("a &lt;b&gt;", False)
    assert highlighted("text", None) == ("text", False)


def test_format_value() -> None:
    assert format_value(12.0, "months") == "12 months"
    assert format_value(True, None) == "true"
    assert format_value(["71000000"], None) == "71000000"
    assert format_value("MAPA", None) == "MAPA"
