"""Composition root: wires infrastructure into use cases and builds the app.

Run with: uvicorn factweave.main:build_app --factory --host 0.0.0.0 --port 9000
"""

from fastapi import FastAPI

from factweave.application.checks import DismissAlert, ListAlerts, RunChecks
from factweave.application.docling import ReadDoclingItems, ReadDoclingJson
from factweave.application.documents import (
    DeleteDocument,
    GetDocument,
    ImportDocument,
    ListDocuments,
    MarkInterruptedImports,
    OpenProject,
    ReadProjectCodeSources,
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
    PurgeDeletedProjects,
    ReadProjectProfile,
    ReadProjectStatus,
)
from factweave.application.reading import (
    GetFragments,
    LocateFragment,
    OutlineDocument,
    ReadFragments,
    ReadFragmentSources,
    SearchFragments,
)
from factweave.application.review import (
    ResolveConflict,
    ReviewEntity,
    ReviewFact,
    ReviewRelation,
)
from factweave.infrastructure.code_ingest_client import CodeIngestCutter
from factweave.infrastructure.docling_serve import DoclingServeConverter
from factweave.infrastructure.filesystem_documents import FileSystemDocumentFiles, SystemClock
from factweave.infrastructure.filesystem_projects import FileSystemProjectRepository
from factweave.infrastructure.grafeo_graph import GrafeoGraphStore
from factweave.infrastructure.mcp_server import McpUseCases, create_mcp_server
from factweave.infrastructure.settings import Settings
from factweave.infrastructure.sqlite_alerts import SqliteAlertStore
from factweave.infrastructure.sqlite_checks import SqliteCheckRunner, warn_unimplemented_checks
from factweave.infrastructure.sqlite_documents import SqliteDocumentStore
from factweave.infrastructure.sqlite_facts import SqliteFactStore
from factweave.infrastructure.web.alerts_page import AlertsPage, AlertsPageUseCases
from factweave.infrastructure.web.app import Shell, create_app
from factweave.infrastructure.web.document_page import DocumentPage, DocumentPageUseCases
from factweave.infrastructure.web.documents_page import DocumentsPage, DocumentsPageUseCases
from factweave.infrastructure.web.facts_page import FactsPage, FactsPageUseCases
from factweave.infrastructure.web.graph_page import GraphPage, GraphPageUseCases
from factweave.infrastructure.web.home_page import HomePage
from factweave.infrastructure.web.overview_page import OverviewPage, OverviewPageUseCases
from factweave.infrastructure.web.profile_page import ProfilePage
from factweave.infrastructure.web.project_header import ProjectHeader, ProjectHeaderUseCases
from factweave.infrastructure.web.tools_page import ToolsPage
from factweave.infrastructure.word_normalization import WordNormalizingConverter
from factweave.infrastructure.yaml_profiles import YamlProfileRepository


