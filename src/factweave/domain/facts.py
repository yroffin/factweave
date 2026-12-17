"""Entities, facts and relations proposed by an MCP client (spec: docs/specs/facts.md)."""

from collections.abc import Mapping, Sequence, Set
from dataclasses import dataclass, field, replace
from datetime import datetime
from enum import StrEnum
from typing import Protocol

from factweave.domain.profiles import AttributeKind, Profile
from factweave.domain.projects import ProjectName
from factweave.domain.validation import ProposedFact, RawValue, validate_fact, validate_relation


class FactStatus(StrEnum):
    """Status of an entity, a fact or a relation; only the UI changes it (ADR 0001)."""

    PROPOSED = "proposed"
    VALIDATED = "validated"
    REJECTED = "rejected"


@dataclass(frozen=True)
class EntityRef:
    """An entity named in a proposal: a client key declared in the same call (`key`), or
    an entity already stored in the project (`entity_id`). Exactly one is set."""

    key: str | None = None
    entity_id: int | None = None

    def __post_init__(self) -> None:
        if (self.key is None) == (self.entity_id is None):
            raise ValueError("an entity ref has either a key or an entity id")

    def __str__(self) -> str:
        return repr(self.key) if self.key is not None else f"entity id {self.entity_id}"


@dataclass(frozen=True)
class ProposedEntity:
    key: str
    """Client key, local to one call (e.g. `crit:C1`)."""
    type: str
    label: str


@dataclass(frozen=True)
class ProposedFactLine:
    """One attribute value of one entity, citing the fragment it comes from.

    Its entity type comes from `entity`; ProposedFact is what the profile validates.
    """

    entity: EntityRef
    attribute: str
    value: RawValue
    fragment_id: int
    unit: str | None = None
    raw_text: str | None = None
    """The wording found in the fragment."""

    def proposed_fact(self, entity_type: str) -> ProposedFact:
        return ProposedFact(entity_type, self.attribute, self.value, self.unit)


@dataclass(frozen=True)
class ProposedRelation:
    type: str
    source: EntityRef
    target: EntityRef
    fragment_id: int


@dataclass(frozen=True)
class Proposal:
    """What one `facts_propose` call asks to write; written all or nothing."""

    entities: tuple[ProposedEntity, ...] = ()
    facts: tuple[ProposedFactLine, ...] = ()
    relations: tuple[ProposedRelation, ...] = ()

    @property
    def line_count(self) -> int:
        return len(self.entities) + len(self.facts) + len(self.relations)

    def existing_entity_ids(self) -> set[int]:
        """Ids of the stored entities the proposal refers to."""
        refs = [fact.entity for fact in self.facts]
        refs += [ref for relation in self.relations for ref in (relation.source, relation.target)]
        return {ref.entity_id for ref in refs if ref.entity_id is not None}

    def fragment_ids(self) -> set[int]:
        return {fact.fragment_id for fact in self.facts} | {
            relation.fragment_id for relation in self.relations
        }


@dataclass(frozen=True)
class FactSource:
    """Where a stored, not rejected fact of an entity attribute comes from."""

    entity_id: int
    attribute: str
    fragment_id: int


@dataclass(frozen=True)
class ProposalError:
    """Why one line of a proposal is refused."""

    section: str
    """`entities`, `facts` or `relations`."""
    index: int
    """Position of the line in its section, from 0."""
    field: str
    message: str
    allowed: tuple[str, ...] = ()
    """The accepted values, when they form a closed list."""

    def __str__(self) -> str:
        allowed = f" (allowed: {', '.join(self.allowed)})" if self.allowed else ""
        return f"{self.section}[{self.index}].{self.field}: {self.message}{allowed}"


_SECTIONS = ("entities", "facts", "relations")
_RELATION_FIELDS = {"relation_type": "type", "source_type": "source", "target_type": "target"}


def _resolve(
    ref: EntityRef, declared: Mapping[str, str], existing: Mapping[int, str]
) -> tuple[str | None, str | None]:
    """The entity type of a ref, or why it cannot be resolved."""
    if ref.key is not None:
        if ref.key in declared:
            return declared[ref.key], None
        return None, f"unknown key {ref.key!r}: declare it in entities or give an entity id"
    assert ref.entity_id is not None
    if ref.entity_id in existing:
        return existing[ref.entity_id], None
    return None, f"entity {ref.entity_id} not found in the project"


