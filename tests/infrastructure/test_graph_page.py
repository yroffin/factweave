"""The Graph page (spec: ui.md, Graph page)."""

import base64
from collections.abc import Callable
from functools import partial
from typing import Any

import pytest
from conftest import UiWorld
from nicegui import ui
from nicegui.testing import User, user_simulation
from test_facts_page import DEMO, Vigy, document, seed, texts, until

import factweave.application.graph as graph_use_cases
from factweave.domain.facts import EntityRef, Proposal, ProposedEntity, ProposedFactLine
from factweave.domain.graph import GraphEdge, GraphNode, select_view
from factweave.infrastructure.icons import ICONS
from factweave.infrastructure.web.graph_page import (
    ENTITY_SYMBOL_SIZE,
    NODE_COLOURS,
    OTHER_SYMBOL_SIZE,
    chart_options,
    short_caption,
)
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
    """Types of the edges drawn, as their label shows them on hover."""
    return [item["label"]["formatter"] for item in chart(user).options["series"][0]["links"]]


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


DEFAULT = ["Duration mismatch", "Missing DPGF", "Vigy"]
"""The issues, and the consultation one step from the Duration mismatch."""


def checked_types(user: User) -> list[str]:
    return sorted(
        m.removeprefix("type-")
        for box in user.find(marker="type-filter").elements
        if isinstance(box, ui.checkbox) and box.value
        for m in box._markers
        if m.startswith("type-") and m != "type-filter"
    )


async def test_the_graph_tab_opens_the_graph(make_ui: MakeUi) -> None:
    world = make_ui()
    seed(world)
    async with user_simulation(root=world.shell.render) as user:
        await user.open("/projects/demo")
        user.find(marker="tab-graph").click()
        await user.should_see("Graph of demo")


async def test_unknown_project(make_ui: MakeUi) -> None:
    world = make_ui()
    async with user_simulation(root=world.shell.render) as user:
        await user.open("/projects/missing/graph")
        await user.should_see("Project missing not found", marker="not-found")


async def test_the_findings_and_their_neighbours_by_default_then_everything(
    make_ui: MakeUi,
) -> None:
    world = make_ui()
    vigy = seed(world)
    with_missions(world, vigy)
    async with user_simulation(root=world.shell.render) as user:
        await open_graph(user)
        info = world.graphs.ensure_fresh(DEMO)
        [text] = texts(user, "graph-info")
        assert text.startswith("Rebuilt ")
        assert text.endswith(f" · {info.nodes} nodes · {info.edges} edges")
        await until(lambda: sorted(drawn(user)) == DEFAULT, user)
        assert links(user) == ["HAS_ISSUE"]
        kinds = ["Alert", "consultation", "criterion", "issue", "lot", "mission_element"]
        assert checked_types(user) == kinds
        [mission] = user.find(marker="type-mission_element").elements
        assert isinstance(mission, ui.checkbox)
        assert mission.text == "mission element"
        user.find(marker="show-everything").click()
        await until(lambda: "OPC (CCTP)" in drawn(user), user)
        assert sorted(drawn(user)) == [
            "Duration mismatch",
            "Lot 1",
            "Missing DPGF",
            "OPC (CCTP)",
            "Price",
            "Technical value",
            "Vigy",
        ]
        user.find(marker="type-mission_element").click()  # unchecked
        await until(lambda: "OPC (CCTP)" not in drawn(user), user)
        user.find(marker="show-sources").click()
        await until(lambda: "rc.pdf" in drawn(user), user)
        assert {"rc.pdf", "cctp.pdf"} <= set(drawn(user))
        assert "PART_OF" in links(user) and "SOURCED_FROM" in links(user)
        user.find(marker="show-sources").click()
        user.find(marker="show-findings").click()
        await until(lambda: sorted(drawn(user)) == DEFAULT, user)
        assert checked_types(user) == kinds


