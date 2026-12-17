"""The Alerts page, and the checks on the Facts page (spec: ui.md, Alerts page)."""

from collections.abc import Callable

import pytest
from conftest import UiWorld
from nicegui import ui
from nicegui.testing import user_simulation
from test_facts_page import DEMO, count, fact_ids, open_facts, seed, tab_text, texts, until

from factweave.domain.checks import AlertFilter
from factweave.infrastructure.web.alerts_page import counts_text
from factweave.infrastructure.web.facts_page import checks_summary
from factweave.infrastructure.web.i18n import t

pytestmark = pytest.mark.anyio

MakeUi = Callable[..., UiWorld]
DURATION = (
    "Vigy (consultation), execution_duration: 12 months (rc.pdf p. 2, cctp.pdf p. 1) "
    "vs 10 months (cctp.pdf p. 2)"
)


def test_summaries() -> None:
    assert checks_summary(1, 2, 0) == "Checks run: 1 error, 2 warnings, 0 info"
    assert checks_summary(0, 1, 3) == "Checks run: 0 errors, 1 warning, 3 info"
    assert counts_text(2, 1, 0, 3) == "2 errors · 1 warning · 0 info · 3 dismissed"


async def test_unknown_project(make_ui: MakeUi) -> None:
    world = make_ui()
    async with user_simulation(root=world.shell.render) as user:
        await user.open("/projects/missing/alerts")
        await user.should_see("Project missing not found", marker="not-found")


async def test_run_checks_updates_the_alerts_tab_and_the_review_badges(make_ui: MakeUi) -> None:
    world = make_ui()
    vigy = seed(world)
    cons = vigy.entities["cons"]
    async with user_simulation(root=world.shell.render) as user:
        await open_facts(user)
        assert count(user, f"alert-badge entity-{cons}") == 0
        assert count(user, "run-checks") == 0  # on the overview and the Alerts tab only
        await user.open("/projects/demo/alerts")
        assert tab_text(user, "alerts") == "Alerts"
        user.find(marker="run-checks").click()
        await user.should_see("Checks run: 0 errors, 1 warning, 0 info")
        await until(lambda: tab_text(user, "alerts") == "Alerts (1)", user)
        await open_facts(user)
        [badge] = user.find(marker=f"alert-badge entity-{cons}").elements
        assert isinstance(badge, ui.badge)
        assert badge.text == "1 alert"
        assert count(user, "alert-badge") == 1


async def test_alerts_grouped_by_severity_with_sources_and_facts_link(make_ui: MakeUi) -> None:
    world = make_ui()
    vigy = seed(world)
    cons = vigy.entities["cons"]
    async with user_simulation(root=world.shell.render) as user:
        await user.open("/projects/demo/alerts")
        await user.should_see(t("alerts.empty"), marker="no-alert")
        user.find(marker="run-checks").click()
        await user.should_see(DURATION, marker="alert-message")
        assert texts(user, "severity-warning") == ["warning (1)"]
        assert count(user, "severity-error") == count(user, "severity-info") == 0
        assert texts(user, "alert-counts") == ["0 errors · 1 warning · 0 info · 0 dismissed"]
        assert texts(user, "alert-proposed") == ["3 of 3 facts still proposed"]
        [link] = user.find(marker="alert-facts").elements
        assert isinstance(link, ui.link)
        assert link.props["href"] == f"/projects/demo/facts?entities={cons}"
        [ten] = [
            f
            for f in fact_ids(world, cons, "execution_duration")
            if world.facts.fact(DEMO, f).value == 10  # type: ignore[union-attr]
        ]
        user.find(marker=f"alert-source fact-{ten}").click()
        await user.should_see(marker="source-document")
        assert texts(user, "source-document") == ["cctp.pdf"]
        assert texts(user, "source-pages") == ["p. 2"]
        user.find(marker="alert-facts").click()
        await user.should_see(marker="review-title")
        assert texts(user, "entity-filter") == [f"Entities {cons}"]
        assert texts(user, "entity-label") == ["Vigy"]
        user.find(marker="clear-entity-filter").click()
        await until(lambda: len(texts(user, "entity-label")) > 1, user)


async def test_dismiss_with_a_note_then_undo(make_ui: MakeUi) -> None:
    world = make_ui()
    seed(world)
    world.run_checks.execute(DEMO)
    [alert] = world.alerts.alerts(DEMO, AlertFilter(), 0, 50).alerts
    async with user_simulation(root=world.shell.render) as user:
        await user.open("/projects/demo/alerts")
        await user.should_see(DURATION, marker="alert-message")
        user.find(marker=f"dismiss alert-{alert.id}").click()
        await user.should_see(marker="dismiss-note")
        user.find(marker="dismiss-note").type("the CCTP is outdated")
        user.find(marker="confirm-dismiss").click()
        await user.should_see(t("alerts.empty"), marker="no-alert")
        assert texts(user, "alert-counts") == ["0 errors · 0 warnings · 0 info · 1 dismissed"]

        user.find(marker="show-dismissed").click()
        await user.should_see("Note: the CCTP is outdated", marker="dismiss-note-text")
        assert count(user, "alert-dismissed") == 1
        user.find(marker=f"undo-dismiss alert-{alert.id}").click()
        await until(lambda: count(user, "alert-dismissed") == 0, user)
        assert count(user, f"dismiss alert-{alert.id}") == 1
    stored = world.alerts.alert(DEMO, alert.id)
    assert stored is not None and stored.dismissed_at is None


async def test_dismissing_needs_no_note_and_can_be_cancelled(make_ui: MakeUi) -> None:
    world = make_ui()
    seed(world)
    world.run_checks.execute(DEMO)
    [alert] = world.alerts.alerts(DEMO, AlertFilter(), 0, 50).alerts
    async with user_simulation(root=world.shell.render) as user:
        await user.open("/projects/demo/alerts")
        user.find(marker=f"dismiss alert-{alert.id}").click()
        await user.should_see(marker="cancel-dismiss")
        user.find(marker="cancel-dismiss").click()
        await user.should_not_see(marker="cancel-dismiss")
        assert not world.alerts.alert(DEMO, alert.id).dismissed  # type: ignore[union-attr]
        user.find(marker=f"dismiss alert-{alert.id}").click()
        await user.should_see(marker="confirm-dismiss")
        user.find(marker="confirm-dismiss").click()
        await user.should_see(t("alerts.empty"), marker="no-alert")
    stored = world.alerts.alert(DEMO, alert.id)
    assert stored is not None and stored.dismiss_note is None
