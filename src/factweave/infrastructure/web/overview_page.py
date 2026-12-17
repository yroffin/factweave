"""Overview of a project: the four steps from import to checks (spec: docs/specs/ui.md,
Overview)."""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from enum import StrEnum

from nicegui import run, ui

from factweave.application.checks import RunChecks
from factweave.application.documents import OpenProject
from factweave.application.projects import ProjectStatus, ReadProjectStatus
from factweave.domain.profiles import ProfileNotFoundError
from factweave.domain.projects import ProjectName, ProjectNotFoundError
from factweave.infrastructure.web.facts_page import checks_summary, review_progress
from factweave.infrastructure.web.i18n import error_text, t, tn
from factweave.infrastructure.web.project_header import (
    ProjectHeader,
    Tab,
    breadcrumb,
    tab_path,
)
from factweave.infrastructure.web.theme import card, page_column

MCP_PATH = "/mcp"
_FALLBACK_BASE_URL = "http://localhost:9000"
"""When the page has no request to read its address from (never in a browser)."""


class StepState(StrEnum):
    DONE = "done"
    IN_PROGRESS = "in_progress"
    TO_DO = "to_do"


_STATE_STYLES = {
    StepState.DONE: ("check_circle", "text-emerald-600"),
    StepState.IN_PROGRESS: ("pending", "text-sky-600"),
    StepState.TO_DO: ("radio_button_unchecked", "text-slate-400"),
}


def import_state(status: ProjectStatus) -> StepState:
    documents = status.documents
    if documents.importing:
        return StepState.IN_PROGRESS
    return StepState.DONE if documents.imported else StepState.TO_DO


def review_state(status: ProjectStatus) -> StepState:
    review = status.review
    return StepState.DONE if review.total and not review.proposed else StepState.TO_DO


def mcp_address() -> str:
    """`<base URL>/mcp`, the address the AI assistant connects to."""
    try:
        base = str(ui.context.client.request.base_url)
    except RuntimeError:
        base = _FALLBACK_BASE_URL
    return base.rstrip("/") + MCP_PATH


def alerts_text(status: ProjectStatus) -> str:
    alerts = status.alerts
    if not alerts.error + alerts.warning + alerts.info:
        return t("overview.no_alert")
    return t(
        "overview.alert_counts",
        errors=tn("counts.errors", alerts.error),
        warnings=tn("counts.warnings", alerts.warning),
        infos=tn("counts.infos", alerts.info),
    )


@dataclass(frozen=True)
class OverviewPageUseCases:
    open_project: OpenProject
    read_project_status: ReadProjectStatus
    run_checks: RunChecks