async def test_a_project_without_finding_opens_on_every_type(make_ui: MakeUi) -> None:
    world = make_ui()
    _, rc = document(world, "rc.pdf", ["Lot 1 : MOE"])
    world.propose.execute(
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
    async with user_simulation(root=world.shell.render) as user:
        await open_graph(user)
        await until(lambda: drawn(user) == ["Lot 1"], user)
        await user.should_not_see(marker="show-findings")


async def test_clicking_a_node_opens_its_facts_and_enables_the_depth(make_ui: MakeUi) -> None:
    world = make_ui()
    vigy = seed(world)
    opc = with_missions(world, vigy)
    async with user_simulation(root=world.shell.render) as user:
        await open_graph(user)
        await user.should_see("Click an element to see its links", marker="graph-hint")
        [depth] = user.find(marker="depth").elements
        assert not depth.enabled
        user.find(marker="show-everything").click()
        await until(lambda: "OPC (CCTP)" in drawn(user), user)
        click_node(user, "OPC (CCTP)")
        await user.should_see("OPC (CCTP)", marker="node-title")
        await user.should_not_see(marker="graph-hint")
        assert depth.enabled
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
        await user.should_see(marker="review-title")


async def test_alerts_of_a_node_and_depth_around_it(make_ui: MakeUi) -> None:
    world = make_ui()
    seed(world)
    world.run_checks.execute(DEMO)  # execution_duration 12 or 10 months: one warning
    async with user_simulation(root=world.shell.render) as user:
        await open_graph(user)
        await until(lambda: sorted(drawn(user)) == DEFAULT, user)  # the alert: 2 steps
        user.find(marker="show-everything").click()
        await until(lambda: "conflicting_values" in drawn(user), user)
        click_node(user, "Vigy")
        await user.should_see("Vigy", marker="node-title")
        [alert] = texts(user, "node-alert")
        assert alert.startswith("warning · Vigy (consultation), execution_duration")
        user.find(marker="depth").elements.pop().set_value(1)
        await until(lambda: "Missing DPGF" not in drawn(user), user)
        assert sorted(drawn(user)) == [
            "Duration mismatch",
            "Lot 1",
            "Price",
            "Vigy",
            "conflicting_values",
        ]
        user.find(marker="flagged-only").click()
        await until(lambda: "Duration mismatch" not in drawn(user), user)
        assert sorted(drawn(user)) == ["Vigy", "conflicting_values"]


async def test_query_box_examples_results_and_view(make_ui: MakeUi) -> None:
    world = make_ui()
    seed(world)
    async with user_simulation(root=world.shell.render) as user:
        await open_graph(user)
        [panel] = user.find(marker="query-panel").elements
        assert isinstance(panel, ui.expansion)
        assert panel.value is False
        assert panel.text == "Advanced query (Cypher)"
        panel.open()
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
        await until(lambda: sorted(drawn(user)) == DEFAULT, user)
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
        await user.should_see("3 nodes match: more than 300. Filter first.")
        assert drawn(user) == []


def entity_node(number: int, entity_type: str, label: str) -> GraphNode:
    return GraphNode(f"entity:{number}", ("Entity",), {"type": entity_type, "label": label})


def test_long_captions_are_cut_and_whole_on_hover() -> None:
    caption = "A very long caption of more than thirty characters <b>{x}</b>"
    options = chart_options(
        [GraphNode("entity:1", ("Entity",), {"type": "issue", "label": caption})], []
    )
    [item] = options["series"][0]["data"]
    assert item["name"] == "A very long caption of more t\u2026"
    assert len(item["name"]) == 30
    assert item["tooltip"]["formatter"] == (
        "A very long caption of more than thirty characters &lt;b&gt;&#123;x&#125;&lt;/b&gt;"
    )
    assert short_caption("short") == "short"


def test_the_legend_is_not_paginated_and_crowded_graphs_hide_overlapping_captions() -> None:
    few = [
        GraphNode(f"entity:{i}", ("Entity",), {"type": f"type{i}", "label": f"n{i}"})
        for i in range(8)
    ]
    options = chart_options(few, [])
    [legend] = options["legend"]
    assert legend["type"] == "plain"
    assert "labelLayout" not in options["series"][0]
    assert options["series"][0]["top"] > 2 * 24  # two lines of legend above the drawing
    many = [
        GraphNode(f"entity:{i}", ("Entity",), {"type": "server", "label": f"n{i}"})
        for i in range(61)
    ]
    assert chart_options(many, [])["series"][0]["labelLayout"] == {"hideOverlap": True}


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
    assert series["links"] == [
        {
            "source": 0,
            "target": 1,
            "value": 0.5,
            "label": {"formatter": "FLAGS"},
            "emphasis": {"label": {"formatter": "FLAGS"}},
        }
    ]
    assert chart_options([], [])["series"] == []


def svg_of(symbol: str) -> str:
    prefix = "image://data:image/svg+xml;base64,"
    assert symbol.startswith(prefix)
    return base64.b64decode(symbol.removeprefix(prefix)).decode()


def drawn_with(svg: str, icon: str, colour: str) -> bool:
    return f'd="{ICONS[icon]}"' in svg and f'fill="{colour}"' in svg


SOURCE_NODES = [
    GraphNode("alert:1", ("Alert",), {"alert_id": 1, "check_id": "same_check"}),
    GraphNode("document:1", ("Document",), {"document_id": 1, "file_name": "rc.pdf"}),
    GraphNode("fragment:1", ("Fragment",), {"fragment_id": 1}),
]


def test_each_node_is_its_type_icon_in_a_disc_of_its_type_colour() -> None:
    nodes = [entity_node(1, "lot", "Lot 1"), entity_node(2, "lot", "Lot 2")]
    nodes.append(entity_node(3, "rule", "Rule"))
    options = chart_options(nodes, [], {"lot": "inventory_2", "rule": "gavel"})
    [series] = options["series"]
    lot_1, lot_2, rule = series["data"]
    assert lot_1["symbol"] == lot_2["symbol"] != rule["symbol"]
    # Categories are sorted: lot takes the first colour, rule the second.
    assert drawn_with(svg_of(lot_1["symbol"]), "inventory_2", NODE_COLOURS[0])
    assert drawn_with(svg_of(rule["symbol"]), "gavel", NODE_COLOURS[1])
    assert 'fill="#ffffff"' in svg_of(rule["symbol"])  # the icon itself is white


def test_types_with_no_icon_and_the_other_nodes_have_fixed_icons() -> None:
    options = chart_options([entity_node(1, "lot", "Lot 1"), *SOURCE_NODES], [])
    symbols = {item["id"]: svg_of(item["symbol"]) for item in options["series"][0]["data"]}
    # Legend order: Alert, Document, Fragment, lot.
    assert drawn_with(symbols["alert:1"], "warning", NODE_COLOURS[0])
    assert drawn_with(symbols["document:1"], "description", NODE_COLOURS[1])
    assert drawn_with(symbols["fragment:1"], "notes", NODE_COLOURS[2])
    assert drawn_with(symbols["entity:1"], "category", NODE_COLOURS[3])


def test_the_legend_uses_the_symbol_of_the_nodes() -> None:
    nodes = [entity_node(1, "lot", "Lot 1"), *SOURCE_NODES]
    options = chart_options(nodes, [], {"lot": "inventory_2"})
    [series] = options["series"]
    [legend] = options["legend"]
    by_category = {
        series["categories"][item["category"]]["name"]: item["symbol"] for item in series["data"]
    }
    assert legend["data"] == [
        {"name": name, "icon": by_category[name]}
        for name in ("Alert", "Document", "Fragment", "lot")
    ]
    assert [category["symbol"] for category in series["categories"]] == [
        entry["icon"] for entry in legend["data"]
    ]
    assert legend["itemWidth"] == legend["itemHeight"] == ENTITY_SYMBOL_SIZE


def test_entities_are_drawn_larger_than_alerts_fragments_and_documents() -> None:
    options = chart_options([entity_node(1, "lot", "Lot 1"), *SOURCE_NODES], [])
    sizes = {item["id"]: item["symbolSize"] for item in options["series"][0]["data"]}
    assert sizes == {
        "entity:1": ENTITY_SYMBOL_SIZE,
        "alert:1": OTHER_SYMBOL_SIZE,
        "document:1": OTHER_SYMBOL_SIZE,
        "fragment:1": OTHER_SYMBOL_SIZE,
    }
    assert ENTITY_SYMBOL_SIZE > OTHER_SYMBOL_SIZE


async def test_the_page_draws_the_icons_of_the_project_profile(make_ui: MakeUi) -> None:
    world = make_ui()
    seed(world)  # a tender project
    async with user_simulation(root=world.shell.render) as user:
        await user.open("/projects/demo/graph")
        chart = user.find(marker="graph-chart").elements.pop()
        assert isinstance(chart, ui.echart)
        await until(lambda: bool(chart.options["series"]), user)
        [series] = chart.options["series"]
        icons = {category["name"]: category["symbol"] for category in series["categories"]}
        assert f'd="{ICONS["report"]}"' in svg_of(icons["issue"])


def series_of(user: User) -> dict[str, Any]:
    [series] = chart(user).options["series"]
    return series  # type: ignore[no-any-return]


def control(user: User, marker: str) -> Any:  # noqa: ANN401
    [element] = user.find(marker=marker).elements
    return element


def count_view_reads(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """Counts the graph reads of the page: [n], read after each step."""
    reads = [0]
    execute = graph_use_cases.ViewGraph.execute

    def counted(self: graph_use_cases.ViewGraph, *args: Any, **kwargs: Any) -> Any:  # noqa: ANN401
        reads[0] += 1
        return execute(self, *args, **kwargs)

    monkeypatch.setattr(graph_use_cases.ViewGraph, "execute", counted)
    return reads


async def test_the_page_opens_on_the_force_layout(make_ui: MakeUi) -> None:
    world = make_ui()
    seed(world)
    async with user_simulation(root=world.shell.render) as user:
        await open_graph(user)
        await until(lambda: sorted(drawn(user)) == DEFAULT, user)
        assert control(user, "graph-layout").value == "force"
        assert control(user, "graph-spacing").value == 100
        await user.should_not_see(marker="graph-direction")
        series = series_of(user)
        assert series["layout"] == "force"
        assert series["force"]["repulsion"] == 140
        assert all("x" not in item for item in series["data"])


async def test_switching_layouts_redraws_without_reading_the_graph(
    make_ui: MakeUi, monkeypatch: pytest.MonkeyPatch
) -> None:
    world = make_ui()
    seed(world)
    reads = count_view_reads(monkeypatch)
    async with user_simulation(root=world.shell.render) as user:
        await open_graph(user)
        user.find(marker="show-everything").click()
        await until(lambda: "Lot 1" in drawn(user), user)
        before, read_so_far = sorted(drawn(user)), reads[0]
        control(user, "graph-layout").set_value("hierarchical")
        await until(lambda: series_of(user)["layout"] == "none", user)
        assert control(user, "graph-direction").visible
        series = series_of(user)
        assert all(isinstance(item["x"], float | int) for item in series["data"])
        assert all(isinstance(item["y"], float | int) for item in series["data"])
        assert sorted(drawn(user)) == before
        x = {item["name"]: item["x"] for item in series["data"]}
        assert x["Vigy"] < x["Lot 1"]  # HAS_LOT: consultation -> lot
        control(user, "graph-direction").set_value("top_to_bottom")

        def y_of() -> dict[str, float]:
            return {item["name"]: item["y"] for item in series_of(user)["data"]}

        await until(lambda: y_of()["Vigy"] < y_of()["Lot 1"], user)
        y = y_of()
        control(user, "graph-spacing").set_value(200)
        await user.should_see("200 %", marker="graph-spacing-value")
        assert y_of() == {name: value * 2 for name, value in y.items()}
        control(user, "graph-layout").set_value("force")
        await until(lambda: series_of(user)["layout"] == "force", user)
        await user.should_not_see(marker="graph-direction")
        assert series_of(user)["force"]["repulsion"] == 280  # spacing kept: 200 %
        assert reads[0] == read_so_far  # no graph read for any of it


async def test_show_in_the_view_uses_the_chosen_layout(make_ui: MakeUi) -> None:
    world = make_ui()
    seed(world)
    async with user_simulation(root=world.shell.render) as user:
        await open_graph(user)
        control(user, "graph-layout").set_value("hierarchical")
        await until(lambda: series_of(user)["layout"] == "none", user)
        control(user, "query-panel").open()
        control(user, "graph-query").set_value(
            "MATCH (c:consultation)-[r:HAS_ISSUE]->(i:issue) RETURN c, r, i.label"
        )
        user.find(marker="run-query").click()
        await user.should_see("1 row", marker="result-count")
        user.find(marker="show-in-view").click()
        await until(lambda: sorted(drawn(user)) == ["Duration mismatch", "Vigy"], user)
        series = series_of(user)
        assert series["layout"] == "none"
        x = {item["name"]: item["x"] for item in series["data"]}
        assert x["Vigy"] < x["Duration mismatch"]
