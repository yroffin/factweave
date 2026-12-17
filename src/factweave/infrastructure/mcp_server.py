"""MCP server of core: tools reading projects, documents, fragments, profiles and facts,
and facts_propose, the only one that writes.

checks_run writes alerts only, never facts. graph_query runs read-only queries on the
graph projection of a project.

Spec: docs/specs/mcp.md. Tools are stateless: every tool working on a project takes its
name (ADR 0005). They are sync: the SDK runs them in a worker thread, so SQLite never
blocks the event loop.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any, TypedDict

from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import BaseModel, SerializerFunctionWrapHandler, model_serializer

from factweave.application.checks import (
    DEFAULT_ALERTS_PER_LIST,
    MAX_ALERTS_PER_LIST,
    ListAlerts,
    RunChecks,
    parse_severity,
)
from factweave.application.documents import ListDocuments, OpenProject
from factweave.application.facts import (
    DEFAULT_ENTITIES_PER_LIST,
    MAX_ENTITIES_PER_LIST,
    MAX_LINES_PER_PROPOSAL,
    ClientInfo,
    ListFacts,
    ProposeFacts,
    parse_status,
)
from factweave.application.graph import DescribeGraph, QueryGraph
from factweave.application.profiles import GetProfile, ListProfiles
from factweave.application.projects import ListProjectSummaries
from factweave.application.reading import (
    DEFAULT_FRAGMENTS_PER_READ,
    DEFAULT_HITS_PER_SEARCH,
    MAX_FRAGMENTS_PER_GET,
    MAX_FRAGMENTS_PER_READ,
    MAX_HITS_PER_SEARCH,
    MAX_OUTLINE_ENTRIES,
    MAX_TEXT_PER_READ,
    FragmentView,
    GetFragments,
    InvalidArgumentError,
    OutlineDocument,
    ReadFragments,
    SearchFragments,
)
from factweave.domain.checks import Alert, AlertFilter, AlertPage, SeverityCounts
from factweave.domain.documents import (
    CodeLocation,
    DocumentNotFoundError,
    FragmentFilter,
    FragmentNotFoundError,
)
from factweave.domain.facts import (
    AttributeFacts,
    EntityAttributes,
    EntityRef,
    FactFilter,
    ProfileMismatchError,
    ProfileVersionError,
    ProjectUnboundError,
    Proposal,
    ProposalRejectedError,
    ProposedEntity,
    ProposedFactLine,
    ProposedRelation,
)
from factweave.domain.graph import (
    DEFAULT_ROWS,
    MAX_ROWS,
    MAX_VALUE_LENGTH,
    GraphEdge,
    GraphNode,
    GraphQueryError,
    GraphRebuildError,
    GraphValue,
)
from factweave.domain.profiles import Profile, ProfileNotFoundError
from factweave.domain.projects import ProjectName, ProjectNotFoundError

_READ_ONLY = ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False)
_WRITES = ToolAnnotations(
    read_only_hint=False, destructive_hint=False, idempotent_hint=False, open_world_hint=False
)
_RUNS_CHECKS = ToolAnnotations(
    read_only_hint=False, destructive_hint=False, idempotent_hint=True, open_world_hint=False
)

type ValueIn = str | int | float | bool | list[str] | None
type EntityRefIn = str | int
"""A key declared in `entities` (string) or the id of an existing entity (integer)."""


class DocumentOut(BaseModel):
    id: int
    file_name: str
    status: str
    importer: str
    fragment_count: int
    page_count: int
    file_count: int | None
    error_count: int | None
    skipped_count: int | None
    error: str | None


class OutlineEntryOut(BaseModel):
    headings: list[str]
    first_page: int | None
    fragment_count: int


class OutlinePageOut(BaseModel):
    entries: list[OutlineEntryOut]
    total: int
    next_offset: int | None


class FragmentOut(BaseModel):
    fragment_id: int
    position: int
    headings: list[str]
    pages: list[int]
    language: str | None
    path: str | None
    line_start: int | None
    line_end: int | None
    text: str
    truncated: bool


class FragmentPageOut(BaseModel):
    fragments: list[FragmentOut]
    total: int
    next_offset: int | None


class SearchHitOut(BaseModel):
    fragment_id: int
    document_id: int
    file_name: str
    position: int
    headings: list[str]
    pages: list[int]
    language: str | None
    path: str | None
    line_start: int | None
    line_end: int | None
    snippet: str


class SearchPageOut(BaseModel):
    hits: list[SearchHitOut]
    total: int
    next_offset: int | None


class FragmentSelectionOut(BaseModel):
    fragments: list[FragmentOut]
    remaining_ids: list[int]


class _CodeFields(TypedDict):
    language: str | None
    path: str | None
    line_start: int | None
    line_end: int | None


def _code_fields(code: CodeLocation | None) -> _CodeFields:
    """Where a fragment of a code archive sits; null for a docling fragment."""
    if code is None:
        return {"language": None, "path": None, "line_start": None, "line_end": None}
    return {
        "language": code.language,
        "path": code.path,
        "line_start": code.line_start,
        "line_end": code.line_end,
    }


def _fragment_out(fragment: FragmentView) -> FragmentOut:
    return FragmentOut(
        fragment_id=fragment.id,
        position=fragment.position,
        headings=list(fragment.headings),
        pages=list(fragment.pages),
        **_code_fields(fragment.code),
        text=fragment.text,
        truncated=fragment.truncated,
    )


class ProjectOut(BaseModel):
    name: str
    profile: str | None
    """None while the project is bound to no profile."""
    profile_version: int | None


class ProfileSummaryOut(BaseModel):
    name: str
    description: str


class AttributeOut(BaseModel):
    name: str
    type: str
    required: bool
    vocab: str | None
    many: bool = False
    """Shown only when true: the entity may have several values, one fact each."""

    @model_serializer(mode="wrap")
    def _omit_single_valued(self, handler: SerializerFunctionWrapHandler) -> dict[str, Any]:
        data: dict[str, Any] = handler(self)
        if not self.many:
            data.pop("many", None)
        return data


class EntityTypeOut(BaseModel):
    name: str
    description: str | None
    attributes: list[AttributeOut]
    icon: str | None = None
    """Shown only when the profile names one: the icon the Graph page draws."""

    @model_serializer(mode="wrap")
    def _omit_missing_icon(self, handler: SerializerFunctionWrapHandler) -> dict[str, Any]:
        data: dict[str, Any] = handler(self)
        if self.icon is None:
            data.pop("icon", None)
        return data


class RelationTypeOut(BaseModel):
    name: str
    sources: list[str]
    target: str


class CheckOut(BaseModel):
    id: str
    description: str


class ProfileOut(BaseModel):
    method: list[str]
    name: str
    version: int
    description: str
    vocabularies: dict[str, list[str]]
    entity_types: list[EntityTypeOut]
    relation_types: list[RelationTypeOut]
    checks: list[CheckOut]


def _profile_out(profile: Profile) -> ProfileOut:
    return ProfileOut(
        method=list(profile.method),
        name=profile.name,
        version=profile.version,
        description=profile.description,
        vocabularies={vocab.name: list(vocab.values) for vocab in profile.vocabularies},
        entity_types=[
            EntityTypeOut(
                name=entity.name,
                description=entity.description,
                attributes=[
                    AttributeOut(
                        name=spec.name,
                        type=spec.kind.value,
                        required=spec.required,
                        vocab=spec.vocab,
                        many=spec.many,
                    )
                    for spec in entity.attributes
                ],
                icon=entity.icon,
            )
            for entity in profile.entity_types
        ],
        relation_types=[
            RelationTypeOut(name=r.name, sources=list(r.sources), target=r.target)
            for r in profile.relation_types
        ],
        checks=[CheckOut(id=check.id, description=check.description) for check in profile.checks],
    )


class EntityIn(BaseModel):
    key: str
    type: str
    label: str


class FactIn(BaseModel):
    entity: EntityRefIn
    attribute: str
    value: ValueIn = None
    unit: str | None = None
    fragment_id: int
    raw_text: str | None = None


class RelationIn(BaseModel):
    type: str
    source: EntityRefIn
    target: EntityRefIn
    fragment_id: int


class ProposalOut(BaseModel):
    run_id: int
    entity_ids: dict[str, int]
    """Key of each new entity -> its id, to cite it in later calls."""


class FactOut(BaseModel):
    fact_id: int
    fragment_id: int
    document: str
    """File name of the document holding the fragment."""
    raw_text: str | None
    status: str
    run_id: int
    reviewed_at: datetime | None
    """When a person last changed the status; null until then."""
    review_note: str | None
    """The reviewer's note (why a fact was rejected): learn from it in later runs."""


