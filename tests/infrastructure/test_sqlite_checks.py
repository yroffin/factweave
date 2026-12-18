"""The checks on a SQLite project with the tender profile (spec: checks.md)."""

import logging
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fakes import FixedClock

from factweave.application.checks import DismissAlert, ListAlerts, RunChecks
from factweave.application.facts import ProposeFacts
from factweave.application.locks import ProjectLocks
from factweave.application.review import ReviewFact, ReviewRelation
from factweave.domain.checks import Alert, AlertFilter, Severity
from factweave.domain.documents import DocumentFileName, Fragment, FragmentFilter
from factweave.domain.facts import (
    EntityRef,
    FactFilter,
    FactStatus,
    Proposal,
    ProposedEntity,
    ProposedFactLine,
    ProposedRelation,
)
from factweave.domain.projects import ProjectName
from factweave.domain.review import ReviewDecision
from factweave.infrastructure.sqlite_alerts import SqliteAlertStore
from factweave.infrastructure.sqlite_checks import (
    IMPLEMENTATIONS,
    CheckImplementation,
    CheckRegistry,
    SqliteCheckRunner,
    warn_unimplemented_checks,
)
from factweave.infrastructure.sqlite_documents import SqliteDocumentStore
from factweave.infrastructure.sqlite_facts import SqliteFactStore
from factweave.infrastructure.yaml_profiles import YamlProfileRepository

PROFILES = Path(__file__).resolve().parents[2] / "profiles"
NOW = datetime(2026, 12, 14, tzinfo=UTC)
type Line = tuple[str | int, str, object, int] | tuple[str | int, str, object, int, str]


class Project:
    """A project in a temporary folder, written like over MCP, checked like checks_run."""

    def __init__(self, root: Path, name: str = "vigy") -> None:
        self.name = ProjectName(name)
        (root / name / "files").mkdir(parents=True)
        self.documents = SqliteDocumentStore(root)
        self.facts = SqliteFactStore(root)
        self.alerts = SqliteAlertStore(root)
        profiles = YamlProfileRepository(PROFILES)
        locks = ProjectLocks()
        self.propose = ProposeFacts(profiles, self.facts, FixedClock(), locks)
        self.run = RunChecks(
            profiles, self.facts, SqliteCheckRunner(root), self.alerts, FixedClock(), locks
        )
        self.list = ListAlerts(self.alerts)
        self.dismiss = DismissAlert(self.alerts, FixedClock(), locks)
        self.review = ReviewFact(self.facts, FixedClock(), locks)

    def document(self, name: str, pages: list[int]) -> list[int]:
        """Fragment ids of a document with one fragment per page given."""
        added = self.documents.add(self.name, DocumentFileName(name), NOW)
        content = [
            Fragment(i, f"{name} text {i}", ("Article",), (page,), ())
            for i, page in enumerate(pages)
        ]
        self.documents.complete(self.name, added.id, content, "{}")
        stored = self.documents.fragments(self.name, added.id, FragmentFilter(), 0, 50)
        return [s.id for s in stored]

    def write(
        self,
        entities: list[tuple[str, str, str]] = [],  # noqa: B006
        facts: list[Line] = [],  # noqa: B006
        relations: list[tuple[str, str | int, str | int, int]] = [],  # noqa: B006
    ) -> dict[str, int]:
        def ref(entity: str | int) -> EntityRef:
            return EntityRef(key=entity) if isinstance(entity, str) else EntityRef(entity_id=entity)

        result = self.propose.execute(
            self.name,
            "tender",
            Proposal(
                entities=tuple(ProposedEntity(*entity) for entity in entities),
                facts=tuple(
                    ProposedFactLine(ref(f[0]), f[1], f[2], f[3], f[4] if len(f) > 4 else None)  # type: ignore[misc, arg-type]
                    for f in facts
                ),
                relations=tuple(
                    ProposedRelation(kind, ref(source), ref(target), fragment)
                    for kind, source, target, fragment in relations
                ),
            ),
        )
        return dict(result.entity_ids)

    def check(self, check_id: str | None = None, dismissed: bool = False) -> list[Alert]:
        self.run.execute(self.name)
        return self.alerts_of(check_id, dismissed)

    def alerts_of(self, check_id: str | None = None, dismissed: bool = False) -> list[Alert]:
        return self.list.execute(self.name, AlertFilter(None, check_id, dismissed), 0, 50).alerts

    def fact_id(self, entity_id: int, attribute: str, value: object) -> int:
        entity = self.facts.entity(self.name, entity_id)
        assert entity is not None
        [fact] = [f for f in entity.facts if f.attribute == attribute and f.value == value]
        return fact.id