@dataclass
class _Errors:
    """Collects the errors of a proposal, line by line."""

    found: list[ProposalError] = field(default_factory=list)

    def add(
        self, section: str, index: int, name: str, message: str, allowed: tuple[str, ...] = ()
    ) -> None:
        self.found.append(ProposalError(section, index, name, message, allowed))

    def sorted(self) -> list[ProposalError]:
        return sorted(self.found, key=lambda error: (_SECTIONS.index(error.section), error.index))


def _entity_name(ref: EntityRef) -> str:
    return repr(ref.key) if ref.key is not None else str(ref.entity_id)


def validate_proposal(
    profile: Profile,
    proposal: Proposal,
    existing_entities: Mapping[int, str],
    existing_fragments: Set[int],
    stored_sources: Set[FactSource] = frozenset(),
) -> list[ProposalError]:
    """Every error of a proposal; [] when it can be written.

    `existing_entities` gives the type of the stored entities it refers to,
    `existing_fragments` the fragment ids it cites that exist in the project,
    `stored_sources` the sources of the stored, not rejected facts of those entities.
    Errors come by section, then line; within a line: profile rules, entity refs,
    fragment, single-valued attribute already given from that fragment; then the
    required attributes missing on new entities.
    """
    errors = _Errors()
    declared: dict[str, str] = {}  # key -> entity type
    declaring_line: dict[str, int] = {}
    known_types = tuple(entity.name for entity in profile.entity_types)

    for index, entity in enumerate(proposal.entities):
        if profile.entity_type(entity.type) is None:
            errors.add(
                "entities", index, "type", f"unknown entity type {entity.type!r}", known_types
            )
        if not entity.label.strip():
            errors.add("entities", index, "label", "label must be a non-empty string")
        if not entity.key.strip():
            errors.add("entities", index, "key", "key must be a non-empty string")
        elif entity.key in declared:
            errors.add("entities", index, "key", f"key {entity.key!r} is declared twice")
        else:
            declared[entity.key] = entity.type
            declaring_line[entity.key] = index

    given: dict[EntityRef, set[str]] = {}  # entity -> attributes with a fact in the call
    sources: set[tuple[EntityRef, str, int]] = {
        (EntityRef(entity_id=source.entity_id), source.attribute, source.fragment_id)
        for source in stored_sources
    }
    for index, fact in enumerate(proposal.facts):
        entity_type, ref_error = _resolve(fact.entity, declared, existing_entities)
        entity_spec = None if entity_type is None else profile.entity_type(entity_type)
        if entity_type is not None and entity_spec is not None:
            for error in validate_fact(profile, fact.proposed_fact(entity_type)):
                errors.add("facts", index, error.field, error.message, error.allowed)
        if ref_error is not None:
            errors.add("facts", index, "entity", ref_error)
        if fact.fragment_id not in existing_fragments:
            errors.add(
                "facts",
                index,
                "fragment_id",
                f"fragment {fact.fragment_id} not found in the project",
            )
        spec = None if entity_spec is None else entity_spec.attribute(fact.attribute)
        if spec is not None:
            given.setdefault(fact.entity, set()).add(fact.attribute)
            source = (fact.entity, fact.attribute, fact.fragment_id)
            if not spec.many and source in sources:
                errors.add(
                    "facts",
                    index,
                    "attribute",
                    f"entity {_entity_name(fact.entity)} already has {fact.attribute!r} "
                    f"from fragment {fact.fragment_id}",
                )
            sources.add(source)

    for index, relation in enumerate(proposal.relations):
        source_type, source_error = _resolve(relation.source, declared, existing_entities)
        target_type, target_error = _resolve(relation.target, declared, existing_entities)
        unresolved = {
            name
            for name, entity_type in (("source_type", source_type), ("target_type", target_type))
            if entity_type is None or profile.entity_type(entity_type) is None
        }
        for error in validate_relation(
            profile, relation.type, source_type or "", target_type or ""
        ):
            if error.field not in unresolved:
                errors.add(
                    "relations", index, _RELATION_FIELDS[error.field], error.message, error.allowed
                )
        if source_error is not None:
            errors.add("relations", index, "source", source_error)
        if target_error is not None:
            errors.add("relations", index, "target", target_error)
        if relation.fragment_id not in existing_fragments:
            errors.add(
                "relations",
                index,
                "fragment_id",
                f"fragment {relation.fragment_id} not found in the project",
            )

    for key, index in declaring_line.items():
        entity_spec = profile.entity_type(declared[key])
        if entity_spec is None:
            continue
        present = given.get(EntityRef(key=key), set())
        for spec in entity_spec.attributes:
            if spec.required and spec.name not in present:
                errors.add(
                    "entities",
                    index,
                    "attributes",
                    f"required attribute {spec.name!r} has no fact in this call",
                )

    return errors.sorted()


