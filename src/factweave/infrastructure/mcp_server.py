"""MCP server of core: read-only tools on projects, documents and fragments.

Spec: docs/specs/mcp.md. Tools are stateless: every tool but projects_list takes the
project name (ADR 0005). They are sync: the SDK runs them in a worker thread, so
SQLite never blocks the event loop.
"""

from dataclasses import dataclass

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import BaseModel

from factweave.application.documents import ListDocuments, OpenProject
from factweave.application.projects import ListProjects
from factweave.application.reading import (
    DEFAULT_FRAGMENTS_PER_READ,
    MAX_FRAGMENTS_PER_READ,
    MAX_TEXT_PER_READ,
    InvalidArgumentError,
    OutlineDocument,
    ReadFragments,
)
from factweave.domain.documents import DocumentNotFoundError, FragmentFilter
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


@dataclass(frozen=True)
class McpUseCases:
    list_projects: ListProjects
    open_project: OpenProject
    list_documents: ListDocuments
    outline_document: OutlineDocument
    read_fragments: ReadFragments


def create_mcp_server(use_cases: McpUseCases) -> MCPServer:
    server = MCPServer(
        "factweave",
        instructions=(
            "Read the documents of a factweave project: projects_list, then documents_list, "
            "document_outline to find sections, and fragments_read to read fragments. "
            "Facts must cite a fragment_id."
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

        Use a heading as the section of fragments_read.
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
            "(truncated: true). Continue with offset=next_offset until it is null."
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
            fragments=[
                FragmentOut(
                    fragment_id=fragment.id,
                    position=fragment.position,
                    headings=list(fragment.headings),
                    pages=list(fragment.pages),
                    text=fragment.text,
                    truncated=fragment.truncated,
                )
                for fragment in result.fragments
            ],
            total=result.total,
            next_offset=result.next_offset,
        )

    return server
