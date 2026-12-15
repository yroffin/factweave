"""The graph of each project in projects/<name>/graph.grafeo, a projection of its
SQLite database rebuilt with Grafeo (spec: docs/specs/graph.md, ADR 0010).

SQLite stays the source of truth: the graph is only ever built whole, in memory, from
one read transaction, saved to graph.grafeo.tmp, then put in place of graph.grafeo in
one step. Queries run in a read-only session without access outside the graph.

Grafeo allows one handle per file per process: core keeps at most one per project,
behind a per-project lock that every graph read holds.
"""

import contextlib
import json
import logging
import os
import sqlite3
import threading
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

import grafeo

from factweave.domain.documents import Clock
from factweave.domain.facts import FactStatus
from factweave.domain.graph import (
    ALERT,
    CONFLICT_SUFFIX,
    DOCUMENT,
    ENTITY,
    ENTITY_PROPERTIES,
    FLAGS,
    FRAGMENT,
    MAX_VALUE_LENGTH,
    META,
    PART_OF,
    RESERVED_PREFIX,
    SOURCED_FROM,
    UNIT_SUFFIX,
    GraphEdge,
    GraphInfo,
    GraphNode,
    GraphQueryError,
    GraphReadOnlyError,
    GraphRebuildError,
    GraphResult,
    GraphSchema,
    GraphSnapshot,
    GraphValue,
    QueryLanguage,
    node_key,
)
from factweave.domain.profiles import ProfileRepository
from factweave.domain.projects import ProjectName
from factweave.infrastructure.sqlite_documents import connect, database_path

GRAPH_FILE = "graph.grafeo"
TMP_SUFFIX = ".tmp"
WAL_SUFFIX = ".wal"
"""Grafeo keeps <file>.wal next to an open database and removes it on close."""
EXCERPT_LENGTH = 200
_READ_ONLY_CODE = "GRAFEO-Q007"
"""Grafeo's code for a write refused by a read-only session."""

_log = logging.getLogger(__name__)

type _Properties = dict[str, Any]


def graph_path(projects_root: Path, project: ProjectName) -> Path:
    return projects_root / project.value / GRAPH_FILE


def _tmp_path(path: Path) -> Path:
    return path.with_name(path.name + TMP_SUFFIX)


def _wal_path(path: Path) -> Path:
    return path.with_name(path.name + WAL_SUFFIX)


# Projection: what the graph holds, read from SQLite in one transaction.


@dataclass(frozen=True)
class _Node:
    labels: list[str]
    properties: _Properties


@dataclass(frozen=True)
class _Edge:
    source: str
    target: str
    type: str
    properties: _Properties


@dataclass(frozen=True)
class _Projection:
    source_version: int
    nodes: dict[str, _Node]
    """By node key."""
    edges: list[_Edge]


def _number_key(value: object) -> object:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return json.dumps(value, sort_keys=True)
    return float(value)  # 12 and 12.0 are one value


def _attribute_properties(
    facts: list[tuple[str, object, str | None]], many: set[str]
) -> _Properties:
    """One property per attribute: its value, or the list of its distinct values with
    `<attribute>_conflict` (always a list for a `many` attribute); units beside it."""
    distinct: dict[str, dict[tuple[object, str | None], tuple[object, str | None]]] = {}
    for attribute, value, unit in facts:
        distinct.setdefault(attribute, {}).setdefault((_number_key(value), unit), (value, unit))
    properties: _Properties = {}
    for attribute, found in distinct.items():
        name = RESERVED_PREFIX + attribute if attribute in ENTITY_PROPERTIES else attribute
        values = [value for value, _ in found.values()]
        units = [unit for _, unit in found.values()]
        if attribute in many or len(values) > 1:
            properties[name] = values
            if any(unit is not None for unit in units):
                properties[name + UNIT_SUFFIX] = units
            if attribute not in many:
                properties[name + CONFLICT_SUFFIX] = True
        else:
            properties[name] = values[0]
            if units[0] is not None:
                properties[name + UNIT_SUFFIX] = units[0]
    return properties


def _many_attributes(profiles: ProfileRepository, profile_name: str | None) -> dict[str, set[str]]:
    """Entity type -> its `many` attributes, from the project's profile when loaded."""
    if profile_name is None or profile_name not in profiles.names():
        return {}
    profile = profiles.get(profile_name)
    return {
        entity_type.name: {a.name for a in entity_type.attributes if a.many}
        for entity_type in profile.entity_types
    }


