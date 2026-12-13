import pytest
from fakes import InMemoryProfileRepository, sample_profile

from factweave.application.profiles import GetProfile, ListProfiles, ProfileSummary
from factweave.domain.profiles import ProfileNotFoundError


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
    assert GetProfile(InMemoryProfileRepository(profile)).execute("tender") is profile


def test_get_unknown_profile() -> None:
    with pytest.raises(ProfileNotFoundError, match="Profile nope not found"):
        GetProfile(InMemoryProfileRepository()).execute("nope")