class Vigy:
    """The Vigy tender as the third run stored it: criteria 40 + 60 (Technical value
    in %, its sub-criteria in points, 25 + 15), PRO already done (CCAP p. 3) but
    remunerated (CCAP p. 4), OPC excluded (CCTP p. 2) but optional (CCAP p. 16), and an
    execution duration of 12 months (RC) or 10 months (CCTP)."""

    def __init__(self, project: Project) -> None:
        self.project = project
        self.rc = project.document("RC.pdf", [1, 2, 5])
        self.ccap = project.document("CCAP.pdf", [3, 4, 16])
        self.cctp = project.document("CCTP.pdf", [2, 7])
        rc, ccap, cctp = self.rc, self.ccap, self.cctp
        self.ids = project.write(
            entities=[
                ("cons", "consultation", "MOE Vigy"),
                ("price", "criterion", "Prix"),
                ("value", "criterion", "Valeur technique"),
                ("method", "criterion", "Méthodologie"),
                ("means", "criterion", "Moyens"),
                ("pro", "mission_element", "PRO (CCAP)"),
                ("opc_cctp", "mission_element", "OPC (CCTP)"),
                ("opc_ccap", "mission_element", "OPC (CCAP)"),
            ],
            facts=[
                ("cons", "buyer", "Mairie de Vigy", rc[0]),
                ("cons", "buyer", "mairie de vigy ", ccap[0]),
                ("cons", "title", "MOE réhabilitation", rc[0]),
                ("cons", "execution_duration", 12, rc[1], "months"),
                ("cons", "execution_duration", 10, cctp[1], "months"),
                ("price", "label", "Prix", rc[2]),
                ("price", "weight", 60, rc[2]),
                ("value", "label", "Valeur technique", rc[2]),
                ("value", "weight", 40, rc[2]),
                ("method", "label", "Méthodologie", rc[2]),
                ("method", "points", 25, rc[2]),
                ("means", "label", "Moyens", rc[2]),
                ("means", "points", 15, rc[2]),
                ("pro", "code", "PRO", ccap[0]),
                ("pro", "already_done", True, ccap[0]),
                ("pro", "remunerated", True, ccap[1]),
                ("opc_cctp", "code", "OPC", cctp[0]),
                ("opc_cctp", "included", False, cctp[0]),
                ("opc_ccap", "code", "OPC", ccap[2]),
                ("opc_ccap", "optional", True, ccap[2]),
            ],
            relations=[
                ("HAS_CRITERION", "cons", "price", rc[2]),
                ("HAS_CRITERION", "cons", "value", rc[2]),
                ("SUB_CRITERION_OF", "method", "value", rc[2]),
                ("SUB_CRITERION_OF", "means", "value", rc[2]),
            ],
        )


@pytest.fixture
def project(tmp_path: Path) -> Project:
    return Project(tmp_path)


@pytest.fixture
def vigy(project: Project) -> Vigy:
    return Vigy(project)


def fragments(alert: Alert) -> set[int]:
    return {fact.fragment_id for fact in alert.facts}


def test_vigy_mission_scope_pro_and_opc_cite_both_fragments(vigy: Vigy) -> None:
    pro, opc = vigy.project.check("mission_scope_consistent")
    assert (
        pro.message == "Mission PRO: already done (CCAP.pdf p. 3) but remunerated (CCAP.pdf p. 4)"
    )
    assert fragments(pro) == {vigy.ccap[0], vigy.ccap[1]}
    assert opc.message == "Mission OPC: excluded (CCTP.pdf p. 2) but optional (CCAP.pdf p. 16)"
    assert fragments(opc) == {vigy.cctp[0], vigy.ccap[2]}
    assert set(opc.entity_ids) == {vigy.ids["opc_cctp"], vigy.ids["opc_ccap"]}
    assert pro.severity is opc.severity is Severity.WARNING


