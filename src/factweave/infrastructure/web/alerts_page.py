"""Alerts page: what the deterministic checks found (spec: docs/specs/ui.md, Alerts page).

Dismissing an alert happens only here, never over MCP.
"""

from collections.abc import Callable
from dataclasses import dataclass
from functools import partial

from nicegui import run, ui

from factweave.application.checks import DismissAlert, ListAlerts, RunChecks
from factweave.application.documents import OpenProject
from factweave.application.projects import ReadProjectProfile
from factweave.application.reading import GetFragments
from factweave.domain.checks import (
    Alert,
    AlertFact,
    AlertFilter,
    AlertNotFoundError,
    AlertNotOpenError,
    Severity,
)
from factweave.domain.profiles import ProfileNotFoundError
from factweave.domain.projects import ProjectName, ProjectNotFoundError
from factweave.infrastructure.web.facts_page import checks_summary
from factweave.infrastructure.web.i18n import error_text, t, tn
from factweave.infrastructure.web.profile_page import profile_badge
from factweave.infrastructure.web.sources import show_source, source_panel
from factweave.infrastructure.web.theme import back_link, card, page_column

ALERTS_PER_PAGE = 50
_SEVERITY_COLORS = {Severity.ERROR: "negative", Severity.WARNING: "warning", Severity.INFO: "info"}
_ERRORS = (AlertNotFoundError, AlertNotOpenError)


@dataclass(frozen=True)
class AlertsPageUseCases:
    open_project: OpenProject
    run_checks: RunChecks
    list_alerts: ListAlerts
    dismiss_alert: DismissAlert
    get_fragments: GetFragments
    read_project_profile: ReadProjectProfile


def counts_text(error: int, warning: int, info: int, dismissed: int) -> str:
    """`2 errors · 1 warning · 0 info · 3 dismissed`."""
    return t(
        "alerts.counts",
        errors=tn("counts.errors", error),
        warnings=tn("counts.warnings", warning),
        infos=tn("counts.infos", info),
        dismissed=tn("counts.dismissed", dismissed),
    )


