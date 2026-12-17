"""The cards of the Review page: findings, and other entities as compact tables
(spec: docs/specs/ui.md, Review page)."""

import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from functools import partial

from nicegui import ui

from factweave.application.review import EntityDecision
from factweave.domain.documents import FragmentSource
from factweave.domain.facts import (
    Agreement,
    AttributeFacts,
    AttributeValue,
    EntityAttributes,
    FactStatus,
    Relation,
)
from factweave.domain.projects import ProjectName
from factweave.domain.review import ReviewDecision
from factweave.domain.validation import RawValue
from factweave.infrastructure.web.i18n import t, tn
from factweave.infrastructure.web.names import display_name, name_label, source_text
from factweave.infrastructure.web.theme import card

FINDING_TYPE = "issue"
_FINDING_PARTS = ("summary", "kind", "severity", "evidence")
"""Attributes of a finding the card shows in their own place."""
_STATUS_COLORS = {
    FactStatus.PROPOSED: "grey",
    FactStatus.VALIDATED: "positive",
    FactStatus.REJECTED: "negative",
}
_SEVERITY_COLORS = {"error": "negative", "warning": "warning", "info": "info"}


def format_value(value: RawValue, unit: str | None) -> str:
    """A fact value as the page shows it, followed by its unit."""
    if isinstance(value, bool):
        text = "true" if value else "false"
    elif isinstance(value, str):
        text = value
    elif isinstance(value, list):
        text = ", ".join(str(item) for item in value)
    elif isinstance(value, float) and value.is_integer():
        text = str(int(value))
    else:
        text = json.dumps(value, ensure_ascii=False)
    return f"{text} {unit}" if unit else text


@dataclass(frozen=True)
class Item:
    """A row the keyboard selects: `v` and `r` act on it while it is to review."""

    pending: bool
    validate: Callable[[], Awaitable[None]]
    reject: Callable[[], Awaitable[None]]


def status_badge(status: FactStatus, marker: str) -> None:
    ui.badge(t(f"status.{status.value}"), color=_STATUS_COLORS[status]).props("outline").mark(
        marker
    )


def _first_text(group: AttributeFacts | None) -> str | None:
    if group is None:
        return None
    for value in group.values:
        if any(f.status is not FactStatus.REJECTED for f in value.facts):
            return format_value(value.value, value.unit)
    return format_value(group.values[0].value, group.values[0].unit) if group.values else None


@dataclass(frozen=True)
class CardActions:
    """What the buttons of a card call."""

    review_facts: Callable[[tuple[int, ...], ReviewDecision, bool], Awaitable[None]]
    resolve: Callable[[int], Awaitable[None]]
    review_entity: Callable[[int, EntityDecision], Awaitable[None]]
    confirm_finding: Callable[[EntityAttributes], Awaitable[None]]
    undo_entity: Callable[[EntityAttributes], Awaitable[None]]
    review_relation: Callable[[int, ReviewDecision, bool], Awaitable[None]]
    open_source: Callable[[int, int, str, str | None], Awaitable[None]]
    """fragment id, document id, document name, raw text."""
    select: Callable[[str], None]
    register: Callable[[str, ui.element, Item], None]
    sources: dict[int, FragmentSource]
    """Source of each fragment cited on the page, by fragment id."""


def _source_button(
    actions: CardActions, fragment_id: int, raw_text: str | None, marker: str, run_id: int
) -> None:
    """`<file name>, p. <pages>`, opening the source panel; the run and fragment id in
    its tooltip."""
    source = actions.sources.get(fragment_id)
    if source is None:
        return
    with (
        ui.button(
            source_text(source.document_name, source.pages, source.code),
            icon="description",
            on_click=partial(
                actions.open_source,
                fragment_id,
                source.document_id,
                source.document_name,
                raw_text,
            ),
        )
        .props("flat dense no-caps size=sm")
        .classes("text-indigo-600")
        .mark(marker)
    ):
        tip = t("review.source_tooltip", run_id=run_id, fragment_id=fragment_id)
        if raw_text:
            tip += f" · “{raw_text}”"
        ui.tooltip(tip)


def _status_icon(status: FactStatus, note: str | None, marker: str) -> None:
    """A green check or a red cross, the review note in its tooltip."""
    if status is FactStatus.PROPOSED:
        return
    validated = status is FactStatus.VALIDATED
    with (
        ui.icon("check_circle" if validated else "cancel", size="xs")
        .classes("text-emerald-600" if validated else "text-red-600")
        .mark(marker)
    ):
        tip = t(f"status.{status.value}")
        if note:
            tip += " · " + t("common.note", note=note)
        ui.tooltip(tip).mark("review-note" if note else "review-status")


