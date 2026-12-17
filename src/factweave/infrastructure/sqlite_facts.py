"""Entities, facts, relations and runs in projects/<name>/db.sqlite (spec: facts.md)."""

import json
import sqlite3
import unicodedata
from collections.abc import Iterator, Set
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any

from factweave.domain.facts import (
    Entity,
    EntityFacts,
    EntityRef,
    Fact,
    FactFilter,
    FactSource,
    FactStatus,
    ProfileBinding,
    Proposal,
    ProposalResult,
    Relation,
    Review,
    ReviewCounts,
    ReviewProgress,
    Run,
    RunInfo,
    StatusChange,
    StatusCount,
)
from factweave.domain.projects import ProjectName
from factweave.infrastructure.sqlite_documents import connect, database_path, write_transaction

_CONTAINS = "fw_contains"


def _folded(text: str) -> str:
    """Lower case without accents: "Délai" -> "delai"."""
    decomposed = unicodedata.normalize("NFKD", text.casefold())
    return "".join(c for c in decomposed if not unicodedata.combining(c))


def _contains(haystack: str | None, needle: str) -> bool:
    return haystack is not None and _folded(needle) in _folded(haystack)


@contextmanager
def _reading(path: Path) -> Iterator[sqlite3.Connection]:
    """A connection with the text filter function."""
    with connect(path) as connection:
        connection.create_function(_CONTAINS, 2, _contains, deterministic=True)
        yield connection


def _placeholders(count: int) -> str:
    return ", ".join("?" * count)


def _entity_where(fact_filter: FactFilter) -> tuple[str, list[object]]:
    """WHERE clause (on entity alias e) and parameters keeping the matching entities."""
    clauses = ["1"]
    parameters: list[object] = []
    if fact_filter.entity_type is not None:
        clauses.append("e.type = ?")
        parameters.append(fact_filter.entity_type)
    if fact_filter.entity_ids is not None:
        ids = sorted(fact_filter.entity_ids)
        clauses.append(f"e.id IN ({_placeholders(len(ids))})" if ids else "0")
        parameters += ids
    if fact_filter.text is not None and fact_filter.text.strip():
        clauses.append(
            f"({_CONTAINS}(e.label, ?) OR EXISTS (SELECT 1 FROM fact t "
            f"WHERE t.entity_id = e.id AND {_CONTAINS}(t.value, ?)))"
        )
        parameters += [fact_filter.text.strip()] * 2
    if fact_filter.narrows_facts:
        fact_where, fact_parameters = _fact_where(fact_filter)
        clauses.append(f"EXISTS (SELECT 1 FROM fact f WHERE f.entity_id = e.id{fact_where})")
        parameters += fact_parameters
    return " AND ".join(clauses), parameters


def _fact_where(fact_filter: FactFilter) -> tuple[str, list[object]]:
    """Clauses (on fact alias f) and parameters keeping the matching facts."""
    where = ""
    parameters: list[object] = []
    if fact_filter.attribute is not None:
        where += " AND f.attribute = ?"
        parameters.append(fact_filter.attribute)
    if fact_filter.status is not None:
        where += " AND f.status = ?"
        parameters.append(fact_filter.status.value)
    if fact_filter.run_id is not None:
        where += " AND f.run_id = ?"
        parameters.append(fact_filter.run_id)
    if fact_filter.document_id is not None:
        where += " AND f.fragment_id IN (SELECT id FROM fragment WHERE document_id = ?)"
        parameters.append(fact_filter.document_id)
    return where, parameters


def _relation_where(fact_filter: FactFilter) -> tuple[str, list[object]]:
    """Clauses (on relation alias r) and parameters keeping the matching relations."""
    where = ""
    parameters: list[object] = []
    if fact_filter.status is not None:
        where += " AND r.status = ?"
        parameters.append(fact_filter.status.value)
    if fact_filter.run_id is not None:
        where += " AND r.run_id = ?"
        parameters.append(fact_filter.run_id)
    if fact_filter.document_id is not None:
        where += " AND r.fragment_id IN (SELECT id FROM fragment WHERE document_id = ?)"
        parameters.append(fact_filter.document_id)
    return where, parameters


_FACT_COLUMNS = """
    f.id, f.entity_id, f.attribute, f.value, f.unit, f.raw_text, f.fragment_id,
    d.id, d.file_name, f.run_id, f.status, f.created_at, f.reviewed_at, f.review_note
"""
_FACT_TABLES = """
    fact f JOIN fragment g ON g.id = f.fragment_id JOIN document d ON d.id = g.document_id
"""
_RELATION_COLUMNS = """
    r.id, r.type, r.source_id, r.target_id, t.label, r.fragment_id, r.run_id, r.status,
    r.reviewed_at, r.review_note
"""
_RELATION_TABLES = "relation r JOIN entity t ON t.id = r.target_id"


