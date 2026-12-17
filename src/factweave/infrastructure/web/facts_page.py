"""Review page: review what the AI assistant proposed (spec: docs/specs/ui.md, Review
page).

The only place where a status changes (ADR 0001).
"""

from collections.abc import Callable
from dataclasses import dataclass, field, replace
from functools import partial

from nicegui import events, run, ui

from factweave.application.checks import ListAlerts, RunChecks
from factweave.application.documents import ListDocuments, OpenProject
from factweave.application.facts import (
    EntityOrder,
    FactsOverview,
    ListFacts,
    ReadFactsOverview,
)
from factweave.application.projects import ReadProjectStatus
from factweave.application.reading import GetFragments, ReadFragmentSources
from factweave.application.review import (
    EntityDecision,
    ResolveConflict,
    ReviewEntity,
    ReviewFact,
    ReviewRelation,
)
from factweave.domain.documents import DocumentStatus
from factweave.domain.facts import (
    EntityAttributes,
    FactFilter,
    FactStatus,
)
from factweave.domain.profiles import ProfileNotFoundError
from factweave.domain.projects import ProjectName, ProjectNotFoundError
from factweave.domain.review import (
    EntityNotFoundError,
    FactNotFoundError,
    RelationNotFoundError,
    ReviewDecision,
    ReviewNotAllowedError,
)
from factweave.infrastructure.web.i18n import error_text, t, tn
from factweave.infrastructure.web.names import display_name
from factweave.infrastructure.web.project_header import (
    ProjectHeader,
    Tab,
    breadcrumb,
    tab_path,
)
from factweave.infrastructure.web.review_cards import (
    FINDING_TYPE,
    CardActions,
    Item,
    entity_card,
    finding_card,
    format_value,
)
from factweave.infrastructure.web.sources import highlighted, show_source, source_panel
from factweave.infrastructure.web.theme import card, page_column

__all__ = [
    "FactsPage",
    "FactsPageUseCases",
    "checks_summary",
    "format_value",
    "highlighted",
    "review_progress",
]

ENTITIES_PER_PAGE = 20
POLL_SECONDS = 5.0
SELECTED = "bg-indigo-50 text-indigo-700 font-medium"
SELECTED_FACT = "ring-2 ring-indigo-500 bg-indigo-50/40 fw-row-selected"
_REVIEW_ERRORS = (
    ReviewNotAllowedError,
    FactNotFoundError,
    RelationNotFoundError,
    EntityNotFoundError,
)
_EVERYTHING = ""
"""Value of the `Show` select showing every status."""


def checks_summary(error: int, warning: int, info: int) -> str:
    """`Checks run: 1 error, 2 warnings, 0 info`."""
    return t(
        "facts.checks_summary",
        errors=tn("counts.errors", error),
        warnings=tn("counts.warnings", warning),
        infos=tn("counts.infos", info),
    )


def review_progress(reviewed: int, total: int) -> None:
    """`<reviewed> of <total> reviewed` over a progress bar."""
    with ui.column().classes("w-full gap-1").mark("review-progress"):
        ui.label(t("overview.reviewed", reviewed=reviewed, total=total)).classes(
            "text-sm text-slate-600 tabular-nums"
        ).mark("reviewed-count")
        ui.linear_progress(
            value=reviewed / total if total else 0, show_value=False, size="8px"
        ).props("rounded color=positive track-color=grey-3")


@dataclass(frozen=True)
class FactsPageUseCases:
    open_project: OpenProject
    list_facts: ListFacts
    read_overview: ReadFactsOverview
    review_fact: ReviewFact
    resolve_conflict: ResolveConflict
    review_entity: ReviewEntity
    review_relation: ReviewRelation
    get_fragments: GetFragments
    read_fragment_sources: ReadFragmentSources
    list_documents: ListDocuments
    run_checks: RunChecks
    list_alerts: ListAlerts
    read_project_status: ReadProjectStatus