def _row_actions(
    pending: bool,
    marker: str,
    validate: Callable[[], Awaitable[None]],
    reject: Callable[[], Awaitable[None]],
    undo: Callable[[], Awaitable[None]],
    kind: str,
) -> None:
    """Validate / Reject while to review, else Undo; shown on hover and on the selected
    row."""
    with ui.row().classes("fw-row-actions items-center gap-0.5 shrink-0"):
        if pending:
            with (
                ui.button(icon="check", on_click=validate)
                .props("flat dense round size=sm color=positive")
                .mark(f"validate-{kind} {marker}")
            ):
                ui.tooltip(t("common.validate"))
            with (
                ui.button(icon="close", on_click=reject)
                .props("flat dense round size=sm color=negative")
                .mark(f"reject-{kind} {marker}")
            ):
                ui.tooltip(t("common.reject"))
        else:
            with (
                ui.button(icon="undo", on_click=undo)
                .props("flat dense round size=sm")
                .classes("text-slate-600")
                .mark(f"undo-{kind} {marker}")
            ):
                ui.tooltip(t("common.undo"))


def _value_row(
    actions: CardActions,
    attribute: str | None,
    value: AttributeValue,
    conflict: bool,
    selectable: bool,
) -> None:
    """One attribute value: attribute (first row of the attribute only), value, its
    sources, status and actions. Its actions apply to every fact giving the value."""
    facts = value.facts
    pending = tuple(f.id for f in facts if f.status is FactStatus.PROPOSED)
    reviewed = tuple(f.id for f in facts if f.status is not FactStatus.PROPOSED)
    first = facts[0].id
    marker = f"fact-{first}"
    row = ui.row().classes(
        "fw-row w-full items-center gap-3 px-2 py-1 rounded-lg hover:bg-slate-50 no-wrap "
        "transition-colors cursor-pointer"
    )
    row.mark(f"row value {marker}")
    with row:
        with ui.element("div").classes("w-44 shrink-0"):
            if attribute is not None:
                name_label(attribute, "text-xs font-medium text-slate-500").mark("attribute-name")
        ui.label(format_value(value.value, value.unit)).classes(
            "text-sm font-medium text-slate-900 min-w-24"
        ).mark("value-text")
        with ui.row().classes("items-center gap-1 grow min-w-0 flex-wrap"):
            for fact in facts:
                _source_button(
                    actions, fact.fragment_id, fact.raw_text, f"source fact-{fact.id}", fact.run_id
                )
        counted = [f for f in facts if f.status is not FactStatus.REJECTED]
        if conflict and counted:
            ui.button(
                t("facts.choose_value"),
                icon="check_circle",
                on_click=partial(actions.resolve, counted[0].id),
            ).props("unelevated dense no-caps size=sm color=primary").mark(
                f"choose-value fact-{counted[0].id}"
            )
        for fact in facts:
            if fact.status is not FactStatus.PROPOSED:
                _status_icon(fact.status, fact.review_note, f"row-status fact-{fact.id}")
                break
        validate = partial(actions.review_facts, pending, ReviewDecision.VALIDATE, False)
        _row_actions(
            bool(pending),
            marker,
            validate,
            partial(actions.review_facts, pending, ReviewDecision.REJECT, True),
            partial(actions.review_facts, reviewed, ReviewDecision.UNDO, False),
            "fact",
        )
    if selectable:
        actions.register(
            marker,
            row,
            Item(
                bool(pending),
                validate,
                partial(actions.review_facts, pending, ReviewDecision.REJECT, False),
            ),
        )


def _attribute_rows(actions: CardActions, group: AttributeFacts, selectable: bool) -> None:
    conflict = group.agreement is Agreement.CONFLICT
    with ui.column().classes("w-full gap-0").mark("attribute") as box:
        if conflict:
            box.classes("border-l-4 border-amber-400 pl-2 bg-amber-50/40 rounded-r-lg py-1")
            box.mark("attribute conflict")
            ui.label(t("review.different_values")).classes(
                "text-xs font-semibold text-amber-700 px-2"
            )
        for index, value in enumerate(group.values):
            _value_row(
                actions, group.attribute if index == 0 else None, value, conflict, selectable
            )


