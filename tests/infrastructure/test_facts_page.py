"""The Facts page: review of the facts proposed over MCP (spec: ui.md, Facts page)."""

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
    await user.should_see("Facts of demo")


async def until(check: Callable[[], bool], _user: User) -> None:
    """Wait for background work (actions run off the event loop) to show."""
    for _ in range(100):
        if check():
            return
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


def selected(user: User) -> list[str]:
    rows = user.find(marker="fact").elements
    return [
        m
        for row in rows
        if facts_page.SELECTED_FACT in " ".join(row.classes)
        for m in row._markers
        if m != "fact"
    ]


async def test_the_project_page_links_to_the_facts_page(make_ui: MakeUi) -> None:
    world = make_ui()
    seed(world)
    async with user_simulation(root=world.shell.render) as user:
        await user.open("/projects/demo")
        user.find(marker="facts-link").click()
        await user.should_see("Facts of demo")


async def test_unknown_project(make_ui: MakeUi) -> None:
    world = make_ui()
    async with user_simulation(root=world.shell.render) as user:
        await user.open("/projects/missing/facts")
        await user.should_see("Project missing not found", marker="not-found")


async def test_a_project_without_facts(make_ui: MakeUi) -> None:
    world = make_ui()
    (world.root / "demo" / "files").mkdir(parents=True)
    async with user_simulation(root=world.shell.render) as user:
        await open_facts(user)
        await user.should_see(t("facts.empty"), marker="no-entity")


async def test_entities_by_type_with_counts_issues_first_by_severity(make_ui: MakeUi) -> None:
    world = make_ui()
    vigy = seed(world)
    async with user_simulation(root=world.shell.render) as user:
        await open_facts(user)
        assert [
            e.text for e in sorted(user.find(marker="type-entry").elements, key=lambda e: e.id)
        ] == [
            "issue · 2 / 0 / 0",
            "consultation · 1 / 0 / 0",
            "lot · 1 / 0 / 0",
            "criterion · 2 / 0 / 0",
        ]
        assert texts(user, "entity-label") == [
            "Missing DPGF",  # error
            "Duration mismatch",  # warning
            "Vigy",
            "Lot 1",
            "Price",
            "Technical value",
        ]
        assert texts(user, "counter") == ["1\u20136 of 6"]
        user.find(marker="reject-entity entity-" + str(vigy.entities["lot"])).click()
        await user.should_see(marker="confirm-reject")
        user.find(marker="confirm-reject").click()
        await until(
            lambda: "lot · 0 / 0 / 1" in [e.text for e in user.find(marker="type-entry").elements],
            user,
        )
        user.find(content="criterion · 2 / 0 / 0").click()
        await until(lambda: texts(user, "entity-label") == ["Price", "Technical value"], user)


async def test_a_source_shows_the_fragment_with_the_raw_text_highlighted(
    make_ui: MakeUi,
) -> None:
    world = make_ui()
    vigy = seed(world)
    [twelve, *_] = fact_ids(world, vigy.entities["cons"], "execution_duration")
    async with user_simulation(root=world.shell.render) as user:
        await open_facts(user)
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
        fragment = vigy.fragments["rc.pdf"][1]
        assert link.props["href"] == (
            f"/projects/demo/documents/{vigy.documents['rc.pdf']}?fragment={fragment}"
        )
        user.find(marker="source-link").click()
        await user.should_see(f"#{fragment}", marker="fragment-target")


async def test_validate_then_undo_a_fact(make_ui: MakeUi) -> None:
    world = make_ui()
    vigy = seed(world)
    [buyer] = fact_ids(world, vigy.entities["cons"], "buyer")
    async with user_simulation(root=world.shell.render) as user:
        await open_facts(user)
        user.find(marker=f"validate-fact fact-{buyer}").click()
        await until(lambda: badge(user, f"fact-status fact-{buyer}") == "validated", user)
        assert status(world, buyer) is FactStatus.VALIDATED
        user.find(marker=f"undo-fact fact-{buyer}").click()
        await until(lambda: badge(user, f"fact-status fact-{buyer}") == "proposed", user)
        assert status(world, buyer) is FactStatus.PROPOSED


async def test_reject_a_fact_with_a_note(make_ui: MakeUi) -> None:
    world = make_ui()
    vigy = seed(world)
    [title] = fact_ids(world, vigy.entities["cons"], "title")
    async with user_simulation(root=world.shell.render) as user:
        await open_facts(user)
        user.find(marker=f"reject-fact fact-{title}").click()
        await user.should_see(marker="reject-note")
        user.find(marker="reject-note").type("not the title")
        user.find(marker="confirm-reject").click()
        await until(lambda: "Note: not the title" in texts(user, "review-note"), user)
        fact = world.facts.fact(DEMO, title)
        assert fact is not None
        assert (fact.status, fact.review_note) == (FactStatus.REJECTED, "not the title")


