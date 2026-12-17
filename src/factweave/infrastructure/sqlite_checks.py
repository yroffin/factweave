"""The check implementations of core (spec: docs/specs/checks.md).

Each check id of a profile maps to one function here, for the profiles that function
declares serving (IMPLEMENTATIONS); a generic function serves every profile. The facts
and relations that are not rejected (nor their entity) are read from the project
database in one pass; each check compares them in Python and returns its findings.
Checks never write.
"""

import json
import logging
import re
import unicodedata
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path

from factweave.application.checks import unimplemented_checks
from factweave.domain.checks import AlertFinding, Severity
from factweave.domain.facts import FactStatus
from factweave.domain.profiles import AttributeKind, CheckSpec, Profile, ProfileRepository
from factweave.domain.projects import ProjectName
from factweave.domain.validation import RawValue
from factweave.infrastructure.sqlite_documents import connect, database_path

_log = logging.getLogger(__name__)


@dataclass(frozen=True)
class _Fact:
    id: int
    entity_id: int
    entity_type: str
    entity_label: str
    attribute: str
    value: RawValue
    unit: str | None
    raw_text: str | None
    fragment_id: int
    document_id: int
    document_name: str
    pages: tuple[int, ...]
    path: str | None = None
    """File of a code archive holding the fragment; None for a docling fragment."""
    lines: tuple[int, int] | None = None

    @property
    def source(self) -> str:
        """Where it is written: `rc.pdf p. 3`, `app.zip app/api.py:12-30` in a code
        archive, or `rc.docx #12` without pages."""
        if self.path is not None and self.lines is not None:
            return f"{self.document_name} {self.path}:{self.lines[0]}-{self.lines[1]}"
        if self.pages:
            return f"{self.document_name} p. {', '.join(str(p) for p in self.pages)}"
        return f"{self.document_name} #{self.fragment_id}"


@dataclass(frozen=True)
class _Relation:
    type: str
    source_id: int
    target_id: int


@dataclass
class _Data:
    """What the checks compare: facts and relations not rejected, of entities not
    rejected, in id order."""

    profile: Profile
    facts: list[_Fact]
    relations: list[_Relation]
    imported_documents: int
    _by_entity: dict[int, list[_Fact]] = field(default_factory=dict)

    def __post_init__(self) -> None:
        for fact in self.facts:
            self._by_entity.setdefault(fact.entity_id, []).append(fact)

    def entities(self, entity_type: str) -> list[int]:
        """Ids of the entities of that type having a counted fact, in id order."""
        return sorted({f.entity_id for f in self.facts if f.entity_type == entity_type})

    def facts_of(self, entity_id: int, attribute: str | None = None) -> list[_Fact]:
        facts = self._by_entity.get(entity_id, [])
        return [f for f in facts if attribute is None or f.attribute == attribute]

    def label(self, entity_id: int) -> str:
        facts = self._by_entity.get(entity_id)
        return facts[0].entity_label if facts else f"entity {entity_id}"

    def related(self, relation_type: str) -> list[_Relation]:
        return [r for r in self.relations if r.type == relation_type]

    def kind(self, entity_type: str, attribute: str) -> AttributeKind | None:
        spec = self.profile.entity_type(entity_type)
        attribute_spec = None if spec is None else spec.attribute(attribute)
        return None if attribute_spec is None else attribute_spec.kind

    def many(self, entity_type: str, attribute: str) -> bool:
        spec = self.profile.entity_type(entity_type)
        attribute_spec = None if spec is None else spec.attribute(attribute)
        return attribute_spec is not None and attribute_spec.many


