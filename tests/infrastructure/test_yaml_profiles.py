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
    assert profile.version == 5
    assert len(profile.entity_types) == 17
    assert len(profile.relation_types) == 19
    assert len(profile.checks) == 11
    assert len(profile.method) == 13
    assert profile.method[0] == "Never guess. Leave out an attribute the documents do not state."


def test_tender_profile_many_only_on_issue_evidence() -> None:
    profile = YamlProfileRepository(PROFILES).get("tender")
    many = [
        (entity.name, spec.name)
        for entity in profile.entity_types
        for spec in entity.attributes
        if spec.many
    ]
    assert many == [("issue", "evidence")]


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


def test_tender_profile_v4_mission_codes_and_naming_rule() -> None:
    profile = YamlProfileRepository(PROFILES).get("tender")
    for code in ("AMT", "EP"):
        assert validate_fact(profile, ProposedFact("mission_element", "code", code)) == []
    assert any(rule.startswith("Names of organisations and people:") for rule in profile.method)
    assert any(rule.startswith("Before writing, read facts_list") for rule in profile.method)


def test_tender_profile_v3_facts() -> None:
    profile = YamlProfileRepository(PROFILES).get("tender")
    assert validate_fact(profile, ProposedFact("penalty", "amount", 150, "NOT_STATED")) == []
    assert validate_fact(profile, ProposedFact("penalty", "amount", 500, "NET_OF_VAT")) == []
    for attribute, value in (("code", "PRO"), ("already_done", True), ("remunerated", True)):
        assert validate_fact(profile, ProposedFact("mission_element", attribute, value)) == []
    [error] = validate_fact(profile, ProposedFact("mission_element", "code", "PROJET"))
    assert error.field == "value"
    assert error.allowed[:4] == ("ESQ", "DIAG", "EP", "APS")
    assert validate_fact(profile, ProposedFact("rule", "mandatory", True)) == []
    assert validate_fact(profile, ProposedFact("rule", "proof", "Visit certificate")) == []
    assert validate_fact(profile, ProposedFact("milestone", "mandatory", True)) == []
    assert validate_fact(profile, ProposedFact("required_document", "condition", "If any")) == []
    assert validate_fact(profile, ProposedFact("stakeholder", "role", "amo")) == []
    assert validate_fact(profile, ProposedFact("clause", "kind", "price_revision")) == []
    assert validate_relation(profile, "HAS_MISSION", "lot", "mission_element") == []
    assert validate_relation(profile, "HAS_STAKEHOLDER", "consultation", "stakeholder") == []
    assert validate_relation(profile, "HAS_CLAUSE", "consultation", "clause") == []
    assert validate_relation(profile, "CITES", "clause", "reference") == []
    assert validate_relation(profile, "CITES", "mission_element", "reference") == []
    check_ids = {check.id for check in profile.checks}
    assert {"mission_scope_consistent", "single_source"} <= check_ids


def test_tender_profile_v2_facts() -> None:
    profile = YamlProfileRepository(PROFILES).get("tender")
    assert validate_fact(profile, ProposedFact("penalty", "basis", "per_calendar_day")) == []
    assert validate_fact(profile, ProposedFact("penalty", "amount", 200, "HT")) == []
    assert validate_fact(profile, ProposedFact("milestone", "kind", "publication")) == []
    [error] = validate_fact(profile, ProposedFact("issue", "kind", "incoherence"))
    assert error.field == "value"
    assert error.allowed == (
        "contradiction",
        "missing_document",
        "broken_reference",
        "obsolete_reference",
        "copy_paste",
        "ambiguity",
        "other",
    )


def test_tender_profile_v2_relations() -> None:
    profile = YamlProfileRepository(PROFILES).get("tender")
    assert validate_relation(profile, "HAS_ISSUE", "consultation", "issue") == []
    assert validate_relation(profile, "CITES", "penalty", "reference") == []
    assert [e.field for e in validate_relation(profile, "HAS_PENALTY", "issue", "penalty")] == [
        "source_type"
    ]


def test_repository_names_and_unknown_profile() -> None:
    repository = YamlProfileRepository(PROFILES)
    assert repository.names() == ["architecture", "code_python", "tender"]
    with pytest.raises(ProfileNotFoundError, match="Profile nope not found"):
        repository.get("nope")