def _datetime(raw: str | None) -> datetime | None:
    return None if raw is None else datetime.fromisoformat(raw)


def _fact(row: tuple[Any, ...]) -> Fact:
    return Fact(
        id=row[0],
        entity_id=row[1],
        attribute=row[2],
        value=json.loads(row[3]),
        unit=row[4],
        raw_text=row[5],
        fragment_id=row[6],
        document_id=row[7],
        document_name=row[8],
        run_id=row[9],
        status=FactStatus(row[10]),
        created_at=datetime.fromisoformat(row[11]),
        reviewed_at=_datetime(row[12]),
        review_note=row[13],
    )


def _relation(row: tuple[Any, ...]) -> Relation:
    return Relation(
        id=row[0],
        type=row[1],
        source_id=row[2],
        target_id=row[3],
        target_label=row[4],
        fragment_id=row[5],
        run_id=row[6],
        status=FactStatus(row[7]),
        reviewed_at=_datetime(row[8]),
        review_note=row[9],
    )


def _bind(connection: sqlite3.Connection, binding: ProfileBinding) -> None:
    connection.execute(
        """
        INSERT INTO project_profile (id, name, version) VALUES (1, ?, ?)
        ON CONFLICT (id) DO UPDATE SET name = excluded.name, version = excluded.version
        """,
        (binding.name, binding.version),
    )


