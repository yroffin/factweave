"""Use cases of the deterministic checks and their alerts (spec: docs/specs/checks.md).

Checks only read facts and relations and only write alerts. Dismissing an alert is a
UI action; MCP clients run the checks and list the alerts.
"""

from dataclasses import dataclass

from factweave.application.locks import ProjectLocks
from factweave.application.reading import InvalidArgumentError, check_page
from factweave.domain.checks import (
    AlertFilter,
    AlertNotFoundError,
    AlertNotOpenError,
    AlertNotOpenReason,
    AlertPage,
    AlertStore,
    CheckRunner,
    Severity,
    SeverityCounts,
    keep_first_per_key,
)
from factweave.domain.documents import Clock
from factweave.domain.facts import FactStore
from factweave.domain.profiles import ProfileRepository
from factweave.domain.projects import ProjectName

DEFAULT_ALERTS_PER_LIST = 20
MAX_ALERTS_PER_LIST = 50


def parse_severity(raw: str | None) -> Severity | None:
    """A severity filter; raise InvalidArgumentError for an unknown severity."""
    if raw is None:
        return None
    try:
        return Severity(raw)
    except ValueError as error:
        allowed = ", ".join(severity.value for severity in Severity)
        raise InvalidArgumentError.not_one_of("severity", allowed, raw) from error


def unimplemented_checks(profiles: ProfileRepository, runner: CheckRunner) -> list[str]:
    """`<profile>.<check id>` for each check of a profile that core cannot run, in
    profile order: run_checks skips them."""
    return [
        f"{name}.{check.id}"
        for name in profiles.names()
        for check in profiles.get(name).checks
        if check.id not in runner.implemented(name)
    ]


@dataclass(frozen=True)
class ChecksResult:
    check_ids: tuple[str, ...]
    """The checks that ran, in profile order."""
    counts: SeverityCounts
    """Open alerts by severity after the run (every check), and dismissed ones."""
    page: AlertPage
    """The first open alerts."""
    skipped: tuple[str, ...] = ()
    """The checks of the profile core does not implement, in profile order."""


class RunChecks:
    """Run every check of the project's profile that core implements, and make their
    alerts the ones found (AlertStore.replace): a dismissed alert stays dismissed while
    the same facts produce it.

    A project bound to no profile yet runs nothing. Raises
    ProfileNotFoundError when its profile is no longer loaded. Holds the project lock:
    a review or a proposal cannot change the facts while they are compared.
    """

    def __init__(
        self,
        profiles: ProfileRepository,
        facts: FactStore,
        runner: CheckRunner,
        alerts: AlertStore,
        clock: Clock,
        locks: ProjectLocks,
    ) -> None:
        self._profiles = profiles
        self._facts = facts
        self._runner = runner
        self._alerts = alerts
        self._clock = clock
        self._locks = locks

    def execute(self, project: ProjectName, limit: int = DEFAULT_ALERTS_PER_LIST) -> ChecksResult:
        check_page(0, limit, MAX_ALERTS_PER_LIST)
        with self._locks.hold(project):
            binding = self._facts.bound_profile(project)
            ran: tuple[str, ...] = ()
            skipped: tuple[str, ...] = ()
            if binding is not None:
                profile = self._profiles.get(binding.name)
                implemented = self._runner.implemented(profile.name)
                checks = [check for check in profile.checks if check.id in implemented]
                findings = keep_first_per_key(self._runner.run(project, profile, checks))
                ran = tuple(check.id for check in checks)
                skipped = tuple(c.id for c in profile.checks if c.id not in implemented)
                self._alerts.replace(project, set(ran), findings, self._clock.now())
            page = self._alerts.alerts(project, AlertFilter(), 0, limit)
            return ChecksResult(ran, self._alerts.counts(project), page, skipped)


class ListAlerts:
    """Alerts of a project, most severe first, filtered and paginated. Raises
    InvalidArgumentError."""

    def __init__(self, alerts: AlertStore) -> None:
        self._alerts = alerts

    def execute(
        self,
        project: ProjectName,
        alert_filter: AlertFilter,
        offset: int = 0,
        limit: int = DEFAULT_ALERTS_PER_LIST,
    ) -> AlertPage:
        check_page(offset, limit, MAX_ALERTS_PER_LIST)
        return self._alerts.alerts(project, alert_filter, offset, limit)

    def counts(self, project: ProjectName) -> SeverityCounts:
        return self._alerts.counts(project)

    def open_by_entity(self, project: ProjectName) -> dict[int, int]:
        """Entity id -> number of open alerts citing it (the Facts page badges)."""
        return dict(self._alerts.open_alerts_by_entity(project))


def _note(note: str | None) -> str | None:
    return note.strip() or None if note is not None else None


class DismissAlert:
    """Dismiss an open alert with an optional note, or restore a dismissed one (undo).
    UI only. Raises AlertNotFoundError or AlertNotOpenError."""

    def __init__(self, alerts: AlertStore, clock: Clock, locks: ProjectLocks) -> None:
        self._alerts = alerts
        self._clock = clock
        self._locks = locks

    def dismiss(self, project: ProjectName, alert_id: int, note: str | None = None) -> None:
        with self._locks.hold(project):
            alert = self._alerts.alert(project, alert_id)
            if alert is None:
                raise AlertNotFoundError(alert_id)
            if alert.dismissed:
                raise AlertNotOpenError(AlertNotOpenReason.ALREADY_DISMISSED, alert_id)
            self._alerts.set_dismissed(project, alert_id, self._clock.now(), _note(note))

    def undo(self, project: ProjectName, alert_id: int) -> None:
        with self._locks.hold(project):
            alert = self._alerts.alert(project, alert_id)
            if alert is None:
                raise AlertNotFoundError(alert_id)
            if not alert.dismissed:
                raise AlertNotOpenError(AlertNotOpenReason.NOT_DISMISSED, alert_id)
            self._alerts.set_dismissed(project, alert_id, None, None)
