"""The graph of a project: a read-only projection of its SQLite data (spec:
docs/specs/graph.md, ADR 0010).

Entities, cited fragments, documents and open alerts become nodes; relations, sources,
fragment-to-document links and alert flags become edges. The graph is rebuilt from
SQLite whenever its source changed, and never written to directly.
"""

from collections import deque
from collections.abc import Mapping, Sequence, Set
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Protocol

from factweave.domain.projects import ProjectName

type GraphScalar = str | int | float | bool | None
type GraphValue = GraphScalar | GraphNode | GraphEdge | list[GraphValue] | Mapping[str, GraphValue]
"""One value of a query result: JSON-able, or a node or edge summary."""

ENTITY = "Entity"
DOCUMENT = "Document"
FRAGMENT = "Fragment"
ALERT = "Alert"
META = "Meta"
"""The node holding the source version the graph was built from; not a kind of data."""

SOURCED_FROM = "SOURCED_FROM"
PART_OF = "PART_OF"
FLAGS = "FLAGS"

CONFLICT_SUFFIX = "_conflict"
UNIT_SUFFIX = "_unit"
RESERVED_PREFIX = "attr_"
"""An attribute named like a property every entity has (`label`, `type`, `status`,
`entity_id`) is stored under `attr_<name>`."""
ENTITY_PROPERTIES = ("entity_id", "label", "type", "status")

KEY_PROPERTIES: Mapping[str, tuple[str, ...]] = {
    ENTITY: ENTITY_PROPERTIES,
    DOCUMENT: ("document_id", "file_name", "doc_type"),
    FRAGMENT: ("fragment_id", "position", "pages"),
    ALERT: ("alert_id", "check_id", "severity"),
}
"""The properties a node summary keeps, by kind."""
EDGE_KEY_PROPERTIES = ("relation_id", "fact_id", "attribute", "fragment_id", "status")

MAX_ROWS = 500
DEFAULT_ROWS = 100
MAX_VALUE_LENGTH = 2000
"""A longer string in a query result is cut."""
MAX_VIEW_NODES = 300
"""Above this, the Graph page asks to filter first."""


class QueryLanguage(StrEnum):
    CYPHER = "cypher"
    GQL = "gql"


def node_key(labels: Sequence[str], properties: Mapping[str, object]) -> str | None:
    """A key stable across rebuilds (`entity:12`, `document:1`, `fragment:7`,
    `alert:3`), or None for a node that is not one of the projected kinds."""
    for kind, id_property in (
        (ENTITY, "entity_id"),
        (DOCUMENT, "document_id"),
        (FRAGMENT, "fragment_id"),
        (ALERT, "alert_id"),
    ):
        if kind in labels and isinstance(identifier := properties.get(id_property), int):
            return f"{kind.lower()}:{identifier}"
    return None


@dataclass(frozen=True)
class GraphNode:
    key: str
    """Stable across rebuilds (node_key); the internal id when the node has none."""
    labels: tuple[str, ...]
    properties: Mapping[str, GraphValue] = field(default_factory=dict)

    @property
    def kind(self) -> str:
        """Entity, Document, Fragment, Alert or the first label."""
        for kind in (ENTITY, DOCUMENT, FRAGMENT, ALERT):
            if kind in self.labels:
                return kind
        return self.labels[0] if self.labels else ""

    @property
    def entity_type(self) -> str | None:
        value = self.properties.get("type")
        return value if self.kind == ENTITY and isinstance(value, str) else None

    @property
    def caption(self) -> str:
        """What the Graph page writes next to the node."""
        for name in ("label", "file_name", "check_id"):
            value = self.properties.get(name)
            if isinstance(value, str):
                return value
        if self.kind == FRAGMENT:
            return f"#{self.properties.get('fragment_id')}"
        return self.key

    @property
    def in_conflict(self) -> bool:
        return any(
            name.endswith(CONFLICT_SUFFIX) and value is True
            for name, value in self.properties.items()
        )

    def summary(self) -> "GraphNode":
        """The node with its key properties only (KEY_PROPERTIES)."""
        keep = KEY_PROPERTIES.get(self.kind, ())
        return GraphNode(
            self.key,
            self.labels,
            {name: value for name, value in self.properties.items() if name in keep},
        )


@dataclass(frozen=True)
class GraphEdge:
    type: str
    source: str
    """Key of the source node."""
    target: str
    properties: Mapping[str, GraphValue] = field(default_factory=dict)

    def summary(self) -> "GraphEdge":
        return GraphEdge(
            self.type,
            self.source,
            self.target,
            {k: v for k, v in self.properties.items() if k in EDGE_KEY_PROPERTIES},
        )


@dataclass(frozen=True)
class GraphInfo:
    """Which graph is served: when it was built, from which source version, its size."""

    built_at: datetime
    source_version: int
    nodes: int
    """Nodes of the projection (the Meta node not counted)."""
    edges: int