def _load(path: Path, profile: Profile) -> _Data:
    rejected = FactStatus.REJECTED.value
    with connect(path) as connection:
        facts = [
            _Fact(
                id=row[0],
                entity_id=row[1],
                entity_type=row[2],
                entity_label=row[3],
                attribute=row[4],
                value=json.loads(row[5]),
                unit=row[6],
                raw_text=row[7],
                fragment_id=row[8],
                document_id=row[9],
                document_name=row[10],
                pages=tuple(json.loads(row[11])),
                path=row[12],
                lines=None if row[13] is None else (row[13], row[14]),
            )
            for row in connection.execute(
                """
                SELECT f.id, f.entity_id, e.type, e.label, f.attribute, f.value, f.unit,
                       f.raw_text, f.fragment_id, d.id, d.file_name, g.pages, g.path,
                       g.line_start, g.line_end
                FROM fact f JOIN entity e ON e.id = f.entity_id
                     JOIN fragment g ON g.id = f.fragment_id
                     JOIN document d ON d.id = g.document_id
                WHERE f.status != :rejected AND e.status != :rejected
                ORDER BY f.id
                """,
                {"rejected": rejected},
            ).fetchall()
        ]
        relations = [
            _Relation(row[0], row[1], row[2])
            for row in connection.execute(
                """
                SELECT r.type, r.source_id, r.target_id
                FROM relation r JOIN entity s ON s.id = r.source_id
                     JOIN entity t ON t.id = r.target_id
                WHERE r.status != :rejected AND s.status != :rejected
                      AND t.status != :rejected
                ORDER BY r.id
                """,
                {"rejected": rejected},
            ).fetchall()
        ]
        imported = connection.execute(
            "SELECT COUNT(*) FROM document WHERE status = 'imported'"
        ).fetchone()[0]
    return _Data(profile, facts, relations, int(imported))


# Helpers shared by the checks.


def _finding(
    check: CheckSpec,
    message: str,
    facts: Iterable[_Fact],
    severity: Severity | None = None,
    entity_ids: Iterable[int] = (),
) -> AlertFinding:
    cited = list(facts)
    return AlertFinding(
        check_id=check.id,
        severity=severity or Severity(check.severity),
        message=message,
        fact_ids=frozenset(f.id for f in cited),
        entity_ids=frozenset(f.entity_id for f in cited) | frozenset(entity_ids),
    )


def _sources(facts: Iterable[_Fact]) -> str:
    """The distinct sources of facts, in order: `rc.pdf p. 1, cctp.pdf p. 2`."""
    return ", ".join(dict.fromkeys(f.source for f in facts))


def _number(value: RawValue) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value)


def _show_number(number: float) -> str:
    return str(int(number)) if number.is_integer() else f"{number:g}"


def _show(value: RawValue, unit: str | None = None) -> str:
    if isinstance(value, bool):
        text = "true" if value else "false"
    elif (number := _number(value)) is not None:
        text = _show_number(number)
    elif isinstance(value, list):
        text = ", ".join(str(item) for item in value)
    else:
        text = str(value)
    return f"{text} {unit}" if unit else text


def _single_number(facts: Sequence[_Fact]) -> tuple[bool, float | None]:
    """(usable, number) of an attribute: (True, None) without fact, (True, n) when its
    facts give one number, (False, None) when they disagree (conflicting_values says
    so) or are not numbers."""
    numbers = {_number(f.value) for f in facts}
    if not numbers:
        return True, None
    if len(numbers) != 1 or None in numbers:
        return False, None
    return True, numbers.pop()


def _folded(text: str) -> str:
    """Lower case without accents, surrounding spaces removed."""
    decomposed = unicodedata.normalize("NFKD", text.strip().casefold())
    return "".join(c for c in decomposed if not unicodedata.combining(c))


_TOLERANCE = 0.01

# weights_sum_to_100


def _weights_sum_to_100(data: _Data, check: CheckSpec) -> list[AlertFinding]:
    criteria = data.entities("criterion")
    children = {r.source_id for r in data.related("SUB_CRITERION_OF")}
    owners: dict[int, int] = {}
    for relation in data.related("HAS_CRITERION"):
        owners.setdefault(relation.target_id, relation.source_id)
    groups: dict[int | None, list[int]] = {}
    for criterion in criteria:
        if criterion not in children:
            groups.setdefault(owners.get(criterion), []).append(criterion)
    findings = []
    for owner, members in groups.items():
        weighted: list[tuple[int, float, list[_Fact]]] = []
        usable = True
        for criterion in members:
            facts = data.facts_of(criterion, "weight")
            ok, weight = _single_number(facts)
            usable = usable and ok
            if weight is not None:
                weighted.append((criterion, weight, facts))
        if not usable or not weighted:
            continue
        total = sum(weight for _, weight, _ in weighted)
        if abs(total - 100) > _TOLERANCE:
            owner_name = "the consultation" if owner is None else data.label(owner)
            parts = ", ".join(
                f"{data.label(c)} {_show_number(w)} % ({_sources(facts)})"
                for c, w, facts in weighted
            )
            findings.append(
                _finding(
                    check,
                    f"Criteria of {owner_name}: weights sum to {_show_number(total)} %, "
                    f"not 100 %: {parts}",
                    [f for _, _, facts in weighted for f in facts],
                    entity_ids=() if owner is None else (owner,),
                )
            )
    return findings


