"""One lock per project for the changes that must not interleave.

`core` is a single process (one uvicorn worker, ADR 0001). Deleting a document or a
project checks that nothing is importing; an upload or a re-import starting between
that check and the deletion would import into something being deleted. Use cases that
start an import or delete hold the project's lock. Reads never take it.
"""

import threading
from collections.abc import Iterator
from contextlib import contextmanager

from factweave.domain.projects import ProjectName


class ProjectLocks:
    def __init__(self) -> None:
        self._guard = threading.Lock()
        self._locks: dict[ProjectName, threading.Lock] = {}

    @contextmanager
    def hold(self, project: ProjectName) -> Iterator[None]:
        with self._guard:
            lock = self._locks.setdefault(project, threading.Lock())
        with lock:
            yield