class ValueOut(BaseModel):
    value: ValueIn
    unit: str | None
    facts: list[FactOut]


class AttributeFactsOut(BaseModel):
    attribute: str
    agreement: str | None
    """single, confirmed, conflict or many; null when every fact is rejected."""
    values: list[ValueOut]


class RelationOut(BaseModel):
    relation_id: int
    type: str
    target_id: int
    fragment_id: int
    status: str
    run_id: int
    reviewed_at: datetime | None
    review_note: str | None


class EntityOut(BaseModel):
    id: int
    type: str
    label: str
    status: str
    run_id: int
    attributes: list[AttributeFactsOut]
    relations: list[RelationOut]


class EntityPageOut(BaseModel):
    entities: list[EntityOut]
    total: int
    next_offset: int | None


class AlertFactOut(BaseModel):
    fact_id: int
    entity_id: int
    attribute: str
    fragment_id: int
    document: str
    """File name of the document holding the fragment."""
    status: str


class AlertOut(BaseModel):
    alert_id: int
    check_id: str
    severity: str
    message: str
    facts: list[AlertFactOut]
    """The facts producing the alert; their fragments are its sources."""
    entity_ids: list[int]
    proposed_facts: int
    """How many of its facts are still proposed (not reviewed by a person)."""
    dismissed_at: datetime | None
    dismiss_note: str | None


