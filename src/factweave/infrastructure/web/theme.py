"""Shared visual tokens and layout primitives for the NiceGUI web interface."""

from nicegui import ui

from factweave.infrastructure.web.i18n import t

_GLOBAL_CSS = """
.fw-source mark {
    background-color: #fef08a;
    color: #713f12;
    padding: 0.05rem 0.25rem;
    border-radius: 0.25rem;
    font-weight: 500;
}
.fw-kbd {
    display: inline-block;
    padding: 0.1rem 0.4rem;
    font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
    font-size: 0.75rem;
    line-height: 1.2;
    color: #334155;
    background-color: #f1f5f9;
    border: 1px solid #cbd5e1;
    border-radius: 0.3rem;
}
.fw-drop-zone {
    border: 2px dashed #c7d2fe;
    border-radius: 0.75rem;
    background-color: #ffffff;
    max-height: none;
}
.fw-drop-zone .q-uploader__header {
    background-color: transparent;
    color: inherit;
}
.fw-drop-zone .q-uploader__list {
    min-height: 0;
    padding: 0 0.5rem;
}
.fw-row-actions {
    visibility: hidden;
}
.fw-row:hover .fw-row-actions,
.fw-row-selected .fw-row-actions {
    visibility: visible;
}
.q-card--bordered {
    border-color: #e2e8f0;
}
"""

_STATUS_PILL_TONES = {
    "imported": "bg-emerald-50 text-emerald-700 border-emerald-200",
    "validated": "bg-emerald-50 text-emerald-700 border-emerald-200",
    "importing": "bg-sky-50 text-sky-700 border-sky-200",
    "proposed": "bg-slate-100 text-slate-700 border-slate-200",
    "failed": "bg-red-50 text-red-700 border-red-200",
    "rejected": "bg-red-50 text-red-700 border-red-200",
}


def apply_theme() -> None:
    """Configure the restrained slate/indigo palette and shared page styles."""
    ui.colors(
        primary="#4f46e5",
        secondary="#475569",
        accent="#4f46e5",
        dark="#0f172a",
        positive="#059669",
        negative="#dc2626",
        info="#0284c7",
        warning="#d97706",
    )
    ui.query("body").classes("bg-slate-50 text-slate-900")
    ui.add_css(_GLOBAL_CSS)


def page_column(max_width: str = "max-w-5xl") -> ui.column:
    """Centered main content column with consistent padding and vertical rhythm."""
    return ui.column().classes(f"w-full {max_width} mx-auto px-4 sm:px-6 py-6 gap-5")


def card(classes: str = "") -> ui.card:
    """Flat white card with a crisp 1 px slate border."""
    return ui.card().props("flat bordered").classes(f"bg-white rounded-xl {classes}".strip())


def back_link(label: str, target: str) -> ui.link:
    """Breadcrumb-style back link at the top of a detail page."""
    return (
        ui.link(label, target)
        .classes("text-sm font-medium text-slate-500 hover:text-indigo-600 no-underline")
        .mark("back")
    )


def status_pill(text: str, marker: str) -> ui.label:
    """Semantic status pill rendered as a `ui.label`: `text` is the status value, shown
    translated."""
    tone = _STATUS_PILL_TONES.get(text, "bg-slate-100 text-slate-700 border-slate-200")
    return (
        ui.label(t(f"status.{text}"))
        .classes(f"px-2.5 py-0.5 rounded-full text-xs font-medium border {tone}")
        .mark(marker)
    )
