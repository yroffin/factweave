"""Project page: documents of a project, upload, deletion (spec: docs/specs/ui.md)."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from functools import partial

from nicegui import background_tasks, events, run, ui

from factweave.application.documents import (
    DeleteDocument,
    ImportDocument,
    ListDocuments,
    OpenProject,
    ReimportDocument,
    UploadDocument,
)
from factweave.application.progress import ImportProgressBoard
from factweave.application.projects import DeleteProject
from factweave.domain.documents import (
    Document,
    DocumentAlreadyExistsError,
    DocumentCitedError,
    DocumentFileNotRemovedError,
    DocumentImportingError,
    DocumentIsImportingError,
    DocumentNotFoundError,
    DocumentStatus,
    FileTooLargeError,
    InvalidDocumentNameError,
)
from factweave.domain.projects import ProjectImportingError, ProjectName, ProjectNotFoundError
from factweave.infrastructure.web.durations import format_duration, format_progress

NO_DOCUMENT_MESSAGE = "No document yet."
REFRESH_SECONDS = 1.0


@dataclass(frozen=True)
class _Row:
    """What a document row shows; the list is drawn again when a row changes."""

    document: Document
    stage: str | None
    """Where its import stands, while importing and known."""


_DocumentsSnapshot = tuple[_Row, ...]


@dataclass(frozen=True)
class ProjectPageUseCases:
    open_project: OpenProject
    list_documents: ListDocuments
    upload_document: UploadDocument
    import_document: ImportDocument
    reimport_document: ReimportDocument
    delete_document: DeleteDocument
    delete_project: DeleteProject
    import_progress: ImportProgressBoard


class ProjectPage:
    """Renders /projects/<name>; one instance serves every client."""

    def __init__(self, use_cases: ProjectPageUseCases, max_upload_mb: int) -> None:
        self._open_project = use_cases.open_project
        self._list_documents = use_cases.list_documents
        self._upload_document = use_cases.upload_document
        self._import_document = use_cases.import_document
        self._reimport_document = use_cases.reimport_document
        self._delete_document = use_cases.delete_document
        self._delete_project = use_cases.delete_project
        self._import_progress = use_cases.import_progress
        self._max_upload_mb = max_upload_mb

    def render(self, name: str) -> None:
        with ui.column().classes("w-full max-w-3xl mx-auto") as page:
            ui.link("← Projects", "/").mark("back")
            try:
                project = self._open_project.execute(name)
            except ProjectNotFoundError as error:
                ui.label(str(error)).mark("not-found")
                return
            with ui.row().classes("w-full items-center justify-between"):
                ui.label(str(project)).classes("text-2xl")
                ui.space()
                ui.link("Facts", f"/projects/{project}/facts").mark("facts-link")
                ui.button(
                    "Delete project", on_click=lambda: self._confirm_project_deletion(page, project)
                ).props("flat color=negative").mark("delete-project")
            documents = ui.column().classes("w-full").mark("document-list")
            last_snapshot: _DocumentsSnapshot = ()

            def refresh_if_changed() -> None:
                nonlocal last_snapshot
                current = self._rows(project)
                if current != last_snapshot:
                    last_snapshot = self._fill_documents(
                        project, documents, reimport, delete, current
                    )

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
                except (DocumentNotFoundError, DocumentImportingError, DocumentCitedError) as error:
                    ui.notify(str(error), type="negative")
                    return
                start_import(document)

            async def delete(document: Document) -> None:
                if not await _confirm(
                    page,
                    f"Delete {document.file_name}?",
                    "Its fragments and converted document are deleted too.",
                ):
                    return
                try:
                    await run.io_bound(self._delete_document.execute, project, document.id)
                except (
                    DocumentNotFoundError,
                    DocumentIsImportingError,
                    DocumentCitedError,
                ) as error:
                    ui.notify(str(error), type="negative")
                except DocumentFileNotRemovedError as error:
                    ui.notify(str(error), type="warning")
                else:
                    ui.notify(f"Document {document.file_name} deleted")
                refresh_if_changed()

            last_snapshot = self._fill_documents(
                project, documents, reimport, delete, self._rows(project)
            )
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

    def _rows(self, project: ProjectName) -> _DocumentsSnapshot:
        rows = []
        for document in self._list_documents.execute(project):
            progress = (
                self._import_progress.read(project, document.id)
                if document.status is DocumentStatus.IMPORTING
                else None
            )
            rows.append(_Row(document, None if progress is None else format_progress(progress)))
        return tuple(rows)

    def _fill_documents(
        self,
        project: ProjectName,
        container: ui.column,
        reimport: Callable[[int], Awaitable[None]],
        delete: Callable[[Document], Awaitable[None]],
        rows: _DocumentsSnapshot,
    ) -> _DocumentsSnapshot:
        container.clear()
        with container:
            if not rows:
                ui.label(NO_DOCUMENT_MESSAGE)
            for row in rows:
                document = row.document
                with ui.row().classes("items-baseline gap-4").mark("document"):
                    if document.status is DocumentStatus.IMPORTED:
                        ui.link(
                            str(document.file_name), f"/projects/{project}/documents/{document.id}"
                        ).classes("font-medium").mark("document-link")
                    else:
                        ui.label(str(document.file_name)).classes("font-medium")
                    ui.label(document.status.value).mark(f"status-{document.status.value}")
                    if row.stage is not None:
                        ui.label(row.stage).classes("text-grey-7").mark("import-stage")
                    if document.status is DocumentStatus.IMPORTED:
                        facts = f"{document.fragment_count} fragments"
                        if document.durations is not None:
                            facts += f" · {format_duration(document.durations.converted_seconds)}"
                        ui.label(facts).mark("fragment-count")
                    if document.error:
                        ui.label(document.error).classes("text-negative").mark("document-error")
                    if document.status is not DocumentStatus.IMPORTING:
                        ui.button("Re-import", on_click=partial(reimport, document.id)).props(
                            "flat dense"
                        ).mark("reimport")
                        ui.button("Delete", on_click=partial(delete, document)).props(
                            "flat dense color=negative"
                        ).mark("delete")
        return rows

    async def _confirm_project_deletion(self, page: ui.column, project: ProjectName) -> None:
        with page, ui.dialog() as dialog, ui.card():
            ui.label(f"Delete project {project}?").classes("text-lg")
            ui.label(
                "Its documents, fragments and files are deleted for good. "
                "Type the project name to confirm."
            )
            typed = ui.input("Project name").mark("confirm-name")
            with ui.row():
                ui.button("Cancel", on_click=lambda: dialog.submit(False)).props("flat").mark(
                    "cancel-delete"
                )
                ui.button("Delete", on_click=lambda: dialog.submit(True)).props(
                    "color=negative"
                ).mark("confirm-delete").bind_enabled_from(
                    typed, "value", backward=lambda value: value == str(project)
                )
        confirmed = await dialog
        dialog.delete()
        if not confirmed:
            return
        try:
            await run.io_bound(self._delete_project.execute, str(project))
        except (ProjectNotFoundError, ProjectImportingError) as error:
            ui.notify(str(error), type="negative")
            return
        ui.notify(f"Project {project} deleted")
        ui.navigate.to("/")


async def _confirm(page: ui.column, title: str, text: str) -> bool:
    """A Cancel / Delete dialog; True when Delete is pressed."""
    with page, ui.dialog() as dialog, ui.card():
        ui.label(title).classes("text-lg").mark("confirm-title")
        ui.label(text)
        with ui.row():
            ui.button("Cancel", on_click=lambda: dialog.submit(False)).props("flat").mark(
                "cancel-delete"
            )
            ui.button("Delete", on_click=lambda: dialog.submit(True)).props("color=negative").mark(
                "confirm-delete"
            )
    confirmed = await dialog
    dialog.delete()
    return confirmed is True
