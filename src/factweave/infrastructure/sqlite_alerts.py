"""Alerts of the checks in projects/<name>/db.sqlite (spec: checks.md, Storage)."""

import json
import sqlite3
from collections.abc import Sequence, Set
from datetime import datetime
from pathlib import Path
from typing import Any

from factweave.domain.checks import (
    Alert,
    AlertFact,
    AlertFilter,
    AlertFinding,
    AlertPage,
    Severity,
    SeverityCounts,
)
from factweave.domain.documents import CodeLocation
from factweave.domain.facts import FactStatus
from factweave.domain.projects import ProjectName
from factweave.infrastructure.sqlite_documents import connect, database_path, write_transaction

_RANK = "CASE a.severity WHEN 'error' THEN 0 WHEN 'warning' THEN 1 ELSE 2 END"
_COLUMNS = """
    a.id, a.check_id, a.severity, a.message, a.fact_ids, a.entity_ids, a.created_at,
    a.dismissed_at, a.dismiss_note
"""


def _ids(ids: Set[int]) -> str:
    """The stored form of a set of ids: a sorted JSON array, part of the alert key."""
    return json.dumps(sorted(ids))


def _where(alert_filter: AlertFilter) -> tuple[str, list[object]]:
    clauses = ["1"]
    parameters: list[object] = []
    if alert_filter.severity is not None:
        clauses.append("a.severity = ?")
        parameters.append(alert_filter.severity.value)
    if alert_filter.check_id is not None:
        clauses.append("a.check_id = ?")
        parameters.append(alert_filter.check_id)
    if not alert_filter.include_dismissed:
        clauses.append("a.dismissed_at IS NULL")
    return " AND ".join(clauses), parameters


def _placeholders(count: int) -> str:
    return ", ".join("?" * count)


