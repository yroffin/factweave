"""The graph view and its filters (spec: graph.md, ui.md Graph page)."""

from datetime import UTC, datetime

from factweave.domain.graph import (
    ALERT,
    EXAMPLE_QUERIES,
    GraphEdge,
    GraphInfo,
    GraphNode,
    GraphResult,
    GraphSnapshot,
    GraphViewFilter,
    node_key,
    select_view,
)

INFO = GraphInfo(datetime(2026, 12, 15, tzinfo=UTC), 7, 0, 0)


def entity(entity_id: int, entity_type: str, status: str = "proposed", **more: object) -> GraphNode:
    return GraphNode(
        f"entity:{entity_id}",
        ("Entity", entity_type),
        {
            "entity_id": entity_id,
            "label": f"{entity_type} {entity_id}",
            "type": entity_type,
            "status": status,
            **more,  # type: ignore[dict-item]
        },
    )


def snapshot() -> GraphSnapshot:
    """cons -HAS_MISSION-> pro, opc; cons -HAS_ISSUE-> issue; issue -> fragment 5 -> doc 1;
    alert 1 flags opc; pro holds a conflict; issue is validated."""
    nodes = [
        entity(1, "consultation"),
        entity(2, "mission_element", included=[True, False], included_conflict=True),
        entity(3, "mission_element"),
        entity(4, "issue", status="validated"),
        GraphNode("fragment:5", ("Fragment",), {"fragment_id": 5, "excerpt": "OPC"}),
        GraphNode("document:1", ("Document",), {"document_id": 1, "file_name": "cctp.pdf"}),
        GraphNode(
            "alert:1",
            ("Alert",),
            {"alert_id": 1, "check_id": "mission_scope_consistent", "severity": "warning"},
        ),
    ]
    edges = [
        GraphEdge("HAS_MISSION", "entity:1", "entity:2"),
        GraphEdge("HAS_MISSION", "entity:1", "entity:3"),
        GraphEdge("HAS_ISSUE", "entity:1", "entity:4"),
        GraphEdge("SOURCED_FROM", "entity:4", "fragment:5", {"attribute": "summary"}),
        GraphEdge("PART_OF", "fragment:5", "document:1"),
        GraphEdge("FLAGS", "alert:1", "entity:3"),
    ]
    return GraphSnapshot(INFO, nodes, edges)


def keys(view_filter: GraphViewFilter) -> list[str]:
    return [node.key for node in select_view(snapshot(), view_filter).nodes]


def test_node_keys() -> None:
    assert node_key(["Entity", "issue"], {"entity_id": 4}) == "entity:4"
    assert node_key(["Fragment"], {"fragment_id": 5}) == "fragment:5"
    assert node_key(["Document"], {"document_id": 1}) == "document:1"
    assert node_key(["Alert"], {"alert_id": 2}) == "alert:2"
    assert node_key(["Meta"], {"source_version": 3}) is None


def test_filter_by_kind_and_status() -> None:
    assert keys(GraphViewFilter(kinds=frozenset({"issue", ALERT}))) == ["entity:4", "alert:1"]
    assert keys(GraphViewFilter(kinds=frozenset({"mission_element"}))) == ["entity:2", "entity:3"]
    both = frozenset({"mission_element", "issue"})
    assert keys(GraphViewFilter(kinds=both, statuses=frozenset({"validated"}))) == ["entity:4"]


def test_only_flagged_or_conflicting_entities() -> None:
    view_filter = GraphViewFilter(kinds=frozenset({"mission_element", "issue"}), flagged_only=True)
    assert keys(view_filter) == ["entity:2", "entity:3"]


def test_sources_add_fragments_and_documents() -> None:
    view_filter = GraphViewFilter(kinds=frozenset({"issue"}), sources=True)
    view = select_view(snapshot(), view_filter)
    assert [n.key for n in view.nodes] == ["entity:4", "fragment:5", "document:1"]
    assert [(e.type, e.source, e.target) for e in view.edges] == [
        ("SOURCED_FROM", "entity:4", "fragment:5"),
        ("PART_OF", "fragment:5", "document:1"),
    ]


def test_depth_around_a_node() -> None:
    every = frozenset({"consultation", "mission_element", "issue", ALERT})
    around = GraphViewFilter(kinds=every, center="entity:3", depth=1)
    assert keys(around) == ["entity:1", "entity:3", "alert:1"]
    assert keys(GraphViewFilter(kinds=every, center="entity:3", depth=2)) == [
        "entity:1",
        "entity:2",
        "entity:3",
        "entity:4",
        "alert:1",
    ]


def test_only_keys_and_too_many() -> None:
    assert keys(GraphViewFilter(only_keys=frozenset({"entity:2", "document:1", "x"}))) == [
        "entity:2",
        "document:1",
    ]
    view = select_view(snapshot(), GraphViewFilter(kinds=frozenset({"mission_element"})), 1)
    assert (view.nodes, view.too_many) == ([], 2)
    assert view.entity_types == ("consultation", "issue", "mission_element")


def test_details_schema_and_summaries() -> None:
    details = snapshot().details("entity:3")
    assert details is not None
    assert [a.key for a in details.alerts] == ["alert:1"]
    fragment = snapshot().details("fragment:5")
    assert fragment is not None and fragment.document is not None
    assert fragment.document.caption == "cctp.pdf"
    assert snapshot().details("entity:99") is None
    schema = snapshot().schema()
    assert [(label.label, label.count) for label in schema.labels] == [
        ("Alert", 1),
        ("Document", 1),
        ("Entity", 4),
        ("Fragment", 1),
        ("consultation", 1),
        ("issue", 1),
        ("mission_element", 2),
    ]
    assert "included_conflict" in schema.labels[-1].properties
    assert entity(2, "lot", code="L1").summary().properties == {
        "entity_id": 2,
        "label": "lot 2",
        "type": "lot",
        "status": "proposed",
    }
    assert entity(2, "lot", x=[1, 2], x_conflict=True).in_conflict


def test_result_nodes_and_edges() -> None:
    a, b = entity(1, "consultation"), entity(2, "issue")
    edge = GraphEdge("HAS_ISSUE", a.key, b.key)
    result = GraphResult(("a", "path"), [(a, {"nodes": [a, b], "edges": [edge]})], False)
    assert [n.key for n in result.nodes] == [a.key, b.key]
    assert result.edges == [edge]


def test_five_example_queries() -> None:
    assert len(EXAMPLE_QUERIES) == 5
    assert all(example.query.startswith("MATCH") for example in EXAMPLE_QUERIES)


def test_around_every_entity_of_a_type() -> None:
    every = frozenset({"consultation", "mission_element", "issue", ALERT})
    around = GraphViewFilter(kinds=every, around_type="mission_element", depth=1)
    assert keys(around) == ["entity:1", "entity:2", "entity:3", "alert:1"]
    assert keys(GraphViewFilter(kinds=every, around_type="issue", depth=1)) == [
        "entity:1",
        "entity:4",
    ]
    # the centers are kept by the other filters first
    assert keys(GraphViewFilter(kinds=frozenset({"issue"}), around_type="issue")) == ["entity:4"]
    assert keys(GraphViewFilter(kinds=every, around_type="lot")) == []
    # a selected node wins
    assert keys(GraphViewFilter(kinds=every, around_type="issue", center="entity:3")) == [
        "entity:1",
        "entity:3",
        "alert:1",
    ]
