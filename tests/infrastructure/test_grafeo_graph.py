"""The graph projection of a SQLite project, with Grafeo (spec: graph.md)."""

import os
import sqlite3
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from fakes import FixedClock, ManualClock
from test_sqlite_checks import PROFILES, Project, Vigy

import factweave.infrastructure.grafeo_graph as grafeo_graph
from factweave.application.graph import DescribeGraph, QueryGraph
from factweave.application.locks import ProjectLocks
from factweave.application.projects import DeleteProject
from factweave.application.reading import InvalidArgumentError
from factweave.domain.graph import (
    EXAMPLE_QUERIES,
    GraphEdge,
    GraphNode,
    GraphQueryError,
    GraphReadOnlyError,
    GraphRebuildError,
)
from factweave.domain.review import ReviewDecision
from factweave.infrastructure.filesystem_projects import FileSystemProjectRepository
from factweave.infrastructure.grafeo_graph import GRAPH_FILE, GrafeoGraphStore, graph_path
from factweave.infrastructure.yaml_profiles import YamlProfileRepository

DEADLINE = "2026-03-14T12:00:00+01:00"


class Tender:
    """The Vigy tender of the checks tests, plus a submission deadline stated in the 3
    documents, an issue, a criterion evaluating a required document, and a rejected
    entity citing an annex nothing else cites."""

    def __init__(self, root: Path, vigy: Vigy) -> None:
        self.root = root
        self.vigy = vigy
        project = vigy.project
        rc, ccap, cctp = vigy.rc, vigy.ccap, vigy.cctp
        self.annex = project.document("ANNEX.pdf", [1, 2])  # cited by the rejected fact only
        self.ids = vigy.ids | project.write(
            entities=[
                ("deadline", "milestone", "Submission deadline"),
                ("issue", "issue", "OPC excluded but optional"),
                ("memo", "required_document", "Mémoire technique"),
                ("ghost", "stakeholder", "Wrong stakeholder"),
            ],
            facts=[
                ("deadline", "kind", "submission_deadline", rc[0]),
                ("deadline", "at", DEADLINE, rc[0]),
                ("deadline", "at", DEADLINE, ccap[0]),
                ("deadline", "at", DEADLINE, cctp[0]),
                ("issue", "kind", "contradiction", cctp[0]),
                ("issue", "summary", "OPC is excluded in the CCTP", cctp[0]),
                ("issue", "evidence", "OPC exclue", cctp[0]),
                ("issue", "evidence", "OPC en option", ccap[2]),
                ("memo", "name", "Mémoire technique", rc[2]),
                ("memo", "phase", "offer", rc[2]),
                ("ghost", "role", "amo", self.annex[0]),
            ],
            relations=[
                ("HAS_MILESTONE", vigy.ids["cons"], "deadline", rc[0]),
                ("HAS_ISSUE", vigy.ids["cons"], "issue", cctp[0]),
                ("EVALUATES", vigy.ids["value"], "memo", rc[2]),
                ("HAS_MISSION", vigy.ids["cons"], vigy.ids["pro"], ccap[0]),
            ],
        )
        ghost = project.facts.entity(project.name, self.ids["ghost"])
        assert ghost is not None
        [ghost_fact] = ghost.facts
        with closing(sqlite3.connect(self.database)) as db, db:
            db.execute("UPDATE entity SET status = 'rejected' WHERE id = ?", (self.ids["ghost"],))
            db.execute("UPDATE fact SET status = 'rejected' WHERE id = ?", (ghost_fact.id,))

    @property
    def database(self) -> Path:
        return self.root / "vigy" / "db.sqlite"


@pytest.fixture
def project(tmp_path: Path) -> Project:
    return Project(tmp_path)


@pytest.fixture
def tender(tmp_path: Path, project: Project) -> Tender:
    return Tender(tmp_path, Vigy(project))