_TRIMMED_KINDS = {AttributeKind.STRING, AttributeKind.TEXT, AttributeKind.URL, AttributeKind.EMAIL}


def normalise_proposal(
    profile: Profile, proposal: Proposal, existing_entities: Mapping[int, str]
) -> Proposal:
    """A valid proposal with its values as stored: strings of string, text, url and email
    attributes trimmed."""
    declared = {entity.key: entity.type for entity in proposal.entities}

    def normalised(fact: ProposedFactLine) -> ProposedFactLine:
        entity_type, _ = _resolve(fact.entity, declared, existing_entities)
        entity_spec = None if entity_type is None else profile.entity_type(entity_type)
        spec = None if entity_spec is None else entity_spec.attribute(fact.attribute)
        if spec is not None and spec.kind in _TRIMMED_KINDS and isinstance(fact.value, str):
            return replace(fact, value=fact.value.strip())
        return fact

    return replace(proposal, facts=tuple(normalised(fact) for fact in proposal.facts))


class ProposalRejectedError(Exception):
    """A proposal breaks the profile or the project: nothing was written."""

    def __init__(self, errors: Sequence[ProposalError]) -> None:
        lines = "\n".join(str(error) for error in errors)
        super().__init__(f"Nothing written; fix these lines and call again:\n{lines}")
        self.errors = tuple(errors)


class ProfileMismatchError(Exception):
    """The project is bound to another profile."""

    def __init__(self, project: ProjectName, profile: str) -> None:
        super().__init__(f"Project {project} uses profile {profile}")
        self.project = project
        self.profile = profile


class ProfileVersionError(Exception):
    """The project is bound to a newer version of the profile than core has."""

    def __init__(self, project: ProjectName, profile: str, bound: int, loaded: int) -> None:
        super().__init__(f"Project {project} uses profile {profile} v{bound}; core has v{loaded}")
        self.project = project
        self.profile = profile
        self.bound = bound
        self.loaded = loaded


class ProjectUnboundError(Exception):
    """The project is bound to no profile and the call names none."""

    def __init__(self, project: ProjectName) -> None:
        super().__init__(f"Project {project} has no profile: choose one in the UI or pass profile")
        self.project = project


class ProfileLockedError(Exception):
    """The project has entities: its profile cannot change any more."""

    def __init__(self, project: ProjectName, count: int) -> None:
        super().__init__(f"Project {project} has {count} entities: its profile cannot change")
        self.project = project
        self.count = count


@dataclass(frozen=True)
class ProfileBinding:
    """The profile a project is bound to by its first write."""

    name: str
    version: int


@dataclass(frozen=True)
class RunInfo:
    """Who wrote a proposal, and when."""

    created_at: datetime
    client_name: str | None = None
    client_version: str | None = None
    note: str | None = None


@dataclass(frozen=True)
class ProposalResult:
    run_id: int
    entity_ids: Mapping[str, int]
    """Client key of each new entity -> its id."""


@dataclass(frozen=True)
class Entity:
    id: int
    type: str
    label: str
    run_id: int
    status: FactStatus


@dataclass(frozen=True)
class Fact:
    id: int
    entity_id: int
    attribute: str
    value: RawValue
    unit: str | None
    raw_text: str | None
    fragment_id: int
    document_id: int
    """Document holding the cited fragment."""
    document_name: str
    """File name of that document."""
    run_id: int
    status: FactStatus
    created_at: datetime
    reviewed_at: datetime | None = None
    """When a person last changed its status; None until then."""
    review_note: str | None = None
    """Why, as the reviewer wrote it (a rejection note)."""


@dataclass(frozen=True)
class Relation:
    id: int
    type: str
    source_id: int
    target_id: int
    target_label: str
    fragment_id: int
    run_id: int
    status: FactStatus
    reviewed_at: datetime | None = None
    review_note: str | None = None


