"""The whole UI wired with real file and SQLite adapters and a fake converter."""

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import pytest
from fakes import FakeConverter, FixedClock

from factweave.application.docling import ReadDoclingItems, ReadDoclingJson
from factweave.application.documents import (
    GetDocument,
    ImportDocument,
    ListDocuments,
    OpenProject,
    ReimportDocument,
    UploadDocument,
)
from factweave.application.projects import CreateProject, ListProjects
from factweave.application.reading import OutlineDocument, ReadFragments
from factweave.infrastructure.filesystem_documents import FileSystemDocumentFiles
from factweave.infrastructure.filesystem_projects import FileSystemProjectRepository
from factweave.infrastructure.sqlite_documents import SqliteDocumentStore
from factweave.infrastructure.web.app import Shell
from factweave.infrastructure.web.document_page import DocumentPage, DocumentPageUseCases
from factweave.infrastructure.web.home_page import HomePage
from factweave.infrastructure.web.project_page import ProjectPage


@dataclass
class UiWorld:
    root: Path
    shell: Shell
    converter: FakeConverter
    store: SqliteDocumentStore


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture
def make_ui(tmp_path: Path) -> Callable[..., UiWorld]:
    def make(converter: FakeConverter | None = None, max_upload_mb: int = 100) -> UiWorld:
        converter = converter or FakeConverter()
        projects = FileSystemProjectRepository(tmp_path)
        store = SqliteDocumentStore(tmp_path)
        files = FileSystemDocumentFiles(tmp_path)
        home = HomePage(ListProjects(projects), CreateProject(projects))
        project_page = ProjectPage(
            OpenProject(projects),
            ListDocuments(store),
            UploadDocument(projects, store, files, FixedClock(), max_upload_mb),
            ImportDocument(store, files, converter),
            ReimportDocument(store),
            max_upload_mb,
        )
        document_page = DocumentPage(
            DocumentPageUseCases(
                open_project=OpenProject(projects),
                get_document=GetDocument(store),
                outline_document=OutlineDocument(store),
                read_fragments=ReadFragments(store),
                read_docling_json=ReadDoclingJson(store),
                read_docling_items=ReadDoclingItems(store),
            )
        )
        return UiWorld(tmp_path, Shell(home, project_page, document_page), converter, store)

    return make