@dataclass
class _View:
    """What one client looks at: filters, position, selected row."""

    entity_type: str | None = None
    status: FactStatus | None = FactStatus.PROPOSED
    run_id: int | None = None
    document_id: int | None = None
    text: str = ""
    conflict_only: bool = False
    entity_ids: frozenset[int] | None = None
    """Only these entities (`entities` query parameter, from an alert)."""
    pinned: frozenset[int] | None = None
    """Entities of the page kept shown, whatever their status, once one is reviewed on
    a `To review` page; cleared when the page, a filter or the type changes."""
    offset: int = 0
    total: int = 0
    selected: str | None = None
    """Key of the selected row."""
    shown: list[str] = field(default_factory=list)
    """Keys of the rows shown, in page order (j / k)."""
    items: dict[str, Item] = field(default_factory=dict)
    entities_shown: frozenset[int] = frozenset()
    rows: dict[str, ui.element] = field(default_factory=dict)
    seen_run_id: int | None = None
    """Latest run when the page was opened or refreshed."""

    def fact_filter(self) -> FactFilter:
        return FactFilter(
            entity_type=self.entity_type,
            status=self.status,
            run_id=self.run_id,
            document_id=self.document_id,
            text=self.text.strip() or None,
            conflict_only=self.conflict_only,
            entity_ids=self.entity_ids,
        )

    def narrowed(self) -> bool:
        """True when a filter other than the status narrows the list."""
        return bool(
            self.entity_type
            or self.run_id
            or self.document_id
            or self.text.strip()
            or self.conflict_only
            or self.entity_ids
        )


