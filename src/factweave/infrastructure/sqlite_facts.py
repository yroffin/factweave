"""Entities, facts, relations and runs in projects/<name>/db.sqlite (spec: facts.md)."""

import json
import sqlite3
from collections.abc import Set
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
    RunInfo,
)
from factweave.domain.projects import ProjectName
from factweave.infrastructure.sqlite_documents import connect, database_path, write_transaction


def _placeholders(count: int) -> str:
    return ", ".join("?" * count)


def _entity_where(fact_filter: FactFilter) -> tuple[str, list[object]]:
    """WHERE clause (on entity alias e) and parameters keeping the matching entities."""
    clauses = ["1"]
    parameters: list[object] = []
    if fact_filter.entity_type is not None:
        clauses.append("e.type = ?")
        parameters.append(fact_filter.entity_type)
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
    return where, parameters


def _fact(row: tuple[Any, ...]) -> Fact:
    return Fact(
        id=row[0],
        entity_id=row[1],
        attribute=row[2],
        value=json.loads(row[3]),
        unit=row[4],
        raw_text=row[5],
        fragment_id=row[6],
        document_name=row[7],
        run_id=row[8],
        status=FactStatus(row[9]),
        created_at=datetime.fromisoformat(row[10]),
    )


def _relation(row: tuple[Any, ...]) -> Relation:
    return Relation(
        id=row[0],
        type=row[1],
        source_id=row[2],
        target_id=row[3],
        fragment_id=row[4],
        run_id=row[5],
        status=FactStatus(row[6]),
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
            connection.execute(
                """
                INSERT INTO project_profile (id, name, version) VALUES (1, ?, ?)
                ON CONFLICT (id) DO UPDATE SET name = excluded.name, version = excluded.version
                """,
                (binding.name, binding.version),
            )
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
        with connect(self._path(project)) as connection:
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
        with connect(self._path(project)) as connection:
            entities = [
                Entity(row[0], row[1], row[2], row[3], FactStatus(row[4]))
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
                    SELECT f.id, f.entity_id, f.attribute, f.value, f.unit, f.raw_text,
                        f.fragment_id, d.file_name, f.run_id, f.status, f.created_at
                    FROM fact f
                    JOIN fragment g ON g.id = f.fragment_id
                    JOIN document d ON d.id = g.document_id
                    WHERE f.entity_id IN ({_placeholders(len(ids))}){fact_where}
                    ORDER BY f.id
                    """,
                    [*ids, *fact_parameters],
                ).fetchall()
            ]
            relation_where = "" if fact_filter.status is None else " AND r.status = ?"
            relation_parameters = [] if fact_filter.status is None else [fact_filter.status.value]
            relations = [
                _relation(row)
                for row in connection.execute(
                    f"""
                    SELECT r.id, r.type, r.source_id, r.target_id, r.fragment_id, r.run_id,
                        r.status
                    FROM relation r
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


def _inserted_id(cursor: sqlite3.Cursor) -> int:
    assert cursor.lastrowid is not None
    return cursor.lastrowid
