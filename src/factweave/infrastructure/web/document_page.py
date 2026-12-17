"""Document page: fragments, outline and docling JSON of a document (spec: docs/specs/ui.md)."""

import re
from dataclasses import dataclass, field
from functools import partial

from nicegui import run, ui

from factweave.application.docling import (
    MAX_VIEWABLE_JSON_BYTES,
    DoclingJsonMissingError,
    DoclingJsonTooLargeError,
    ReadDoclingItems,
    ReadDoclingJson,
)
from factweave.application.documents import GetDocument, OpenProject
from factweave.application.reading import (
    DEFAULT_FRAGMENTS_PER_READ,
    FragmentView,
    LocateFragment,
    OutlineDocument,
    ReadFragments,
)
from factweave.domain.documents import (
    Document,
    DocumentNotFoundError,
    DocumentStatus,
    FragmentFilter,
    Importer,
)
from factweave.domain.projects import ProjectName, ProjectNotFoundError
from factweave.infrastructure.web.durations import format_duration
from factweave.infrastructure.web.i18n import error_text, t, tn
from factweave.infrastructure.web.names import lines_text
from factweave.infrastructure.web.project_header import ProjectHeader, Tab, breadcrumb
from factweave.infrastructure.web.theme import card, page_column, status_pill

RENDERED = "rendered"
SOURCE = "source"
MARKDOWN_EXTRAS = ["tables", "break-on-newline"]
_LINE_START_NUMBER = re.compile(r"^(\s*\d+)([.)])(\s)")
_BULLET = re.compile(r"^\s*[-*+] ")


def _line_kind(line: str) -> str:
    if line.lstrip().startswith("|"):
        return "table"
    return "bullet" if _BULLET.match(line) else "text"


def markdown_source(text: str) -> str:
    """Prepare a fragment's text for Markdown rendering, keeping it as docling wrote it.

    - A number starting a line (`3. `, `3) `) is escaped: Markdown would otherwise turn
      it into a list numbered from 1, and article numbers matter.
    - A blank line separates tables, bullet lists and text: docling puts a table right
      under the heading line, where Markdown would not see it as a table.
    """
    lines: list[str] = []
    previous_kind: str | None = None
    for line in text.split("\n"):
        kind = _line_kind(line)
        if previous_kind is not None and kind != previous_kind:
            lines.append("")
        lines.append(_LINE_START_NUMBER.sub(r"\1\\\2\3", line))
        previous_kind = kind
    return "\n".join(lines)


SELECTED = "bg-indigo-50 text-indigo-700 font-medium"
_READ_ONLY_TREE = {"readOnly": True, "mode": "tree", "mainMenuBar": False}


@dataclass(frozen=True)
class DocumentPageUseCases:
    open_project: OpenProject
    get_document: GetDocument
    outline_document: OutlineDocument
    read_fragments: ReadFragments
    read_docling_json: ReadDoclingJson
    read_docling_items: ReadDoclingItems
    locate_fragment: LocateFragment


def _json_viewer(text: str) -> ui.json_editor:
    """Read-only JSON tree; the browser parses the text."""
    return ui.json_editor({"content": {"text": text}, **_READ_ONLY_TREE})


@dataclass
class _View:
    """What one client looks at: filters and position in the fragments."""

    section: str | None = None
    page: int | None = None
    offset: int = 0
    next_offset: int | None = None
    rendered: bool = True
    previous_offsets: list[int] = field(default_factory=list)
    """Offsets of the pages shown before: a page can be short (text cap)."""