@pytest.fixture
def graphs(tmp_path: Path) -> Iterator[GrafeoGraphStore]:
    store = GrafeoGraphStore(tmp_path, YamlProfileRepository(PROFILES), ManualClock())
    yield store
    store.close_all()


def rows(graphs: GrafeoGraphStore, tender: Tender, query: str, limit: int = 100) -> list[Any]:
    return QueryGraph(graphs).execute(tender.vigy.project.name, query, limit=limit).rows


def sql(tender: Tender, query: str) -> int:
    with closing(sqlite3.connect(tender.database)) as db:
        return int(db.execute(query).fetchone()[0])


def test_counts_match_sqlite(graphs: GrafeoGraphStore, tender: Tender) -> None:
    name = tender.vigy.project.name
    schema = DescribeGraph(graphs).execute(name)
    counts = {label.label: label.count for label in schema.labels}
    assert counts["Entity"] == sql(tender, "SELECT COUNT(*) FROM entity WHERE status != 'rejected'")
    assert counts["Entity"] == 11  # 8 of Vigy + 3, not the rejected one
    assert "stakeholder" not in counts
    assert counts["Document"] == sql(tender, "SELECT COUNT(*) FROM document") == 4
    assert counts["Fragment"] == sql(
        tender,
        """
        SELECT COUNT(DISTINCT id) FROM (
            SELECT fragment_id AS id FROM fact WHERE status != 'rejected'
            UNION SELECT fragment_id FROM relation WHERE status != 'rejected')
        """,
    )
    assert counts["Fragment"] == 8  # the 8 of RC, CCAP and CCTP; not the 2 of the annex
    edges = {edge.type: edge.count for edge in schema.edge_types}
    assert edges["SOURCED_FROM"] == sql(
        tender,
        """
        SELECT COUNT(*) FROM fact f JOIN entity e ON e.id = f.entity_id
        WHERE f.status != 'rejected' AND e.status != 'rejected'
        """,
    )
    assert edges["PART_OF"] == counts["Fragment"]
    assert edges["EVALUATES"] == 1
    assert schema.info.nodes == sum(
        counts[label] for label in ("Entity", "Document", "Fragment", "Alert") if label in counts
    )
    assert [example.query for example in schema.examples] == [q.query for q in EXAMPLE_QUERIES]
    assert len(schema.examples) == 5


def test_entity_properties(graphs: GrafeoGraphStore, tender: Tender) -> None:
    [[cons]] = rows(graphs, tender, "MATCH (c:consultation) RETURN c")
    assert isinstance(cons, GraphNode)
    assert cons.labels == ("Entity", "consultation")
    assert cons.key == f"entity:{tender.ids['cons']}"
    assert cons.properties == {  # a summary: key properties only
        "entity_id": tender.ids["cons"],
        "label": "MOE Vigy",
        "type": "consultation",
        "status": "proposed",
    }
    [row] = rows(
        graphs,
        tender,
        "MATCH (c:consultation) RETURN c.buyer, c.buyer_conflict, c.execution_duration, "
        "c.execution_duration_unit, c.execution_duration_conflict, c.title",
    )
    assert row == (
        ["Mairie de Vigy", "mairie de vigy"],
        True,
        [12, 10],
        ["months", "months"],
        True,
        "MOE réhabilitation",
    )
    # many attribute: always a list, never a conflict; label attribute: attr_label
    [row] = rows(
        graphs, tender, "MATCH (i:issue) RETURN i.evidence, i.evidence_conflict, i.summary"
    )
    assert row == (["OPC exclue", "OPC en option"], None, "OPC is excluded in the CCTP")
    [row] = rows(graphs, tender, "MATCH (c:criterion {weight: 60}) RETURN c.label, c.attr_label")
    assert row == ("Prix", "Prix")
    # a value given by 3 facts is one value
    [row] = rows(graphs, tender, "MATCH (m:milestone) RETURN m.at, m.at_conflict")
    assert row == (DEADLINE, None)


