"""Profiles read from YAML files (spec: docs/specs/profiles.md).

Every `*.yaml` file of the folder is parsed and validated once, when the repository is
built: a broken profile raises ProfileLoadError naming the file and the faulty key, so
`core` does not start with it.
"""

from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictStr
from pydantic import ValidationError as PydanticValidationError

from factweave.domain.documents import CodeSources, SourceRule
from factweave.domain.profiles import (
    DURATION_UNIT_VOCABULARY,
    TAX_BASIS_VOCABULARY,
    AttributeKind,
    AttributeSpec,
    CheckSpec,
    EntityType,
    Profile,
    ProfileNotFoundError,
    RelationType,
    Vocabulary,
)
from factweave.infrastructure.icons import ICONS

_KINDS: dict[str, AttributeKind] = {kind.value: kind for kind in AttributeKind} | {
    "list[string]": AttributeKind.LIST_OF_STRINGS
}
_UNIT_VOCABULARIES = {
    AttributeKind.MONEY: TAX_BASIS_VOCABULARY,
    AttributeKind.DURATION: DURATION_UNIT_VOCABULARY,
}


class ProfileLoadError(Exception):
    """A profile file cannot be loaded; the message names the file and the faulty keys."""


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class _AttributeModel(_Strict):
    type: str
    required: bool = False
    vocab: str | None = None
    many: StrictBool = False


class _EntityTypeModel(_Strict):
    description: str | None = None
    attributes: dict[str, _AttributeModel] = Field(default_factory=dict)
    icon: StrictStr | None = None


class _RelationTypeModel(_Strict):
    source: str | list[str]
    target: str


class _CheckModel(_Strict):
    id: str
    severity: Literal["info", "warning", "error"]
    description: str


MAX_SOURCE_PATTERNS = 100


class _SourceRuleModel(_Strict):
    pattern: StrictStr = Field(min_length=1)
    language: StrictStr = Field(min_length=1)


class _CodeSourcesModel(_Strict):
    include: list[_SourceRuleModel] = Field(min_length=1)
    exclude: list[StrictStr] = Field(default_factory=list)


class _ProfileModel(_Strict):
    profile: str
    version: int
    description: str
    method: list[StrictStr] = Field(default_factory=list)
    vocabularies: dict[str, list[str]] = Field(default_factory=dict)
    entity_types: dict[str, _EntityTypeModel]
    relation_types: dict[str, _RelationTypeModel] = Field(default_factory=dict)
    checks: list[_CheckModel] = Field(default_factory=list)
    code_sources: _CodeSourcesModel | None = None


def _code_sources_errors(sources: _CodeSourcesModel) -> list[str]:
    errors: list[str] = []
    for index, rule in enumerate(sources.include):
        for key in ("pattern", "language"):
            if not getattr(rule, key).strip():
                errors.append(f"code_sources.include.{index}.{key}: must not be blank")
    for index, pattern in enumerate(sources.exclude):
        if not pattern.strip():
            errors.append(f"code_sources.exclude.{index}: must not be blank")
    count = len(sources.include) + len(sources.exclude)
    if count > MAX_SOURCE_PATTERNS:
        errors.append(f"code_sources: at most {MAX_SOURCE_PATTERNS} patterns, got {count}")
    return errors