async def test_choosing_a_value_resolves_the_conflict(make_ui: MakeUi) -> None:
    world = make_ui()
    vigy = seed(world)
    twelve, twelve_too, ten = fact_ids(world, vigy.entities["cons"], "execution_duration")
    async with user_simulation(root=world.shell.render) as user:
        await open_facts(user)
        assert count(user, "agreement-conflict") == 1
        user.find(marker=f"choose-value fact-{twelve}").click()
        await until(lambda: count(user, "agreement-conflict") == 0, user)
        assert [status(world, i) for i in (twelve, twelve_too, ten)] == [
            FactStatus.VALIDATED,
            FactStatus.VALIDATED,
            FactStatus.REJECTED,
        ]
        assert count(user, "agreement-confirmed") == 1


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


async def test_validate_all_and_review_a_relation(make_ui: MakeUi) -> None:
    world = make_ui()
    vigy = seed(world)
    price = vigy.entities["price"]
    [has_criterion] = [
        r for r in world.facts.relations_of(DEMO, price) if r.type == "HAS_CRITERION"
    ]
    async with user_simulation(root=world.shell.render) as user:
        await open_facts(user)
        user.find(marker=f"validate-entity entity-{price}").click()
        await until(lambda: badge(user, f"entity-status entity-{price}") == "validated", user)
        user.find(marker=f"validate-relation relation-{has_criterion.id}").click()
        await until(
            lambda: badge(user, f"relation-status relation-{has_criterion.id}") == "validated",
            user,
        )
        assert texts(user, "relation-text").count("HAS_CRITERION → Price") == 1


async def test_filters_combine(make_ui: MakeUi) -> None:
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
        user.find(marker=f"validate-fact fact-{buyer}").click()
        await until(lambda: badge(user, f"fact-status fact-{buyer}") == "validated", user)

        def select(marker: str, value: object) -> None:
            [element] = user.find(marker=marker).elements
            assert isinstance(element, ui.select)
            element.value = value

        select("document-filter", vigy.documents["cctp.pdf"])
        await until(
            lambda: texts(user, "entity-label") == ["Duration mismatch", "Vigy", "Lot 1"], user
        )
        select("run-filter", later.run_id)
        await until(lambda: texts(user, "entity-label") == ["Lot 1"], user)
        select("run-filter", 0)
        user.find(marker="conflict-filter").click()
        await until(lambda: texts(user, "entity-label") == ["Vigy"], user)
        assert texts(user, "attribute-name") == ["execution_duration"]
        user.find(marker="conflict-filter").click()
        select("document-filter", 0)
        select("status-filter", "validated")
        await until(lambda: texts(user, "entity-label") == ["Vigy"], user)
        select("status-filter", "")
        user.find(marker="text-filter").type("technical")
        await until(lambda: texts(user, "entity-label") == ["Technical value"], user)
        user.find(marker="text-filter").clear()
        user.find(content="issue · 2 / 0 / 0").click()
        select("document-filter", vigy.documents["rc.pdf"])
        await until(lambda: texts(user, "entity-label") == ["Missing DPGF"], user)


async def test_keys_move_validate_and_reject(make_ui: MakeUi) -> None:
    world = make_ui()
    vigy = seed(world)
    dpgf = vigy.entities["dpgf"]
    kind, summary, severity = (
        fact_ids(world, dpgf, name)[0] for name in ("kind", "summary", "severity")
    )
    async with user_simulation(root=world.shell.render) as user:
        await open_facts(user)
        assert selected(user) == [f"fact-{kind}"]  # the first fact shown
        await press(user, "j")
        assert selected(user) == [f"fact-{summary}"]
        await press(user, "v")
        await until(lambda: badge(user, f"fact-status fact-{summary}") == "validated", user)
        await press(user, "j")
        await press(user, "r")
        await until(lambda: badge(user, f"fact-status fact-{severity}") == "rejected", user)
        await press(user, "k")
        await press(user, "k")
        assert selected(user) == [f"fact-{kind}"]
    assert [status(world, i) for i in (kind, summary, severity)] == [
        FactStatus.PROPOSED,
        FactStatus.VALIDATED,
        FactStatus.REJECTED,
    ]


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


def test_highlighted() -> None:
    assert highlighted("a <b> 12  mois", "12 MOIS") == ("a &lt;b&gt; <mark>12  mois</mark>", True)
    assert highlighted("a <b>", "nothing") == ("a &lt;b&gt;", False)
    assert highlighted("text", None) == ("text", False)


def test_format_value() -> None:
    assert format_value(12.0, "months") == "12 months"
    assert format_value(True, None) == "true"
    assert format_value(["71000000"], None) == "71000000"
    assert format_value("MAPA", None) == "MAPA"
