from dataclasses import replace

import pytest
from fakes import FakeCheckRunner, InMemoryFactStore, InMemoryProfileRepository, sample_profile

from factweave.application.profiles import (
    GetProfile,
    ListProfiles,
    ProfileSummary,
    ReadProfileDetails,
)
from factweave.domain.facts import ProfileBinding, ProjectUnboundError
from factweave.domain.profiles import CheckSpec, ProfileNotFoundError
from factweave.domain.projects import ProjectName

DEMO = ProjectName("demo")


def test_list_profiles_gives_names_and_descriptions_sorted() -> None:
    profiles = InMemoryProfileRepository(
        sample_profile("tender", "Public tenders."), sample_profile("audit", "Audits.")
    )
    assert ListProfiles(profiles).execute() == [
        ProfileSummary("audit", "Audits."),
        ProfileSummary("tender", "Public tenders."),
    ]


def test_list_profiles_when_there_is_none() -> None:
    assert ListProfiles(InMemoryProfileRepository()).execute() == []


def test_get_profile() -> None:
    profile = sample_profile()
    use_case = GetProfile(InMemoryProfileRepository(profile), InMemoryFactStore())
    assert use_case.execute("tender") is profile


def test_get_unknown_profile() -> None:
    with pytest.raises(ProfileNotFoundError, match="Profile nope not found"):
        GetProfile(InMemoryProfileRepository(), InMemoryFactStore()).execute("nope")


def test_get_the_profile_of_a_project() -> None:
    audit = sample_profile("audit", "Audits.")
    facts = InMemoryFactStore()
    facts.bind_profile(DEMO, ProfileBinding("audit", 1))
    use_case = GetProfile(InMemoryProfileRepository(sample_profile(), audit), facts)
    assert use_case.of_project(DEMO) is audit


def test_the_profile_of_an_unbound_project_is_refused() -> None:
    use_case = GetProfile(InMemoryProfileRepository(sample_profile()), InMemoryFactStore())
    with pytest.raises(
        ProjectUnboundError,
        match="Project demo has no profile: choose one in the UI or pass profile",
    ):
        use_case.of_project(DEMO)


def test_profile_details_mark_each_check_implemented_or_not() -> None:
    profile = replace(
        sample_profile(),
        checks=(
            CheckSpec("conflicting_values", "warning", "Values differ."),
            CheckSpec("deadline_order", "error", "Questions before submission."),
        ),
    )
    runner = FakeCheckRunner("conflicting_values")
    details = ReadProfileDetails(InMemoryProfileRepository(profile), runner).execute("tender")
    assert details.profile is profile
    assert [(s.check.id, s.implemented) for s in details.checks] == [
        ("conflicting_values", True),
        ("deadline_order", False),
    ]