class SqliteFactStore:
    def __init__(self, projects_root: Path) -> None:
        self._root = projects_root

    def _path(self, project: ProjectName) -> Path:
        return database_path(self._root, project)

    def bound_profile(self, project: ProjectName) -> ProfileBinding | None:
        if not self._path(project).exists():
            return None  # never create a database just to read it
        with connect(self._path(project)) as connection:
            row = connection.execute("SELECT name, version FROM project_profile").fetchone()
        return None if row is None else ProfileBinding(row[0], row[1])

    def bind_profile(self, project: ProjectName, binding: ProfileBinding) -> None:
        with write_transaction(self._path(project)) as connection:
            _bind(connection, binding)

    def entity_count(self, project: ProjectName) -> int:
        if not self._path(project).exists():
            return 0
        with connect(self._path(project)) as connection:
            row = connection.execute("SELECT COUNT(*) FROM entity").fetchone()
        return int(row[0])

    def entity_types(self, project: ProjectName, entity_ids: Set[int]) -> dict[int, str]:
        if not entity_ids or not self._path(project).exists():
            return {}
        with connect(self._path(project)) as connection:
            rows = connection.execute(
                f"SELECT id, type FROM entity WHERE id IN ({_placeholders(len(entity_ids))})",
                list(entity_ids),
            ).fetchall()
        return {row[0]: row[1] for row in rows}

    def existing_fragments(self, project: ProjectName, fragment_ids: Set[int]) -> set[int]:
        if not fragment_ids or not self._path(project).exists():
            return set()
        with connect(self._path(project)) as connection:
            rows = connection.execute(
                f"SELECT id FROM fragment WHERE id IN ({_placeholders(len(fragment_ids))})",
                list(fragment_ids),
            ).fetchall()
        return {row[0] for row in rows}

    def fact_sources(self, project: ProjectName, entity_ids: Set[int]) -> set[FactSource]:
        if not entity_ids or not self._path(project).exists():
            return set()
        with connect(self._path(project)) as connection:
            rows = connection.execute(
                f"""
                SELECT DISTINCT entity_id, attribute, fragment_id FROM fact
                WHERE entity_id IN ({_placeholders(len(entity_ids))}) AND status != ?
                """,
                [*entity_ids, FactStatus.REJECTED.value],
            ).fetchall()
        return {FactSource(row[0], row[1], row[2]) for row in rows}

    def write(
        self,
        project: ProjectName,
        binding: ProfileBinding,
        run: RunInfo,
        proposal: Proposal,
    ) -> ProposalResult:
        created_at = run.created_at.isoformat()
        proposed = FactStatus.PROPOSED.value
        with write_transaction(self._path(project)) as connection:
            _bind(connection, binding)
            run_id = _inserted_id(
                connection.execute(
                    """
                    INSERT INTO run (created_at, client_name, client_version, note)
                    VALUES (?, ?, ?, ?)
                    """,
                    (created_at, run.client_name, run.client_version, run.note),
                )
            )
            entity_ids: dict[str, int] = {}
            for entity in proposal.entities:
                entity_ids[entity.key] = _inserted_id(
                    connection.execute(
                        "INSERT INTO entity (type, label, run_id, status) VALUES (?, ?, ?, ?)",
                        (entity.type, entity.label.strip(), run_id, proposed),
                    )
                )

            def resolve(ref: EntityRef) -> int:
                if ref.key is not None:
                    return entity_ids[ref.key]
                assert ref.entity_id is not None  # an EntityRef has a key or an id
                return ref.entity_id

            connection.executemany(
                """
                INSERT INTO fact (entity_id, attribute, value, unit, raw_text, fragment_id,
                    run_id, status, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        resolve(fact.entity),
                        fact.attribute,
                        json.dumps(fact.value, ensure_ascii=False),
                        fact.unit,
                        fact.raw_text,
                        fact.fragment_id,
                        run_id,
                        proposed,
                        created_at,
                    )
                    for fact in proposal.facts
                ],
            )
            existing = sorted(proposal.existing_entity_ids())
            if existing:
                # A validated entity with a new proposed fact is proposed again.
                connection.execute(
                    f"""
                    UPDATE entity SET status = ?
                    WHERE status = ? AND id IN ({_placeholders(len(existing))})
                    """,
                    [proposed, FactStatus.VALIDATED.value, *existing],
                )
            connection.executemany(
                """
                INSERT INTO relation (type, source_id, target_id, fragment_id, run_id, status)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        relation.type,
                        resolve(relation.source),
                        resolve(relation.target),
                        relation.fragment_id,
                        run_id,
                        proposed,
                    )
                    for relation in proposal.relations
                ],
            )
        return ProposalResult(run_id, entity_ids)

    def count_entities(self, project: ProjectName, fact_filter: FactFilter) -> int:
        if not self._path(project).exists():
            return 0
        where, parameters = _entity_where(fact_filter)
        with _reading(self._path(project)) as connection:
            row = connection.execute(
                f"SELECT COUNT(*) FROM entity e WHERE {where}", parameters
            ).fetchone()
        return int(row[0])

    def entities(
        self, project: ProjectName, fact_filter: FactFilter, offset: int, limit: int
    ) -> list[EntityFacts]:
        if not self._path(project).exists():
            return []
        where, parameters = _entity_where(fact_filter)
        with _reading(self._path(project)) as connection:
            entities = [
                _entity(row)
                for row in connection.execute(
                    f"""
                    SELECT e.id, e.type, e.label, e.run_id, e.status FROM entity e
                    WHERE {where} ORDER BY e.id LIMIT ? OFFSET ?
                    """,
                    [*parameters, limit, offset],
                ).fetchall()
            ]
            if not entities:
                return []
            ids = [entity.id for entity in entities]
            fact_where, fact_parameters = _fact_where(fact_filter)
            facts = [
                _fact(row)
                for row in connection.execute(
                    f"""
                    SELECT {_FACT_COLUMNS} FROM {_FACT_TABLES}
                    WHERE f.entity_id IN ({_placeholders(len(ids))}){fact_where}
                    ORDER BY f.id
                    """,
                    [*ids, *fact_parameters],
                ).fetchall()
            ]
            relation_where, relation_parameters = _relation_where(fact_filter)
            relations = [
                _relation(row)
                for row in connection.execute(
                    f"""
                    SELECT {_RELATION_COLUMNS} FROM {_RELATION_TABLES}
                    WHERE r.source_id IN ({_placeholders(len(ids))}){relation_where}
                    ORDER BY r.id
                    """,
                    [*ids, *relation_parameters],
                ).fetchall()
            ]
        return [
            EntityFacts(
                entity,
                tuple(fact for fact in facts if fact.entity_id == entity.id),
                tuple(relation for relation in relations if relation.source_id == entity.id),
            )
            for entity in entities
        ]

    def fact(self, project: ProjectName, fact_id: int) -> Fact | None:
        if not self._path(project).exists():
            return None
        with connect(self._path(project)) as connection:
            row = connection.execute(
                f"SELECT {_FACT_COLUMNS} FROM {_FACT_TABLES} WHERE f.id = ?", (fact_id,)
            ).fetchone()
        return None if row is None else _fact(row)

    def relation(self, project: ProjectName, relation_id: int) -> Relation | None:
        if not self._path(project).exists():
            return None
        with connect(self._path(project)) as connection:
            row = connection.execute(
                f"SELECT {_RELATION_COLUMNS} FROM {_RELATION_TABLES} WHERE r.id = ?",
                (relation_id,),
            ).fetchone()
        return None if row is None else _relation(row)

    def entity(self, project: ProjectName, entity_id: int) -> EntityFacts | None:
        if not self._path(project).exists():
            return None
        with connect(self._path(project)) as connection:
            row = connection.execute(
                "SELECT id, type, label, run_id, status FROM entity WHERE id = ?", (entity_id,)
            ).fetchone()
            if row is None:
                return None
            facts = connection.execute(
                f"SELECT {_FACT_COLUMNS} FROM {_FACT_TABLES} WHERE f.entity_id = ? ORDER BY f.id",
                (entity_id,),
            ).fetchall()
            relations = connection.execute(
                f"""
                SELECT {_RELATION_COLUMNS} FROM {_RELATION_TABLES}
                WHERE r.source_id = ? ORDER BY r.id
                """,
                (entity_id,),
            ).fetchall()
        return EntityFacts(
            _entity(row), tuple(_fact(f) for f in facts), tuple(_relation(r) for r in relations)
        )

    def relations_of(self, project: ProjectName, entity_id: int) -> list[Relation]:
        if not self._path(project).exists():
            return []
        with connect(self._path(project)) as connection:
            rows = connection.execute(
                f"""
                SELECT {_RELATION_COLUMNS} FROM {_RELATION_TABLES}
                WHERE r.source_id = :entity OR r.target_id = :entity ORDER BY r.id
                """,
                {"entity": entity_id},
            ).fetchall()
        return [_relation(row) for row in rows]

    def apply_review(self, project: ProjectName, review: Review) -> None:
        reviewed_at = review.reviewed_at.isoformat()

        def rows(changes: tuple[StatusChange, ...]) -> list[tuple[object, ...]]:
            return [(c.status.value, reviewed_at, review.note, c.id) for c in changes]

        with write_transaction(self._path(project)) as connection:
            connection.executemany(
                "UPDATE fact SET status = ?, reviewed_at = ?, review_note = ? WHERE id = ?",
                rows(review.facts),
            )
            connection.executemany(
                "UPDATE relation SET status = ?, reviewed_at = ?, review_note = ? WHERE id = ?",
                rows(review.relations),
            )
            connection.executemany(
                "UPDATE entity SET status = ? WHERE id = ?",
                [(c.status.value, c.id) for c in review.entities],
            )

    def status_counts(self, project: ProjectName) -> list[StatusCount]:
        if not self._path(project).exists():
            return []
        with connect(self._path(project)) as connection:
            rows = connection.execute(
                "SELECT type, status, COUNT(*) FROM entity GROUP BY type, status ORDER BY type"
            ).fetchall()
        return [StatusCount(row[0], FactStatus(row[1]), row[2]) for row in rows]

    def runs(self, project: ProjectName) -> list[Run]:
        if not self._path(project).exists():
            return []
        with connect(self._path(project)) as connection:
            rows = connection.execute(
                "SELECT id, created_at, client_name, client_version, note FROM run ORDER BY id"
            ).fetchall()
        return [
            Run(row[0], RunInfo(datetime.fromisoformat(row[1]), row[2], row[3], row[4]))
            for row in rows
        ]

    def review_progress(self, project: ProjectName) -> ReviewProgress:
        if not self._path(project).exists():
            return ReviewProgress()
        with connect(self._path(project)) as connection:
            facts = connection.execute("SELECT status, COUNT(*) FROM fact GROUP BY status")
            fact_counts = _review_counts(facts.fetchall())
            relations = connection.execute("SELECT status, COUNT(*) FROM relation GROUP BY status")
            relation_counts = _review_counts(relations.fetchall())
        return ReviewProgress(fact_counts, relation_counts)


def _review_counts(rows: list[tuple[Any, ...]]) -> ReviewCounts:
    by_status = {FactStatus(row[0]): int(row[1]) for row in rows}
    return ReviewCounts(
        by_status.get(FactStatus.PROPOSED, 0),
        by_status.get(FactStatus.VALIDATED, 0),
        by_status.get(FactStatus.REJECTED, 0),
    )


def _entity(row: tuple[Any, ...]) -> Entity:
    return Entity(row[0], row[1], row[2], row[3], FactStatus(row[4]))


def _inserted_id(cursor: sqlite3.Cursor) -> int:
    assert cursor.lastrowid is not None
    return cursor.lastrowid
