"""How stored identifiers and sources read on the pages (spec: docs/specs/ui.md, Kept as
stored)."""

from nicegui import ui

from factweave.domain.documents import CodeLocation
from factweave.infrastructure.web.i18n import t


def display_name(name: str) -> str:
    """An entity type, attribute, relation type or issue kind as a reviewer reads it:
    `service_level` -> `service level`."""
    return name.replace("_", " ")


def name_label(name: str, classes: str = "") -> ui.label:
    """The displayed name, the stored name in its tooltip."""
    label = ui.label(display_name(name)).classes(classes)
    with label:
        ui.tooltip(name)
    return label


def source_text(
    document_name: str, pages: tuple[int, ...], code: CodeLocation | None = None
) -> str:
    """`rc.pdf, p. 2, 3`, `app.zip · app/api.py:12-30` in a code archive, or the file
    name alone when the fragment has no page."""
    if code is not None:
        return t(
            "review.source_code",
            document=document_name,
            path=code.path,
            start=code.line_start,
            end=code.line_end,
        )
    if not pages:
        return document_name
    return t("review.source", document=document_name, pages=", ".join(str(page) for page in pages))


def lines_text(code: CodeLocation) -> str:
    """`app/api.py:12-30`."""
    return t("common.lines", path=code.path, start=code.line_start, end=code.line_end)