def test_mission_elements_disagreeing_on_one_attribute(project: Project) -> None:
    ccap, cctp = project.document("CCAP.pdf", [3]), project.document("CCTP.pdf", [2])
    project.write(
        entities=[("a", "mission_element", "DIAG (CCAP)"), ("b", "mission_element", "DIAG")],
        facts=[
            ("a", "code", "DIAG", ccap[0]),
            ("a", "included", True, ccap[0]),
            ("b", "code", "DIAG", cctp[0]),
            ("b", "included", False, cctp[0]),
        ],
    )
    [alert] = project.check("mission_scope_consistent")
    assert alert.message == "Mission DIAG: included (CCAP.pdf p. 3) but excluded (CCTP.pdf p. 2)"


def test_vigy_weights_sum_to_100(vigy: Vigy) -> None:
    assert vigy.project.check("weights_sum_to_100") == []


def test_weights_40_and_50_raise_one_error(project: Project) -> None:
    [rc] = project.document("RC.pdf", [4])
    project.write(
        entities=[
            ("cons", "consultation", "Test"),
            ("price", "criterion", "Prix"),
            ("value", "criterion", "Valeur technique"),
        ],
        facts=[
            ("cons", "buyer", "Mairie", rc),
            ("cons", "title", "Test", rc),
            ("price", "label", "Prix", rc),
            ("price", "weight", 40, rc),
            ("value", "label", "Valeur technique", rc),
            ("value", "weight", 50, rc),
        ],
        relations=[
            ("HAS_CRITERION", "cons", "price", rc),
            ("HAS_CRITERION", "cons", "value", rc),
        ],
    )
    [alert] = project.check("weights_sum_to_100")
    assert alert.severity is Severity.ERROR
    assert alert.message == (
        "Criteria of Test: weights sum to 90 %, not 100 %: Prix 40 % (RC.pdf p. 4), "
        "Valeur technique 50 % (RC.pdf p. 4)"
    )


def test_vigy_subcriteria_in_points_under_a_parent_in_percent(vigy: Vigy) -> None:
    [alert] = vigy.project.check("subcriteria_match_parent")
    assert alert.severity is Severity.INFO
    assert alert.message == (
        "Criterion Valeur technique: units differ, parent in % (40, RC.pdf p. 5), "
        "sub-criteria in points summing to 40 (RC.pdf p. 5)"
    )
    assert set(alert.entity_ids) == {vigy.ids[k] for k in ("value", "method", "means")}


def test_subcriteria_in_the_same_unit_must_sum_to_the_parent(project: Project) -> None:
    [rc] = project.document("RC.pdf", [4])
    project.write(
        entities=[("parent", "criterion", "Technique"), ("kid", "criterion", "Méthode")],
        facts=[
            ("parent", "label", "Technique", rc),
            ("parent", "points", 40, rc),
            ("kid", "label", "Méthode", rc),
            ("kid", "points", 30, rc),
        ],
        relations=[("SUB_CRITERION_OF", "kid", "parent", rc)],
    )
    [alert] = project.check("subcriteria_match_parent")
    assert alert.severity is Severity.ERROR
    assert alert.message == (
        "Criterion Technique: sub-criteria sum to 30 points (RC.pdf p. 4), "
        "parent is 40 points (RC.pdf p. 4)"
    )


def test_case_accents_and_spaces_are_no_conflict_another_duration_is(vigy: Vigy) -> None:
    [alert] = vigy.project.check("conflicting_values")
    assert alert.message == (
        "MOE Vigy (consultation), execution_duration: 12 months (RC.pdf p. 2) "
        "vs 10 months (CCTP.pdf p. 7)"
    )
    assert alert.severity is Severity.WARNING
    assert fragments(alert) == {vigy.rc[1], vigy.cctp[1]}


