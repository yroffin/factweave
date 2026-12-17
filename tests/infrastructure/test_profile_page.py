"""The profile of a project in the UI: header, select, read-only view (spec: ui.md)."""

from collections.abc import Callable

import pytest
from conftest import UiWorld
from nicegui import ui
from nicegui.testing import User, user_simulation
from test_facts_page import DEMO, document, seed

from factweave.domain.facts import (
    EntityRef,
    ProfileBinding,
    Proposal,
    ProposedEntity,
    ProposedFactLine,
)
from factweave.domain.projects import ProjectName
from factweave.infrastructure.web.i18n import t

pytestmark = pytest.mark.anyio

MakeUi = Callable[..., UiWorld]
ODYSSEE = ProjectName("odyssee")
ARCHITECTURE_UNIMPLEMENTED = (
    "server_attribute_mismatch",
    "server_missing_from_inventory",
    "stated_count_mismatch",
    "ip_outside_environment_range",
    "flow_breaks_zone_rule",
    "unencrypted_flow",
    "flow_without_matrix_entry",
    "service_level_mismatch",
    "decommissioned_still_in_service",
    "end_of_life_os",
)


def profile_select(user: User) -> ui.select:
    element = next(iter(user.find(marker="profile-select").elements))
    assert isinstance(element, ui.select)
    return element


def badge(user: User) -> ui.link:
    [element] = user.find(marker="project-profile").elements
    assert isinstance(element, ui.link)
    return element


async def test_a_project_without_profile_chooses_it_on_its_page(make_ui: MakeUi) -> None:
    world = make_ui()
    (world.root / "old" / "files").mkdir(parents=True)  # created before profiles were chosen
    async with user_simulation(root=world.shell.render) as user:
        await user.open("/projects/old")
        await user.should_see(t("profile.none"), marker="project-profile-none")
        user.find(marker="project-settings").click()
        assert profile_select(user).enabled
        profile_select(user).value = "architecture"
        await user.should_see("Profile architecture chosen")
        await user.should_see("architecture v3", marker="project-profile")
    assert world.facts.bound_profile(ProjectName("old")) == ProfileBinding("architecture", 3)


async def test_a_project_without_entity_may_change_its_profile(make_ui: MakeUi) -> None:
    world = make_ui()
    (world.root / "odyssee" / "files").mkdir(parents=True)
    world.facts.bind_profile(ODYSSEE, ProfileBinding("tender", 4))
    async with user_simulation(root=world.shell.render) as user:
        await user.open("/projects/odyssee")
        user.find(marker="project-settings").click()
        assert profile_select(user).value == "tender"
        assert profile_select(user).enabled
        profile_select(user).value = "architecture"
        await user.should_see("architecture v3", marker="project-profile")
    assert world.facts.bound_profile(ODYSSEE) == ProfileBinding("architecture", 3)


async def test_a_project_with_entities_cannot_change_its_profile(make_ui: MakeUi) -> None:
    world = make_ui()
    seed(world)  # six tender entities
    async with user_simulation(root=world.shell.render) as user:
        await user.open("/projects/demo")
        await user.should_see("tender v5", marker="project-profile")
        user.find(marker="project-settings").click()
        assert not profile_select(user).enabled
        await user.should_see(
            "The profile cannot change once facts are stored.", marker="profile-locked"
        )
    assert world.facts.bound_profile(DEMO) == ProfileBinding("tender", 5)


async def test_a_write_binds_a_v1_project_to_the_loaded_version(make_ui: MakeUi) -> None:
    world = make_ui()
    _, fragments = document(world, "dat.docx", ["Frontal web : nginx 1.26"])
    world.facts.bind_profile(DEMO, ProfileBinding("architecture", 1))
    async with user_simulation(root=world.shell.render) as user:
        await user.open("/projects/demo")
        await user.should_see("architecture v1", marker="project-profile")
    world.propose.execute(
        DEMO,
        None,
        Proposal(
            entities=(ProposedEntity("web", "component", "Frontal web"),),
            facts=(ProposedFactLine(EntityRef(key="web"), "name", "Frontal web", fragments[0]),),
        ),
    )
    assert world.facts.bound_profile(DEMO) == ProfileBinding("architecture", 3)
    async with user_simulation(root=world.shell.render) as user:
        await user.open("/projects/demo")
        await user.should_see("architecture v3", marker="project-profile")


@pytest.mark.parametrize(
    "page", ["", "/documents", "/facts", "/alerts", "/graph", "/documents/{document}"]
)
async def test_every_project_page_shows_the_profile(make_ui: MakeUi, page: str) -> None:
    world = make_ui()
    vigy = seed(world)
    path = "/projects/demo" + page.format(document=vigy.documents["rc.pdf"])
    async with user_simulation(root=world.shell.render) as user:
        await user.open(path)
        await user.should_see("tender v5", marker="project-profile")
        assert badge(user).props["href"] == "/profiles/tender"


async def test_the_profile_view_lists_types_and_marks_the_implemented_checks(
    make_ui: MakeUi,
) -> None:
    world = make_ui()
    async with user_simulation(root=world.shell.render) as user:
        await user.open("/profiles/architecture")
        await user.should_see("architecture v3", marker="profile-title")
        await user.should_see("11 entity types")
        await user.should_see("30 relation types")
        assert len(user.find(marker="profile-entity-type").elements) == 11
        await user.should_see(marker="check-implemented-conflicting_values")
        for check_id in ARCHITECTURE_UNIMPLEMENTED:
            await user.should_see(marker=f"check-not-implemented-{check_id}")
            await user.should_not_see(marker=f"check-implemented-{check_id}")


async def test_the_profile_view_of_an_unknown_profile(make_ui: MakeUi) -> None:
    async with user_simulation(root=make_ui().shell.render) as user:
        await user.open("/profiles/nope")
        await user.should_see("Profile nope not found", marker="not-found")
