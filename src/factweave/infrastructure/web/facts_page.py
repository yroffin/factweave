"""Facts page: review what the MCP client proposed (spec: docs/specs/ui.md, Facts page).

The only place where a status changes (ADR 0001).
"""

import html
import json
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from functools import partial

from nicegui import events, run, ui

from factweave.application.documents import ListDocuments, OpenProject
from factweave.application.facts import (
    EntityOrder,
    FactsOverview,
    ListFacts,
    ReadFactsOverview,
)
from factweave.application.reading import GetFragments
from factweave.application.review import (
    EntityDecision,
    ResolveConflict,
    ReviewEntity,
    ReviewFact,
    ReviewRelation,
)
from factweave.domain.documents import DocumentStatus, FragmentNotFoundError
from factweave.domain.facts import (
    Agreement,
    AttributeFacts,
    AttributeValue,
    EntityAttributes,
    Fact,
    FactFilter,
    FactStatus,
    Relation,
)
from factweave.domain.projects import ProjectName, ProjectNotFoundError
from factweave.domain.review import (
    EntityNotFoundError,
    FactNotFoundError,
    RelationNotFoundError,
    ReviewDecision,
    ReviewNotAllowedError,
)
from factweave.domain.validation import RawValue
from factweave.infrastructure.web.theme import back_link, card, page_column

ENTITIES_PER_PAGE = 20
POLL_SECONDS = 5.0
ALL_TYPES = "All types"
NO_FACT_MESSAGE = "No fact yet."
NO_MATCH_MESSAGE = "No entity matches the filters."
NEW_FACTS_MESSAGE = "An MCP run wrote new facts since the page was opened."
SELECTED = "bg-indigo-50 text-indigo-700 font-medium"
SELECTED_FACT = "ring-2 ring-indigo-500 bg-indigo-50/40"
_STATUS_COLORS = {
    FactStatus.PROPOSED: "grey",
    FactStatus.VALIDATED: "positive",
    FactStatus.REJECTED: "negative",
}
_REVIEW_ERRORS = (
    ReviewNotAllowedError,
    FactNotFoundError,
    RelationNotFoundError,
    EntityNotFoundError,
)


def format_value(value: RawValue, unit: str | None) -> str:
    """A fact value as the page shows it, followed by its unit."""
    if isinstance(value, bool):
        text = "true" if value else "false"
    elif isinstance(value, str):
        text = value
    elif isinstance(value, list):
        text = ", ".join(str(item) for item in value)
    elif isinstance(value, float) and value.is_integer():
        text = str(int(value))
    else:
        text = json.dumps(value, ensure_ascii=False)
    return f"{text} {unit}" if unit else text


def highlighted(text: str, raw_text: str | None) -> tuple[str, bool]:
    """The fragment text as HTML (escaped) with the raw text in <mark>, and whether it
    was found: as written first, else ignoring case and runs of white space."""
    if raw_text and raw_text.strip():
        start = text.find(raw_text)
        end = start + len(raw_text)
        if start < 0:
            words = [re.escape(word) for word in raw_text.split()]
            match = re.search(r"\s+".join(words), text, re.IGNORECASE)
            start, end = (match.start(), match.end()) if match else (-1, -1)
        if start >= 0:
            marked = (
                html.escape(text[:start])
                + "<mark>"
                + html.escape(text[start:end])
                + "</mark>"
                + html.escape(text[end:])
            )
            return marked, True
    return html.escape(text), False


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
    list_documents: ListDocuments


@dataclass
class _View:
    """What one client looks at: filters, position, selected fact."""

    entity_type: str | None = None
    status: FactStatus | None = None
    run_id: int | None = None
    document_id: int | None = None
    text: str = ""
    conflict_only: bool = False
    offset: int = 0
    total: int = 0
    selected: int | None = None
    """Id of the selected fact."""
    shown: list[int] = field(default_factory=list)
    """Ids of the facts shown, in page order (j / k)."""
    statuses: dict[int, FactStatus] = field(default_factory=dict)
    """Status of each fact shown."""
    rows: dict[int, ui.element] = field(default_factory=dict)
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
        )


def _status_badge(status: FactStatus, marker: str) -> None:
    ui.badge(status.value, color=_STATUS_COLORS[status]).props("outline").mark(marker)


