"""Use cases of the graph view of a project (spec: docs/specs/graph.md).

The graph is a projection of SQLite, rebuilt by the GraphStore when its source changed;
these use cases only read it.
"""

from factweave.application.reading import InvalidArgumentError
from factweave.domain.graph import (
    DEFAULT_ROWS,
    EXAMPLE_QUERIES,
    MAX_ROWS,
    GraphInfo,
    GraphResult,
    GraphSchema,
    GraphStore,
    GraphView,
    GraphViewFilter,
    NodeDetails,
    QueryLanguage,
    select_view,
)
from factweave.domain.projects import ProjectName


def parse_language(raw: str) -> QueryLanguage:
    try:
        return QueryLanguage(raw)
    except ValueError as error:
        allowed = ", ".join(language.value for language in QueryLanguage)
        raise InvalidArgumentError("language", f"must be one of {allowed}, got {raw!r}") from error


class QueryGraph:
    """Run a read-only Cypher or GQL query on the graph of a project. Raises
    InvalidArgumentError, GraphReadOnlyError, GraphQueryError or GraphRebuildError."""

    def __init__(self, graphs: GraphStore) -> None:
        self._graphs = graphs

    def execute(
        self,
        project: ProjectName,
        text: str,
        language: str = QueryLanguage.CYPHER.value,
        limit: int = DEFAULT_ROWS,
    ) -> GraphResult:
        parsed = parse_language(language)
        if not 1 <= limit <= MAX_ROWS:
            raise InvalidArgumentError("limit", f"must be between 1 and {MAX_ROWS}, got {limit}")
        if not text.strip():
            raise InvalidArgumentError("query", "must not be empty")
        return self._graphs.query(project, text, parsed, limit)


class DescribeGraph:
    """The labels and edge types of a project's graph, with example queries."""

    def __init__(self, graphs: GraphStore) -> None:
        self._graphs = graphs

    def execute(self, project: ProjectName) -> GraphSchema:
        schema = self._graphs.schema(project)
        return GraphSchema(schema.info, schema.labels, schema.edge_types, EXAMPLE_QUERIES)


class ViewGraph:
    """What the Graph page draws: the nodes and edges a filter keeps."""

    def __init__(self, graphs: GraphStore) -> None:
        self._graphs = graphs

    def execute(self, project: ProjectName, view_filter: GraphViewFilter) -> GraphView:
        return select_view(self._graphs.snapshot(project), view_filter)

    def details(self, project: ProjectName, key: str) -> NodeDetails | None:
        """A node of the graph with the alerts flagging it; None when it is not there."""
        return self._graphs.snapshot(project).details(key)

    def refresh(self, project: ProjectName) -> GraphInfo:
        """Rebuild the graph if its source changed; which graph is served."""
        return self._graphs.ensure_fresh(project)