def _consistency_errors(model: _ProfileModel) -> list[str]:
    """`key: message` for every reference the schema alone cannot check."""
    errors: list[str] = []
    for index, rule in enumerate(model.method):
        if not rule.strip():
            errors.append(f"method.{index}: a rule must not be empty")
    for name, values in model.vocabularies.items():
        if not values:
            errors.append(f"vocabularies.{name}: a vocabulary needs at least one value")
    for entity_name, entity in model.entity_types.items():
        if entity.icon is not None and entity.icon not in ICONS:
            errors.append(f"entity_types.{entity_name}.icon: unknown icon {entity.icon!r}")
        for attribute_name, attribute in entity.attributes.items():
            key = f"entity_types.{entity_name}.attributes.{attribute_name}"
            kind = _KINDS.get(attribute.type)
            if kind is None:
                errors.append(
                    f"{key}.type: unknown attribute type {attribute.type!r}, "
                    f"expected one of {', '.join(_KINDS)}"
                )
                continue
            if kind is AttributeKind.ENUM:
                if attribute.vocab is None:
                    errors.append(f"{key}.vocab: an enum attribute needs a vocab")
                elif attribute.vocab not in model.vocabularies:
                    errors.append(f"{key}.vocab: unknown vocabulary {attribute.vocab!r}")
            elif attribute.vocab is not None:
                errors.append(f"{key}.vocab: only an enum attribute takes a vocab")
            unit_vocabulary = _UNIT_VOCABULARIES.get(kind)
            if unit_vocabulary is not None and unit_vocabulary not in model.vocabularies:
                errors.append(
                    f"{key}.type: {kind} needs the vocabulary {unit_vocabulary} for its unit"
                )
    for relation_name, relation in model.relation_types.items():
        sources = [relation.source] if isinstance(relation.source, str) else relation.source
        if not sources:
            errors.append(f"relation_types.{relation_name}.source: needs at least one type")
        for source in sources:
            if source not in model.entity_types:
                errors.append(
                    f"relation_types.{relation_name}.source: unknown entity type {source!r}"
                )
        if relation.target not in model.entity_types:
            errors.append(
                f"relation_types.{relation_name}.target: unknown entity type {relation.target!r}"
            )
    if model.code_sources is not None:
        errors.extend(_code_sources_errors(model.code_sources))
    seen: set[str] = set()
    for index, check in enumerate(model.checks):
        if check.id in seen:
            errors.append(f"checks.{index}.id: duplicate check id {check.id!r}")
        seen.add(check.id)
    return errors


def _to_domain(model: _ProfileModel) -> Profile:
    return Profile(
        name=model.profile,
        version=model.version,
        description=model.description.strip(),
        vocabularies=tuple(
            Vocabulary(name, tuple(values)) for name, values in model.vocabularies.items()
        ),
        entity_types=tuple(
            EntityType(
                name=entity_name,
                description=entity.description,
                attributes=tuple(
                    AttributeSpec(
                        name=attribute_name,
                        kind=_KINDS[attribute.type],
                        required=attribute.required,
                        vocab=attribute.vocab,
                        many=attribute.many,
                    )
                    for attribute_name, attribute in entity.attributes.items()
                ),
                icon=entity.icon,
            )
            for entity_name, entity in model.entity_types.items()
        ),
        relation_types=tuple(
            RelationType(
                name=relation_name,
                sources=(
                    (relation.source,)
                    if isinstance(relation.source, str)
                    else tuple(relation.source)
                ),
                target=relation.target,
            )
            for relation_name, relation in model.relation_types.items()
        ),
        checks=tuple(
            CheckSpec(check.id, check.severity, check.description) for check in model.checks
        ),
        method=tuple(model.method),
        code_sources=(
            None
            if model.code_sources is None
            else CodeSources(
                include=tuple(
                    SourceRule(rule.pattern, rule.language) for rule in model.code_sources.include
                ),
                exclude=tuple(model.code_sources.exclude),
            )
        ),
    )


def load_profile(path: Path) -> Profile:
    """Parse and validate one profile file. Raises ProfileLoadError."""
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, yaml.YAMLError) as error:
        raise ProfileLoadError(f"{path}: cannot be read: {error}") from error
    try:
        model = _ProfileModel.model_validate(data)
    except PydanticValidationError as error:
        lines = [
            f"{'.'.join(str(part) for part in detail['loc']) or '<root>'}: {detail['msg']}"
            for detail in error.errors()
        ]
        raise ProfileLoadError(f"{path}:\n" + "\n".join(lines)) from error
    errors = _consistency_errors(model)
    if errors:
        raise ProfileLoadError(f"{path}:\n" + "\n".join(errors))
    return _to_domain(model)


class YamlProfileRepository:
    """The profiles of a folder, loaded once. Raises ProfileLoadError when built."""

    def __init__(self, profiles_dir: Path) -> None:
        if not profiles_dir.is_dir():
            raise ProfileLoadError(f"PROFILES_DIR {profiles_dir} is not a folder")
        self._profiles: dict[str, Profile] = {}
        sources: dict[str, Path] = {}
        for path in sorted(profiles_dir.glob("*.yaml")):
            profile = load_profile(path)
            if profile.name in sources:
                raise ProfileLoadError(
                    f"{path}: profile: {profile.name!r} is already defined by "
                    f"{sources[profile.name]}"
                )
            sources[profile.name] = path
            self._profiles[profile.name] = profile

    def get(self, name: str) -> Profile:
        profile = self._profiles.get(name)
        if profile is None:
            raise ProfileNotFoundError(name)
        return profile

    def names(self) -> list[str]:
        return sorted(self._profiles)
