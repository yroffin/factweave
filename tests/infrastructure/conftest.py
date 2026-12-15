"""The whole UI wired with real file and SQLite adapters and a fake converter."""

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import pytest
from fakes import FakeConverter, FixedClock, ManualClock

from factweave.application.checks import DismissAlert, ListAlerts, RunChecks
from factweave.application.docling import ReadDoclingItems, ReadDoclingJson
from factweave.application.documents import (
    DeleteDocument,
    GetDocument,
    ImportDocument,
    ListDocuments,
    OpenProject,
    ReimportDocument,
    UploadDocument,
)
from factweave.application.facts import ListFacts, ProposeFacts, ReadFactsOverview
from factweave.application.graph import DescribeGraph, QueryGraph, ViewGraph
from factweave.application.locks import ProjectLocks
from factweave.application.profiles import GetProfile, ListProfiles, ReadProfileDetails
from factweave.application.progress import ImportProgressBoard
from factweave.application.projects import (
    ChooseProfile,
    CreateProject,
    DeleteProject,
    ListProjects,
    ListProjectSummaries,
    ReadProjectProfile,
)
from factweave.application.reading import (
    GetFragments,
    LocateFragment,
    OutlineDocument,
    ReadFragments,
    SearchFragments,
)
from factweave.application.review import (
    ResolveConflict,
    ReviewEntity,
    ReviewFact,
    ReviewRelation,
)
from factweave.infrastructure.filesystem_documents import FileSystemDocumentFiles
from factweave.infrastructure.filesystem_projects import FileSystemProjectRepository
from factweave.infrastructure.grafeo_graph import GrafeoGraphStore
from factweave.infrastructure.mcp_server import McpUseCases, create_mcp_server
from factweave.infrastructure.sqlite_alerts import SqliteAlertStore
from factweave.infrastructure.sqlite_checks import SqliteCheckRunner
from factweave.infrastructure.sqlite_documents import SqliteDocumentStore
from factweave.infrastructure.sqlite_facts import SqliteFactStore
from factweave.infrastructure.web.alerts_page import AlertsPage, AlertsPageUseCases
from factweave.infrastructure.web.app import Shell
from factweave.infrastructure.web.document_page import DocumentPage, DocumentPageUseCases
from factweave.infrastructure.web.facts_page import FactsPage, FactsPageUseCases
from factweave.infrastructure.web.graph_page import GraphPage, GraphPageUseCases
from factweave.infrastructure.web.home_page import HomePage
from factweave.infrastructure.web.i18n import TRANSLATOR, Language
from factweave.infrastructure.web.profile_page import ProfilePage
from factweave.infrastructure.web.project_page import ProjectPage, ProjectPageUseCases
from factweave.infrastructure.web.tools_page import ToolsPage
from factweave.infrastructure.yaml_profiles import YamlProfileRepository

PROFILES = Path(__file__).resolve().parents[2] / "profiles"


@pytest.fixture(autouse=True)
def english_ui(monkeypatch: pytest.MonkeyPatch) -> None:
    """The UI tests were written against the English texts: run them in English. The
    French default is checked in test_i18n.py."""
    monkeypatch.setattr(TRANSLATOR, "default", Language.EN)