def _relation_row(actions: CardActions, relation: Relation, selectable: bool) -> None:
    marker = f"relation-{relation.id}"
    pending = relation.status is FactStatus.PROPOSED
    row = ui.row().classes(
        "fw-row w-full items-center gap-3 px-2 py-1 rounded-lg hover:bg-slate-50 no-wrap "
        "transition-colors cursor-pointer"
    )
    row.mark(f"row relation {marker}")
    with row:
        ui.icon("arrow_forward", size="xs").classes("text-slate-400 shrink-0")
        with (
            ui.label(f"{display_name(relation.type)} → {relation.target_label}")
            .classes("text-sm font-medium text-slate-700 min-w-0")
            .mark("relation-text")
        ):
            ui.tooltip(relation.type)
        with ui.row().classes("items-center gap-1 grow"):
            _source_button(
                actions,
                relation.fragment_id,
                None,
                f"relation-source {marker}",
                relation.run_id,
            )
        _status_icon(relation.status, relation.review_note, f"row-status {marker}")
        validate = partial(actions.review_relation, relation.id, ReviewDecision.VALIDATE, False)
        _row_actions(
            pending,
            marker,
            validate,
            partial(actions.review_relation, relation.id, ReviewDecision.REJECT, True),
            partial(actions.review_relation, relation.id, ReviewDecision.UNDO, False),
            "relation",
        )
    if selectable:
        actions.register(
            marker,
            row,
            Item(
                pending,
                validate,
                partial(actions.review_relation, relation.id, ReviewDecision.REJECT, False),
            ),
        )


def _details(actions: CardActions, item: EntityAttributes, selectable: bool) -> None:
    """The compact table: one row per attribute value, then the links."""
    for group in item.attributes:
        _attribute_rows(actions, group, selectable)
    if item.relations:
        ui.label(t("review.links")).classes(
            "text-xs font-semibold uppercase tracking-wide text-slate-400 px-2 pt-2"
        )
        for relation in item.relations:
            _relation_row(actions, relation, selectable)


def _entity_pending(item: EntityAttributes) -> bool:
    return any(
        fact.status is FactStatus.PROPOSED
        for group in item.attributes
        for value in group.values
        for fact in value.facts
    ) or any(relation.status is FactStatus.PROPOSED for relation in item.relations)


def _alerts_badge(project: ProjectName, entity_id: int, alerts: int) -> None:
    if alerts:
        with ui.link(target=f"/projects/{project}/alerts").classes("no-underline"):
            ui.badge(tn("counts.alerts", alerts), color="warning").props("outline").mark(
                f"alert-badge entity-{entity_id}"
            )


def entity_card(
    project: ProjectName, item: EntityAttributes, actions: CardActions, alerts: int
) -> None:
    """`alerts`: open alerts citing the entity, shown as a badge."""
    entity = item.entity
    with card("w-full p-0 overflow-hidden").mark(f"entity-card entity-{entity.id}"):
        with ui.row().classes(
            "w-full items-center gap-2.5 px-4 py-3 bg-slate-50/80 border-b border-slate-100 "
            "flex-wrap"
        ):
            ui.label(entity.label).classes("text-base font-semibold text-slate-900").mark(
                "entity-label"
            )
            with (
                ui.badge(display_name(entity.type))
                .props("color=primary outline")
                .mark("entity-type")
            ):
                ui.tooltip(entity.type)
            if entity.status is not FactStatus.PROPOSED:
                status_badge(entity.status, f"entity-status entity-{entity.id}")
            _alerts_badge(project, entity.id, alerts)
            ui.space()
            if entity.status is not FactStatus.REJECTED:
                ui.button(
                    t("facts.validate_all"),
                    icon="done_all",
                    on_click=partial(actions.review_entity, entity.id, EntityDecision.VALIDATE),
                ).props("flat dense no-caps size=sm color=positive").mark(
                    f"validate-entity entity-{entity.id}"
                )
                ui.button(
                    t("facts.reject_entity"),
                    icon="block",
                    on_click=partial(actions.review_entity, entity.id, EntityDecision.REJECT),
                ).props("flat dense no-caps size=sm color=negative").mark(
                    f"reject-entity entity-{entity.id}"
                )
        with ui.column().classes("w-full px-2 py-2 gap-0.5"):
            _details(actions, item, selectable=True)


