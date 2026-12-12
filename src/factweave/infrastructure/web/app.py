"""The FastAPI app of core, with NiceGUI attached."""

from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager

from fastapi import FastAPI
from nicegui import ui

from factweave.infrastructure.web.home_page import HomePage
from factweave.infrastructure.web.project_page import ProjectPage


class Shell:
    """Header shared by every page, and the routes below it."""

    def __init__(self, home_page: HomePage, project_page: ProjectPage) -> None:
        self._home_page = home_page
        self._project_page = project_page

    def render(self) -> None:
        with ui.header():
            ui.link("factweave", "/").classes("text-white text-xl no-underline")
        ui.sub_pages({"/": self._home_page.render, "/projects/{name}": self._project_page.render})


def create_app(shell: Shell, on_startup: Callable[[], object]) -> FastAPI:
    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        on_startup()
        yield

    app = FastAPI(lifespan=lifespan)
    ui.run_with(app, root=shell.render, title="factweave", show_welcome_message=False)
    return app