def build_app() -> FastAPI:
    settings = Settings()
    profiles = YamlProfileRepository(settings.profiles_dir)  # a broken profile stops core
    projects = FileSystemProjectRepository(settings.projects_dir)
    store = SqliteDocumentStore(settings.projects_dir)
    facts = SqliteFactStore(settings.projects_dir)
    files = FileSystemDocumentFiles(settings.projects_dir)
    converter = WordNormalizingConverter(
        DoclingServeConverter(settings.ingest_url, timeout_minutes=settings.import_timeout_min)
    )
    code_cutter = CodeIngestCutter(  # code archives (ADR 0013)
        settings.code_ingest_url,
        max_files=settings.max_archive_files,
        max_mb=settings.max_archive_mb,
        timeout_minutes=settings.import_timeout_min,
    )
    code_sources = ReadProjectCodeSources(facts, profiles)
    board = ImportProgressBoard(SystemClock())  # where running imports stand

    locks = ProjectLocks()  # one per core: uploads, re-imports and deletions take it
    read_project_profile = ReadProjectProfile(facts)
    checks = SqliteCheckRunner(settings.projects_dir)
    alerts = SqliteAlertStore(settings.projects_dir)
    run_checks = RunChecks(profiles, facts, checks, alerts, SystemClock(), locks)
    list_alerts = ListAlerts(alerts)
    read_project_status = ReadProjectStatus(store, facts, alerts)
    graphs = GrafeoGraphStore(settings.projects_dir, profiles, SystemClock())  # ADR 0010
    home_page = HomePage(
        ListProjects(projects),
        CreateProject(projects, profiles, facts),
        ListProfiles(profiles),
        read_project_status,
        read_project_profile,
    )
    header = ProjectHeader(
        ProjectHeaderUseCases(
            read_project_status=read_project_status,
            read_project_profile=read_project_profile,
            choose_profile=ChooseProfile(profiles, facts, locks),
            list_profiles=ListProfiles(profiles),
            delete_project=DeleteProject(projects, store, locks, graphs),
        )
    )
    overview_page = OverviewPage(
        OverviewPageUseCases(
            open_project=OpenProject(projects),
            read_project_status=read_project_status,
            run_checks=run_checks,
        ),
        header,
    )
    documents_page = DocumentsPage(
        DocumentsPageUseCases(
            open_project=OpenProject(projects),
            list_documents=ListDocuments(store),
            upload_document=UploadDocument(
                projects, store, files, SystemClock(), settings.max_upload_mb, locks, code_sources
            ),
            import_document=ImportDocument(
                store, files, converter, board, code_cutter, code_sources
            ),
            reimport_document=ReimportDocument(store, locks),
            delete_document=DeleteDocument(store, files, locks),
            import_progress=board,
            read_code_sources=code_sources,
        ),
        header,
        settings.max_upload_mb,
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
        ),
        header,
    )
    facts_page = FactsPage(
        FactsPageUseCases(
            open_project=OpenProject(projects),
            list_facts=ListFacts(facts, profiles),
            read_overview=ReadFactsOverview(facts, profiles),
            review_fact=ReviewFact(facts, SystemClock(), locks),
            resolve_conflict=ResolveConflict(facts, profiles, SystemClock(), locks),
            review_entity=ReviewEntity(facts, SystemClock(), locks),
            review_relation=ReviewRelation(facts, SystemClock(), locks),
            get_fragments=GetFragments(store),
            read_fragment_sources=ReadFragmentSources(store),
            list_documents=ListDocuments(store),
            run_checks=run_checks,
            list_alerts=list_alerts,
            read_project_status=read_project_status,
        ),
        header,
    )
    alerts_page = AlertsPage(
        AlertsPageUseCases(
            open_project=OpenProject(projects),
            run_checks=run_checks,
            list_alerts=list_alerts,
            dismiss_alert=DismissAlert(alerts, SystemClock(), locks),
            get_fragments=GetFragments(store),
        ),
        header,
    )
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
            propose_facts=ProposeFacts(profiles, facts, SystemClock(), locks),
            list_facts=ListFacts(facts, profiles),
            run_checks=run_checks,
            list_alerts=list_alerts,
            describe_graph=DescribeGraph(graphs),
            query_graph=QueryGraph(graphs),
        )
    )
    graph_page = GraphPage(
        GraphPageUseCases(
            open_project=OpenProject(projects),
            view_graph=ViewGraph(graphs),
            query_graph=QueryGraph(graphs),
            list_facts=ListFacts(facts, profiles),
            get_fragments=GetFragments(store),
            get_profile=GetProfile(profiles, facts),
        ),
        header,
    )
    tools_page = ToolsPage(mcp)
    profile_page = ProfilePage(ReadProfileDetails(profiles, checks))

    def on_startup() -> None:
        PurgeDeletedProjects(projects).execute()
        MarkInterruptedImports(projects, store).execute()
        warn_unimplemented_checks(profiles, checks)

    return create_app(
        Shell(
            home_page,
            overview_page,
            documents_page,
            document_page,
            facts_page,
            alerts_page,
            tools_page,
            graph_page,
            profile_page,
        ),
        mcp,
        on_startup=on_startup,
        on_shutdown=graphs.close_all,
    )
