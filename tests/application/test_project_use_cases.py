import threading
import time

import pytest
from fakes import (
    FIXED_NOW,
    InMemoryAlertStore,
    InMemoryDocumentStore,
    InMemoryFactStore,
    InMemoryProfileRepository,
    InMemoryProjectRepository,
    sample_fragments,
    sample_profile,
)

from factweave.application.locks import ProjectLocks
from factweave.application.projects import (
    ChooseProfile,
    CreateProject,
    DeleteProject,
    DocumentCounts,
    ListProjects,
    ListProjectSummaries,
    ProjectStatus,
    ProjectSummary,
    PurgeDeletedProjects,
    ReadProjectProfile,
    ReadProjectStatus,
)
from factweave.domain.checks import SeverityCounts
from factweave.domain.documents import DocumentFileName
from factweave.domain.facts import (
    ProfileBinding,
    ProfileLockedError,
    Proposal,
    ProposalResult,
    ProposedEntity,
    ReviewProgress,
    RunInfo,
)
from factweave.domain.profiles import ProfileNotFoundError
from factweave.domain.projects import (
    InvalidProjectNameError,
    ProjectAlreadyExistsError,
    ProjectImportingError,
    ProjectName,
    ProjectNotFoundError,
)


def test_list_projects_is_sorted_by_name() -> None:
    repository = InMemoryProjectRepository("zeta", "alpha", "mid")
    assert [str(n) for n in ListProjects(repository).execute()] == ["alpha", "mid", "zeta"]


def test_list_projects_is_empty_without_projects() -> None:
    assert ListProjects(InMemoryProjectRepository()).execute() == []


DEMO = ProjectName("demo")
PROFILES = InMemoryProfileRepository(sample_profile(), sample_profile("audit", "Audits."))


def create(repository: InMemoryProjectRepository, facts: InMemoryFactStore) -> CreateProject:
    return CreateProject(repository, PROFILES, facts)


def test_create_project_creates_it_bound_to_its_profile() -> None:
    repository = InMemoryProjectRepository()
    facts = InMemoryFactStore()
    name = create(repository, facts).execute("demo", "audit")
    assert name == ProjectName("demo")
    assert repository.names == [ProjectName("demo")]
    assert facts.bound_profile(name) == ProfileBinding("audit", 1)


@pytest.mark.parametrize("raw_name", ["Demo", "my_project", ""])
def test_create_project_refuses_invalid_name_and_writes_nothing(raw_name: str) -> None:
    repository = InMemoryProjectRepository()
    facts = InMemoryFactStore()
    with pytest.raises(InvalidProjectNameError):
        create(repository, facts).execute(raw_name, "tender")
    assert repository.names == []
    assert facts.bindings == {}


def test_create_project_refuses_existing_name_and_writes_nothing() -> None:
    repository = InMemoryProjectRepository("demo")
    facts = InMemoryFactStore()
    with pytest.raises(ProjectAlreadyExistsError, match="Project demo already exists"):
        create(repository, facts).execute("demo", "tender")
    assert repository.names == [ProjectName("demo")]
    assert facts.bindings == {}


def test_create_project_refuses_unknown_profile_and_writes_nothing() -> None:
    repository = InMemoryProjectRepository()
    facts = InMemoryFactStore()
    with pytest.raises(ProfileNotFoundError, match="Profile nope not found"):
        create(repository, facts).execute("demo", "nope")
    assert repository.names == []
    assert facts.bindings == {}


def test_list_project_summaries_gives_each_profile_sorted() -> None:
    repository = InMemoryProjectRepository("zeta", "alpha")
    facts = InMemoryFactStore()
    facts.bind_profile(ProjectName("zeta"), ProfileBinding("tender", 4))
    assert ListProjectSummaries(repository, facts).execute() == [
        ProjectSummary(ProjectName("alpha"), None),
        ProjectSummary(ProjectName("zeta"), ProfileBinding("tender", 4)),
    ]


# ---------------------------------------------------------------- profile of a project


def add_entity(facts: InMemoryFactStore, project: ProjectName) -> ProposalResult:
    return facts.write(
        project,
        ProfileBinding("tender", 1),
        RunInfo(FIXED_NOW),
        Proposal(entities=(ProposedEntity("cons", "consultation", "Vigy"),)),
    )


def test_read_project_profile_of_an_unbound_project() -> None:
    profile = ReadProjectProfile(InMemoryFactStore()).execute(DEMO)
    assert profile.binding is None
    assert profile.entity_count == 0
    assert not profile.locked


def test_read_project_profile_counts_entities_and_locks() -> None:
    facts = InMemoryFactStore()
    add_entity(facts, DEMO)
    profile = ReadProjectProfile(facts).execute(DEMO)
    assert profile.binding == ProfileBinding("tender", 1)
    assert profile.entity_count == 1
    assert profile.locked