# subcriteria_match_parent


def _subcriteria_match_parent(data: _Data, check: CheckSpec) -> list[AlertFinding]:
    counted = set(data.entities("criterion"))
    parents: dict[int, list[int]] = {}
    for relation in data.related("SUB_CRITERION_OF"):
        if relation.source_id in counted and relation.target_id in counted:
            kids = parents.setdefault(relation.target_id, [])
            if relation.source_id not in kids:
                kids.append(relation.source_id)
    findings = []
    for parent, kids in sorted(parents.items()):
        values: dict[tuple[int, str], tuple[float, list[_Fact]]] = {}
        usable = True
        for entity in (parent, *kids):
            for attribute in ("weight", "points"):
                facts = data.facts_of(entity, attribute)
                ok, number = _single_number(facts)
                usable = usable and ok
                if number is not None:
                    values[(entity, attribute)] = (number, facts)
        if not usable:
            continue

        def kid_sum(
            attribute: str,
            values: dict[tuple[int, str], tuple[float, list[_Fact]]] = values,
            kids: list[int] = kids,
        ) -> tuple[float, list[_Fact]] | None:
            given = [values[(k, attribute)] for k in kids if (k, attribute) in values]
            if not given:
                return None
            return sum(n for n, _ in given), [f for _, facts in given for f in facts]

        label = data.label(parent)
        weight, points = values.get((parent, "weight")), values.get((parent, "points"))
        kid_weights, kid_points = kid_sum("weight"), kid_sum("points")
        for parent_value, kid_value, unit in (
            (weight, kid_weights, " %"),
            (points, kid_points, " points"),
        ):
            if (
                parent_value is not None
                and kid_value is not None
                and abs(parent_value[0] - kid_value[0]) > _TOLERANCE
            ):
                findings.append(
                    _finding(
                        check,
                        f"Criterion {label}: sub-criteria sum to "
                        f"{_show_number(kid_value[0])}{unit} "
                        f"({_sources(kid_value[1])}), parent is "
                        f"{_show_number(parent_value[0])}{unit} "
                        f"({_sources(parent_value[1])})",
                        [*parent_value[1], *kid_value[1]],
                    )
                )
        # Parent in one unit, sub-criteria only in the other: the sums cannot be
        # compared, an info alert gives both.
        for parent_value, parent_unit, other, same, kid_unit in (
            (weight if points is None else None, "%", kid_points, kid_weights, "points"),
            (points if weight is None else None, "points", kid_weights, kid_points, "%"),
        ):
            if parent_value is not None and other is not None and same is None:
                findings.append(
                    _finding(
                        check,
                        f"Criterion {label}: units differ, parent in {parent_unit} "
                        f"({_show_number(parent_value[0])}, {_sources(parent_value[1])}), "
                        f"sub-criteria in {kid_unit} summing to {_show_number(other[0])} "
                        f"({_sources(other[1])})",
                        [*parent_value[1], *other[1]],
                        severity=Severity.INFO,
                    )
                )
    return findings


# conflicting_values


def _comparable(value: RawValue, unit: str | None, kind: AttributeKind | None) -> object:
    """Two facts agree when these are equal: strings and texts ignore case, accents and
    surrounding spaces; numbers compare by value (12 and 12.0); booleans are not numbers."""
    if isinstance(value, bool):
        return ("bool", value, unit)
    if (number := _number(value)) is not None:
        return ("number", number, unit)
    if isinstance(value, list):
        return ("list", tuple(value), unit)
    if isinstance(value, str) and kind in (AttributeKind.STRING, AttributeKind.TEXT):
        return ("text", _folded(value), unit)
    return ("other", value, unit)


def _conflicting_values(data: _Data, check: CheckSpec) -> list[AlertFinding]:
    by_attribute: dict[tuple[int, str], list[_Fact]] = {}
    for fact in data.facts:
        by_attribute.setdefault((fact.entity_id, fact.attribute), []).append(fact)
    findings = []
    for (entity, attribute), facts in by_attribute.items():
        entity_type = facts[0].entity_type
        if data.many(entity_type, attribute):
            continue
        kind = data.kind(entity_type, attribute)
        values: dict[object, list[_Fact]] = {}
        for fact in facts:
            values.setdefault(_comparable(fact.value, fact.unit, kind), []).append(fact)
        if len(values) > 1:
            parts = " vs ".join(
                f"{_show(group[0].value, group[0].unit)} ({_sources(group)})"
                for group in values.values()
            )
            findings.append(
                _finding(
                    check,
                    f"{data.label(entity)} ({entity_type}), {attribute}: {parts}",
                    facts,
                )
            )
    return findings


