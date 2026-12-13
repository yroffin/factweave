"""Use cases reading the business profiles (spec: docs/specs/profiles.md)."""

from dataclasses import dataclass

from factweave.domain.profiles import Profile, ProfileRepository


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
    """One profile. Raises ProfileNotFoundError."""

    def __init__(self, profiles: ProfileRepository) -> None:
        self._profiles = profiles

    def execute(self, name: str) -> Profile:
        return self._profiles.get(name)
