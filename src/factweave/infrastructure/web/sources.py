"""Side panel showing the fragment a fact cites (spec: docs/specs/ui.md, Source panel);
shared by the Facts and Alerts pages."""

import html
import re

from nicegui import run, ui

from factweave.application.reading import GetFragments
from factweave.domain.documents import FragmentNotFoundError
from factweave.domain.projects import ProjectName
from factweave.infrastructure.web.i18n import error_text, t
from factweave.infrastructure.web.names import lines_text
from factweave.infrastructure.web.theme import card


def highlighted(text: str, raw_text: str | None) -> tuple[str, bool]:
    """The fragment text as HTML (escaped) with the raw text in <mark>, and whether it
    was found: as written first, else ignoring case and runs of white space."""
    if raw_text and raw_text.strip():
        start = text.find(raw_text)
        end = start + len(raw_text)
        if start < 0:
            words = [re.escape(word) for word in raw_text.split()]
            match = re.search(r"\s+".join(words), text, re.IGNORECASE)
            start, end = (match.start(), match.end()) if match else (-1, -1)
        if start >= 0:
            marked = (
                html.escape(text[:start])
                + "<mark>"
                + html.escape(text[start:end])
                + "</mark>"
                + html.escape(text[end:])
            )
            return marked, True
    return html.escape(text), False


def source_panel() -> ui.column:
    """The hidden panel, placed right of the page content."""
    panel = ui.column().classes("w-96 shrink-0 sticky top-4").mark("source-panel")
    panel.set_visibility(False)
    return panel


async def show_source(
    panel: ui.column,
    get_fragments: GetFragments,
    project: ProjectName,
    *,
    document_id: int,
    document_name: str,
    fragment_id: int,
    raw_text: str | None,
) -> None:
    """Fill the panel with the fragment, the raw text highlighted, and show it."""
    try:
        selection = await run.io_bound(get_fragments.execute, project, [fragment_id])
    except FragmentNotFoundError as error:
        ui.notify(error_text(error), type="negative")
        return
    [fragment] = selection.fragments
    panel.clear()
    with panel, card("w-full p-0 overflow-hidden"):
        with ui.row().classes(
            "w-full items-center justify-between px-4 py-3 bg-slate-50 border-b border-slate-100"
        ):
            ui.label(document_name).classes("text-base font-semibold text-slate-900").mark(
                "source-document"
            )
            ui.button(
                t("common.close"), icon="close", on_click=lambda: panel.set_visibility(False)
            ).props("flat dense no-caps size=sm").classes("text-slate-600").mark("close-source")
        with ui.column().classes("w-full p-4 gap-3"):
            with ui.row().classes("items-center gap-2 text-xs text-slate-500 flex-wrap"):
                ui.label(f"#{fragment.id}").classes(
                    "font-mono px-2 py-0.5 rounded bg-slate-100 text-slate-700"
                ).mark("source-fragment-id")
                if fragment.pages:
                    pages = ", ".join(str(page) for page in fragment.pages)
                    ui.label(t("common.pages", pages=pages)).classes("tabular-nums").mark(
                        "source-pages"
                    )
                if fragment.code is not None:
                    ui.label(lines_text(fragment.code)).classes("font-mono tabular-nums").mark(
                        "source-lines"
                    )
                if fragment.headings:
                    ui.label(" > ".join(fragment.headings)).classes(
                        "font-medium text-slate-600"
                    ).mark("source-headings")
            content, found = highlighted(fragment.text, raw_text)
            ui.html(content).classes(
                "fw-source whitespace-pre-wrap text-sm leading-relaxed text-slate-800 "
                "bg-slate-50 p-3 rounded-lg border border-slate-200 max-h-[60vh] overflow-y-auto"
            ).mark("source-text")
            if raw_text and not found:
                ui.label(t("sources.raw_text_not_found")).classes(
                    "text-xs text-warning font-medium"
                ).mark("raw-text-not-found")
            ui.link(
                t("sources.open_in_document"),
                f"/projects/{project}/documents/{document_id}?fragment={fragment.id}",
            ).classes(
                "text-sm font-medium text-indigo-600 hover:text-indigo-800 no-underline"
            ).mark("source-link")
    panel.set_visibility(True)