class AlertsPage:
    """Renders /projects/<name>/alerts; one instance serves every client."""

    def __init__(self, use_cases: AlertsPageUseCases) -> None:
        self._use_cases = use_cases

    def render(self, name: str) -> None:
        with page_column("max-w-screen-2xl") as page:
            back_link(f"← {name}", f"/projects/{name}")
            try:
                project = self._use_cases.open_project.execute(name)
            except ProjectNotFoundError as error:
                with card("w-full p-6"):
                    ui.label(error_text(error)).classes("text-negative").mark("not-found")
                return
            profile_badge(self._use_cases.read_project_profile, project)
            self._body(page, project)

    def _body(self, page: ui.column, project: ProjectName) -> None:
        use_cases = self._use_cases
        offset = 0
        with ui.row().classes("w-full items-center gap-3"):
            ui.label(t("alerts.title", project=project)).classes(
                "text-2xl font-semibold tracking-tight text-slate-900"
            )
            ui.space()
            ui.link(t("common.facts"), f"/projects/{project}/facts").classes(
                "text-sm font-medium text-indigo-600 hover:text-indigo-800 no-underline"
            ).mark("facts-link")
            run_button = (
                ui.button(t("common.run_checks"), icon="rule")
                .props("unelevated no-caps color=primary")
                .mark("run-checks")
            )
        with ui.row().classes("w-full items-center gap-4"):
            counts = ui.label().classes("text-sm text-slate-600 tabular-nums").mark("alert-counts")
            ui.space()
            dismissed_box = (
                ui.checkbox(t("alerts.show_dismissed")).props("dense").mark("show-dismissed")
            )
            previous_button = (
                ui.button(t("common.previous"), icon="chevron_left")
                .props("flat dense no-caps")
                .mark("previous")
            )
            counter = ui.label().classes("text-sm text-slate-600 tabular-nums").mark("counter")
            next_button = (
                ui.button(t("common.next"), icon="chevron_right")
                .props("flat dense no-caps")
                .mark("next")
            )
        with ui.row().classes("w-full no-wrap items-start gap-5"):
            sections = ui.column().classes("grow min-w-0 gap-4").mark("alerts")
            panel = source_panel()

        def show() -> None:
            current = use_cases.list_alerts.counts(project)
            counts.text = counts_text(
                current.error, current.warning, current.info, current.dismissed
            )
            listed = use_cases.list_alerts.execute(
                project,
                AlertFilter(include_dismissed=bool(dismissed_box.value)),
                offset,
                ALERTS_PER_PAGE,
            )
            first = offset + 1 if listed.alerts else 0
            counter.text = t(
                "common.range", first=first, last=offset + len(listed.alerts), total=listed.total
            )
            previous_button.set_enabled(offset > 0)
            next_button.set_enabled(listed.next_offset is not None)
            sections.clear()
            with sections:
                if not listed.alerts:
                    with card("w-full p-10 items-center text-center gap-2"):
                        ui.icon("rule", size="lg").classes("text-slate-300")
                        ui.label(t("alerts.empty")).classes("text-sm text-slate-500").mark(
                            "no-alert"
                        )
                for severity in sorted(Severity, key=lambda s: s.rank):
                    alerts = [a for a in listed.alerts if a.severity is severity]
                    if not alerts:
                        continue
                    ui.label(
                        t(
                            "alerts.group",
                            severity=t(f"severity.{severity.value}"),
                            count=len(alerts),
                        )
                    ).classes(
                        "text-xs font-semibold uppercase tracking-wider text-slate-500 pt-2"
                    ).mark(f"severity-{severity.value}")
                    for alert in alerts:
                        self._card(project, alert, actions)

        def go(to: int) -> None:
            nonlocal offset
            offset = max(0, to)
            show()

        async def run_all() -> None:
            run_button.disable()
            try:
                result = await run.io_bound(use_cases.run_checks.execute, project)
            except ProfileNotFoundError as error:
                ui.notify(error_text(error), type="negative")
            else:
                found = result.counts
                ui.notify(checks_summary(found.error, found.warning, found.info))
                go(0)
            finally:
                run_button.enable()

        async def act(call: Callable[[], object]) -> None:
            try:
                await run.io_bound(call)
            except _ERRORS as error:
                ui.notify(error_text(error), type="negative")
            show()

        async def dismiss(alert_id: int) -> None:
            with page, ui.dialog() as dialog, card("p-5 gap-3 min-w-80"):
                ui.label(t("alerts.dismiss_title", alert_id=alert_id)).classes(
                    "text-lg font-semibold text-slate-900"
                ).mark("dismiss-title")
                note = (
                    ui.input(t("common.note_optional"))
                    .props("outlined dense")
                    .classes("w-full")
                    .mark("dismiss-note")
                )
                with ui.row().classes("w-full justify-end gap-2 pt-2"):
                    ui.button(t("common.cancel"), on_click=lambda: dialog.submit(None)).props(
                        "flat no-caps"
                    ).mark("cancel-dismiss")
                    ui.button(
                        t("common.dismiss"), on_click=lambda: dialog.submit(note.value or "")
                    ).props("unelevated no-caps color=primary").mark("confirm-dismiss")
            result = await dialog
            dialog.delete()
            if isinstance(result, str):
                await act(lambda: use_cases.dismiss_alert.dismiss(project, alert_id, result))

        async def undo(alert_id: int) -> None:
            await act(lambda: use_cases.dismiss_alert.undo(project, alert_id))

        async def open_source(fact: AlertFact) -> None:
            await show_source(
                panel,
                use_cases.get_fragments,
                project,
                document_id=fact.document_id,
                document_name=fact.document_name,
                fragment_id=fact.fragment_id,
                raw_text=fact.raw_text,
            )

        actions = _AlertActions(dismiss, undo, open_source)
        run_button.on_click(run_all)
        dismissed_box.on_value_change(lambda: go(0))
        previous_button.on_click(lambda: go(offset - ALERTS_PER_PAGE))
        next_button.on_click(lambda: go(offset + ALERTS_PER_PAGE))
        show()

    def _card(self, project: ProjectName, alert: Alert, actions: "_AlertActions") -> None:
        with card("w-full p-4 gap-2").mark(f"alert alert-{alert.id}"):
            with ui.row().classes("w-full items-center gap-2.5 flex-wrap"):
                ui.badge(
                    t(f"severity.{alert.severity.value}"), color=_SEVERITY_COLORS[alert.severity]
                ).props("outline").mark("alert-severity")
                ui.label(alert.check_id).classes("text-xs font-mono text-slate-500").mark(
                    "alert-check"
                )
                if alert.dismissed:
                    ui.badge(t("alerts.dismissed"), color="grey").props("outline").mark(
                        "alert-dismissed"
                    )
                ui.space()
                if alert.dismissed:
                    ui.button(
                        t("common.undo"), icon="undo", on_click=partial(actions.undo, alert.id)
                    ).props("flat dense no-caps size=sm").classes("text-slate-600").mark(
                        f"undo-dismiss alert-{alert.id}"
                    )
                else:
                    ui.button(
                        t("common.dismiss"),
                        icon="visibility_off",
                        on_click=partial(actions.dismiss, alert.id),
                    ).props("flat dense no-caps size=sm").classes("text-slate-600").mark(
                        f"dismiss alert-{alert.id}"
                    )
            ui.label(alert.message).classes("text-sm font-medium text-slate-900").mark(
                "alert-message"
            )
            if alert.proposed_count:
                ui.label(
                    t(
                        "alerts.proposed_count",
                        proposed=alert.proposed_count,
                        total=len(alert.facts),
                    )
                ).classes("text-xs text-slate-500").mark("alert-proposed")
            if alert.dismiss_note:
                ui.label(t("common.note", note=alert.dismiss_note)).classes(
                    "text-xs text-slate-700 bg-slate-100 px-2 py-0.5 rounded"
                ).mark("dismiss-note-text")
            with ui.row().classes("w-full items-center gap-1 flex-wrap"):
                for fact in alert.facts:
                    ui.button(
                        t(
                            "common.fragment_ref",
                            document=fact.document_name,
                            fragment_id=fact.fragment_id,
                        ),
                        icon="description",
                        on_click=partial(actions.open_source, fact),
                    ).props("flat dense no-caps size=sm").classes("text-indigo-600 font-mono").mark(
                        f"alert-source fact-{fact.fact_id}"
                    )
                ui.space()
                ids = ",".join(str(i) for i in alert.entity_ids)
                ui.link(
                    t("alerts.facts_involved"), f"/projects/{project}/facts?entities={ids}"
                ).classes(
                    "text-sm font-medium text-indigo-600 hover:text-indigo-800 no-underline"
                ).mark("alert-facts")


@dataclass(frozen=True)
class _AlertActions:
    dismiss: Callable[[int], object]
    undo: Callable[[int], object]
    open_source: Callable[[AlertFact], object]
