"""The FastAPI app of core, with NiceGUI attached."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from nicegui import ui

from factweave.infrastructure.web.home_page import HomePage


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    # Resources shared by the whole app (MCP session manager, ...) start here.
    yield


def create_app(home_page: HomePage) -> FastAPI:
    app = FastAPI(lifespan=lifespan)
    ui.run_with(app, root=home_page.render, title="factweave", show_welcome_message=False)
    return app