# mission_scope_consistent

_SCOPE_WORDS = {
    "included": ("included", "excluded"),
    "already_done": ("already done", "not done yet"),
    "remunerated": ("remunerated", "not remunerated"),
    "optional": ("optional", "not optional"),
}
_SCOPE_CLASHES = (
    # (attribute, value, attribute, value): stated together, they contradict.
    ("already_done", True, "remunerated", True),
    ("included", False, "optional", True),
)


def _mission_scope_consistent(data: _Data, check: CheckSpec) -> list[AlertFinding]:
    codes: dict[str, list[int]] = {}
    for entity in data.entities("mission_element"):
        for fact in data.facts_of(entity, "code"):
            members = codes.setdefault(str(fact.value), [])
            if entity not in members:
                members.append(entity)
    findings = []
    for code, members in codes.items():

        def stated(attribute: str, value: bool, members: list[int] = members) -> list[_Fact]:
            return [f for e in members for f in data.facts_of(e, attribute) if f.value is value]

        for attribute, (yes, no) in _SCOPE_WORDS.items():
            true, false = stated(attribute, True), stated(attribute, False)
            if true and false and len({f.entity_id for f in (*true, *false)}) > 1:
                findings.append(
                    _finding(
                        check,
                        f"Mission {code}: {yes} ({_sources(true)}) but {no} ({_sources(false)})",
                        [*true, *false],
                    )
                )
        for first, first_value, second, second_value in _SCOPE_CLASHES:
            one, other = stated(first, first_value), stated(second, second_value)
            if one and other:
                first_word = _SCOPE_WORDS[first][0 if first_value else 1]
                second_word = _SCOPE_WORDS[second][0 if second_value else 1]
                findings.append(
                    _finding(
                        check,
                        f"Mission {code}: {first_word} ({_sources(one)}) but {second_word} "
                        f"({_sources(other)})",
                        [*one, *other],
                    )
                )
    return findings


# single_source


def _milestone_facts(data: _Data, kind: str) -> list[_Fact]:
    """The dates (at, date) of the milestones of that kind; their kind facts when they
    have no date."""
    found = []
    for entity in data.entities("milestone"):
        kinds = data.facts_of(entity, "kind")
        if any(f.value == kind for f in kinds):
            dates = data.facts_of(entity, "at") + data.facts_of(entity, "date")
            found += dates or [f for f in kinds if f.value == kind]
    return sorted(found, key=lambda f: f.id)


def _single_source(data: _Data, check: CheckSpec) -> list[AlertFinding]:
    if data.imported_documents < 2:
        return []
    consultations = data.entities("consultation")
    key_facts = {
        "reference": [f for c in consultations for f in data.facts_of(c, "reference")],
        "submission deadline": _milestone_facts(data, "submission_deadline"),
        "procedure": [f for c in consultations for f in data.facts_of(c, "procedure")],
    }
    findings = []
    for name, facts in key_facts.items():
        documents = {f.document_id for f in facts}
        if len(documents) == 1:
            findings.append(
                _finding(
                    check,
                    f"Consultation {name} cited from {facts[0].document_name} only, out of "
                    f"{data.imported_documents} imported documents",
                    facts,
                )
            )
    return findings


# cited_document_missing_from_dce


def _cited_document_missing_from_dce(data: _Data, check: CheckSpec) -> list[AlertFinding]:
    listed = {r.target_id for r in data.related("INCLUDES")}
    referring: dict[int, list[int]] = {}
    for relation in data.related("REFERS_TO"):
        sources = referring.setdefault(relation.target_id, [])
        if relation.source_id not in sources:
            sources.append(relation.source_id)
    findings = []
    for document, sources in referring.items():
        facts = data.facts_of(document)
        if document in listed or not facts:
            continue
        names = ", ".join(data.label(s) for s in sources)
        findings.append(
            _finding(
                check,
                f"Document {data.label(document)} ({_sources(facts)}) is referred to by "
                f"{names} but not listed in the DCE",
                facts,
                entity_ids=sources,
            )
        )
    return findings


# deadline_order


def _moment(fact: _Fact) -> datetime | date | None:
    if not isinstance(fact.value, str):
        return None
    try:
        if fact.attribute == "at":
            return datetime.fromisoformat(fact.value)
        return date.fromisoformat(fact.value)
    except ValueError:
        return None


