"""Project page: documents of a project, upload, deletion (spec: docs/specs/ui.md)."""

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
    ReimportDocument,
    UploadDocument,
)
from factweave.application.profiles import ListProfiles
from factweave.application.progress import ImportProgressBoard
from factweave.application.projects import ChooseProfile, DeleteProject, ReadProjectProfile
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
from factweave.domain.facts import ProfileLockedError
from factweave.domain.profiles import ProfileNotFoundError
from factweave.domain.projects import ProjectImportingError, ProjectName, ProjectNotFoundError
from factweave.infrastructure.web.durations import format_duration, format_progress
from factweave.infrastructure.web.i18n import error_text, t, tn
from factweave.infrastructure.web.profile_page import profile_badge, profile_choice
from factweave.infrastructure.web.theme import back_link, card, page_column, status_pill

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
class ProjectPageUseCases:
    open_project: OpenProject
    list_documents: ListDocuments
    upload_document: UploadDocument
    import_document: ImportDocument
    reimport_document: ReimportDocument
    delete_document: DeleteDocument
    delete_project: DeleteProject
    import_progress: ImportProgressBoard
    read_project_profile: ReadProjectProfile
    choose_profile: ChooseProfile
    list_profiles: ListProfiles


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
        self._read_project_profile = use_cases.read_project_profile
        self._choose_profile = use_cases.choose_profile
        self._list_profiles = use_cases.list_profiles
        self._max_upload_mb = max_upload_mb

    def render(self, name: str) -> None:
        with page_column("max-w-4xl") as page:
            back_link(t("common.back_to_projects"), "/")
            try:
                project = self._open_project.execute(name)
            except ProjectNotFoundError as error:
                with card("w-full p-6"):
                    ui.label(error_text(error)).classes("text-negative").mark("not-found")
                return
            with ui.row().classes("w-full items-center justify-between gap-4"):
                ui.label(str(project)).classes(
                    "text-2xl font-semibold tracking-tight text-slate-900"
                )
                with ui.row().classes("items-center gap-2"):
                    ui.link(t("common.facts"), f"/projects/{project}/facts").classes(
                        "inline-flex items-center px-4 py-2 rounded-lg bg-indigo-600 text-white "
                        "text-sm font-medium hover:bg-indigo-700 no-underline transition-colors"
                    ).mark("facts-link")
                    ui.link(t("common.graph"), f"/projects/{project}/graph").classes(
                        "inline-flex items-center px-4 py-2 rounded-lg border border-indigo-200 "
                        "text-indigo-700 text-sm font-medium hover:bg-indigo-50 no-underline "
                        "transition-colors"
                    ).mark("graph-link")
                    ui.button(
                        t("project.delete_project"),
                        icon="delete_outline",
                        on_click=lambda: self._confirm_project_deletion(page, project),
                    ).props("outline no-caps color=negative").mark("delete-project")
            self._profile_section(project)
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
            with card("w-full p-5 gap-3"):
                ui.label(t("project.upload_title")).classes("text-sm font-semibold text-slate-700")
                upload_order = asyncio.Lock()
                refusals = ui.column().classes("w-full gap-1").mark("upload-errors")

                def show_refusal(text: str) -> None:
                    with refusals:
                        ui.label(text).classes("text-sm text-negative").mark("upload-error")

                def too_large(file_name: str) -> str:
                    return t(
                        "project.upload_refused",
                        file_name=file_name,
                        error=error_text(FileTooLargeError(self._max_upload_mb)),
                    )

                async def on_upload(event: events.UploadEventArguments) -> None:
                    # One call per file: the browser sends each file of a batch on its own.
                    # The lock keeps the files in the order they reached core.
                    async with upload_order:
                        content = await event.file.read()
                        try:
                            document = await run.io_bound(
                                self._upload_document.execute, project, event.file.name, content
                            )
                        except FileTooLargeError:
                            document = None
                            refusal = too_large(event.file.name)
                        except (
                            DocumentAlreadyExistsError,
                            InvalidDocumentNameError,
                            ProjectNotFoundError,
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
                            show_refusal(
                                t("errors.DocumentAlreadyExistsError", file_name=rejected.name)
                            )
                        else:  # max-file-size: the only other limit the control sets
                            show_refusal(too_large(rejected.name))

                def on_added(event: events.GenericEventArguments) -> None:
                    # A new pick: its refusals, if any, were just shown by on_rejected.
                    if event.args is not True:
                        refusals.clear()

                upload = (
                    ui.upload(
                        label=t("project.upload_label"),
                        multiple=True,
                        auto_upload=True,
                        max_file_size=self._max_upload_mb * 1024 * 1024,
                        on_upload=on_upload,
                    )
                    .on("rejected", on_rejected, js_handler=_REJECTED_JS)
                    .on("added", on_added, js_handler=_ADDED_JS)
                    .props("flat bordered")
                    .classes("w-full")
                    .mark("upload")
                )
                # Cleared once the whole batch is sent; never after one file, which would
                # abort the others.
                upload.on("finish", upload.reset, args=[])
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
                        ui.icon("description", size="sm").classes("text-slate-400 shrink-0")
                        if document.status is DocumentStatus.IMPORTED:
                            ui.link(
                                str(document.file_name),
                                f"/projects/{project}/documents/{document.id}",
                            ).classes(
                                "font-medium text-slate-900 hover:text-indigo-600 no-underline"
                            ).mark("document-link")
                        else:
                            ui.label(str(document.file_name)).classes("font-medium text-slate-900")
                        status_pill(document.status.value, f"status-{document.status.value}")
                        if row.stage is not None:
                            ui.label(row.stage).classes("text-xs text-slate-500").mark(
                                "import-stage"
                            )
                        if document.status is DocumentStatus.IMPORTED:
                            facts = tn("counts.fragments", document.fragment_count)
                            if document.durations is not None:
                                facts += (
                                    f" · {format_duration(document.durations.converted_seconds)}"
                                )
                            ui.label(facts).classes("text-xs text-slate-500 tabular-nums").mark(
                                "fragment-count"
                            )
                        if document.error:
                            ui.label(document.error).classes("text-xs text-negative").mark(
                                "document-error"
                            )
                    if document.status is not DocumentStatus.IMPORTING:
                        with ui.row().classes("items-center gap-1 shrink-0"):
                            ui.button(
                                t("project.reimport"),
                                icon="refresh",
                                on_click=partial(reimport, document.id),
                            ).props("flat dense no-caps size=sm").classes("text-slate-600").mark(
                                "reimport"
                            )
                            ui.button(
                                t("common.delete"),
                                icon="delete_outline",
                                on_click=partial(delete, document),
                            ).props("flat dense no-caps size=sm color=negative").mark("delete")
        return rows

    def _profile_section(self, project: ProjectName) -> None:
        """The project's profile, and the select changing it while it has no entity."""

        @ui.refreshable
        def section() -> None:
            current = self._read_project_profile.execute(project)
            with ui.row().classes("w-full items-center gap-4 flex-wrap"):
                profile_badge(self._read_project_profile, project)
                ui.space()
                binding = current.binding
                select = profile_choice(
                    self._list_profiles, None if binding is None else binding.name
                ).classes("w-72")
                if current.locked:
                    select.disable()
                    reason = ProfileLockedError(project, current.entity_count)
                    ui.label(error_text(reason)).classes("text-xs text-slate-500").mark(
                        "profile-locked"
                    )

                def choose() -> None:
                    chosen = select.value
                    if not chosen or (binding is not None and binding.name == chosen):
                        return
                    try:
                        self._choose_profile.execute(project, str(chosen))
                    except (ProfileLockedError, ProfileNotFoundError) as error:
                        ui.notify(error_text(error), type="negative")
                    else:
                        ui.notify(t("profile.chosen", profile=chosen), type="positive")
                    section.refresh()

                select.on_value_change(choose)

        section()

    async def _confirm_project_deletion(self, page: ui.column, project: ProjectName) -> None:
        with page, ui.dialog() as dialog, card("p-5 gap-3 min-w-80"):
            ui.label(t("project.delete_project_title", project=project)).classes(
                "text-lg font-semibold text-slate-900"
            )
            ui.label(t("project.delete_project_text")).classes("text-sm text-slate-600")
            typed = (
                ui.input(t("common.project_name"))
                .props("outlined dense")
                .classes("w-full")
                .mark("confirm-name")
            )
            with ui.row().classes("w-full justify-end gap-2 pt-2"):
                ui.button(t("common.cancel"), on_click=lambda: dialog.submit(False)).props(
                    "flat no-caps"
                ).mark("cancel-delete")
                ui.button(t("common.delete"), on_click=lambda: dialog.submit(True)).props(
                    "unelevated no-caps color=negative"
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
            ui.notify(error_text(error), type="negative")
            return
        ui.notify(t("project.deleted", project=project))
        ui.navigate.to("/")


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