@dataclass(frozen=True)
class GraphResult:
    columns: tuple[str, ...]
    rows: list[tuple[GraphValue, ...]]
    truncated: bool
    """More rows than the limit: the rest were left out."""

    @property
    def nodes(self) -> list[GraphNode]:
        """Every node the rows hold, in order, once."""
        return list({node.key: node for node in _walk(self.rows, GraphNode)}.values())

    @property
    def edges(self) -> list[GraphEdge]:
        return list(_walk(self.rows, GraphEdge))


def _walk[T](value: object, kind: type[T]) -> list[T]:
    if isinstance(value, kind):
        return [value]
    if isinstance(value, list | tuple):
        return [found for item in value for found in _walk(item, kind)]
    if isinstance(value, Mapping):
        return [found for item in value.values() for found in _walk(item, kind)]
    return []


@dataclass(frozen=True)
class LabelCount:
    label: str
    count: int
    properties: tuple[str, ...]
    """Every property name of the nodes having the label, sorted."""


@dataclass(frozen=True)
class EdgeTypeCount:
    type: str
    count: int


@dataclass(frozen=True)
class ExampleQuery:
    title: str
    query: str


@dataclass(frozen=True)
class GraphSchema:
    info: GraphInfo
    labels: list[LabelCount]
    """By label name."""
    edge_types: list[EdgeTypeCount]
    examples: tuple[ExampleQuery, ...] = ()


@dataclass(frozen=True)
class GraphSnapshot:
    """The whole projection, with every property: what the Graph page draws from."""

    info: GraphInfo
    nodes: list[GraphNode]
    edges: list[GraphEdge]

    def details(self, key: str) -> "NodeDetails | None":
        """A node with the open alerts flagging it and, for a fragment, its document."""
        node = next((n for n in self.nodes if n.key == key), None)
        if node is None:
            return None
        by_key = {n.key: n for n in self.nodes}
        alerts = [by_key[e.source] for e in self.edges if e.type == FLAGS and e.target == key]
        document = next(
            (by_key[e.target] for e in self.edges if e.type == PART_OF and e.source == key),
            None,
        )
        return NodeDetails(node, alerts, document)

    def schema(self) -> GraphSchema:
        counts: dict[str, int] = {}
        properties: dict[str, set[str]] = {}
        for node in self.nodes:
            for label in node.labels:
                counts[label] = counts.get(label, 0) + 1
                properties.setdefault(label, set()).update(node.properties)
        edge_counts: dict[str, int] = {}
        for edge in self.edges:
            edge_counts[edge.type] = edge_counts.get(edge.type, 0) + 1
        return GraphSchema(
            self.info,
            [
                LabelCount(label, counts[label], tuple(sorted(properties[label])))
                for label in sorted(counts)
            ],
            [EdgeTypeCount(name, edge_counts[name]) for name in sorted(edge_counts)],
        )


@dataclass(frozen=True)
class NodeDetails:
    node: GraphNode
    alerts: list[GraphNode]
    """The open alerts flagging it, in id order."""
    document: GraphNode | None = None
    """For a fragment: the document holding it."""


EXAMPLE_QUERIES: tuple[ExampleQuery, ...] = (
    ExampleQuery(
        "Mission elements in disagreement",
        "MATCH (m:mission_element) WITH m.code AS code, "
        "collect(DISTINCT m.included) AS inc, collect(DISTINCT m.already_done) AS done, "
        "collect(DISTINCT m.remunerated) AS rem, collect(DISTINCT m.`optional`) AS opt "
        "WHERE size(inc) > 1 OR (true IN done AND true IN rem) "
        "OR (false IN inc AND true IN opt) "
        "RETURN code, inc, done, rem, opt",
    ),
    ExampleQuery(
        "What each criterion evaluates",
        "MATCH (c:criterion)-[:EVALUATES]->(d:required_document) "
        "RETURN c.label, c.weight, c.points, d.name",
    ),
    ExampleQuery(
        "Documents behind the issues",
        "MATCH (i:issue)-[:SOURCED_FROM]->(:Fragment)-[:PART_OF]->(d:Document) "
        "RETURN d.file_name, count(DISTINCT i) AS issues ORDER BY issues DESC",
    ),
    ExampleQuery(
        "Entities flagged by error alerts",
        "MATCH (a:Alert {severity: 'error'})-[:FLAGS]->(e:Entity) "
        "RETURN a.check_id, e.type, e.label",
    ),
    ExampleQuery(
        "Sources of the submission deadline",
        "MATCH (m:milestone {kind: 'submission_deadline'})-[s:SOURCED_FROM]->(f:Fragment)"
        "-[:PART_OF]->(d:Document) RETURN m.at, d.file_name, f.pages",
    ),
)


@dataclass(frozen=True)
class GraphViewFilter:
    """What the Graph page shows. `kinds`: the entity types shown, and `Alert` for the
    open alerts. `statuses`: entity statuses shown (all when empty). `flagged_only`:
    only entities an alert flags or with a conflicting attribute. `sources`: also the
    fragments cited by the entities shown, and their documents. `center` and `depth`:
    only the nodes at most `depth` edges away from that node key, among the others
    kept. `around_type`: only the entities of that type and the nodes at most `depth`
    edges away from one of them, among the others kept (ignored when `center` is set).
    `only_keys`: exactly these nodes (a query result), other filters ignored."""

    kinds: frozenset[str] = frozenset()
    statuses: frozenset[str] = frozenset()
    flagged_only: bool = False
    sources: bool = False
    center: str | None = None
    depth: int = 1
    around_type: str | None = None
    only_keys: frozenset[str] | None = None


