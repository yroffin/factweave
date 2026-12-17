"""Documents tab of a project: upload and document list (spec: docs/specs/ui.md,
Documents)."""

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from functools import partial

from nicegui import background_tasks, events, run, ui

from factweave.application.documents import (
    DeleteDocument,
    ImportDocument,
    ListDocuments,
    OpenProject,
    ReadProjectCodeSources,
    ReimportDocument,
    UploadDocument,
)
from factweave.application.progress import ImportProgressBoard
from factweave.domain.documents import (
    CODE_ARCHIVE_SUFFIX,
    CodeSources,
    Document,
    DocumentAlreadyExistsError,
    DocumentCitedError,
    DocumentFileNotRemovedError,
    DocumentImportingError,
    DocumentIsImportingError,
    DocumentNotFoundError,
    DocumentStatus,
    FileTooLargeError,
    Importer,
    InvalidDocumentNameError,
    NotACodeArchiveError,
)
from factweave.domain.profiles import ProfileReadsNoCodeError, ProjectWithoutProfileError
from factweave.domain.projects import ProjectName, ProjectNotFoundError
from factweave.infrastructure.web.durations import format_duration, format_progress
from factweave.infrastructure.web.i18n import error_text, t, tn
from factweave.infrastructure.web.project_header import ProjectHeader, Tab, breadcrumb
from factweave.infrastructure.web.theme import card, page_column, status_pill

REFRESH_SECONDS = 1.0


@dataclass(frozen=True)
class _Row:
    """What a document row shows; the list is drawn again when a row changes."""

    document: Document
    stage: str | None
    """Where its import stands, while importing and known."""


_DocumentsSnapshot = tuple[_Row, ...]

_DUPLICATE = "duplicate"
"""Quasar's reason for a file picked twice in the same queue."""

_REJECTED_JS = """(entries) => {
  window.__factweaveRejected = true;
  queueMicrotask(() => { window.__factweaveRejected = false; });
  emit(entries.map((entry) => ({name: entry.file.name, reason: entry.failedPropValidation})));
}"""
"""Sends the name and reason of each file the browser refused. The flag tells the
`added` event that follows in the same pick (synchronously) not to clear them."""

_ADDED_JS = "() => emit(window.__factweaveRejected === true)"

_NOT_ACCEPTED = "accept"
"""Quasar's reason for a file the `accept` filter of the code zone refuses."""

_LANGUAGE_NAMES = {"python": "Python", "sql": "SQL", "toml": "TOML"}


def language_names(sources: CodeSources) -> str:
    """`Python, SQL, TOML, text`: the languages a profile reads, in its order."""
    names = dict.fromkeys(_LANGUAGE_NAMES.get(r.language, r.language) for r in sources.include)
    return ", ".join(names)


@dataclass(frozen=True)
class _RejectedFile:
    """A file the browser refused before sending it."""

    name: str
    reason: str


def _rejected_files(args: object) -> list[_RejectedFile]:
    """The files of a `rejected` event, as sent by _REJECTED_JS."""
    if not isinstance(args, list):
        return []
    return [
        _RejectedFile(str(entry.get("name", "")), str(entry.get("reason", "")))
        for entry in args
        if isinstance(entry, dict)
    ]


@dataclass(frozen=True)
class DocumentsPageUseCases:
    open_project: OpenProject
    list_documents: ListDocuments
    upload_document: UploadDocument
    import_document: ImportDocument
    reimport_document: ReimportDocument
    delete_document: DeleteDocument
    import_progress: ImportProgressBoard
    read_code_sources: ReadProjectCodeSources