def test_minimal_profile_loads(tmp_path: Path) -> None:
    profile = load_profile(write(tmp_path, MINIMAL))
    assert profile.name == "mini"
    assert profile.checks == ()
    assert profile.method == ()


def test_method_and_many_load(tmp_path: Path) -> None:
    text = MINIMAL.replace(
        "description: Minimal.\n", "description: Minimal.\nmethod:\n  - Never guess.\n"
    ).replace("{type: string, required: true}", "{type: string, required: true, many: true}")
    profile = load_profile(write(tmp_path, text))
    assert profile.method == ("Never guess.",)
    lot = profile.entity_type("lot")
    assert lot is not None
    number = lot.attribute("number")
    assert number is not None and number.many


def test_an_entity_type_names_its_icon(tmp_path: Path) -> None:
    profile = load_profile(
        write(tmp_path, MINIMAL.replace("  lot:\n", "  lot:\n    icon: gavel\n"))
    )
    lot = profile.entity_type("lot")
    consultation = profile.entity_type("consultation")
    assert lot is not None and lot.icon == "gavel"
    assert consultation is not None and consultation.icon is None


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
        (
            "number: {type: string, required: true}",
            'number: {type: string, many: "yes"}',
            "entity_types.lot.attributes.number.many",
        ),
        ("description: Minimal.", "description: Minimal.\nmethod: ['']", "method.0"),
        ("description: Minimal.", "description: Minimal.\nmethod: ['  ']", "method.0"),
        ("description: Minimal.", "description: Minimal.\nmethod: [ok, 3]", "method.1"),
        ("description: Minimal.", "description: Minimal.\nmethod: [ok, null]", "method.1"),
        (
            "  lot:\n",
            "  lot:\n    icon: gavell\n",
            "entity_types.lot.icon: unknown icon 'gavell'",
        ),
        ("  lot:\n", "  lot:\n    icon: 3\n", "entity_types.lot.icon"),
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


def test_code_python_profile_loads_with_its_code_sources() -> None:
    profile = YamlProfileRepository(PROFILES).get("code_python")
    assert profile.version == 2
    assert len(profile.entity_types) == 10
    assert len(profile.relation_types) == 25
    assert [check.id for check in profile.checks] == [
        "endpoint_without_handler",
        "duplicate_route",
    ]
    sources = profile.code_sources
    assert sources is not None
    assert [(rule.pattern, rule.language) for rule in sources.include] == [
        ("**/*.py", "python"),
        ("**/*.sql", "sql"),
        ("**/pyproject.toml", "toml"),
        ("**/requirements*.txt", "text"),
    ]
    assert "**/.*/**" in sources.exclude
    assert validate_relation(profile, "HANDLED_BY", "endpoint", "function") == []
    assert validate_relation(profile, "MAPS_TO", "data_entity", "table") == []
    assert validate_relation(profile, "HANDLED_BY", "function", "function") != []


def test_profiles_without_code_sources_read_no_code() -> None:
    repository = YamlProfileRepository(PROFILES)
    assert repository.get("tender").code_sources is None
    assert repository.get("architecture").code_sources is None


CODE_SOURCES = "code_sources:\n  include:\n    - {pattern: '**/*.py', language: python}\n"


@pytest.mark.parametrize(
    ("sources", "key"),
    [
        ("code_sources:\n  include: []\n", "code_sources.include"),
        ("code_sources:\n  include:\n    - {pattern: '*.py'}\n", "code_sources.include.0.language"),
        (
            "code_sources:\n  include:\n    - {pattern: '*.py', language: '  '}\n",
            "code_sources.include.0.language",
        ),
        (CODE_SOURCES + "  ignore: []\n", "code_sources.ignore"),
        (CODE_SOURCES + "  exclude: ['']\n", "code_sources.exclude.0"),
        (
            CODE_SOURCES + "  exclude: [" + ", ".join(f"'d{i}/**'" for i in range(100)) + "]\n",
            "code_sources: at most 100 patterns, got 101",
        ),
    ],
)
def test_malformed_code_sources_stop_loading(tmp_path: Path, sources: str, key: str) -> None:
    path = write(tmp_path, MINIMAL + sources)
    with pytest.raises(ProfileLoadError) as raised:
        YamlProfileRepository(tmp_path)
    assert str(path) in str(raised.value)
    assert key in str(raised.value)
