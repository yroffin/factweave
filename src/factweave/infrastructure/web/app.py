"""The FastAPI app of core, with NiceGUI attached."""

from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager

from fastapi import FastAPI
from mcp.server.mcpserver import MCPServer
from nicegui import ui
from nicegui.events import ValueChangeEventArguments
from starlette.types import ASGIApp, Receive, Scope, Send

from factweave.infrastructure.web.alerts_page import AlertsPage
from factweave.infrastructure.web.document_page import DocumentPage
from factweave.infrastructure.web.documents_page import DocumentsPage
from factweave.infrastructure.web.facts_page import FactsPage
from factweave.infrastructure.web.graph_page import GraphPage
from factweave.infrastructure.web.home_page import HomePage
from factweave.infrastructure.web.i18n import Language, current_language, set_language, t
from factweave.infrastructure.web.overview_page import OverviewPage
from factweave.infrastructure.web.profile_page import ProfilePage
from factweave.infrastructure.web.theme import apply_theme
from factweave.infrastructure.web.tools_page import ToolsPage


class Shell:
    """Header shared by every page, and the routes below it."""

    def __init__(
        self,
        home_page: HomePage,
        overview_page: OverviewPage,
        documents_page: DocumentsPage,
        document_page: DocumentPage,
        facts_page: FactsPage,
        alerts_page: AlertsPage,
        tools_page: ToolsPage,
        graph_page: GraphPage,
        profile_page: ProfilePage,
    ) -> None:
        self._home_page = home_page
        self._overview_page = overview_page
        self._documents_page = documents_page
        self._document_page = document_page
        self._facts_page = facts_page
        self._alerts_page = alerts_page
        self._tools_page = tools_page
        self._graph_page = graph_page
        self._profile_page = profile_page

    def render(self) -> None:
        apply_theme()

        def choose(event: ValueChangeEventArguments[str]) -> None:
            language = Language(event.value)
            if language is current_language():
                return
            set_language(language)
            header.refresh()
            pages.refresh()

        @ui.refreshable
        def header() -> None:
            with ui.row().classes("w-full max-w-screen-2xl mx-auto items-center justify-between"):
                with ui.row().classes("items-center gap-2.5"):
                    ui.icon("hub", size="sm").classes("text-indigo-400")
                    ui.link("factweave", "/").classes(
                        "text-white text-lg font-semibold tracking-tight no-underline"
                    )
                with ui.row().classes("items-center gap-4"):
                    ui.link(t("shell.tools"), "/tools").classes(
                        "text-sm font-medium text-slate-300 hover:text-white no-underline"
                    ).mark("nav-tools")
                    ui.select(
                        {language.value: t(f"language.{language.value}") for language in Language},
                        value=current_language().value,
                        on_change=choose,
                    ).props(
                        f'dense borderless dark options-dense aria-label="{t("language.label")}"'
                    ).classes("text-sm").mark("language")

        with ui.header().classes(
            "bg-slate-900 text-white border-b border-slate-800 px-6 py-3 shadow-none items-center"
        ):
            header()
        pages = ui.sub_pages(
            {
                "/": self._home_page.render,
                "/projects/{name}": self._overview_page.render,
                "/projects/{name}/documents": self._documents_page.render,
                "/projects/{name}/documents/{document_id}": self._document_page.render,
                "/projects/{name}/facts": self._facts_page.render,
                "/projects/{name}/alerts": self._alerts_page.render,
                "/projects/{name}/graph": self._graph_page.render,
                "/profiles/{name}": self._profile_page.render,
                "/tools": self._tools_page.render,
            }
        )


MCP_PATH = "/mcp"


class McpWithoutTrailingSlash:
    """Serve /mcp as /mcp/: the mounted MCP app only answers below the mount point."""

    def __init__(self, app: ASGIApp) -> None:
        self._app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and scope["path"] == MCP_PATH:
            scope = {**scope, "path": f"{MCP_PATH}/", "raw_path": f"{MCP_PATH}/".encode()}
        await self._app(scope, receive, send)


def create_app(
    shell: Shell,
    mcp: MCPServer,
    on_startup: Callable[[], object],
    on_shutdown: Callable[[], object] = lambda: None,
) -> FastAPI:
    """FastAPI app with the MCP server on /mcp and NiceGUI on every other path."""
    # Stateless: no MCP session state, each request stands alone (ADR 0005).
    # Default transport security: only localhost Host headers are accepted.
    mcp_app = mcp.streamable_http_app(streamable_http_path="/", stateless_http=True)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        # A mounted app does not run its own lifespan: run the MCP session manager here.
        async with mcp.session_manager.run():
            on_startup()
            try:
                yield
            finally:
                on_shutdown()

    app = FastAPI(lifespan=lifespan)
    app.mount(MCP_PATH, mcp_app)
    app.add_middleware(McpWithoutTrailingSlash)
    ui.run_with(app, root=shell.render, title="factweave", show_welcome_message=False)
    return app