class DocumentsPage:
    """Renders /projects/<name>/documents; one instance serves every client."""

    def __init__(
        self, use_cases: DocumentsPageUseCases, header: ProjectHeader, max_upload_mb: int
    ) -> None:
        self._open_project = use_cases.open_project
        self._list_documents = use_cases.list_documents
        self._upload_document = use_cases.upload_document
        self._import_document = use_cases.import_document
        self._reimport_document = use_cases.reimport_document
        self._delete_document = use_cases.delete_document
        self._import_progress = use_cases.import_progress
        self._read_code_sources = use_cases.read_code_sources
        self._header = header
        self._max_upload_mb = max_upload_mb

    def render(self, name: str) -> None:
        with page_column("max-w-4xl") as page:
            try:
                project = self._open_project.execute(name)
            except ProjectNotFoundError as error:
                breadcrumb()
                with card("w-full p-6"):
                    ui.label(error_text(error)).classes("text-negative").mark("not-found")
                return
            refresh_tabs = self._header.render(project, Tab.DOCUMENTS)
            upload_box = ui.column().classes("w-full gap-2")
            with card("w-full p-0 overflow-hidden"):
                with ui.row().classes(
                    "w-full items-center justify-between px-4 py-3 bg-slate-50 border-b "
                    "border-slate-100"
                ):
                    ui.label(t("project.documents")).classes("text-sm font-semibold text-slate-700")
                documents = (
                    ui.column()
                    .classes("w-full gap-0 divide-y divide-slate-100")
                    .mark("document-list")
                )
            last_snapshot: _DocumentsSnapshot = ()

            def refresh_if_changed() -> None:
                nonlocal last_snapshot
                current = self._rows(project)
                if current != last_snapshot:
                    last_snapshot = self._fill_documents(
                        project, documents, reimport, delete, current
                    )
                    refresh_tabs()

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
                    ui.notify(error_text(error), type="negative")
                    return
                start_import(document)

            async def delete(document: Document) -> None:
                if not await _confirm(
                    page,
                    t("project.delete_document_title", file_name=document.file_name),
                    t("project.delete_document_text"),
                ):
                    return
                try:
                    await run.io_bound(self._delete_document.execute, project, document.id)
                except (
                    DocumentNotFoundError,
                    DocumentIsImportingError,
                    DocumentCitedError,
                ) as error:
                    ui.notify(error_text(error), type="negative")
                except DocumentFileNotRemovedError as error:
                    ui.notify(error_text(error), type="warning")
                else:
                    ui.notify(t("project.document_deleted", file_name=document.file_name))
                refresh_if_changed()

            last_snapshot = self._fill_documents(
                project, documents, reimport, delete, self._rows(project)
            )
            code_sources = self._read_code_sources.find(project)
            upload_order = asyncio.Lock()  # files reach core in the order they were sent
            with (
                upload_box,
                ui.element("div").classes(
                    "w-full grid gap-3 md:grid-cols-2" if code_sources else "w-full"
                ),
            ):
                self._drop_zone(project, Importer.DOCLING, upload_order, start_import)
                if code_sources is not None:
                    self._drop_zone(
                        project, Importer.CODE, upload_order, start_import, code_sources
                    )
            ui.timer(REFRESH_SECONDS, refresh_if_changed)

    def _drop_zone(
        self,
        project: ProjectName,
        importer: Importer,
        upload_order: asyncio.Lock,
        start_import: Callable[[Document], None],
        code_sources: CodeSources | None = None,
    ) -> None:
        """A drop zone sending its files to one importer; the refused files are listed
        under it."""
        code = importer is Importer.CODE
        prefix = "code-" if code else ""
        zone = ui.column().classes("w-full gap-2 min-w-0")
        with zone:
            refusals = ui.column().classes("w-full gap-1").mark(f"{prefix}upload-errors")

        def show_refusal(text: str) -> None:
            with refusals:
                ui.label(text).classes("text-sm text-negative").mark(f"{prefix}upload-error")

        def too_large(file_name: str) -> str:
            return t(
                "project.upload_refused",
                file_name=file_name,
                error=error_text(FileTooLargeError(self._max_upload_mb)),
            )

        async def on_upload(event: events.UploadEventArguments) -> None:
            # One call per file: the browser sends each file of a batch on its own. The
            # lock keeps the files in the order they reached core.
            async with upload_order:
                content = await event.file.read()
                try:
                    document = await run.io_bound(
                        self._upload_document.execute,
                        project,
                        event.file.name,
                        content,
                        importer,
                    )
                except FileTooLargeError:
                    document = None
                    refusal = too_large(event.file.name)
                except (
                    DocumentAlreadyExistsError,
                    InvalidDocumentNameError,
                    ProjectNotFoundError,
                    NotACodeArchiveError,
                    ProfileReadsNoCodeError,
                    ProjectWithoutProfileError,
                ) as error:
                    document = None
                    refusal = error_text(error)
            if document is None:
                show_refusal(refusal)
                return
            start_import(document)

        def on_rejected(event: events.GenericEventArguments) -> None:
            # The browser refused files of a new pick before sending any of them.
            refusals.clear()
            for rejected in _rejected_files(event.args):
                if rejected.reason == _DUPLICATE:
                    # Not a DocumentFileName: any name the browser sends must show.
                    show_refusal(t("errors.DocumentAlreadyExistsError", file_name=rejected.name))
                elif rejected.reason == _NOT_ACCEPTED:
                    show_refusal(t("errors.NotACodeArchiveError", file_name=rejected.name))
                else:  # max-file-size
                    show_refusal(too_large(rejected.name))

        def on_added(event: events.GenericEventArguments) -> None:
            # A new pick: its refusals, if any, were just shown by on_rejected.
            if event.args is not True:
                refusals.clear()

        with zone:
            upload = (
                ui.upload(
                    multiple=True,
                    auto_upload=True,
                    max_file_size=self._max_upload_mb * 1024 * 1024,
                    on_upload=on_upload,
                )
                .on("rejected", on_rejected, js_handler=_REJECTED_JS)
                .on("added", on_added, js_handler=_ADDED_JS)
                .props("flat" + (f' accept="{CODE_ARCHIVE_SUFFIX}"' if code else ""))
                .classes("w-full fw-drop-zone")
                .mark(f"{prefix}upload")
            )
            # The header is the drop zone: the whole control takes dropped files, and the
            # add trigger (Quasar's file input, over the whole header) opens the picker on
            # a click. Quasar's own header (0.0B / 0.00%) is replaced.
            with (
                upload.add_slot("header"),
                ui.column()
                .classes(
                    "relative w-full items-center gap-1 py-6 cursor-pointer text-slate-500 "
                    "hover:text-indigo-600"
                )
                .mark(f"{prefix}drop-zone"),
            ):
                ui.element("q-uploader-add-trigger")
                ui.icon("folder_zip" if code else "upload_file", size="lg").classes(
                    "text-indigo-400"
                )
                ui.label(t("documents.zone_code" if code else "documents.zone_documents")).classes(
                    "text-xs font-semibold uppercase tracking-wider text-slate-400"
                )
                ui.label(t("documents.drop_code" if code else "documents.drop")).classes(
                    "text-sm font-medium text-center"
                )
                ui.label(t("documents.max_size", max_mb=self._max_upload_mb)).classes(
                    "text-xs text-slate-400"
                ).mark(f"{prefix}max-size")
                if code_sources is not None:
                    ui.label(t("documents.reads", languages=language_names(code_sources))).classes(
                        "text-xs text-slate-400"
                    ).mark("code-languages")
            refusals.move(zone)
            # Cleared once the whole batch is sent; never after one file, which would
            # abort the others.
            upload.on("finish", upload.reset, args=[])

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
                with ui.row().classes(
                    "w-full items-center justify-center p-8 gap-2 text-slate-500"
                ):
                    ui.icon("description", size="sm").classes("text-slate-300")
                    ui.label(t("project.empty")).classes("text-sm")
            for row in rows:
                document = row.document
                with (
                    ui.row()
                    .classes(
                        "w-full items-center justify-between px-4 py-3 gap-3 hover:bg-slate-50"
                    )
                    .mark("document")
                ):
                    with ui.row().classes("items-center gap-3 min-w-0 grow flex-wrap"):
                        code = document.importer is Importer.CODE
                        ui.icon("folder_zip" if code else "description", size="sm").classes(
                            "text-slate-400 shrink-0"
                        ).mark("code-archive-icon" if code else "document-icon")
                        if document.status is DocumentStatus.IMPORTED:
                            ui.link(
                                str(document.file_name),
                                f"/projects/{project}/documents/{document.id}",
                            ).classes(
                                "font-medium text-slate-900 hover:text-indigo-600 no-underline"
                            ).mark("document-link")
                        else:
                            ui.label(str(document.file_name)).classes("font-medium text-slate-900")
                        pill = status_pill(document.status.value, f"status-{document.status.value}")
                        durations = document.durations
                        if document.status is DocumentStatus.IMPORTED and durations is not None:
                            with pill:
                                ui.tooltip(
                                    t(
                                        "document.converted_in",
                                        duration=format_duration(durations.converted_seconds),
                                    )
                                ).mark("import-duration")
                        if row.stage is not None:
                            ui.label(row.stage).classes("text-xs text-slate-500").mark(
                                "import-stage"
                            )
                        if document.status is DocumentStatus.IMPORTED:
                            counts = tn("counts.passages", document.fragment_count)
                            archive = document.archive
                            if archive is not None:
                                counts = tn("counts.files", archive.file_count) + " · " + counts
                            count_label = (
                                ui.label(counts)
                                .classes("text-xs text-slate-500 tabular-nums")
                                .mark("fragment-count")
                            )
                            if archive is not None:
                                with count_label:
                                    ui.tooltip(
                                        t(
                                            "documents.archive_details",
                                            errors=archive.error_count,
                                            skipped=archive.skipped_count,
                                        )
                                    ).mark("archive-details")
                        if document.error:
                            ui.label(document.error).classes("text-xs text-negative").mark(
                                "document-error"
                            )
                    if document.status is not DocumentStatus.IMPORTING:
                        with (
                            ui.button(icon="more_horiz")
                            .props(
                                f'flat dense round size=sm aria-label="{t("documents.actions")}"'
                            )
                            .classes("text-slate-500 shrink-0")
                            .mark("document-menu"),
                            ui.menu(),
                        ):
                            ui.menu_item(
                                t("project.reimport"), partial(reimport, document.id)
                            ).mark("reimport")
                            ui.menu_item(t("common.delete"), partial(delete, document)).classes(
                                "text-negative"
                            ).mark("delete")
        return rows


async def _confirm(page: ui.column, title: str, text: str) -> bool:
    """A Cancel / Delete dialog; True when Delete is pressed."""
    with page, ui.dialog() as dialog, card("p-5 gap-3 min-w-80"):
        ui.label(title).classes("text-lg font-semibold text-slate-900").mark("confirm-title")
        ui.label(text).classes("text-sm text-slate-600")
        with ui.row().classes("w-full justify-end gap-2 pt-2"):
            ui.button(t("common.cancel"), on_click=lambda: dialog.submit(False)).props(
                "flat no-caps"
            ).mark("cancel-delete")
            ui.button(t("common.delete"), on_click=lambda: dialog.submit(True)).props(
                "unelevated no-caps color=negative"
            ).mark("confirm-delete")
    confirmed = await dialog
    dialog.delete()
    return confirmed is True
