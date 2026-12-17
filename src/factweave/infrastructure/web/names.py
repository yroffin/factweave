"""How stored identifiers and sources read on the pages (spec: docs/specs/ui.md, Kept as
stored)."""

from nicegui import ui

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


def source_text(document_name: str, pages: tuple[int, ...]) -> str:
    """`rc.pdf, p. 2, 3`, or the file name alone when the fragment has no page."""
    if not pages:
        return document_name
    return t("review.source", document=document_name, pages=", ".join(str(page) for page in pages))
