"""The loaded profiles against their previous version (spec: profiles.md, Versions)."""

from dataclasses import replace
from pathlib import Path

import pytest
from profile_versions import removed_or_changed

from factweave.domain.profiles import RelationType
from factweave.infrastructure.icons import ICONS
from factweave.infrastructure.yaml_profiles import YamlProfileRepository, load_profile

ROOT = Path(__file__).resolve().parents[2]
PREVIOUS = ROOT / "tests" / "support" / "profiles"
ARCHITECTURE_V1 = load_profile(PREVIOUS / "architecture-v1.yaml")
PROFILES = YamlProfileRepository(ROOT / "profiles")


def test_architecture_holds_the_links_between_entities() -> None:
    architecture = PROFILES.get("architecture")
    assert architecture.version == 4
    assert (
        len(architecture.entity_types),
        len(architecture.relation_types),
        len(architecture.checks),
        len(architecture.method),
    ) == (11, 30, 11, 17)
    assert architecture.relation_type("CONCERNS_SERVER") == RelationType(
        "CONCERNS_SERVER", ("decision", "issue"), "server"
    )
    assert architecture.relation_type("SAME_SERVER_AS") == RelationType(
        "SAME_SERVER_AS", ("server",), "server"
    )
    assert architecture.relation_type("ATTENDED") == RelationType(
        "ATTENDED", ("person",), "source_document"
    )


def test_architecture_decisions_say_what_they_do() -> None:
    architecture = PROFILES.get("architecture")
    vocabulary = architecture.vocabulary("decision_action")
    assert vocabulary is not None
    assert vocabulary.values == (
        "decommission",
        "add",
        "upgrade",
        "resize",
        "replace",
        "move",
        "other",
    )
    decision = architecture.entity_type("decision")
    assert decision is not None
    action = decision.attribute("action")
    assert action is not None
    assert action.vocab == "decision_action"


def test_tender_counts() -> None:
    tender = PROFILES.get("tender")
    assert tender.version == 5
    assert (len(tender.entity_types), len(tender.relation_types), len(tender.checks)) == (
        17,
        19,
        11,
    )


@pytest.mark.parametrize(
    ("name", "previous"),
    [
        ("architecture", "architecture-v1.yaml"),
        ("architecture", "architecture-v2.yaml"),
        ("architecture", "architecture-v3.yaml"),
        ("tender", "tender-v4.yaml"),
        ("code_python", "code_python-v1.yaml"),
    ],
)
def test_the_loaded_version_only_adds_to_the_previous_one(name: str, previous: str) -> None:
    assert removed_or_changed(load_profile(PREVIOUS / previous), PROFILES.get(name)) == []


@pytest.mark.parametrize("name", ["tender", "architecture", "code_python"])
def test_every_entity_type_has_an_icon_of_the_catalogue(name: str) -> None:
    profile = PROFILES.get(name)
    assert [entity.name for entity in profile.entity_types if entity.icon not in ICONS] == []


def test_a_removal_or_a_change_is_reported() -> None:
    v1 = ARCHITECTURE_V1
    server = v1.entity_type("server")
    assert server is not None
    shrunk = replace(
        v1,
        version=2,
        entity_types=tuple(
            replace(e, attributes=e.attributes[1:]) if e.name == "server" else e
            for e in v1.entity_types
        ),
        relation_types=tuple(
            replace(r, target="component") if r.name == "IN_ZONE" else r
            for r in v1.relation_types
            if r.name != "OWNS"
        ),
        checks=v1.checks[1:],
        method=v1.method[1:],
    )
    assert removed_or_changed(v1, shrunk) == [
        "entity_types.server.hostname: removed",
        "relation_types.IN_ZONE.target: changed",
        "relation_types.OWNS: removed",
        "checks.conflicting_values: removed",
        f"method: rule removed or changed: {v1.method[0]!r}",
    ]
    assert removed_or_changed(v1, v1) == ["version 1 is not above 1"]