def test_rejecting_one_of_two_conflicting_facts_closes_the_alert(vigy: Vigy) -> None:
    project = vigy.project
    assert project.check("conflicting_values")
    ten = project.fact_id(vigy.ids["cons"], "execution_duration", 10)
    project.review.execute(project.name, ten, ReviewDecision.REJECT, "typo in the CCTP")
    assert project.check("conflicting_values") == []


def test_a_validated_fact_counts_and_the_alert_says_how_many_are_proposed(vigy: Vigy) -> None:
    project = vigy.project
    twelve = project.fact_id(vigy.ids["cons"], "execution_duration", 12)
    project.review.execute(project.name, twelve, ReviewDecision.VALIDATE)
    [alert] = project.check("conflicting_values")
    assert (alert.proposed_count, len(alert.facts)) == (1, 2)
    assert {f.status for f in alert.facts} == {FactStatus.VALIDATED, FactStatus.PROPOSED}


def test_a_dismissed_alert_stays_dismissed_until_a_new_fact_produces_it(vigy: Vigy) -> None:
    project = vigy.project
    [alert] = project.check("conflicting_values")
    project.dismiss.dismiss(project.name, alert.id, "the CCTP is outdated")
    assert project.check("conflicting_values") == []
    [kept] = project.alerts_of("conflicting_values", dismissed=True)
    assert (kept.id, kept.dismiss_note) == (alert.id, "the CCTP is outdated")

    project.write(facts=[(vigy.ids["cons"], "execution_duration", 11, vigy.ccap[2], "months")])
    [back] = project.check("conflicting_values", dismissed=True)
    assert back.id != alert.id
    assert not back.dismissed
    assert "11 months (CCAP.pdf p. 16)" in back.message


def test_running_twice_gives_the_same_alerts(vigy: Vigy) -> None:
    def seen() -> list[tuple[object, ...]]:
        return [
            (a.id, a.check_id, a.severity, a.message, a.facts, a.entity_ids, a.created_at)
            for a in vigy.project.check()
        ]

    first = seen()
    assert len(first) == 4  # 1 conflict, 2 mission scopes, 1 sub-criteria
    assert seen() == first


def test_checks_never_write_facts(vigy: Vigy) -> None:
    project = vigy.project
    before = project.facts.entities(project.name, FactFilter(), 0, 50)
    project.check()
    assert project.facts.entities(project.name, FactFilter(), 0, 50) == before


def test_a_project_without_facts_has_no_alert(project: Project) -> None:
    result = project.run.execute(project.name)
    assert (result.check_ids, result.page.total) == ((), 0)


def test_rejected_relations_do_not_count(vigy: Vigy) -> None:
    project = vigy.project
    [relation] = [
        r
        for r in project.facts.relations_of(project.name, vigy.ids["means"])
        if r.type == "SUB_CRITERION_OF"
    ]
    ReviewRelation(project.facts, FixedClock(), ProjectLocks()).execute(
        project.name, relation.id, ReviewDecision.REJECT
    )
    [alert] = project.check("subcriteria_match_parent")
    assert "summing to 25" in alert.message


def test_single_source(vigy: Vigy) -> None:
    project = vigy.project
    rc = vigy.rc
    project.write(
        entities=[("deadline", "milestone", "Submission")],
        facts=[
            (vigy.ids["cons"], "reference", "2025-MOE-01", rc[0]),
            (vigy.ids["cons"], "procedure", "MAPA", rc[0]),
            (vigy.ids["cons"], "procedure", "MAPA", vigy.ccap[0]),
            ("deadline", "kind", "submission_deadline", rc[0]),
            ("deadline", "at", "2025-04-15T17:00:00+02:00", rc[0]),
        ],
    )
    reference, deadline = project.check("single_source")
    assert reference.severity is Severity.INFO
    assert reference.message == (
        "Consultation reference cited from RC.pdf only, out of 3 imported documents"
    )
    assert deadline.message.startswith("Consultation submission deadline cited from RC.pdf only")


