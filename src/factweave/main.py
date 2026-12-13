"""Composition root: wires infrastructure into use cases and builds the app.

Run with: uvicorn factweave.main:build_app --factory --host 0.0.0.0 --port 9000
"""

from fastapi import FastAPI

from factweave.application.docling import ReadDoclingItems, ReadDoclingJson
from factweave.application.documents import (
    GetDocument,
    ImportDocument,
    ListDocuments,
    MarkInterruptedImports,
    OpenProject,
    ReimportDocument,
    UploadDocument,
)
from factweave.application.projects import CreateProject, ListProjects
from factweave.application.reading import OutlineDocument, ReadFragments
from factweave.infrastructure.docling_serve import DoclingServeConverter
from factweave.infrastructure.filesystem_documents import FileSystemDocumentFiles, SystemClock
from factweave.infrastructure.filesystem_projects import FileSystemProjectRepository
from factweave.infrastructure.mcp_server import McpUseCases, create_mcp_server
from factweave.infrastructure.settings import Settings
from factweave.infrastructure.sqlite_documents import SqliteDocumentStore
from factweave.infrastructure.web.app import Shell, create_app
from factweave.infrastructure.web.document_page import DocumentPage, DocumentPageUseCases
from factweave.infrastructure.web.home_page import HomePage
from factweave.infrastructure.web.project_page import ProjectPage
from factweave.infrastructure.word_normalization import WordNormalizingConverter


def build_app() -> FastAPI:
    settings = Settings()
    projects = FileSystemProjectRepository(settings.projects_dir)
    store = SqliteDocumentStore(settings.projects_dir)
    files = FileSystemDocumentFiles(settings.projects_dir)
    converter = WordNormalizingConverter(DoclingServeConverter(settings.ingest_url))

    home_page = HomePage(ListProjects(projects), CreateProject(projects))
    project_page = ProjectPage(
        OpenProject(projects),
        ListDocuments(store),
        UploadDocument(projects, store, files, SystemClock(), settings.max_upload_mb),
        ImportDocument(store, files, converter),
        ReimportDocument(store),
        settings.max_upload_mb,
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
    mcp = create_mcp_server(
        McpUseCases(
            list_projects=ListProjects(projects),
            open_project=OpenProject(projects),
            list_documents=ListDocuments(store),
            outline_document=OutlineDocument(store),
            read_fragments=ReadFragments(store),
        )
    )
    return create_app(
        Shell(home_page, project_page, document_page),
        mcp,
        on_startup=MarkInterruptedImports(projects, store).execute,
    )