class OverviewPage:
    """Renders /projects/<name>; one instance serves every client."""

    def __init__(self, use_cases: OverviewPageUseCases, header: ProjectHeader) -> None:
        self._use_cases = use_cases
        self._header = header

    def render(self, name: str) -> None:
        with page_column("max-w-4xl"):
            try:
                project = self._use_cases.open_project.execute(name)
            except ProjectNotFoundError as error:
                breadcrumb()
                with card("w-full p-6"):
                    ui.label(error_text(error)).classes("text-negative").mark("not-found")
                return
            refresh_tabs = self._header.render(project, Tab.OVERVIEW)
            self._body(project, refresh_tabs)

    def _body(self, project: ProjectName, refresh_tabs: Callable[[], None]) -> None:
        use_cases = self._use_cases
        address = mcp_address()
        instruction = t("overview.instruction", project=project)

        def copy(text: str) -> None:
            ui.clipboard.write(text)
            ui.notify(t("overview.copied"))

        async def run_all_checks(button: ui.button) -> None:
            button.disable()
            try:
                result = await run.io_bound(use_cases.run_checks.execute, project)
            except ProfileNotFoundError as error:
                ui.notify(error_text(error), type="negative")
            else:
                counts = result.counts
                ui.notify(checks_summary(counts.error, counts.warning, counts.info))
            finally:
                button.enable()
            steps.refresh()
            refresh_tabs()

        @ui.refreshable
        def steps() -> None:
            status = use_cases.read_project_status.execute(project)
            locked = status.documents.total == 0

            with _step(1, t("overview.import_title"), t("overview.import_text")) as state:
                state(import_state(status))
                documents = status.documents
                with ui.row().classes("items-center gap-3 text-sm text-slate-600"):
                    ui.label(tn("overview.imported", documents.imported)).mark("imported-count")
                    if documents.importing:
                        ui.label(tn("overview.importing", documents.importing)).mark(
                            "importing-count"
                        )
                    if documents.failed:
                        ui.label(tn("overview.failed", documents.failed)).classes(
                            "text-negative"
                        ).mark("failed-count")
                _action_link(t("overview.add_documents"), tab_path(project, Tab.DOCUMENTS), "add")

            with _step(2, t("overview.analyse_title"), t("overview.analyse_text"), locked) as state:
                run_ = status.latest_run
                state(StepState.DONE if run_ is not None else StepState.TO_DO)
                _copy_box(t("overview.instruction_label"), instruction, "instruction", copy, locked)
                _copy_box(t("overview.address_label"), address, "mcp-address", copy, locked)
                if run_ is not None:
                    with ui.row().classes("items-center gap-3 text-sm text-slate-600"):
                        ui.label(
                            t(
                                "overview.last_analysis",
                                date=f"{run_.info.created_at:%Y-%m-%d %H:%M}",
                            )
                        ).mark("last-analysis")
                        ui.label(tn("overview.facts_proposed", status.review.facts.total)).mark(
                            "facts-proposed"
                        )

            with _step(3, t("overview.review_title"), t("overview.review_text"), locked) as state:
                state(review_state(status))
                review_progress(status.review.reviewed, status.review.total)
                _action_link(
                    t("overview.start_reviewing"), tab_path(project, Tab.REVIEW), "start-review"
                )

            with _step(4, t("overview.check_title"), t("overview.check_text"), locked):
                ui.label(alerts_text(status)).classes("text-sm text-slate-600").mark(
                    "overview-alerts"
                )
                with ui.row().classes("items-center gap-2"):
                    button = (
                        ui.button(t("common.run_checks"), icon="rule")
                        .props("unelevated no-caps color=primary")
                        .mark("run-checks")
                    )
                    button.on_click(lambda: run_all_checks(button))
                    if locked:
                        button.disable()
                    _action_link(
                        t("overview.see_alerts"), tab_path(project, Tab.ALERTS), "see-alerts"
                    )

        steps()


@contextmanager
def _step(
    number: int, title: str, text: str, locked: bool = False
) -> Iterator[Callable[[StepState], None]]:
    with card("w-full p-5 gap-3").mark(f"step step-{number}") as step:
        if locked:
            step.classes("opacity-50")
        with ui.row().classes("w-full items-center gap-3 no-wrap"):
            ui.label(str(number)).classes(
                "w-7 h-7 rounded-full bg-indigo-50 text-indigo-700 text-sm font-semibold "
                "flex items-center justify-center shrink-0"
            )
            ui.label(title).classes("text-base font-semibold text-slate-900")
            ui.space()
            state_box = ui.row().classes("items-center gap-1 shrink-0")
        ui.label(text).classes("text-sm text-slate-500")
        if locked:
            ui.label(t("overview.import_first")).classes("text-sm font-medium text-amber-700").mark(
                "import-first"
            )

        def set_state(state: StepState) -> None:
            icon, tone = _STATE_STYLES[state]
            with state_box:
                ui.icon(icon, size="xs").classes(tone)
                ui.label(t(f"overview.state_{state.value}")).classes(
                    f"text-sm font-medium {tone}"
                ).mark(f"step-state state-{state.value}")

        yield set_state


def _copy_box(
    label: str, text: str, marker: str, copy: Callable[[str], None], locked: bool
) -> None:
    with ui.column().classes("w-full gap-1"):
        ui.label(label).classes("text-xs font-semibold uppercase tracking-wide text-slate-500")
        with ui.row().classes("w-full items-center gap-2 no-wrap"):
            ui.label(text).classes(
                "grow min-w-0 text-sm text-slate-800 bg-slate-50 border border-slate-200 "
                "rounded-lg px-3 py-2 font-mono break-words select-all"
            ).mark(marker)
            button = (
                ui.button(t("overview.copy"), icon="content_copy")
                .props("flat dense no-caps")
                .mark(f"copy-{marker}")
            )
            button.on_click(lambda: copy(text))
            if locked:
                button.disable()


def _action_link(text: str, target: str, marker: str) -> None:
    ui.link(text, target).classes(
        "inline-flex items-center px-3 py-1.5 rounded-lg border border-indigo-200 "
        "text-indigo-700 text-sm font-medium hover:bg-indigo-50 no-underline w-fit"
    ).mark(marker)