class AlertPageOut(BaseModel):
    alerts: list[AlertOut]
    total: int
    next_offset: int | None


class SeverityCountsOut(BaseModel):
    error: int
    warning: int
    info: int
    dismissed: int


class ChecksRunOut(BaseModel):
    checks: list[str]
    """The checks that ran, in profile order."""
    skipped: list[str]
    """The checks of the profile core does not implement, in profile order."""
    counts: SeverityCountsOut
    """Open alerts by severity, and dismissed alerts."""
    alerts: list[AlertOut]
    total: int
    next_offset: int | None


def _alert_out(alert: Alert) -> AlertOut:
    return AlertOut(
        alert_id=alert.id,
        check_id=alert.check_id,
        severity=alert.severity.value,
        message=alert.message,
        facts=[
            AlertFactOut(
                fact_id=fact.fact_id,
                entity_id=fact.entity_id,
                attribute=fact.attribute,
                fragment_id=fact.fragment_id,
                document=fact.document_name,
                status=fact.status.value,
            )
            for fact in alert.facts
        ],
        entity_ids=list(alert.entity_ids),
        proposed_facts=alert.proposed_count,
        dismissed_at=alert.dismissed_at,
        dismiss_note=alert.dismiss_note,
    )


def _counts_out(counts: SeverityCounts) -> SeverityCountsOut:
    return SeverityCountsOut(
        error=counts.error, warning=counts.warning, info=counts.info, dismissed=counts.dismissed
    )


def _alert_page_out(page: AlertPage) -> AlertPageOut:
    return AlertPageOut(
        alerts=[_alert_out(alert) for alert in page.alerts],
        total=page.total,
        next_offset=page.next_offset,
    )


class GraphLabelOut(BaseModel):
    label: str
    count: int
    properties: list[str]


class GraphEdgeTypeOut(BaseModel):
    type: str
    count: int


class GraphExampleOut(BaseModel):
    title: str
    query: str


class GraphSchemaOut(BaseModel):
    built_at: datetime
    source_version: int
    nodes: int
    edges: int
    labels: list[GraphLabelOut]
    edge_types: list[GraphEdgeTypeOut]
    examples: list[GraphExampleOut]


class GraphQueryOut(BaseModel):
    columns: list[str]
    rows: list[list[Any]]
    truncated: bool


def _graph_json(value: GraphValue) -> Any:  # noqa: ANN401
    """A result value as JSON: a node as {key, labels, key properties}, an edge as
    {type, source, target, key properties} (source and target are node keys)."""
    if isinstance(value, GraphNode):
        properties = {name: _graph_json(item) for name, item in value.properties.items()}
        return {"key": value.key, "labels": list(value.labels), **properties}
    if isinstance(value, GraphEdge):
        properties = {name: _graph_json(item) for name, item in value.properties.items()}
        return {"type": value.type, "source": value.source, "target": value.target, **properties}
    if isinstance(value, list):
        return [_graph_json(item) for item in value]
    if isinstance(value, Mapping):
        return {name: _graph_json(item) for name, item in value.items()}
    return value


def _ref(raw: EntityRefIn) -> EntityRef:
    return EntityRef(key=raw) if isinstance(raw, str) else EntityRef(entity_id=raw)