class FactsPage:
    """Renders /projects/<name>/facts; one instance serves every client."""

    def __init__(self, use_cases: FactsPageUseCases, header: ProjectHeader) -> None:
        self._use_cases = use_cases
        self._header = header

    def render(self, name: str, entities: str = "") -> None:
        """`entities` (query parameter): comma-separated entity ids to show only."""
        with page_column("max-w-screen-2xl") as page:
            try:
                project = self._use_cases.open_project.execute(name)
            except ProjectNotFoundError as error:
                breadcrumb()
                with card("w-full p-6"):
                    ui.label(error_text(error)).classes("text-negative").mark("not-found")
                return
            refresh_tabs = self._header.render(project, Tab.REVIEW)
            ids = frozenset(int(i) for i in entities.split(",") if i.strip().isdigit())
            self._body(page, project, ids or None, refresh_tabs)

    def _body(
        self,
        page: ui.column,
        project: ProjectName,
        entity_ids: frozenset[int] | None,
        refresh_tabs: Callable[[], None],
    ) -> None:
        use_cases = self._use_cases
        view = _View(entity_ids=entity_ids)
        with ui.row().classes("w-full items-center gap-3"):
            ui.label(t("review.title")).classes(
                "text-2xl font-semibold tracking-tight text-slate-900"
            ).mark("review-title")
            ui.space()
            with (
                ui.button("?")
                .props(f'flat round dense aria-label="{t("review.keys_help")}"')
                .classes("text-slate-600 font-semibold")
                .mark("keyboard-help"),
                ui.menu(),
                ui.column().classes("p-3 gap-2").mark("keyboard-hints"),
            ):
                ui.label(t("review.keys_help")).classes("text-sm font-semibold text-slate-700")
                for key, hint in (
                    (t("facts.keys"), t("facts.keys_hint")),
                    ("v", t("facts.hint_validate")),
                    ("r", t("facts.hint_reject")),
                ):
                    with ui.row().classes("items-center gap-2 text-sm text-slate-600"):
                        ui.label(key).classes("fw-kbd")
                        ui.label(hint)

        @ui.refreshable
        def progress() -> None:
            review = use_cases.read_project_status.execute(project).review
            review_progress(review.reviewed, review.total)

        progress()
        overview = use_cases.read_overview.execute(project)
        overview_now = overview
        view.seen_run_id = overview.latest_run_id

        with ui.row().classes(
            "w-full items-center justify-between bg-amber-50 border border-amber-200 "
            "text-amber-900 px-4 py-2.5 rounded-xl"
        ) as banner:
            with ui.row().classes("items-center gap-2"):
                ui.icon("notifications_active", size="sm").classes("text-amber-600")
                ui.label(t("facts.new_facts")).classes("text-sm font-medium").mark(
                    "new-facts-message"
                )
            refresh_button = (
                ui.button(t("common.refresh"), icon="refresh")
                .props("unelevated dense no-caps color=warning size=sm")
                .mark("refresh")
            )
        banner.mark("new-facts-banner").set_visibility(False)

        with ui.row().classes("w-full no-wrap items-start gap-5"):
            with card("w-64 shrink-0 sticky top-4 p-3 gap-2"):
                ui.label(t("common.entity_types")).classes(
                    "text-xs font-semibold uppercase tracking-wider text-slate-400 px-2"
                )
                types_column = ui.column().classes("w-full gap-0.5").mark("types")
            with ui.column().classes("grow min-w-0 gap-4"):
                with card("w-full p-3.5 gap-2"):
                    with ui.row().classes("w-full items-center gap-2.5 flex-wrap"):
                        status_select = (
                            ui.select(
                                {
                                    FactStatus.PROPOSED.value: t("review.show_to_review"),
                                    FactStatus.VALIDATED.value: t("review.show_validated"),
                                    FactStatus.REJECTED.value: t("review.show_rejected"),
                                    _EVERYTHING: t("review.show_everything"),
                                },
                                label=t("review.show"),
                                value=FactStatus.PROPOSED.value,
                            )
                            .props("outlined dense")
                            .classes("w-40")
                            .mark("status-filter")
                        )
                        documents = {
                            d.id: str(d.file_name)
                            for d in use_cases.list_documents.execute(project)
                            if d.status is DocumentStatus.IMPORTED
                        }
                        document_select = (
                            ui.select(
                                {0: t("facts.all_documents"), **documents},
                                label=t("common.document"),
                                value=0,
                            )
                            .props("outlined dense")
                            .classes("w-56")
                            .mark("document-filter")
                        )
                        text_input = (
                            ui.input(t("facts.search_placeholder"))
                            .props("outlined clearable dense debounce=300")
                            .classes("grow min-w-48")
                            .mark("text-filter")
                        )
                    with (
                        ui.expansion(t("review.more_filters"), icon="tune")
                        .classes("w-full text-sm text-slate-600")
                        .props("dense")
                        .mark("more-filters"),
                        ui.row().classes("w-full items-center gap-2.5 flex-wrap pt-1"),
                    ):
                        run_select = (
                            ui.select({0: t("facts.all_runs")}, label=t("facts.run"), value=0)
                            .props("outlined dense")
                            .classes("w-56")
                            .mark("run-filter")
                        )
                        conflict_box = (
                            ui.checkbox(t("facts.conflicts_only"))
                            .props("dense")
                            .mark("conflict-filter")
                        )
                    with ui.row().classes(
                        "w-full items-center border-t border-slate-100 pt-2 gap-1"
                    ):
                        previous_button = (
                            ui.button(t("common.previous"), icon="chevron_left")
                            .props("flat dense no-caps")
                            .mark("previous")
                        )
                        counter = (
                            ui.label()
                            .classes("text-sm text-slate-600 tabular-nums px-2")
                            .mark("counter")
                        )
                        next_button = (
                            ui.button(t("common.next"), icon="chevron_right")
                            .props("flat dense no-caps")
                            .mark("next")
                        )
                entity_row: ui.row | None = None
                if view.entity_ids is not None:
                    with ui.row().classes(
                        "w-full items-center gap-2 text-sm text-slate-600"
                    ) as entity_row:
                        ui.label(
                            t(
                                "facts.entity_filter",
                                ids=", ".join(str(i) for i in sorted(view.entity_ids)),
                            )
                        ).classes("font-medium").mark("entity-filter")
                        ui.button(
                            t("facts.show_all"), icon="close", on_click=lambda: clear_entities()
                        ).props("flat dense no-caps size=sm").mark("clear-entity-filter")
                cards = ui.column().classes("w-full gap-4").mark("entities")
            panel = source_panel()

        def fill_runs(current: FactsOverview) -> None:
            options: dict[int, str] = {0: t("facts.all_runs")}
            for item in current.runs:
                label = t(
                    "facts.run_option",
                    run_id=item.id,
                    created_at=f"{item.info.created_at:%Y-%m-%d %H:%M}",
                )
                if item.info.client_name:
                    label += f" · {item.info.client_name}"
                options[item.id] = label
            run_select.set_options(options, value=view.run_id or 0)

        def fill_types(current: FactsOverview) -> None:
            types_column.clear()

            def entry(text: str, entity_type: str | None, marker: str) -> ui.button:
                button = ui.button(on_click=partial(choose_type, entity_type))
                button.props("flat no-caps dense align=left").classes(
                    "w-full rounded-lg text-sm text-slate-700 px-2"
                ).mark(marker)
                if view.entity_type == entity_type:
                    button.classes(SELECTED)
                with button, ui.row().classes("w-full items-center gap-2 no-wrap"):
                    ui.label(text).classes("grow text-left").mark("type-name")
                return button

            with types_column:
                entry(t("facts.all_types"), None, "type-all")
                for counts in current.types:
                    name = counts.entity_type
                    shown = t("review.findings") if name == FINDING_TYPE else display_name(name)
                    button = entry(shown, name, f"type-entry type-{name}")
                    with button:
                        ui.tooltip(
                            t(
                                "review.type_counts",
                                type=name,
                                proposed=counts.proposed,
                                validated=counts.validated,
                                rejected=counts.rejected,
                            )
                        )
                    with button.default_slot.children[0]:
                        if counts.proposed:
                            ui.label(tn("review.to_review", counts.proposed)).classes(
                                "text-xs text-slate-500 tabular-nums shrink-0"
                            ).mark("type-count")
                        else:
                            ui.icon("check", size="xs").classes("text-emerald-600").mark(
                                "type-done"
                            )

        def page_of(fact_filter: FactFilter, offset: int) -> tuple[list[EntityAttributes], int]:
            listed = use_cases.list_facts.execute(
                project, fact_filter, offset, ENTITIES_PER_PAGE, EntityOrder.REVIEW
            )
            return listed.entities, listed.total

        def show() -> None:
            if view.pinned is not None:
                pinned_filter = replace(view.fact_filter(), status=None, entity_ids=view.pinned)
                entities, _ = page_of(pinned_filter, 0)
                total = view.total
            else:
                entities, total = page_of(view.fact_filter(), view.offset)
                view.total = total
            alert_counts = use_cases.list_alerts.open_by_entity(project)
            first = view.offset + 1 if entities else 0
            counter.text = t(
                "common.range",
                first=first,
                last=view.offset + len(entities),
                total=total,
            )
            previous_button.set_enabled(view.offset > 0)
            next_button.set_enabled(view.offset + ENTITIES_PER_PAGE < total)
            fragment_ids = [
                fragment_id
                for item in entities
                for fragment_id in (
                    *(f.fragment_id for g in item.attributes for v in g.values for f in v.facts),
                    *(r.fragment_id for r in item.relations),
                )
            ]
            sources = {
                s.fragment_id: s
                for s in use_cases.read_fragment_sources.execute(project, fragment_ids)
            }
            view.shown = []
            view.entities_shown = frozenset(item.entity.id for item in entities)
            view.items = {}
            view.rows.clear()
            cards.clear()
            actions = replace(base_actions, sources=sources)
            with cards:
                if not entities:
                    empty_state()
                for item in entities:
                    alerts = alert_counts.get(item.entity.id, 0)
                    if item.entity.type == FINDING_TYPE:
                        finding_card(project, item, actions, alerts)
                    else:
                        entity_card(project, item, actions, alerts)
            if view.selected not in view.shown:
                view.selected = view.shown[0] if view.shown else None
            mark_selected()

        def empty_state() -> None:
            review = use_cases.read_project_status.execute(project).review
            with card("w-full p-10 items-center text-center gap-3").mark("empty-state"):
                ui.icon("fact_check", size="lg").classes("text-slate-300")
                if review.total == 0:
                    ui.label(t("review.nothing_yet")).classes("text-sm text-slate-500").mark(
                        "no-entity"
                    )
                    ui.link(t("review.go_overview"), tab_path(project, Tab.OVERVIEW)).classes(
                        "text-sm font-medium text-indigo-600 no-underline"
                    ).mark("go-overview")
                elif view.status is FactStatus.PROPOSED and not view.narrowed():
                    ui.label(t("review.all_reviewed")).classes(
                        "text-base font-medium text-emerald-700"
                    ).mark("no-entity")
                    with ui.row().classes("items-center gap-2"):
                        ui.link(t("overview.see_alerts"), tab_path(project, Tab.ALERTS)).classes(
                            "text-sm font-medium text-indigo-600 no-underline"
                        ).mark("see-alerts")
                        button = (
                            ui.button(t("common.run_checks"), icon="rule")
                            .props("unelevated no-caps color=primary")
                            .mark("run-checks")
                        )
                        button.on_click(lambda: run_all_checks(button))
                else:
                    ui.label(t("facts.no_match")).classes("text-sm text-slate-500").mark(
                        "no-entity"
                    )

        def mark_selected() -> None:
            for key, row in view.rows.items():
                if key == view.selected:
                    row.classes(SELECTED_FACT)
                else:
                    row.classes(remove=SELECTED_FACT)

        def select(key: str) -> None:
            view.selected = key
            mark_selected()

        def register(key: str, row: ui.element, item: Item) -> None:
            view.shown.append(key)
            view.items[key] = item
            view.rows[key] = row
            row.on("click", partial(select, key))

        def refresh_all() -> None:
            nonlocal overview_now
            overview_now = use_cases.read_overview.execute(project)
            fill_types(overview_now)
            fill_runs(overview_now)
            progress.refresh()
            refresh_tabs()
            show()

        def from_start() -> None:
            view.offset = 0
            view.pinned = None
            view.selected = None
            show()

        def choose_type(entity_type: str | None) -> None:
            view.entity_type = entity_type
            fill_types(overview_now)
            from_start()

        def on_filters() -> None:
            raw_status = status_select.value or None
            view.status = None if raw_status is None else FactStatus(raw_status)
            view.run_id = run_select.value or None
            view.document_id = document_select.value or None
            view.conflict_only = bool(conflict_box.value)
            view.text = text_input.value or ""
            from_start()

        def clear_entities() -> None:
            view.entity_ids = None
            if entity_row is not None:
                entity_row.set_visibility(False)
            from_start()

        async def run_all_checks(button: ui.button) -> None:
            button.disable()
            try:
                result = await run.io_bound(use_cases.run_checks.execute, project)
            except ProfileNotFoundError as error:
                ui.notify(error_text(error), type="negative")
            else:
                counts = result.counts
                ui.notify(checks_summary(counts.error, counts.warning, counts.info))
                refresh_tabs()
            finally:
                button.enable()

        def go(offset: int, select_last: bool = False) -> None:
            if view.pinned is not None and offset > view.offset:
                # The entities reviewed on this page left the list: the next ones moved up.
                still = page_of(replace(view.fact_filter(), entity_ids=view.pinned), 0)[1]
                offset -= len(view.pinned) - still
            view.offset = max(0, offset)
            view.pinned = None
            view.selected = None
            show()
            if select_last and view.shown:
                select(view.shown[-1])

        async def act(call: Callable[[], object], done: str | None = None) -> None:
            if view.status is FactStatus.PROPOSED and view.pinned is None:
                view.pinned = view.entities_shown
            try:
                await run.io_bound(call)
            except _REVIEW_ERRORS as error:
                ui.notify(error_text(error), type="negative")
            else:
                if done:
                    ui.notify(done)
            refresh_all()

        async def ask_note(title: str) -> str | None:
            """The note typed in a Reject dialog; None when cancelled."""
            with page, ui.dialog() as dialog, card("p-5 gap-3 min-w-80"):
                ui.label(title).classes("text-lg font-semibold text-slate-900").mark("reject-title")
                note = (
                    ui.input(t("common.note_optional"))
                    .props("outlined dense")
                    .classes("w-full")
                    .mark("reject-note")
                )
                with ui.row().classes("w-full justify-end gap-2 pt-2"):
                    ui.button(t("common.cancel"), on_click=lambda: dialog.submit(None)).props(
                        "flat no-caps"
                    ).mark("cancel-reject")
                    ui.button(
                        t("common.reject"), on_click=lambda: dialog.submit(note.value or "")
                    ).props("unelevated no-caps color=negative").mark("confirm-reject")
            result = await dialog
            dialog.delete()
            return result if isinstance(result, str) else None

        async def review_facts(
            fact_ids: tuple[int, ...], decision: ReviewDecision, ask: bool = False
        ) -> None:
            note = None
            if ask:
                note = await ask_note(t("review.reject_value_title"))
                if note is None:
                    return

            def call() -> None:
                for fact_id in fact_ids:
                    use_cases.review_fact.execute(project, fact_id, decision, note)

            await act(call)

        async def resolve(fact_id: int) -> None:
            await act(lambda: use_cases.resolve_conflict.execute(project, fact_id))

        async def review_entity(entity_id: int, decision: EntityDecision) -> None:
            note = None
            if decision is EntityDecision.REJECT:
                note = await ask_note(t("facts.reject_entity_title", entity_id=entity_id))
                if note is None:
                    return
            await act(lambda: use_cases.review_entity.execute(project, entity_id, decision, note))

        async def confirm_finding(item: EntityAttributes) -> None:
            """Every fact and every relation of the finding validated."""

            def call() -> None:
                use_cases.review_entity.execute(
                    project, item.entity.id, EntityDecision.VALIDATE, None
                )
                for relation in item.relations:
                    if relation.status is FactStatus.PROPOSED:
                        use_cases.review_relation.execute(
                            project, relation.id, ReviewDecision.VALIDATE, None
                        )

            await act(call)

        async def undo_entity(item: EntityAttributes) -> None:
            """Every reviewed fact and relation of the entity back to proposed."""

            def call() -> None:
                for group in item.attributes:
                    for value in group.values:
                        for fact in value.facts:
                            if fact.status is not FactStatus.PROPOSED:
                                use_cases.review_fact.execute(
                                    project, fact.id, ReviewDecision.UNDO, None
                                )
                for relation in item.relations:
                    if relation.status is not FactStatus.PROPOSED:
                        use_cases.review_relation.execute(
                            project, relation.id, ReviewDecision.UNDO, None
                        )

            await act(call)

        async def review_relation(
            relation_id: int, decision: ReviewDecision, ask: bool = False
        ) -> None:
            note = None
            if ask:
                note = await ask_note(t("facts.reject_relation_title", relation_id=relation_id))
                if note is None:
                    return
            await act(
                lambda: use_cases.review_relation.execute(project, relation_id, decision, note)
            )

        async def open_source(
            fragment_id: int, document_id: int, document_name: str, raw_text: str | None
        ) -> None:
            await show_source(
                panel,
                use_cases.get_fragments,
                project,
                document_id=document_id,
                document_name=document_name,
                fragment_id=fragment_id,
                raw_text=raw_text,
            )

        base_actions = CardActions(
            review_facts=review_facts,
            resolve=resolve,
            review_entity=review_entity,
            confirm_finding=confirm_finding,
            undo_entity=undo_entity,
            review_relation=review_relation,
            open_source=open_source,
            select=select,
            register=register,
            sources={},
        )

        async def on_key(event: events.KeyEventArguments) -> None:
            if not event.action.keydown or event.modifiers.ctrl or event.modifiers.meta:
                return
            key = str(event.key.name).lower()
            index = view.shown.index(view.selected) if view.selected in view.shown else -1
            if key == "j":
                if index + 1 < len(view.shown):
                    select(view.shown[index + 1])
                elif view.offset + ENTITIES_PER_PAGE < view.total:
                    go(view.offset + ENTITIES_PER_PAGE)
            elif key == "k":
                if index > 0:
                    select(view.shown[index - 1])
                elif view.offset > 0:
                    go(max(0, view.offset - ENTITIES_PER_PAGE), select_last=True)
            elif key in ("v", "r") and view.selected is not None:
                item = view.items[view.selected]
                if not item.pending:
                    ui.notify(t("review.already_reviewed"))
                    return
                await (item.validate() if key == "v" else item.reject())

        async def check_new_runs() -> None:
            current = await run.io_bound(use_cases.read_overview.execute, project)
            if current.latest_run_id != view.seen_run_id:
                banner.set_visibility(True)

        def on_refresh() -> None:
            view.pinned = None
            refresh_all()
            view.seen_run_id = overview_now.latest_run_id
            banner.set_visibility(False)

        refresh_button.on_click(on_refresh)
        previous_button.on_click(lambda: go(view.offset - ENTITIES_PER_PAGE))
        next_button.on_click(lambda: go(view.offset + ENTITIES_PER_PAGE))
        for element in (status_select, run_select, document_select, conflict_box, text_input):
            element.on_value_change(on_filters)
        ui.keyboard(on_key=on_key, ignore=["input", "select", "textarea"]).mark("keyboard")
        ui.timer(POLL_SECONDS, check_new_runs)
        fill_types(overview)
        fill_runs(overview)
        show()