def test_deadline_order(project: Project) -> None:
    [rc] = project.document("RC.pdf", [1])
    project.write(
        entities=[("q", "milestone", "Questions"), ("s", "milestone", "Submission")],
        facts=[
            ("q", "kind", "questions_deadline", rc),
            ("q", "at", "2025-04-15T18:00:00+02:00", rc),
            ("s", "kind", "submission_deadline", rc),
            ("s", "at", "2025-04-15T17:00:00+02:00", rc),
        ],
    )
    [alert] = project.check("deadline_order")
    assert alert.severity is Severity.ERROR
    assert alert.message == (
        "Questions deadline 2025-04-15T18:00:00+02:00 (RC.pdf p. 1) is not before the "
        "submission deadline 2025-04-15T17:00:00+02:00 (RC.pdf p. 1)"
    )


def test_deadline_order_with_dates(project: Project) -> None:
    [rc] = project.document("RC.pdf", [1])
    project.write(
        entities=[("q", "milestone", "Questions"), ("s", "milestone", "Submission")],
        facts=[
            ("q", "kind", "questions_deadline", rc),
            ("q", "date", "2025-04-10", rc),
            ("s", "kind", "submission_deadline", rc),
            ("s", "at", "2025-04-15T17:00:00+02:00", rc),
        ],
    )
    assert project.check("deadline_order") == []


def test_reference_varies(project: Project) -> None:
    rc, ccap = project.document("RC.pdf", [1]), project.document("CCAP.pdf", [1])
    project.write(
        entities=[("cons", "consultation", "Vigy")],
        facts=[
            ("cons", "buyer", "Mairie", rc[0]),
            ("cons", "title", "Vigy", rc[0]),
            ("cons", "reference", "2025-MOE-01", rc[0]),
            ("cons", "reference", "2025-moe-01", ccap[0]),
        ],
    )
    [alert] = project.check("reference_varies")
    assert alert.message == (
        "Consultation reference varies: 2025-MOE-01 (RC.pdf p. 1), 2025-moe-01 (CCAP.pdf p. 1)"
    )
    assert project.alerts_of("conflicting_values") == []  # same value, case aside


def test_cited_document_missing_from_dce(project: Project) -> None:
    [rc] = project.document("RC.pdf", [1])
    project.write(
        entities=[
            ("cons", "consultation", "Vigy"),
            ("cctp", "dce_document", "CCTP"),
            ("dpgf", "dce_document", "DPGF"),
            ("req", "requirement", "Fill in the DPGF"),
        ],
        facts=[
            ("cons", "buyer", "Mairie", rc),
            ("cons", "title", "Vigy", rc),
            ("cctp", "doc_type", "CCTP", rc),
            ("dpgf", "doc_type", "DPGF", rc),
            ("req", "statement", "Fill in the DPGF and the CCTP", rc),
            ("req", "category", "deliverable", rc),
        ],
        relations=[
            ("INCLUDES", "cons", "cctp", rc),
            ("REFERS_TO", "req", "cctp", rc),
            ("REFERS_TO", "req", "dpgf", rc),
        ],
    )
    [alert] = project.check("cited_document_missing_from_dce")
    assert alert.message == (
        "Document DPGF (RC.pdf p. 1) is referred to by Fill in the DPGF but not listed in the DCE"
    )


def test_tax_basis_mismatch(project: Project) -> None:
    [rc] = project.document("RC.pdf", [1])
    project.write(
        entities=[("cons", "consultation", "Vigy"), ("price", "criterion", "Prix")],
        facts=[
            ("cons", "buyer", "Mairie", rc),
            ("cons", "title", "Vigy", rc),
            ("cons", "estimated_amount", 47500, rc, "HT"),
            ("price", "label", "Prix des prestations TTC", rc),
        ],
    )
    [alert] = project.check("tax_basis_mismatch")
    assert alert.message == (
        "Estimated amount 47500 HT (RC.pdf p. 1) but price criterion Prix in TTC (RC.pdf p. 1)"
    )


def test_every_check_of_the_architecture_profile_is_implemented(tmp_path: Path) -> None:
    checks = {check.id for check in YamlProfileRepository(PROFILES).get("architecture").checks}
    assert SqliteCheckRunner(tmp_path).implemented("architecture") == checks