def finding_card(
    project: ProjectName, item: EntityAttributes, actions: CardActions, alerts: int
) -> None:
    """An issue as a finding: summary, severity, kind, its other texts, evidence and what
    it concerns; confirmed or rejected as a whole."""
    entity = item.entity
    groups = {group.attribute: group for group in item.attributes}
    severity = _first_text(groups.get("severity"))
    kind = _first_text(groups.get("kind"))
    pending = _entity_pending(item)
    key = f"finding-{entity.id}"
    with (
        card("w-full p-0 overflow-hidden border-l-4")
        .classes(
            {
                "error": "border-l-red-500",
                "warning": "border-l-amber-500",
                "info": "border-l-sky-500",
            }.get(severity or "", "border-l-slate-300")
        )
        .mark(f"entity-card finding row entity-{entity.id}") as box
    ):
        box.classes("fw-row")
        with ui.column().classes("w-full px-5 pt-4 pb-2 gap-2"):
            with ui.row().classes("w-full items-start gap-3 no-wrap"):
                with ui.column().classes("grow min-w-0 gap-1"):
                    ui.label(_first_text(groups.get("summary")) or entity.label).classes(
                        "text-base font-semibold text-slate-900"
                    ).mark("finding-summary")
                    ui.label(entity.label).classes("text-xs text-slate-500").mark("entity-label")
                _alerts_badge(project, entity.id, alerts)
            with ui.row().classes("items-center gap-2"):
                if severity is not None:
                    ui.badge(
                        t(f"severity.{severity}") if severity in _SEVERITY_COLORS else severity,
                        color=_SEVERITY_COLORS.get(severity, "grey"),
                    ).mark(f"finding-severity severity-{severity}")
                if kind is not None:
                    name_label(kind, "text-sm text-slate-600").mark("finding-kind")
            for name, group in groups.items():
                if name in _FINDING_PARTS:
                    continue
                with ui.column().classes("w-full gap-0.5 pt-1").mark("finding-attribute"):
                    name_label(name, "text-xs font-semibold uppercase tracking-wide text-slate-400")
                    ui.label(_first_text(group) or "").classes(
                        "text-sm text-slate-800 whitespace-pre-wrap"
                    ).mark("finding-text")
            evidence = groups.get("evidence")
            if evidence is not None:
                ui.label(t("review.evidence")).classes(
                    "text-xs font-semibold uppercase tracking-wide text-slate-400 pt-1"
                )
                for value in evidence.values:
                    for fact in value.facts:
                        with ui.row().classes("w-full items-center gap-2 no-wrap").mark("evidence"):
                            ui.label(format_value(value.value, value.unit)).classes(
                                "text-sm text-slate-700 grow min-w-0"
                            ).mark("evidence-text")
                            _source_button(
                                actions,
                                fact.fragment_id,
                                fact.raw_text,
                                f"source fact-{fact.id}",
                                fact.run_id,
                            )
            if item.relations:
                ui.label(t("review.concerns")).classes(
                    "text-xs font-semibold uppercase tracking-wide text-slate-400 pt-1"
                )
                with ui.row().classes("items-center gap-1.5 flex-wrap"):
                    for relation in item.relations:
                        with (
                            ui.badge(relation.target_label, color="grey-3")
                            .classes("text-slate-800 px-2 py-1")
                            .mark(f"concern relation-{relation.id}")
                        ):
                            ui.tooltip(display_name(relation.type))
        with ui.row().classes(
            "w-full items-center gap-2 px-5 py-3 border-t border-slate-100 bg-slate-50/60"
        ):
            if pending and entity.status is not FactStatus.REJECTED:
                ui.button(
                    t("review.confirm_finding"),
                    icon="check",
                    on_click=partial(actions.confirm_finding, item),
                ).props("unelevated no-caps color=positive").mark(
                    f"validate-entity entity-{entity.id}"
                )
                ui.button(
                    t("review.reject_finding"),
                    icon="block",
                    on_click=partial(actions.review_entity, entity.id, EntityDecision.REJECT),
                ).props("outline no-caps color=negative").mark(f"reject-entity entity-{entity.id}")
            else:
                status_badge(entity.status, f"entity-status entity-{entity.id}")
                ui.button(
                    t("common.undo"), icon="undo", on_click=partial(actions.undo_entity, item)
                ).props("flat no-caps").classes("text-slate-600").mark(
                    f"undo-entity entity-{entity.id}"
                )
        with (
            ui.expansion(t("review.show_details"))
            .classes("w-full text-sm")
            .props("dense header-class=text-slate-500")
            .mark(f"finding-details entity-{entity.id}"),
            ui.column().classes("w-full px-2 pb-2 gap-0.5"),
        ):
            _details(actions, item, selectable=False)
    actions.register(
        key,
        box,
        Item(
            pending and entity.status is not FactStatus.REJECTED,
            partial(actions.confirm_finding, item),
            partial(actions.review_entity, entity.id, EntityDecision.REJECT),
        ),
    )
