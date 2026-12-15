"""Graph use cases with a fake graph store (spec: graph.md)."""

from datetime import UTC, datetime

import pytest
from fakes import InMemoryDocumentStore, InMemoryProjectRepository

from factweave.application.graph import DescribeGraph, QueryGraph, ViewGraph
from factweave.application.projects import DeleteProject
from factweave.application.reading import InvalidArgumentError
from factweave.domain.graph import (
    EXAMPLE_QUERIES,
    GraphInfo,
    GraphNode,
    GraphResult,
    GraphSchema,
    GraphSnapshot,
    GraphViewFilter,
    QueryLanguage,
)
from factweave.domain.projects import ProjectName

DEMO = ProjectName("demo")
INFO = GraphInfo(datetime(2026, 12, 15, tzinfo=UTC), 1, 1, 0)


class FakeGraphStore:
    def __init__(self) -> None:
        self.queries: list[tuple[str, QueryLanguage, int]] = []
        self.closed: list[ProjectName] = []
        node = GraphNode("entity:1", ("Entity", "issue"), {"type": "issue", "status": "proposed"})
        self.graph = GraphSnapshot(INFO, [node], [])

    def ensure_fresh(self, project: ProjectName) -> GraphInfo:
        return INFO

    def query(
        self, project: ProjectName, text: str, language: QueryLanguage, limit: int
    ) -> GraphResult:
        self.queries.append((text, language, limit))
        return GraphResult(("n",), [(1,)], False)

    def schema(self, project: ProjectName) -> GraphSchema:
        return self.graph.schema()

    def snapshot(self, project: ProjectName) -> GraphSnapshot:
        return self.graph

    def close(self, project: ProjectName) -> None:
        self.closed.append(project)


def test_query_checks_its_arguments() -> None:
    graphs = FakeGraphStore()
    query = QueryGraph(graphs)
    assert query.execute(DEMO, "RETURN 1").rows == [(1,)]
    query.execute(DEMO, "MATCH (n) RETURN n", "gql", 500)
    assert graphs.queries == [
        ("RETURN 1", QueryLanguage.CYPHER, 100),
        ("MATCH (n) RETURN n", QueryLanguage.GQL, 500),
    ]
    with pytest.raises(InvalidArgumentError, match="limit: must be between 1 and 500, got 0"):
        query.execute(DEMO, "RETURN 1", limit=0)
    with pytest.raises(InvalidArgumentError, match="limit"):
        query.execute(DEMO, "RETURN 1", limit=501)
    with pytest.raises(InvalidArgumentError, match="language: must be one of cypher, gql"):
        query.execute(DEMO, "RETURN 1", "sql")
    with pytest.raises(InvalidArgumentError, match="query: must not be empty"):
        query.execute(DEMO, "  ")
    assert len(graphs.queries) == 2


def test_describe_adds_the_example_queries() -> None:
    schema = DescribeGraph(FakeGraphStore()).execute(DEMO)
    assert schema.examples == EXAMPLE_QUERIES
    assert [label.label for label in schema.labels] == ["Entity", "issue"]


def test_view_filters_the_snapshot() -> None:
    view = ViewGraph(FakeGraphStore())
    assert [
        n.key for n in view.execute(DEMO, GraphViewFilter(kinds=frozenset({"issue"}))).nodes
    ] == ["entity:1"]
    assert view.execute(DEMO, GraphViewFilter()).nodes == []
    assert view.refresh(DEMO) == INFO
    details = view.details(DEMO, "entity:1")
    assert details is not None and details.alerts == []


def test_deleting_a_project_closes_its_graph() -> None:
    projects = InMemoryProjectRepository()
    projects.create(DEMO)
    graphs = FakeGraphStore()
    DeleteProject(projects, InMemoryDocumentStore(), graphs=graphs).execute("demo")
    assert graphs.closed == [DEMO]
    assert not projects.exists(DEMO)