def test_example_1_mission_elements_in_disagreement(
    graphs: GrafeoGraphStore, tender: Tender
) -> None:
    found = {row[0]: row[1:] for row in rows(graphs, tender, EXAMPLE_QUERIES[0].query)}
    assert set(found) == {"PRO", "OPC"}
    assert found["PRO"] == ([], [True], [True], [])  # already done and remunerated
    assert found["OPC"] == ([False], [], [], [True])  # excluded vs optional


def test_example_2_criteria_and_what_they_evaluate(
    graphs: GrafeoGraphStore, tender: Tender
) -> None:
    assert rows(graphs, tender, EXAMPLE_QUERIES[1].query) == [
        ("Valeur technique", 40, None, "Mémoire technique")
    ]


def test_example_3_documents_behind_the_issues(graphs: GrafeoGraphStore, tender: Tender) -> None:
    assert sorted(rows(graphs, tender, EXAMPLE_QUERIES[2].query)) == [
        ("CCAP.pdf", 1),
        ("CCTP.pdf", 1),
    ]


def test_open_alerts_flag_their_entities(graphs: GrafeoGraphStore, tender: Tender) -> None:
    tender.vigy.project.check()
    flagged = rows(
        graphs,
        tender,
        "MATCH (a:Alert)-[:FLAGS]->(e:Entity) RETURN a.check_id, e.label ORDER BY e.label",
    )
    assert ("mission_scope_consistent", "OPC (CCTP)") in flagged
    assert ("conflicting_values", "MOE Vigy") in flagged


def test_example_4_returns_the_error_alerts(graphs: GrafeoGraphStore, project: Project) -> None:
    [rc] = project.document("RC.pdf", [4])
    ids = project.write(
        entities=[
            ("cons", "consultation", "Test"),
            ("price", "criterion", "Prix"),
            ("value", "criterion", "Valeur technique"),
        ],
        facts=[
            ("cons", "buyer", "Mairie", rc),
            ("cons", "title", "Test", rc),
            ("price", "label", "Prix", rc),
            ("price", "weight", 40, rc),
            ("value", "label", "Valeur technique", rc),
            ("value", "weight", 50, rc),
        ],
        relations=[("HAS_CRITERION", "cons", "price", rc), ("HAS_CRITERION", "cons", "value", rc)],
    )
    assert ids
    project.check()
    result = QueryGraph(graphs).execute(project.name, EXAMPLE_QUERIES[3].query)
    assert sorted(result.rows) == [  # the alert flags the criteria and their owner
        ("weights_sum_to_100", "consultation", "Test"),
        ("weights_sum_to_100", "criterion", "Prix"),
        ("weights_sum_to_100", "criterion", "Valeur technique"),
    ]


def test_example_5_deadline_sources_in_the_3_documents(
    graphs: GrafeoGraphStore, tender: Tender
) -> None:
    found = rows(graphs, tender, EXAMPLE_QUERIES[4].query)
    assert sorted(found) == [
        (DEADLINE, "CCAP.pdf", [3]),
        (DEADLINE, "CCTP.pdf", [2]),
        (DEADLINE, "RC.pdf", [1]),
        (DEADLINE, "RC.pdf", [1]),  # kind and at cite the same RC fragment
    ]


def test_rejecting_a_fact_rebuilds_and_removes_its_value(
    graphs: GrafeoGraphStore, tender: Tender
) -> None:
    project = tender.vigy.project
    query = "MATCH (c:consultation) RETURN c.execution_duration, c.execution_duration_conflict"
    assert rows(graphs, tender, query) == [([12, 10], True)]
    before = graphs.ensure_fresh(project.name)
    fact_id = project.fact_id(tender.ids["cons"], "execution_duration", 10)
    project.review.execute(project.name, fact_id, ReviewDecision.REJECT, "wrong page")
    assert rows(graphs, tender, query) == [(12, None)]
    after = graphs.ensure_fresh(project.name)
    assert after.source_version > before.source_version
    edges = rows(
        graphs,
        tender,
        f"MATCH (:Entity)-[s:SOURCED_FROM {{fact_id: {fact_id}}}]->(:Fragment) RETURN s",
    )
    assert edges == []


