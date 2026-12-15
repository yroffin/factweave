"""Graph page: the project as a graph, filtered, with a query box (spec: docs/specs/ui.md,
Graph page).

Every read goes through run.io_bound: it may rebuild the graph first.
"""

import json
from dataclasses import dataclass, field, replace
from functools import partial
from typing import Any

from nicegui import events, run, ui

from factweave.application.documents import OpenProject
from factweave.application.facts import ListFacts
from factweave.application.graph import QueryGraph, ViewGraph
from factweave.application.projects import ReadProjectProfile
from factweave.application.reading import GetFragments, InvalidArgumentError
from factweave.domain.facts import FactFilter, FactStatus
from factweave.domain.graph import (
    ALERT,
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
    GraphViewFilter,
    NodeDetails,
)
from factweave.domain.projects import ProjectName, ProjectNotFoundError
from factweave.infrastructure.web.facts_page import format_value
from factweave.infrastructure.web.i18n import error_text, t, tn
from factweave.infrastructure.web.profile_page import profile_badge
from factweave.infrastructure.web.sources import show_source, source_panel
from factweave.infrastructure.web.theme import back_link, card, page_column

DEFAULT_KINDS = frozenset({"issue", ALERT})
"""Shown when the page opens: issues and alerts."""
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
    read_project_profile: ReadProjectProfile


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


def chart_options(nodes: list[GraphNode], edges: list[GraphEdge]) -> dict[str, Any]:
    """ECharts options of a force-directed graph: one category (colour) per entity
    type, and Alert, Fragment, Document; edge types shown on hover. Nodes are
    identified by their key, as captions repeat (two alerts of the same check); with
    no node there is no series at all, as ECharts fails on an empty graph."""
    if not nodes:
        return {"tooltip": {}, "series": []}
    categories = sorted({_category(node) for node in nodes})
    index = {node.key: i for i, node in enumerate(nodes)}
    return {
        "tooltip": {},
        "legend": [{"data": categories, "type": "scroll", "bottom": 0}],
        "series": [
            {
                "type": "graph",
                "layout": "force",
                "roam": True,
                "draggable": True,
                "force": {"repulsion": 140, "edgeLength": 70},
                "label": {"show": True, "position": "right", "fontSize": 10},
                "edgeSymbol": ["none", "arrow"],
                "edgeSymbolSize": 6,
                "emphasis": {"focus": "adjacency", "edgeLabel": {"show": True, "formatter": "{c}"}},
                "categories": [{"name": name} for name in categories],
                "data": [
                    {
                        "id": node.key,
                        "name": node.caption,
                        "key": node.key,
                        "category": categories.index(_category(node)),
                        "symbolSize": 18 if node.kind == ENTITY else 12,
                        "value": node.kind,
                    }
                    for node in nodes
                ],
                "links": [
                    {"source": index[edge.source], "target": index[edge.target], "value": edge.type}
                    for edge in edges
                ],
            }
        ],
    }


@dataclass
class _State:
    view_filter: GraphViewFilter = field(
        default_factory=lambda: GraphViewFilter(kinds=DEFAULT_KINDS, statuses=frozenset(STATUSES))
    )
    entity_types: tuple[str, ...] = ()
    selected: str | None = None
    result: GraphResult | None = None
    loading: int = 0


class GraphPage:
    """Renders /projects/<name>/graph; one instance serves every client."""

    def __init__(self, use_cases: GraphPageUseCases) -> None:
        self._use_cases = use_cases

    def render(self, name: str) -> None:
        # The page container shrinks to its content, and the chart has no width of
        # its own: without a width set here it gets 0 px and ECharts fails to lay
        # the graph out.
        with page_column("max-w-screen-2xl").style("width: calc(100vw - 2rem)"):
            back_link(f"← {name}", f"/projects/{name}")
            try:
                project = self._use_cases.open_project.execute(name)
            except ProjectNotFoundError as error:
                with card("w-full p-6"):
                    ui.label(error_text(error)).classes("text-negative").mark("not-found")
                return
            profile_badge(self._use_cases.read_project_profile, project)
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
            for text, target, marker in (
                (t("common.facts"), f"/projects/{project}/facts", "facts-link"),
                (t("common.alerts"), f"/projects/{project}/alerts", "alerts-link"),
            ):
                ui.link(text, target).classes(
                    "text-sm font-medium text-indigo-600 hover:text-indigo-800 no-underline"
                ).mark(marker)
        with ui.row().classes("w-full no-wrap items-start gap-5"):
            with card("w-60 shrink-0 p-4 gap-2"):
                ui.label(t("common.entity_types")).classes(
                    "text-xs font-semibold uppercase tracking-wider text-slate-500"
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
            with ui.column().classes("grow min-w-0 gap-2"):
                message = ui.label().classes("text-sm text-slate-500").mark("graph-message")
                chart = ui.echart(chart_options([], []))
                chart.classes("w-full h-[600px]").mark("graph-chart")
                back_button = (
                    ui.button(t("graph.back_to_filters"), icon="filter_alt")
                    .props("flat dense no-caps")
                    .mark("back-to-filters")
                )
                back_button.set_visibility(False)
            with ui.column().classes("w-96 shrink-0 gap-3"):
                details = ui.column().classes("w-full gap-2").mark("node-panel")
                details.set_visibility(False)
                panel = source_panel()

        def use_example(query: str) -> None:
            query_box.value = query

        with card("w-full p-4 gap-3"):
            with ui.row().classes("w-full items-center gap-2"):
                ui.label(t("graph.query_title")).classes("text-sm font-semibold text-slate-900")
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

        async def load() -> None:
            busy(1)
            try:
                view = await run.io_bound(use_cases.view_graph.execute, project, state.view_filter)
            except _GRAPH_ERRORS as error:
                ui.notify(error_text(error), type="negative")
                message.text = error_text(error)
                return
            finally:
                busy(-1)
            info.text = info_text(view.info)
            if view.entity_types != state.entity_types:
                state.entity_types = view.entity_types
                fill_types()
            back_button.set_visibility(state.view_filter.only_keys is not None)
            if view.too_many is not None:
                message.text = t("graph.too_many", count=view.too_many, max=MAX_VIEW_NODES)
                draw([], [])
            else:
                message.text = "" if view.nodes else t("graph.empty")
                draw(view.nodes, view.edges)

        def draw(nodes: list[GraphNode], edges: list[GraphEdge]) -> None:
            chart.options.clear()
            chart.options.update(chart_options(nodes, edges))
            chart.update()

        def fill_types() -> None:
            types_box.clear()
            with types_box:
                for kind in (*state.entity_types, ALERT):
                    ui.checkbox(
                        kind,
                        value=kind in state.view_filter.kinds,
                        on_change=partial(toggle_kind, kind),
                    ).props("dense").mark(f"type-filter type-{kind}")

        async def set_filter(**changes: Any) -> None:  # noqa: ANN401
            state.view_filter = replace(state.view_filter, **changes)
            await load()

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

        chart.on_point_click(on_click)
        for box in status_boxes.values():
            box.on_value_change(on_statuses)
        flagged_box.on_value_change(lambda e: set_filter(flagged_only=bool(e.value)))
        sources_box.on_value_change(lambda e: set_filter(sources=bool(e.value)))
        depth_select.on_value_change(on_depth)
        back_button.on_click(lambda: set_filter(only_keys=None))
        run_button.on_click(run_query)
        ui.timer(0, load, once=True)