class SqliteAlertStore:
    def __init__(self, projects_root: Path) -> None:
        self._root = projects_root

    def _path(self, project: ProjectName) -> Path:
        return database_path(self._root, project)

    def replace(
        self,
        project: ProjectName,
        check_ids: Set[str],
        findings: Sequence[AlertFinding],
        now: datetime,
    ) -> None:
        if not check_ids and not findings:
            return
        found = {(f.check_id, _ids(f.fact_ids)): f for f in findings}
        with write_transaction(self._path(project)) as connection:
            stored = connection.execute(
                f"SELECT id, check_id, fact_ids FROM alert "
                f"WHERE check_id IN ({_placeholders(len(check_ids))})",
                sorted(check_ids),
            ).fetchall()
            kept: set[tuple[str, str]] = set()
            for alert_id, check_id, fact_ids in stored:
                finding = found.get((check_id, fact_ids))
                if finding is None:
                    connection.execute("DELETE FROM alert WHERE id = ?", (alert_id,))
                    continue
                kept.add((check_id, fact_ids))
                connection.execute(
                    "UPDATE alert SET severity = ?, message = ?, entity_ids = ? WHERE id = ?",
                    (
                        finding.severity.value,
                        finding.message,
                        _ids(finding.entity_ids),
                        alert_id,
                    ),
                )
            connection.executemany(
                """
                INSERT INTO alert (check_id, severity, message, fact_ids, entity_ids, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        finding.check_id,
                        finding.severity.value,
                        finding.message,
                        key[1],
                        _ids(finding.entity_ids),
                        now.isoformat(),
                    )
                    for key, finding in found.items()
                    if key not in kept
                ],
            )

    def alerts(
        self, project: ProjectName, alert_filter: AlertFilter, offset: int, limit: int
    ) -> AlertPage:
        if not self._path(project).exists():
            return AlertPage()
        where, parameters = _where(alert_filter)
        with connect(self._path(project)) as connection:
            total = int(
                connection.execute(
                    f"SELECT COUNT(*) FROM alert a WHERE {where}", parameters
                ).fetchone()[0]
            )
            rows = connection.execute(
                f"SELECT {_COLUMNS} FROM alert a WHERE {where} "
                f"ORDER BY {_RANK}, a.id LIMIT ? OFFSET ?",
                [*parameters, limit, offset],
            ).fetchall()
            alerts = _alerts(connection, rows)
        next_offset = offset + len(alerts)
        return AlertPage(alerts, total, next_offset if next_offset < total else None)

    def alert(self, project: ProjectName, alert_id: int) -> Alert | None:
        if not self._path(project).exists():
            return None
        with connect(self._path(project)) as connection:
            rows = connection.execute(
                f"SELECT {_COLUMNS} FROM alert a WHERE a.id = ?", (alert_id,)
            ).fetchall()
            alerts = _alerts(connection, rows)
        return alerts[0] if alerts else None

    def counts(self, project: ProjectName) -> SeverityCounts:
        if not self._path(project).exists():
            return SeverityCounts()
        with connect(self._path(project)) as connection:
            rows = connection.execute(
                """
                SELECT CASE WHEN dismissed_at IS NULL THEN severity ELSE 'dismissed' END,
                       COUNT(*)
                FROM alert GROUP BY 1
                """
            ).fetchall()
        by_kind = {row[0]: int(row[1]) for row in rows}
        return SeverityCounts(
            error=by_kind.get("error", 0),
            warning=by_kind.get("warning", 0),
            info=by_kind.get("info", 0),
            dismissed=by_kind.get("dismissed", 0),
        )

    def set_dismissed(
        self, project: ProjectName, alert_id: int, at: datetime | None, note: str | None
    ) -> None:
        with write_transaction(self._path(project)) as connection:
            connection.execute(
                "UPDATE alert SET dismissed_at = ?, dismiss_note = ? WHERE id = ?",
                (None if at is None else at.isoformat(), note, alert_id),
            )

    def open_alerts_by_entity(self, project: ProjectName) -> dict[int, int]:
        if not self._path(project).exists():
            return {}
        with connect(self._path(project)) as connection:
            rows = connection.execute(
                """
                SELECT e.value, COUNT(*) FROM alert a, json_each(a.entity_ids) e
                WHERE a.dismissed_at IS NULL GROUP BY e.value
                """
            ).fetchall()
        return {int(row[0]): int(row[1]) for row in rows}


def _alerts(connection: sqlite3.Connection, rows: list[tuple[Any, ...]]) -> list[Alert]:
    """Alerts from their rows, each with its facts as they are now."""
    fact_ids = sorted({fact_id for row in rows for fact_id in json.loads(row[4])})
    facts: dict[int, AlertFact] = {}
    if fact_ids:
        for row in connection.execute(
            f"""
            SELECT f.id, f.entity_id, f.attribute, f.fragment_id, d.id, d.file_name, f.status,
                   f.raw_text, g.language, g.path, g.line_start, g.line_end
            FROM fact f JOIN fragment g ON g.id = f.fragment_id
                 JOIN document d ON d.id = g.document_id
            WHERE f.id IN ({_placeholders(len(fact_ids))})
            """,
            fact_ids,
        ).fetchall():
            facts[row[0]] = AlertFact(
                row[0],
                row[1],
                row[2],
                row[3],
                row[4],
                row[5],
                FactStatus(row[6]),
                row[7],
                None if row[8] is None else CodeLocation(row[8], row[9], row[10], row[11]),
            )
    return [
        Alert(
            id=row[0],
            check_id=row[1],
            severity=Severity(row[2]),
            message=row[3],
            facts=tuple(facts[i] for i in json.loads(row[4]) if i in facts),
            entity_ids=tuple(json.loads(row[5])),
            created_at=datetime.fromisoformat(row[6]),
            dismissed_at=None if row[7] is None else datetime.fromisoformat(row[7]),
            dismiss_note=row[8],
        )
        for row in rows
    ]
