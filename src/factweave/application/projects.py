"""Use cases on projects."""

from dataclasses import dataclass

from factweave.application.locks import ProjectLocks
from factweave.domain.checks import AlertStore, SeverityCounts
from factweave.domain.documents import DocumentStatus, DocumentStore
from factweave.domain.facts import (
    FactStatus,
    FactStore,
    ProfileBinding,
    ProfileLockedError,
    ReviewProgress,
    Run,
)
from factweave.domain.graph import GraphStore
from factweave.domain.profiles import ProfileRepository
from factweave.domain.projects import (
    ProjectAlreadyExistsError,
    ProjectImportingError,
    ProjectName,
    ProjectNotFoundError,
    ProjectRepository,
)


class ListProjects:
    """List the projects, sorted by name."""

    def __init__(self, repository: ProjectRepository) -> None:
        self._repository = repository

    def execute(self) -> list[ProjectName]:
        return sorted(self._repository.list_names())


@dataclass(frozen=True)
class ProjectSummary:
    name: ProjectName
    profile: ProfileBinding | None
    """None while the project is bound to no profile."""


class ListProjectSummaries:
    """The projects, sorted by name, each with the profile it is bound to."""

    def __init__(self, repository: ProjectRepository, facts: FactStore) -> None:
        self._repository = repository
        self._facts = facts

    def execute(self) -> list[ProjectSummary]:
        return [
            ProjectSummary(name, self._facts.bound_profile(name))
            for name in sorted(self._repository.list_names())
        ]


@dataclass(frozen=True)
class DocumentCounts:
    """The documents of a project by status."""

    imported: int = 0
    importing: int = 0
    failed: int = 0

    @property
    def total(self) -> int:
        return self.imported + self.importing + self.failed


@dataclass(frozen=True)
class ProjectStatus:
    """Where a project stands: what its overview, tabs and home card show."""

    documents: DocumentCounts
    latest_run: Run | None
    """The last facts_propose call; None before any analysis."""
    review: ReviewProgress
    alerts: SeverityCounts
    entities_to_review: int
    """Entities `proposed`: what the To review tab counts, like its type sections."""


class ReadProjectStatus:
    """Documents, last analysis, review progress and open alerts of a project."""

    def __init__(self, documents: DocumentStore, facts: FactStore, alerts: AlertStore) -> None:
        self._documents = documents
        self._facts = facts
        self._alerts = alerts

    def execute(self, project: ProjectName) -> ProjectStatus:
        statuses = [document.status for document in self._documents.list(project)]
        runs = self._facts.runs(project)
        return ProjectStatus(
            DocumentCounts(
                statuses.count(DocumentStatus.IMPORTED),
                statuses.count(DocumentStatus.IMPORTING),
                statuses.count(DocumentStatus.FAILED),
            ),
            runs[-1] if runs else None,
            self._facts.review_progress(project),
            self._alerts.counts(project),
            sum(
                count.count
                for count in self._facts.status_counts(project)
                if count.status is FactStatus.PROPOSED
            ),
        )


class CreateProject:
    """Create a project from a raw name typed by a person, bound to a profile (its
    database is created then).

    Raises InvalidProjectNameError, ProjectAlreadyExistsError or ProfileNotFoundError;
    nothing is written then.
    """

    def __init__(
        self, repository: ProjectRepository, profiles: ProfileRepository, facts: FactStore
    ) -> None:
        self._repository = repository
        self._profiles = profiles
        self._facts = facts

    def execute(self, raw_name: str, profile_name: str) -> ProjectName:
        name = ProjectName(raw_name)
        if self._repository.exists(name):
            raise ProjectAlreadyExistsError(name)
        profile = self._profiles.get(profile_name)
        self._repository.create(name)
        self._facts.bind_profile(name, ProfileBinding(profile.name, profile.version))
        return name


@dataclass(frozen=True)
class ProjectProfile:
    """The profile a project is bound to, and whether it may still change."""

    binding: ProfileBinding | None
    """None while the project is bound to no profile."""
    entity_count: int

    @property
    def locked(self) -> bool:
        """True once the project has an entity: its profile cannot change."""
        return self.entity_count > 0


class ReadProjectProfile:
    """The profile of a project and its entity count."""

    def __init__(self, facts: FactStore) -> None:
        self._facts = facts

    def execute(self, project: ProjectName) -> ProjectProfile:
        return ProjectProfile(self._facts.bound_profile(project), self._facts.entity_count(project))


class ChooseProfile:
    """Bind a project to a profile chosen by a person, while it has no entity.

    Raises ProfileNotFoundError or ProfileLockedError; nothing is written then. Holds
    the project lock: no proposal can add an entity meanwhile.
    """

    def __init__(self, profiles: ProfileRepository, facts: FactStore, locks: ProjectLocks) -> None:
        self._profiles = profiles
        self._facts = facts
        self._locks = locks

    def execute(self, project: ProjectName, profile_name: str) -> ProfileBinding:
        profile = self._profiles.get(profile_name)
        binding = ProfileBinding(profile.name, profile.version)
        with self._locks.hold(project):
            count = self._facts.entity_count(project)
            if count:
                raise ProfileLockedError(project, count)
            self._facts.bind_profile(project, binding)
        return binding


class DeleteProject:
    """Delete a project and all its data, its graph included, for good.

    Raises ProjectNotFoundError or ProjectImportingError; nothing changes then.
    """

    def __init__(
        self,
        repository: ProjectRepository,
        store: DocumentStore,
        locks: ProjectLocks | None = None,
        graphs: GraphStore | None = None,
    ) -> None:
        self._repository = repository
        self._store = store
        self._locks = locks or ProjectLocks()
        self._graphs = graphs

    def execute(self, raw_name: str) -> ProjectName:
        try:
            name = ProjectName(raw_name)
        except ValueError as error:
            raise ProjectNotFoundError(raw_name) from error
        with self._locks.hold(name):  # no upload nor re-import can start meanwhile
            if not self._repository.exists(name):
                raise ProjectNotFoundError(raw_name)
            documents = self._store.list(name)
            if any(d.status is DocumentStatus.IMPORTING for d in documents):
                raise ProjectImportingError(name)
            if self._graphs is not None:
                self._graphs.close(name)  # its file goes with the project folder
            self._repository.delete(name)
        return name


class PurgeDeletedProjects:
    """At startup: finish the project deletions a stop interrupted."""

    def __init__(self, repository: ProjectRepository) -> None:
        self._repository = repository

    def execute(self) -> int:
        return self._repository.purge_deleted()