@dataclass
class UiWorld:
    root: Path
    shell: Shell
    converter: FakeConverter
    store: SqliteDocumentStore
    clock: ManualClock
    facts: SqliteFactStore
    propose: ProposeFacts
    """Writes facts like facts_propose over MCP."""
    run_checks: RunChecks
    """Runs the checks like checks_run over MCP."""
    alerts: SqliteAlertStore
    graphs: GrafeoGraphStore
    review: ReviewFact
    """Reviews a fact like the Facts page."""


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture
def make_ui(tmp_path: Path) -> Callable[..., UiWorld]:
    def make(
        converter: FakeConverter | None = None,
        max_upload_mb: int = 100,
        profiles_dir: Path = PROFILES,
    ) -> UiWorld:
        converter = converter or FakeConverter()
        clock = ManualClock()
        projects = FileSystemProjectRepository(tmp_path)
        store = SqliteDocumentStore(tmp_path)
        files = FileSystemDocumentFiles(tmp_path)
        locks = ProjectLocks()
        profiles = YamlProfileRepository(profiles_dir)
        facts = SqliteFactStore(tmp_path)
        read_project_profile = ReadProjectProfile(facts)
        home = HomePage(
            ListProjects(projects), CreateProject(projects, profiles, facts), ListProfiles(profiles)
        )
        graphs = GrafeoGraphStore(tmp_path, profiles, clock)
        board = ImportProgressBoard(clock)
        project_page = ProjectPage(
            ProjectPageUseCases(
                open_project=OpenProject(projects),
                list_documents=ListDocuments(store),
                upload_document=UploadDocument(
                    projects, store, files, FixedClock(), max_upload_mb, locks
                ),
                import_document=ImportDocument(store, files, converter, board),
                reimport_document=ReimportDocument(store, locks),
                delete_document=DeleteDocument(store, files, locks),
                delete_project=DeleteProject(projects, store, locks, graphs),
                import_progress=board,
                read_project_profile=read_project_profile,
                choose_profile=ChooseProfile(profiles, facts, locks),
                list_profiles=ListProfiles(profiles),
            ),
            max_upload_mb,
        )
        document_page = DocumentPage(
            DocumentPageUseCases(
                open_project=OpenProject(projects),
                get_document=GetDocument(store),
                outline_document=OutlineDocument(store),
                read_fragments=ReadFragments(store),
                read_docling_json=ReadDoclingJson(store),
                read_docling_items=ReadDoclingItems(store),
                locate_fragment=LocateFragment(store),
                read_project_profile=read_project_profile,
            )
        )
        alerts = SqliteAlertStore(tmp_path)
        checks = SqliteCheckRunner(tmp_path)
        run_checks = RunChecks(profiles, facts, checks, alerts, clock, locks)
        list_alerts = ListAlerts(alerts)
        facts_page = FactsPage(
            FactsPageUseCases(
                open_project=OpenProject(projects),
                list_facts=ListFacts(facts, profiles),
                read_overview=ReadFactsOverview(facts, profiles),
                review_fact=ReviewFact(facts, clock, locks),
                resolve_conflict=ResolveConflict(facts, profiles, clock, locks),
                review_entity=ReviewEntity(facts, clock, locks),
                review_relation=ReviewRelation(facts, clock, locks),
                get_fragments=GetFragments(store),
                list_documents=ListDocuments(store),
                run_checks=run_checks,
                list_alerts=list_alerts,
                read_project_profile=read_project_profile,
            )
        )
        alerts_page = AlertsPage(
            AlertsPageUseCases(
                open_project=OpenProject(projects),
                run_checks=run_checks,
                list_alerts=list_alerts,
                dismiss_alert=DismissAlert(alerts, clock, locks),
                get_fragments=GetFragments(store),
                read_project_profile=read_project_profile,
            )
        )
        propose = ProposeFacts(profiles, facts, clock, locks)
        mcp = create_mcp_server(
            McpUseCases(
                list_projects=ListProjectSummaries(projects, facts),
                open_project=OpenProject(projects),
                list_documents=ListDocuments(store),
                outline_document=OutlineDocument(store),
                read_fragments=ReadFragments(store),
                search_fragments=SearchFragments(store),
                get_fragments=GetFragments(store),
                list_profiles=ListProfiles(profiles),
                get_profile=GetProfile(profiles, facts),
                propose_facts=propose,
                list_facts=ListFacts(facts, profiles),
                run_checks=run_checks,
                list_alerts=list_alerts,
                describe_graph=DescribeGraph(graphs),
                query_graph=QueryGraph(graphs),
            )
        )
        tools_page = ToolsPage(mcp)
        graph_page = GraphPage(
            GraphPageUseCases(
                open_project=OpenProject(projects),
                view_graph=ViewGraph(graphs),
                query_graph=QueryGraph(graphs),
                list_facts=ListFacts(facts, profiles),
                get_fragments=GetFragments(store),
                read_project_profile=read_project_profile,
            )
        )
        return UiWorld(
            tmp_path,
            Shell(
                home,
                project_page,
                document_page,
                facts_page,
                alerts_page,
                tools_page,
                graph_page,
                ProfilePage(ReadProfileDetails(profiles, checks)),
            ),
            converter,
            store,
            clock,
            facts,
            propose,
            run_checks,
            alerts,
            graphs,
            ReviewFact(facts, clock, locks),
        )

    return make
