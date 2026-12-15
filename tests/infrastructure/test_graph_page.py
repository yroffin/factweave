"""The Graph page (spec: ui.md, Graph page)."""

from collections.abc import Callable
from functools import partial
from typing import Any

import pytest
from conftest import UiWorld
from nicegui import ui
from nicegui.testing import User, user_simulation
from test_facts_page import DEMO, Vigy, count, seed, texts, until

import factweave.application.graph as graph_use_cases
from factweave.domain.facts import EntityRef, Proposal, ProposedEntity, ProposedFactLine
from factweave.domain.graph import GraphEdge, GraphNode, select_view
from factweave.infrastructure.web.graph_page import chart_options
from factweave.infrastructure.web.i18n import t

pytestmark = pytest.mark.anyio

MakeUi = Callable[..., UiWorld]


def with_missions(world: UiWorld, vigy: Vigy) -> int:
    """Adds OPC (CCTP), excluded; returns its entity id."""
    [first, _] = vigy.fragments["cctp.pdf"]

    def fact(attribute: str, value: object) -> ProposedFactLine:
        return ProposedFactLine(EntityRef(key="opc"), attribute, value, first)  # type: ignore[arg-type]

    result = world.propose.execute(
        DEMO,
        "tender",
        Proposal(
            entities=(ProposedEntity("opc", "mission_element", "OPC (CCTP)"),),
            facts=(fact("code", "OPC"), fact("included", False)),
        ),
    )
    return result.entity_ids["opc"]


def chart(user: User) -> ui.echart:
    [element] = user.find(kind=ui.echart).elements
    return element


def drawn(user: User) -> list[str]:
    """Captions of the nodes drawn."""
    return [item["name"] for series in chart(user).options["series"] for item in series["data"]]


def links(user: User) -> list[str]:
    return [item["value"] for item in chart(user).options["series"][0]["links"]]


async def open_graph(user: User) -> None:
    await user.open("/projects/demo/graph")
    await user.should_see("Graph of demo")
    await until(lambda: "nodes" in texts(user, "graph-info")[0], user)


def click_node(user: User, caption: str) -> None:
    [item] = [d for d in chart(user).options["series"][0]["data"] if d["name"] == caption]
    user.find(kind=ui.echart).trigger(
        "componentClick",
        {
            "componentType": "series",
            "seriesType": "graph",
            "seriesIndex": 0,
            "seriesName": "",
            "name": caption,
            "dataIndex": 0,
            "data": item,
            "dataType": "node",
            "value": item["value"],
        },
    )


async def test_the_project_page_links_to_the_graph(make_ui: MakeUi) -> None:
    world = make_ui()
    seed(world)
    async with user_simulation(root=world.shell.render) as user:
        await user.open("/projects/demo")
        user.find(marker="graph-link").click()
        await user.should_see("Graph of demo")


async def test_unknown_project(make_ui: MakeUi) -> None:
    world = make_ui()
    async with user_simulation(root=world.shell.render) as user:
        await user.open("/projects/missing/graph")
        await user.should_see("Project missing not found", marker="not-found")


async def test_issues_and_alerts_by_default_then_mission_elements(make_ui: MakeUi) -> None:
    world = make_ui()
    vigy = seed(world)
    with_missions(world, vigy)
    async with user_simulation(root=world.shell.render) as user:
        await open_graph(user)
        info = world.graphs.ensure_fresh(DEMO)
        [text] = texts(user, "graph-info")
        assert text.startswith("Rebuilt ")
        assert text.endswith(f" · {info.nodes} nodes · {info.edges} edges")
        assert sorted(drawn(user)) == ["Duration mismatch", "Missing DPGF"]
        for kind in ("consultation", "criterion", "issue", "lot", "mission_element", "Alert"):
            assert count(user, f"type-{kind}") == 1
        user.find(marker="type-mission_element").click()
        await until(lambda: "OPC (CCTP)" in drawn(user), user)
        assert sorted(drawn(user)) == ["Duration mismatch", "Missing DPGF", "OPC (CCTP)"]
        user.find(marker="type-consultation").click()
        await until(lambda: "Vigy" in drawn(user), user)
        assert links(user) == ["HAS_ISSUE"]  # the DPGF issue and OPC are not linked
        user.find(marker="show-sources").click()
        await until(lambda: "rc.pdf" in drawn(user), user)
        assert {"rc.pdf", "cctp.pdf"} <= set(drawn(user))
        assert "PART_OF" in links(user) and "SOURCED_FROM" in links(user)


