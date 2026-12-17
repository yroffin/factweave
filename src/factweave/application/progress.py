"""Where running imports stand, kept in memory (spec: docs/specs/documents.md, Import).

core is one process and an import does not survive a restart (it ends `Import
interrupted`), so the stage of an import is never stored.
"""

import threading
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum

from factweave.domain.documents import Clock, ImportDurations
from factweave.domain.projects import ProjectName


class ImportStage(StrEnum):
    SENDING = "sending"
    WAITING = "waiting"
    CONVERTING = "converting"
    CUTTING = "cutting"
    """code-ingest cuts a code archive."""
    STORING = "storing"


@dataclass(frozen=True)
class ImportProgress:
    """Where one import stands, as a page shows it."""

    stage: ImportStage
    queue_position: int | None
    elapsed_seconds: int
    """Time since the stage started."""


@dataclass
class _Entry:
    stage: ImportStage
    queue_position: int | None
    since: datetime
    started: dict[ImportStage, datetime] = field(default_factory=dict)


def _seconds(start: datetime, end: datetime) -> int:
    return max(0, round((end - start).total_seconds()))


class ImportProgressBoard:
    """The stage of every running import; safe to read while import threads write it."""

    def __init__(self, clock: Clock) -> None:
        self._clock = clock
        self._lock = threading.Lock()
        self._entries: dict[tuple[ProjectName, int], _Entry] = {}

    def enter(
        self,
        project: ProjectName,
        document_id: int,
        stage: ImportStage,
        queue_position: int | None = None,
    ) -> None:
        """Record the stage; staying in a stage keeps its start and updates the position."""
        now = self._clock.now()
        with self._lock:
            entry = self._entries.get((project, document_id))
            if entry is None:
                entry = _Entry(stage, queue_position, now)
                self._entries[(project, document_id)] = entry
            elif entry.stage is not stage:
                entry.stage, entry.since = stage, now
            entry.queue_position = queue_position
            entry.started.setdefault(stage, now)

    def read(self, project: ProjectName, document_id: int) -> ImportProgress | None:
        now = self._clock.now()
        with self._lock:
            entry = self._entries.get((project, document_id))
            if entry is None:
                return None
            return ImportProgress(entry.stage, entry.queue_position, _seconds(entry.since, now))

    def durations(self, project: ProjectName, document_id: int) -> ImportDurations:
        """Wait and conversion so far: a stage the converter did not report takes no time.
        A code archive never waits: its conversion is the time code-ingest cut it."""
        now = self._clock.now()
        with self._lock:
            started = self._entries[(project, document_id)].started
            submitted = (
                started.get(ImportStage.CUTTING)
                or started.get(ImportStage.WAITING)
                or started.get(ImportStage.SENDING, now)
            )
            converting = started.get(ImportStage.CONVERTING) or started.get(
                ImportStage.CUTTING, submitted
            )
            converted = started.get(ImportStage.STORING, now)
        return ImportDurations(_seconds(submitted, converting), _seconds(converting, converted))

    def forget(self, project: ProjectName, document_id: int) -> None:
        with self._lock:
            self._entries.pop((project, document_id), None)


class BoardProgress:
    """Reports what a converter says about one import to the board."""

    def __init__(self, board: ImportProgressBoard, project: ProjectName, document_id: int) -> None:
        self._board = board
        self._project = project
        self._document_id = document_id

    def waiting(self, queue_position: int | None) -> None:
        self._board.enter(self._project, self._document_id, ImportStage.WAITING, queue_position)

    def converting(self) -> None:
        self._board.enter(self._project, self._document_id, ImportStage.CONVERTING)


class CodeBoardProgress:
    """Reports what the code cutter says about one import to the board: it does not
    queue; converting is cutting."""

    def __init__(self, board: ImportProgressBoard, project: ProjectName, document_id: int) -> None:
        self._board = board
        self._project = project
        self._document_id = document_id

    def waiting(self, queue_position: int | None) -> None:
        pass

    def converting(self) -> None:
        self._board.enter(self._project, self._document_id, ImportStage.CUTTING)
