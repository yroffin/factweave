"""Graph page: the project as a graph, filtered, with a query box (spec: docs/specs/ui.md,
Graph page).

Every read goes through run.io_bound: it may rebuild the graph first.
"""

import base64
import html
import json
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from functools import partial
from typing import Any

from nicegui import events, run, ui

from factweave.application.documents import OpenProject
from factweave.application.facts import ListFacts
from factweave.application.graph import QueryGraph, ViewGraph
from factweave.application.profiles import GetProfile
from factweave.application.reading import GetFragments, InvalidArgumentError
from factweave.domain.facts import FactFilter, FactStatus, ProjectUnboundError
from factweave.domain.graph import (
    ALERT,
    DOCUMENT,
    ENTITY,
    EXAMPLE_QUERIES,
    FRAGMENT,
    MAX_VIEW_NODES,
    GraphEdge,
    GraphInfo,
    GraphNode,
    GraphQueryError,
    GraphRebuildError,
    GraphResult,
    GraphValue,
    GraphView,
    GraphViewFilter,
    NodeDetails,
)
from factweave.domain.profiles import ProfileNotFoundError
from factweave.domain.projects import ProjectName, ProjectNotFoundError
from factweave.infrastructure.icons import DEFAULT_ICON, ICON_VIEW_BOX, ICONS
from factweave.infrastructure.web.facts_page import format_value
from factweave.infrastructure.web.graph_layout import (
    REPULSION,
    SPACING_DEFAULT,
    SPACING_MAX,
    SPACING_MIN,
    SPACING_STEP,
    Direction,
    Layout,
    LayoutChoice,
    echarts_edge_length,
    edge_weight,
    hierarchical_positions,
)
from factweave.infrastructure.web.i18n import error_text, t, tn
from factweave.infrastructure.web.names import display_name
from factweave.infrastructure.web.project_header import ProjectHeader, Tab, breadcrumb
from factweave.infrastructure.web.sources import show_source, source_panel
from factweave.infrastructure.web.theme import card, page_column

FINDINGS_TYPE = "issue"
"""The default view shows the entities of this type and what they concern."""
CAPTION_MAX = 30
"""Characters of a node caption drawn; the whole caption shows on hover."""
CROWDED_NODES = 60
"""Above this many nodes, overlapping captions are hidden (zooming in shows them)."""
LEGEND_PER_LINE = 6
NODE_COLOURS = (
    "#4f46e5",
    "#059669",
    "#d97706",
    "#e11d48",
    "#0284c7",
    "#7c3aed",
    "#0d9488",
    "#ea580c",
    "#c026d3",
    "#65a30d",
    "#0891b2",
    "#db2777",
)
"""Disc colours, given to the categories in legend order (cycling past the last one)."""
KIND_ICONS: Mapping[str, str] = {ALERT: "warning", FRAGMENT: "notes", DOCUMENT: "description"}
"""Icons of the nodes that are not entities, whatever the profile."""
ENTITY_SYMBOL_SIZE = 28
OTHER_SYMBOL_SIZE = 20
LEGEND_ICON_SIZE = ENTITY_SYMBOL_SIZE
"""Width and height of a legend icon: square and as large as an entity node (ECharts'
default legend item is 25 x 14 and would squash it)."""
LEGEND_LINE_HEIGHT = LEGEND_ICON_SIZE + 10
"""Height of one legend line: its icon and the gap below it."""
STATUSES = (FactStatus.PROPOSED.value, FactStatus.VALIDATED.value)
_GRAPH_ERRORS = (GraphRebuildError,)
_QUERY_ERRORS = (InvalidArgumentError, GraphQueryError, GraphRebuildError)


@dataclass(frozen=True)
class GraphPageUseCases:
    open_project: OpenProject
    view_graph: ViewGraph
    query_graph: QueryGraph
    list_facts: ListFacts
    get_fragments: GetFragments
    get_profile: GetProfile


def info_text(info: GraphInfo) -> str:
    """`Rebuilt 2026-12-15 10:04:31 UTC · 121 nodes · 266 edges`."""
    return t(
        "graph.info",
        built_at=f"{info.built_at:%Y-%m-%d %H:%M:%S %Z}".rstrip(),
        nodes=tn("counts.nodes", info.nodes),
        edges=tn("counts.edges", info.edges),
    )