def _read_projection(path: Path, profiles: ProfileRepository) -> _Projection:
    rejected = FactStatus.REJECTED.value
    with connect(path) as connection:
        connection.execute("BEGIN")  # one snapshot of every table read below
        try:
            return _projection(connection, profiles, rejected)
        finally:
            connection.execute("COMMIT")


def _projection(
    connection: sqlite3.Connection, profiles: ProfileRepository, rejected: str
) -> _Projection:
    version = int(connection.execute("SELECT value FROM graph_source_version").fetchone()[0])
    bound = connection.execute("SELECT name FROM project_profile").fetchone()
    many = _many_attributes(profiles, None if bound is None else bound[0])
    nodes: dict[str, _Node] = {}
    edges: list[_Edge] = []
    entities = connection.execute(
        "SELECT id, type, label, status FROM entity WHERE status != ? ORDER BY id", (rejected,)
    ).fetchall()
    facts = connection.execute(
        """
        SELECT f.id, f.entity_id, f.attribute, f.value, f.unit, f.fragment_id, f.status
        FROM fact f JOIN entity e ON e.id = f.entity_id
        WHERE f.status != :rejected AND e.status != :rejected
        ORDER BY f.id
        """,
        {"rejected": rejected},
    ).fetchall()
    relations = connection.execute(
        """
        SELECT r.id, r.type, r.source_id, r.target_id, r.fragment_id, r.status
        FROM relation r JOIN entity s ON s.id = r.source_id JOIN entity t ON t.id = r.target_id
        WHERE r.status != :rejected AND s.status != :rejected AND t.status != :rejected
        ORDER BY r.id
        """,
        {"rejected": rejected},
    ).fetchall()
    cited = sorted({row[5] for row in facts} | {row[4] for row in relations})
    fragments = connection.execute(
        f"""
        SELECT id, document_id, position, text, headings, pages FROM fragment
        WHERE id IN ({",".join("?" * len(cited))}) ORDER BY id
        """,
        cited,
    ).fetchall()
    documents = connection.execute("SELECT id, file_name FROM document ORDER BY id").fetchall()
    alerts = connection.execute(
        """
        SELECT id, check_id, severity, message, entity_ids FROM alert
        WHERE dismissed_at IS NULL ORDER BY id
        """
    ).fetchall()

    facts_of: dict[int, list[tuple[str, object, str | None]]] = {}
    for _, entity_id, attribute, value, unit, _, _ in facts:
        facts_of.setdefault(entity_id, []).append((attribute, json.loads(value), unit))
    for entity_id, entity_type, label, status in entities:
        properties: _Properties = {
            "entity_id": entity_id,
            "label": label,
            "type": entity_type,
            "status": status,
        }
        properties |= _attribute_properties(
            facts_of.get(entity_id, []), many.get(entity_type, set())
        )
        nodes[f"entity:{entity_id}"] = _Node([ENTITY, entity_type], properties)
    for document_id, file_name in documents:
        nodes[f"document:{document_id}"] = _Node(
            [DOCUMENT], {"document_id": document_id, "file_name": file_name}
        )
    for fragment_id, document_id, position, text, headings, pages in fragments:
        key = f"fragment:{fragment_id}"
        nodes[key] = _Node(
            [FRAGMENT],
            {
                "fragment_id": fragment_id,
                "position": position,
                "pages": json.loads(pages),
                "headings": json.loads(headings),
                "excerpt": text[:EXCERPT_LENGTH],
            },
        )
        edges.append(_Edge(key, f"document:{document_id}", PART_OF, {}))
    for relation_id, relation_type, source_id, target_id, fragment_id, status in relations:
        edges.append(
            _Edge(
                f"entity:{source_id}",
                f"entity:{target_id}",
                relation_type,
                {"relation_id": relation_id, "fragment_id": fragment_id, "status": status},
            )
        )
    for fact_id, entity_id, attribute, _, _, fragment_id, status in facts:
        edges.append(
            _Edge(
                f"entity:{entity_id}",
                f"fragment:{fragment_id}",
                SOURCED_FROM,
                {"attribute": attribute, "fact_id": fact_id, "status": status},
            )
        )
    for alert_id, check_id, severity, message, entity_ids in alerts:
        key = f"alert:{alert_id}"
        nodes[key] = _Node(
            [ALERT],
            {"alert_id": alert_id, "check_id": check_id, "severity": severity, "message": message},
        )
        for entity_id in json.loads(entity_ids):
            if f"entity:{entity_id}" in nodes:
                edges.append(_Edge(key, f"entity:{entity_id}", FLAGS, {}))
    return _Projection(version, nodes, edges)