def test_every_implemented_check_is_in_the_tender_profile(tmp_path: Path) -> None:
    checks = {check.id for check in YamlProfileRepository(PROFILES).get("tender").checks}
    implemented = SqliteCheckRunner(tmp_path).implemented("tender")
    assert implemented <= checks
    assert checks - implemented == {"required_document_without_listing", "unresolved_reference"}


def test_unimplemented_checks_are_logged_at_startup_per_profile(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.WARNING):
        warn_unimplemented_checks(YamlProfileRepository(PROFILES), SqliteCheckRunner(tmp_path))
    messages = [r.getMessage() for r in caplog.records]
    assert messages[-2:] == [
        "Check tender.required_document_without_listing has no implementation: checks_run skips it",
        "Check tender.unresolved_reference has no implementation: checks_run skips it",
    ]
    assert not any(m.startswith("Check architecture.") for m in messages)
    assert not any("conflicting_values" in m for m in messages)


# ---------------------------------------------------------------- checks per profile

OTHER_YAML = """\
profile: other
version: 1
description: Another domain reusing tender check ids.
vocabularies:
  kind: [a, b]
entity_types:
  consultation:
    attributes:
      reference: {type: string}
      procedure: {type: string}
checks:
  - {id: single_source, severity: warning, description: Not the tender rule.}
  - {id: conflicting_values, severity: warning, description: Generic.}
"""


def test_tender_checks_serve_tender_and_conflicting_values_every_profile(tmp_path: Path) -> None:
    runner = SqliteCheckRunner(tmp_path)
    assert "single_source" in runner.implemented("tender")
    assert "single_source" not in runner.implemented("architecture")
    assert "server_attribute_mismatch" not in runner.implemented("tender")
    assert runner.implemented("other") == {"conflicting_values"}


def test_a_profile_reusing_a_tender_check_id_does_not_run_the_tender_code(
    tmp_path: Path,
) -> None:
    profiles_dir = tmp_path / "profiles"
    profiles_dir.mkdir()
    (profiles_dir / "other.yaml").write_text(OTHER_YAML, encoding="utf-8")
    project = Project(tmp_path / "projects", "multi")
    first = project.document("rc.pdf", [1])
    project.document("ae.pdf", [1])
    profiles = YamlProfileRepository(profiles_dir)
    project.propose = ProposeFacts(profiles, project.facts, FixedClock(), ProjectLocks())
    project.run = RunChecks(
        profiles,
        project.facts,
        SqliteCheckRunner(tmp_path / "projects"),
        project.alerts,
        FixedClock(),
        ProjectLocks(),
    )
    project.propose.execute(
        project.name,
        "other",
        Proposal(
            entities=(ProposedEntity("cons", "consultation", "Consultation"),),
            facts=(ProposedFactLine(EntityRef(key="cons"), "reference", "R-1", first[0]),),
        ),
    )
    result = project.run.execute(project.name)
    assert result.check_ids == ("conflicting_values",)
    assert result.skipped == ("single_source",)
    assert project.alerts_of() == []
    # The tender code, were it registered for this profile, would raise an alert here.
    [tender_single_source] = [i for i in IMPLEMENTATIONS if i.check_id == "single_source"]
    registry = CheckRegistry(
        [CheckImplementation("single_source", tender_single_source.function, frozenset({"other"}))]
    )
    project.run = RunChecks(
        profiles,
        project.facts,
        SqliteCheckRunner(tmp_path / "projects", registry),
        project.alerts,
        FixedClock(),
        ProjectLocks(),
    )
    project.run.execute(project.name)
    [alert] = project.alerts_of()
    assert alert.check_id == "single_source"


def test_a_check_implemented_twice_for_a_profile_is_refused() -> None:
    [conflicting] = [i for i in IMPLEMENTATIONS if i.check_id == "conflicting_values"]
    with pytest.raises(ValueError, match="generic check conflicting_values implemented twice"):
        CheckRegistry([conflicting, conflicting])
    tender = CheckImplementation("x", conflicting.function, frozenset({"tender"}))
    with pytest.raises(ValueError, match=r"check tender\.x implemented twice"):
        CheckRegistry([tender, tender])
