"""Use cases on facts: propose them over MCP, list them (spec: docs/specs/facts.md)."""

from dataclasses import dataclass

from factweave.application.locks import ProjectLocks
from factweave.application.reading import InvalidArgumentError, check_page
from factweave.domain.documents import Clock
from factweave.domain.facts import (
    EntityFactsPage,
    FactFilter,
    FactStatus,
    FactStore,
    ProfileBinding,
    ProfileMismatchError,
    Proposal,
    ProposalRejectedError,
    ProposalResult,
    RunInfo,
    normalise_proposal,
    validate_proposal,
)
from factweave.domain.profiles import ProfileRepository
from factweave.domain.projects import ProjectName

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

    Raises ProfileNotFoundError, InvalidArgumentError (empty or too many lines),
    ProfileMismatchError or ProposalRejectedError (every error, line by line).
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
        profile_name: str,
        proposal: Proposal,
        client: ClientInfo | None = None,
        note: str | None = None,
    ) -> ProposalResult:
        profile = self._profiles.get(profile_name)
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
            if binding is not None and binding.name != profile.name:
                raise ProfileMismatchError(project, binding.name)
            existing_entities = self._store.entity_types(project, proposal.existing_entity_ids())
            errors = validate_proposal(
                profile,
                proposal,
                existing_entities,
                self._store.existing_fragments(project, proposal.fragment_ids()),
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
        raise InvalidArgumentError("status", f"must be one of {allowed}, got {raw!r}") from error


class ListFacts:
    """Entities of a project with their facts and relations, filtered and paginated.

    Raises InvalidArgumentError.
    """

    def __init__(self, store: FactStore) -> None:
        self._store = store

    def execute(
        self,
        project: ProjectName,
        fact_filter: FactFilter,
        offset: int = 0,
        limit: int = DEFAULT_ENTITIES_PER_LIST,
    ) -> EntityFactsPage:
        check_page(offset, limit, MAX_ENTITIES_PER_LIST)
        total = self._store.count_entities(project, fact_filter)
        entities = self._store.entities(project, fact_filter, offset, limit)
        next_offset = offset + len(entities)
        return EntityFactsPage(entities, total, next_offset if next_offset < total else None)
