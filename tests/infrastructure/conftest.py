"""The whole UI wired with real file and SQLite adapters and a fake converter."""

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import pytest
from fakes import FakeConverter, FixedClock, ManualClock

from factweave.application.docling import ReadDoclingItems, ReadDoclingJson
from factweave.application.documents import (
    DeleteDocument,
    GetDocument,
    ImportDocument,
    ListDocuments,
    OpenProject,
    ReimportDocument,
    UploadDocument,
)
from factweave.application.locks import ProjectLocks
from factweave.application.progress import ImportProgressBoard
from factweave.application.projects import CreateProject, DeleteProject, ListProjects
from factweave.application.reading import OutlineDocument, ReadFragments
from factweave.infrastructure.filesystem_documents import FileSystemDocumentFiles
from factweave.infrastructure.filesystem_projects import FileSystemProjectRepository
from factweave.infrastructure.sqlite_documents import SqliteDocumentStore
from factweave.infrastructure.web.app import Shell
from factweave.infrastructure.web.document_page import DocumentPage, DocumentPageUseCases
from factweave.infrastructure.web.home_page import HomePage
from factweave.infrastructure.web.project_page import ProjectPage, ProjectPageUseCases


@dataclass
class UiWorld:
    root: Path
    shell: Shell
    converter: FakeConverter
    store: SqliteDocumentStore
    clock: ManualClock


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture
def make_ui(tmp_path: Path) -> Callable[..., UiWorld]:
    def make(converter: FakeConverter | None = None, max_upload_mb: int = 100) -> UiWorld:
        converter = converter or FakeConverter()
        clock = ManualClock()
        projects = FileSystemProjectRepository(tmp_path)
        store = SqliteDocumentStore(tmp_path)
        files = FileSystemDocumentFiles(tmp_path)
        home = HomePage(ListProjects(projects), CreateProject(projects))
        locks = ProjectLocks()
        board = ImportProgressBoard(clock)
        project_page = ProjectPage(
            ProjectPageUseCases(
                open_project=OpenProject(projects),
                list_documents=ListDocuments(store),
                upload_document=UploadDocument(
                    projects, store, files, FixedClock(), max_upload_mb, locks
                ),
                import_document=ImportDocument(store, files, converter, board),
                reimport_document=ReimportDocument(store, locks),
                delete_document=DeleteDocument(store, files, locks),
                delete_project=DeleteProject(projects, store, locks),
                import_progress=board,
            ),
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
        return UiWorld(tmp_path, Shell(home, project_page, document_page), converter, store, clock)

    return make