def test_two_queries_without_change_do_not_rebuild(
    graphs: GrafeoGraphStore, tender: Tender, monkeypatch: pytest.MonkeyPatch
) -> None:
    built = []
    real_build = grafeo_graph._build

    def counting_build(*args: Any) -> Any:  # noqa: ANN401
        built.append(args)
        return real_build(*args)

    monkeypatch.setattr(grafeo_graph, "_build", counting_build)
    rows(graphs, tender, "MATCH (n) RETURN count(n)")
    rows(graphs, tender, "MATCH (n) RETURN count(n)")
    assert len(built) == 1
    # another store (a restarted core) reuses the saved file
    other = GrafeoGraphStore(tender.root, YamlProfileRepository(PROFILES), FixedClock())
    graphs.close_all()
    other.ensure_fresh(tender.vigy.project.name)
    other.close_all()
    assert len(built) == 1
    tender.vigy.project.check()  # alerts change the source
    rows(graphs, tender, "MATCH (n) RETURN count(n)")
    assert len(built) == 2


def test_writes_and_external_access_are_refused(graphs: GrafeoGraphStore, tender: Tender) -> None:
    with pytest.raises(GraphReadOnlyError, match=r"^graph_query is read-only$"):
        rows(graphs, tender, "CREATE (:X)")
    with pytest.raises(GraphReadOnlyError):
        rows(graphs, tender, "MATCH (n:Entity) SET n.status = 'validated'")
    with pytest.raises(GraphQueryError, match="external access"):
        rows(graphs, tender, "LOAD CSV FROM 'file:///etc/passwd' AS line RETURN line")
    with pytest.raises(GraphQueryError, match="syntax error"):
        rows(graphs, tender, "MATCH (n RETURN n")
    assert rows(graphs, tender, "MATCH (x:X) RETURN count(x)") == [(0,)]


def test_limit_caps_rows_and_long_values_are_cut(graphs: GrafeoGraphStore, tender: Tender) -> None:
    name = tender.vigy.project.name
    result = QueryGraph(graphs).execute(name, "UNWIND range(1, 600) AS x RETURN x", limit=500)
    assert len(result.rows) == 500
    assert result.truncated
    result = QueryGraph(graphs).execute(name, "UNWIND range(1, 500) AS x RETURN x", limit=500)
    assert (len(result.rows), result.truncated) == (500, False)
    [[long]] = QueryGraph(graphs).execute(name, f"RETURN '{'a' * 2500}' AS s").rows
    assert long == "a" * 2000 + "…"
    for limit in (0, 501):
        with pytest.raises(InvalidArgumentError, match="limit: must be between 1 and 500"):
            QueryGraph(graphs).execute(name, "RETURN 1", limit=limit)
    with pytest.raises(InvalidArgumentError, match="language"):
        QueryGraph(graphs).execute(name, "RETURN 1", language="sparql")
    assert QueryGraph(graphs).execute(
        name, "MATCH (d:Document) RETURN count(d) AS n", "gql"
    ).rows == [(4,)]


def test_edges_and_paths_name_their_nodes_by_key(graphs: GrafeoGraphStore, tender: Tender) -> None:
    result = QueryGraph(graphs).execute(
        tender.vigy.project.name,
        "MATCH (c:criterion)-[r:EVALUATES]->(d:required_document) RETURN c, r, d",
    )
    [(criterion, edge, document)] = result.rows
    assert isinstance(edge, GraphEdge)
    assert (edge.type, edge.source, edge.target) == (
        "EVALUATES",
        f"entity:{tender.ids['value']}",
        f"entity:{tender.ids['memo']}",
    )
    assert edge.properties["fragment_id"] == tender.vigy.rc[2]
    assert [node.key for node in result.nodes] == [edge.source, edge.target]
    assert isinstance(criterion, GraphNode) and isinstance(document, GraphNode)


