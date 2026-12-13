"""Use cases of the human review of facts (spec: docs/specs/facts.md, Review).

Called by the Facts page only: no MCP tool changes a status (ADR 0001). Each holds the
project lock, so a proposal written meanwhile cannot leave an entity status stale.
"""

from enum import StrEnum

from factweave.application.facts import bound_profile, many_attributes
from factweave.application.locks import ProjectLocks
from factweave.domain.documents import Clock
from factweave.domain.facts import (
    Agreement,
    EntityFacts,
    FactStatus,
    FactStore,
    Review,
    StatusChange,
    group_facts,
)
from factweave.domain.profiles import ProfileRepository
from factweave.domain.projects import ProjectName
from factweave.domain.review import (
    EntityNotFoundError,
    FactNotFoundError,
    RelationNotFoundError,
    ReviewDecision,
    ReviewNotAllowedError,
    entity_change,
    reviewed_status,
)


def _note(note: str | None) -> str | None:
    return note.strip() or None if note is not None else None


def _entity(store: FactStore, project: ProjectName, entity_id: int) -> EntityFacts:
    entity = store.entity(project, entity_id)
    if entity is None:
        raise EntityNotFoundError(entity_id)
    return entity


class ReviewFact:
    """Validate, reject (with an optional note) or undo one fact; its entity's status
    follows (see entity_status).

    Raises FactNotFoundError or ReviewNotAllowedError.
    """

    def __init__(self, store: FactStore, clock: Clock, locks: ProjectLocks) -> None:
        self._store = store
        self._clock = clock
        self._locks = locks

    def execute(
        self,
        project: ProjectName,
        fact_id: int,
        decision: ReviewDecision,
        note: str | None = None,
    ) -> FactStatus:
        with self._locks.hold(project):
            fact = self._store.fact(project, fact_id)
            if fact is None:
                raise FactNotFoundError(fact_id)
            status = reviewed_status(f"Fact {fact_id}", fact.status, decision)
            entity = _entity(self._store, project, fact.entity_id)
            changes = (StatusChange(fact_id, status),)
            self._store.apply_review(
                project,
                Review(
                    self._clock.now(),
                    None if decision is ReviewDecision.UNDO else _note(note),
                    facts=changes,
                    entities=entity_change(
                        entity.entity.id, entity.entity.status, entity.facts, changes
                    ),
                ),
            )
            return status


class ResolveConflict:
    """Pick the right value of an attribute in conflict, by one fact giving it: the
    facts of that value are validated, those of the other values rejected, in one step.
    Rejected facts stay rejected.

    Raises FactNotFoundError or ReviewNotAllowedError (fact rejected, attribute not in
    conflict).
    """

    def __init__(
        self,
        store: FactStore,
        profiles: ProfileRepository,
        clock: Clock,
        locks: ProjectLocks,
    ) -> None:
        self._store = store
        self._profiles = profiles
        self._clock = clock
        self._locks = locks

    def execute(self, project: ProjectName, fact_id: int) -> None:
        with self._locks.hold(project):
            fact = self._store.fact(project, fact_id)
            if fact is None:
                raise FactNotFoundError(fact_id)
            if fact.status is FactStatus.REJECTED:
                raise ReviewNotAllowedError(f"Fact {fact_id} is rejected: undo it first")
            entity = _entity(self._store, project, fact.entity_id)
            many = many_attributes(bound_profile(self._store, self._profiles, project))
            [group] = [
                group
                for group in group_facts(entity.facts, many(entity.entity.type))
                if group.attribute == fact.attribute
            ]
            if group.agreement is not Agreement.CONFLICT:
                raise ReviewNotAllowedError(
                    f"Attribute {fact.attribute} of entity {entity.entity.id} is not in conflict"
                )
            changes = []
            for value in group.values:
                chosen = any(f.id == fact_id for f in value.facts)
                target = FactStatus.VALIDATED if chosen else FactStatus.REJECTED
                changes += [
                    StatusChange(f.id, target)
                    for f in value.facts
                    if f.status not in (FactStatus.REJECTED, target)
                ]
            self._store.apply_review(
                project,
                Review(
                    self._clock.now(),
                    facts=tuple(changes),
                    entities=entity_change(
                        entity.entity.id, entity.entity.status, entity.facts, changes
                    ),
                ),
            )


class EntityDecision(StrEnum):
    VALIDATE = "validate"
    """Validate every proposed fact of the entity."""
    REJECT = "reject"
    """Reject the entity as a whole, its facts and its relations (both ways)."""


class ReviewEntity:
    """Validate every proposed fact of an entity, or reject it as a whole.

    Raises EntityNotFoundError or ReviewNotAllowedError (validating a rejected entity).
    """

    def __init__(self, store: FactStore, clock: Clock, locks: ProjectLocks) -> None:
        self._store = store
        self._clock = clock
        self._locks = locks

    def execute(
        self,
        project: ProjectName,
        entity_id: int,
        decision: EntityDecision,
        note: str | None = None,
    ) -> None:
        with self._locks.hold(project):
            entity = _entity(self._store, project, entity_id)
            current = entity.entity.status
            if decision is EntityDecision.VALIDATE:
                if current is FactStatus.REJECTED:
                    raise ReviewNotAllowedError(
                        f"Entity {entity_id} is rejected: undo one of its facts first"
                    )
                changes = tuple(
                    StatusChange(f.id, FactStatus.VALIDATED)
                    for f in entity.facts
                    if f.status is FactStatus.PROPOSED
                )
                review = Review(
                    self._clock.now(),
                    _note(note),
                    facts=changes,
                    entities=entity_change(entity_id, current, entity.facts, changes),
                )
            else:
                rejected = FactStatus.REJECTED
                review = Review(
                    self._clock.now(),
                    _note(note),
                    facts=tuple(
                        StatusChange(f.id, rejected)
                        for f in entity.facts
                        if f.status is not rejected
                    ),
                    relations=tuple(
                        StatusChange(r.id, rejected)
                        for r in self._store.relations_of(project, entity_id)
                        if r.status is not rejected
                    ),
                    entities=() if current is rejected else (StatusChange(entity_id, rejected),),
                )
            self._store.apply_review(project, review)


class ReviewRelation:
    """Validate, reject (with an optional note) or undo one relation.

    Raises RelationNotFoundError or ReviewNotAllowedError.
    """

    def __init__(self, store: FactStore, clock: Clock, locks: ProjectLocks) -> None:
        self._store = store
        self._clock = clock
        self._locks = locks

    def execute(
        self,
        project: ProjectName,
        relation_id: int,
        decision: ReviewDecision,
        note: str | None = None,
    ) -> FactStatus:
        with self._locks.hold(project):
            relation = self._store.relation(project, relation_id)
            if relation is None:
                raise RelationNotFoundError(relation_id)
            status = reviewed_status(f"Relation {relation_id}", relation.status, decision)
            self._store.apply_review(
                project,
                Review(
                    self._clock.now(),
                    None if decision is ReviewDecision.UNDO else _note(note),
                    relations=(StatusChange(relation_id, status),),
                ),
            )
            return status