def _build(projection: _Projection, built_at: datetime) -> Any:  # noqa: ANN401
    """An in-memory Grafeo database holding the projection and its Meta node."""
    database = grafeo.GrafeoDB()
    ids: dict[str, int] = {}
    for key, node in projection.nodes.items():
        ids[key] = database.create_node(node.labels, node.properties).id
    for edge in projection.edges:
        database.create_edge(ids[edge.source], ids[edge.target], edge.type, edge.properties)
    database.create_node(
        [META],
        {
            "source_version": projection.source_version,
            "built_at": built_at.isoformat(),
            "nodes": len(projection.nodes),
            "edges": len(projection.edges),
        },
    )
    return database


# Reading results.


def _cut(value: str) -> str:
    return value if len(value) <= MAX_VALUE_LENGTH else value[:MAX_VALUE_LENGTH] + "…"


def _properties(raw: Mapping[str, Any]) -> dict[str, GraphValue]:
    return {name: _value(value, {}) for name, value in raw.items() if not name.startswith("_")}


def _node(raw: Mapping[str, Any]) -> GraphNode:
    labels = tuple(raw["_labels"])
    return GraphNode(node_key(labels, raw) or f"node:{raw['_id']}", labels, _properties(raw))


def _value(raw: object, keys: Mapping[int, str]) -> GraphValue:
    """A JSON-able value of a result; nodes and edges become summaries."""
    if isinstance(raw, Mapping):
        if "_labels" in raw:
            return _node(raw).summary()
        if "_type" in raw and "_source" in raw:
            return GraphEdge(
                raw["_type"],
                keys.get(raw["_source"], f"node:{raw['_source']}"),
                keys.get(raw["_target"], f"node:{raw['_target']}"),
                _properties(raw),
            ).summary()
        return {str(name): _value(value, keys) for name, value in raw.items()}
    if isinstance(raw, list | tuple):
        return [_value(item, keys) for item in raw]
    if isinstance(raw, str):
        return _cut(raw)
    if raw is None or isinstance(raw, bool | int | float):
        return raw
    return _cut(str(raw))


# The store.


@dataclass
class _OpenGraph:
    database: Any
    info: GraphInfo
    keys: dict[int, str]
    """Internal node id -> node key, for the ends of the edges a query returns."""


def _open(path: Path) -> _OpenGraph | None:
    """The graph saved at path, or None when there is none or it cannot be opened."""
    if not path.is_file():  # GrafeoDB.open would create an empty database
        return None
    try:
        database = grafeo.GrafeoDB.open(str(path))
    except grafeo.GrafeoError:
        _log.warning("Cannot open %s: rebuilding it", path, exc_info=True)
        return None
    try:
        nodes = [row["n"] for row in database.execute_cypher("MATCH (n) RETURN n")]
        [meta] = [node for node in nodes if META in node["_labels"]]
        info = GraphInfo(
            built_at=datetime.fromisoformat(meta["built_at"]),
            source_version=int(meta["source_version"]),
            nodes=int(meta["nodes"]),
            edges=int(meta["edges"]),
        )
    except (grafeo.GrafeoError, ValueError, KeyError):
        _log.warning("%s has no valid Meta node: rebuilding it", path, exc_info=True)
        database.close()
        return None
    keys = {
        int(node["_id"]): key
        for node in nodes
        if (key := node_key(node["_labels"], node)) is not None
    }
    return _OpenGraph(database, info, keys)


def _remove(path: Path) -> None:
    with contextlib.suppress(FileNotFoundError):
        path.unlink()


