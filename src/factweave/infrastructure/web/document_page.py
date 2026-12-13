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
)
from factweave.domain.projects import ProjectName, ProjectNotFoundError
from factweave.infrastructure.web.durations import format_duration

ALL_FRAGMENTS = "All fragments"
RENDERED = "Rendered"
SOURCE = "Source"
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


SELECTED = "bg-primary text-white"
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

    def __init__(self, use_cases: DocumentPageUseCases) -> None:
        self._use_cases = use_cases

    def render(self, name: str, document_id: str, fragment: str = "") -> None:
        """`fragment` (query parameter): id of a fragment to show first, highlighted."""
        with ui.column().classes("w-full max-w-6xl mx-auto"):
            ui.link(f"← {name}", f"/projects/{name}").mark("back")
            try:
                project = self._use_cases.open_project.execute(name)
            except ProjectNotFoundError as error:
                ui.label(str(error)).mark("not-found")
                return
            if not document_id.isdigit():
                ui.label(f"Document {document_id} not found").mark("not-found")
                return
            try:
                document = self._use_cases.get_document.execute(project, int(document_id))
            except DocumentNotFoundError as error:
                ui.label(str(error)).mark("not-found")
                return
            self._header(project, document)
            if document.status is not DocumentStatus.IMPORTED:
                ui.label(document.status.value).mark(f"status-{document.status.value}")
                if document.error:
                    ui.label(document.error).classes("text-negative").mark("document-error")
                return
            target = int(fragment) if fragment.isdigit() else None
            self._body(project, document, target)

    def _header(self, project: ProjectName, document: Document) -> None:
        ui.label(str(document.file_name)).classes("text-2xl").mark("file-name")
        facts = f"{document.fragment_count} fragments"
        if document.page_count:
            facts += f" · {document.page_count} pages"
        if document.durations is not None:
            facts += f" · converted in {format_duration(document.durations.converted_seconds)}"
            if document.durations.waited_seconds >= 1:
                facts += f", waited {format_duration(document.durations.waited_seconds)}"
        ui.label(facts).mark("document-facts")
        if document.status is not DocumentStatus.IMPORTED:
            return
        with ui.row():
            ui.button(
                "View docling JSON", on_click=lambda: self._view_json(project, document)
            ).props("outline").mark("view-json")
            ui.button(
                "Download docling JSON", on_click=lambda: self._download_json(project, document)
            ).props("outline").mark("download-json")

    async def _download_json(self, project: ProjectName, document: Document) -> None:
        try:
            text = await run.io_bound(
                self._use_cases.read_docling_json.execute, project, document.id
            )
        except DoclingJsonMissingError as error:
            ui.notify(str(error), type="warning")
            return
        ui.download.content(text.encode(), f"{document.file_name}.docling.json", "application/json")

    async def _view_json(self, project: ProjectName, document: Document) -> None:
        with ui.dialog().props("maximized") as dialog, ui.card().classes("w-full h-full"):
            with ui.row().classes("w-full items-center justify-between"):
                ui.label(f"{document.file_name}.docling.json").classes("text-lg")
                ui.button("Close", on_click=dialog.close).props("flat").mark("close-json")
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
                ui.label(str(error)).mark("json-dialog-message")
            return
        with content:
            _json_viewer(text).classes("w-full h-full").mark("document-json")

    def _body(self, project: ProjectName, document: Document, target: int | None) -> None:
        view = _View()
        start = (
            None
            if target is None
            else self._use_cases.locate_fragment.execute(project, document.id, target)
        )
        with ui.row().classes("w-full no-wrap items-start gap-6"):
            outline_column = ui.column().classes("w-1/3 gap-0").mark("outline")
            with ui.column().classes("w-2/3"):
                page_input = (
                    ui.number("Page", min=1, max=document.page_count, format="%d")
                    .props("clearable dense")
                    .mark("page-filter")
                )
                page_input.set_visibility(document.page_count > 0)
                text_mode = ui.toggle([RENDERED, SOURCE], value=RENDERED).props("dense")
                text_mode.mark("text-mode")
                with ui.row().classes("items-center"):
                    previous_button = ui.button("Previous").props("flat").mark("previous")
                    counter = ui.label().mark("counter")
                    next_button = ui.button("Next").props("flat").mark("next")
                fragment_column = ui.column().classes("w-full").mark("fragments")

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
            counter.text = f"{first}\u2013{view.offset + len(page.fragments)} of {page.total}"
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
            return button.classes("w-full").style(f"padding-left: {indent}rem")

        with outline_column:
            all_entry = entry_button(ALL_FRAGMENTS, 0).classes(SELECTED).mark("outline-all")
            all_entry.on_click(lambda: select(None, all_entry))
            for entry in self._use_cases.outline_document.execute(project, document.id):
                heading = entry.headings[-1]
                button = entry_button(f"{heading} ({entry.fragment_count})", len(entry.headings))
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
        card = (
            ui.card().classes("w-full").mark("fragment fragment-target" if target else "fragment")
        )
        if target:
            card.classes("ring-2 ring-primary")
        with card:
            with ui.row().classes("items-baseline gap-3 text-sm text-grey-8"):
                ui.label(f"#{fragment.id}").classes("font-mono").mark("fragment-id")
                if fragment.headings:
                    ui.label(" > ".join(fragment.headings)).mark("fragment-headings")
                if fragment.pages:
                    pages = ", ".join(str(page) for page in fragment.pages)
                    ui.label(f"p. {pages}").mark("fragment-pages")
                if fragment.truncated:
                    ui.badge("truncated", color="warning").mark("truncated")
            if rendered:
                # sanitize=True: HTML found in a document is never run in the browser
                ui.markdown(
                    markdown_source(fragment.text), extras=MARKDOWN_EXTRAS, sanitize=True
                ).classes("w-full").mark("fragment-markdown")
            else:
                ui.label(fragment.text).classes("whitespace-pre-wrap font-mono text-sm").mark(
                    "fragment-text"
                )
            panel = ui.expansion("Docling items").classes("w-full").mark("docling-items")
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
                        ui.label(str(error)).mark("docling-items-message")
                    return
                with panel:
                    for item in items:
                        summary = f"{item.ref} · {item.label or 'not found in docling JSON'}"
                        if item.pages:
                            summary += " · p. " + ", ".join(str(p) for p in item.pages)
                        ui.label(summary).classes("font-mono text-sm").mark("docling-item")
                        if item.json is not None:
                            _json_viewer(item.json).classes("w-full").mark("docling-item-json")

            panel.on_value_change(load)
