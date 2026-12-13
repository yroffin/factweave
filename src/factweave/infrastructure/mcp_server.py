"""MCP server of core: read-only tools on projects, documents, fragments and profiles.

Spec: docs/specs/mcp.md. Tools are stateless: every tool but projects_list takes the
project name (ADR 0005). They are sync: the SDK runs them in a worker thread, so
SQLite never blocks the event loop.
"""

from dataclasses import dataclass
from typing import Any

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import BaseModel, SerializerFunctionWrapHandler, model_serializer

from factweave.application.documents import ListDocuments, OpenProject
from factweave.application.profiles import GetProfile, ListProfiles
from factweave.application.projects import ListProjects
from factweave.application.reading import (
    DEFAULT_FRAGMENTS_PER_READ,
    DEFAULT_HITS_PER_SEARCH,
    MAX_FRAGMENTS_PER_GET,
    MAX_FRAGMENTS_PER_READ,
    MAX_HITS_PER_SEARCH,
    MAX_TEXT_PER_READ,
    FragmentView,
    GetFragments,
    InvalidArgumentError,
    OutlineDocument,
    ReadFragments,
    SearchFragments,
)
from factweave.domain.documents import (
    DocumentNotFoundError,
    FragmentFilter,
    FragmentNotFoundError,
)
from factweave.domain.profiles import Profile, ProfileNotFoundError
from factweave.domain.projects import ProjectName, ProjectNotFoundError

_READ_ONLY = ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False)


class DocumentOut(BaseModel):
    id: int
    file_name: str
    status: str
    fragment_count: int
    page_count: int
    error: str | None


class OutlineEntryOut(BaseModel):
    headings: list[str]
    first_page: int | None
    fragment_count: int


class FragmentOut(BaseModel):
    fragment_id: int
    position: int
    headings: list[str]
    pages: list[int]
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
    snippet: str


class SearchPageOut(BaseModel):
    hits: list[SearchHitOut]
    total: int
    next_offset: int | None


class FragmentSelectionOut(BaseModel):
    fragments: list[FragmentOut]
    remaining_ids: list[int]


def _fragment_out(fragment: FragmentView) -> FragmentOut:
    return FragmentOut(
        fragment_id=fragment.id,
        position=fragment.position,
        headings=list(fragment.headings),
        pages=list(fragment.pages),
        text=fragment.text,
        truncated=fragment.truncated,
    )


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
            )
            for entity in profile.entity_types
        ],
        relation_types=[
            RelationTypeOut(name=r.name, sources=list(r.sources), target=r.target)
            for r in profile.relation_types
        ],
        checks=[CheckOut(id=check.id, description=check.description) for check in profile.checks],
    )


@dataclass(frozen=True)
class McpUseCases:
    list_projects: ListProjects
    open_project: OpenProject
    list_documents: ListDocuments
    outline_document: OutlineDocument
    read_fragments: ReadFragments
    search_fragments: SearchFragments
    get_fragments: GetFragments
    list_profiles: ListProfiles
    get_profile: GetProfile


def create_mcp_server(use_cases: McpUseCases) -> MCPServer:
    server = MCPServer(
        "factweave",
        instructions=(
            "Read the documents of a factweave project: projects_list, then documents_list. "
            "Do not read whole documents: read document_outline first, then find where a "
            "subject is treated with fragments_search, then read only what you need with "
            "fragments_get (by fragment_id) or fragments_read on a section. Reading a whole "
            "document page by page is the last resort. profile_read tells what may be "
            "extracted. Facts must cite a fragment_id."
        ),
    )

    def open_project(project: str) -> ProjectName:
        try:
            return use_cases.open_project.execute(project)
        except ProjectNotFoundError as error:
            raise ToolError(str(error)) from error

    @server.tool(annotations=_READ_ONLY)
    def projects_list() -> list[str]:
        """List the project names, sorted."""
        return [str(name) for name in use_cases.list_projects.execute()]

    @server.tool(annotations=_READ_ONLY)
    def documents_list(project: str) -> list[DocumentOut]:
        """List the documents of a project in import order.

        status is importing, imported or failed; error says why a document failed.
        page_count is 0 for formats without pages.
        """
        return [
            DocumentOut(
                id=document.id,
                file_name=str(document.file_name),
                status=document.status.value,
                fragment_count=document.fragment_count,
                page_count=document.page_count,
                error=document.error,
            )
            for document in use_cases.list_documents.execute(open_project(project))
        ]

    @server.tool(annotations=_READ_ONLY)
    def document_outline(project: str, document_id: int) -> list[OutlineEntryOut]:
        """List the headings of a document, in order: one entry per distinct heading path.

        Read it first to know how the document is organised, then use fragments_search to
        find a subject, and a heading as the section of fragments_read.
        """
        name = open_project(project)
        try:
            entries = use_cases.outline_document.execute(name, document_id)
        except DocumentNotFoundError as error:
            raise ToolError(str(error)) from error
        return [
            OutlineEntryOut(
                headings=list(entry.headings),
                first_page=entry.first_page,
                fragment_count=entry.fragment_count,
            )
            for entry in entries
        ]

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
    def profile_read(name: str) -> ProfileOut:
        """Read a business profile: its extraction method, vocabularies, entity types
        with their attributes (type, required, vocab, many), relation types (sources,
        target) and checks.

        Follow every rule of `method` when you extract facts. An attribute with
        `many: true` may hold several values for one entity, one fact each; the others
        hold one value.

        Attribute types: string, text, int, bool, date (YYYY-MM-DD), datetime (ISO 8601
        with offset), money (number, unit from vocabulary tax_basis), percent (0-100),
        duration (number, unit from vocabulary duration_unit), enum (value from its
        vocab, case-sensitive), list_of_strings, url, email.
        """
        try:
            profile = use_cases.get_profile.execute(name)
        except ProfileNotFoundError as error:
            raise ToolError(str(error)) from error
        return _profile_out(profile)

    return server