async def test_clicking_a_node_opens_its_facts(make_ui: MakeUi) -> None:
    world = make_ui()
    vigy = seed(world)
    opc = with_missions(world, vigy)
    async with user_simulation(root=world.shell.render) as user:
        await open_graph(user)
        user.find(marker="type-mission_element").click()
        await until(lambda: "OPC (CCTP)" in drawn(user), user)
        click_node(user, "OPC (CCTP)")
        await user.should_see("OPC (CCTP)", marker="node-title")
        assert texts(user, "node-attribute") == ["code", "included"]
        assert texts(user, "node-value") == ["OPC", "false"]
        [link] = user.find(marker="node-facts-link").elements
        assert isinstance(link, ui.link)
        assert link.props["href"] == f"/projects/demo/facts?entities={opc}"
        sources = user.find(marker="node-source").elements
        assert len(sources) == 2  # code and included, both from cctp.pdf
        first = min(m for source in sources for m in source._markers if m.startswith("fact-"))
        user.find(marker=f"node-source {first}").click()
        await user.should_see("Durée de la mission : 12 mois.")
        user.find(marker="node-facts-link").click()
        await user.should_see("Facts of demo")


async def test_alerts_of_a_node_and_depth_around_it(make_ui: MakeUi) -> None:
    world = make_ui()
    seed(world)
    world.run_checks.execute(DEMO)  # execution_duration 12 or 10 months: one warning
    async with user_simulation(root=world.shell.render) as user:
        await open_graph(user)
        assert sorted(drawn(user)) == [
            "Duration mismatch",
            "Missing DPGF",
            "conflicting_values",
        ]
        user.find(marker="type-consultation").click()
        await until(lambda: "Vigy" in drawn(user), user)
        click_node(user, "Vigy")
        await user.should_see("Vigy", marker="node-title")
        [alert] = texts(user, "node-alert")
        assert alert.startswith("warning · Vigy (consultation), execution_duration")
        user.find(marker="depth").elements.pop().set_value(1)
        await until(lambda: "Missing DPGF" not in drawn(user), user)
        assert sorted(drawn(user)) == ["Duration mismatch", "Vigy", "conflicting_values"]
        user.find(marker="flagged-only").click()
        await until(lambda: "Duration mismatch" not in drawn(user), user)
        assert sorted(drawn(user)) == ["Vigy", "conflicting_values"]


async def test_query_box_examples_results_and_view(make_ui: MakeUi) -> None:
    world = make_ui()
    seed(world)
    async with user_simulation(root=world.shell.render) as user:
        await open_graph(user)
        user.find(marker="example-3").click()
        [box] = user.find(marker="graph-query").elements
        assert isinstance(box, ui.textarea)
        assert "MATCH (i:issue)" in box.value
        box.set_value("MATCH (c:consultation)-[r:HAS_ISSUE]->(i:issue) RETURN c, r, i.label")
        user.find(marker="run-query").click()
        await user.should_see("1 row", marker="result-count")
        [table] = user.find(marker="result-table").elements
        assert isinstance(table, ui.table)
        assert [column["label"] for column in table.columns] == ["c", "r", "i.label"]
        [row] = table.rows
        assert row["c0"] == "(:Entity:consultation) Vigy"
        assert row["c1"].startswith("[:HAS_ISSUE] entity:")
        assert row["c2"] == "Duration mismatch"
        user.find(marker="show-in-view").click()
        await until(lambda: sorted(drawn(user)) == ["Duration mismatch", "Vigy"], user)
        assert links(user) == ["HAS_ISSUE"]
        user.find(marker="back-to-filters").click()
        await until(lambda: "Vigy" not in drawn(user), user)
        box.set_value("CREATE (:X)")
        user.find(marker="run-query").click()
        await user.should_see(t("errors.GraphReadOnlyError"), marker="query-error")


async def test_too_many_nodes_asks_to_filter(
    make_ui: MakeUi, monkeypatch: pytest.MonkeyPatch
) -> None:
    capped: Any = partial(select_view, max_nodes=1)
    monkeypatch.setattr(graph_use_cases, "select_view", capped)
    world = make_ui()
    seed(world)
    async with user_simulation(root=world.shell.render) as user:
        await open_graph(user)
        await user.should_see("2 nodes match: more than 300. Filter first.")
        assert drawn(user) == []


def test_chart_nodes_are_identified_by_key_and_no_empty_series() -> None:
    # ECharts identifies graph nodes by name unless given an id, and fails on
    # duplicate names (two alerts of the same check) and on an empty graph series.
    alerts = [
        GraphNode(f"alert:{i}", ("Alert",), {"alert_id": i, "check_id": "same_check"})
        for i in (1, 2)
    ]
    options = chart_options(alerts, [GraphEdge("FLAGS", "alert:1", "alert:2", {})])
    [series] = options["series"]
    assert [item["id"] for item in series["data"]] == ["alert:1", "alert:2"]
    assert series["links"] == [{"source": 0, "target": 1, "value": "FLAGS"}]
    assert chart_options([], [])["series"] == []