class GrafeoGraphStore:
    def __init__(self, projects_root: Path, profiles: ProfileRepository, clock: Clock) -> None:
        self._root = projects_root
        self._profiles = profiles
        self._clock = clock
        self._guard = threading.Lock()
        self._locks: dict[ProjectName, threading.Lock] = {}
        self._open: dict[ProjectName, _OpenGraph] = {}

    @contextlib.contextmanager
    def _hold(self, project: ProjectName) -> Iterator[None]:
        with self._guard:
            lock = self._locks.setdefault(project, threading.Lock())
        with lock:
            yield

    def _source_version(self, project: ProjectName) -> int:
        with connect(database_path(self._root, project)) as connection:
            return int(connection.execute("SELECT value FROM graph_source_version").fetchone()[0])

    def _fresh(self, project: ProjectName) -> _OpenGraph:
        """The project's graph, rebuilt first when its source changed. Lock held."""
        version = self._source_version(project)
        current = self._open.get(project)
        if current is None:
            current = _open(graph_path(self._root, project))
            if current is not None:
                self._open[project] = current
        if current is not None and current.info.source_version == version:
            return current
        return self._rebuild(project)

    def _rebuild(self, project: ProjectName) -> _OpenGraph:
        path = graph_path(self._root, project)
        tmp = _tmp_path(path)
        try:
            projection = _read_projection(database_path(self._root, project), self._profiles)
            memory = _build(projection, self._clock.now())
            try:
                _remove(tmp)  # left over by a rebuild a stop interrupted
                memory.save(str(tmp))
            finally:
                memory.close()
            self._close(project)
            _remove(_wal_path(path))
            os.replace(tmp, path)
            opened = _open(path)
            if opened is None:
                raise GraphRebuildError(f"{path} cannot be opened after saving it")
        except GraphRebuildError:
            raise
        except Exception as error:
            _log.exception("Rebuilding the graph of %s failed", project)
            raise GraphRebuildError(str(error) or type(error).__name__) from error
        self._open[project] = opened
        _log.info(
            "Graph of %s rebuilt: %s nodes, %s edges",
            project,
            opened.info.nodes,
            opened.info.edges,
        )
        return opened

    def _close(self, project: ProjectName) -> None:
        current = self._open.pop(project, None)
        if current is not None:
            current.database.close()

    def ensure_fresh(self, project: ProjectName) -> GraphInfo:
        with self._hold(project):
            return self._fresh(project).info

    def query(
        self, project: ProjectName, text: str, language: QueryLanguage, limit: int
    ) -> GraphResult:
        with self._hold(project):
            graph = self._fresh(project)
            session = graph.database.session(read_only=True, external_access=False)
            try:
                if language is QueryLanguage.CYPHER:
                    result = session.execute_cypher(text)
                else:
                    result = session.execute(text)
                columns = tuple(str(column) for column in result.columns)
                raw_rows = list(result)
            except grafeo.GrafeoPermissionError as error:
                if str(error).startswith(_READ_ONLY_CODE):
                    raise GraphReadOnlyError() from error
                raise GraphQueryError(str(error)) from error
            except grafeo.GrafeoError as error:
                raise GraphQueryError(str(error)) from error
            finally:
                session.close()
            rows = [
                tuple(_value(row.get(column), graph.keys) for column in columns)
                for row in raw_rows[:limit]
            ]
            return GraphResult(columns, rows, truncated=len(raw_rows) > limit)

    def snapshot(self, project: ProjectName) -> GraphSnapshot:
        with self._hold(project):
            graph = self._fresh(project)
            nodes = [
                _node(row["n"])
                for row in graph.database.execute_cypher("MATCH (n) RETURN n")
                if META not in row["n"]["_labels"]
            ]
            edges = [
                GraphEdge(
                    row["r"]["_type"],
                    graph.keys[row["r"]["_source"]],
                    graph.keys[row["r"]["_target"]],
                    _properties(row["r"]),
                )
                for row in graph.database.execute_cypher("MATCH ()-[r]->() RETURN r")
            ]
            return GraphSnapshot(graph.info, nodes, edges)

    def schema(self, project: ProjectName) -> GraphSchema:
        return self.snapshot(project).schema()

    def close(self, project: ProjectName) -> None:
        with self._hold(project):
            self._close(project)

    def close_all(self) -> None:
        """At shutdown: release every open graph."""
        for project in list(self._open):
            self.close(project)
