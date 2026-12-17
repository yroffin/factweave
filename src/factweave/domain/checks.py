"""Deterministic checks and the alerts they raise (spec: docs/specs/checks.md).

A check compares stored facts and relations; same data, same alerts. An alert is known
by its check and the ids of the facts that produce it: a person's dismissal holds as
long as a run finds the same facts again.
"""

from collections.abc import Mapping, Sequence, Set
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Protocol

from factweave.domain.documents import CodeLocation
from factweave.domain.facts import FactStatus
from factweave.domain.profiles import CheckSpec, Profile
from factweave.domain.projects import ProjectName


class Severity(StrEnum):
    """How serious an alert is; most severe last, like the profile's vocabulary."""

    INFO = "info"
    WARNING = "warning"
    ERROR = "error"

    @property
    def rank(self) -> int:
        """0 for the most severe: alerts are listed by rank."""
        return (Severity.ERROR, Severity.WARNING, Severity.INFO).index(self)


@dataclass(frozen=True)
class AlertFinding:
    """What one check found in one run; not stored yet."""

    check_id: str
    severity: Severity
    message: str
    fact_ids: frozenset[int]
    """The facts producing it: never empty, they give the sources."""
    entity_ids: frozenset[int] = frozenset()

    def __post_init__(self) -> None:
        if not self.fact_ids:
            raise ValueError("an alert cites at least one fact")

    @property
    def key(self) -> "AlertKey":
        return AlertKey(self.check_id, self.fact_ids)


@dataclass(frozen=True)
class AlertKey:
    """Same check, same facts: the same alert from one run to the next."""

    check_id: str
    fact_ids: frozenset[int]


@dataclass(frozen=True)
class AlertFact:
    """A fact an alert cites, with where it comes from."""

    fact_id: int
    entity_id: int
    attribute: str
    fragment_id: int
    document_id: int
    document_name: str
    status: FactStatus
    """As now: a fact may be reviewed after the run."""
    raw_text: str | None = None
    code: CodeLocation | None = None
    """Where the cited fragment sits in a code archive; None for a docling fragment."""


@dataclass(frozen=True)
class Alert:
    id: int
    check_id: str
    severity: Severity
    message: str
    facts: tuple[AlertFact, ...]
    """In fact id order."""
    entity_ids: tuple[int, ...]
    """In id order."""
    created_at: datetime
    """When a run first raised it."""
    dismissed_at: datetime | None = None
    dismiss_note: str | None = None

    @property
    def dismissed(self) -> bool:
        return self.dismissed_at is not None

    @property
    def proposed_count(self) -> int:
        """How many of its facts are still proposed (not reviewed)."""
        return sum(1 for fact in self.facts if fact.status is FactStatus.PROPOSED)


@dataclass(frozen=True)
class AlertFilter:
    severity: Severity | None = None
    check_id: str | None = None
    include_dismissed: bool = False


@dataclass(frozen=True)
class AlertPage:
    alerts: list[Alert] = field(default_factory=list)
    total: int = 0
    """Alerts matching the filter."""
    next_offset: int | None = None


@dataclass(frozen=True)
class SeverityCounts:
    """Open alerts by severity, and how many are dismissed."""

    error: int = 0
    warning: int = 0
    info: int = 0
    dismissed: int = 0


def keep_first_per_key(findings: Sequence[AlertFinding]) -> list[AlertFinding]:
    """The findings without repeats of one alert key (the first one wins)."""
    seen: set[AlertKey] = set()
    kept = []
    for finding in findings:
        if finding.key not in seen:
            seen.add(finding.key)
            kept.append(finding)
    return kept


class AlertNotFoundError(Exception):
    def __init__(self, alert_id: int) -> None:
        super().__init__(f"Alert {alert_id} not found")
        self.alert_id = alert_id


class AlertNotOpenReason(StrEnum):
    ALREADY_DISMISSED = "already_dismissed"
    NOT_DISMISSED = "not_dismissed"


class AlertNotOpenError(Exception):
    """Dismissing a dismissed alert, or restoring an open one."""

    def __init__(self, reason: AlertNotOpenReason, alert_id: int) -> None:
        if reason is AlertNotOpenReason.ALREADY_DISMISSED:
            message = f"Alert {alert_id} is already dismissed"
        else:
            message = f"Alert {alert_id} is not dismissed: nothing to undo"
        super().__init__(message)
        self.reason = reason
        self.alert_id = alert_id


class CheckRunner(Protocol):
    """The check implementations of core, by profile and check id: an implementation
    serves the profiles it declares, a generic one serves every profile."""

    def implemented(self, profile: str) -> Set[str]:
        """The check ids core can run for this profile."""
        ...

    def run(
        self, project: ProjectName, profile: Profile, checks: Sequence[CheckSpec]
    ) -> list[AlertFinding]:
        """Run these checks (all implemented for the profile) on the facts and
        relations of the project that are not rejected; severity comes from each check
        unless its rule says otherwise."""
        ...


class AlertStore(Protocol):
    """Alerts of each project."""

    def replace(
        self,
        project: ProjectName,
        check_ids: Set[str],
        findings: Sequence[AlertFinding],
        now: datetime,
    ) -> None:
        """Make the alerts of these checks the findings, atomically: an alert whose key
        is found again is kept (with its id and dismissal) and gets the new message and
        severity; one not found again is deleted; a new key is stored open, at `now`.
        Alerts of other checks are left alone."""
        ...

    def alerts(
        self, project: ProjectName, alert_filter: AlertFilter, offset: int, limit: int
    ) -> AlertPage:
        """Matching alerts, most severe first, then by id."""
        ...

    def alert(self, project: ProjectName, alert_id: int) -> Alert | None: ...

    def counts(self, project: ProjectName) -> SeverityCounts: ...

    def set_dismissed(
        self, project: ProjectName, alert_id: int, at: datetime | None, note: str | None
    ) -> None:
        """Dismiss (`at` set) or restore (`at` None, note cleared) an alert."""
        ...

    def open_alerts_by_entity(self, project: ProjectName) -> Mapping[int, int]:
        """For each entity cited by an open alert, how many open alerts cite it."""
        ...
