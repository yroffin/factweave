"""Validation of proposed facts and relations against a profile (spec: docs/specs/profiles.md).

Pure functions: they return every error found, an empty list when the input is valid.
"""

import re
from dataclasses import dataclass
from datetime import date, datetime

from factweave.domain.profiles import (
    DURATION_UNIT_VOCABULARY,
    TAX_BASIS_VOCABULARY,
    AttributeKind,
    AttributeSpec,
    Profile,
)

type RawValue = str | int | float | bool | list[str] | None
"""A value as an MCP client sends it, before validation."""

_DATE_PATTERN = re.compile(r"\d{4}-\d{2}-\d{2}")
_URL_PATTERN = re.compile(r"https?://[^\s/?#]+[^\s]*")
_EMAIL_PATTERN = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")
_UNIT_VOCABULARIES = {
    AttributeKind.MONEY: TAX_BASIS_VOCABULARY,
    AttributeKind.DURATION: DURATION_UNIT_VOCABULARY,
}


@dataclass(frozen=True)
class ProposedFact:
    """One attribute value of one entity, as proposed by the client."""

    entity_type: str
    attribute: str
    value: RawValue
    unit: str | None = None
    """Tax basis of a money value, unit of a duration; None for the other kinds."""


@dataclass(frozen=True)
class ValidationError:
    """Why one field of a proposal is refused."""

    field: str
    message: str
    allowed: tuple[str, ...] = ()
    """The accepted values, when they form a closed list."""


def _number(value: RawValue) -> float | None:
    """The value as a number; None when it is not one (a bool is not a number)."""
    if isinstance(value, int | float) and not isinstance(value, bool):
        return float(value)
    return None


def _value_error(spec: AttributeSpec, value: RawValue) -> str | None:
    """Why the value does not fit the attribute kind; None when it fits."""
    kind = spec.kind
    if kind in {AttributeKind.STRING, AttributeKind.TEXT}:
        return (
            None
            if isinstance(value, str) and value.strip()
            else f"{kind} must be a non-empty string"
        )
    if kind is AttributeKind.INT:
        return (
            None
            if isinstance(value, int) and not isinstance(value, bool)
            else "int must be an integer"
        )
    if kind is AttributeKind.BOOL:
        return None if isinstance(value, bool) else "bool must be true or false"
    if kind is AttributeKind.DATE:
        return _date_error(value)
    if kind is AttributeKind.DATETIME:
        return _datetime_error(value)
    if kind in {AttributeKind.MONEY, AttributeKind.DURATION}:
        number = _number(value)
        return None if number is not None and number >= 0 else f"{kind} must be a number, 0 or more"
    if kind is AttributeKind.PERCENT:
        number = _number(value)
        if number is not None and 0 <= number <= 100:
            return None
        return f"percent must be a number between 0 and 100, got {value!r}"
    if kind is AttributeKind.LIST_OF_STRINGS:
        if isinstance(value, list) and all(isinstance(item, str) for item in value):
            return None
        return "list_of_strings must be a list of strings"
    if kind is AttributeKind.URL:
        if isinstance(value, str) and _URL_PATTERN.fullmatch(value):
            return None
        return "url must start with http:// or https://"
    if kind is AttributeKind.EMAIL:
        if isinstance(value, str) and _EMAIL_PATTERN.fullmatch(value):
            return None
        return "email must look like name@domain.tld"
    return None  # enum: checked against its vocabulary


def _date_error(value: RawValue) -> str | None:
    if isinstance(value, str) and _DATE_PATTERN.fullmatch(value):
        try:
            date.fromisoformat(value)
        except ValueError:
            pass
        else:
            return None
    return f"date must be YYYY-MM-DD, got {value!r}"


def _datetime_error(value: RawValue) -> str | None:
    if isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value)
        except ValueError:
            pass
        else:
            if parsed.utcoffset() is None:
                return (
                    f"datetime needs a UTC offset (e.g. 2026-01-15T12:00:00+01:00), got {value!r}"
                )
            return None
    return f"datetime must be ISO 8601 with a UTC offset, got {value!r}"


def validate_fact(profile: Profile, proposed: ProposedFact) -> list[ValidationError]:
    """Errors of a proposed fact against the profile; [] when it is valid."""
    entity = profile.entity_type(proposed.entity_type)
    if entity is None:
        return [
            ValidationError(
                "entity_type",
                f"unknown entity type {proposed.entity_type!r}",
                tuple(e.name for e in profile.entity_types),
            )
        ]
    spec = entity.attribute(proposed.attribute)
    if spec is None:
        return [
            ValidationError(
                "attribute",
                f"attribute {proposed.attribute!r} is not declared for {entity.name}",
                tuple(a.name for a in entity.attributes),
            )
        ]

    errors: list[ValidationError] = []
    if proposed.value is None:
        errors.append(ValidationError("value", "value is required"))
    elif spec.kind is AttributeKind.ENUM:
        vocabulary = profile.vocabulary(spec.vocab or "")
        allowed = vocabulary.values if vocabulary else ()
        if proposed.value not in allowed:
            errors.append(
                ValidationError(
                    "value",
                    f"{proposed.value!r} is not in vocabulary {spec.vocab}",
                    allowed,
                )
            )
    else:
        message = _value_error(spec, proposed.value)
        if message is not None:
            errors.append(ValidationError("value", message))

    unit_vocabulary = _UNIT_VOCABULARIES.get(spec.kind)
    if unit_vocabulary is None:
        if proposed.unit is not None:
            errors.append(ValidationError("unit", f"{spec.kind} takes no unit"))
    else:
        vocabulary = profile.vocabulary(unit_vocabulary)
        units = vocabulary.values if vocabulary else ()
        if proposed.unit not in units:
            errors.append(
                ValidationError(
                    "unit",
                    f"{spec.kind} needs a unit from {unit_vocabulary}, got {proposed.unit!r}",
                    units,
                )
            )
    return errors


def validate_relation(
    profile: Profile, relation_type: str, source_type: str, target_type: str
) -> list[ValidationError]:
    """Errors of a relation between two entity types; [] when the profile allows it."""
    relation = profile.relation_type(relation_type)
    if relation is None:
        return [
            ValidationError(
                "relation_type",
                f"unknown relation type {relation_type!r}",
                tuple(r.name for r in profile.relation_types),
            )
        ]
    errors: list[ValidationError] = []
    if source_type not in relation.sources:
        errors.append(
            ValidationError(
                "source_type",
                f"{relation.name} cannot start from {source_type!r}",
                relation.sources,
            )
        )
    if target_type != relation.target:
        errors.append(
            ValidationError(
                "target_type",
                f"{relation.name} cannot point to {target_type!r}",
                (relation.target,),
            )
        )
    return errors