def _not_before(first: datetime | date, second: datetime | date) -> bool:
    """True when `first` is surely not before `second`; a date against a time of the same
    day is unknown (False)."""
    if isinstance(first, datetime) and isinstance(second, datetime):
        try:
            return first >= second
        except TypeError:  # one without offset
            return False
    first_day = first.date() if isinstance(first, datetime) else first
    second_day = second.date() if isinstance(second, datetime) else second
    if isinstance(first, datetime) or isinstance(second, datetime):
        return first_day > second_day
    return first_day >= second_day


def _deadline_order(data: _Data, check: CheckSpec) -> list[AlertFinding]:
    def dated(kind: str) -> list[tuple[_Fact, datetime | date]]:
        return [
            (f, moment)
            for f in _milestone_facts(data, kind)
            if f.attribute in ("at", "date") and (moment := _moment(f)) is not None
        ]

    findings = []
    for question, asked in dated("questions_deadline"):
        for submission, due in dated("submission_deadline"):
            if _not_before(asked, due):
                findings.append(
                    _finding(
                        check,
                        f"Questions deadline {question.value} ({question.source}) is not "
                        f"before the submission deadline {submission.value} "
                        f"({submission.source})",
                        [question, submission],
                    )
                )
    return findings


# tax_basis_mismatch

_PRICE_WORDS = re.compile(r"\b(prix|price)\b")
_TAX_BASES = ("HT", "TTC")
_TAX_WORDS = re.compile(r"\b(ht|ttc)\b")


def _tax_basis_mismatch(data: _Data, check: CheckSpec) -> list[AlertFinding]:
    amounts = [
        f
        for entity_type in ("consultation", "lot")
        for e in data.entities(entity_type)
        for f in data.facts_of(e, "estimated_amount")
        if f.unit in _TAX_BASES
    ]
    findings = []
    for criterion in data.entities("criterion"):
        texts = data.facts_of(criterion, "label") + data.facts_of(criterion, "scoring_formula")
        wording = " ".join(
            _folded(str(text)) for f in texts for text in (f.value, f.raw_text or "")
        )
        if not _PRICE_WORDS.search(f"{_folded(data.label(criterion))} {wording}"):
            continue
        for fact in texts:
            said = {
                basis.upper()
                for basis in _TAX_WORDS.findall(
                    f"{_folded(str(fact.value))} {_folded(fact.raw_text or '')}"
                )
            }
            for amount in amounts:
                if said and amount.unit not in said:
                    findings.append(
                        _finding(
                            check,
                            f"Estimated amount {_show(amount.value, amount.unit)} "
                            f"({amount.source}) but price criterion {data.label(criterion)} "
                            f"in {', '.join(sorted(said))} ({fact.source})",
                            [amount, fact],
                        )
                    )
    return findings


# reference_varies


def _reference_varies(data: _Data, check: CheckSpec) -> list[AlertFinding]:
    facts = [f for c in data.entities("consultation") for f in data.facts_of(c, "reference")]
    values: dict[str, list[_Fact]] = {}
    for fact in facts:
        values.setdefault(str(fact.value), []).append(fact)
    if len(values) < 2:
        return []
    parts = ", ".join(f"{value} ({_sources(group)})" for value, group in values.items())
    return [_finding(check, f"Consultation reference varies: {parts}", facts)]


# endpoint_without_handler, duplicate_route (code_python)


def _endpoint_name(data: _Data, endpoint: int) -> tuple[str, list[_Fact]]:
    """`POST /users`, from the method and route facts of an endpoint."""
    method = data.facts_of(endpoint, "method")
    route = data.facts_of(endpoint, "route")
    name = " ".join(str(facts[0].value) for facts in (method, route) if facts)
    return name or data.label(endpoint), method + route


def _endpoint_without_handler(data: _Data, check: CheckSpec) -> list[AlertFinding]:
    handled = {r.source_id for r in data.related("HANDLED_BY")}
    findings = []
    for endpoint in data.entities("endpoint"):
        if endpoint in handled:
            continue
        name, facts = _endpoint_name(data, endpoint)
        facts = facts or data.facts_of(endpoint)
        findings.append(
            _finding(check, f"Endpoint {name} has no handler ({_sources(facts)})", facts)
        )
    return findings


