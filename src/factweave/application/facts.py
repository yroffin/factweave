"""Use cases on facts: propose them over MCP, list them (spec: docs/specs/facts.md)."""

from collections.abc import Callable
from dataclasses import dataclass, replace
from enum import StrEnum

from factweave.application.locks import ProjectLocks
from factweave.application.reading import InvalidArgumentError, check_page
from factweave.domain.documents import Clock
from factweave.domain.facts import (
    Agreement,
    EntityAttributes,
    EntityFactsPage,
    FactFilter,
    FactStatus,
    FactStore,
    ProfileBinding,
    ProfileMismatchError,
    ProfileVersionError,
    ProjectUnboundError,
    Proposal,
    ProposalRejectedError,
    ProposalResult,
    Run,
    RunInfo,
    StatusCount,
    group_facts,
    normalise_proposal,
    validate_proposal,
)
from factweave.domain.profiles import Profile, ProfileNotFoundError, ProfileRepository
from factweave.domain.projects import ProjectName
from factweave.domain.review import review_order, type_order

MAX_LINES_PER_PROPOSAL = 500
DEFAULT_ENTITIES_PER_LIST = 20
MAX_ENTITIES_PER_LIST = 50


@dataclass(frozen=True)
class ClientInfo:
    """The MCP client that sent a proposal, as it named itself."""

    name: str | None = None
    version: str | None = None


class ProposeFacts:
    """Validate a whole proposal and write it as one run, or write nothing.

    Without a profile name, the project's profile is used. A project bound to no
    profile is bound to the named one by the write; one bound to an older version of
    the same profile is bound to the newer one: a new version only adds to the
    previous one.

    Raises ProfileNotFoundError, InvalidArgumentError (empty or too many lines),
    ProjectUnboundError (no profile named nor bound), ProfileMismatchError,
    ProfileVersionError (project bound to a newer version) or ProposalRejectedError
    (every error, line by line).
    """

    def __init__(
        self,
        profiles: ProfileRepository,
        store: FactStore,
        clock: Clock,
        locks: ProjectLocks | None = None,
    ) -> None:
        self._profiles = profiles
        self._store = store
        self._clock = clock
        self._locks = locks or ProjectLocks()

    def execute(
        self,
        project: ProjectName,
        profile_name: str | None,
        proposal: Proposal,
        client: ClientInfo | None = None,
        note: str | None = None,
    ) -> ProposalResult:
        named = None if profile_name is None else self._profiles.get(profile_name)
        if not 1 <= proposal.line_count <= MAX_LINES_PER_PROPOSAL:
            raise InvalidArgumentError(
                "proposal",
                f"must hold 1 to {MAX_LINES_PER_PROPOSAL} lines (entities, facts and "
                f"relations), got {proposal.line_count}",
            )
        # The lock keeps a document deletion from removing a cited fragment between
        # the checks and the write.
        with self._locks.hold(project):
            binding = self._store.bound_profile(project)
            if named is not None:
                profile = named
            elif binding is not None:
                profile = self._profiles.get(binding.name)
            else:
                raise ProjectUnboundError(project)
            if binding is not None and binding.name != profile.name:
                raise ProfileMismatchError(project, binding.name)
            if binding is not None and binding.version > profile.version:
                raise ProfileVersionError(project, profile.name, binding.version, profile.version)
            existing_ids = proposal.existing_entity_ids()
            existing_entities = self._store.entity_types(project, existing_ids)
            errors = validate_proposal(
                profile,
                proposal,
                existing_entities,
                self._store.existing_fragments(project, proposal.fragment_ids()),
                self._store.fact_sources(project, existing_ids),
            )
            if errors:
                raise ProposalRejectedError(errors)
            client = client or ClientInfo()
            return self._store.write(
                project,
                ProfileBinding(profile.name, profile.version),
                RunInfo(self._clock.now(), client.name, client.version, note),
                normalise_proposal(profile, proposal, existing_entities),
            )


def parse_status(raw: str | None) -> FactStatus | None:
    """A status filter; raise InvalidArgumentError for an unknown status."""
    if raw is None:
        return None
    try:
        return FactStatus(raw)
    except ValueError as error:
        allowed = ", ".join(status.value for status in FactStatus)
        raise InvalidArgumentError.not_one_of("status", allowed, raw) from error