def cell_text(value: GraphValue) -> str:
    """A query result value as the table shows it."""
    if isinstance(value, GraphNode):
        return f"(:{':'.join(value.labels)}) {value.caption}"
    if isinstance(value, GraphEdge):
        return f"[:{value.type}] {value.source} → {value.target}"
    if isinstance(value, list):
        return "[" + ", ".join(cell_text(item) for item in value) + "]"
    if isinstance(value, dict):
        return json.dumps({k: cell_text(v) for k, v in value.items()}, ensure_ascii=False)
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def _category(node: GraphNode) -> str:
    return node.entity_type or node.kind


def entity_icons(get_profile: GetProfile, project: ProjectName) -> dict[str, str]:
    """Entity type -> icon name, from the loaded profile the project is bound to; empty
    when it has none (every entity is then drawn with DEFAULT_ICON)."""
    try:
        profile = get_profile.of_project(project)
    except (ProjectUnboundError, ProfileNotFoundError):
        return {}
    return {entity.name: entity.icon for entity in profile.entity_types if entity.icon}


def node_symbol(icon: str, colour: str) -> str:
    """ECharts `image://` symbol: the icon drawn in white in a disc of the colour."""
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 48 48">'
        f'<circle cx="24" cy="24" r="24" fill="{colour}"/>'
        f'<svg x="11" y="11" width="26" height="26" viewBox="{ICON_VIEW_BOX}">'
        f'<path fill="#ffffff" d="{ICONS[icon]}"/></svg></svg>'
    )
    return "image://data:image/svg+xml;base64," + base64.b64encode(svg.encode()).decode("ascii")


def _icon(node: GraphNode, icons: Mapping[str, str]) -> str:
    if node.kind == ENTITY:
        return icons.get(node.entity_type or "", DEFAULT_ICON)
    return KIND_ICONS.get(node.kind, DEFAULT_ICON)


def short_caption(caption: str) -> str:
    """At most CAPTION_MAX characters, cut with `…`."""
    return caption if len(caption) <= CAPTION_MAX else caption[: CAPTION_MAX - 1] + "\u2026"


def _tooltip_text(caption: str) -> str:
    """The caption as ECharts shows it in a tooltip: HTML, `{` and `}` not read as
    templates."""
    return html.escape(caption).replace("{", "&#123;").replace("}", "&#125;")


def every_type(entity_types: tuple[str, ...]) -> frozenset[str]:
    return frozenset({*entity_types, ALERT})


def default_filter(entity_types: tuple[str, ...]) -> GraphViewFilter:
    """What the page opens on: the findings and every node one step from one of them;
    every type when the project has no finding."""
    return GraphViewFilter(
        kinds=every_type(entity_types),
        statuses=frozenset(STATUSES),
        around_type=FINDINGS_TYPE if FINDINGS_TYPE in entity_types else None,
        depth=1,
    )