class DocumentPage:
    """Renders /projects/<name>/documents/<id>; one instance serves every client."""

    def __init__(self, use_cases: DocumentPageUseCases, header: ProjectHeader) -> None:
        self._use_cases = use_cases
        self._project_header = header

    def render(self, name: str, document_id: str, fragment: str = "") -> None:
        """`fragment` (query parameter): id of a fragment to show first, highlighted."""
        with page_column("max-w-screen-xl"):
            try:
                project = self._use_cases.open_project.execute(name)
            except ProjectNotFoundError as error:
                breadcrumb()
                with card("w-full p-6"):
                    ui.label(error_text(error)).classes("text-negative").mark("not-found")
                return
            self._project_header.render(project, Tab.DOCUMENTS)
            if not document_id.isdigit():
                with card("w-full p-6"):
                    ui.label(t("errors.DocumentNotFoundError", document_id=document_id)).classes(
                        "text-negative"
                    ).mark("not-found")
                return
            try:
                document = self._use_cases.get_document.execute(project, int(document_id))
            except DocumentNotFoundError as error:
                with card("w-full p-6"):
                    ui.label(error_text(error)).classes("text-negative").mark("not-found")
                return
            self._header(project, document)
            if document.status is not DocumentStatus.IMPORTED:
                with card("w-full p-5 gap-2"):
                    status_pill(document.status.value, f"status-{document.status.value}")
                    if document.error:
                        ui.label(document.error).classes("text-sm text-negative").mark(
                            "document-error"
                        )
                return
            target = int(fragment) if fragment.isdigit() else None
            self._body(project, document, target)

    def _header(self, project: ProjectName, document: Document) -> None:
        with ui.row().classes("w-full items-start justify-between gap-4 flex-wrap"):
            with ui.column().classes("gap-1"):
                ui.label(str(document.file_name)).classes(
                    "text-2xl font-semibold tracking-tight text-slate-900"
                ).mark("file-name")
                facts = tn("counts.fragments", document.fragment_count)
                if document.archive is not None:
                    facts = tn("counts.files", document.archive.file_count) + " · " + facts
                if document.page_count:
                    facts += " · " + tn("counts.pages", document.page_count)
                if document.durations is not None:
                    converted = format_duration(document.durations.converted_seconds)
                    facts += " · " + t("document.converted_in", duration=converted)
                    if document.durations.waited_seconds >= 1:
                        waited = format_duration(document.durations.waited_seconds)
                        facts += ", " + t("document.waited", duration=waited)
                ui.label(facts).classes("text-sm text-slate-500 tabular-nums").mark(
                    "document-facts"
                )
            if document.status is DocumentStatus.IMPORTED and document.importer is Importer.DOCLING:
                with ui.row().classes("items-center gap-2"):
                    ui.button(
                        t("document.view_json"),
                        icon="data_object",
                        on_click=lambda: self._view_json(project, document),
                    ).props("outline no-caps size=sm").mark("view-json")
                    ui.button(
                        t("document.download_json"),
                        icon="download",
                        on_click=lambda: self._download_json(project, document),
                    ).props("outline no-caps size=sm").mark("download-json")

    async def _download_json(self, project: ProjectName, document: Document) -> None:
        try:
            text = await run.io_bound(
                self._use_cases.read_docling_json.execute, project, document.id
            )
        except DoclingJsonMissingError as error:
            ui.notify(error_text(error), type="warning")
            return
        ui.download.content(text.encode(), f"{document.file_name}.docling.json", "application/json")

    async def _view_json(self, project: ProjectName, document: Document) -> None:
        with ui.dialog().props("maximized") as dialog, ui.card().classes("w-full h-full"):
            with ui.row().classes("w-full items-center justify-between"):
                ui.label(f"{document.file_name}.docling.json").classes("text-lg")
                ui.button(t("common.close"), on_click=dialog.close).props("flat").mark("close-json")
            content = ui.column().classes("w-full grow").mark("json-dialog")
        dialog.on("hide", dialog.delete)
        dialog.open()
        try:
            text = await run.io_bound(
                self._use_cases.read_docling_json.execute,
                project,
                document.id,
                MAX_VIEWABLE_JSON_BYTES,
            )
        except (DoclingJsonMissingError, DoclingJsonTooLargeError) as error:
            with content:
                ui.label(error_text(error)).mark("json-dialog-message")
            return
        with content:
            _json_viewer(text).classes("w-full h-full").mark("document-json")

    def _body(self, project: ProjectName, document: Document, target: int | None) -> None:
        view = _View(rendered=document.importer is Importer.DOCLING)
        start = (
            None
            if target is None
            else self._use_cases.locate_fragment.execute(project, document.id, target)
        )
        with ui.row().classes("w-full no-wrap items-start gap-5"):
            with card("w-1/3 sticky top-4 p-3 max-h-[85vh] overflow-y-auto gap-2"):
                ui.label(t("document.outline")).classes(
                    "text-xs font-semibold uppercase tracking-wider text-slate-400 px-2"
                )
                outline_column = ui.column().classes("w-full gap-0.5").mark("outline")
            with ui.column().classes("w-2/3 gap-4 min-w-0"):
                with (
                    card("w-full p-3"),
                    ui.row().classes("w-full items-center justify-between gap-3 flex-wrap"),
                ):
                    with ui.row().classes("items-center gap-3"):
                        page_input = (
                            ui.number(
                                t("document.page"), min=1, max=document.page_count, format="%d"
                            )
                            .props("clearable dense outlined")
                            .classes("w-28")
                            .mark("page-filter")
                        )
                        page_input.set_visibility(document.page_count > 0)
                        code = document.importer is Importer.CODE
                        text_mode = (
                            ui.toggle(
                                {
                                    RENDERED: t("document.mode_rendered"),
                                    SOURCE: t("document.mode_source"),
                                },
                                value=RENDERED,
                            )
                            .props("dense unelevated no-caps")
                            .mark("text-mode")
                        )
                        text_mode.set_visibility(not code)  # code reads as written
                    with ui.row().classes("items-center gap-1"):
                        previous_button = (
                            ui.button(t("common.previous"), icon="chevron_left")
                            .props("flat dense no-caps")
                            .mark("previous")
                        )
                        counter = (
                            ui.label()
                            .classes("text-sm text-slate-600 tabular-nums px-2")
                            .mark("counter")
                        )
                        next_button = (
                            ui.button(t("common.next"), icon="chevron_right")
                            .props("flat dense no-caps")
                            .mark("next")
                        )
                fragment_column = ui.column().classes("w-full gap-3").mark("fragments")

        def show() -> None:
            page = self._use_cases.read_fragments.execute(
                project,
                document.id,
                FragmentFilter(page=view.page, section=view.section),
                view.offset,
                DEFAULT_FRAGMENTS_PER_READ,
            )
            view.next_offset = page.next_offset
            first = view.offset + 1 if page.fragments else 0
            counter.text = t(
                "common.range",
                first=first,
                last=view.offset + len(page.fragments),
                total=page.total,
            )
            previous_button.set_enabled(view.offset > 0)
            next_button.set_enabled(page.next_offset is not None)
            fragment_column.clear()
            with fragment_column:
                for fragment in page.fragments:
                    self._fragment(
                        project,
                        document,
                        fragment,
                        rendered=view.rendered,
                        target=fragment.id == target,
                    )

        def go_next() -> None:
            if view.next_offset is not None:
                view.previous_offsets.append(view.offset)
                view.offset = view.next_offset
                show()

        def go_previous() -> None:
            if view.previous_offsets:
                view.offset = view.previous_offsets.pop()
            else:  # opened at a fragment
                view.offset = max(0, view.offset - DEFAULT_FRAGMENTS_PER_READ)
            show()

        def from_start() -> None:
            view.offset = 0
            view.previous_offsets.clear()
            show()

        def select(section: str | None, entry: ui.button) -> None:
            view.section = section
            for element in outline_column.default_slot.children:
                element.classes(remove=SELECTED)
            entry.classes(SELECTED)
            from_start()

        def on_page() -> None:
            view.page = int(page_input.value) if page_input.value else None
            from_start()

        def on_text_mode() -> None:
            view.rendered = text_mode.value == RENDERED
            show()  # same filters, same fragments

        text_mode.on_value_change(on_text_mode)
        previous_button.on_click(go_previous)
        next_button.on_click(go_next)
        page_input.on_value_change(on_page)

        def entry_button(text: str, indent: int) -> ui.button:
            button = ui.button(text).props("flat no-caps dense align=left")
            return button.classes("w-full rounded-lg text-sm text-slate-700").style(
                f"padding-left: {0.5 + indent * 0.75}rem"
            )

        with outline_column:
            all_entry = (
                entry_button(t("document.mode_all"), 0).classes(SELECTED).mark("outline-all")
            )
            all_entry.on_click(lambda: select(None, all_entry))
            for entry in self._use_cases.outline_document.execute(project, document.id):
                heading = entry.headings[-1]
                button = entry_button(
                    t("document.outline_entry", heading=heading, count=entry.fragment_count),
                    len(entry.headings),
                )
                button.mark("outline-entry").on_click(partial(select, heading, button))
        if start is None:
            from_start()
        else:
            view.offset = start
            show()

    def _fragment(
        self,
        project: ProjectName,
        document: Document,
        fragment: FragmentView,
        *,
        rendered: bool,
        target: bool = False,
    ) -> None:
        card_element = card("w-full p-4 gap-2.5").mark(
            "fragment fragment-target" if target else "fragment"
        )
        if target:
            card_element.classes("ring-2 ring-indigo-500 bg-indigo-50/30")
        with card_element:
            with ui.row().classes("items-center gap-2.5 text-xs text-slate-500 flex-wrap"):
                ui.label(f"#{fragment.id}").classes(
                    "font-mono px-2 py-0.5 rounded bg-slate-100 text-slate-700"
                ).mark("fragment-id")
                if fragment.headings:
                    ui.label(" > ".join(fragment.headings)).classes(
                        "font-medium text-slate-600"
                    ).mark("fragment-headings")
                if fragment.pages:
                    pages = ", ".join(str(page) for page in fragment.pages)
                    ui.label(t("common.pages", pages=pages)).classes("tabular-nums").mark(
                        "fragment-pages"
                    )
                if fragment.code is not None:
                    ui.label(lines_text(fragment.code)).classes("font-mono tabular-nums").mark(
                        "fragment-lines"
                    )
                if fragment.truncated:
                    ui.badge("truncated", color="warning").mark("truncated")
            if rendered:
                # sanitize=True: HTML found in a document is never run in the browser
                ui.markdown(
                    markdown_source(fragment.text), extras=MARKDOWN_EXTRAS, sanitize=True
                ).classes("w-full text-slate-800 leading-relaxed").mark("fragment-markdown")
            else:
                ui.label(fragment.text).classes(
                    "whitespace-pre-wrap font-mono text-sm text-slate-800 bg-slate-50 p-3 "
                    "rounded-lg border border-slate-200"
                ).mark("fragment-text")
            if fragment.code is not None:
                return  # no docling items in a code archive
            panel = (
                ui.expansion(t("document.docling_items"))
                .props("dense")
                .classes("w-full bg-slate-50 rounded-lg border border-slate-200 text-slate-600")
                .mark("docling-items")
            )
            loaded = False

            async def load() -> None:
                nonlocal loaded
                if loaded or not panel.value:
                    return
                loaded = True
                try:
                    items = await run.io_bound(
                        self._use_cases.read_docling_items.execute,
                        project,
                        document.id,
                        fragment.item_refs,
                    )
                except DoclingJsonMissingError as error:
                    with panel:
                        ui.label(error_text(error)).mark("docling-items-message")
                    return
                with panel:
                    for item in items:
                        summary = f"{item.ref} · {item.label or t('document.item_not_found')}"
                        if item.pages:
                            summary += " · p. " + ", ".join(str(p) for p in item.pages)
                        ui.label(summary).classes("font-mono text-sm").mark("docling-item")
                        if item.json is not None:
                            _json_viewer(item.json).classes("w-full").mark("docling-item-json")

            panel.on_value_change(load)