def test_choose_profile_binds_an_unbound_project() -> None:
    facts = InMemoryFactStore()
    binding = ChooseProfile(PROFILES, facts, ProjectLocks()).execute(DEMO, "audit")
    assert binding == ProfileBinding("audit", 1)
    assert facts.bound_profile(DEMO) == binding


def test_choose_profile_changes_it_while_there_is_no_entity() -> None:
    facts = InMemoryFactStore()
    facts.bind_profile(DEMO, ProfileBinding("tender", 1))
    ChooseProfile(PROFILES, facts, ProjectLocks()).execute(DEMO, "audit")
    assert facts.bound_profile(DEMO) == ProfileBinding("audit", 1)


def test_choose_profile_is_refused_once_the_project_has_entities() -> None:
    facts = InMemoryFactStore()
    add_entity(facts, DEMO)
    with pytest.raises(
        ProfileLockedError, match="Project demo has 1 entities: its profile cannot change"
    ):
        ChooseProfile(PROFILES, facts, ProjectLocks()).execute(DEMO, "audit")
    assert facts.bound_profile(DEMO) == ProfileBinding("tender", 1)


def test_choose_unknown_profile_is_refused() -> None:
    facts = InMemoryFactStore()
    with pytest.raises(ProfileNotFoundError):
        ChooseProfile(PROFILES, facts, ProjectLocks()).execute(DEMO, "nope")
    assert facts.bindings == {}


# ---------------------------------------------------------------- delete (change 0009)


def test_delete_project_removes_it_and_leaves_the_others() -> None:
    repository = InMemoryProjectRepository("demo", "other")
    store = InMemoryDocumentStore()
    document = store.add(DEMO, DocumentFileName("a.pdf"), FIXED_NOW)
    store.fail(DEMO, document.id, "bad")
    assert DeleteProject(repository, store).execute("demo") == DEMO
    assert repository.names == [ProjectName("other")]
    assert repository.deleted == [DEMO]


def test_delete_project_with_a_document_importing_is_refused() -> None:
    repository = InMemoryProjectRepository("demo")
    store = InMemoryDocumentStore()
    store.add(DEMO, DocumentFileName("a.pdf"), FIXED_NOW)
    with pytest.raises(ProjectImportingError, match="Project demo has a document importing"):
        DeleteProject(repository, store).execute("demo")
    assert repository.names == [DEMO]


@pytest.mark.parametrize("raw_name", ["missing", "Not_Valid", ""])
def test_delete_an_unknown_project_is_refused(raw_name: str) -> None:
    repository = InMemoryProjectRepository("demo")
    with pytest.raises(ProjectNotFoundError, match=f"Project {raw_name} not found"):
        DeleteProject(repository, InMemoryDocumentStore()).execute(raw_name)
    assert repository.names == [DEMO]


def test_purge_finishes_interrupted_deletions() -> None:
    repository = InMemoryProjectRepository("demo")
    repository.leftovers = 2
    assert PurgeDeletedProjects(repository).execute() == 2
    assert repository.leftovers == 0


def test_a_project_lock_makes_others_wait_and_leaves_other_projects_free() -> None:
    locks = ProjectLocks()
    order: list[str] = []

    def other_change(project: str) -> None:
        with locks.hold(ProjectName(project)):
            order.append(project)

    with locks.hold(DEMO):
        same = threading.Thread(target=other_change, args=("demo",))
        free = threading.Thread(target=other_change, args=("other",))
        same.start()
        free.start()
        free.join(timeout=5)
        time.sleep(0.05)
        order.append("released")
    same.join(timeout=5)
    assert order == ["other", "released", "demo"]


def test_project_status_counts_documents_runs_review_and_alerts() -> None:
    documents = InMemoryDocumentStore()
    facts = InMemoryFactStore()
    alerts = InMemoryAlertStore()
    read = ReadProjectStatus(documents, facts, alerts)
    assert read.execute(DEMO) == ProjectStatus(
        DocumentCounts(), None, ReviewProgress(), SeverityCounts(), 0
    )
    imported = documents.add(DEMO, DocumentFileName("rc.pdf"), FIXED_NOW)
    documents.complete(DEMO, imported.id, sample_fragments(1), "{}")
    failed = documents.add(DEMO, DocumentFileName("broken.pdf"), FIXED_NOW)
    documents.fail(DEMO, failed.id, "bad")
    documents.add(DEMO, DocumentFileName("held.pdf"), FIXED_NOW)
    facts.write(
        DEMO,
        ProfileBinding("tender", 1),
        RunInfo(FIXED_NOW),
        Proposal(entities=(ProposedEntity("a", "lot", "A"),)),
    )
    status = read.execute(DEMO)
    assert status.documents == DocumentCounts(imported=1, importing=1, failed=1)
    assert status.documents.total == 3
    assert status.latest_run is not None
    assert status.latest_run.info.created_at == FIXED_NOW
    assert status.entities_to_review == 1
