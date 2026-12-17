"""The header of every project page: breadcrumb, profile, tabs with their counts, and the
project settings (spec: docs/specs/ui.md, Project header)."""

from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum

from nicegui import run, ui

from factweave.application.profiles import ListProfiles
from factweave.application.projects import (
    ChooseProfile,
    DeleteProject,
    ReadProjectProfile,
    ReadProjectStatus,
)
from factweave.domain.facts import ProfileLockedError
from factweave.domain.profiles import ProfileNotFoundError
from factweave.domain.projects import ProjectImportingError, ProjectName, ProjectNotFoundError
from factweave.infrastructure.web.i18n import error_text, t
from factweave.infrastructure.web.profile_page import profile_badge, profile_choice
from factweave.infrastructure.web.theme import card

TAB = "inline-flex items-center gap-1.5 px-3 py-2 text-sm font-medium no-underline border-b-2 "
CURRENT_TAB = "border-indigo-600 text-indigo-700"
OTHER_TAB = "border-transparent text-slate-500 hover:text-slate-900 hover:border-slate-300"


class Tab(StrEnum):
    OVERVIEW = "overview"
    DOCUMENTS = "documents"
    REVIEW = "review"
    ALERTS = "alerts"
    GRAPH = "graph"


def tab_path(project: ProjectName, tab: Tab) -> str:
    return {
        Tab.OVERVIEW: f"/projects/{project}",
        Tab.DOCUMENTS: f"/projects/{project}/documents",
        Tab.REVIEW: f"/projects/{project}/facts",
        Tab.ALERTS: f"/projects/{project}/alerts",
        Tab.GRAPH: f"/projects/{project}/graph",
    }[tab]


def breadcrumb(project: str | None = None) -> None:
    """`Projects`, an arrow, then `<project>`, each part a link; `Projects` alone when
    the project is unknown."""
    with ui.row().classes("items-center gap-1.5 text-sm").mark("breadcrumb"):
        ui.link(t("header.projects"), "/").classes(
            "font-medium text-slate-500 hover:text-indigo-600 no-underline"
        ).mark("breadcrumb-home")
        if project is not None:
            ui.label("\u203a").classes("text-slate-400")
            ui.link(project, f"/projects/{project}").classes(
                "font-medium text-slate-500 hover:text-indigo-600 no-underline"
            ).mark("breadcrumb-project")


@dataclass(frozen=True)
class ProjectHeaderUseCases:
    read_project_status: ReadProjectStatus
    read_project_profile: ReadProjectProfile
    choose_profile: ChooseProfile
    list_profiles: ListProfiles
    delete_project: DeleteProject


