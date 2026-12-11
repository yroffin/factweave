"""Home page: project list and project creation (spec: docs/specs/ui.md)."""

from nicegui import ui

from factweave.application.projects import CreateProject, ListProjects
from factweave.domain.projects import InvalidProjectNameError, ProjectAlreadyExistsError

INVALID_NAME_MESSAGE = "Use only lowercase letters, digits and -"
NO_PROJECT_MESSAGE = "No project yet."


class HomePage:
    """Renders the home page; one instance serves every client."""

    def __init__(self, list_projects: ListProjects, create_project: CreateProject) -> None:
        self._list_projects = list_projects
        self._create_project = create_project

    def render(self) -> None:
        with ui.header():
            ui.link("factweave", "/").classes("text-white text-xl no-underline")

        with ui.column().classes("w-full max-w-xl mx-auto"):
            ui.label("Projects").classes("text-2xl")
            project_list = ui.column().mark("project-list")
            self._fill_project_list(project_list)

            with ui.row().classes("items-start"):
                name_input = ui.input("Project name").mark("project-name")

                def submit() -> None:
                    self._submit(name_input, project_list)

                name_input.on("keydown.enter", submit)
                ui.button("Create", on_click=submit).mark("create")

    def _fill_project_list(self, container: ui.column) -> None:
        container.clear()
        with container:
            names = self._list_projects.execute()
            if not names:
                ui.label(NO_PROJECT_MESSAGE)
            for name in names:
                ui.label(str(name)).mark("project")

    def _submit(self, name_input: ui.input, project_list: ui.column) -> None:
        raw_name = name_input.value
        try:
            name = self._create_project.execute(raw_name)
        except InvalidProjectNameError:
            name_input.error = INVALID_NAME_MESSAGE
            return
        except ProjectAlreadyExistsError as error:
            name_input.error = str(error)
            return
        name_input.error = None
        name_input.value = ""
        self._fill_project_list(project_list)
        ui.notify(f"Project {name} created", type="positive")
