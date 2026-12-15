"""Home page: project list and project creation (spec: docs/specs/ui.md)."""

from nicegui import ui

from factweave.application.profiles import ListProfiles
from factweave.application.projects import CreateProject, ListProjects
from factweave.domain.profiles import ProfileNotFoundError
from factweave.domain.projects import InvalidProjectNameError, ProjectAlreadyExistsError
from factweave.infrastructure.web.i18n import error_text, t
from factweave.infrastructure.web.profile_page import profile_choice
from factweave.infrastructure.web.theme import card, page_column


class HomePage:
    """Renders the home page; one instance serves every client."""

    def __init__(
        self,
        list_projects: ListProjects,
        create_project: CreateProject,
        list_profiles: ListProfiles,
    ) -> None:
        self._list_projects = list_projects
        self._create_project = create_project
        self._list_profiles = list_profiles

    def render(self) -> None:
        with page_column("max-w-3xl"):
            with ui.column().classes("gap-1"):
                ui.label(t("home.title")).classes(
                    "text-2xl font-semibold tracking-tight text-slate-900"
                )
                ui.label(t("home.subtitle")).classes("text-sm text-slate-500")

            with card("w-full p-5 gap-3"):
                ui.label(t("home.new_project")).classes("text-sm font-semibold text-slate-700")
                with ui.row().classes("w-full items-start gap-3"):
                    name_input = (
                        ui.input(t("common.project_name"), placeholder=t("home.name_placeholder"))
                        .props("outlined dense")
                        .classes("grow")
                        .mark("project-name")
                    )
                    profile_select = profile_choice(self._list_profiles).classes("w-72")

                    def submit() -> None:
                        self._submit(name_input, profile_select, project_list)

                    name_input.on("keydown.enter", submit)
                    ui.button(t("home.create"), icon="add", on_click=submit).props(
                        "unelevated no-caps"
                    ).classes("mt-0.5").mark("create")

            project_list = ui.column().classes("w-full gap-2.5").mark("project-list")
            self._fill_project_list(project_list)

    def _fill_project_list(self, container: ui.column) -> None:
        container.clear()
        with container:
            names = self._list_projects.execute()
            if not names:
                with card("w-full p-8 items-center text-center gap-2"):
                    ui.icon("folder_open", size="lg").classes("text-slate-300")
                    ui.label(t("home.empty")).classes("text-sm text-slate-500")
            for name in names:
                with (
                    card("w-full p-0 hover:border-indigo-300 transition-colors"),
                    ui.row().classes("w-full items-center justify-between px-4 py-3"),
                ):
                    with ui.row().classes("items-center gap-3"):
                        ui.icon("folder", size="sm").classes("text-indigo-500")
                        ui.link(str(name), f"/projects/{name}").classes(
                            "text-base font-medium text-slate-900 hover:text-indigo-600 "
                            "no-underline"
                        ).mark("project")
                    ui.icon("chevron_right", size="xs").classes("text-slate-400")

    def _submit(
        self, name_input: ui.input, profile_select: ui.select, project_list: ui.column
    ) -> None:
        raw_name = name_input.value
        profile = profile_select.value
        if not profile:
            profile_select.error = t("home.profile_required")
            return
        profile_select.error = None
        try:
            name = self._create_project.execute(raw_name, str(profile))
        except InvalidProjectNameError:
            name_input.error = t("home.invalid_name")
            return
        except ProjectAlreadyExistsError as error:
            name_input.error = error_text(error)
            return
        except ProfileNotFoundError as error:
            profile_select.error = error_text(error)
            return
        name_input.error = None
        name_input.value = ""
        self._fill_project_list(project_list)
        ui.notify(t("home.created", name=name), type="positive")