@dataclass(frozen=True)
class EntityFacts:
    """An entity with its facts and the relations it is the source of."""

    entity: Entity
    facts: tuple[Fact, ...]
    relations: tuple[Relation, ...]


class Agreement(StrEnum):
    """How the counted facts of one attribute of one entity agree."""

    SINGLE = "single"
    """One fact."""
    CONFIRMED = "confirmed"
    """Several facts, one value."""
    CONFLICT = "conflict"
    """Several values."""
    MANY = "many"
    """The attribute holds several values by design (`many: true`)."""


@dataclass(frozen=True)
class AttributeValue:
    """One distinct value of an attribute, with the facts giving it, in id order."""

    value: RawValue
    unit: str | None
    facts: tuple[Fact, ...]


@dataclass(frozen=True)
class AttributeFacts:
    """The facts of one attribute of one entity, grouped by value."""

    attribute: str
    agreement: Agreement | None
    """None when every fact of the attribute is rejected."""
    values: tuple[AttributeValue, ...]


def _value_key(value: RawValue, unit: str | None) -> tuple[object, ...]:
    """Two facts give the same value when their keys are equal (12 and 12.0 do; true and 1
    do not)."""
    if isinstance(value, bool):
        return ("bool", value, unit)
    if isinstance(value, int | float):
        return ("number", float(value), unit)
    if isinstance(value, list):
        return ("list", tuple(value), unit)
    return ("other", value, unit)


def group_facts(facts: Sequence[Fact], many: Set[str] = frozenset()) -> tuple[AttributeFacts, ...]:
    """The facts of one entity grouped by attribute, then by value (value and unit), each
    group in order of its first fact.

    Agreement counts the facts that are not rejected: `single` for one, `confirmed` for
    several with one value, `conflict` for several values, None for none. An attribute
    named in `many` is `many`.
    """
    by_attribute: dict[str, dict[tuple[object, ...], list[Fact]]] = {}
    for fact in sorted(facts, key=lambda fact: fact.id):
        values = by_attribute.setdefault(fact.attribute, {})
        values.setdefault(_value_key(fact.value, fact.unit), []).append(fact)
    grouped = []
    for attribute, values in by_attribute.items():
        counted = [
            [fact for fact in group if fact.status is not FactStatus.REJECTED]
            for group in values.values()
        ]
        agreement: Agreement | None
        if attribute in many:
            agreement = Agreement.MANY
        elif not any(counted):
            agreement = None
        elif sum(1 for group in counted if group) > 1:
            agreement = Agreement.CONFLICT
        elif sum(len(group) for group in counted) > 1:
            agreement = Agreement.CONFIRMED
        else:
            agreement = Agreement.SINGLE
        grouped.append(
            AttributeFacts(
                attribute,
                agreement,
                tuple(
                    AttributeValue(group[0].value, group[0].unit, tuple(group))
                    for group in values.values()
                ),
            )
        )
    return tuple(grouped)


@dataclass(frozen=True)
class EntityAttributes:
    """An entity with its facts grouped by attribute and the relations it is the source
    of."""

    entity: Entity
    attributes: tuple[AttributeFacts, ...]
    relations: tuple[Relation, ...]


@dataclass(frozen=True)
class FactFilter:
    """`entity_type` keeps entities of that type; `text` the entities whose label or one
    of whose fact values contains it (case and accents ignored). `attribute`, `status`,
    `run_id` and `document_id` (document of the cited fragment) keep the matching facts
    (all but `attribute` the relations too), and only the entities having one.
    `conflict_only` keeps the attributes in conflict, and only the entities having one.
    `entity_ids` keeps those entities only."""

    entity_type: str | None = None
    attribute: str | None = None
    status: FactStatus | None = None
    run_id: int | None = None
    document_id: int | None = None
    text: str | None = None
    conflict_only: bool = False
    entity_ids: frozenset[int] | None = None

    @property
    def narrows_facts(self) -> bool:
        return any(
            value is not None
            for value in (self.attribute, self.status, self.run_id, self.document_id)
        )

    @property
    def narrows_relations(self) -> bool:
        return any(value is not None for value in (self.status, self.run_id, self.document_id))


@dataclass(frozen=True)
class EntityFactsPage:
    entities: list[EntityAttributes] = field(default_factory=list)
    total: int = 0
    """Entities matching the filter."""
    next_offset: int | None = None