class FactsPage:
    """Renders /projects/<name>/facts; one instance serves every client."""

    def __init__(self, use_cases: FactsPageUseCases) -> None:
        self._use_cases = use_cases

    def render(self, name: str) -> None:
        with page_column("max-w-screen-2xl") as page:
            back_link(f"← {name}", f"/projects/{name}")
            try:
                project = self._use_cases.open_project.execute(name)
            except ProjectNotFoundError as error:
                with card("w-full p-6"):
                    ui.label(str(error)).classes("text-negative").mark("not-found")
                return
            ui.label(f"Facts of {project}").classes(
                "text-2xl font-semibold tracking-tight text-slate-900"
            )
            self._body(page, project)

    def _body(self, page: ui.column, project: ProjectName) -> None:
        use_cases = self._use_cases
        view = _View()
        overview = use_cases.read_overview.execute(project)
        overview_now = overview
        view.seen_run_id = overview.latest_run_id

        with ui.row().classes(
            "w-full items-center justify-between bg-amber-50 border border-amber-200 "
            "text-amber-900 px-4 py-2.5 rounded-xl"
        ) as banner:
            with ui.row().classes("items-center gap-2"):
                ui.icon("notifications_active", size="sm").classes("text-amber-600")
                ui.label(NEW_FACTS_MESSAGE).classes("text-sm font-medium").mark("new-facts-message")
            refresh_button = (
                ui.button("Refresh", icon="refresh")
                .props("unelevated dense no-caps color=warning size=sm")
                .mark("refresh")
            )
        banner.mark("new-facts-banner").set_visibility(False)

        with ui.row().classes("w-full no-wrap items-start gap-5"):
            with card("w-60 shrink-0 sticky top-4 p-3 gap-2"):
                ui.label("Entity types").classes(
                    "text-xs font-semibold uppercase tracking-wider text-slate-400 px-2"
                )
                types_column = ui.column().classes("w-full gap-0.5").mark("types")
            with ui.column().classes("grow min-w-0 gap-4"):
                with card("w-full p-3.5 gap-3"):
                    with ui.row().classes("w-full items-center gap-2.5 flex-wrap"):
                        status_select = (
                            ui.select(
                                {"": "All statuses", **{s.value: s.value for s in FactStatus}},
                                label="Status",
                                value="",
                            )
                            .props("outlined dense")
                            .classes("w-36")
                            .mark("status-filter")
                        )
                        run_select = (
                            ui.select({0: "All runs"}, label="Run", value=0)
                            .props("outlined dense")
                            .classes("w-56")
                            .mark("run-filter")
                        )
                        documents = {
                            d.id: str(d.file_name)
                            for d in use_cases.list_documents.execute(project)
                            if d.status is DocumentStatus.IMPORTED
                        }
                        document_select = (
                            ui.select({0: "All documents", **documents}, label="Document", value=0)
                            .props("outlined dense")
                            .classes("w-56")
                            .mark("document-filter")
                        )
                        conflict_box = (
                            ui.checkbox("Conflicts only").props("dense").mark("conflict-filter")
                        )
                        text_input = (
                            ui.input("Search labels and values")
                            .props("outlined clearable dense debounce=300")
                            .classes("grow min-w-48")
                            .mark("text-filter")
                        )
                    with ui.row().classes(
                        "w-full items-center justify-between border-t border-slate-100 "
                        "pt-2.5 flex-wrap gap-2"
                    ):
                        with ui.row().classes("items-center gap-1"):
                            previous_button = (
                                ui.button("Previous", icon="chevron_left")
                                .props("flat dense no-caps")
                                .mark("previous")
                            )
                            counter = (
                                ui.label()
                                .classes("text-sm text-slate-600 tabular-nums px-2")
                                .mark("counter")
                            )
                            next_button = (
                                ui.button("Next", icon="chevron_right")
                                .props("flat dense no-caps")
                                .mark("next")
                            )
                        with ui.row().classes("items-center gap-3 text-xs text-slate-500"):
                            for key, hint in (
                                ("j / k", "next / prev"),
                                ("v", "validate"),
                                ("r", "reject"),
                            ):
                                with ui.row().classes("items-center gap-1"):
                                    ui.label(key).classes("fw-kbd")
                                    ui.label(hint)
                cards = ui.column().classes("w-full gap-4").mark("entities")
            source_panel = ui.column().classes("w-96 shrink-0 sticky top-4").mark("source-panel")
            source_panel.set_visibility(False)

        def fill_runs(current: FactsOverview) -> None:
            options: dict[int, str] = {0: "All runs"}
            for item in current.runs:
                label = f"Run {item.id} · {item.info.created_at:%Y-%m-%d %H:%M}"
                if item.info.client_name:
                    label += f" · {item.info.client_name}"
                options[item.id] = label
            run_select.set_options(options, value=view.run_id or 0)

        def fill_types(current: FactsOverview) -> None:
            types_column.clear()

            def entry(text: str, entity_type: str | None) -> ui.button:
                button = ui.button(text, on_click=partial(choose_type, entity_type))
                button.props("flat no-caps dense align=left").classes(
                    "w-full rounded-lg text-sm text-slate-700 px-2 tabular-nums"
                )
                if view.entity_type == entity_type:
                    button.classes(SELECTED)
                return button

            with types_column:
                entry(ALL_TYPES, None).mark("type-all")
                for counts in current.types:
                    entry(
                        f"{counts.entity_type} · {counts.proposed} / {counts.validated} / "
                        f"{counts.rejected}",
                        counts.entity_type,
                    ).mark("type-entry")
                ui.label("proposed / validated / rejected").classes(
                    "text-xs text-slate-400 px-2 pt-2 border-t border-slate-100 mt-1"
                )

        def show() -> None:
            listed = use_cases.list_facts.execute(
                project, view.fact_filter(), view.offset, ENTITIES_PER_PAGE, EntityOrder.REVIEW
            )
            view.total = listed.total
            first = view.offset + 1 if listed.entities else 0
            counter.text = f"{first}\u2013{view.offset + len(listed.entities)} of {listed.total}"
            previous_button.set_enabled(view.offset > 0)
            next_button.set_enabled(listed.next_offset is not None)
            view.shown = []
            view.statuses = {}
            view.rows.clear()  # shared with the card actions
            cards.clear()
            with cards:
                if not listed.entities:
                    message = (
                        NO_FACT_MESSAGE
                        if overview_now.latest_run_id is None
                        else (NO_MATCH_MESSAGE)
                    )
                    with card("w-full p-10 items-center text-center gap-2"):
                        ui.icon("fact_check", size="lg").classes("text-slate-300")
                        ui.label(message).classes("text-sm text-slate-500").mark("no-entity")
                for item in listed.entities:
                    self._card(item, actions)
                    for group in item.attributes:
                        for value in group.values:
                            for fact in value.facts:
                                view.shown.append(fact.id)
                                view.statuses[fact.id] = fact.status
            if view.selected not in view.shown:
                view.selected = view.shown[0] if view.shown else None
            mark_selected()

        def mark_selected() -> None:
            for fact_id, row in view.rows.items():
                if fact_id == view.selected:
                    row.classes(SELECTED_FACT)
                else:
                    row.classes(remove=SELECTED_FACT)

        def select(fact_id: int) -> None:
            view.selected = fact_id
            mark_selected()

        def refresh_all() -> None:
            nonlocal overview_now
            overview_now = use_cases.read_overview.execute(project)
            fill_types(overview_now)
            fill_runs(overview_now)
            show()

        def from_start() -> None:
            view.offset = 0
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

        def go(offset: int, select_last: bool = False) -> None:
            view.offset = offset
            view.selected = None
            show()
            if select_last and view.shown:
                select(view.shown[-1])

        async def act(call: Callable[[], object], done: str | None = None) -> None:
            try:
                await run.io_bound(call)
            except _REVIEW_ERRORS as error:
                ui.notify(str(error), type="negative")
            else:
                if done:
                    ui.notify(done)
            refresh_all()

        async def ask_note(title: str) -> str | None:
            """The note typed in a Reject dialog; None when cancelled."""
            with page, ui.dialog() as dialog, card("p-5 gap-3 min-w-80"):
                ui.label(title).classes("text-lg font-semibold text-slate-900").mark("reject-title")
                note = (
                    ui.input("Note (optional)")
                    .props("outlined dense")
                    .classes("w-full")
                    .mark("reject-note")
                )
                with ui.row().classes("w-full justify-end gap-2 pt-2"):
                    ui.button("Cancel", on_click=lambda: dialog.submit(None)).props(
                        "flat no-caps"
                    ).mark("cancel-reject")
                    ui.button("Reject", on_click=lambda: dialog.submit(note.value or "")).props(
                        "unelevated no-caps color=negative"
                    ).mark("confirm-reject")
            result = await dialog
            dialog.delete()
            return result if isinstance(result, str) else None

        async def review_fact(fact_id: int, decision: ReviewDecision, ask: bool = False) -> None:
            note = None
            if ask:
                note = await ask_note(f"Reject fact {fact_id}?")
                if note is None:
                    return
            view.selected = fact_id
            await act(lambda: use_cases.review_fact.execute(project, fact_id, decision, note))

        async def resolve(fact_id: int) -> None:
            await act(lambda: use_cases.resolve_conflict.execute(project, fact_id))

        async def review_entity(entity_id: int, decision: EntityDecision) -> None:
            note = None
            if decision is EntityDecision.REJECT:
                note = await ask_note(f"Reject entity {entity_id}, its facts and relations?")
                if note is None:
                    return
            await act(lambda: use_cases.review_entity.execute(project, entity_id, decision, note))

        async def review_relation(
            relation_id: int, decision: ReviewDecision, ask: bool = False
        ) -> None:
            note = None
            if ask:
                note = await ask_note(f"Reject relation {relation_id}?")
                if note is None:
                    return
            await act(
                lambda: use_cases.review_relation.execute(project, relation_id, decision, note)
            )

        async def open_source(fact: Fact) -> None:
            select(fact.id)
            try:
                selection = await run.io_bound(
                    use_cases.get_fragments.execute, project, [fact.fragment_id]
                )
            except FragmentNotFoundError as error:
                ui.notify(str(error), type="negative")
                return
            [fragment] = selection.fragments
            source_panel.clear()
            with source_panel, card("w-full p-0 overflow-hidden"):
                with ui.row().classes(
                    "w-full items-center justify-between px-4 py-3 bg-slate-50 border-b "
                    "border-slate-100"
                ):
                    ui.label(fact.document_name).classes(
                        "text-base font-semibold text-slate-900"
                    ).mark("source-document")
                    ui.button(
                        "Close", icon="close", on_click=lambda: source_panel.set_visibility(False)
                    ).props("flat dense no-caps size=sm").classes("text-slate-600").mark(
                        "close-source"
                    )
                with ui.column().classes("w-full p-4 gap-3"):
                    with ui.row().classes("items-center gap-2 text-xs text-slate-500 flex-wrap"):
                        ui.label(f"#{fragment.id}").classes(
                            "font-mono px-2 py-0.5 rounded bg-slate-100 text-slate-700"
                        ).mark("source-fragment-id")
                        if fragment.pages:
                            pages = ", ".join(str(page) for page in fragment.pages)
                            ui.label(f"p. {pages}").classes("tabular-nums").mark("source-pages")
                        if fragment.headings:
                            ui.label(" > ".join(fragment.headings)).classes(
                                "font-medium text-slate-600"
                            ).mark("source-headings")
                    content, found = highlighted(fragment.text, fact.raw_text)
                    ui.html(content).classes(
                        "fw-source whitespace-pre-wrap text-sm leading-relaxed text-slate-800 "
                        "bg-slate-50 p-3 rounded-lg border border-slate-200 "
                        "max-h-[60vh] overflow-y-auto"
                    ).mark("source-text")
                    if fact.raw_text and not found:
                        ui.label("Raw text not found in the fragment").classes(
                            "text-xs text-warning font-medium"
                        ).mark("raw-text-not-found")
                    ui.link(
                        "Open in the document",
                        f"/projects/{project}/documents/{fact.document_id}?fragment={fragment.id}",
                    ).classes(
                        "text-sm font-medium text-indigo-600 hover:text-indigo-800 no-underline"
                    ).mark("source-link")
            source_panel.set_visibility(True)

        actions = _CardActions(
            review_fact=review_fact,
            resolve=resolve,
            review_entity=review_entity,
            review_relation=review_relation,
            open_source=open_source,
            select=select,
            rows=view.rows,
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
                if view.statuses.get(view.selected) is not FactStatus.PROPOSED:
                    ui.notify(f"Fact {view.selected} is already reviewed: undo it first")
                    return
                decision = ReviewDecision.VALIDATE if key == "v" else ReviewDecision.REJECT
                await review_fact(view.selected, decision)

        async def check_new_runs() -> None:
            current = await run.io_bound(use_cases.read_overview.execute, project)
            if current.latest_run_id != view.seen_run_id:
                banner.set_visibility(True)

        def on_refresh() -> None:
            refresh_all()
            view.seen_run_id = overview_now.latest_run_id
            banner.set_visibility(False)

        refresh_button.on_click(on_refresh)
        previous_button.on_click(lambda: go(max(0, view.offset - ENTITIES_PER_PAGE)))
        next_button.on_click(lambda: go(view.offset + ENTITIES_PER_PAGE))
        for element in (status_select, run_select, document_select, conflict_box, text_input):
            element.on_value_change(on_filters)
        ui.keyboard(on_key=on_key, ignore=["input", "select", "textarea"]).mark("keyboard")
        ui.timer(POLL_SECONDS, check_new_runs)
        fill_types(overview)
        fill_runs(overview)
        show()

    def _card(self, item: EntityAttributes, actions: "_CardActions") -> None:
        entity = item.entity
        with card("w-full p-0 overflow-hidden").mark(f"entity-card entity-{entity.id}"):
            with ui.row().classes(
                "w-full items-center gap-2.5 px-4 py-3 bg-slate-50/80 border-b border-slate-100 "
                "flex-wrap"
            ):
                ui.label(entity.label).classes("text-base font-semibold text-slate-900").mark(
                    "entity-label"
                )
                ui.badge(entity.type).props("color=primary outline").mark("entity-type")
                _status_badge(entity.status, f"entity-status entity-{entity.id}")
                ui.label(f"run {entity.run_id}").classes("text-xs text-slate-500 font-mono")
                ui.space()
                if entity.status is not FactStatus.REJECTED:
                    ui.button(
                        "Validate all",
                        icon="done_all",
                        on_click=partial(actions.review_entity, entity.id, EntityDecision.VALIDATE),
                    ).props("flat dense no-caps size=sm color=positive").mark(
                        f"validate-entity entity-{entity.id}"
                    )
                    ui.button(
                        "Reject entity",
                        icon="block",
                        on_click=partial(actions.review_entity, entity.id, EntityDecision.REJECT),
                    ).props("flat dense no-caps size=sm color=negative").mark(
                        f"reject-entity entity-{entity.id}"
                    )
            with ui.column().classes("w-full p-4 gap-3"):
                for group in item.attributes:
                    self._attribute(group, actions)
                for relation in item.relations:
                    self._relation(relation, actions)

    def _attribute(self, group: AttributeFacts, actions: "_CardActions") -> None:
        conflict = group.agreement is Agreement.CONFLICT
        with (
            ui.column()
            .classes("w-full gap-1.5 border-t border-slate-100 pt-3 first:border-t-0 first:pt-0")
            .mark("attribute")
        ):
            with ui.row().classes("items-center gap-2"):
                ui.label(group.attribute).classes(
                    "text-xs font-semibold uppercase tracking-wide text-slate-500"
                ).mark("attribute-name")
                if group.agreement is not None:
                    ui.badge(group.agreement.value, color="negative" if conflict else "grey").props(
                        "outline"
                    ).mark(f"agreement-{group.agreement.value}")
            for value in group.values:
                self._value(value, conflict, actions)

    def _value(self, value: AttributeValue, conflict: bool, actions: "_CardActions") -> None:
        with ui.column().classes("w-full gap-1 pl-2").mark("value"):
            with ui.row().classes("items-center gap-2.5"):
                ui.label(format_value(value.value, value.unit)).classes(
                    "text-sm font-medium text-slate-900"
                ).mark("value-text")
                counted = [f for f in value.facts if f.status is not FactStatus.REJECTED]
                if conflict and counted:
                    ui.button(
                        "Choose this value",
                        icon="check_circle",
                        on_click=partial(actions.resolve, counted[0].id),
                    ).props("unelevated dense no-caps size=sm color=primary").mark(
                        f"choose-value fact-{counted[0].id}"
                    )
            for fact in value.facts:
                self._fact(fact, actions)

    def _fact(self, fact: Fact, actions: "_CardActions") -> None:
        row = ui.row().classes(
            "w-full items-center gap-2 pl-3 pr-2 py-1 rounded-lg cursor-pointer "
            "hover:bg-slate-50 transition-colors"
        )
        row.mark(f"fact fact-{fact.id}").on("click", partial(actions.select, fact.id))
        actions.rows[fact.id] = row
        with row:
            _status_badge(fact.status, f"fact-status fact-{fact.id}")
            ui.button(
                f"{fact.document_name} #{fact.fragment_id}",
                icon="description",
                on_click=partial(actions.open_source, fact),
            ).props("flat dense no-caps size=sm").classes("text-indigo-600 font-mono").mark(
                f"source fact-{fact.id}"
            )
            if fact.raw_text:
                ui.label(f"“{fact.raw_text}”").classes("text-xs text-slate-600 italic").mark(
                    "raw-text"
                )
            ui.label(f"run {fact.run_id}").classes("text-xs text-slate-400 font-mono")
            if fact.review_note:
                ui.label(f"Note: {fact.review_note}").classes(
                    "text-xs text-slate-700 bg-slate-100 px-2 py-0.5 rounded"
                ).mark("review-note")
            ui.space()
            if fact.status is FactStatus.PROPOSED:
                ui.button(
                    "Validate",
                    icon="check",
                    on_click=partial(actions.review_fact, fact.id, ReviewDecision.VALIDATE),
                ).props("flat dense no-caps size=sm color=positive").mark(
                    f"validate-fact fact-{fact.id}"
                )
                ui.button(
                    "Reject",
                    icon="close",
                    on_click=partial(actions.review_fact, fact.id, ReviewDecision.REJECT, True),
                ).props("flat dense no-caps size=sm color=negative").mark(
                    f"reject-fact fact-{fact.id}"
                )
            else:
                ui.button(
                    "Undo",
                    icon="undo",
                    on_click=partial(actions.review_fact, fact.id, ReviewDecision.UNDO),
                ).props("flat dense no-caps size=sm").classes("text-slate-600").mark(
                    f"undo-fact fact-{fact.id}"
                )

    def _relation(self, relation: Relation, actions: "_CardActions") -> None:
        with (
            ui.row()
            .classes("w-full items-center gap-2.5 border-t border-slate-100 pt-2.5")
            .mark(f"relation relation-{relation.id}")
        ):
            ui.icon("arrow_forward", size="xs").classes("text-slate-400")
            ui.label(f"{relation.type} → {relation.target_label}").classes(
                "text-sm font-medium text-slate-700"
            ).mark("relation-text")
            _status_badge(relation.status, f"relation-status relation-{relation.id}")
            ui.label(f"#{relation.fragment_id} · run {relation.run_id}").classes(
                "text-xs text-slate-400 font-mono"
            )
            if relation.review_note:
                ui.label(f"Note: {relation.review_note}").classes(
                    "text-xs text-slate-700 bg-slate-100 px-2 py-0.5 rounded"
                ).mark("review-note")
            ui.space()
            if relation.status is FactStatus.PROPOSED:
                ui.button(
                    "Validate",
                    icon="check",
                    on_click=partial(actions.review_relation, relation.id, ReviewDecision.VALIDATE),
                ).props("flat dense no-caps size=sm color=positive").mark(
                    f"validate-relation relation-{relation.id}"
                )
                ui.button(
                    "Reject",
                    icon="close",
                    on_click=partial(
                        actions.review_relation, relation.id, ReviewDecision.REJECT, True
                    ),
                ).props("flat dense no-caps size=sm color=negative").mark(
                    f"reject-relation relation-{relation.id}"
                )
            else:
                ui.button(
                    "Undo",
                    icon="undo",
                    on_click=partial(actions.review_relation, relation.id, ReviewDecision.UNDO),
                ).props("flat dense no-caps size=sm").classes("text-slate-600").mark(
                    f"undo-relation relation-{relation.id}"
                )


@dataclass(frozen=True)
class _CardActions:
    """What the buttons of a card call."""

    review_fact: Callable[..., Awaitable[None]]
    resolve: Callable[[int], Awaitable[None]]
    review_entity: Callable[[int, EntityDecision], Awaitable[None]]
    review_relation: Callable[..., Awaitable[None]]
    open_source: Callable[[Fact], Awaitable[None]]
    select: Callable[[int], None]
    rows: dict[int, ui.element]
    """Row of each fact shown, to mark the selected one."""