def chart_options(
    nodes: list[GraphNode],
    edges: list[GraphEdge],
    icons: Mapping[str, str] | None = None,
    choice: LayoutChoice | None = None,
) -> dict[str, Any]:
    """ECharts options of the graph: one category per entity type, and Alert,
    Fragment, Document, each drawn as its icon in a disc of its colour (`icons`:
    entity type -> icon name, see entity_icons); edge types shown on hover. Laid out
    as `choice` says (graph_layout). Nodes are identified by their key, as captions
    repeat (two alerts of the same check); with no node there is no series at all, as
    ECharts fails on an empty graph."""
    if not nodes:
        return {"tooltip": {}, "series": []}
    icons = icons or {}
    choice = choice or LayoutChoice()
    categories = sorted({_category(node) for node in nodes})
    category_icons = {_category(node): _icon(node, icons) for node in nodes}
    colours = {name: NODE_COLOURS[i % len(NODE_COLOURS)] for i, name in enumerate(categories)}
    symbols = {name: node_symbol(category_icons[name], colours[name]) for name in categories}
    index = {node.key: i for i, node in enumerate(nodes)}
    legend_lines = -(-len(categories) // LEGEND_PER_LINE)
    series: dict[str, Any] = {
        "type": "graph",
        "top": LEGEND_LINE_HEIGHT * legend_lines + 16,
        "roam": True,
        "draggable": True,
        "label": {"show": True, "position": "right", "fontSize": 10},
        "edgeSymbol": ["none", "arrow"],
        "edgeSymbolSize": 6,
        "emphasis": {"focus": "adjacency", "edgeLabel": {"show": True}},
        "categories": [
            {"name": name, "symbol": symbols[name], "itemStyle": {"color": colours[name]}}
            for name in categories
        ],
        "data": [
            {
                "id": node.key,
                "name": short_caption(node.caption),
                "key": node.key,
                "category": categories.index(_category(node)),
                "symbol": symbols[_category(node)],
                "symbolSize": ENTITY_SYMBOL_SIZE if node.kind == ENTITY else OTHER_SYMBOL_SIZE,
                "value": node.kind,
                "tooltip": {"formatter": _tooltip_text(node.caption)},
            }
            for node in nodes
        ],
        "links": [
            {
                "source": index[edge.source],
                "target": index[edge.target],
                "value": edge_weight(edge.type),
                "label": {"formatter": edge.type},
                "emphasis": {"label": {"formatter": edge.type}},
            }
            for edge in edges
        ],
    }
    if choice.layout is Layout.HIERARCHICAL:
        _place_hierarchically(series, nodes, edges, choice)
    else:
        series["layout"] = "force"
        series["force"] = {
            "repulsion": REPULSION * choice.scale,
            "edgeLength": echarts_edge_length(
                (edge_weight(edge.type) for edge in edges), choice.scale
            ),
        }
    if len(nodes) > CROWDED_NODES:
        series["labelLayout"] = {"hideOverlap": True}
    return {
        "tooltip": {},
        "legend": [
            {
                "data": [{"name": name, "icon": symbols[name]} for name in categories],
                "type": "plain",
                "top": 0,
                "itemWidth": LEGEND_ICON_SIZE,
                "itemHeight": LEGEND_ICON_SIZE,
            }
        ],
        "series": [series],
    }


def _place_hierarchically(
    series: dict[str, Any], nodes: list[GraphNode], edges: list[GraphEdge], choice: LayoutChoice
) -> None:
    """Positions in pixels: the series box is the size of the drawing, so ECharts does
    not stretch it to the chart and `Spacing` keeps its meaning (zoom and pan to see a
    big graph)."""
    positions = hierarchical_positions(
        [node.key for node in nodes],
        [(edge.source, edge.target) for edge in edges],
        choice.scale,
        choice.direction,
    )
    for item in series["data"]:
        point = positions[item["key"]]
        item["x"], item["y"] = point.x, point.y
    xs = [point.x for point in positions.values()]
    ys = [point.y for point in positions.values()]
    series["layout"] = "none"
    series["left"] = "center"
    series["width"] = max(max(xs) - min(xs), 1)
    series["height"] = max(max(ys) - min(ys), 1)


@dataclass
class _State:
    view_filter: GraphViewFilter = field(default_factory=lambda: default_filter(()))
    entity_types: tuple[str, ...] = ()
    selected: str | None = None
    result: GraphResult | None = None
    loading: int = 0
    icons: dict[str, str] = field(default_factory=dict)
    """Entity type -> icon name, read with each view."""
    choice: LayoutChoice = field(default_factory=LayoutChoice)
    drawn: tuple[list[GraphNode], list[GraphEdge]] = ([], [])
    """What the drawing shows: a layout change redraws it without reading the graph."""


class GraphPage:
    """Renders /projects/<name>/graph; one instance serves every client."""

    def __init__(self, use_cases: GraphPageUseCases, header: ProjectHeader) -> None:
        self._use_cases = use_cases
        self._header = header

    def render(self, name: str) -> None:
        # The page container shrinks to its content, and the chart has no width of
        # its own: without a width set here it gets 0 px and ECharts fails to lay
        # the graph out.
        with page_column("max-w-screen-2xl").style("width: calc(100vw - 2rem)"):
            try:
                project = self._use_cases.open_project.execute(name)
            except ProjectNotFoundError as error:
                breadcrumb()
                with card("w-full p-6"):
                    ui.label(error_text(error)).classes("text-negative").mark("not-found")
                return
            self._header.render(project, Tab.GRAPH)
            self._body(project)

    def _body(self, project: ProjectName) -> None:
        use_cases = self._use_cases
        state = _State()
        with ui.row().classes("w-full items-center gap-3"):
            ui.label(t("graph.title", project=project)).classes(
                "text-2xl font-semibold tracking-tight text-slate-900"
            )
            spinner = ui.spinner(size="sm").mark("graph-spinner")
            spinner.set_visibility(False)
            info = ui.label().classes("text-sm text-slate-600 tabular-nums").mark("graph-info")
            ui.space()
            findings_button = (
                ui.button(t("graph.show_findings"), icon="report")
                .props("flat dense no-caps")
                .mark("show-findings")
            )
            everything_button = (
                ui.button(t("graph.show_everything"), icon="select_all")
                .props("flat dense no-caps")
                .mark("show-everything")
            )
        with ui.row().classes("w-full no-wrap items-start gap-5"):
            with ui.column().classes("grow min-w-0 gap-2"):
                message = ui.label().classes("text-sm text-slate-500").mark("graph-message")
                hint = (
                    ui.label(t("graph.hint"))
                    .classes("text-xs text-slate-500 italic")
                    .mark("graph-hint")
                )
                chart = ui.echart(chart_options([], []))
                chart.classes("w-full h-[640px] min-h-[600px]").mark("graph-chart")
                back_button = (
                    ui.button(t("graph.back_to_filters"), icon="filter_alt")
                    .props("flat dense no-caps")
                    .mark("back-to-filters")
                )
                back_button.set_visibility(False)
            side = ui.column().classes("w-80 shrink-0 gap-3")
            with side, card("w-full p-4 gap-2"):
                ui.label(t("graph.layout")).classes(
                    "text-xs font-semibold uppercase tracking-wider text-slate-500"
                )
                layout_select = (
                    ui.select(
                        {
                            Layout.FORCE.value: t("graph.layout_force"),
                            Layout.HIERARCHICAL.value: t("graph.layout_hierarchical"),
                        },
                        value=Layout.FORCE.value,
                    )
                    .props("dense outlined")
                    .classes("w-full")
                    .mark("graph-layout")
                )
                direction_select = (
                    ui.select(
                        {
                            Direction.LEFT_TO_RIGHT.value: t("graph.direction_left_to_right"),
                            Direction.TOP_TO_BOTTOM.value: t("graph.direction_top_to_bottom"),
                        },
                        value=Direction.LEFT_TO_RIGHT.value,
                        label=t("graph.direction"),
                    )
                    .props("dense outlined")
                    .classes("w-full")
                    .mark("graph-direction")
                )
                direction_select.set_visibility(False)
                with ui.row().classes("w-full items-center justify-between pt-1"):
                    ui.label(t("graph.spacing")).classes("text-sm text-slate-600")
                    spacing_value = (
                        ui.label(f"{SPACING_DEFAULT} %")
                        .classes("text-sm text-slate-600 tabular-nums")
                        .mark("graph-spacing-value")
                    )
                spacing_slider = (
                    ui.slider(
                        min=SPACING_MIN, max=SPACING_MAX, step=SPACING_STEP, value=SPACING_DEFAULT
                    )
                    .props("dense snap markers")
                    .mark("graph-spacing")
                )
                ui.label(t("common.entity_types")).classes(
                    "text-xs font-semibold uppercase tracking-wider text-slate-500 pt-2"
                )
                types_box = ui.column().classes("gap-0").mark("type-filters")
                ui.label(t("common.status")).classes(
                    "text-xs font-semibold uppercase tracking-wider text-slate-500 pt-2"
                )
                status_boxes = {
                    status: ui.checkbox(t(f"status.{status}"), value=True)
                    .props("dense")
                    .mark(f"status-filter status-{status}")
                    for status in STATUSES
                }
                flagged_box = (
                    ui.checkbox(t("graph.flagged_only")).props("dense").mark("flagged-only")
                )
                sources_box = (
                    ui.checkbox(t("graph.show_sources")).props("dense").mark("show-sources")
                )
                ui.label(t("graph.around")).classes(
                    "text-xs font-semibold uppercase tracking-wider text-slate-500 pt-2"
                )
                depth_select = (
                    ui.select(
                        {
                            0: t("graph.depth_whole"),
                            **{depth: tn("graph.depth_steps", depth) for depth in (1, 2, 3)},
                        },
                        value=0,
                    )
                    .props("dense outlined")
                    .classes("w-full")
                    .mark("depth")
                )
                with depth_select:
                    depth_tooltip = ui.tooltip(t("graph.hint"))
                depth_select.disable()
            with side:
                details = ui.column().classes("w-full gap-2").mark("node-panel")
                details.set_visibility(False)
                panel = source_panel()
                panel.classes(remove="w-96 sticky top-4").classes("w-full")

        def use_example(query: str) -> None:
            query_box.value = query

        with (
            card("w-full p-0 overflow-hidden"),
            ui.expansion(t("graph.query_title"), icon="code")
            .classes("w-full")
            .props("header-class=text-sm")
            .mark("query-panel"),
            ui.column().classes("w-full gap-3 px-4 pb-4"),
        ):
            with ui.row().classes("w-full items-center gap-2"):
                ui.space()
                with (
                    ui.button(t("graph.examples"), icon="list")
                    .props("flat dense no-caps")
                    .mark("examples"),
                    ui.menu(),
                ):
                    for number, example in enumerate(EXAMPLE_QUERIES, start=1):
                        ui.menu_item(
                            t(f"graph.example_{number}"), partial(use_example, example.query)
                        ).mark(f"example example-{number}")
                run_button = (
                    ui.button(t("common.run"), icon="play_arrow")
                    .props("unelevated no-caps color=primary")
                    .mark("run-query")
                )
            query_box = (
                ui.textarea(placeholder="MATCH (n:Entity) RETURN n.type, count(n)")
                .props("outlined autogrow")
                .classes("w-full font-mono")
                .mark("graph-query")
            )
            result_box = ui.column().classes("w-full gap-2").mark("query-result")

        def busy(delta: int) -> None:
            state.loading += delta
            spinner.set_visibility(state.loading > 0)

        def read_view(asked: GraphViewFilter) -> GraphView:
            state.icons = entity_icons(use_cases.get_profile, project)
            return use_cases.view_graph.execute(project, asked)

        async def load() -> None:
            asked = state.view_filter
            busy(1)
            try:
                view = await run.io_bound(read_view, asked)
            except _GRAPH_ERRORS as error:
                ui.notify(error_text(error), type="negative")
                message.text = error_text(error)
                return
            finally:
                busy(-1)
            if asked != state.view_filter:
                return  # the filter changed meanwhile: the load asked since then draws
            info.text = info_text(view.info)
            if view.entity_types != state.entity_types:
                state.entity_types = view.entity_types
                fill_types()
            findings_button.set_visibility(FINDINGS_TYPE in state.entity_types)
            back_button.set_visibility(state.view_filter.only_keys is not None)
            if view.too_many is not None:
                message.text = t("graph.too_many", count=view.too_many, max=MAX_VIEW_NODES)
                draw([], [])
            else:
                message.text = "" if view.nodes else t("graph.empty")
                draw(view.nodes, view.edges)

        def draw(nodes: list[GraphNode], edges: list[GraphEdge]) -> None:
            state.drawn = (nodes, edges)
            chart.options.clear()
            chart.options.update(chart_options(nodes, edges, state.icons, state.choice))
            chart.update()

        def on_layout() -> None:
            state.choice = LayoutChoice(
                Layout(layout_select.value),
                int(spacing_slider.value or SPACING_DEFAULT),
                Direction(direction_select.value),
            )
            direction_select.set_visibility(state.choice.layout is Layout.HIERARCHICAL)
            spacing_value.text = f"{state.choice.spacing} %"
            draw(*state.drawn)

        def fill_types() -> None:
            types_box.clear()
            with types_box:
                for kind in (*state.entity_types, ALERT):
                    ui.checkbox(
                        display_name(kind),
                        value=kind in state.view_filter.kinds,
                        on_change=partial(toggle_kind, kind),
                    ).props("dense").mark(f"type-filter type-{kind}")

        async def set_filter(**changes: Any) -> None:  # noqa: ANN401
            state.view_filter = replace(state.view_filter, **changes)
            await load()

        async def start() -> None:
            """Learn the entity types (nothing drawn), then open on the default view."""
            busy(1)
            try:
                types = await run.io_bound(
                    use_cases.view_graph.execute, project, GraphViewFilter(kinds=frozenset())
                )
            except _GRAPH_ERRORS as error:
                ui.notify(error_text(error), type="negative")
                message.text = error_text(error)
                return
            finally:
                busy(-1)
            await show_view(default_filter(types.entity_types))

        async def show_view(view_filter: GraphViewFilter) -> None:
            """A new set of types, the statuses chosen kept: the type boxes follow it."""
            state.view_filter = replace(
                view_filter, statuses=state.view_filter.statuses, center=None, only_keys=None
            )
            fill_types()
            await load()

        async def show_findings() -> None:
            await show_view(default_filter(state.entity_types))

        async def show_everything() -> None:
            await show_view(GraphViewFilter(kinds=every_type(state.entity_types)))

        async def toggle_kind(kind: str, event: events.ValueChangeEventArguments[bool]) -> None:
            kinds = set(state.view_filter.kinds)
            if event.value:
                kinds.add(kind)
            else:
                kinds.discard(kind)
            await set_filter(kinds=frozenset(kinds))

        async def on_statuses() -> None:
            chosen = frozenset(s for s, box in status_boxes.items() if box.value)
            await set_filter(statuses=chosen)

        async def on_depth() -> None:
            depth = int(depth_select.value or 0)
            center = state.selected if depth else None
            await set_filter(center=center, depth=max(depth, 1))

        async def on_click(event: events.EChartPointClickEventArguments) -> None:
            data = event.data
            if event.data_type == "edge" or not isinstance(data, dict):
                return
            await select(str(data.get("key")))

        async def select(key: str) -> None:
            state.selected = key
            hint.set_visibility(False)
            depth_tooltip.set_visibility(False)
            depth_select.enable()
            if depth_select.value:
                await set_filter(center=key)
            busy(1)
            try:
                found = await run.io_bound(use_cases.view_graph.details, project, key)
            except _GRAPH_ERRORS as error:
                ui.notify(error_text(error), type="negative")
                return
            finally:
                busy(-1)
            await show_details(found)

        async def show_details(found: NodeDetails | None) -> None:
            details.clear()
            details.set_visibility(found is not None)
            if found is None:
                return
            node = found.node
            with details, card("w-full p-4 gap-2"):
                with ui.row().classes("w-full items-center gap-2"):
                    ui.label(node.caption).classes("text-base font-semibold text-slate-900").mark(
                        "node-title"
                    )
                    ui.badge(_category(node)).props("color=primary outline").mark("node-kind")
                    ui.space()
                    ui.button(icon="close", on_click=lambda: details.set_visibility(False)).props(
                        "flat dense round size=sm"
                    ).mark("close-node")
                if node.kind == ENTITY:
                    await entity_facts(node)
                else:
                    for name, value in node.properties.items():
                        ui.label(f"{name}: {cell_text(value)}").classes(
                            "text-sm text-slate-700 break-words"
                        ).mark("node-property")
                    if node.kind == FRAGMENT and found.document is not None:
                        ui.button(
                            t("graph.open_fragment"),
                            icon="description",
                            on_click=partial(open_fragment, node, found.document),
                        ).props("flat dense no-caps size=sm").classes("text-indigo-600").mark(
                            "open-fragment"
                        )
                if found.alerts:
                    ui.label(t("common.alerts")).classes(
                        "text-xs font-semibold uppercase tracking-wider text-slate-500 pt-2"
                    )
                    for alert in found.alerts:
                        severity = t(f"severity.{alert.properties.get('severity')}")
                        ui.label(f"{severity} · {alert.properties.get('message')}").classes(
                            "text-sm text-slate-700"
                        ).mark("node-alert")

        async def entity_facts(node: GraphNode) -> None:
            entity_id = node.properties.get("entity_id")
            if not isinstance(entity_id, int):
                return
            ui.label(t(f"status.{node.properties.get('status')}")).classes("text-xs text-slate-500")
            page = await run.io_bound(
                use_cases.list_facts.execute,
                project,
                FactFilter(entity_ids=frozenset({entity_id})),
                0,
                1,
            )
            for item in page.entities:
                for group in item.attributes:
                    ui.label(group.attribute).classes(
                        "text-xs font-semibold uppercase tracking-wide text-slate-500 pt-1"
                    ).mark("node-attribute")
                    for value in group.values:
                        with ui.row().classes("w-full items-center gap-1 pl-2 flex-wrap"):
                            ui.label(format_value(value.value, value.unit)).classes(
                                "text-sm font-medium text-slate-900"
                            ).mark("node-value")
                            for fact in value.facts:
                                ui.button(
                                    t(
                                        "common.fragment_ref",
                                        document=fact.document_name,
                                        fragment_id=fact.fragment_id,
                                    ),
                                    on_click=partial(
                                        show_source,
                                        panel,
                                        use_cases.get_fragments,
                                        project,
                                        document_id=fact.document_id,
                                        document_name=fact.document_name,
                                        fragment_id=fact.fragment_id,
                                        raw_text=fact.raw_text,
                                    ),
                                ).props("flat dense no-caps size=sm").classes(
                                    "text-indigo-600 font-mono"
                                ).mark(f"node-source fact-{fact.id}")
            facts_url = f"/projects/{project}/facts?entities={entity_id}"
            ui.link(t("graph.open_in_facts"), facts_url).classes(
                "text-sm font-medium text-indigo-600 hover:text-indigo-800 no-underline pt-2"
            ).mark("node-facts-link")

        async def open_fragment(node: GraphNode, document: GraphNode) -> None:
            fragment_id = node.properties.get("fragment_id")
            document_id = document.properties.get("document_id")
            if isinstance(fragment_id, int) and isinstance(document_id, int):
                await show_source(
                    panel,
                    use_cases.get_fragments,
                    project,
                    document_id=document_id,
                    document_name=document.caption,
                    fragment_id=fragment_id,
                    raw_text=None,
                )

        async def run_query() -> None:
            text = str(query_box.value or "")
            run_button.disable()
            busy(1)
            try:
                result = await run.io_bound(use_cases.query_graph.execute, project, text)
            except _QUERY_ERRORS as error:
                result_box.clear()
                with result_box:
                    ui.label(error_text(error)).classes(
                        "text-sm text-negative font-mono whitespace-pre-wrap"
                    ).mark("query-error")
                return
            finally:
                busy(-1)
                run_button.enable()
            state.result = result
            show_result(result)

        def show_result(result: GraphResult) -> None:
            result_box.clear()
            with result_box:
                with ui.row().classes("w-full items-center gap-3"):
                    ui.label(
                        tn("counts.rows", len(result.rows))
                        + (" " + t("graph.truncated") if result.truncated else "")
                    ).classes("text-sm text-slate-600").mark("result-count")
                    ui.space()
                    if result.nodes:
                        ui.button(
                            t("graph.show_in_view"), icon="hub", on_click=show_result_in_view
                        ).props("flat dense no-caps").mark("show-in-view")
                columns = [
                    {"name": f"c{i}", "label": name, "field": f"c{i}", "align": "left"}
                    for i, name in enumerate(result.columns)
                ]
                rows = [
                    {f"c{i}": cell_text(value) for i, value in enumerate(row)}
                    for row in result.rows
                ]
                ui.table(columns=columns, rows=rows).props("dense flat bordered").classes(
                    "w-full"
                ).mark("result-table")

        async def show_result_in_view() -> None:
            if state.result is None:
                return
            keys = {node.key for node in state.result.nodes}
            keys |= {e.source for e in state.result.edges} | {e.target for e in state.result.edges}
            await set_filter(only_keys=frozenset(keys))

        findings_button.on_click(show_findings)
        for control in (layout_select, direction_select, spacing_slider):
            control.on_value_change(on_layout)
        everything_button.on_click(show_everything)
        chart.on_point_click(on_click)
        for box in status_boxes.values():
            box.on_value_change(on_statuses)
        flagged_box.on_value_change(lambda e: set_filter(flagged_only=bool(e.value)))
        sources_box.on_value_change(lambda e: set_filter(sources=bool(e.value)))
        depth_select.on_value_change(on_depth)
        back_button.on_click(lambda: set_filter(only_keys=None))
        run_button.on_click(run_query)
        ui.timer(0, start, once=True)
