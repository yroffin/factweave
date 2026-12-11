"""Composition root: wires infrastructure into use cases and builds the app.

Run with: uvicorn factweave.main:build_app --factory --host 0.0.0.0 --port 9000
"""

from fastapi import FastAPI

from factweave.application.projects import CreateProject, ListProjects
from factweave.infrastructure.filesystem_projects import FileSystemProjectRepository
from factweave.infrastructure.settings import Settings
from factweave.infrastructure.web.app import create_app
from factweave.infrastructure.web.home_page import HomePage


def build_app() -> FastAPI:
    settings = Settings()
    repository = FileSystemProjectRepository(settings.projects_dir)
    home_page = HomePage(ListProjects(repository), CreateProject(repository))
    return create_app(home_page)