def test_a_failed_rebuild_keeps_the_previous_graph(
    graphs: GrafeoGraphStore, tender: Tender, monkeypatch: pytest.MonkeyPatch
) -> None:
    name = tender.vigy.project.name
    first = graphs.ensure_fresh(name)
    tender.vigy.project.check()

    def broken_replace(*_: object) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(grafeo_graph.os, "replace", broken_replace)
    with pytest.raises(GraphRebuildError, match=r"^Graph rebuild failed: disk full$"):
        graphs.ensure_fresh(name)
    monkeypatch.undo()
    path = graph_path(tender.root, name)
    assert path.is_file()
    reopened = grafeo_graph._open(path)  # the previous graph, still usable
    assert reopened is not None
    assert reopened.info.source_version == first.source_version
    reopened.database.close()
    assert graphs.ensure_fresh(name).source_version > first.source_version


def test_a_rebuild_interrupted_by_a_stop_leaves_a_usable_graph(
    graphs: GrafeoGraphStore, tender: Tender, tmp_path: Path
) -> None:
    name = tender.vigy.project.name
    first = graphs.ensure_fresh(name)
    graphs.close_all()  # core stops
    path = graph_path(tmp_path, name)
    tmp = path.with_name(GRAPH_FILE + ".tmp")
    tmp.write_bytes(b"half written")  # killed while saving
    restarted = GrafeoGraphStore(tmp_path, YamlProfileRepository(PROFILES), ManualClock())
    assert restarted.ensure_fresh(name) == first  # the old graph, as it was
    tender.vigy.project.check()
    assert restarted.ensure_fresh(name).source_version > first.source_version
    assert not tmp.exists()  # removed by the next rebuild
    restarted.close_all()


def test_a_corrupt_or_missing_graph_is_rebuilt(
    graphs: GrafeoGraphStore, tender: Tender, tmp_path: Path
) -> None:
    name = tender.vigy.project.name
    path = graph_path(tmp_path, name)
    path.write_bytes(b"not a graph")
    assert graphs.ensure_fresh(name).nodes > 0
    graphs.close_all()
    os.remove(path)
    assert graphs.ensure_fresh(name).nodes > 0
    assert path.is_file()


def test_deleting_a_project_removes_its_graph(
    graphs: GrafeoGraphStore, tender: Tender, tmp_path: Path
) -> None:
    name = tender.vigy.project.name
    graphs.ensure_fresh(name)
    assert graph_path(tmp_path, name).is_file()
    projects = FileSystemProjectRepository(tmp_path)
    DeleteProject(projects, tender.vigy.project.documents, ProjectLocks(), graphs).execute("vigy")
    assert not (tmp_path / "vigy").exists()
    fresh = Project(tmp_path)  # same name, starts empty
    assert graphs.ensure_fresh(fresh.name).nodes == 0


def test_every_change_to_the_graph_sources_bumps_the_counter(tender: Tender) -> None:
    def version() -> int:
        return sql(tender, "SELECT value FROM graph_source_version")

    statements = [
        "UPDATE entity SET label = label || '!' WHERE id = 1",
        "UPDATE fact SET status = 'validated' WHERE id = 1",
        "UPDATE relation SET status = 'validated' WHERE id = 1",
        "INSERT INTO alert (check_id, severity, message, fact_ids, entity_ids, created_at)"
        " VALUES ('x', 'info', 'm', '[1]', '[1]', '2026-12-15')",
        "UPDATE alert SET dismissed_at = '2026-12-15'",
        "DELETE FROM alert",
        "UPDATE document SET error = 'x' WHERE id = 1",
    ]
    for statement in statements:
        before = version()
        with closing(sqlite3.connect(tender.database)) as db, db:
            db.execute(statement)
        assert version() == before + 1, statement
    with closing(sqlite3.connect(tender.database)) as db, db:
        db.execute("UPDATE fragment SET text = 'x' WHERE id = 1")  # not projected as such
    assert version() == before + 1