@dataclass(frozen=True)
class Run:
    """One stored `facts_propose` call."""

    id: int
    info: RunInfo


@dataclass(frozen=True)
class StatusCount:
    """How many entities of one type have one status."""

    entity_type: str
    status: FactStatus
    count: int


@dataclass(frozen=True)
class ReviewCounts:
    """How many facts, or relations, have each status."""

    proposed: int = 0
    validated: int = 0
    rejected: int = 0

    @property
    def total(self) -> int:
        return self.proposed + self.validated + self.rejected


@dataclass(frozen=True)
class ReviewProgress:
    """Where the human review of a project stands: its facts and its relations."""

    facts: ReviewCounts = ReviewCounts()
    relations: ReviewCounts = ReviewCounts()

    @property
    def proposed(self) -> int:
        """Facts and relations still to review."""
        return self.facts.proposed + self.relations.proposed

    @property
    def total(self) -> int:
        return self.facts.total + self.relations.total

    @property
    def reviewed(self) -> int:
        """Facts and relations validated or rejected."""
        return self.total - self.proposed


@dataclass(frozen=True)
class StatusChange:
    """A new status for one entity, fact or relation."""

    id: int
    status: FactStatus


@dataclass(frozen=True)
class Review:
    """Status changes made by a person in one step, stamped `reviewed_at` with `note`
    (facts and relations only: an entity keeps no review date)."""

    reviewed_at: datetime
    note: str | None = None
    facts: tuple[StatusChange, ...] = ()
    relations: tuple[StatusChange, ...] = ()
    entities: tuple[StatusChange, ...] = ()


class FactStore(Protocol):
    """Entities, facts, relations and runs of each project."""

    def bound_profile(self, project: ProjectName) -> ProfileBinding | None:
        """The profile the project is bound to; None while it is bound to none."""
        ...

    def bind_profile(self, project: ProjectName, binding: ProfileBinding) -> None:
        """Bind the project to this profile and version, replacing any binding; creates
        the project database when it has none."""
        ...

    def entity_count(self, project: ProjectName) -> int:
        """How many entities the project has, whatever their status."""
        ...

    def entity_types(self, project: ProjectName, entity_ids: Set[int]) -> dict[int, str]:
        """The type of each of these entities that exists; unknown ids are left out."""
        ...

    def existing_fragments(self, project: ProjectName, fragment_ids: Set[int]) -> set[int]:
        """Those of these fragment ids that exist in the project."""
        ...

    def fact_sources(self, project: ProjectName, entity_ids: Set[int]) -> set[FactSource]:
        """The sources of the facts of these entities that are not rejected."""
        ...

    def write(
        self,
        project: ProjectName,
        binding: ProfileBinding,
        run: RunInfo,
        proposal: Proposal,
    ) -> ProposalResult:
        """Bind the project to this profile and version (first write, or a newer
        version), and store one run with the entities, facts and relations of a valid
        proposal, all `proposed`, atomically."""
        ...

    def count_entities(self, project: ProjectName, fact_filter: FactFilter) -> int: ...

    def entities(
        self, project: ProjectName, fact_filter: FactFilter, offset: int, limit: int
    ) -> list[EntityFacts]:
        """The matching entities in id order, from `offset`, with their matching facts
        and relations in id order."""
        ...

    def fact(self, project: ProjectName, fact_id: int) -> Fact | None: ...

    def relation(self, project: ProjectName, relation_id: int) -> Relation | None: ...

    def entity(self, project: ProjectName, entity_id: int) -> EntityFacts | None:
        """An entity with all its facts and the relations it is the source of."""
        ...

    def relations_of(self, project: ProjectName, entity_id: int) -> list[Relation]:
        """The relations the entity is the source or the target of, in id order."""
        ...

    def apply_review(self, project: ProjectName, review: Review) -> None:
        """Write every status change of a review atomically; facts and relations get its
        date and note."""
        ...

    def status_counts(self, project: ProjectName) -> list[StatusCount]:
        """Entities by type and status; types and statuses without entity are left out."""
        ...

    def runs(self, project: ProjectName) -> list[Run]:
        """Every run, in id order."""
        ...

    def review_progress(self, project: ProjectName) -> ReviewProgress:
        """Facts and relations by status (all zero for a project without facts)."""
        ...