def bound_profile(
    store: FactStore, profiles: ProfileRepository, project: ProjectName
) -> Profile | None:
    """The profile the project is bound to; None before the first write or when that
    profile is no longer loaded."""
    binding = store.bound_profile(project)
    if binding is None:
        return None
    try:
        return profiles.get(binding.name)
    except ProfileNotFoundError:
        return None


def many_attributes(profile: Profile | None) -> Callable[[str], set[str]]:
    """The attributes marked `many` of an entity type of the profile."""

    def many(entity_type: str) -> set[str]:
        spec = None if profile is None else profile.entity_type(entity_type)
        return set() if spec is None else {a.name for a in spec.attributes if a.many}

    return many


class EntityOrder(StrEnum):
    ID = "id"
    """Entity ids (MCP)."""
    REVIEW = "review"
    """Issues first by severity, then profile order (see review_order; the Facts page)."""


def _conflicts(item: EntityAttributes) -> EntityAttributes | None:
    """The entity with its attributes in conflict only; None when it has none."""
    attributes = tuple(a for a in item.attributes if a.agreement is Agreement.CONFLICT)
    return replace(item, attributes=attributes, relations=()) if attributes else None


class ListFacts:
    """Entities of a project with their facts grouped by attribute (see group_facts) and
    their relations, filtered and paginated.

    The attributes marked `many` come from the profile the project is bound to; none
    before the first write or when that profile is no longer loaded. In id order, the
    store paginates; with `conflict_only` or in review order, every matching entity is
    read, then filtered, sorted and paginated here.

    Raises InvalidArgumentError.
    """

    def __init__(self, store: FactStore, profiles: ProfileRepository) -> None:
        self._store = store
        self._profiles = profiles

    def execute(
        self,
        project: ProjectName,
        fact_filter: FactFilter,
        offset: int = 0,
        limit: int = DEFAULT_ENTITIES_PER_LIST,
        order: EntityOrder = EntityOrder.ID,
    ) -> EntityFactsPage:
        check_page(offset, limit, MAX_ENTITIES_PER_LIST)
        total = self._store.count_entities(project, fact_filter)
        whole = fact_filter.conflict_only or order is EntityOrder.REVIEW
        if whole:
            entities = self._store.entities(project, fact_filter, 0, total) if total else []
        else:
            entities = self._store.entities(project, fact_filter, offset, limit)
        profile = bound_profile(self._store, self._profiles, project) if entities else None
        many = many_attributes(profile)
        grouped = [
            EntityAttributes(
                item.entity, group_facts(item.facts, many(item.entity.type)), item.relations
            )
            for item in entities
        ]
        if whole:
            if fact_filter.conflict_only:
                grouped = [kept for item in grouped if (kept := _conflicts(item)) is not None]
            if order is EntityOrder.REVIEW:
                grouped = review_order(profile, grouped)
            total = len(grouped)
            grouped = grouped[offset : offset + limit]
        next_offset = offset + len(grouped)
        return EntityFactsPage(grouped, total, next_offset if next_offset < total else None)


@dataclass(frozen=True)
class TypeCounts:
    """How many entities of one type are proposed, validated and rejected."""

    entity_type: str
    proposed: int = 0
    validated: int = 0
    rejected: int = 0


@dataclass(frozen=True)
class FactsOverview:
    types: tuple[TypeCounts, ...]
    """Types having an entity, in review order (issue first, then profile order)."""
    runs: tuple[Run, ...]
    """In id order."""

    @property
    def latest_run_id(self) -> int | None:
        return self.runs[-1].id if self.runs else None


def _type_counts(entity_type: str, counts: list[StatusCount]) -> TypeCounts:
    by_status = {c.status: c.count for c in counts if c.entity_type == entity_type}
    return TypeCounts(
        entity_type,
        by_status.get(FactStatus.PROPOSED, 0),
        by_status.get(FactStatus.VALIDATED, 0),
        by_status.get(FactStatus.REJECTED, 0),
    )


class ReadFactsOverview:
    """Entity counts by type and status, and the runs of a project (the Facts page)."""

    def __init__(self, store: FactStore, profiles: ProfileRepository) -> None:
        self._store = store
        self._profiles = profiles

    def execute(self, project: ProjectName) -> FactsOverview:
        counts = self._store.status_counts(project)
        profile = bound_profile(self._store, self._profiles, project) if counts else None
        types = type_order(profile, (c.entity_type for c in counts))
        return FactsOverview(
            tuple(_type_counts(name, counts) for name in types), tuple(self._store.runs(project))
        )
