"""Business profiles: what an MCP client may write (spec: docs/specs/profiles.md)."""

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Protocol

from factweave.domain.documents import CodeSources


class AttributeKind(StrEnum):
    """Type of an attribute value, as the validator understands it."""

    STRING = "string"
    TEXT = "text"
    INT = "int"
    BOOL = "bool"
    DATE = "date"
    DATETIME = "datetime"
    MONEY = "money"
    PERCENT = "percent"
    DURATION = "duration"
    ENUM = "enum"
    LIST_OF_STRINGS = "list_of_strings"
    URL = "url"
    EMAIL = "email"


TAX_BASIS_VOCABULARY = "tax_basis"
"""Vocabulary holding the units of a money value (HT, TTC)."""
DURATION_UNIT_VOCABULARY = "duration_unit"
"""Vocabulary holding the units of a duration value."""


@dataclass(frozen=True)
class Vocabulary:
    name: str
    values: tuple[str, ...]


@dataclass(frozen=True)
class AttributeSpec:
    name: str
    kind: AttributeKind
    required: bool = False
    vocab: str | None = None
    """Vocabulary of an enum attribute; None for the other kinds."""
    many: bool = False
    """True when an entity may have several values for it, one fact each."""


@dataclass(frozen=True)
class EntityType:
    name: str
    description: str | None
    attributes: tuple[AttributeSpec, ...]
    icon: str | None = None
    """Name of the icon the Graph page draws the type with; None for the default."""

    def attribute(self, name: str) -> AttributeSpec | None:
        return next((spec for spec in self.attributes if spec.name == name), None)


@dataclass(frozen=True)
class RelationType:
    name: str
    sources: tuple[str, ...]
    """Entity types the relation may start from."""
    target: str


@dataclass(frozen=True)
class CheckSpec:
    id: str
    severity: str
    description: str


@dataclass(frozen=True)
class Profile:
    """A loaded profile; its references (vocabularies, entity types) are consistent."""

    name: str
    version: int
    description: str
    vocabularies: tuple[Vocabulary, ...]
    entity_types: tuple[EntityType, ...]
    relation_types: tuple[RelationType, ...]
    checks: tuple[CheckSpec, ...] = field(default=())
    method: tuple[str, ...] = field(default=())
    """Extraction rules the client follows, in file order."""
    code_sources: CodeSources | None = None
    """Which files of a code archive are read; None when the profile reads no code."""

    def vocabulary(self, name: str) -> Vocabulary | None:
        return next((vocab for vocab in self.vocabularies if vocab.name == name), None)

    def entity_type(self, name: str) -> EntityType | None:
        return next((entity for entity in self.entity_types if entity.name == name), None)

    def relation_type(self, name: str) -> RelationType | None:
        return next((relation for relation in self.relation_types if relation.name == name), None)


class ProfileNotFoundError(Exception):
    """No profile with this name."""

    def __init__(self, name: str) -> None:
        super().__init__(f"Profile {name} not found")
        self.name = name


class ProfileReadsNoCodeError(Exception):
    """A code archive for a project whose profile has no `code_sources`."""

    def __init__(self, profile: str) -> None:
        super().__init__(f"Profile {profile} reads no code")
        self.profile = profile


class ProjectWithoutProfileError(Exception):
    """A code archive for a project bound to no profile."""

    def __init__(self, project: str) -> None:
        super().__init__(f"Project {project} has no profile")
        self.project = project


class ProfileRepository(Protocol):
    """Where profiles are read from."""

    def get(self, name: str) -> Profile:
        """Return the profile; raise ProfileNotFoundError if there is none."""
        ...

    def names(self) -> list[str]:
        """Return the names of all profiles, sorted."""
        ...
