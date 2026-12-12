"""Project page: documents of a project and upload (spec: docs/specs/ui.md)."""

from collections.abc import Awaitable, Callable
from functools import partial

from nicegui import background_tasks, events, run, ui

from factweave.application.documents import (
    ImportDocument,
    ListDocuments,
    OpenProject,
    ReimportDocument,
    UploadDocument,
)
from factweave.domain.documents import (
    Document,
    DocumentAlreadyExistsError,
    DocumentImportingError,
    DocumentNotFoundError,
    DocumentStatus,
    FileTooLargeError,
    InvalidDocumentNameError,
)
from factweave.domain.projects import ProjectName, ProjectNotFoundError

NO_DOCUMENT_MESSAGE = "No document yet."
REFRESH_SECONDS = 1.0

_DocumentsSnapshot = tuple[tuple[int, DocumentStatus, int, str | None], ...]


def _snapshot(documents: list[Document]) -> _DocumentsSnapshot:
    return tuple((d.id, d.status, d.fragment_count, d.error) for d in documents)


class ProjectPage:
    """Renders /projects/<name>; one instance serves every client."""

    def __init__(
        self,
        open_project: OpenProject,
        list_documents: ListDocuments,
        upload_document: UploadDocument,
        import_document: ImportDocument,
        reimport_document: ReimportDocument,
        max_upload_mb: int,
    ) -> None:
        self._open_project = open_project
        self._list_documents = list_documents
        self._upload_document = upload_document
        self._import_document = import_document
        self._reimport_document = reimport_document
        self._max_upload_mb = max_upload_mb

    def render(self, name: str) -> None:
        with ui.column().classes("w-full max-w-3xl mx-auto"):
            ui.link("← Projects", "/").mark("back")
            try:
                project = self._open_project.execute(name)
            except ProjectNotFoundError as error:
                ui.label(str(error)).mark("not-found")
                return
            ui.label(str(project)).classes("text-2xl")
            documents = ui.column().classes("w-full").mark("document-list")
            last_snapshot: _DocumentsSnapshot = ()

            def refresh_if_changed() -> None:
                nonlocal last_snapshot
                current = self._list_documents.execute(project)
                if _snapshot(current) != last_snapshot:
                    last_snapshot = self._fill_documents(project, documents, reimport, current)

            def start_import(document: Document) -> None:
                background_tasks.create(
                    run.io_bound(self._import_document.execute, project, document),
                    name=f"import {project}/{document.file_name}",
                )
                refresh_if_changed()

            async def reimport(document_id: int) -> None:
                try:
                    document = await run.io_bound(
                        self._reimport_document.execute, project, document_id
                    )
                except (DocumentNotFoundError, DocumentImportingError) as error:
                    ui.notify(str(error), type="negative")
                    return
                start_import(document)

            last_snapshot = self._fill_documents(project, documents, reimport)
            error_label = ui.label().classes("text-negative").mark("upload-error")

            async def on_upload(event: events.UploadEventArguments) -> None:
                error_label.text = ""
                content = await event.file.read()
                try:
                    document = await run.io_bound(
                        self._upload_document.execute, project, event.file.name, content
                    )
                except (
                    DocumentAlreadyExistsError,
                    FileTooLargeError,
                    InvalidDocumentNameError,
                    ProjectNotFoundError,
                ) as error:
                    error_label.text = str(error)
                    return
                finally:
                    upload.reset()
                start_import(document)

            def on_rejected() -> None:
                error_label.text = str(FileTooLargeError(self._max_upload_mb))

            upload = ui.upload(
                label="Add a document",
                auto_upload=True,
                max_file_size=self._max_upload_mb * 1024 * 1024,
                on_upload=on_upload,
                on_rejected=on_rejected,
            ).mark("upload")
            ui.timer(REFRESH_SECONDS, refresh_if_changed)

    def _fill_documents(
        self,
        project: ProjectName,
        container: ui.column,
        reimport: Callable[[int], Awaitable[None]],
        documents: list[Document] | None = None,
    ) -> _DocumentsSnapshot:
        if documents is None:
            documents = self._list_documents.execute(project)
        container.clear()
        with container:
            if not documents:
                ui.label(NO_DOCUMENT_MESSAGE)
            for document in documents:
                with ui.row().classes("items-baseline gap-4").mark("document"):
                    if document.status is DocumentStatus.IMPORTED:
                        ui.link(
                            str(document.file_name), f"/projects/{project}/documents/{document.id}"
                        ).classes("font-medium").mark("document-link")
                    else:
                        ui.label(str(document.file_name)).classes("font-medium")
                    ui.label(document.status.value).mark(f"status-{document.status.value}")
                    if document.status is DocumentStatus.IMPORTED:
                        ui.label(f"{document.fragment_count} fragments").mark("fragment-count")
                    if document.error:
                        ui.label(document.error).classes("text-negative").mark("document-error")
                    if document.status is not DocumentStatus.IMPORTING:
                        ui.button("Re-import", on_click=partial(reimport, document.id)).props(
                            "flat dense"
                        ).mark("reimport")
        return _snapshot(documents)