class ProjectHeader:
    """Drawn by every project page; one instance serves every client."""

    def __init__(self, use_cases: ProjectHeaderUseCases) -> None:
        self._use_cases = use_cases

    def render(self, project: ProjectName, current: Tab) -> Callable[[], None]:
        """Draw the header; returns what redraws its tab counts and profile, called by
        the page when it refreshes its own data."""
        breadcrumb(str(project))
        with ui.column().classes("w-full gap-1"):
            ui.label(str(project)).classes(
                "text-2xl font-semibold tracking-tight text-slate-900"
            ).mark("project-title")

            @ui.refreshable
            def profile() -> None:
                profile_badge(self._use_cases.read_project_profile, project)

            profile()

        @ui.refreshable
        def tabs() -> None:
            status = self._use_cases.read_project_status.execute(project)
            alerts = status.alerts
            counts = {
                Tab.REVIEW: status.entities_to_review,
                Tab.ALERTS: alerts.error + alerts.warning + alerts.info,
            }
            for tab in Tab:
                text = t(f"header.tab_{tab.value}")
                if counts.get(tab):
                    text = t("header.counted_tab", tab=text, count=counts[tab])
                marker = f"tab tab-{tab.value}" + (" tab-current" if tab is current else "")
                ui.link(text, tab_path(project, tab)).classes(
                    TAB + (CURRENT_TAB if tab is current else OTHER_TAB)
                ).mark(marker)

        with ui.row().classes("w-full items-end gap-0 border-b border-slate-200 no-wrap"):
            with ui.row().classes("items-end gap-0 grow flex-wrap"):
                tabs()
            ui.button(
                t("header.settings"),
                icon="settings",
                on_click=lambda: self._settings(project, refresh),
            ).props("flat dense no-caps").classes("text-slate-600 mb-1").mark("project-settings")

        def refresh() -> None:
            tabs.refresh()
            profile.refresh()

        return refresh

    def _settings(self, project: ProjectName, refresh: Callable[[], None]) -> None:
        use_cases = self._use_cases
        with ui.dialog() as dialog, card("p-5 gap-4 w-[32rem] max-w-full"):
            dialog.on("hide", dialog.delete)
            with ui.row().classes("w-full items-center"):
                ui.label(t("header.settings_title", project=project)).classes(
                    "text-lg font-semibold text-slate-900"
                )
                ui.space()
                ui.button(icon="close", on_click=dialog.close).props(
                    "flat dense round size=sm"
                ).mark("close-settings")
            ui.label(t("profile.label")).classes("text-sm font-semibold text-slate-700")

            @ui.refreshable
            def profile_section() -> None:
                current = use_cases.read_project_profile.execute(project)
                binding = current.binding
                select = profile_choice(
                    use_cases.list_profiles, None if binding is None else binding.name
                ).classes("w-full")
                if current.locked:
                    select.disable()
                    ui.label(t("header.profile_locked")).classes("text-xs text-slate-500").mark(
                        "profile-locked"
                    )

                def choose() -> None:
                    chosen = select.value
                    if not chosen or (binding is not None and binding.name == chosen):
                        return
                    try:
                        use_cases.choose_profile.execute(project, str(chosen))
                    except (ProfileLockedError, ProfileNotFoundError) as error:
                        ui.notify(error_text(error), type="negative")
                    else:
                        ui.notify(t("profile.chosen", profile=chosen), type="positive")
                    profile_section.refresh()
                    refresh()

                select.on_value_change(choose)

            profile_section()
            with ui.column().classes(
                "w-full gap-2 border border-red-200 bg-red-50/50 rounded-lg p-3"
            ):
                ui.label(t("header.danger_zone")).classes("text-sm font-semibold text-red-700")
                ui.label(t("project.delete_project_text")).classes("text-xs text-slate-600")
                ui.button(
                    t("project.delete_project"),
                    icon="delete_outline",
                    on_click=lambda: self._confirm_deletion(dialog, project),
                ).props("outline no-caps color=negative").mark("delete-project")
        dialog.open()

    async def _confirm_deletion(self, settings: ui.dialog, project: ProjectName) -> None:
        with settings, ui.dialog() as dialog, card("p-5 gap-3 min-w-80"):
            ui.label(t("project.delete_project_title", project=project)).classes(
                "text-lg font-semibold text-slate-900"
            )
            ui.label(t("project.delete_project_text")).classes("text-sm text-slate-600")
            typed = (
                ui.input(t("common.project_name"))
                .props("outlined dense")
                .classes("w-full")
                .mark("confirm-name")
            )
            with ui.row().classes("w-full justify-end gap-2 pt-2"):
                ui.button(t("common.cancel"), on_click=lambda: dialog.submit(False)).props(
                    "flat no-caps"
                ).mark("cancel-delete")
                ui.button(t("common.delete"), on_click=lambda: dialog.submit(True)).props(
                    "unelevated no-caps color=negative"
                ).mark("confirm-delete").bind_enabled_from(
                    typed, "value", backward=lambda value: value == str(project)
                )
        confirmed = await dialog
        if not confirmed:
            return
        try:
            await run.io_bound(self._use_cases.delete_project.execute, str(project))
        except (ProjectNotFoundError, ProjectImportingError) as error:
            ui.notify(error_text(error), type="negative")
            return
        settings.close()
        ui.notify(t("project.deleted", project=project))
        ui.navigate.to("/")