def _proposal(
    entities: list[EntityIn], facts: list[FactIn], relations: list[RelationIn]
) -> Proposal:
    return Proposal(
        entities=tuple(ProposedEntity(e.key, e.type, e.label) for e in entities),
        facts=tuple(
            ProposedFactLine(
                entity=_ref(f.entity),
                attribute=f.attribute,
                value=f.value,
                fragment_id=f.fragment_id,
                unit=f.unit,
                raw_text=f.raw_text,
            )
            for f in facts
        ),
        relations=tuple(
            ProposedRelation(r.type, _ref(r.source), _ref(r.target), r.fragment_id)
            for r in relations
        ),
    )


def _client_info(ctx: Context) -> ClientInfo:
    """The client's name and version, when it sent them."""
    params = ctx.session.client_params
    if params is None:
        return ClientInfo()
    return ClientInfo(params.client_info.name, params.client_info.version)


def _attribute_out(group: AttributeFacts) -> AttributeFactsOut:
    return AttributeFactsOut(
        attribute=group.attribute,
        agreement=None if group.agreement is None else group.agreement.value,
        values=[
            ValueOut(
                value=value.value,
                unit=value.unit,
                facts=[
                    FactOut(
                        fact_id=fact.id,
                        fragment_id=fact.fragment_id,
                        document=fact.document_name,
                        raw_text=fact.raw_text,
                        status=fact.status.value,
                        run_id=fact.run_id,
                        reviewed_at=fact.reviewed_at,
                        review_note=fact.review_note,
                    )
                    for fact in value.facts
                ],
            )
            for value in group.values
        ],
    )


def _entity_out(item: EntityAttributes) -> EntityOut:
    return EntityOut(
        id=item.entity.id,
        type=item.entity.type,
        label=item.entity.label,
        status=item.entity.status.value,
        run_id=item.entity.run_id,
        attributes=[_attribute_out(group) for group in item.attributes],
        relations=[
            RelationOut(
                relation_id=relation.id,
                type=relation.type,
                target_id=relation.target_id,
                fragment_id=relation.fragment_id,
                status=relation.status.value,
                run_id=relation.run_id,
                reviewed_at=relation.reviewed_at,
                review_note=relation.review_note,
            )
            for relation in item.relations
        ],
    )


@dataclass(frozen=True)
class McpUseCases:
    list_projects: ListProjectSummaries
    open_project: OpenProject
    list_documents: ListDocuments
    outline_document: OutlineDocument
    read_fragments: ReadFragments
    search_fragments: SearchFragments
    get_fragments: GetFragments
    list_profiles: ListProfiles
    get_profile: GetProfile
    propose_facts: ProposeFacts
    list_facts: ListFacts
    run_checks: RunChecks
    list_alerts: ListAlerts
    describe_graph: DescribeGraph
    query_graph: QueryGraph


