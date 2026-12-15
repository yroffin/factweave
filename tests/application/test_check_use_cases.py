"""Running the checks, listing and dismissing alerts, with in-memory ports."""

from dataclasses import replace

import pytest
from fakes import (
    FIXED_NOW,
    FakeCheckRunner,
    FixedClock,
    InMemoryAlertStore,
    InMemoryFactStore,
    InMemoryProfileRepository,
    sample_profile,
)

from factweave.application.checks import (
    DismissAlert,
    ListAlerts,
    RunChecks,
    parse_severity,
    unimplemented_checks,
)
from factweave.application.locks import ProjectLocks
from factweave.application.reading import InvalidArgumentError
from factweave.domain.checks import (
    AlertFilter,
    AlertFinding,
    AlertNotFoundError,
    AlertNotOpenError,
    Severity,
    SeverityCounts,
)
from factweave.domain.facts import ProfileBinding
from factweave.domain.profiles import CheckSpec, ProfileNotFoundError
from factweave.domain.projects import ProjectName

DEMO = ProjectName("demo")
PROFILE = replace(
    sample_profile(),
    checks=(
        CheckSpec("weights_sum_to_100", "error", "Weights sum to 100."),
        CheckSpec("conflicting_values", "warning", "Two values."),
        CheckSpec("unresolved_reference", "info", "Not implemented."),
    ),
)


def finding(check: str, *fact_ids: int, severity: Severity = Severity.WARNING) -> AlertFinding:
    return AlertFinding(check, severity, f"{check} on {fact_ids}", frozenset(fact_ids))


class World:
    def __init__(self) -> None:
        self.facts = InMemoryFactStore()
        self.facts.bindings[DEMO] = ProfileBinding("tender", 1)
        self.runner = FakeCheckRunner("weights_sum_to_100", "conflicting_values", "not_in_profile")
        self.alerts = InMemoryAlertStore()
        self.profiles = InMemoryProfileRepository(PROFILE)
        locks = ProjectLocks()
        self.run = RunChecks(
            self.profiles, self.facts, self.runner, self.alerts, FixedClock(), locks
        )
        self.list = ListAlerts(self.alerts)
        self.dismiss = DismissAlert(self.alerts, FixedClock(), locks)


@pytest.fixture
def world() -> World:
    return World()


def test_runs_the_implemented_checks_of_the_profile_only(world: World) -> None:
    world.runner.findings["not_in_profile"] = [finding("not_in_profile", 9)]
    result = world.run.execute(DEMO)
    assert world.runner.ran == [["weights_sum_to_100", "conflicting_values"]]
    assert result.check_ids == ("weights_sum_to_100", "conflicting_values")
    assert result.skipped == ("unresolved_reference",)
    assert result.page.total == 0


def test_checks_implemented_for_another_profile_are_skipped() -> None:
    world = World()
    world.runner.profiles = frozenset({"audit"})
    result = world.run.execute(DEMO)
    assert world.runner.ran == [[]]
    assert result.check_ids == ()
    assert result.skipped == ("weights_sum_to_100", "conflicting_values", "unresolved_reference")


def test_unimplemented_checks_are_named_by_profile(world: World) -> None:
    assert unimplemented_checks(world.profiles, world.runner) == ["tender.unresolved_reference"]


def test_counts_by_severity_and_first_page_most_severe_first(world: World) -> None:
    world.runner.findings["conflicting_values"] = [finding("conflicting_values", 1, 2)]
    world.runner.findings["weights_sum_to_100"] = [
        finding("weights_sum_to_100", 3, severity=Severity.ERROR)
    ]
    result = world.run.execute(DEMO)
    assert result.counts == SeverityCounts(error=1, warning=1, info=0, dismissed=0)
    assert [a.check_id for a in result.page.alerts] == ["weights_sum_to_100", "conflicting_values"]
    assert result.page.alerts[0].created_at == FIXED_NOW


def test_a_project_without_profile_runs_nothing(world: World) -> None:
    del world.facts.bindings[DEMO]
    result = world.run.execute(DEMO)
    assert (result.check_ids, result.page.total, world.runner.ran) == ((), 0, [])


def test_a_profile_no_longer_loaded_is_an_error(world: World) -> None:
    world.facts.bindings[DEMO] = ProfileBinding("gone", 1)
    with pytest.raises(ProfileNotFoundError):
        world.run.execute(DEMO)


def test_the_same_finding_twice_gives_one_alert(world: World) -> None:
    world.runner.findings["conflicting_values"] = [
        finding("conflicting_values", 1, 2),
        finding("conflicting_values", 2, 1),
    ]
    assert world.run.execute(DEMO).page.total == 1


def test_dismiss_and_undo(world: World) -> None:
    world.runner.findings["conflicting_values"] = [finding("conflicting_values", 1, 2)]
    [alert] = world.run.execute(DEMO).page.alerts
    world.dismiss.dismiss(DEMO, alert.id, "  same person, two wordings  ")
    assert world.list.execute(DEMO, AlertFilter()).total == 0
    [dismissed] = world.list.execute(DEMO, AlertFilter(include_dismissed=True)).alerts
    assert (dismissed.dismissed_at, dismissed.dismiss_note) == (
        FIXED_NOW,
        "same person, two wordings",
    )
    assert world.list.counts(DEMO).dismissed == 1
    with pytest.raises(AlertNotOpenError, match="already dismissed"):
        world.dismiss.dismiss(DEMO, alert.id)
    world.dismiss.undo(DEMO, alert.id)
    [restored] = world.list.execute(DEMO, AlertFilter()).alerts
    assert (restored.dismissed_at, restored.dismiss_note) == (None, None)
    with pytest.raises(AlertNotOpenError, match="nothing to undo"):
        world.dismiss.undo(DEMO, alert.id)
    with pytest.raises(AlertNotFoundError, match="Alert 99 not found"):
        world.dismiss.dismiss(DEMO, 99)


def test_filters_and_pages(world: World) -> None:
    world.runner.findings["conflicting_values"] = [
        finding("conflicting_values", i) for i in range(1, 4)
    ]
    world.runner.findings["weights_sum_to_100"] = [
        finding("weights_sum_to_100", 9, severity=Severity.ERROR)
    ]
    world.run.execute(DEMO)
    page = world.list.execute(DEMO, AlertFilter(severity=Severity.WARNING), 0, 2)
    assert (len(page.alerts), page.total, page.next_offset) == (2, 3, 2)
    only = world.list.execute(DEMO, AlertFilter(check_id="weights_sum_to_100"))
    assert [a.check_id for a in only.alerts] == ["weights_sum_to_100"]
    with pytest.raises(InvalidArgumentError, match="limit: must be between 1 and 50, got 51"):
        world.list.execute(DEMO, AlertFilter(), 0, 51)


def test_parse_severity() -> None:
    assert parse_severity(None) is None
    assert parse_severity("error") is Severity.ERROR
    with pytest.raises(
        InvalidArgumentError,
        match="severity: must be one of info, warning, error, got 'fatal'",
    ):
        parse_severity("fatal")