@dataclass(frozen=True)
class GraphView:
    info: GraphInfo
    nodes: list[GraphNode]
    edges: list[GraphEdge]
    entity_types: tuple[str, ...] = ()
    """Every entity type of the graph, sorted: what the filters offer."""
    too_many: int | None = None
    """How many nodes matched, when above MAX_VIEW_NODES: nothing is drawn then."""


def _neighbourhood(
    keys: Set[str], edges: Sequence[GraphEdge], centers: Set[str], depth: int
) -> set[str]:
    """The centers and the keys at most `depth` edges away from one of them."""
    adjacent: dict[str, set[str]] = {}
    for edge in edges:
        if edge.source in keys and edge.target in keys:
            adjacent.setdefault(edge.source, set()).add(edge.target)
            adjacent.setdefault(edge.target, set()).add(edge.source)
    reached = set(centers)
    queue = deque((center, 0) for center in sorted(centers))
    while queue:
        key, distance = queue.popleft()
        if distance == depth:
            continue
        for other in adjacent.get(key, ()):
            if other not in reached:
                reached.add(other)
                queue.append((other, distance + 1))
    return reached


def select_view(
    snapshot: GraphSnapshot, view_filter: GraphViewFilter, max_nodes: int = MAX_VIEW_NODES
) -> GraphView:
    """The nodes and edges of the snapshot the filter keeps (edges between kept nodes)."""
    by_key = {node.key: node for node in snapshot.nodes if node.kind != META}
    if view_filter.only_keys is not None:
        keys = {key for key in view_filter.only_keys if key in by_key}
    else:
        flagged = {e.target for e in snapshot.edges if e.type == FLAGS}
        keys = set()
        for node in by_key.values():
            if node.kind == ENTITY:
                status = node.properties.get("status")
                if (
                    node.entity_type in view_filter.kinds
                    and (not view_filter.statuses or status in view_filter.statuses)
                    and (not view_filter.flagged_only or node.key in flagged or node.in_conflict)
                ):
                    keys.add(node.key)
        if ALERT in view_filter.kinds:
            keys |= {key for key, node in by_key.items() if node.kind == ALERT}
        if view_filter.sources:
            fragments = {
                e.target for e in snapshot.edges if e.type == SOURCED_FROM and e.source in keys
            }
            documents = {
                e.target for e in snapshot.edges if e.type == PART_OF and e.source in fragments
            }
            keys |= fragments | documents
        if view_filter.center is not None and view_filter.center in by_key:
            keys.add(view_filter.center)
            keys = _neighbourhood(keys, snapshot.edges, {view_filter.center}, view_filter.depth)
        elif view_filter.around_type is not None:
            centers = {k for k in keys if by_key[k].entity_type == view_filter.around_type}
            keys = _neighbourhood(keys, snapshot.edges, centers, view_filter.depth)
    types = tuple(sorted({t for node in by_key.values() if (t := node.entity_type) is not None}))
    if len(keys) > max_nodes:
        return GraphView(snapshot.info, [], [], types, too_many=len(keys))
    nodes = [node for node in snapshot.nodes if node.key in keys]
    edges = [e for e in snapshot.edges if e.source in keys and e.target in keys]
    return GraphView(snapshot.info, nodes, edges, types)


class GraphQueryError(Exception):
    """The query failed: the message is the graph engine's (syntax, unknown function...)."""

    def __init__(self, detail: str) -> None:
        super().__init__(detail)
        self.detail = detail


class GraphReadOnlyError(GraphQueryError):
    def __init__(self) -> None:
        super().__init__("graph_query is read-only")


class GraphRebuildError(Exception):
    """The graph could not be rebuilt; the previous one is kept."""

    def __init__(self, reason: str) -> None:
        super().__init__(f"Graph rebuild failed: {reason}")
        self.reason = reason


class GraphStore(Protocol):
    """The graph of each project, kept in step with its SQLite data. Every read first
    rebuilds the graph when its source changed (raises GraphRebuildError)."""

    def ensure_fresh(self, project: ProjectName) -> GraphInfo:
        """Rebuild the graph if its source changed, then say which graph is served."""
        ...

    def query(
        self, project: ProjectName, text: str, language: QueryLanguage, limit: int
    ) -> GraphResult:
        """Run a read-only query; at most `limit` rows, longer strings cut. Raises
        GraphReadOnlyError on a write, GraphQueryError otherwise."""
        ...

    def schema(self, project: ProjectName) -> GraphSchema:
        """Labels with their counts and property names, edge types with their counts."""
        ...

    def snapshot(self, project: ProjectName) -> GraphSnapshot:
        """Every node and edge with all their properties."""
        ...

    def close(self, project: ProjectName) -> None:
        """Release the project's graph (before the project is deleted)."""
        ...