def create_mcp_server(use_cases: McpUseCases) -> MCPServer:
    server = MCPServer(
        "factweave",
        instructions=(
            "Start with projects_list, then profile_read(project=...) to know what may be "
            "extracted from that project and how. "
            "Read the documents of a factweave project with documents_list. "
            "Do not read whole documents: read document_outline first, then find where a "
            "subject is treated with fragments_search, then read only what you need with "
            "fragments_get (by fragment_id) or fragments_read on a section. Reading a whole "
            "document page by page is the last resort. "
            "Store what you extract with facts_propose: every fact cites a "
            "fragment_id. Call facts_list first to see what is already stored."
        ),
        # No subscriptions/listen: the tools never change and nothing is pushed to
        # clients. A listen stream stays open until the client leaves, and uvicorn waits
        # for it on shutdown and on every --reload.
        subscriptions=False,
    )

    def open_project(project: str) -> ProjectName:
        try:
            return use_cases.open_project.execute(project)
        except ProjectNotFoundError as error:
            raise ToolError(str(error)) from error

    @server.tool(annotations=_READ_ONLY)
    def projects_list() -> list[ProjectOut]:
        """List the projects, sorted by name, each with the profile it uses (profile and
        profile_version; null when none is chosen yet). Then call
        profile_read(project=...) to know what may be extracted from a project."""
        return [
            ProjectOut(
                name=str(summary.name),
                profile=None if summary.profile is None else summary.profile.name,
                profile_version=None if summary.profile is None else summary.profile.version,
            )
            for summary in use_cases.list_projects.execute()
        ]

    @server.tool(annotations=_READ_ONLY)
    def documents_list(project: str) -> list[DocumentOut]:
        """List the documents of a project in import order.

        status is importing, imported or failed; error says why a document failed.
        page_count is 0 for formats without pages. importer is docling (documents) or
        code (a code archive: one document, its fragments give a file path and lines;
        file_count, error_count and skipped_count say what the archive held, null
        otherwise).
        """
        return [
            DocumentOut(
                id=document.id,
                file_name=str(document.file_name),
                status=document.status.value,
                importer=document.importer.value,
                fragment_count=document.fragment_count,
                page_count=document.page_count,
                file_count=None if document.archive is None else document.archive.file_count,
                error_count=None if document.archive is None else document.archive.error_count,
                skipped_count=(
                    None if document.archive is None else document.archive.skipped_count
                ),
                error=document.error,
            )
            for document in use_cases.list_documents.execute(open_project(project))
        ]

    @server.tool(
        annotations=_READ_ONLY,
        description=(
            "List the headings of a document, in order: one entry per distinct heading "
            "path. For a code archive, a heading path is a file, then its classes and "
            "functions. Read it first to know how the document is organised, then use "
            "fragments_search to find a subject, and a heading as the section of "
            f"fragments_read. limit: 1 to {MAX_OUTLINE_ENTRIES}, default "
            f"{MAX_OUTLINE_ENTRIES}; total counts every entry; continue with "
            "offset=next_offset until it is null."
        ),
    )
    def document_outline(
        project: str, document_id: int, offset: int = 0, limit: int = MAX_OUTLINE_ENTRIES
    ) -> OutlinePageOut:
        name = open_project(project)
        try:
            page = use_cases.outline_document.page(name, document_id, offset, limit)
        except (DocumentNotFoundError, InvalidArgumentError) as error:
            raise ToolError(str(error)) from error
        return OutlinePageOut(
            entries=[
                OutlineEntryOut(
                    headings=list(entry.headings),
                    first_page=entry.first_page,
                    fragment_count=entry.fragment_count,
                )
                for entry in page.entries
            ],
            total=page.total,
            next_offset=page.next_offset,
        )

    @server.tool(
        annotations=_READ_ONLY,
        description=(
            "Read the fragments of a document, in order. Filters: page (fragments on that "
            "page) and section (fragments whose heading path contains that exact heading). "
            f"limit: 1 to {MAX_FRAGMENTS_PER_READ}, default {DEFAULT_FRAGMENTS_PER_READ}. "
            f"One response holds at most {MAX_TEXT_PER_READ} characters of text: it may "
            "return fewer fragments than limit, and a longer fragment is cut "
            "(truncated: true). Continue with offset=next_offset until it is null. "
            "Prefer document_outline, fragments_search and fragments_get: read a section, "
            "not a whole document page by page, unless nothing else works."
        ),
    )
    def fragments_read(
        project: str,
        document_id: int,
        page: int | None = None,
        section: str | None = None,
        offset: int = 0,
        limit: int = DEFAULT_FRAGMENTS_PER_READ,
    ) -> FragmentPageOut:
        name = open_project(project)
        try:
            result = use_cases.read_fragments.execute(
                name, document_id, FragmentFilter(page=page, section=section), offset, limit
            )
        except (DocumentNotFoundError, InvalidArgumentError) as error:
            raise ToolError(str(error)) from error
        return FragmentPageOut(
            fragments=[_fragment_out(fragment) for fragment in result.fragments],
            total=result.total,
            next_offset=result.next_offset,
        )

    @server.tool(
        annotations=_READ_ONLY,
        description=(
            "Search the fragments of a project, or of one document (document_id), to find "
            "where a subject is treated without reading everything. Returns hits, best "
            "first: fragment_id, document, position, headings, pages and a snippet (at most "
            "300 characters, matches in [ ], … where cut); then read the fragments you need "
            "with fragments_get, or their section with fragments_read. Query syntax: all "
            'words are required, in any order; "two words" is a phrase; a word ending with '
            "* is a prefix (pénalit* finds pénalités); OR between two words or phrases "
            "(lycée OR gendarmerie); case and accents are ignored (delai finds délai); any "
            "other character separates words. "
            f"limit: 1 to {MAX_HITS_PER_SEARCH}, default {DEFAULT_HITS_PER_SEARCH}; "
            "total counts every hit; continue with offset=next_offset until it is null."
        ),
    )
    def fragments_search(
        project: str,
        query: str,
        document_id: int | None = None,
        offset: int = 0,
        limit: int = DEFAULT_HITS_PER_SEARCH,
    ) -> SearchPageOut:
        name = open_project(project)
        try:
            result = use_cases.search_fragments.execute(name, query, document_id, offset, limit)
        except (DocumentNotFoundError, InvalidArgumentError) as error:
            raise ToolError(str(error)) from error
        return SearchPageOut(
            hits=[
                SearchHitOut(
                    fragment_id=hit.fragment_id,
                    document_id=hit.document_id,
                    file_name=str(hit.file_name),
                    position=hit.position,
                    headings=list(hit.headings),
                    pages=list(hit.pages),
                    **_code_fields(hit.code),
                    snippet=hit.snippet,
                )
                for hit in result.hits
            ],
            total=result.total,
            next_offset=result.next_offset,
        )

    @server.tool(
        annotations=_READ_ONLY,
        description=(
            f"Read fragments by their fragment_id (1 to {MAX_FRAGMENTS_PER_GET} ids, from "
            "fragments_search or a fact), in the order asked, with the same fields as "
            f"fragments_read. One response holds at most {MAX_TEXT_PER_READ} characters of "
            "text: the ids left out are listed in remaining_ids, ask them again; a longer "
            "fragment is returned alone and cut (truncated: true). An unknown id fails and "
            "returns nothing."
        ),
    )
    def fragments_get(project: str, fragment_ids: list[int]) -> FragmentSelectionOut:
        name = open_project(project)
        try:
            result = use_cases.get_fragments.execute(name, fragment_ids)
        except (FragmentNotFoundError, InvalidArgumentError) as error:
            raise ToolError(str(error)) from error
        return FragmentSelectionOut(
            fragments=[_fragment_out(fragment) for fragment in result.fragments],
            remaining_ids=result.remaining_ids,
        )

    @server.tool(annotations=_READ_ONLY)
    def profiles_list() -> list[ProfileSummaryOut]:
        """List the business profiles (what may be extracted), sorted by name."""
        return [
            ProfileSummaryOut(name=summary.name, description=summary.description)
            for summary in use_cases.list_profiles.execute()
        ]

    @server.tool(annotations=_READ_ONLY)
    def profile_read(name: str | None = None, project: str | None = None) -> ProfileOut:
        """Read a business profile: its extraction method, vocabularies, entity types
        with their attributes (type, required, vocab, many), relation types (sources,
        target) and checks.

        Give exactly one of `name` (a profile of profiles_list) or `project` (the
        profile that project uses): start with projects_list, then
        profile_read(project=...).

        Follow every rule of `method` when you extract facts. An attribute with
        `many: true` may hold several values for one entity, one fact each; the others
        hold one value, with one fact per fragment stating it.

        Attribute types: string, text, int, bool, date (YYYY-MM-DD), datetime (ISO 8601
        with offset), money (number, unit from vocabulary tax_basis), percent (0-100),
        duration (number, unit from vocabulary duration_unit), enum (value from its
        vocab, case-sensitive), list_of_strings, url, email.
        """
        if (name is None) == (project is None):
            raise ToolError("Give exactly one of name and project")
        try:
            if name is not None:
                profile = use_cases.get_profile.execute(name)
            else:
                assert project is not None  # exactly one of them is given
                profile = use_cases.get_profile.of_project(open_project(project))
        except (ProfileNotFoundError, ProjectUnboundError) as error:
            raise ToolError(str(error)) from error
        return _profile_out(profile)

    @server.tool(
        annotations=_WRITES,
        description=(
            "Store extracted facts as proposed (a human validates them later in the app). "
            "Read profile_read(project=...) first and follow its method. "
            "profile is optional: the project's profile is used; when given, it must be "
            "the project's profile. "
            "entities: [{key, type, label}], key is yours, local to this call (e.g. "
            "'crit:C1'), type an entity type of the profile. "
            "facts: [{entity, attribute, value, unit?, fragment_id, raw_text?}], one "
            "attribute value each; entity is a key of entities or the id (integer) of an "
            "entity already stored (facts_list); unit only for money (tax_basis) and "
            "duration (duration_unit); raw_text the wording found in the fragment. "
            "relations: [{type, source, target, fragment_id}], source and target like "
            "entity. Every fact and relation cites the fragment_id it comes from. A new "
            "entity needs a fact for each required attribute. An attribute without "
            "many: true takes one fact per fragment: when a value is stated in several "
            "places, write one fact per place, each citing its own fragment. "
            f"At most {MAX_LINES_PER_PROPOSAL} lines in all per call. All or nothing: on "
            "any error nothing is written and every faulty line is listed "
            "(facts[3].value: ...); fix them and call again. A project without a profile "
            "is bound to the profile given by its first write. Returns run_id and the id "
            "of each new entity by key."
        ),
    )
    def facts_propose(
        project: str,
        ctx: Context,
        profile: str | None = None,
        entities: list[EntityIn] | None = None,
        facts: list[FactIn] | None = None,
        relations: list[RelationIn] | None = None,
        note: str | None = None,
    ) -> ProposalOut:
        name = open_project(project)
        try:
            result = use_cases.propose_facts.execute(
                name,
                profile,
                _proposal(entities or [], facts or [], relations or []),
                _client_info(ctx),
                note,
            )
        except (
            ProfileNotFoundError,
            ProjectUnboundError,
            ProfileMismatchError,
            ProfileVersionError,
            ProposalRejectedError,
            InvalidArgumentError,
        ) as error:
            raise ToolError(str(error)) from error
        return ProposalOut(run_id=result.run_id, entity_ids=dict(result.entity_ids))

    @server.tool(
        annotations=_READ_ONLY,
        description=(
            "List the entities stored in a project, in id order, with their facts and the "
            "relations they are the source of; check it before facts_propose to avoid "
            "duplicates and to reuse entity ids. Facts are grouped by attribute, then by "
            "value, each value with its facts (fragment_id, document); agreement counts the "
            "facts not rejected: single (one fact), confirmed (several facts, one value), "
            "conflict (several values), many (attribute with many: true), null (all "
            "rejected). status is changed only by a person in the app, never over MCP: "
            "read review_note on rejected facts and relations to avoid the same mistakes. "
            "Filters: entity_type keeps entities of "
            "that type; attribute and status (proposed, validated, rejected) keep only the "
            "matching facts (status the relations too) and the entities having one. "
            f"limit: 1 to {MAX_ENTITIES_PER_LIST} entities, default "
            f"{DEFAULT_ENTITIES_PER_LIST}; total counts the matching entities; continue "
            "with offset=next_offset until it is null."
        ),
    )
    def facts_list(
        project: str,
        entity_type: str | None = None,
        attribute: str | None = None,
        status: str | None = None,
        offset: int = 0,
        limit: int = DEFAULT_ENTITIES_PER_LIST,
    ) -> EntityPageOut:
        name = open_project(project)
        try:
            fact_filter = FactFilter(entity_type, attribute, parse_status(status))
            page = use_cases.list_facts.execute(name, fact_filter, offset, limit)
        except InvalidArgumentError as error:
            raise ToolError(str(error)) from error
        return EntityPageOut(
            entities=[_entity_out(item) for item in page.entities],
            total=page.total,
            next_offset=page.next_offset,
        )

    @server.tool(
        annotations=_RUNS_CHECKS,
        description=(
            "Run the deterministic checks of the project's profile (profile_read lists "
            "them) on the stored facts and relations that are not rejected: they compare "
            "entities (criteria weights, mission elements of one code across documents, "
            "deadlines...) without asking an AI. Writes alerts only, never facts; same "
            "facts, same alerts. Returns the checks run, the checks skipped because core "
            "does not implement them, counts (open alerts by severity, "
            "and dismissed ones) and the first open alerts, most severe first: each with "
            "its message, the facts producing it (fact_id, fragment_id, document) and "
            "proposed_facts (how many are not reviewed yet). Continue with alerts_list "
            "offset=next_offset. When you judge an alert real, record it as an issue with "
            "facts_propose, one evidence fact per fragment. Dismissing an alert is done by "
            "a person in the app."
        ),
    )
    def checks_run(project: str) -> ChecksRunOut:
        name = open_project(project)
        try:
            result = use_cases.run_checks.execute(name)
        except ProfileNotFoundError as error:
            raise ToolError(str(error)) from error
        page = _alert_page_out(result.page)
        return ChecksRunOut(
            checks=list(result.check_ids),
            skipped=list(result.skipped),
            counts=_counts_out(result.counts),
            alerts=page.alerts,
            total=page.total,
            next_offset=page.next_offset,
        )

    @server.tool(
        annotations=_READ_ONLY,
        description=(
            "List the alerts of the last checks_run, most severe first (error, warning, "
            "info), then by id. Filters: severity (info, warning, error), check_id; "
            "include_dismissed also lists the alerts a person dismissed (dismissed_at, "
            f"dismiss_note). limit: 1 to {MAX_ALERTS_PER_LIST}, default "
            f"{DEFAULT_ALERTS_PER_LIST}; total counts the matching alerts; continue with "
            "offset=next_offset until it is null."
        ),
    )
    def alerts_list(
        project: str,
        severity: str | None = None,
        check_id: str | None = None,
        include_dismissed: bool = False,
        offset: int = 0,
        limit: int = DEFAULT_ALERTS_PER_LIST,
    ) -> AlertPageOut:
        name = open_project(project)
        try:
            alert_filter = AlertFilter(parse_severity(severity), check_id, include_dismissed)
            page = use_cases.list_alerts.execute(name, alert_filter, offset, limit)
        except InvalidArgumentError as error:
            raise ToolError(str(error)) from error
        return _alert_page_out(page)

    @server.tool(
        annotations=_READ_ONLY,
        description=(
            "Describe the graph of a project, to write graph_query queries: node labels "
            "with their counts and property names, edge types with their counts, and "
            "example Cypher queries on this schema. The graph is a read-only projection "
            "of the stored data, rebuilt when it changed: one node per entity that is not "
            "rejected, labelled Entity and its type (e.g. :mission_element), with "
            "entity_id, label, type, status and one property per attribute of its facts "
            "not rejected (a list and <attribute>_conflict: true when they disagree, a "
            "list for a many attribute, <attribute>_unit for money and durations; an "
            "attribute named label, type, status or entity_id is attr_<name>); Document "
            "(document_id, file_name); Fragment (fragment_id, position, pages, headings, "
            "excerpt), only the cited ones; Alert (alert_id, check_id, severity, message), "
            "open ones only. Edges: each relation with its profile type (fragment_id, "
            "status); (Entity)-[:SOURCED_FROM {attribute, fact_id, status}]->(Fragment); "
            "(Fragment)-[:PART_OF]->(Document); (Alert)-[:FLAGS]->(Entity)."
        ),
    )
    def graph_schema(project: str) -> GraphSchemaOut:
        name = open_project(project)
        try:
            schema = use_cases.describe_graph.execute(name)
        except GraphRebuildError as error:
            raise ToolError(str(error)) from error
        return GraphSchemaOut(
            built_at=schema.info.built_at,
            source_version=schema.info.source_version,
            nodes=schema.info.nodes,
            edges=schema.info.edges,
            labels=[
                GraphLabelOut(
                    label=label.label, count=label.count, properties=list(label.properties)
                )
                for label in schema.labels
            ],
            edge_types=[
                GraphEdgeTypeOut(type=edge.type, count=edge.count) for edge in schema.edge_types
            ],
            examples=[
                GraphExampleOut(title=example.title, query=example.query)
                for example in schema.examples
            ],
        )

    @server.tool(
        annotations=_READ_ONLY,
        description=(
            "Run a read-only query on the graph of a project (graph_schema describes it "
            "and gives examples): one pattern instead of several lookups, e.g. which "
            "criteria evaluate which documents, which mission elements disagree, which "
            "fragments support an entity. language: cypher (default) or gql. "
            f"limit: 1 to {MAX_ROWS} rows, default {DEFAULT_ROWS}; truncated: true when "
            "more rows were left out (add filters or aggregate). A node comes back as "
            "{key, labels, key properties}, an edge as {type, source, target, key "
            "properties}: return properties (n.code) to see the others. Strings longer "
            f"than {MAX_VALUE_LENGTH} characters are cut. Writes and access outside the "
            "graph are refused; errors give the engine's message. Facts are written "
            "with facts_propose, never through the graph."
        ),
    )
    def graph_query(
        project: str, query: str, language: str = "cypher", limit: int = DEFAULT_ROWS
    ) -> GraphQueryOut:
        name = open_project(project)
        try:
            result = use_cases.query_graph.execute(name, query, language, limit)
        except (InvalidArgumentError, GraphQueryError, GraphRebuildError) as error:
            raise ToolError(str(error)) from error
        return GraphQueryOut(
            columns=list(result.columns),
            rows=[[_graph_json(value) for value in row] for row in result.rows],
            truncated=result.truncated,
        )

    return server