def _duplicate_route(data: _Data, check: CheckSpec) -> list[AlertFinding]:
    routes: dict[tuple[str, str], list[int]] = {}
    for endpoint in data.entities("endpoint"):
        method_facts = data.facts_of(endpoint, "method")
        route_facts = data.facts_of(endpoint, "route")
        if method_facts and route_facts:
            key = (str(method_facts[0].value), str(route_facts[0].value))
            routes.setdefault(key, []).append(endpoint)
    findings = []
    for (method, route), endpoints in routes.items():
        if len(endpoints) < 2:
            continue
        facts = [f for e in endpoints for f in _endpoint_name(data, e)[1]]
        message = (
            f"Route {method} {route} is declared by {len(endpoints)} endpoints: {_sources(facts)}"
        )
        findings.append(_finding(check, message, facts))
    return findings


type CheckFunction = Callable[[_Data, CheckSpec], list[AlertFinding]]

TENDER: frozenset[str] = frozenset({"tender"})
CODE_PYTHON: frozenset[str] = frozenset({"code_python"})


@dataclass(frozen=True)
class CheckImplementation:
    """The code of one check id, for the profiles it serves."""

    check_id: str
    function: CheckFunction
    profiles: frozenset[str] | None
    """The profiles whose check of that id it runs; None for a generic check, run for
    every profile declaring the id."""


IMPLEMENTATIONS: tuple[CheckImplementation, ...] = (
    CheckImplementation("weights_sum_to_100", _weights_sum_to_100, TENDER),
    CheckImplementation("subcriteria_match_parent", _subcriteria_match_parent, TENDER),
    CheckImplementation(
        "cited_document_missing_from_dce", _cited_document_missing_from_dce, TENDER
    ),
    CheckImplementation("tax_basis_mismatch", _tax_basis_mismatch, TENDER),
    CheckImplementation("reference_varies", _reference_varies, TENDER),
    CheckImplementation("conflicting_values", _conflicting_values, None),
    CheckImplementation("mission_scope_consistent", _mission_scope_consistent, TENDER),
    CheckImplementation("single_source", _single_source, TENDER),
    CheckImplementation("deadline_order", _deadline_order, TENDER),
    CheckImplementation("endpoint_without_handler", _endpoint_without_handler, CODE_PYTHON),
    CheckImplementation("duplicate_route", _duplicate_route, CODE_PYTHON),
)


class CheckRegistry:
    """Implementations keyed by (profile, check id); a generic one is found for any
    profile that has no implementation of its own for the id."""

    def __init__(self, implementations: Iterable[CheckImplementation]) -> None:
        self._specific: dict[tuple[str, str], CheckFunction] = {}
        self._generic: dict[str, CheckFunction] = {}
        for implementation in implementations:
            check_id = implementation.check_id
            if implementation.profiles is None:
                if check_id in self._generic:
                    raise ValueError(f"generic check {check_id} implemented twice")
                self._generic[check_id] = implementation.function
            for profile in implementation.profiles or ():
                if (profile, check_id) in self._specific:
                    raise ValueError(f"check {profile}.{check_id} implemented twice")
                self._specific[profile, check_id] = implementation.function

    def find(self, profile: str, check_id: str) -> CheckFunction | None:
        return self._specific.get((profile, check_id)) or self._generic.get(check_id)

    def implemented(self, profile: str) -> frozenset[str]:
        own = {check_id for name, check_id in self._specific if name == profile}
        return frozenset(own | set(self._generic))


class SqliteCheckRunner:
    """Runs the checks of a registry (IMPLEMENTATIONS by default) on a project
    database."""

    def __init__(self, projects_root: Path, registry: CheckRegistry | None = None) -> None:
        self._root = projects_root
        self._registry = registry or CheckRegistry(IMPLEMENTATIONS)

    def implemented(self, profile: str) -> frozenset[str]:
        return self._registry.implemented(profile)

    def run(
        self, project: ProjectName, profile: Profile, checks: Sequence[CheckSpec]
    ) -> list[AlertFinding]:
        path = database_path(self._root, project)
        if not checks or not path.exists():
            return []
        data = _load(path, profile)
        findings = []
        for check in checks:
            function = self._registry.find(profile.name, check.id)
            if function is None:
                raise ValueError(f"check {profile.name}.{check.id} has no implementation")
            findings.extend(function(data, check))
        return findings


def warn_unimplemented_checks(profiles: ProfileRepository, runner: SqliteCheckRunner) -> None:
    """Log once, at startup, each check of a profile that core cannot run."""
    for name in unimplemented_checks(profiles, runner):
        _log.warning("Check %s has no implementation: checks_run skips it", name)
