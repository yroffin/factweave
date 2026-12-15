"""Use cases reading the business profiles (spec: docs/specs/profiles.md)."""

from dataclasses import dataclass

from factweave.domain.checks import CheckRunner
from factweave.domain.facts import FactStore, ProjectUnboundError
from factweave.domain.profiles import CheckSpec, Profile, ProfileRepository
from factweave.domain.projects import ProjectName


@dataclass(frozen=True)
class ProfileSummary:
    name: str
    description: str


class ListProfiles:
    """Every profile with its description, sorted by name."""

    def __init__(self, profiles: ProfileRepository) -> None:
        self._profiles = profiles

    def execute(self) -> list[ProfileSummary]:
        return [
            ProfileSummary(name, self._profiles.get(name).description)
            for name in self._profiles.names()
        ]


class GetProfile:
    """One profile, by name or as the profile of a project. Raises ProfileNotFoundError."""

    def __init__(self, profiles: ProfileRepository, facts: FactStore) -> None:
        self._profiles = profiles
        self._facts = facts

    def execute(self, name: str) -> Profile:
        return self._profiles.get(name)

    def of_project(self, project: ProjectName) -> Profile:
        """The loaded profile the project is bound to; raises ProjectUnboundError too."""
        binding = self._facts.bound_profile(project)
        if binding is None:
            raise ProjectUnboundError(project)
        return self._profiles.get(binding.name)


@dataclass(frozen=True)
class CheckStatus:
    check: CheckSpec
    implemented: bool
    """False when core has no implementation of it for the profile: checks_run skips it."""


@dataclass(frozen=True)
class ProfileDetails:
    """A profile as its read-only view shows it."""

    profile: Profile
    checks: tuple[CheckStatus, ...]
    """In profile order."""


class ReadProfileDetails:
    """A profile with, for each check, whether core implements it. Raises
    ProfileNotFoundError."""

    def __init__(self, profiles: ProfileRepository, runner: CheckRunner) -> None:
        self._profiles = profiles
        self._runner = runner

    def execute(self, name: str) -> ProfileDetails:
        profile = self._profiles.get(name)
        implemented = self._runner.implemented(profile.name)
        return ProfileDetails(
            profile,
            tuple(CheckStatus(check, check.id in implemented) for check in profile.checks),
        )
