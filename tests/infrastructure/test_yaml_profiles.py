"""Loading profiles/tender.yaml and refusing broken profiles."""

from pathlib import Path

import pytest

from factweave.domain.profiles import AttributeKind, ProfileNotFoundError
from factweave.domain.validation import ProposedFact, validate_fact, validate_relation
from factweave.infrastructure.yaml_profiles import (
    ProfileLoadError,
    YamlProfileRepository,
    load_profile,
)

PROFILES = Path(__file__).resolve().parents[2] / "profiles"

MINIMAL = """\
profile: mini
version: 1
description: Minimal.
vocabularies:
  procedure: [MAPA, OTHER]
entity_types:
  consultation:
    attributes:
      procedure: {type: enum, vocab: procedure}
  lot:
    attributes:
      number: {type: string, required: true}
relation_types:
  HAS_LOT: {source: consultation, target: lot}
"""


def write(folder: Path, text: str, name: str = "mini.yaml") -> Path:
    path = folder / name
    path.write_text(text)
    return path


def test_tender_profile_counts() -> None:
    profile = YamlProfileRepository(PROFILES).get("tender")
    assert profile.version == 1
    assert len(profile.entity_types) == 12
    assert len(profile.relation_types) == 14
    assert len(profile.checks) == 9


def test_tender_profile_mapping() -> None:
    profile = YamlProfileRepository(PROFILES).get("tender")
    consultation = profile.entity_type("consultation")
    assert consultation is not None
    cpv = consultation.attribute("cpv_codes")
    assert cpv is not None and cpv.kind is AttributeKind.LIST_OF_STRINGS
    buyer = consultation.attribute("buyer")
    assert buyer is not None and buyer.required and buyer.kind is AttributeKind.STRING
    has_milestone = profile.relation_type("HAS_MILESTONE")
    assert has_milestone is not None
    assert has_milestone.sources == ("consultation", "lot")
    assert has_milestone.target == "milestone"
    assert profile.description.startswith("French public procurement files")


def test_tender_profile_validates_facts_and_relations() -> None:
    profile = YamlProfileRepository(PROFILES).get("tender")
    assert validate_fact(profile, ProposedFact("consultation", "procedure", "MAPA")) == []
    [error] = validate_fact(
        profile, ProposedFact("consultation", "procedure", "appel d'offres ouvert")
    )
    assert "MAPA" in error.allowed
    assert validate_relation(profile, "EVALUATES", "criterion", "required_document") == []
    assert validate_relation(profile, "EVALUATES", "milestone", "lot") != []


def test_repository_names_and_unknown_profile() -> None:
    repository = YamlProfileRepository(PROFILES)
    assert repository.names() == ["tender"]
    with pytest.raises(ProfileNotFoundError, match="Profile nope not found"):
        repository.get("nope")


def test_minimal_profile_loads(tmp_path: Path) -> None:
    profile = load_profile(write(tmp_path, MINIMAL))
    assert profile.name == "mini"
    assert profile.checks == ()


@pytest.mark.parametrize(
    ("before", "after", "key"),
    [
        (
            "number: {type: string, required: true}",
            "number: {type: strin, required: true}",
            "entity_types.lot.attributes.number.type: unknown attribute type 'strin'",
        ),
        (
            "procedure: {type: enum, vocab: procedure}",
            "procedure: {type: enum}",
            "entity_types.consultation.attributes.procedure.vocab: an enum attribute needs a vocab",
        ),
        (
            "procedure: {type: enum, vocab: procedure}",
            "procedure: {type: enum, vocab: procedures}",
            "entity_types.consultation.attributes.procedure.vocab: unknown vocabulary",
        ),
        (
            "HAS_LOT: {source: consultation, target: lot}",
            "HAS_LOT: {source: consultation, target: lots}",
            "relation_types.HAS_LOT.target: unknown entity type 'lots'",
        ),
        (
            "HAS_LOT: {source: consultation, target: lot}",
            "HAS_LOT: {source: [consultation, tender], target: lot}",
            "relation_types.HAS_LOT.source: unknown entity type 'tender'",
        ),
        (
            "number: {type: string, required: true}",
            "number: {type: money}",
            "entity_types.lot.attributes.number.type: money needs the vocabulary tax_basis",
        ),
        (
            "number: {type: string, required: true}",
            "number: {type: string, mandatory: true}",
            "entity_types.lot.attributes.number.mandatory",
        ),
        ("version: 1", "version: one", "version"),
    ],
)
def test_broken_profile_names_the_file_and_the_key(
    tmp_path: Path, before: str, after: str, key: str
) -> None:
    path = write(tmp_path, MINIMAL.replace(before, after))
    with pytest.raises(ProfileLoadError) as raised:
        YamlProfileRepository(tmp_path)
    assert str(path) in str(raised.value)
    assert key in str(raised.value)


def test_invalid_yaml_names_the_file(tmp_path: Path) -> None:
    path = write(tmp_path, "profile: [unclosed\n")
    with pytest.raises(ProfileLoadError, match="cannot be read") as raised:
        YamlProfileRepository(tmp_path)
    assert str(path) in str(raised.value)


def test_two_files_with_the_same_profile_name(tmp_path: Path) -> None:
    write(tmp_path, MINIMAL, "a.yaml")
    write(tmp_path, MINIMAL, "b.yaml")
    with pytest.raises(ProfileLoadError, match="'mini' is already defined"):
        YamlProfileRepository(tmp_path)


def test_missing_folder(tmp_path: Path) -> None:
    with pytest.raises(ProfileLoadError, match=r"PROFILES_DIR .* is not a folder"):
        YamlProfileRepository(tmp_path / "missing")


def test_only_yaml_files_are_read(tmp_path: Path) -> None:
    write(tmp_path, MINIMAL)
    write(tmp_path, "not a profile", "README.md")
    assert YamlProfileRepository(tmp_path).names() == ["mini"]
